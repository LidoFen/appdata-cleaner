import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fsinfo  # noqa: E402
import scanner  # noqa: E402
from scanner import Scanner, is_junk_dir_name, is_junk_file_name  # noqa: E402


def write(root: Path, rel: str, size: int = 100):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    return p


def disk_usage(path):
    """Space a file takes on disk, worked out the way this OS reports it."""
    st = os.lstat(path)
    if hasattr(st, "st_blocks"):
        return st.st_blocks * 512
    return fsinfo._round_up(st.st_size, fsinfo.cluster_size(str(path)))


def make_sparse(path):
    """NTFS only leaves holes in a file marked sparse; POSIX does it anyway."""
    if os.name == "nt":
        r = subprocess.run(["fsutil", "sparse", "setflag", str(path)], capture_output=True)
        if r.returncode != 0:
            pytest.skip("cannot mark files sparse here")


def scan(root: Path, depth=0):
    items = []
    s = Scanner([str(root)], depth)
    s.scan(items.append)
    rel = {Path(i.path).relative_to(root).as_posix(): i for i in items}
    return rel, s.stats


@pytest.mark.parametrize("name", [
    "Cache", "cache", "Code Cache", "GPUCache", "Cache_Data", "D3DSCache", "INetCache",
    "ShaderCache", "CacheStorage", "Temp", "tmp", "TempState", "logs", "Log",
    "Crashes", "CrashDumps", "Crash Reports", "Crashpad", "minidumps", "CachedData", "Temporary Internet Files",
])
def test_junk_dir_names(name):
    assert is_junk_dir_name(name)


@pytest.mark.parametrize("name", [
    "Templates", "Contemporary", "Reporter", "Catalog", "Blog", "Logo", "Settings",
    "User Data", "Microsoft", "temperature",
])
def test_not_junk_dir_names(name):
    assert not is_junk_dir_name(name)


def test_junk_file_names():
    assert is_junk_file_name("debug.LOG")
    assert is_junk_file_name("app.dmp")
    assert is_junk_file_name("x.tmp")
    assert not is_junk_file_name("settings.json")
    assert not is_junk_file_name("logo.png")


def test_finds_deep_cache_and_loose_files(tmp_path):
    write(tmp_path, "Google/Chrome/User Data/Default/Cache/Cache_Data/f1", 500)
    write(tmp_path, "Google/Chrome/User Data/Default/Cache/Cache_Data/f2", 300)
    write(tmp_path, "App/debug.log", 40)
    write(tmp_path, "App/settings.json", 999)
    write(tmp_path, "App/Templates/t.dotx", 999)
    found, _ = scan(tmp_path)
    assert set(found) == {"Google/Chrome/User Data/Default/Cache", "App/debug.log"}
    cache = found["Google/Chrome/User Data/Default/Cache"]
    assert (cache.apparent_size, cache.files, cache.kind) == (800, 2, "dir")
    assert cache.size >= 800  # on disk: rounded up to whole blocks
    assert found["App/debug.log"].kind == "file"


def test_junk_folder_reported_once_not_its_children(tmp_path):
    write(tmp_path, "App/Cache/logs/a.log", 10)
    write(tmp_path, "App/Cache/b.tmp", 10)
    found, _ = scan(tmp_path)
    assert list(found) == ["App/Cache"]
    assert found["App/Cache"].apparent_size == 20


def test_depth_limit(tmp_path):
    write(tmp_path, "A/Cache/x", 10)  # cache inside depth-1 folder
    write(tmp_path, "A/B/C/Cache/x", 10)  # cache inside depth-3 folder
    found, _ = scan(tmp_path, depth=1)
    assert set(found) == {"A/Cache"}
    found, _ = scan(tmp_path, depth=0)
    assert set(found) == {"A/Cache", "A/B/C/Cache"}


def test_empty_junk_is_skipped(tmp_path):
    (tmp_path / "App" / "Cache").mkdir(parents=True)
    write(tmp_path, "App/empty.log", 0)
    found, _ = scan(tmp_path)
    assert found == {}


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_links_are_not_followed(tmp_path):
    write(tmp_path, "Local/App/Cache/x", 100)
    try:
        os.symlink(tmp_path / "Local", tmp_path / "Local/App/loop", target_is_directory=True)
        os.symlink(tmp_path / "Local/App/Cache", tmp_path / "Local/App/cache_link",
                   target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    found, stats = scan(tmp_path / "Local")
    assert set(found) == {"App/Cache"}
    assert stats.links_skipped == 2


def test_unreadable_folder_does_not_stop_scan(tmp_path):
    write(tmp_path, "Bad/Cache/x", 10)
    write(tmp_path, "Good/Cache/x", 10)
    s = Scanner([str(tmp_path)])
    real_list_dir = s._list_dir  # whichever backend this OS picked

    def flaky_list_dir(path, *args, **kwargs):
        if os.path.basename(path) == "Bad":
            raise OSError(5, "simulated failure")
        return real_list_dir(path, *args, **kwargs)

    s._list_dir = flaky_list_dir
    items = []
    s.scan(items.append)
    found = {Path(i.path).relative_to(tmp_path).as_posix() for i in items}
    assert found == {"Good/Cache"}
    assert s.stats.errors == 1


def test_long_path_helpers(monkeypatch):
    monkeypatch.setattr(scanner, "IS_WINDOWS", True)
    p = scanner.to_long_path("C:\\Users\\me\\AppData")
    assert p.startswith("\\\\?\\")
    assert scanner.to_display_path(p).endswith("C:\\Users\\me\\AppData")
    assert scanner.to_long_path(p) == p


def test_stop_ends_scan(tmp_path):
    for i in range(50):
        write(tmp_path, f"App{i}/Cache/x", 10)
    s = Scanner([str(tmp_path)])
    items = []

    def on_item(item):
        items.append(item)
        s.stop()

    s.scan(on_item)
    assert len(items) < 50


def test_disk_size_counts_blocks_not_bytes(tmp_path):
    write(tmp_path, "App/Cache/tiny", 1)
    found, _ = scan(tmp_path)
    item = found["App/Cache"]
    assert item.apparent_size == 1
    assert item.size == disk_usage(tmp_path / "App/Cache/tiny")


def test_sparse_file_counts_real_space(tmp_path):
    p = tmp_path / "App/Cache/sparse.bin"
    p.parent.mkdir(parents=True)
    p.touch()
    make_sparse(p)
    with open(p, "r+b") as fh:
        fh.seek(50 * 1024 * 1024)
        fh.write(b"x")
    found, _ = scan(tmp_path)
    item = found["App/Cache"]
    assert item.apparent_size > 50 * 1024 * 1024
    assert item.size < 1024 * 1024


@pytest.mark.skipif(not hasattr(os, "link"), reason="no hard links")
@pytest.mark.xfail(os.name == "nt", strict=True,
                   reason="the win32 listing cannot see hard links, so each name is counted")
def test_hard_links_counted_once(tmp_path):
    a = write(tmp_path, "A/Cache/f", 8192)
    (tmp_path / "B/Cache").mkdir(parents=True)
    os.link(a, tmp_path / "B/Cache/f")
    os.link(a, tmp_path / "A/Cache/g")
    found, _ = scan(tmp_path)
    disk = disk_usage(a)
    assert found["A/Cache"].size + found["B/Cache"].size == disk
    assert found["A/Cache"].apparent_size + found["B/Cache"].apparent_size == 3 * 8192


def test_newest_mtime(tmp_path):
    old = write(tmp_path, "App/Cache/old", 10)
    new = write(tmp_path, "App/Cache/sub/new", 10)
    os.utime(old, (1_600_000_000, 1_600_000_000))
    os.utime(new, (1_700_000_000, 1_700_000_000))
    loose = write(tmp_path, "App/x.log", 10)
    os.utime(loose, (1_650_000_000, 1_650_000_000))
    found, _ = scan(tmp_path)
    assert found["App/Cache"].newest_mtime == 1_700_000_000
    assert found["App/x.log"].newest_mtime == 1_650_000_000


@pytest.mark.parametrize("name", [
    "app.log.1", "app.log.old", "app.log.gz", "app.log.3.gz", "app.LOG.2026-12-31", "x.dmp.bak",
])
def test_rotated_logs_are_junk(name):
    assert is_junk_file_name(name)


@pytest.mark.parametrize("name", [
    "UsrClass.dat.LOG1", "app.log.json", "data.1", "photo.old", "backup.gz", "app.login.1", ".log.1",
])
def test_not_rotated_logs(name):
    assert not is_junk_file_name(name)


def test_database_journals_are_listed_with_caution(tmp_path):
    for rel in ("Web/leveldb/000003.log", "Web/leveldb/CURRENT", "Web/leveldb/MANIFEST-000001",
                "Win/edb.log", "Win/V0100012.log", "Win/edb.chk", "Win/setup-report.log",
                "Plain/000003.log"):
        write(tmp_path, rel)
    found, _ = scan(tmp_path)
    assert {k: v.caution for k, v in found.items()} == {
        "Web/leveldb/000003.log": True, "Win/edb.log": True, "Win/V0100012.log": True,
        "Win/setup-report.log": False, "Plain/000003.log": False,
    }
