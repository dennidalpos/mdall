"""Download the Java runtime and the OCR data into vendor/, and check their hashes.

uv run python packaging/fetch_vendor.py
"""

from __future__ import annotations

import hashlib
import http.client
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VENDOR = Path(__file__).parents[1] / "vendor"
TESSDATA = "https://github.com/tesseract-ocr/tessdata_best/raw/4.1.0"
RAPIDOCR = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx"
JDK = (
    "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/"
    "OpenJDK21U-jdk_x64_windows_hotspot_21.0.13.1_2.zip"
)
FILES = {
    "tessdata/ita.traineddata": (
        f"{TESSDATA}/ita.traineddata",
        "8df9c89176fb93f56bf4b2d4ede04c01c1f31d4b7697fbd76cc336df700f3f38",
    ),
    "tessdata/eng.traineddata": (
        f"{TESSDATA}/eng.traineddata",
        "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",
    ),
    "rapidocr/PP-OCRv6_det_small.onnx": (
        f"{RAPIDOCR}/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    "rapidocr/latin_PP-OCRv5_rec_mobile.onnx": (
        f"{RAPIDOCR}/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx",
        "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a",
    ),
    "rapidocr/ch_ppocr_mobile_v2.0_cls_mobile.onnx": (
        f"{RAPIDOCR}/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
    "dl/jdk.zip": (JDK, "bbebea1469996b276683c9299c227b294f85c847039c82633218186a4ad4fbf2"),
}
# What the PDF engine uses, plus the charsets, cryptography and zip support it finds at run time.
MODULES = (
    "java.base,java.compiler,java.desktop,java.logging,java.management,java.naming,java.scripting,"
    "java.sql,java.xml,java.xml.crypto,jdk.charsets,jdk.crypto.ec,jdk.unsupported,jdk.zipfs"
)


_TIMEOUT = 60
_ATTEMPTS = 4
_BACKOFF = 2.0
_RETRYABLE_HTTP = frozenset({408, 429, 500, 502, 503, 504})


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in _RETRYABLE_HTTP
    return isinstance(exc, (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError))


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(
    name: str,
    *,
    attempts: int = _ATTEMPTS,
    backoff: float = _BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    url, expected = FILES[name]
    target = VENDOR / name
    if target.exists() and digest(target) == expected:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(url, timeout=_TIMEOUT) as source, partial.open("wb") as f:
                shutil.copyfileobj(source, f)
            break
        except Exception as exc:
            partial.unlink(missing_ok=True)
            if attempt == attempts or not _is_retryable(exc):
                raise
            delay = backoff * (2 ** (attempt - 1))
            print(f"retrying {name} ({attempt}/{attempts}) in {delay:g}s: {exc}", flush=True)
            sleep(delay)
    if (found := digest(partial)) != expected:
        partial.unlink(missing_ok=True)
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
