"""Measure how fast the AppData scan is and what it misses.

Two modes:

  Fixture mode (default): builds a fake AppData tree with known junk and known
  traps, runs the app's ScanWorker on it, and reports time, junk bytes found
  versus expected, missed items and false positives.

      python tools/scan_benchmark.py

  Real mode: runs the scan on the real AppData folders of this PC and reports
  time and totals only (no ground truth). Nothing is deleted.

      python tools/scan_benchmark.py --real

Use --depth N to set the scan depth (default 0, unlimited, as in the app),
--noise N for the number of bulk files, --no-links to leave out link traps,
and --keep to keep the fixture folder for inspection.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt  # noqa: E402

import appdata_cleaner  # noqa: E402

KB = 1024

# (relative path, size in bytes, is_junk)
# Files are created with the given size. is_junk marks what a cleaner should
# report. Paths ending in "/" are empty directories.
FIXTURE_FILES = [
    # Plain app data that must never be reported
    ("Roaming/SomeApp/settings.json", 4 * KB, False),
    ("Roaming/SomeApp/profiles/main.db", 64 * KB, False),
    ("Roaming/Microsoft/Windows/Templates/letter.dotx", 32 * KB, False),
    ("Roaming/Microsoft/Windows/Start Menu/Programs/app.lnk", 2 * KB, False),
    ("Local/Packages/SomeUwpApp/Settings/settings.dat", 8 * KB, False),
    ("Local/SomeGame/Saves/slot1.sav", 128 * KB, False),
    ("Local/Contemporary/doc.txt", 4 * KB, False),  # contains "temp"
    ("Local/Reporter/data.bin", 4 * KB, False),  # contains "report"
    # Shallow junk the current scan already finds
    ("Local/Temp/setup123/installer.msi", 512 * KB, True),
    ("Local/SomeApp/cache/blob1", 256 * KB, True),
    ("Roaming/discord/Cache/Cache_Data/data_0", 256 * KB, True),
    ("LocalLow/Unity/Crashes/crash1.dmp", 300 * KB, True),
    # Deep browser-style junk (below the default depth of 3)
    ("Local/Google/Chrome/User Data/Default/Cache/Cache_Data/f_000001", 512 * KB, True),
    ("Local/Google/Chrome/User Data/Default/Code Cache/js/index", 128 * KB, True),
    ("Local/Google/Chrome/User Data/Default/GPUCache/data_1", 64 * KB, True),
    ("Local/Microsoft/Edge/User Data/Default/Service Worker/CacheStorage/a", 256 * KB, True),
    ("Roaming/Code/User/workspaceStorage/abc/state.vscdb", 16 * KB, False),
    ("Roaming/Code/logs/20261201/main.log", 64 * KB, True),
    # Junk with names the keyword list does not cover
    ("Local/SomeTool/logs/tool.log", 96 * KB, True),
    ("Local/SomeTool/tmp/chunk.part", 96 * KB, True),
    ("Local/CrashDumps/app.exe.1234.dmp", 400 * KB, True),
    # Loose junk files outside junk folders
    ("Local/SomeTool/debug.log", 48 * KB, True),
    ("Local/AnotherApp/minidump.dmp", 200 * KB, True),
    ("Roaming/AnotherApp/upload.tmp", 32 * KB, True),
    ("Local/SomeGame/Saves/old.log", 8 * KB, True),
]

# Directory symlinks/junctions to create: (link path, target path)
FIXTURE_LINKS = [
    # A link pointing back up the tree: following it repeats folders forever
    ("Local/SomeTool/loop", "Local"),
    # A link to a junk folder: following it double-counts its size
    ("Roaming/discord/cache_link", "Roaming/discord/Cache"),
]


def build_noise(root: Path, count: int, expected: dict) -> None:
    """Add bulk so timings mean something: normal app files plus one big cache."""
    for i in range(count):
        app = f"Local/NoiseApp{i % 50}/data/sub{i % 7}/file{i}.dat"
        p = root / app
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\0" * 512)
        if i % 4 == 0:
            rel = f"Local/NoiseApp{i % 50}/User Data/Default/Cache/f_{i}"
            q = root / rel
            q.parent.mkdir(parents=True, exist_ok=True)
            q.write_bytes(b"\0" * 1024)
            expected[rel] = 1024


def build_fixture(root: Path, noise: int = 0, no_links: bool = False) -> dict:
    expected = {}
    build_noise(root, noise, expected)
    for rel, size, junk in FIXTURE_FILES:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(b"\0" * size)
        if junk:
            expected[rel] = size
    links_made = 0
    for link, target in ([] if no_links else FIXTURE_LINKS):
        try:
            os.symlink(root / target, root / link, target_is_directory=True)
            links_made += 1
        except OSError as exc:
            print(f"  (could not create link {link}: {exc})")
    return {"expected": expected, "links_made": links_made}


def run_scan(bases, depth):
    worker = appdata_cleaner.ScanWorker(bases, depth)
    found = []
    stats = {"current_path_signals": 0, "progress_signals": 0, "finished": False}
    if hasattr(worker, "items_found"):  # batched API
        worker.items_found.connect(
            lambda batch: found.extend((b[0], int(b[2])) for b in batch), Qt.DirectConnection
        )
    else:  # original one-signal-per-folder API
        worker.folder_found.connect(
            lambda path, _h, size: found.append((path, int(size))), Qt.DirectConnection
        )
    worker.current_path.connect(
        lambda _p: stats.__setitem__("current_path_signals", stats["current_path_signals"] + 1),
        Qt.DirectConnection,
    )
    worker.progress.connect(
        lambda _n: stats.__setitem__("progress_signals", stats["progress_signals"] + 1),
        Qt.DirectConnection,
    )
    worker.finished.connect(lambda _n: stats.__setitem__("finished", True), Qt.DirectConnection)

    error = None
    sys.setrecursionlimit(10000)
    t0 = time.perf_counter()
    try:
        worker.run()  # synchronous, same thread
    except BaseException as exc:  # noqa: BLE001 - we want to report anything
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.perf_counter() - t0
    return found, stats, elapsed, error


def covered(rel_file: str, found_paths) -> bool:
    for fp in found_paths:
        fp = fp.rstrip("/")
        if rel_file == fp or rel_file.startswith(fp + "/"):
            return True
    return False


def fixture_mode(args):
    tmp = Path(tempfile.mkdtemp(prefix="appdata_fixture_"))
    try:
        info = build_fixture(tmp, args.noise, args.no_links)
        expected = info["expected"]
        bases = [str(tmp / b) for b in ("Roaming", "Local", "LocalLow")]
        found, stats, elapsed, error = run_scan(bases, args.depth)

        rel_found = []
        for path, size in found:
            # The real location, so items reached through links are recognised
            rel = Path(path).resolve().relative_to(tmp.resolve()).as_posix()
            rel_found.append((Path(path).relative_to(tmp).as_posix(), rel, size))

        # Coverage is judged on the real location so links don't count twice
        real_paths = [r for _, r, _ in rel_found]
        missed = {f: s for f, s in expected.items() if not covered(f, real_paths)}
        reported_bytes = sum(s for *_, s in rel_found)
        expected_bytes = sum(expected.values())
        found_bytes = expected_bytes - sum(missed.values())
        false_pos = sorted({
            real for real in real_paths
            if not any(covered(f, [real]) or covered(real, [f]) for f in expected)
        })
        duplicates = len(real_paths) - len(set(real_paths))

        report = {
            "depth": args.depth,
        "noise_files": args.noise,
            "links_created": info["links_made"],
            "scan_error": error,
            "finished_signal": stats["finished"],
            "seconds": round(elapsed, 4),
            "items_reported": len(found),
            "junk_files_expected": len(expected),
            "junk_files_missed": len(missed),
            "junk_bytes_expected": expected_bytes,
            "junk_bytes_found": found_bytes,
            "coverage_pct": round(100 * found_bytes / expected_bytes, 1),
            "bytes_reported_total": reported_bytes,
            "duplicate_reports": duplicates,
            "false_positives": false_pos,
            "missed": sorted(missed),
            "gui_signals_current_path": stats["current_path_signals"],
        }
        print(json.dumps(report, indent=2) if args.json else format_report(report))
        return report
    finally:
        if args.keep:
            print(f"Fixture kept at {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def format_report(r) -> str:
    lines = [
        f"Depth {r['depth']} | {r['noise_files']} noise files | {r['seconds']} s | scan error: {r['scan_error'] or 'none'}"
        f" | finished signal: {r['finished_signal']}",
        f"Junk found: {r['junk_bytes_found'] // KB} KB of {r['junk_bytes_expected'] // KB} KB"
        f" ({r['coverage_pct']}%), {r['junk_files_missed']} of {r['junk_files_expected']} junk files missed",
        f"Reported {r['items_reported']} items totalling {r['bytes_reported_total'] // KB} KB,"
        f" {r['duplicate_reports']} of them repeats reached through links",
        f"GUI 'current path' signals: {r['gui_signals_current_path']}",
        "False positives: " + (", ".join(r["false_positives"]) or "none"),
        "Missed:",
    ]
    missed = r["missed"]
    lines += [f"  - {m}" for m in missed[:20]] or ["  none"]
    if len(missed) > 20:
        lines.append(f"  ... and {len(missed) - 20} more")
    return "\n".join(lines)


def real_mode(args):
    """Scan the real AppData with each listing backend, read only."""
    import fsinfo
    from scanner import Scanner, default_bases

    bases = default_bases()
    if not bases:
        sys.exit("No AppData folders found (this mode is for Windows).")
    backends = ["scandir", "win32"] if fsinfo.IS_WINDOWS else ["scandir"]
    if args.listing != "both":
        backends = [args.listing]
    mib = 1024 ** 2
    runs = {}
    # Two rounds, alternating, so neither backend gets all the warm cache
    for _round in range(2 if len(backends) > 1 else 1):
        for backend in backends:
            items = []
            scanner = Scanner(bases, args.depth, listing=backend)
            stats = scanner.scan(items.append)
            best = runs.get(backend)
            if best is None or stats.seconds < best[0]:
                runs[backend] = (stats.seconds, items, stats, scanner.listing)
    for backend, (secs, items, stats, used) in runs.items():
        disk = sum(i.size for i in items)
        apparent = sum(i.apparent_size for i in items)
        print(f"[{used}] depth {args.depth or 'unlimited'} | {secs:.2f} s | {len(items)} items | "
              f"{disk / mib:,.1f} MiB on disk ({apparent / mib:,.1f} MiB file sizes) | "
              f"{stats.dirs_scanned} folders, {stats.errors} unreadable, {stats.links_skipped} links skipped")
    if len(runs) == 2:
        a, b = (sorted((i.path, i.apparent_size) for i in runs[k][1]) for k in backends)
        print("Both listings found the same items." if a == b else
              "WARNING: the two listings disagree; please report this.")
    secs, items, _stats, _used = min(runs.values(), key=lambda r: r[0])
    now = time.time()
    print(f"Largest {args.top} items:")
    for i in sorted(items, key=lambda i: -i.size)[: args.top]:
        age = (now - i.newest_mtime) / 86400 if i.newest_mtime else 0
        print(f"  {i.size / mib:9.1f} MiB  {age:6.0f} days  {i.path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--real", action="store_true", help="scan this PC's AppData (read only)")
    ap.add_argument("--depth", type=int, default=0, help="scan depth, 0 = unlimited (default, as in the app)")
    ap.add_argument("--noise", type=int, default=20000,
                    help="extra files for timing (default 20000, 0 for the bare fixture)")
    ap.add_argument("--no-links", action="store_true",
                    help="leave out the link traps (for a fair speed comparison)")
    ap.add_argument("--keep", action="store_true", help="keep the fixture folder")
    ap.add_argument("--json", action="store_true", help="print the fixture report as JSON")
    ap.add_argument("--listing", choices=["both", "scandir", "win32"], default="both",
                    help="real mode: which folder-listing method(s) to time (default both)")
    ap.add_argument("--top", type=int, default=15, help="largest items to list in real mode")
    args = ap.parse_args()
    real_mode(args) if args.real else fixture_mode(args)


if __name__ == "__main__":
    main()
