"""Collect the licences of everything the installer ships."""

from __future__ import annotations

import re
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).parents[1]
INTRO = """mdall is released under the MIT licence. The installer also contains the components below.

GPL AND LGPL COMPONENTS
The PyAV package includes FFmpeg (LGPL 3 or later) together with the x264 and x265 libraries
(GPL 2 or later). The pillow-heif wheel includes libheif and libde265 (LGPL 3), x265 (GPL 2),
and MinGW-w64 runtime libraries. For this reason the installed program as a whole is distributed
under the terms of the GNU General Public License, version 3. The source code of mdall itself
stays under MIT.
Source code: https://github.com/dennidalpos/mdall
             https://github.com/PyAV-Org/PyAV and https://github.com/PyAV-Org/pyav-ffmpeg
             https://github.com/strukturag/libheif and https://github.com/strukturag/libde265
             https://ffmpeg.org, https://www.videolan.org/developers/x264.html, https://bitbucket.org/multicoreware/x265_git
Licence text: https://www.gnu.org/licenses/gpl-3.0.txt

OTHER BUNDLED COMPONENTS
Java runtime: Eclipse Temurin 21, GPL 2 with Classpath Exception, https://adoptium.net
              (texts in _internal/vendor/jre/legal)
Text recognition data: tessdata_best 4.1.0, Apache 2.0, https://github.com/tesseract-ocr/tessdata_best
Deep OCR models: RapidOCR / PaddleOCR PP-OCRv6, PP-OCRv5 & PP-OCRv4, Apache 2.0, https://github.com/RapidAI/RapidOCR
Python: PSF licence, https://docs.python.org/3/license.html
"""


def shipped() -> list[str]:
    """The run-time packages: everything reachable from the project without the dev group."""
    lock = {p["name"]: p for p in tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))["package"]}
    seen: set[str] = set()
    todo = ["mdall"]
    while todo:
        name = todo.pop()
        if name in seen or name not in lock:
            continue
        seen.add(name)
        package = lock[name]
        links = list(package.get("dependencies", []))
        for group in package.get("optional-dependencies", {}).values():
            links += group
        todo += [d["name"] for d in links]
    return sorted(seen - {"mdall"})


def collect() -> str:
    parts = [INTRO]
    for name in shipped():
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue  # for another platform
        info = dist.metadata
        terms = info.get("License-Expression") or (info.get("License") or "").strip().split("\n")[0]
        if not terms or len(terms) > 100:
            terms = ", ".join(c.split(" :: ")[-1] for c in info.get_all("Classifier") or [] if c.startswith("License"))
        parts.append(f"{'=' * 78}\n{info['Name']} {dist.version}\nLicence: {terms or 'see the text below'}")
        for file in dist.files or []:
            if re.search(r"(licen[cs]e|copying|notice)[^/]*$", str(file), re.I) and ".dist-info" in str(file):
                path = Path(dist.locate_file(file))
                if path.is_file():
                    parts.append(path.read_text("utf-8", errors="replace").strip())
    return "\n\n".join(parts).replace("\x00", "") + "\n"


if __name__ == "__main__":
    print(collect())
