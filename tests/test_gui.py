"""Smoke tests of the window: scan a fake AppData, filter, tick, delete."""

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

import appdata_cleaner  # noqa: E402
import cleaner  # noqa: E402
from appdata_cleaner import QMessageBox  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def wait_for(app, worker, timeout=10):
    worker.wait(int(timeout * 1000))
    for _ in range(20):  # let queued signals reach the window
        app.processEvents()


@pytest.fixture
def fake_appdata(tmp_path, monkeypatch):
    root = tmp_path / "Local"
    for rel in ("App/Cache/a", "App/Cache/b", "Other/logs/x.log", "App/debug.log", "App/keep.json"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * 1000)
    monkeypatch.setattr(appdata_cleaner, "default_bases", lambda: [str(root)])
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    monkeypatch.setattr(appdata_cleaner.QSettings, "value", lambda self, key, default=None: default)
    return root


def scanned_window(app, root):
    win = appdata_cleaner.MainWindow()
    win.start_scan()
    assert win.scan_btn.text() == "Stop"
    wait_for(app, win.scan_worker)
    return win


def test_scan_lists_everything_with_sizes(app, fake_appdata):
    root = fake_appdata
    win = scanned_window(app, root)
    rows = {r.path: r for r in win.model.rows}
    assert set(rows) == {str(root / "App/Cache"), str(root / "Other/logs"), str(root / "App/debug.log")}
    cache = rows[str(root / "App/Cache")]
    assert cache.size >= 2000 and cache.files == 2 and cache.mtime > 0  # bytes on disk
    assert rows[str(root / "App/Cache")].location == "Local  ›  App"
    assert "Scan completed" in win.status_label.text()
    assert win.scan_btn.text() == "Scan"
    assert win.found_card.value.text() == appdata_cleaner.human(win.model.total_bytes)
    assert win.model.total_bytes == sum(r.size for r in win.model.rows)
    assert win.stack.currentIndex() == 1
    # biggest first
    first = win.proxy.index(0, 0)
    assert win.proxy.data(first, appdata_cleaner.PATH_ROLE) == str(root / "App/Cache")


def test_filter_and_kind(app, fake_appdata):
    win = scanned_window(app, fake_appdata)
    win.filter_edit.setText("logs")
    assert win.proxy.rowCount() == 1
    win.filter_edit.clear()
    win.kind_group.button(2).click()  # Files
    assert win.proxy.rowCount() == 1
    win.select_all()  # ticks only what is shown
    assert win.model.checked_count == 1
    win.kind_group.button(0).click()
    assert win.proxy.rowCount() == 3


def test_select_and_delete_permanently(app, fake_appdata):
    root = fake_appdata
    win = scanned_window(app, root)
    assert not win.delete_btn.isEnabled()
    win.select_all()
    assert win.delete_btn.isEnabled()
    assert win.model.checked_bytes == win.model.total_bytes
    assert win.selected_card.value.text() == appdata_cleaner.human(win.model.total_bytes)
    win.permanent_box.setChecked(True)
    assert win.delete_btn.text() == "Delete permanently"

    freed = appdata_cleaner.human(win.model.total_bytes)
    win.start_delete()
    wait_for(app, win.delete_worker)
    assert not (root / "App/Cache").exists()
    assert not (root / "App/debug.log").exists()
    assert (root / "App/keep.json").exists()
    assert win.model.rowCount() == 0
    assert f"Freed {freed}. Deleted 3 items." in win.status_label.text()


def test_recycle_bin_failure_keeps_rows(app, fake_appdata, monkeypatch):
    root = fake_appdata
    recycled = []

    def fake_recycle(path, stopped):
        if path.endswith("debug.log"):
            raise OSError("in use")
        recycled.append(path)
        cleaner.delete_permanently(path)

    monkeypatch.setattr(cleaner, "move_to_recycle_bin", fake_recycle)
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or QMessageBox.Yes)
    win = scanned_window(app, root)
    win.select_all()
    win.start_delete()
    wait_for(app, win.delete_worker)
    assert len(recycled) == 2
    assert [r.path for r in win.model.rows] == [str(root / "App/debug.log")]
    assert win.model.checked_count == 1
    assert any("could not be fully deleted" in t for t in shown)


def test_app_icon_loads(app):
    icon = appdata_cleaner.app_icon()
    assert not icon.isNull()
    sizes = {s.width() for s in icon.availableSizes()}
    assert 16 in sizes and 256 in sizes  # ico frames for title bar and taskbar


def test_set_window_app_id_is_safe_off_windows(app):
    w = QtWidgets.QWidget()
    result = appdata_cleaner.set_window_app_id(w)
    if sys.platform != "win32":
        assert result is False
    elif QtWidgets.QApplication.platformName() == "offscreen":
        # no real window handle without a screen: it must fail quietly
        assert result in (True, False)
    else:
        assert result is True


def test_checkbox_tick_is_a_png_outside_temp(app, tmp_path, monkeypatch):
    import theme
    from PySide6.QtGui import QImage
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    sheet = theme.style_sheet(theme.make_tokens(app, dark=False))
    path = theme._check_icon("#ffffff")
    assert path.startswith(str(tmp_path).replace(os.sep, "/"))
    assert f'url("{path}")' in sheet
    for suffix in ("", "@2x", "@3x"):
        image = QImage(path.replace(".png", f"{suffix}.png"))
        assert not image.isNull()
        # the tick has opaque white pixels
        assert any(image.pixelColor(x, y).alpha() > 200
                   for x in range(image.width()) for y in range(image.height()))


def test_age_filter(app, fake_appdata):
    old = fake_appdata / "App/debug.log"
    os.utime(old, (1, 1_600_000_000))
    win = scanned_window(app, fake_appdata)
    assert win.proxy.rowCount() == 3
    win.age_combo.setCurrentIndex(win.age_combo.findData(30))
    assert [win.proxy.data(win.proxy.index(r, 0), appdata_cleaner.PATH_ROLE)
            for r in range(win.proxy.rowCount())] == [str(old)]
    win.age_combo.setCurrentIndex(0)
    assert win.proxy.rowCount() == 3


def test_confirmation_mentions_hidden_and_app_data_items(app, fake_appdata, monkeypatch):
    db = fake_appdata / "App/leveldb"
    db.mkdir()
    for name in ("CURRENT", "MANIFEST-000001", "000003.log"):
        (db / name).write_bytes(b"x" * 100)
    asked = []
    monkeypatch.setattr(QMessageBox, "exec",
                        lambda self: asked.append(self.informativeText()) or QMessageBox.Cancel)
    win = scanned_window(app, fake_appdata)
    names = [win.model.data(win.model.index(r, appdata_cleaner.COL_NAME)) for r in range(win.model.rowCount())]
    assert [n for n in names if appdata_cleaner.CAUTION_LABEL in n] == [
        f"{appdata_cleaner.CAUTION_LABEL}  ·  000003.log"]
    win.select_all()
    win.filter_edit.setText("debug")
    win.start_delete()
    assert "3 ticked items not shown by the current filter" in asked[0]
    assert "1 ticked item marked" in asked[0]
    assert (db / "000003.log").exists()


def test_stop_delete_keeps_the_rest(app, fake_appdata, monkeypatch):
    win = scanned_window(app, fake_appdata)

    def stop_after_first(path, stopped):
        cleaner.delete_permanently(path)
        win.delete_worker.stop()

    monkeypatch.setattr(cleaner, "move_to_recycle_bin", stop_after_first)
    win.select_all()
    win.start_delete()
    assert win.scan_btn.text() == "Stop" and win.scan_btn.isEnabled()
    wait_for(app, win.delete_worker)
    assert win.model.rowCount() == win.model.checked_count == 2
    assert win.status_label.text().startswith("Stopped. Moved")
    assert win.scan_btn.text() == "Scan"


def test_temp_leftovers_shrink_the_row_without_a_warning(app, fake_appdata, monkeypatch):
    temp = fake_appdata / "Temp"
    temp.mkdir()
    (temp / "free").write_bytes(b"x" * 50_000)
    (temp / "busy").write_bytes(b"x" * 5_000)
    real = cleaner._remove_one

    def remove(path, is_dir):
        if path.endswith("busy"):
            raise PermissionError(13, "in use")
        real(path, is_dir)

    monkeypatch.setattr(cleaner, "_remove_one", remove)
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or QMessageBox.Yes)
    win = scanned_window(app, fake_appdata)
    win.permanent_box.setChecked(True)
    win.select_all()
    win.start_delete()
    wait_for(app, win.delete_worker)
    (row,) = win.model.rows
    assert row.path == str(temp) and row.files == 1 and not row.checked
    assert 5_000 <= row.size < 50_000 and win.model.total_bytes == row.size
    assert "Temp files in use were kept" in win.status_label.text()
    assert len(shown) == 1  # only the confirmation


def test_window_shows_the_version(app):
    from version import VERSION
    assert appdata_cleaner.MainWindow().version_label.text() == f"v{VERSION}"
