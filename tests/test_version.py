import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import set_version  # noqa: E402
from version import VERSION  # noqa: E402


def test_exe_and_window_versions_agree():
    info = (ROOT / "version_info.txt").read_text("utf-8")
    assert info.count(f"u'{VERSION}'") == 2
    assert info.count(str(set_version.windows_version(VERSION))) == 2


def test_set_version_from_a_release_tag(tmp_path):
    for name in ("version.py", "version_info.txt"):
        shutil.copy(ROOT / name, tmp_path)
    set_version.set_version("v1.1.0.hotfix1", tmp_path)
    assert 'VERSION = "1.1.0.hotfix1"' in (tmp_path / "version.py").read_text("utf-8")
    assert "filevers=(1, 1, 0, 1)" in (tmp_path / "version_info.txt").read_text("utf-8")
    with pytest.raises(SystemExit):
        set_version.set_version('1.0"; bad', tmp_path)
