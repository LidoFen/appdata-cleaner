"""Directory listing with the numbers a cleaner needs.

list_dir(path, stat_filter) yields one tuple per entry:

    (name, path, kind, size, disk_size, mtime, link_key)

kind       FILE, DIR, LINK (symlink/junction/any reparse point) or ERROR
size       logical file size in bytes
disk_size  space the file really takes on disk: rounded up to the cluster
           size, or the compressed size for compressed/sparse files
mtime      last write time, seconds since the epoch
link_key   (device, inode) for a file with more than one hard link, so it
           can be counted once; None otherwise or where it can't be known
           cheaply (Windows)

Two backends:
  * "scandir": os.scandir, works everywhere.
  * "win32":   FindFirstFileExW with FindExInfoBasic + FIND_FIRST_EX_LARGE_FETCH,
               which skips 8.3 short names and fetches entries in bigger
               batches. Windows only.
"""

import os
import stat as _stat

FILE, DIR, LINK, ERROR = 0, 1, 2, 3

IS_WINDOWS = os.name == "nt"

_ATTR_DIRECTORY = 0x10
_ATTR_SPARSE = 0x200
_ATTR_REPARSE = 0x400
_ATTR_COMPRESSED = 0x800
_EPOCH_DIFF = 11644473600  # seconds between 1601-01-01 and 1970-01-01


def _round_up(size, cluster):
    if size <= 0 or cluster <= 1:
        return max(size, 0)
    return -(-size // cluster) * cluster


# -- cluster size (Windows) -------------------------------------------------
_cluster_cache = {}


def _volume_root(path):
    p = path[4:] if path.startswith("\\\\?\\") else path
    drive = os.path.splitdrive(os.path.abspath(p))[0]
    return drive + "\\" if drive else None


def cluster_size(path):
    """Allocation unit of the volume holding path (1 where unknown)."""
    if not IS_WINDOWS:
        return 1
    root = _volume_root(path)
    if root in _cluster_cache:
        return _cluster_cache[root]
    size = 4096
    try:
        import ctypes
        from ctypes import wintypes
        spc, bps, nfc, tnc = (wintypes.DWORD() for _ in range(4))
        if ctypes.windll.kernel32.GetDiskFreeSpaceW(
            root, ctypes.byref(spc), ctypes.byref(bps), ctypes.byref(nfc), ctypes.byref(tnc)
        ):
            size = spc.value * bps.value or 4096
    except Exception:  # noqa: BLE001 - fall back to the NTFS default
        pass
    _cluster_cache[root] = size
    return size


def _compressed_size(path, fallback):
    """Real on-disk size of a compressed or sparse file (Windows)."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCompressedFileSizeW.restype = wintypes.DWORD
        high = wintypes.DWORD()
        low = k32.GetCompressedFileSizeW(path, ctypes.byref(high))
        if low == 0xFFFFFFFF and ctypes.get_last_error() != 0:
            return fallback
        return (high.value << 32) | low
    except Exception:  # noqa: BLE001
        return fallback


# -- scandir backend --------------------------------------------------------
def _entry_is_link(entry):
    if entry.is_symlink():
        return True
    if hasattr(entry, "is_junction") and entry.is_junction():
        return True
    if IS_WINDOWS:
        return bool(entry.stat(follow_symlinks=False).st_file_attributes & _ATTR_REPARSE)
    return False


def _disk_size(st, path, cluster):
    if hasattr(st, "st_blocks"):  # POSIX: exact
        return st.st_blocks * 512
    attrs = getattr(st, "st_file_attributes", 0)
    if attrs & (_ATTR_COMPRESSED | _ATTR_SPARSE):
        return _compressed_size(path, _round_up(st.st_size, cluster))
    return _round_up(st.st_size, cluster)


def list_dir_scandir(path, stat_filter=None):
    cluster = cluster_size(path)
    with os.scandir(path) as it:
        for e in it:
            try:
                if _entry_is_link(e):
                    yield (e.name, e.path, LINK, 0, 0, 0.0, None)
                elif e.is_dir(follow_symlinks=False):
                    yield (e.name, e.path, DIR, 0, 0, 0.0, None)
                elif stat_filter is not None and not stat_filter(e.name):
                    yield (e.name, e.path, FILE, None, None, None, None)
                else:
                    st = e.stat(follow_symlinks=False)
                    if not _stat.S_ISREG(st.st_mode) and not IS_WINDOWS:
                        continue  # sockets, fifos, devices
                    key = None
                    if getattr(st, "st_nlink", 1) > 1 and st.st_ino:
                        key = (st.st_dev, st.st_ino)
                    yield (e.name, e.path, FILE, st.st_size,
                           _disk_size(st, e.path, cluster), st.st_mtime, key)
            except OSError:
                yield (e.name, e.path, ERROR, 0, 0, 0.0, None)


# -- win32 backend ----------------------------------------------------------
_win32 = None


def _load_win32():
    global _win32
    if _win32 is None:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.FindFirstFileExW.argtypes = [
            wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.WIN32_FIND_DATAW),
            ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        k32.FindFirstFileExW.restype = wintypes.HANDLE
        k32.FindNextFileW.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.WIN32_FIND_DATAW)]
        k32.FindNextFileW.restype = wintypes.BOOL
        k32.FindClose.argtypes = [wintypes.HANDLE]
        k32.FindClose.restype = wintypes.BOOL
        _win32 = (ctypes, wintypes, k32, ctypes.get_last_error)
    return _win32


def list_dir_win32(path, stat_filter=None):  # stat_filter unused: data is free here
    ctypes, wintypes, k32, last_error = _load_win32()
    FIND_EX_INFO_BASIC, FIND_EX_SEARCH_NAME_MATCH, LARGE_FETCH = 1, 0, 2
    ERROR_FILE_NOT_FOUND, ERROR_NO_MORE_FILES = 2, 18
    invalid = wintypes.HANDLE(-1).value
    cluster = cluster_size(path)
    data = wintypes.WIN32_FIND_DATAW()
    handle = k32.FindFirstFileExW(
        os.path.join(path, "*"), FIND_EX_INFO_BASIC, ctypes.byref(data),
        FIND_EX_SEARCH_NAME_MATCH, None, LARGE_FETCH,
    )
    if handle == invalid or handle is None:
        err = last_error()
        if err == ERROR_FILE_NOT_FOUND:
            return
        raise OSError(None, f"cannot list folder (Windows error {err})", path, err)
    try:
        while True:
            name = data.cFileName
            if name not in (".", ".."):
                full = os.path.join(path, name)
                attrs = data.dwFileAttributes
                if attrs & _ATTR_REPARSE:
                    yield (name, full, LINK, 0, 0, 0.0, None)
                elif attrs & _ATTR_DIRECTORY:
                    yield (name, full, DIR, 0, 0, 0.0, None)
                else:
                    size = (data.nFileSizeHigh << 32) | data.nFileSizeLow
                    ft = data.ftLastWriteTime
                    mtime = ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7 - _EPOCH_DIFF
                    if attrs & (_ATTR_COMPRESSED | _ATTR_SPARSE):
                        disk = _compressed_size(full, _round_up(size, cluster))
                    else:
                        disk = _round_up(size, cluster)
                    yield (name, full, FILE, size, disk, mtime, None)
            if not k32.FindNextFileW(handle, ctypes.byref(data)):
                err = last_error()
                if err == ERROR_NO_MORE_FILES:
                    return
                raise OSError(None, f"cannot list folder (Windows error {err})", path, err)
    finally:
        k32.FindClose(handle)


BACKENDS = {"scandir": list_dir_scandir, "win32": list_dir_win32}


def pick_backend(name="auto"):
    """'auto' uses win32 on Windows when it loads, else scandir."""
    if name == "auto":
        name = "win32" if IS_WINDOWS else "scandir"
    if name == "win32":
        if not IS_WINDOWS:
            raise ValueError("the win32 listing only works on Windows")
        try:
            _load_win32()
        except Exception:  # noqa: BLE001 - fall back rather than fail the scan
            name = "scandir"
    return name, BACKENDS[name]
