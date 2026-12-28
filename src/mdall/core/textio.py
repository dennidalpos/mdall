from __future__ import annotations

import codecs
import re

_BOMS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def bom_of(data: bytes) -> str | None:
    """The encoding declared by the first bytes."""
    return next((name for bom, name in _BOMS if data.startswith(bom)), None)


def decode(data: bytes) -> tuple[str, str | None]:
    """Decode text. The second value is the encoding if it had to be guessed."""
    if declared := bom_of(data):
        return data.decode(declared, errors="replace"), None
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        pass
    # Short texts give the detector little to work with, and cp1252 is what Windows
    # programs write in Western Europe, so prefer it unless it cannot be right.
    try:
        text = data.decode("cp1252")
        if not any(c < " " and c not in "\t\r\n\f" for c in text):
            return text, "cp1252"
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    best = from_bytes(data).best()
    if best is not None:
        return str(best), best.encoding
    return data.decode("utf-8", errors="replace"), "utf-8 with replacements"


def looks_like_text(head: bytes) -> bool:
    if bom_of(head):
        return True
    if b"\x00" in head:
        return False
    control = sum(b < 32 and b not in b"\t\r\n\f\x1b" for b in head)
    return control <= len(head) * 0.01


def fence(text: str, language: str = "") -> str:
    ticks = "```"
    while ticks in text:
        ticks += "`"
    return f"{ticks}{language}\n{text.rstrip()}\n{ticks}"


def squeeze(text: str) -> str:
    """Letters and digits only, to compare texts that differ in spaces and punctuation."""
    return re.sub(r"[\W_]", "", text.lower())


def cell(text: object) -> str:
    """Text that is safe inside a Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def table(rows: list[list[object]]) -> str:
    width = max(len(r) for r in rows)
    lines = ["| " + " | ".join([cell(c) for c in r] + [""] * (width - len(r))) + " |" for r in rows]
    lines.insert(1, "|" + " --- |" * width)
    return "\n".join(lines)
