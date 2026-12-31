"""The updater without network or Windows: which release counts, checked downloads, the button."""

import hashlib
import io
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

import appdata_cleaner  # noqa: E402
import updater  # noqa: E402
from appdata_cleaner import QMessageBox  # noqa: E402

SETUP = b"setup" * 200_000


def release(tag="v99.0", **asset):
    return {"tag_name": tag, "assets": [{"name": "AppDataCleaner.exe", "state": "uploaded"}, {
        "name": updater.SETUP_NAME, "state": "uploaded", "size": len(SETUP),
        "browser_download_url": updater.DOWNLOAD_PREFIX + f"{tag}/{updater.SETUP_NAME}",
        "digest": "sha256:" + hashlib.sha256(SETUP).hexdigest(), **asset}]}


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(SETUP))
    return tmp_path / "AppDataCleaner" / "updates"


def test_version_order():
    versions = ["1.1.0", "1.1.0.hotfix1", "1.2.0", "1.10.0", "2.0"]
    assert sorted(reversed(versions), key=updater.version_key) == versions
    assert updater.version_key("1.2") == updater.version_key("1.2.0")


def test_only_a_newer_finished_release_counts():
    assert updater.parse_release(release("v1.3.0"), "1.2.0").version == "1.3.0"
    assert updater.parse_release(release("v1.2.0"), "1.2.0") is None
    assert updater.parse_release(release("v1.1.0.hotfix1"), "1.2.0") is None
    assert updater.parse_release({"tag_name": "v1.3.0", "assets": []}, "1.2.0") is None
    for bad in ({"state": "starter"}, {"digest": None}, {"browser_download_url": "https://example.com/x.exe"}):
        assert updater.parse_release(release("v1.3.0", **bad), "1.2.0") is None


def test_download_is_verified(folder):
    seen = []
    path = updater.download(updater.parse_release(release(), "1.0"), seen.append)
    assert Path(path).read_bytes() == SETUP and Path(path).parent == folder
    assert seen[-1] == 100
    updater.clean_up()
    assert not list(folder.iterdir())


@pytest.mark.parametrize("asset", [{"digest": "sha256:" + "0" * 64}, {"size": 10}, {"size": len(SETUP) + 1}])
def test_a_damaged_download_is_thrown_away(folder, asset):
    with pytest.raises(updater.UpdateError):
        updater.download(updater.parse_release(release(**asset), "1.0"))
    assert not list(folder.iterdir())


def test_cancelled_download_leaves_nothing(folder):
    with pytest.raises(updater.Cancelled):
        updater.download(updater.parse_release(release(), "1.0"), cancelled=lambda: True)
    assert not list(folder.iterdir())


def test_the_new_app_does_not_inherit_our_unpack_folder(monkeypatch):
    monkeypatch.setenv("_PYI_APPLICATION_HOME_DIR", "x")
    monkeypatch.setenv("_MEIPASS2", "x")
    env = updater.child_environment()
    assert not [k for k in env if k.startswith(("_PYI", "_MEI"))]
    assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


# ------------------------------------------------------------------- window
@pytest.fixture
def win(app, monkeypatch):
    launched = []
    monkeypatch.setattr(updater, "launch", launched.append)
    monkeypatch.setattr(updater, "is_installed", lambda: True)
    monkeypatch.setattr(updater, "check", lambda current: updater.parse_release(release(), current))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    window = appdata_cleaner.MainWindow()
    window.launched = launched
    window.show()
    yield window
    window.close()


def settle(app, win):
    assert win.update_worker.wait(10_000)
    for _ in range(20):
        app.processEvents()


def test_update_from_start_to_restart(app, win):
    win.check_for_updates()
    settle(app, win)
    assert win.update_btn.text() == "Update to v99.0" and not win.launched
    win.update_btn.click()
    settle(app, win)
    assert [Path(p).name for p in win.launched] == [updater.SETUP_NAME]
    assert not win.isVisible()


def test_update_waits_for_a_delete(app, win, monkeypatch):
    win.check_for_updates()
    settle(app, win)
    monkeypatch.setattr(win, "_deleting", lambda: True)
    win.update_btn.click()
    settle(app, win)
    assert win.update_btn.text() == "Restart to update"
    win.update_btn.click()
    assert not win.launched and win.isVisible()
    monkeypatch.undo()
    monkeypatch.setattr(updater, "launch", win.launched.append)
    win.update_btn.click()
    assert win.launched and not win.isVisible()


def test_no_update_and_no_network_stay_quiet(app, win, monkeypatch):
    monkeypatch.setattr(updater, "check", lambda current: None)
    win.check_for_updates()
    settle(app, win)
    assert win.update_btn.text() == "Check for updates"
    win.update_btn.click()
    settle(app, win)
    assert win.update_btn.text() == "Up to date"

    def offline(current):
        raise OSError("no network")

    monkeypatch.setattr(updater, "check", offline)
    win.update_btn.click()
    settle(app, win)
    assert win.update_btn.text().startswith("Couldn’t check") and win.update_btn.isEnabled()


def test_a_portable_copy_opens_the_download_page(app, win, monkeypatch):
    opened = []
    monkeypatch.setattr(updater, "is_installed", lambda: False)
    monkeypatch.setattr(appdata_cleaner.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    win.update_btn.click()
    settle(app, win)
    assert opened == [updater.RELEASES_URL] and not win.launched and win.isVisible()


def test_failed_download_can_be_retried(app, win, monkeypatch):
    monkeypatch.setattr(updater, "_open", lambda url: io.BytesIO(b"broken"))
    win.update_btn.click()
    settle(app, win)
    settle(app, win)
    assert win.update_btn.text() == "Update to v99.0" and win.update_btn.isEnabled()
    assert "damaged" in win.status_label.text() and not win.launched
