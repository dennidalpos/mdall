"""Rebuild tables from the position of the characters.

The layout engine needs lines around the cells. Without borders it writes one line of
text ("Item Q1 Q2 Sales 10 20"), and with horizontal rules only it merges rows into one.
A table is written only in place of the same words, so nothing can be lost.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from statistics import median

import pypdfium2 as pdfium

from ..core.textio import cell, table

_MAX_CHARS = 20_000


@dataclass
class Cell:
    left: float
    right: float
    text: str


@dataclass
class Line:
    y: float
    size: float
    cells: list[Cell]


def lines_of(textpage: pdfium.PdfTextPage) -> list[Line]:
    total = textpage.count_chars()
    if total > _MAX_CHARS:
        return []
    text = textpage.get_text_range()
    if len(text) != total:  # characters and positions do not match one to one
        return []
    glyphs = []
    for i, char in enumerate(text):
        if not char.isspace():
            left, bottom, right, top = textpage.get_charbox(i, loose=True)
            if right > left and top > bottom:
                glyphs.append(((top + bottom) / 2, left, right, top - bottom, char))
    glyphs.sort(key=lambda g: -g[0])
    rows: list[list[tuple]] = []
    for g in glyphs:
        if rows and rows[-1][0][0] - g[0] < 0.4 * g[3]:
            rows[-1].append(g)
        else:
            rows.append([g])
    lines = []
    for row in rows:
        row.sort(key=lambda g: g[1])
        size = median(g[3] for g in row)
        cells: list[Cell] = []
        for _, left, right, _, char in row:
            gap = left - cells[-1].right if cells else 0
            if not cells or gap > 0.9 * size:
                cells.append(Cell(left, right, char))
            else:
                cells[-1].text += (" " if gap > 0.12 * size else "") + char
                cells[-1].right = max(cells[-1].right, right)
        lines.append(Line(row[0][0], size, cells))
    return lines


def _columns(block: list[Line]) -> list[tuple[float, float]]:
    spans: list[tuple[float, float]] = []
    for left, right in sorted((c.left, c.right) for line in block for c in line.cells):
        if spans and left <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], right))
        else:
            spans.append((left, right))
    return spans


def grids(lines: list[Line]) -> list[list[list[str]]]:
    """Runs of at least three lines whose cells line up in columns."""
    blocks: list[list[Line]] = [[]]
    for line in lines:
        previous = blocks[-1][-1] if blocks[-1] else None
        if len(line.cells) < 2 or (previous and previous.y - line.y > 3 * line.size):
            blocks.append([])
        if len(line.cells) >= 2:
            blocks[-1].append(line)
    found = []
    for block in blocks:
        if len(block) < 3:
            continue
        columns = _columns(block)
        if len(columns) < 2:
            continue
        rows = []
        for line in block:
            row = [""] * len(columns)
            for c in line.cells:
                at = next(i for i, (left, right) in enumerate(columns) if left <= c.left <= right)
                row[at] = f"{row[at]} {c.text}".strip()
            rows.append(row)
        texts = [t for row in rows for t in row if t]
        if sum(map(len, texts)) / len(texts) > 40:  # columns of prose, not a table
            continue
        found.append(rows)
    return found


_TABLE = re.compile(r"(?:^[ ]*\|.*(?:\n|\Z))+", re.M)


def _words(text: str) -> Counter[str]:
    lines = [line for line in text.split("\n") if line.strip(" |:-")]
    return Counter(re.sub(r"<br>|\\?\|", " ", " ".join(lines)).split())


def _replace_merged(markdown: str, rows: list[list[str]]) -> str | None:
    """Swap a table whose rows were merged for the grid with the same words and more rows."""
    want = Counter(" ".join(t for row in rows for t in row).split())
    for found in _TABLE.finditer(markdown):
        lines = found[0].strip().split("\n")
        if len(lines) - 1 < len(rows) and _words(found[0]) == want:
            return f"{markdown[: found.start()]}{table(rows)}\n{markdown[found.end() :]}"
    return None


def rebuild(markdown: str, textpage: pdfium.PdfTextPage) -> tuple[str, int, int]:
    """Return (markdown, tables rebuilt, tables left as plain text)."""
    done = doubts = 0
    for rows in grids(lines_of(textpage)):
        words = " ".join(t for row in rows for t in row if t).split()
        if len(words) > 2000:
            continue
        pattern = r"(?:#+\s+)?" + r"(?:\s|#)+".join(map(re.escape, words))
        places = list(re.finditer(r"(?<![^\s])" + pattern + r"(?!\S)", markdown))
        if len(places) == 1:
            start, end = places[0].span()
            markdown = f"{markdown[:start].rstrip()}\n\n{table(rows)}\n\n{markdown[end:].lstrip()}".strip()
            done += 1
            continue
        if (swapped := _replace_merged(markdown, rows)) is not None:
            markdown = swapped
            done += 1
            continue
        in_tables = " ".join(line for line in markdown.split("\n") if line.lstrip().startswith("|"))
        texts = [t for row in rows for t in row if t]
        if len(rows[0]) >= 3 and sum(cell(t) in in_tables for t in texts) < 0.6 * len(texts):
            doubts += 1
    # Several cells of one row with line breaks: probably more rows merged into one.
    doubts += any(line.startswith("|") and len(re.findall(r"<br>[^|]*\|", line)) >= 2 for line in markdown.split("\n"))
    return markdown, done, doubts
