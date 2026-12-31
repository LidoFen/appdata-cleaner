"""Deleting for real, in temporary folders. The Recycle Bin tests need Windows."""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cleaner  # noqa: E402
import recyclebin  # noqa: E402

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


def write(path, size=5000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def link_folder(link, target):
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_folder_is_removed_whole(tmp_path):
    write(tmp_path / "Cache/a/b/c.bin")
    result = cleaner.clean(str(tmp_path / "Cache"), True)
    assert result.left is None and not (tmp_path / "Cache").exists()


def test_temp_folder_is_emptied_but_kept(tmp_path):
    write(tmp_path / "Temp/a/b.bin")
    write(tmp_path / "Temp/c.bin")
    result = cleaner.clean(str(tmp_path / "Temp"), True)
    assert result.left is None
    assert list((tmp_path / "Temp").iterdir()) == []


def test_running_exe_files_in_temp_are_left_alone(tmp_path, monkeypatch):
    own = write(tmp_path / "Temp/_MEI123/python.dll")
    write(tmp_path / "Temp/other.bin")
    monkeypatch.setattr(sys, "_MEIPASS", str(own.parent), raising=False)
    result = cleaner.clean(str(tmp_path / "Temp"), True)
    assert own.exists() and not (tmp_path / "Temp/other.bin").exists()
    assert result.left.files == 1 and result.expected


@pytest.mark.parametrize("name", ["Cache", "Temp"])
def test_links_are_removed_not_followed(tmp_path, name):
    precious = write(tmp_path / "precious/file.txt")
    write(tmp_path / name / "x.bin")
    link_folder(tmp_path / name / "link", precious.parent)
    assert cleaner.clean(str(tmp_path / name), True).left is None
    assert precious.exists()


def test_junk_folder_that_became_a_link(tmp_path):
    precious = write(tmp_path / "precious/file.txt")
    link_folder(tmp_path / "Temp", precious.parent)
    assert cleaner.clean(str(tmp_path / "Temp"), True).left is None
    assert precious.exists() and not os.path.lexists(tmp_path / "Temp")


def test_read_only_files_are_deleted(tmp_path):
    path = write(tmp_path / "Cache/ro.bin")
    path.chmod(0o444)
    assert cleaner.clean(str(tmp_path / "Cache"), True).left is None


def test_already_gone_is_fine(tmp_path):
    assert cleaner.clean(str(tmp_path / "Cache"), True).left is None


def test_stop_leaves_the_rest(tmp_path):
    for i in range(10):
        write(tmp_path / f"Cache/{i}.bin")
    calls = iter(range(100))
    result = cleaner.clean(str(tmp_path / "Cache"), True, lambda: next(calls) >= 5)
    assert 0 < result.left.files < 10 and result.reason == cleaner.STOPPED


def test_refused_items_in_temp_are_reported(tmp_path, monkeypatch):
    big = write(tmp_path / "Temp/big.bin")
    write(tmp_path / "Temp/small.bin")

    def fake(path, stopped):
        if path.endswith("big.bin"):
            raise recyclebin.NotRecyclable("too big")
        cleaner.delete_permanently(path)

    monkeypatch.setattr(cleaner, "move_to_recycle_bin", fake)
    result = cleaner.clean(str(tmp_path / "Temp"), False)
    assert big.exists() and result.left.files == 1
    assert result.reason == "too big" and not result.expected


# -- real Windows -------------------------------------------------------------
@on_windows
@pytest.mark.parametrize("permanent", [True, False])
@pytest.mark.parametrize("name", ["Cache", "Temp"])
def test_file_in_use(tmp_path, permanent, name):
    busy = write(tmp_path / name / "busy.bin")
    free = write(tmp_path / name / "free.bin")
    with open(busy, "rb"):
        result = cleaner.clean(str(tmp_path / name), permanent)
    print(result)
    assert busy.exists()
    assert result.left and result.reason == cleaner.IN_USE
    if permanent or name == "Temp":
        assert not free.exists() and result.left.files == 1
    assert result.expected == (name == "Temp")


def recycled(name):
    """Is something called name in the Recycle Bin?"""
    script = ("(New-Object -ComObject Shell.Application).Namespace(10).Items() "
              "| ForEach-Object { $_.Name }")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                         check=True, capture_output=True, text=True).stdout
    return name in out


@pytest.fixture
def bin_size():
    """Change the Recycle Bin settings of every drive, then put them back."""
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
    saved = []

    def change(**values):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as volumes:
            guids = [winreg.EnumKey(volumes, i) for i in range(winreg.QueryInfoKey(volumes)[0])]
        assert guids
        for guid in guids:
            for key, value in values.items():
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{base}\{guid}", 0, winreg.KEY_ALL_ACCESS) as k:
                    try:
                        old = winreg.QueryValueEx(k, key)[0]
                    except FileNotFoundError:
                        old = None
                    saved.append((guid, key, old))
                    winreg.SetValueEx(k, key, 0, winreg.REG_DWORD, value)

    yield change
    for guid, key, old in reversed(saved):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{base}\{guid}", 0, winreg.KEY_ALL_ACCESS) as k:
            if old is None:
                winreg.DeleteValue(k, key)
            else:
                winreg.SetValueEx(k, key, 0, winreg.REG_DWORD, old)


@on_windows
def test_folder_really_goes_to_the_recycle_bin(tmp_path):
    name = f"Cache {uuid.uuid4().hex}"
    write(tmp_path / name / "a.bin")
    recyclebin.recycle(str(tmp_path / name))
    assert not (tmp_path / name).exists()
    assert recycled(name)


@on_windows
@pytest.mark.parametrize("settings", [{"NukeOnDelete": 1}, {"MaxCapacity": 1}],
                         ids=["bin turned off", "too big for the bin"])
def test_what_cannot_be_recycled_is_left_alone(tmp_path, bin_size, settings):
    # recycle once first, so Windows has created the settings of this drive
    recyclebin.recycle(str(write(tmp_path / "first.bin")))
    bin_size(**settings)
    big = write(tmp_path / "Cache/big.bin", 5 * 1024 * 1024)
    with pytest.raises(recyclebin.NotRecyclable):
        recyclebin.recycle(str(tmp_path / "Cache"))
    assert big.stat().st_size == 5 * 1024 * 1024
