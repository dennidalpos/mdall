"""DOC, XLS, PPT and RTF: converted to the current format by LibreOffice, then read as usual."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.models import ConversionError, Job, Options, Result
from ..core.resources import NO_WINDOW, soffice
from .document import convert_bytes

_MODERN = {"doc": "docx", "dot": "docx", "rtf": "docx", "xls": "xlsx", "xlt": "xlsx",
           "ppt": "pptx", "pot": "pptx", "pps": "pptx"}  # fmt: skip


def convert(job: Job, options: Options, ext: str) -> Result:
    program = soffice()
    if not program:
        raise ConversionError("libreoffice_missing", f"LibreOffice is needed to read .{ext} files. Install it and retry")
    modern = _MODERN[ext]
    with tempfile.TemporaryDirectory(prefix="mdall-office-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        shutil.copyfile(job.source, folder / f"input.{ext}")
        # A private profile keeps the user's settings, macros and open windows out of it.
        command = [program, f"-env:UserInstallation={(folder / 'profile').as_uri()}", "--headless", "--norestore"]
        command += ["--convert-to", modern, "--outdir", str(folder / "out"), str(folder / f"input.{ext}")]
        done = subprocess.run(command, capture_output=True, timeout=options.timeout, creationflags=NO_WINDOW, check=False)
        output = folder / "out" / f"input.{modern}"
        if not output.exists():
            detail = done.stderr.decode("utf-8", "replace").strip()[-200:]
            raise ConversionError("corrupt_file", f"LibreOffice could not read the file. {detail}".strip())
        result = convert_bytes(output.read_bytes(), Path(job.name).stem, modern)
    result.converter = "libreoffice + docling"
    return result
