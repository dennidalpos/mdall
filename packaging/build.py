"""Build dist/mdall and the installer: uv run python packaging/build.py [--no-installer]"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import fetch_vendor
import licenses
import smoke

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src"))
from mdall import __version__  # noqa: E402


def compiler() -> str:
    bases = [os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("PROGRAMFILES(X86)", "")]
    for base in [*bases, os.environ.get("PROGRAMFILES", "")]:
        for path in sorted(Path(base).glob("Inno Setup */ISCC.exe"), reverse=True):
            return str(path)
    if found := shutil.which("ISCC"):
        return found
    raise SystemExit("Inno Setup is missing: winget install JRSoftware.InnoSetup")


def main() -> None:
    os.chdir(ROOT)
    fetch_vendor.main()
    Path("dist").mkdir(exist_ok=True)
    Path("dist/THIRD-PARTY.txt").write_text(licenses.collect(), "utf-8-sig")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "packaging/mdall.spec"], check=True)
    vendor = ROOT / "dist/mdall/_internal/vendor"
    shutil.copytree("vendor/jre", vendor / "jre")
    shutil.copytree("vendor/rapidocr", vendor / "rapidocr")
    (vendor / "tessdata").mkdir()
    for language in ("ita", "eng"):
        shutil.copy2(f"vendor/tessdata/{language}.traineddata", vendor / "tessdata")
    smoke.main("dist/mdall/mdall.exe")
    if "--no-installer" not in sys.argv:
        subprocess.run([compiler(), "/Qp", f"/DVersion={__version__}", "packaging/mdall.iss"], check=True)
        print(next(Path("dist").glob(f"mdall-{__version__}-setup.exe")))


if __name__ == "__main__":
    main()
