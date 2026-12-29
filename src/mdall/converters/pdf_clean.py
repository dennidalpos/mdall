"""Clean what the layout engine writes: running headers and footers, headings, pictures in tables."""

from __future__ import annotations

import re
from collections import Counter

import pypdfium2 as pdfium

from ..core.textio import squeeze
from .pdf_tables import Line

WORD = re.compile(r"\w+")
_MARGIN = 72  # points: one inch, the usual page margin
_NEAR = 4  # pages to look at on each side
_BOXED_IMAGE = re.compile(r"^\|(!\[[^|\n]*\))\|\n\|---\|(?:\n(?!\|)|\Z)", re.M)
_HEADING = re.compile(r"^(#{1,6}) +(.+?) *$", re.M)
_STEP = re.compile(r"\d+[.)] .*[.;:,]$")
_FENCE_OPEN = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_SENTENCE_BREAK = re.compile(r"[.!?]\s+[A-ZÀ-ÖØ-Þ]")

Edge = tuple[int, str, Counter[str]]


def words(text: str) -> Counter[str]:
    return Counter(WORD.findall(text.lower()))


def _place(line: Line) -> tuple[int, str]:
    return round(line.y), re.sub(r"\d+", "#", " ".join(c.text for c in line.cells))


def edges(lines: list[Line], height: float) -> list[Edge]:
    """The first and last line and those inside the margins: position, text without numbers, words."""
    margin = min(_MARGIN, height * 0.1)
    found = []
    for line in lines:
        if line in (lines[0], lines[-1]) or not margin <= line.y <= height - margin:
            found.append((*_place(line), words(" ".join(c.text for c in line.cells))))
    return found


def running(pages: list[list[Edge]]) -> list[list[Edge]]:
    """The running headers and footers of each page.

    The layout engine drops any text that comes back at the edge of a nearby page, even a
    warning box. Here a line must be at the edge, at the same height, on half of the pages around.
    """
    keys = [{(y + shift, text) for y, text, _ in page for shift in (-1, 0, 1)} for page in pages]
    result = []
    for number, page in enumerate(pages):
        near = [keys[i] for i in range(max(0, number - _NEAR), min(len(pages), number + _NEAR + 1)) if i != number]
        result.append([edge for edge in page if sum(edge[:2] in other for other in near) >= max(2, len(near) / 2)])
    return result


def without_margins(lines: list[Line], margin: list[Edge]) -> list[Line]:
    """Drop the running headers and footers by their position: other lines can have the same words."""
    gone = {edge[:2] for edge in margin}
    return [line for line in lines if _place(line) not in gone]


def _strip(blocks: list[str], margin: Counter[str]) -> list[str]:
    left = margin.copy()
    for end in (-1, 0):
        while blocks:
            have = words(blocks[end])
            if blocks[end].strip() and (not have or have - left or blocks[end].lstrip().startswith(("|", "!["))):
                break
            left -= have
            blocks.pop(end)
    return blocks


def strip_margins(markdown: str, margin: Counter[str]) -> str:
    return "\n\n".join(_strip(re.split(r"\n[ \t]*\n", markdown), margin)).strip() if margin else markdown


def strip_margin_lines(text: str, margin: Counter[str]) -> str:
    return "\n".join(_strip(text.splitlines(), margin)).strip() if margin else text


def unbox_images(markdown: str) -> str:
    """A picture with a border is not a table."""
    return _BOXED_IMAGE.sub(r"\1\n", markdown)


def _is_long_prose_heading(hashes: str, text: str) -> bool:
    if len(hashes) < 3:
        return False
    stripped = text.strip()
    return len(stripped) >= 160 or (
        len(stripped) >= 110 and (stripped.endswith((".", "!", "?")) or bool(_SENTENCE_BREAK.search(stripped)))
    )


def dedup_slide_headings(pages: list[tuple[str, bool, set[str]]]) -> list[str]:
    """Drop back-to-back duplicate headings and repeated titles across consecutive landscape slides."""
    cleaned: list[str] = []
    last_non_empty_heading: tuple[int, str] | None = None
    prev_slide_heading: tuple[int, str] | None = None
    prev_landscape = False

    for body, is_landscape, bookmarked_keys in pages:
        if not body.strip():
            cleaned.append("")
            continue

        kept: list[str] = []
        in_code = False
        fence_char = ""
        fence_len = 0
        seen_non_empty = False
        dropped_heading = False
        current: tuple[int, str] | None = None

        for line in body.split("\n"):
            if in_code:
                kept.append(line)
                stripped = line.strip()
                if stripped and set(stripped) == {fence_char} and len(stripped) >= fence_len:
                    in_code = False
                    fence_char = ""
                    fence_len = 0
                last_non_empty_heading = None
                continue
            if m := _FENCE_OPEN.match(line):
                in_code = True
                fence_char = m[1][0]
                fence_len = len(m[1])
                seen_non_empty = True
                dropped_heading = False
                last_non_empty_heading = None
                kept.append(line)
                continue
            if not line.strip():
                if dropped_heading:
                    dropped_heading = False
                    continue
                kept.append(line)
                continue

            is_first = not seen_non_empty
            seen_non_empty = True
            dropped_heading = False
            heading = _HEADING.fullmatch(line)
            if not heading:
                last_non_empty_heading = None
                kept.append(line)
                continue

            key = squeeze(heading[2])
            item = (len(heading[1]), key)
            if last_non_empty_heading == item:
                if is_first and is_landscape and prev_landscape and prev_slide_heading == item:
                    current = prev_slide_heading
                dropped_heading = True
                continue
            if is_first and is_landscape and prev_landscape and prev_slide_heading == item and key not in bookmarked_keys:
                current = prev_slide_heading
                last_non_empty_heading = item
                dropped_heading = True
                continue

            last_non_empty_heading = item
            if is_landscape and (current is None or item[0] <= current[0]):
                current = item
            kept.append(line)

        cleaned.append("\n".join(kept).strip("\n"))
        prev_slide_heading = current if is_landscape else None
        prev_landscape = is_landscape

    return cleaned


class Headings:
    """Heading levels from the bookmarks: the layout engine only guesses them from the font."""

    def __init__(self, document: pdfium.PdfDocument) -> None:
        self.pages: dict[int, dict[str, int]] = {}
        self.current = 0
        for bookmark in document.get_toc():
            target = bookmark.get_dest()
            index = target.get_index() if target else None
            if index is not None and (key := squeeze(bookmark.get_title())):
                self.pages.setdefault(index + 1, {})[key] = min(bookmark.level + 1, 6)

    def fix(self, number: int, markdown: str) -> str:
        known = self.pages.get(number, {})
        lines = markdown.split("\n")
        in_code = False
        fence_char = ""
        fence_len = 0
        for i, line in enumerate(lines):
            if in_code:
                stripped = line.strip()
                if stripped and set(stripped) == {fence_char} and len(stripped) >= fence_len:
                    in_code = False
                    fence_char = ""
                    fence_len = 0
                continue
            if m := _FENCE_OPEN.match(line):
                in_code = True
                fence_char = m[1][0]
                fence_len = len(m[1])
                continue
            heading = _HEADING.fullmatch(line)
            level = known.get(squeeze(line)) if heading or (known and line.strip() and not line.startswith(("|", "!["))) else None
            if level:
                self.current = level
                lines[i] = f"{'#' * level} {heading[2] if heading else line.strip()}"
            elif heading and (_STEP.fullmatch(heading[2]) or _is_long_prose_heading(heading[1], heading[2])):
                lines[i] = heading[2]
            elif heading and self.current:
                lines[i] = f"{'#' * max(len(heading[1]), min(self.current + 1, 6))} {heading[2]}"
        return "\n".join(lines)
