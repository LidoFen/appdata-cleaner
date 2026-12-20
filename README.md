# AppData Cleaner

A simple GUI tool to clean up Windows AppData folders.

![Screenshot](.docs/screenshot.jpg)

## Features

- Scans AppData, LocalAppData, and LocalLow folders, at any depth (browser caches live 5+ levels down)
- Finds cache, temp, log, crash report and dump folders (`Cache`, `GPUCache`, `Code Cache`, `Temp`, `logs`, `tmp`, `CrashDumps`, ...) by whole words, so `Templates` or `Reporter` are not flagged
- Finds loose junk files (`.log`, `.dmp`, `.tmp`, ...) outside junk folders
- Never follows symlinks or junctions, so nothing is counted twice and link loops can't trap the scan
- Keeps going past unreadable folders and paths longer than 260 characters
- Sizes are the space actually freed: bytes on disk (cluster rounding, compressed and sparse files), hard-linked files counted once where the OS reports them cheaply
- Records when anything inside each item last changed, so old caches stand out
- On Windows, lists folders with `FindFirstFileExW` in large-fetch mode (`fsinfo.py`); compare it with `os.scandir` via `tools/scan_benchmark.py --real`
- Shows each item's size, file count and when it last changed, with a filter and live totals
- Moves items to the Recycle Bin by default; permanent delete is opt-in
- Requires Administrator privileges

## Download

Download the latest release from: https://github.com/Hermesiss/appdata-cleaner/releases

## Usage

1. Run as Administrator
2. Click **Scan** (F5). Results appear while the scan runs, biggest first; **Stop** (Esc) ends it early
3. Narrow the list with the filter box (Ctrl+F) or the All / Folders / Files buttons
4. Tick what you want to clean (Space ticks the highlighted rows; right-click to open in File Explorer or copy the path)
5. Click **Move to Recycle Bin** (Del). Tick **Delete permanently** to skip the Recycle Bin, for items it refuses (very large or very long paths)

The window follows the Windows light/dark setting and accent colour. Set `APPDATA_CLEANER_THEME=light` or `dark` to force one.

⚠️ **Warning**: with **Delete permanently** ticked, items cannot be restored.

## Running from source

Right-click `run.bat` → **Run as administrator**. The first run creates a `venv\` folder inside the project and installs the dependencies there, so nothing is installed into your system Python. Delete `venv\` to remove them.

## Development

```
venv\Scripts\python -m pip install pytest
venv\Scripts\python -m pytest tests                  # unit tests + window smoke test
venv\Scripts\python tools/scan_benchmark.py          # speed and coverage on a fake AppData
venv\Scripts\python tools/scan_benchmark.py --real   # timing on this PC's AppData (read only)
```
