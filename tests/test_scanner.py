import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import scanner  # noqa: E402
from scanner import Scanner, is_junk_dir_name, is_junk_file_name  # noqa: E402


def write(root: Path, rel: str, size: int = 100):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    return p


def scan(root: Path, depth=0):
    items = []
    s = Scanner([str(root)], depth)
    s.scan(items.append)
    rel = {Path(i.path).relative_to(root).as_posix(): i for i in items}
    return rel, s.stats


@pytest.mark.parametrize("name", [
    "Cache", "cache", "Code Cache", "GPUCache", "Cache_Data", "D3DSCache", "INetCache",
    "ShaderCache", "CacheStorage", "Temp", "tmp", "TempState", "logs", "Log",
    "Crashes", "CrashDumps", "Crash Reports", "Crashpad", "minidumps", "Temporary Internet Files",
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
    assert (cache.size, cache.files, cache.kind) == (800, 2, "dir")
    assert found["App/debug.log"].kind == "file"


def test_junk_folder_reported_once_not_its_children(tmp_path):
    write(tmp_path, "App/Cache/logs/a.log", 10)
    write(tmp_path, "App/Cache/b.tmp", 10)
    found, _ = scan(tmp_path)
    assert list(found) == ["App/Cache"]
    assert found["App/Cache"].size == 20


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


def test_unreadable_folder_does_not_stop_scan(tmp_path, monkeypatch):
    write(tmp_path, "Bad/Cache/x", 10)
    write(tmp_path, "Good/Cache/x", 10)
    real_scandir = os.scandir

    def flaky_scandir(path):
        if os.path.basename(path) == "Bad":
            raise OSError(5, "simulated failure")
        return real_scandir(path)

    monkeypatch.setattr(scanner.os, "scandir", flaky_scandir)
    found, stats = scan(tmp_path)
    assert set(found) == {"Good/Cache"}
    assert stats.errors == 1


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


def test_store_python_packages_listed_with_warning(tmp_path):
    write(tmp_path, "Packages/PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0/LocalCache/lp/x.py", 70)
    write(tmp_path, "Packages/SomeOtherApp_123/LocalCache/blob")
    found, _ = scan(tmp_path)
    py = found["Packages/PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0/LocalCache"]
    assert py.size == 70 and "Store Python" in py.warning
    assert found["Packages/SomeOtherApp_123/LocalCache"].warning == ""
    assert scanner.risk_warning(
        "C:\\Users\\me\\AppData\\Local\\Packages\\PythonSoftwareFoundation.Python.3.12_x\\LocalCache")
