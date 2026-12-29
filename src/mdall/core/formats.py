"""Which converter handles which file."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from pathlib import Path

from .models import ConversionError, Job, Options, Result
from .textio import looks_like_text

# converter key -> module with a `convert(job, options, extension) -> Result` function.
# To support a new format, add a module here and its extensions below.
CONVERTERS = {
    "pdf": "mdall.converters.pdf",
    "document": "mdall.converters.document",
    "legacy": "mdall.converters.legacy_office",
    "image": "mdall.converters.image",
    "media": "mdall.converters.media",
    "text": "mdall.converters.text",
    "archive": "mdall.converters.archive",
}

_BY_CONVERTER = {
    "pdf": "pdf",
    "document": "docx dotx docm dotm pptx potx ppsx pptm potm ppsm xlsx xlsm xltx xltm "
    "odt ott ods ots odp otp html htm xhtml mhtml mht epub eml msg csv tsv "
    "tex latex adoc asciidoc pages key numbers ics ical wiki wikitext",
    "legacy": "doc dot xls xlt ppt pot pps rtf",
    "image": "png jpg jpeg tif tiff bmp webp gif heic heif avif",
    "media": "mp3 wav m4a aac ogg oga opus flac wma aiff mp4 m4v avi mov mkv webm wmv mpg mpeg ts",
    "text": "txt text md markdown rst log json jsonl ndjson xml svg yaml yml toml ini cfg conf env "
    "properties srt vtt py js mjs jsx tsx java kt c h cpp hpp cs go rs rb php swift "
    "r sql sh bash ps1 bat cmd css scss vue lua pl ipynb gradle dockerfile makefile diff patch",
    "archive": "zip tar tgz tar.gz tar.bz2 tar.xz",
}
EXTENSIONS = {e: key for key, names in _BY_CONVERTER.items() for e in names.split()}

_MAGIC = {
    b"%PDF-": ("pdf", "pdf"),
    b"\x89PNG": ("image", "png"),
    b"\xff\xd8\xff": ("image", "jpg"),
    b"GIF8": ("image", "gif"),
}
_HEIF_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs", b"mif1", b"msf1"})
_AVIF_BRANDS = frozenset({b"avif", b"avis"})


def _iso_image_brand(head: bytes) -> tuple[str, str] | None:
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _AVIF_BRANDS:
            return "image", "avif"
        if brand in _HEIF_BRANDS:
            return "image", "heic"
    return None


def extension_of(name: str) -> str:
    lower = name.lower()
    for double in ("tar.gz", "tar.bz2", "tar.xz"):
        if lower.endswith("." + double):
            return double
    return Path(lower).suffix.lstrip(".") or (lower if lower in EXTENSIONS else "")


def detect(path: Path, name: str) -> tuple[str, str]:
    """Return (converter key, extension) or raise if the format is not supported."""
    ext = extension_of(name)
    with path.open("rb") as f:
        head = f.read(65536)
    # .ts is both TypeScript and MPEG transport stream
    if ext == "ts" and looks_like_text(head):
        return "text", ext
    for magic, found in _MAGIC.items():
        if head.startswith(magic) and EXTENSIONS.get(ext) != found[0]:
            return found
    if EXTENSIONS.get(ext) != "image" and (iso := _iso_image_brand(head)):
        return iso
    if ext in EXTENSIONS:
        return EXTENSIONS[ext], ext
    if head and looks_like_text(head):
        return "text", ext or "txt"
    raise ConversionError("unsupported_format", f"Unsupported format: .{ext or '?'}", True)


def converter_for(key: str) -> Callable[[Job, Options, str], Result]:
    return importlib.import_module(CONVERTERS[key]).convert
