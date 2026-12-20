# AppData Cleaner

[![CI](https://github.com/LidoFen/appdata-cleaner/actions/workflows/ci.yml/badge.svg)](https://github.com/LidoFen/appdata-cleaner/actions/workflows/ci.yml)

A Windows tool that finds the cache, temp, log and crash-dump junk that apps leave in your AppData folders, shows how much space each item really takes, and lets you clean it up.

![Screenshot](.docs/screenshot.jpg)

## Features

### Scanning

- Scans the Roaming, Local and LocalLow AppData folders at any depth by default (browser caches live 5+ levels down). **Search depth** can limit it, and the app remembers your choice
- Finds cache, temp, log, crash report and dump folders (`Cache`, `GPUCache`, `Code Cache`, `Temp`, `logs`, `tmp`, `CrashDumps`, ...) by whole words, so `Templates` or `Reporter` are not flagged
- Finds loose junk files (`.log`, `.dmp`, `.mdmp`, `.hdmp`, `.tmp`, `.temp`) outside junk folders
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
- Filter box and **All / Folders / Files** buttons to narrow the list
- Right-click menu: show in File Explorer, copy path, tick or untick the selected rows
- Moves items to the Recycle Bin by default; permanent delete is opt-in
- Its own icon in the title bar, taskbar and the built `.exe`

## Download

Get `AppDataCleaner.exe` from the [latest release](https://github.com/LidoFen/appdata-cleaner/releases/latest). It is a single file: no install and no Python needed. Right-click it → **Run as administrator**.

Windows SmartScreen may warn about it because the file is not signed: click **More info** → **Run anyway**.

You can also run it from source or build the `.exe` yourself (see below).

## Usage

1. Run as Administrator (the app asks for it and closes otherwise)
2. Click **Scan** (F5). Results appear while the scan runs; the button turns into **Stop** (Esc) to end it early
3. Narrow the list with the filter box (Ctrl+F) or the **All / Folders / Files** buttons
4. Tick what you want to clean (Space ticks the highlighted rows, or use **Select all** / **Select none**)
5. Click **Move to Recycle Bin** (Del). Tick **Delete permanently** to skip the Recycle Bin, for items it refuses (very large or very long paths)

⚠️ **Warning**: with **Delete permanently** ticked, items cannot be restored.

## Running from source

Needs Windows 10 or 11 and Python 3 on the `PATH`.

Right-click `run.bat` → **Run as administrator**. The first run creates a `venv\` folder inside the project and installs the dependencies there (`PySide6`, `humanize`), so nothing is installed into your system Python. Later runs reuse it. The app starts without a console window, and the `run.bat` window closes once it is up. Delete `venv\` to remove everything.

## Building the .exe

1. Create `venv\` once, with `run.bat` or `setup.bat`
2. Run `build.bat`. It installs PyInstaller into `venv\` if needed and builds a single windowed file, `dist\AppDataCleaner.exe`, with the app icon

`build_simple.bat` runs `build_app.py` instead, which builds the same single file and also adds the version info from `version_info.txt` and leaves out unused modules.

### Publishing a release

Push a version tag and GitHub builds the `.exe` and publishes it as a release:

```
git tag v1.1.0
git push origin v1.1.0
```

Or, from the GitHub website or app: **Releases** → **Draft a new release**, type a new tag such as `v1.1.0`, and publish. The `.exe` is attached a few minutes later.

The workflow is `.github/workflows/release.yml`. It runs the same PyInstaller command as `build.bat`. Pull requests build the `.exe` too, so a broken build shows up before you tag; that copy is under the run's **Artifacts** and is not released.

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
| `fsinfo.py` | Fast folder listing and on-disk sizes (Windows API, with an `os.scandir` fallback) |
| `theme.py` | Light/dark Windows 11 style and accent colour |
| `tests/` | Unit tests and a window smoke test |
| `tools/` | Scan benchmark and icon generator |

GitHub Actions runs the tests (`.github/workflows/ci.yml`) on Windows and Linux for every pull request and every push to `master`. A pull request can only be trusted once its checks are green.
