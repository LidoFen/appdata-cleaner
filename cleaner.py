"""Delete junk items safely. Pure Python, no Qt.

clean(path, permanent) removes one item found by the scan:

  * a "Temp" / "tmp" folder is emptied but kept, because Windows and running
    apps expect it to exist; each thing inside is removed on its own, so one
    file in use does not protect the rest;
  * any other folder or file is removed whole;
  * links and junctions are removed as links, never followed;
  * whatever could not be removed is measured again, so the caller can show
    what is really left.
"""

import os
import stat
import sys
from dataclasses import dataclass

import recyclebin
from recyclebin import InUse, NotRecyclable
from scanner import Item, Scanner, to_long_path

IN_USE = "Some files are in use or protected"
STOPPED = "Stopped before it was finished"

KEEP_FOLDER_NAMES = {"temp", "tmp"}


@dataclass
class Result:
    path: str
    left: Item | None  # what is still on disk; None if everything is gone
    reason: str = ""  # why something is left
    # True when the only leftovers are in-use files of an emptied Temp folder,
    # which is normal and not worth a warning
    expected: bool = False


def _never():
    return False


def is_link(path):
    """Symlink, junction or any other reparse point (path itself, not its target)."""
    st = os.lstat(path)
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def keeps_folder(path):
    """Temp folders are emptied, not removed."""
    return os.path.basename(path.rstrip("\\/")).lower() in KEEP_FOLDER_NAMES


def _own_folder():
    """Where the one-file exe unpacked itself (inside Temp), or None."""
    own = getattr(sys, "_MEIPASS", None)
    return os.path.normcase(os.path.realpath(own)) if own else None


def _remove_one(path, is_dir):
    """Remove a file, link or empty folder, clearing read-only if needed."""
    remove = os.rmdir if is_dir else os.unlink
    try:
        remove(path)
    except PermissionError:
        if os.name != "nt" or is_link(path):
            raise
        os.chmod(path, stat.S_IWRITE)
        remove(path)


def delete_permanently(path, stopped=_never):
    """Delete a file or a whole folder tree. Files in use are skipped and the
    first error is raised at the end."""
    target = to_long_path(path)
    error = None
    # (path, is a real folder, its contents were already handled)
    stack = [(target, os.path.isdir(target) and not is_link(target), False)]
    while stack and not stopped():
        current, is_dir, emptied = stack.pop()
        try:
            if is_dir and not emptied:
                stack.append((current, True, True))
                with os.scandir(current) as entries:
                    for e in entries:
                        real = e.is_dir(follow_symlinks=False) and not is_link(e.path)
                        stack.append((e.path, real, False))
            else:
                _remove_one(current, is_dir)
        except FileNotFoundError:
            pass  # someone else removed it: fine
        except OSError as e:
            error = error or e
    if error:
        raise error


def move_to_recycle_bin(path, stopped=_never):
    recyclebin.recycle(path)


def clean(path, permanent, stopped=_never):
    """Remove one item and report what is left of it. Never raises OSError."""
    remove = delete_permanently if permanent else move_to_recycle_bin
    target = to_long_path(path)
    reason, expected = "", False
    try:
        keep = keeps_folder(path) and os.path.isdir(target) and not is_link(target)
        if keep:
            reason, expected = _empty_folder(path, remove, stopped)
        elif os.path.lexists(target):
            remove(path, stopped)
    except FileNotFoundError:
        keep = False
    except NotRecyclable as e:
        reason = str(e)
    except OSError as e:
        reason = _explain(e)

    left = _measure(path)
    if left is None:
        return Result(path, None)
    if stopped():
        return Result(path, left, STOPPED)
    return Result(path, left, reason or IN_USE, expected)


def _explain(error):
    if isinstance(error, (PermissionError, InUse)):
        return IN_USE
    return error.strerror or str(error)


def _empty_folder(path, remove, stopped):
    """Remove everything inside path. Returns (why something is left, whether
    that is only files in use)."""
    own = _own_folder()
    in_use = problem = ""
    for name in os.listdir(to_long_path(path)):
        if stopped():
            break
        child = os.path.join(path, name)
        if own and os.path.normcase(os.path.realpath(child)) == own:
            continue  # this app is running from there
        try:
            remove(child, stopped)
        except FileNotFoundError:
            pass
        except NotRecyclable as e:
            problem = str(e)
        except OSError as e:
            if _explain(e) == IN_USE:
                in_use = IN_USE
            else:
                problem = problem or _explain(e)
    return problem or in_use, not problem


def _measure(path):
    """What is still at path, or None if nothing worth showing is left."""
    target = to_long_path(path)
    try:
        if is_link(target):
            return Item(path, 0, "file", 1, 0, 0.0)
        if os.path.isdir(target):
            item = Scanner([]).measure_dir(target)
            # an emptied Temp folder is a success even though it still exists
            return None if keeps_folder(path) and not item.files else item
        return Scanner([]).measure_file(target)
    except FileNotFoundError:
        return None
    except OSError:
        return Item(path, 0, "file", 1, 0, 0.0)
