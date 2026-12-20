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
- Shows sizes and allows selective deletion
- Requires Administrator privileges

## Download

Download the latest release from: https://github.com/Hermesiss/appdata-cleaner/releases

## Usage

1. Run as Administrator
2. Click "Scan" to find junk folders
3. Select folders you want to delete
4. Click "Delete Selected"

⚠️ **Warning**: This tool permanently deletes folders. Use with caution.

## Running from source

Right-click `run.bat` → **Run as administrator**. The first run creates a `venv\` folder inside the project and installs the dependencies there, so nothing is installed into your system Python. Delete `venv\` to remove them.

## Development

```
venv\Scripts\python -m pip install pytest
venv\Scripts\python -m pytest tests                  # unit tests + window smoke test
venv\Scripts\python tools/scan_benchmark.py          # speed and coverage on a fake AppData
venv\Scripts\python tools/scan_benchmark.py --real   # timing on this PC's AppData (read only)
```
