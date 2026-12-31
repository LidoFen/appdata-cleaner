"""Pack dist/AppDataCleaner.exe into dist/AppDataCleaner-Setup.exe with Inno Setup.

    python tools/build_setup.py

Build the exe first (build.bat). Needs Inno Setup 6.3 or newer: https://jrsoftware.org/isdl.php
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from set_version import ROOT, windows_version

sys.path.insert(0, str(ROOT))
from version import VERSION  # noqa: E402


def find_compiler():
    found = shutil.which("ISCC")
    if found:
        return found
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = Path(os.environ.get(root, ""), "Programs" if root == "LOCALAPPDATA" else "")
        for path in sorted(base.glob("Inno Setup */ISCC.exe"), reverse=True):
            return str(path)
    raise SystemExit("Inno Setup was not found. Get it from https://jrsoftware.org/isdl.php")


def main():
    if not (ROOT / "dist" / "AppDataCleaner.exe").exists():
        raise SystemExit("dist/AppDataCleaner.exe is missing: build it first")
    numeric = ".".join(map(str, windows_version(VERSION)))
    subprocess.run([find_compiler(), "/Qp", f"/DAppVersion={VERSION}", f"/DNumericVersion={numeric}",
                    str(ROOT / "installer" / "setup.iss")], check=True)
    print("Built", ROOT / "dist" / "AppDataCleaner-Setup.exe")


if __name__ == "__main__":
    main()
