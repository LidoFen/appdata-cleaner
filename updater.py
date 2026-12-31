"""Finds, downloads and installs new versions from GitHub Releases.

No Qt here: the window runs these functions in a worker thread. An update is
the same setup .exe people download, run silently over the installed copy.
"""

import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass

REPO = "LidoFen/appdata-cleaner"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
SETUP_NAME = "AppDataCleaner-Setup.exe"
TIMEOUT = 15  # seconds without an answer
CHUNK = 256 * 1024


class UpdateError(Exception):
    """The update could not be used; the text is shown to the user."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    sha256: str


def version_key(version: str) -> tuple:
    """Order versions by their numbers: 1.1.0 < 1.1.0.hotfix1 < 1.2.0 < 1.10.0."""
    numbers = [int(n) for n in re.findall(r"\d+", version)]
    while numbers and numbers[-1] == 0:
        numbers.pop()  # 1.2 and 1.2.0 are the same version
    return tuple(numbers)


def is_installed() -> bool:
    """True for the copy the setup put in place; it has its uninstaller beside it."""
    return bool(getattr(sys, "frozen", False)) and os.path.exists(
        os.path.join(os.path.dirname(sys.executable), "unins000.exe"))


def _open(url: str):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "AppDataCleaner"}), timeout=TIMEOUT)


def check(current: str):
    """The newest release if it is newer than `current` and ready to install, else None."""
    with _open(API_URL) as response:
        return parse_release(json.load(response), current)


def parse_release(release: dict, current: str):
    version = release["tag_name"].removeprefix("v")
    if version_key(version) <= version_key(current):
        return None
    for asset in release.get("assets", ()):
        if asset["name"] == SETUP_NAME and asset.get("state") == "uploaded":
            digest = asset.get("digest") or ""
            if not asset["browser_download_url"].startswith(DOWNLOAD_PREFIX) or not digest.startswith("sha256:"):
                return None
            return Update(version, asset["browser_download_url"], asset["size"], digest.removeprefix("sha256:"))
    return None  # a new release has no setup until GitHub has finished building it


def updates_folder() -> str:
    # not Temp: cleaning Temp (which is what this app does) would delete it
    root = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return os.path.join(root, "AppDataCleaner", "updates")


def clean_up() -> None:
    """Remove the setup left behind by an earlier update."""
    for name in (SETUP_NAME, SETUP_NAME + ".part"):
        try:
            os.remove(os.path.join(updates_folder(), name))
        except OSError:
            pass  # not there, or still running


def download(update: Update, progress=lambda percent: None, cancelled=lambda: False) -> str:
    """Download the setup and return its path, once its size and SHA-256 are right."""
    os.makedirs(updates_folder(), exist_ok=True)
    path = os.path.join(updates_folder(), SETUP_NAME)
    part = path + ".part"
    sha, done = hashlib.sha256(), 0
    try:
        with _open(update.url) as response, open(part, "wb") as f:
            while chunk := response.read(CHUNK):
                if cancelled():
                    raise Cancelled
                f.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if done > update.size:
                    break
                progress(done * 100 // max(1, update.size))
        if done != update.size or sha.hexdigest() != update.sha256.lower():
            raise UpdateError("The download is damaged. Try again.")
        os.replace(part, path)
    except BaseException:
        clean_up()
        raise
    return path


def install_command(setup: str) -> list:
    # /relaunch=1 is ours: installer/setup.iss starts the app again at the end
    log = os.path.join(os.path.dirname(setup), "setup.log")
    return [setup, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/relaunch=1", f"/LOG={log}"]


def child_environment() -> dict:
    """Environment for the setup, without what PyInstaller left in ours.

    The setup starts the new app, which inherits this. With the old values it
    would look for its files in this process's unpack folder, which is gone.
    """
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEI"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def launch(setup: str) -> None:
    """Start the setup. The caller must close the app right after: the setup waits for that."""
    set_dll_directory = None
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
        set_dll_directory(None)  # children inherit it; ours points into the unpack folder
    try:
        subprocess.Popen(install_command(setup), env=child_environment(),
                         cwd=os.path.dirname(setup), close_fds=True)
    except OSError:
        if set_dll_directory:
            set_dll_directory(sys._MEIPASS)
        raise
