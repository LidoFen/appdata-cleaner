"""Find junk in AppData folders: cache, temp, logs, crash dumps.

Pure Python, no Qt, so it can be tested and benchmarked on its own.

What counts as junk:
  * a folder whose name is a junk word ("Cache", "GPUCache", "Code Cache",
    "Temp", "TempState", "logs", "tmp", "CrashDumps", "Crash Reports", ...).
    The whole folder is reported once, with everything inside it.
  * a loose file with a junk extension (.log, .dmp, .tmp, ...) that is not
    already inside a junk folder.

How it walks:
  * never follows symlinks, junctions or other reparse points, so nothing is
    counted twice and link loops cannot trap it (it also avoids triggering
    downloads of OneDrive placeholders);
  * any OS error on one folder or file is counted and skipped, never stops
    the scan;
  * uses extended-length paths on Windows, so paths over 260 characters work;
  * uses os.scandir, whose entries already carry file type and (on Windows)
    size, so most files cost no extra system call.
"""

import fnmatch
import os
import queue
import re
import stat
import threading
import time
from dataclasses import dataclass, field

IS_WINDOWS = os.name == "nt"
_LONG_PREFIX = "\\\\?\\"

# Words that, as a whole word of a folder name, mark the folder as junk.
JUNK_WORDS = {
    "cache", "caches", "cachestorage",
    "temp", "tmp", "temporary",
    "crash", "crashes", "crashdumps", "crashpad",
    "dump", "dumps", "minidump", "minidumps",
    "log", "logs",
    "pending",
}
# Folder names ending in one of these are junk too (GPUCache, D3DSCache,
# INetCache, ShaderCache, DawnCache...).
JUNK_SUFFIXES = ("cache",)

# Folders that look like junk by name but hold real data. They are still
# reported, with their size, but carry a warning so the user knows deleting
# them breaks something. Matched against the end of the path,
# case-insensitively, with "*" standing for one folder name.
RISKY_PATHS = [
    (("packages", "pythonsoftwarefoundation.python.*", "localcache"),
     "Not a real cache: Microsoft Store Python keeps installed pip packages here. "
     "Deleting it breaks that Python."),
]

JUNK_FILE_EXTENSIONS = {".log", ".dmp", ".mdmp", ".hdmp", ".tmp", ".temp"}

_WORD_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")


def name_words(name: str):
    """Split 'GPUCache' / 'Code Cache' / 'Cache_Data' / 'TempState' into words."""
    return [w.lower() for w in _WORD_RE.findall(name)]


def is_junk_dir_name(name: str) -> bool:
    lower = name.lower()
    if lower.endswith(JUNK_SUFFIXES):
        return True
    return any(w in JUNK_WORDS for w in name_words(name))


def risk_warning(path: str) -> str:
    """Why deleting this path is risky, or "" if there is no known risk."""
    parts = [p.lower() for p in re.split(r"[\\/]+", path.rstrip("\\/"))]
    for pattern, warning in RISKY_PATHS:
        tail = parts[-len(pattern):]
        if len(tail) == len(pattern) and all(
            fnmatch.fnmatchcase(part, pat) for part, pat in zip(tail, pattern)
        ):
            return warning
    return ""


def is_junk_file_name(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in JUNK_FILE_EXTENSIONS


def to_long_path(path: str) -> str:
    """Add the Windows extended-length prefix so long paths work."""
    if not IS_WINDOWS or path.startswith(_LONG_PREFIX):
        return path
    return _LONG_PREFIX + os.path.abspath(path)


def to_display_path(path: str) -> str:
    return path[len(_LONG_PREFIX):] if path.startswith(_LONG_PREFIX) else path


def _is_link(entry: os.DirEntry) -> bool:
    """True for symlinks, junctions and any other reparse point."""
    try:
        if entry.is_symlink():
            return True
        if hasattr(entry, "is_junction") and entry.is_junction():
            return True
        if IS_WINDOWS:
            attrs = entry.stat(follow_symlinks=False).st_file_attributes
            return bool(attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True  # can't tell, so don't follow it
    return False


@dataclass
class Item:
    path: str  # display path (no \\?\ prefix)
    size: int
    kind: str  # "dir" or "file"
    files: int = 1
    warning: str = ""  # set when deleting this would break something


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

    def __init__(self, bases, max_depth=0, stop_event=None):
        self.bases = [to_long_path(b) for b in bases if b]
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
        if self.stop_event.is_set():
            return to_descend
        self._current = path
        try:
            entries = os.scandir(path)
        except OSError:
            self.stats.add(errors=1)
            return to_descend
        self.stats.add(dirs_scanned=1)
        with entries:
            while True:
                try:
                    entry = next(entries)
                except StopIteration:
                    break
                except OSError:
                    self.stats.add(errors=1)
                    break
                try:
                    if _is_link(entry):
                        self.stats.add(links_skipped=1)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if is_junk_dir_name(entry.name):
                            size, files = self.dir_size(entry.path)
                            if size > 0:
                                out.put(Item(to_display_path(entry.path), size, "dir", files,
                                             risk_warning(entry.path)))
                        elif self.max_depth <= 0 or depth + 1 <= self.max_depth:
                            to_descend.append(entry.path)
                    elif is_junk_file_name(entry.name):
                        size = entry.stat(follow_symlinks=False).st_size
                        if size > 0:
                            out.put(Item(to_display_path(entry.path), size, "file"))
                except OSError:
                    self.stats.add(errors=1)
        return to_descend

    def dir_size(self, top):
        """Total bytes and file count under top, without following links."""
        total = files = 0
        stack = [top]
        while stack and not self.stop_event.is_set():
            path = stack.pop()
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        try:
                            if _is_link(entry):
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(entry.path)
                            else:
                                total += entry.stat(follow_symlinks=False).st_size
                                files += 1
                        except OSError:
                            self.stats.add(errors=1)
            except OSError:
                self.stats.add(errors=1)
        return total, files


def default_bases():
    """Roaming, Local and LocalLow for the current user."""
    roaming = os.environ.get("APPDATA")
    local = os.environ.get("LOCALAPPDATA")
    local_low = os.path.join(os.path.dirname(local), "LocalLow") if local else None
    return [b for b in (roaming, local, local_low) if b and os.path.isdir(b)]
