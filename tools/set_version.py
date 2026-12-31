"""Set the app version in version.py (window) and version_info.txt (exe).

    python tools/set_version.py 1.2.0

A release tag works too ("v1.1.0.hotfix1"); the release workflow passes it,
so a released exe always shows the version it was tagged with.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def windows_version(version):
    """The four numbers Windows wants: '1.1.0.hotfix1' -> (1, 1, 0, 1)."""
    numbers = [min(int(n), 65535) for n in re.findall(r"\d+", version)][:4]
    return tuple(numbers + [0] * (4 - len(numbers)))


def replace_once(text, pattern, new):
    text, count = re.subn(pattern, lambda _m: new, text)
    if count != 1:
        raise SystemExit(f"expected one match for {pattern!r}, found {count}")
    return text


def set_version(version, root=ROOT):
    version = version.strip().removeprefix("v")
    if not re.fullmatch(r"\d+(\.\d+)+([.\-+][0-9A-Za-z.\-]+)?", version):
        raise SystemExit(f"not a version: {version!r}")
    numbers = windows_version(version)

    path = root / "version.py"
    text = replace_once(path.read_text("utf-8"), r'(?m)^VERSION = ".*"$', f'VERSION = "{version}"')
    path.write_text(text, "utf-8")

    path = root / "version_info.txt"
    text = path.read_text("utf-8")
    for key in ("filevers", "prodvers"):
        text = replace_once(text, rf"{key}=\([^)]*\)", f"{key}={numbers}")
    for key in ("FileVersion", "ProductVersion"):
        text = replace_once(text, rf"StringStruct\(u'{key}', u'[^']*'\)", f"StringStruct(u'{key}', u'{version}')")
    path.write_text(text, "utf-8")
    return version


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print("Version set to", set_version(sys.argv[1]))
