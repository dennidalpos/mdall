"""Download the Java runtime and the OCR data into vendor/, and check their hashes.

uv run python packaging/fetch_vendor.py
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VENDOR = Path(__file__).parents[1] / "vendor"
TESSDATA = "https://github.com/tesseract-ocr/tessdata_fast/raw/4.1.0"
JDK = (
    "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/"
    "OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip"
)
FILES = {
    "tessdata/ita.traineddata": (
        f"{TESSDATA}/ita.traineddata",
        "b8f89e1e785118dac4d51ae042c029a64edb5c3ee42ef73027a6d412748d8827",
    ),
    "tessdata/eng.traineddata": (
        f"{TESSDATA}/eng.traineddata",
        "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
    ),
    "dl/jdk.zip": (JDK, "bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2"),
}
# What the PDF engine uses, plus the charsets, cryptography and zip support it finds at run time.
MODULES = (
    "java.base,java.compiler,java.desktop,java.logging,java.management,java.naming,java.scripting,"
    "java.sql,java.xml,java.xml.crypto,jdk.charsets,jdk.crypto.ec,jdk.unsupported,jdk.zipfs"
)


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(name: str) -> None:
    url, expected = FILES[name]
    target = VENDOR / name
    if target.exists() and digest(target) == expected:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=60) as source, partial.open("wb") as f:
        shutil.copyfileobj(source, f)
    if (found := digest(partial)) != expected:
        partial.unlink()
        raise SystemExit(f"{name}: unexpected hash {found}")
    partial.replace(target)
    print("downloaded", name)


def main() -> None:
    runtime = VENDOR / "jre"
    names = [n for n in FILES if n != "dl/jdk.zip" or not runtime.exists()]
    with ThreadPoolExecutor() as pool:
        list(pool.map(fetch, names))
    if not runtime.exists():
        with zipfile.ZipFile(VENDOR / "dl/jdk.zip") as z:
            home = VENDOR / "dl" / z.namelist()[0].split("/")[0]
            if not home.exists():
                z.extractall(VENDOR / "dl")
        command = [str(home / "bin/jlink.exe"), "--add-modules", MODULES, "--output", str(runtime)]
        command += ["--strip-debug", "--no-header-files", "--no-man-pages", "--compress", "zip-6"]
        subprocess.run(command, check=True)
        print("built the Java runtime")


if __name__ == "__main__":
    main()
