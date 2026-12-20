"""Run the win32 listing backend against a fake kernel32 backed by os.scandir,
so its parsing of WIN32_FIND_DATAW is tested on any OS."""

import ctypes
import os
import sys
from ctypes import wintypes
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fsinfo  # noqa: E402

EPOCH_DIFF = 11644473600


class FakeKernel32:
    def __init__(self, attrs_for=None):
        self.handles = {}
        self.next = 1
        self.attrs_for = attrs_for or {}
        self.closed = 0
        self.flags_seen = []
        self.last_error = 0

    def _fill(self, data, entry):
        if isinstance(entry, str):  # "." or ".."
            data.cFileName = entry
            data.dwFileAttributes = 0x10
            return
        st = entry.stat(follow_symlinks=False)
        attrs = 0x10 if entry.is_dir(follow_symlinks=False) else 0x20
        if entry.is_symlink():
            attrs |= 0x400
        attrs |= self.attrs_for.get(entry.name, 0)
        ft = int((st.st_mtime + EPOCH_DIFF) * 1e7)
        data.cFileName = entry.name
        data.dwFileAttributes = attrs
        data.nFileSizeHigh = st.st_size >> 32
        data.nFileSizeLow = st.st_size & 0xFFFFFFFF
        data.ftLastWriteTime.dwHighDateTime = ft >> 32
        data.ftLastWriteTime.dwLowDateTime = ft & 0xFFFFFFFF

    def FindFirstFileExW(self, pattern, level, pdata, op, filt, flags):
        self.flags_seen.append((level, flags))
        folder = pattern[:-2]
        try:
            entries = [".", ".."] + list(os.scandir(folder))
        except OSError:
            self.last_error = 3  # ERROR_PATH_NOT_FOUND
            return wintypes.HANDLE(-1).value
        h = self.next
        self.next += 1
        self.handles[h] = iter(entries)
        self._fill(pdata._obj, next(self.handles[h]))
        return h

    def FindNextFileW(self, h, pdata):
        try:
            self._fill(pdata._obj, next(self.handles[h]))
            return True
        except StopIteration:
            self.last_error = 18  # ERROR_NO_MORE_FILES
            return False

    def FindClose(self, h):
        self.closed += 1
        return True


@pytest.fixture
def fake(monkeypatch):
    k32 = FakeKernel32()
    monkeypatch.setattr(fsinfo, "_win32", (ctypes, wintypes, k32, lambda: k32.last_error))
    monkeypatch.setattr(fsinfo, "cluster_size", lambda path: 4096)
    return k32


def test_win32_listing_matches_files(tmp_path, fake):
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.log").write_bytes(b"x" * 5000)
    (tmp_path / "empty").write_bytes(b"")
    os.utime(tmp_path / "a.log", (1_700_000_000, 1_700_000_000))
    rows = {r[0]: r for r in fsinfo.list_dir_win32(str(tmp_path))}
    assert set(rows) == {"sub", "a.log", "empty"}
    assert rows["sub"][2] == fsinfo.DIR
    name, full, kind, size, disk, mtime, key = rows["a.log"]
    assert (kind, size, disk, key) == (fsinfo.FILE, 5000, 8192, None)
    assert full == os.path.join(str(tmp_path), "a.log")
    assert abs(mtime - 1_700_000_000) < 1e-3
    assert rows["empty"][4] == 0
    assert fake.flags_seen[-1] == (1, 2)  # FindExInfoBasic, LARGE_FETCH
    assert fake.closed == 1


def test_win32_reparse_points_are_links(tmp_path, fake):
    (tmp_path / "target").mkdir()
    os.symlink(tmp_path / "target", tmp_path / "link", target_is_directory=True)
    rows = {r[0]: r[2] for r in fsinfo.list_dir_win32(str(tmp_path))}
    assert rows == {"target": fsinfo.DIR, "link": fsinfo.LINK}


def test_win32_compressed_file_uses_compressed_size(tmp_path, monkeypatch):
    k32 = FakeKernel32(attrs_for={"c.bin": 0x800})
    monkeypatch.setattr(fsinfo, "_win32", (ctypes, wintypes, k32, lambda: k32.last_error))
    monkeypatch.setattr(fsinfo, "cluster_size", lambda path: 4096)
    monkeypatch.setattr(fsinfo, "_compressed_size", lambda path, fallback: 1234)
    (tmp_path / "c.bin").write_bytes(b"x" * 100_000)
    rows = list(fsinfo.list_dir_win32(str(tmp_path)))
    assert rows[0][3:5] == (100_000, 1234)


def test_win32_missing_folder_raises(tmp_path, fake):
    with pytest.raises(OSError):
        list(fsinfo.list_dir_win32(str(tmp_path / "nope")))


def test_scanner_same_result_with_both_backends(tmp_path, monkeypatch, fake):
    import scanner
    for rel, size in [("A/Cache/x", 3000), ("A/B/logs/y.log", 10), ("A/z.dmp", 7000)]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * size)
    results = {}
    for backend in ("scandir", "win32"):
        items = []
        with monkeypatch.context() as m:
            m.setattr(fsinfo, "IS_WINDOWS", True)  # let pick_backend accept win32
            s = scanner.Scanner([str(tmp_path)], listing=backend)
        s.scan(items.append)
        assert s.listing == backend
        results[backend] = sorted((i.path, i.apparent_size, i.files, i.kind) for i in items)
    assert results["scandir"] == results["win32"]
    assert len(results["win32"]) == 3
