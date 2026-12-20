# AppData Cleaner

A simple GUI tool to clean up Windows AppData folders.

![Screenshot](.docs/screenshot.jpg)

## Features

- Scans AppData, LocalAppData, and LocalLow folders, at any depth (browser caches live 5+ levels down)
- Finds cache, temp, log, crash report and dump folders (`Cache`, `GPUCache`, `Code Cache`, `Temp`, `logs`, `tmp`, `CrashDumps`, ...) by whole words, so `Templates` or `Reporter` are not flagged
- Finds loose junk files (`.log`, `.dmp`, `.tmp`, ...) outside junk folders
- Never follows symlinks or junctions, so nothing is counted twice and link loops can't trap the scan
- Keeps going past unreadable folders and paths longer than 260 characters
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

## Development

```
pip install -r requirements.txt pytest
python -m pytest tests                  # unit tests + window smoke test
python tools/scan_benchmark.py          # speed and coverage on a fake AppData
python tools/scan_benchmark.py --real   # timing on this PC's AppData (read only)
```
