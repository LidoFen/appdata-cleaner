"""Smoke test of the window: scan a fake AppData, select all, delete."""

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

import appdata_cleaner  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait_for(app, worker, timeout=10):
    worker.wait(int(timeout * 1000))
    for _ in range(20):  # let queued signals reach the window
        app.processEvents()


def test_scan_select_delete(app, tmp_path, monkeypatch):
    root = tmp_path / "Local"
    for rel in ("App/Cache/a", "App/Cache/b", "Other/logs/x.log", "App/debug.log", "App/keep.json"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * 1000)
    monkeypatch.setattr(appdata_cleaner, "default_bases", lambda: [str(root)])
    monkeypatch.setattr(appdata_cleaner.QMessageBox, "question",
                        lambda *a, **k: appdata_cleaner.QMessageBox.Yes)
    monkeypatch.setattr(appdata_cleaner.QMessageBox, "information", lambda *a, **k: None)

    win = appdata_cleaner.MainWindow()
    win.start_scan()
    wait_for(app, win.scan_worker)
    model = win.source_model
    paths = {model.item(r, 1).data(appdata_cleaner.Qt.UserRole) for r in range(model.rowCount())}
    assert paths == {str(root / "App/Cache"), str(root / "Other/logs"), str(root / "App/debug.log")}
    assert "Scan completed" in win.status_label.text()

    win.select_all()
    assert win.delete_btn.isEnabled()
    total = sum(win.source_model.item(r, 2).data(appdata_cleaner.Qt.UserRole)
                for r in range(win.source_model.rowCount()))
    assert total >= 4000  # bytes on disk, at least the 4 x 1000 bytes written
    human = appdata_cleaner.naturalsize(total, binary=True)
    assert f"{human} / {human}" in win.size_info_label.text()

    win.start_delete()
    wait_for(app, win.delete_worker)
    assert not (root / "App/Cache").exists()
    assert not (root / "App/debug.log").exists()
    assert (root / "App/keep.json").exists()
    wait_for(app, win.scan_worker)  # automatic re-scan after delete
    assert win.source_model.rowCount() == 0
