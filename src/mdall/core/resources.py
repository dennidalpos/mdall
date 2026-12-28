"""Where the bundled Java runtime and OCR data are."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from .models import ConversionError

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def vendor_dir() -> Path:
    if custom := os.environ.get("MDALL_VENDOR"):
        return Path(custom)
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "vendor"
    return Path(__file__).resolve().parents[3] / "vendor"


def data_dir() -> Path:
    """Where mdall keeps its settings and what it remembers of the files it wrote."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "mdall"


def java() -> str:
    bundled = vendor_dir() / "jre" / "bin" / "java.exe"
    found = str(bundled) if bundled.exists() else shutil.which("java")
    if not found:
        raise ConversionError("java_missing", "The Java runtime needed to read PDF files is missing")
    return found


def tessdata() -> str:
    bundled = vendor_dir() / "tessdata"
    found = bundled if bundled.exists() else os.environ.get("TESSDATA_PREFIX")
    if not found:
        raise ConversionError("ocr_data_missing", "The OCR language data is missing")
    return str(found)


def rapidocr_dir() -> Path:
    bundled = vendor_dir() / "rapidocr"
    if not bundled.is_dir():
        raise ConversionError("ocr_data_missing", "The deep OCR model data is missing")
    return bundled


def soffice() -> str | None:
    for base in ("ProgramFiles", "ProgramFiles(x86)"):
        path = Path(os.environ.get(base, "")) / "LibreOffice" / "program" / "soffice.exe"
        if path.is_file():
            return str(path)
    return shutil.which("soffice")


def long_path(path: Path) -> Path:
    """Let Windows open paths over 260 characters."""
    text = str(path.absolute())
    if sys.platform != "win32" or len(text) < 240 or text.startswith("\\\\?\\"):
        return path
    return Path("\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text)


def plain_path(path: Path) -> str:
    """Undo `long_path`, for a path to show or to give to other programs."""
    text = str(path)
    return "\\\\" + text[8:] if text.startswith("\\\\?\\UNC\\") else text.removeprefix("\\\\?\\")
