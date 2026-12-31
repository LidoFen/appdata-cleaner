"""The real app pretending to be v0.0.1, with a local server in place of GitHub.

update.ps1 builds it like the released exe. It presses its own update button.
"""

import version

version.VERSION = "0.0.1"

import updater  # noqa: E402

updater.API_URL = "http://127.0.0.1:8765/release.json"
updater.DOWNLOAD_PREFIX = "http://127.0.0.1:8765/"

import appdata_cleaner  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402

appdata_cleaner.QMessageBox.exec = lambda self: appdata_cleaner.QMessageBox.Yes


def press_update():
    for window in appdata_cleaner.QApplication.topLevelWidgets():
        if isinstance(window, appdata_cleaner.MainWindow) and window.update_btn.text().startswith("Update to"):
            window.update_btn.click()


appdata_cleaner.make_app()
timer = QTimer()
timer.timeout.connect(press_update)
timer.start(1000)
appdata_cleaner.main()
