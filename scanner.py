"""Find junk in AppData folders: cache, temp, logs, crash dumps.

Pure Python, no Qt, so it can be tested and benchmarked on its own.

What counts as junk:
  * a folder whose name is a junk word ("Cache", "GPUCache", "Code Cache",
    "Temp", "TempState", "logs", "tmp", "CrashDumps", "Crash Reports", ...).
    The whole folder is reported once, with everything inside it.
  * a loose file with a junk extension (.log, .dmp, .tmp, ...), or an old
    numbered or packed copy of one (app.log.1, app.log.old, app.log.gz), that
    is not already inside a junk folder.

Some databases keep their newest data in files that end in .log. Those are
listed like any other file, but marked with Item.caution.

How it walks:
  * never follows symlinks, junctions or other reparse points, so nothing is
    counted twice and link loops cannot trap it (it also avoids triggering
    downloads of OneDrive placeholders);
  * any OS error on one folder or file is counted and skipped, never stops
    the scan;
  * uses extended-length paths on Windows, so paths over 260 characters work;
  * on Windows lists folders with FindFirstFileExW in large-fetch mode
    (see fsinfo.py), elsewhere with os.scandir.

Sizes are the space really freed: bytes on disk (cluster rounding,
compressed and sparse files), with hard-linked files counted once where
the platform reports links cheaply. Each item also carries its logical
size and the time anything inside it last changed.
"""

import os
import queue
import re
import threading
import time

import fsinfo
from dataclasses import dataclass, field

IS_WINDOWS = os.name == "nt"
_LONG_PREFIX = "\\\\?\\"

# Words that, as a whole word of a folder name, mark the folder as junk.
JUNK_WORDS = {
    "cache", "caches", "cached", "cachestorage",
    "temp", "tmp", "temporary",
    "crash", "crashes", "crashdumps", "crashpad",
    "dump", "dumps", "minidump", "minidumps",
    "log", "logs",
    "pending",
}
# Folder names ending in one of these are junk too (GPUCache, D3DSCache,
# INetCache, ShaderCache, DawnCache...).
JUNK_SUFFIXES = ("cache",)

JUNK_FILE_EXTENSIONS = {".log", ".dmp", ".mdmp", ".hdmp", ".tmp", ".temp"}

# What log rotation adds after the real extension: app.log.1, app.log.old,
# app.log.2026-12-31, app.log.3.gz
_ROTATED_RE = re.compile(
    r"\.(?:log|dmp|mdmp|hdmp|tmp|temp)(?:\.(?:\d[\d._-]*|old|bak|prev|previous|gz|zip|bz2|xz|zst|7z))+$",
    re.IGNORECASE)

# Database journals named .log. They hold data the app saved recently, not
# messages. Recognised by the files next to them, not by which app it is:
#   LevelDB (Chromium, Electron, ...): 000003.log beside CURRENT and MANIFEST-*
#   ESE / Jet Blue (Windows apps):     edb.log, V0100012.log beside *.chk or *.jrs
_LEVELDB_LOG_RE = re.compile(r"\d{6,}\.log", re.IGNORECASE)
_ESE_LOG_RE = re.compile(r"[a-z][a-z0-9]{2}(?:[0-9a-f]{5}|[0-9a-f]{8}|tmp)?\.log", re.IGNORECASE)

_WORD_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def name_words(name: str):
    """Split 'GPUCache' / 'Code Cache' / 'Cache_Data' / 'TempState' into words."""
    return [w.lower() for w in _WORD_RE.findall(name)]


def is_junk_dir_name(name: str) -> bool:
    lower = name.lower()
    if lower.endswith(JUNK_SUFFIXES):
        return True
    return any(w in JUNK_WORDS for w in name_words(name))


def is_junk_file_name(name: str) -> bool:
    dot = name.rfind(".")  # same rule as os.path.splitext, but cheaper
    if dot <= 0:
        return False
    if name[dot:].lower() in JUNK_FILE_EXTENSIONS:
        return True
    # cheap test first: this runs for every file in AppData
    return name.find(".", 1) < dot and _ROTATED_RE.search(name, 1) is not None


def database_logs(log_names, all_names):
    """Which of the .log files in one folder are a database's journal."""
    names = [n.lower() for n in all_names]
    found = set()
    if "current" in names and any(n.startswith("manifest-") for n in names):
        found.update(n for n in log_names if _LEVELDB_LOG_RE.fullmatch(n))
    if any(n.endswith((".chk", ".jrs")) for n in names):
        found.update(n for n in log_names if _ESE_LOG_RE.fullmatch(n))
    return found


def to_long_path(path: str) -> str:
    """Add the Windows extended-length prefix so long paths work."""
    if not IS_WINDOWS or path.startswith(_LONG_PREFIX):
        return path
    return _LONG_PREFIX + os.path.abspath(path)


def to_display_path(path: str) -> str:
    return path[len(_LONG_PREFIX):] if path.startswith(_LONG_PREFIX) else path


@dataclass
class Item:
    path: str  # display path (no \\?\ prefix)
    size: int  # space freed by deleting it: bytes on disk, hard links counted once
    kind: str  # "dir" or "file"
    files: int = 1
    apparent_size: int = 0  # sum of logical file sizes (what file properties show)
    newest_mtime: float = 0.0  # last change of anything inside, seconds since epoch
    caution: bool = False  # a database's journal: deleting it can lose app data


@dataclass
class ScanStats:
    dirs_scanned: int = 0
    errors: int = 0
    links_skipped: int = 0
    items: int = 0
    bytes: int = 0
    seconds: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, **counts):
        with self._lock:
            for k, v in counts.items():
                setattr(self, k, getattr(self, k) + v)


class Scanner:
    """Walk the given base folders and report junk items.

    max_depth: 0 means unlimited; otherwise folders deeper than this many
    levels below a base folder are not opened (a junk folder found at the
    limit is still measured in full).
    """

    def __init__(self, bases, max_depth=0, stop_event=None, listing="auto"):
        self.bases = [to_long_path(b) for b in bases if b]
        # "auto": Windows' own large-fetch listing on Windows, os.scandir elsewhere
        self.listing, self._list_dir = fsinfo.pick_backend(listing)
        self._seen_links = set()  # hard-linked files already counted
        self.max_depth = max_depth
        self.stop_event = stop_event or threading.Event()
        self.stats = ScanStats()
        self._current = ""

    # -- public -----------------------------------------------------------
    def scan(self, on_item, on_progress=None, progress_interval=0.1):
        """Run the scan in the calling thread.

        on_item(Item) is called for each junk item; on_progress(path, stats)
        at most every progress_interval seconds. (Worker threads were tried
        and measured up to 20x slower: they fight over Python's GIL.)
        """
        t0 = time.perf_counter()
        out = queue.Queue()
        self._scan_sequential(out, on_item, on_progress, progress_interval)
        self.stats.seconds = time.perf_counter() - t0
        return self.stats

    def stop(self):
        self.stop_event.set()

    # -- internals --------------------------------------------------------
    def _scan_sequential(self, out, on_item, on_progress, progress_interval):
        last = 0.0

        def tick():
            nonlocal last
            self._drain(out, on_item)
            now = time.perf_counter()
            if on_progress and now - last >= progress_interval:
                on_progress(to_display_path(self._current), self.stats)
                last = now

        for base in self.bases:
            for sub in self._scan_dir(base, 0, out):
                self._walk(sub, 1, out, tick)
        self._drain(out, on_item)

    def _drain(self, out, on_item):
        while True:
            try:
                item = out.get_nowait()
            except queue.Empty:
                return
            self.stats.add(items=1, bytes=item.size)
            on_item(item)

    def _walk(self, top, depth, out, tick=None):
        stack = [(top, depth)]
        while stack and not self.stop_event.is_set():
            path, d = stack.pop()
            for sub in self._scan_dir(path, d, out):
                stack.append((sub, d + 1))
            if tick:
                tick()

    def _scan_dir(self, path, depth, out):
        """Report junk directly inside path; return sub-folders to descend."""
        to_descend = []
        names, loose = [], []  # files here; junk ones wait until all names are known
        if self.stop_event.is_set():
            return to_descend
        self._current = path
        try:
            for name, full, kind, size, disk, mtime, key in self._list_dir(path, is_junk_file_name):
                if kind == fsinfo.LINK:
                    self.stats.add(links_skipped=1)
                elif kind == fsinfo.ERROR:
                    self.stats.add(errors=1)
                elif kind == fsinfo.DIR:
                    if is_junk_dir_name(name):
                        item = self.measure_dir(full)
                        if item.apparent_size > 0:
                            out.put(item)
                    elif self.max_depth <= 0 or depth + 1 <= self.max_depth:
                        to_descend.append(full)
                else:
                    names.append(name)
                    if size and is_junk_file_name(name) and self._first_time(key):
                        loose.append((name, Item(to_display_path(full), disk, "file", 1, size, mtime)))
        except OSError:
            self.stats.add(errors=1)
        if loose:
            risky = database_logs([n for n, _ in loose], names)
            for name, item in loose:
                item.caution = name in risky
                out.put(item)
        self.stats.add(dirs_scanned=1)
        return to_descend

    def _first_time(self, link_key):
        """False if this hard-linked file was already counted."""
        if link_key is None:
            return True
        if link_key in self._seen_links:
            return False
        self._seen_links.add(link_key)
        return True

    def measure_dir(self, top):
        """Item for a junk folder: disk size, logical size, file count, age."""
        disk_total = apparent = files = 0
        newest = 0.0
        stack = [top]
        list_dir = self._list_dir
        while stack and not self.stop_event.is_set():
            path = stack.pop()
            try:
                for _n, full, kind, size, disk, mtime, key in list_dir(path):
                    if kind == fsinfo.FILE:
                        files += 1
                        apparent += size
                        if mtime > newest:
                            newest = mtime
                        if key is None or self._first_time(key):
                            disk_total += disk
                    elif kind == fsinfo.DIR:
                        stack.append(full)
                    elif kind == fsinfo.ERROR:
                        self.stats.add(errors=1)
            except OSError:
                self.stats.add(errors=1)
        return Item(to_display_path(top), disk_total, "dir", files, apparent, newest)

    def measure_file(self, path):
        """Item for one file, or None if it is gone."""
        folder, wanted = os.path.split(path)
        for name, full, kind, size, disk, mtime, _k in self._list_dir(folder, lambda n: n == wanted):
            if name == wanted and kind == fsinfo.FILE:
                return Item(to_display_path(full), disk, "file", 1, size, mtime)
        return None

    def dir_size(self, top):
        """Disk bytes and file count under top (kept for callers of the old API)."""
        item = self.measure_dir(top)
        return item.size, item.files


def default_bases():
    """Roaming, Local and LocalLow for the current user."""
    roaming = os.environ.get("APPDATA")
    local = os.environ.get("LOCALAPPDATA")
    local_low = os.path.join(os.path.dirname(local), "LocalLow") if local else None
    return [b for b in (roaming, local, local_low) if b and os.path.isdir(b)]
