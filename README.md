# AppData Cleaner

[![CI](https://github.com/LidoFen/appdata-cleaner/actions/workflows/ci.yml/badge.svg)](https://github.com/LidoFen/appdata-cleaner/actions/workflows/ci.yml)

A Windows tool that finds the cache, temp, log and crash-dump junk that apps leave in your AppData folders, shows how much space each item really takes, and lets you clean it up.

![Screenshot](.docs/screenshot.jpg)

## Features

### Scanning

- Scans the Roaming, Local and LocalLow AppData folders at any depth by default (browser caches live 5+ levels down). **Search depth** can limit it, and the app remembers your choice
- Finds cache, temp, log, crash report and dump folders (`Cache`, `GPUCache`, `Code Cache`, `CachedData`, `Temp`, `logs`, `tmp`, `CrashDumps`, ...) by whole words, so `Templates` or `Reporter` are not flagged
- Finds loose junk files (`.log`, `.dmp`, `.mdmp`, `.hdmp`, `.tmp`, `.temp`) outside junk folders, and their old copies (`.log.1`, `.log.old`, `.log.gz`)
- Marks `.log` files that are really a database's journal with **⚠ app data** (LevelDB in Chrome and Electron apps, Windows' ESE databases). They hold recently saved data, so deleting them can lose settings or sign you out
- Treats every app the same: no per-app exclusions or special cases, so you see everything with its size and decide yourself
- Never follows symlinks or junctions, so nothing is counted twice and link loops can't trap the scan
- Keeps going past unreadable folders and paths longer than 260 characters
- Sizes are the space actually freed: bytes on disk (cluster rounding, compressed and sparse files), hard-linked files counted once where the OS reports them cheaply
- Records when anything inside each item last changed, so old caches stand out
- On Windows, lists folders with `FindFirstFileExW` in large-fetch mode (`fsinfo.py`); compare it with `os.scandir` via `tools/scan_benchmark.py --real`

### Window

- Windows 11 look that follows the Windows light/dark setting and accent colour. Set `APPDATA_CLEANER_THEME=light` or `dark` to force one
- Summary cards with the junk found, what is selected and the last scan, updated live while the scan runs
- Results appear as they are found, biggest first, with **Name**, **Location**, **Last changed**, **Files** and **Size** columns; size bars show the big items at a glance
- Filter box, **All / Folders / Files** buttons and an age filter (unchanged for 7, 30, 90 days or a year) to narrow the list
- Right-click menu: show in File Explorer, copy path, tick or untick the selected rows
- Moves items to the Recycle Bin by default; permanent delete is opt-in. An item Windows cannot recycle (too big, bin turned off) is left alone, never deleted silently
- `Temp` and `tmp` folders are emptied but kept. Files in use stay, and the list shows what is left
- Deleting can be stopped at any time
- Its own icon in the title bar, taskbar and the built `.exe`

## Download

From the [latest release](https://github.com/LidoFen/appdata-cleaner/releases/latest), get one of:

- **`AppDataCleaner-Setup.exe`** (recommended): installs the app for your user, with a Start menu entry and an uninstaller in Windows' **Installed apps**. No administrator rights needed, and it keeps itself up to date
- **`AppDataCleaner.exe`**: a single file that runs without installing. It tells you about new versions but does not replace itself

Neither needs Python. Windows SmartScreen may warn about them because they are not signed: click **More info** → **Run anyway**.

### Updates

The app asks GitHub for a newer version each time it starts. If there is one, an **Update to v…** button appears at the bottom of the window. Click it and the app downloads the new version, checks it against the SHA-256 that GitHub lists, closes, and opens again updated. **Check for updates** looks again at any time. Nothing is installed without your click. The app sends nothing about you or your files.

You can also run it from source or build the `.exe` yourself (see below).

## Usage

1. Start the app. It does not need administrator rights; run it as administrator only if you want to remove protected files. With a different administrator account it scans that account's AppData, not yours
2. Click **Scan** (F5). Results appear while the scan runs; the button turns into **Stop** (Esc) to end it early
3. Narrow the list with the filter box (Ctrl+F) the **All / Folders / Files** buttons or the age filter
4. Tick what you want to clean (Space ticks the highlighted rows, or use **Select all** / **Select none**)
5. Click **Move to Recycle Bin** (Del). Tick **Delete permanently** to skip the Recycle Bin, for items it refuses (very large or very long paths). **Stop** (Esc) ends a delete early

⚠️ **Warning**: with **Delete permanently** ticked, items cannot be restored.

## Running from source

Needs Windows 10 or 11 and Python 3 on the `PATH`.

Double-click `run.bat`. The first run creates a `venv\` folder inside the project and installs the dependencies there (`PySide6`, `humanize`), so nothing is installed into your system Python. Later runs reuse it. The app starts without a console window, and the `run.bat` window closes once it is up. Delete `venv\` to remove everything.

## Building the .exe

1. Create `venv\` once, with `run.bat` or `setup.bat`
2. Run `build.bat`. It installs PyInstaller into `venv\` if needed and builds a single windowed file, `dist\AppDataCleaner.exe`, with the app icon

`build_simple.bat` runs `build_app.py` instead, which builds the same single file and also leaves out unused modules.

To build the setup as well, install [Inno Setup](https://jrsoftware.org/isdl.php) 6.3 or newer and run `python tools/build_setup.py` after building the `.exe`. It makes `dist\AppDataCleaner-Setup.exe` from `installer\setup.iss`.

### Publishing a release

The tag sets the version shown in the window and in the exe's properties. For your own builds, set it with `python tools/set_version.py 1.2.0`.

Push a version tag and GitHub builds the `.exe` and the setup and publishes them as a release. Installed copies offer the update once the setup is attached:

```
git tag v1.1.0
git push origin v1.1.0
```

Or, from the GitHub website or app: **Releases** → **Draft a new release**, type a new tag such as `v1.1.0`, and publish. Both files are attached a few minutes later.

The workflow is `.github/workflows/release.yml`. It runs the same PyInstaller command as `build.bat`. Pull requests build both files too, and install, update and uninstall the app for real (`tests/e2e/`), so a broken build shows up before you tag; those copies are under the run's **Artifacts** and are not released.

## Development

```
venv\Scripts\python -m pip install pytest
venv\Scripts\python -m pytest tests                  # unit tests + window smoke test
venv\Scripts\python tools/scan_benchmark.py          # speed and coverage on a fake AppData
venv\Scripts\python tools/scan_benchmark.py --real   # timing on this PC's AppData (read only)
venv\Scripts\python tools/make_icon.py               # regenerate icon.ico and icon.png (needs Pillow)
```

| File | What it does |
| --- | --- |
| `appdata_cleaner.py` | The window: results table, filter, delete, icon |
| `scanner.py` | Walks the AppData folders and decides what is junk |
| `cleaner.py` | Deletes items: Temp handling, files in use, what is left |
| `recyclebin.py` | Recycle Bin through the Windows API, refusing what can't be recycled |
| `fsinfo.py` | Fast folder listing and on-disk sizes (Windows API, with an `os.scandir` fallback) |
| `updater.py` | Finds, downloads, verifies and starts updates |
| `installer/setup.iss` | The Windows setup (Inno Setup) |
| `theme.py` | Light/dark Windows 11 style and accent colour |
| `tests/` | Unit tests and a window smoke test |
| `version.py` | The app version |
| `tools/` | Scan benchmark, icon generator, version setter, setup builder |

GitHub Actions runs the tests (`.github/workflows/ci.yml`) on Windows and Linux for every pull request and every push to `master`. A pull request can only be trusted once its checks are green.
