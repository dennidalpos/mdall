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

from ..core.textio import squeeze, table

_MAX_CHARS = 20_000
# How PDFium writes the hyphen of a word split between two lines.
_SPLIT = re.compile(r"[\xad\x02\ufffe]")
_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)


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


def as_form(lines: list[Line]) -> str:
    """Receipts and forms row by row, so that each amount stays with its label. Empty for prose."""
    cells = [c.text for line in lines for c in line.cells]
    if sum(len(c) for c in cells if len(c) > 45) > 0.3 * sum(map(len, cells)):
        return ""
    return _SPLIT.sub("-", "\n".join("   ".join(c.text for c in line.cells) for line in lines))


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
    for idx, line in enumerate(lines):
        previous = blocks[-1][-1] if blocks[-1] else None
        next_line = lines[idx + 1] if idx + 1 < len(lines) else None
        centered_header = (
            len(line.cells) == 1
            and len(line.cells[0].text) <= 30
            and previous is not None
            and len(previous.cells) >= 2
            and next_line is not None
            and len(next_line.cells) >= 2
            and previous.y - line.y <= 1.8 * line.size
            and line.y - next_line.y <= 1.8 * line.size
        )
        if (len(line.cells) < 2 and not centered_header) or (previous and previous.y - line.y > 3 * line.size):
            blocks.append([])
        if len(line.cells) >= 2 or centered_header:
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
        if len(block) >= 4:
            for k in (3, 2):
                if k >= len(rows):
                    continue
                tight = all(block[i].y - block[i + 1].y <= 1.45 * block[i].size for i in range(k - 1))
                header_no_digits = not any(re.search(r"\d", cell) for row in rows[:k] for cell in row if cell)
                data_has_digit = any(re.search(r"\d", cell) for cell in rows[k] if cell)
                if tight and header_no_digits and data_has_digit:
                    merged = [" ".join(rows[i][col] for i in range(k) if rows[i][col]).strip() for col in range(len(columns))]
                    rows = [merged, *rows[k:]]
                    break
        found.append(rows)
    return found


def definitions(lines: list[Line]) -> list[list[list[str]]]:
    """Runs of at least three short terms, each with its description in a second column."""
    found: list[list[list[str]]] = []
    rows: list[list[str]] = []
    first = second = last = 0.0
    for line in [*lines, Line(-1e9, 1, [])]:
        at = [c.left for c in line.cells]
        close = bool(rows) and last - line.y <= 3 * line.size
        if close and len(at) == 1 and abs(at[0] - second) < 3:
            rows[-1][1] += f" {line.cells[0].text}"
        elif close and len(at) == 2 and abs(at[0] - first) < 3 and abs(at[1] - second) < 3:
            rows.append([c.text for c in line.cells])
        else:
            if len(rows) >= 3:
                found.append(rows)
            rows = [[c.text for c in line.cells]] if len(at) == 2 else []
            first, second = at if rows else (0.0, 0.0)
        last = line.y
    return [rows for rows in found if _are_terms([row[0] for row in rows])]


def _are_terms(texts: list[str]) -> bool:
    """Not list numbers, bullets, or the left column of a page of prose."""
    short = all(len(t) <= 40 for t in texts) and sum(map(len, texts)) / len(texts) <= 25
    named = sum(len(re.sub(r"[\W\d_]", "", t)) >= 2 and not t[0].islower() for t in texts)
    return short and named >= 0.8 * len(texts)


_TABLE = re.compile(r"(?:^[ ]*\|.*(?:\n|\Z))+", re.M)


def _words(text: str) -> Counter[str]:
    lines = [line for line in text.split("\n") if line.strip(" |:-")]
    return Counter(re.sub(r"<br\s*/?>|\\?\|", " ", " ".join(lines), flags=re.IGNORECASE).split())


def _replace_merged(markdown: str, rows: list[list[str]]) -> str | None:
    """Swap a table whose rows were merged for the grid with the same words and more rows."""
    want = Counter(" ".join(t for row in rows for t in row).split())
    for found in _TABLE.finditer(markdown):
        lines = found[0].strip().split("\n")
        if len(lines) - 1 < len(rows) and _words(found[0]) == want:
            return f"{markdown[: found.start()]}{table(rows)}\n{markdown[found.end() :]}"
    return None


def loose_form(markdown: str, lines: list[Line], text: str) -> str:
    """The page row by row, if it is a form that the layout engine left out of tables. Otherwise empty."""
    form = as_form(lines)
    # Characters, not words: the engine puts the spaces between words in other places.
    have = Counter("".join(form.split()))
    tables = Counter("".join(_words("".join(_TABLE.findall(markdown))).elements()))
    # Tables that the engine did find also keep the columns, which rows of text cannot.
    if (have & tables).total() > 0.5 * have.total():
        return ""
    # Some characters have no position. Every one on the page must be in the rows.
    return "" if Counter("".join(_SPLIT.sub("-", text).split())) - have else form


_AMOUNT = re.compile(r"[-+*]?\d[\d.,/:%€-]*")


def _tokens(text: str) -> list[str]:
    return _BR.sub(" ", text).split()


def _is_list(run: list[Line]) -> bool:
    """Every line is an entry of its own, with amounts. Wrapped text is not."""
    first = _columns(run)[0][1]
    named = sum(line.cells[0].left <= first for line in run)
    amounts = sum(any(_AMOUNT.fullmatch(c.text) for c in line.cells[1:]) for line in run)
    return named >= 0.8 * len(run) and amounts >= 0.5 * len(run)


def _split_row(cells: list[str], lines: list[Line]) -> list[list[str]] | None:
    """The lines of the page that were merged in one row. Every word stays in its column."""
    left = [Counter(_tokens(c)) for c in cells]
    whole = sum(left, Counter())
    run: list[Line] = []
    for start in range(len(lines)):
        used: Counter[str] = Counter()
        end = start
        while end < len(lines) and (more := used + Counter(w for c in lines[end].cells for w in c.text.split())) <= whole:
            used, end = more, end + 1
        if end - start > len(run):
            run, covered = lines[start:end], used.total()
    if len(run) < 3 or covered < 0.8 * whole.total() or not _is_list(run):
        return None
    columns = _columns(run)
    places = [[next(i for i, (a, b) in enumerate(columns) if a <= c.left <= b) for c in line.cells] for line in run]
    groups = [Counter[str]() for _ in columns]
    for line, at in zip(run, places, strict=True):
        for cell, column in zip(line.cells, at, strict=True):
            groups[column].update(cell.text.split())
    # Both sides go from left to right, and a cell can hold more than one group.
    target, cell_at = [], 0
    for group in groups:
        while cell_at < len(cells) and not group <= left[cell_at]:
            cell_at += 1
        if cell_at == len(cells):
            return None
        left[cell_at] -= group
        target.append(cell_at)
    rows = []
    for line, at in zip(run, places, strict=True):
        row = [""] * len(cells)
        for cell, column in zip(line.cells, at, strict=True):
            row[target[column]] = f"{row[target[column]]} {cell.text}".strip()
        rows.append(row)
    if any(left):  # words of a cell that goes on below the list
        rows.append(
            [" ".join(w for w in dict.fromkeys(_tokens(c)) for _ in range(rest[w])) for c, rest in zip(cells, left, strict=True)]
        )
    return rows


def _split_rows(markdown: str, lines: list[Line]) -> tuple[str, int]:
    result: list[str] = []
    done = held = 0
    for text in markdown.split("\n"):
        cells = re.split(r"(?<!\\)\|", text.strip()[1:-1]) if text.startswith("|") and text.rstrip().endswith("|") else []
        rows = _split_row(cells, lines) if sum(len(_tokens(c)) >= 3 for c in cells) >= 2 else None
        if rows is None:
            # The separator must stay under the first row of the table.
            if held and set(text) <= set("|-: "):
                result.insert(held, text)
            else:
                result.append(text)
            held = 0
            continue
        opens = not result or not result[-1].startswith("|")
        held = len(result) + 1 if opens else 0
        result += [f"|{'|'.join(row)}|" for row in rows]
        done += 1
    return "\n".join(result), done


_MARKS = re.compile(r"#+|[-*+]")


def _place(markdown: str, wanted: list[str]) -> tuple[int, int] | None:
    """The only stretch of text made of exactly these words, in any order."""
    tokens = [m for m in re.finditer(r"\S+", markdown) if not _MARKS.fullmatch(m[0])]
    size = len(wanted)
    diff = Counter(wanted)
    places = []
    for i, token in enumerate(tokens):
        for word, step in ((token[0], -1), (tokens[i - size][0] if i >= size else None, 1)):
            if word is not None:
                diff[word] += step
                if not diff[word]:
                    del diff[word]
        if not diff:
            places.append((tokens[i - size + 1].start(), token.end()))
    if len(places) != 1:
        return None
    start, end = places[0]
    line = markdown.rfind("\n", 0, start) + 1
    return (line if not markdown[line:start].strip("#-*+ ") else start), end


def _put(markdown: str, start: int, end: int, rows: list[list[str]]) -> str:
    return f"{markdown[:start].rstrip()}\n\n{table(rows)}\n\n{markdown[end:].lstrip()}".strip()


def _in_tables(markdown: str, rows: list[list[str]]) -> bool:
    """Most of these cells are already in a table."""
    lines = " ".join(line for line in markdown.split("\n") if line.lstrip().startswith("|"))
    lines = squeeze(_BR.sub("", lines))
    texts = [t for row in rows for t in row if t]
    return sum(squeeze(t) in lines for t in texts) >= 0.6 * len(texts)


def _collapse_spanned_columns(parsed: list[list[str]]) -> list[list[str]]:
    """Merge a sparse empty-header column into its unique disjoint headed neighbor."""
    if len(parsed[0]) < 3 or len(parsed) < 4:
        return parsed
    rows = [list(r) for r in parsed]
    while True:
        ncols = len(rows[0])
        if ncols < 3:
            break
        header = rows[0]
        data_rows = rows[2:]
        non_sep = [header, *data_rows]
        merge: tuple[int, int] | None = None
        for c in range(ncols):
            if header[c].strip():
                continue
            populated = sum(bool(row[c].strip()) for row in data_rows)
            if not (0 < populated <= max(1, len(data_rows) // 3)):
                continue
            neighbors = [
                n
                for n in (c - 1, c + 1)
                if 0 <= n < ncols and header[n].strip() and all(not (row[c].strip() and row[n].strip()) for row in non_sep)
            ]
            if len(neighbors) == 1:
                merge = (c, neighbors[0])
                break
        if merge is None:
            break
        c, target = merge
        for row in data_rows:
            if row[c].strip():
                row[target] = row[c]
        rows = [[row[i] for i in range(ncols) if i != c] for row in rows]
    return rows


def _drop_empty_columns(markdown: str) -> str:
    """Drop columns that are completely empty in every non-separator row of a Markdown table."""

    def clean(match: re.Match[str]) -> str:
        raw_block = match[0]
        trailing = "\n" if raw_block.endswith("\n") else ""
        lines = raw_block.rstrip("\n").split("\n")
        if len(lines) < 2:
            return raw_block
        parsed: list[list[str]] = []
        for line in lines:
            stripped = line.strip()
            if not (stripped.startswith("|") and stripped.endswith("|")):
                return raw_block
            parsed.append(re.split(r"(?<!\\)\|", stripped[1:-1]))
        ncols = len(parsed[0])
        if ncols <= 1 or any(len(row) != ncols for row in parsed):
            return raw_block
        sep = parsed[1]
        if not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in sep):
            return raw_block
        non_sep = [row for idx, row in enumerate(parsed) if idx != 1]
        keep = [col for col in range(ncols) if any(row[col].strip() for row in non_sep)]
        if not keep:
            return raw_block
        cur = [[row[col] for col in keep] for row in parsed] if len(keep) < ncols else parsed
        cur = _collapse_spanned_columns(cur)
        if len(cur) >= 5:
            header = cur[0]
            data_only = cur[2:]
            cur_ncols = len(header)
            if cur_ncols > 1 and sum(bool(header[col].strip()) for col in range(cur_ncols)) / cur_ncols >= 0.75:
                pruned = [
                    col
                    for col in range(cur_ncols)
                    if any(row[col].strip() for row in data_only) or bool(re.search(r"<br\s*/?>|\d", header[col], re.IGNORECASE))
                ]
                if pruned and len(pruned) < cur_ncols:
                    cur = [[row[col] for col in pruned] for row in cur]
        if cur == parsed:
            return raw_block
        rebuilt_lines = ["|" + "|".join(row) + "|" for row in cur]
        return "\n".join(rebuilt_lines) + trailing

    return _TABLE.sub(clean, markdown)


def _clean_cell_breaks(cell: str) -> str:
    lead = " " if cell.startswith(" ") else ""
    trail = " " if cell.endswith(" ") else ""
    inner = cell.strip()
    if not inner:
        return cell
    inner = re.sub(r"^(?:<br\s*/?>\s*)+", "", inner, flags=re.IGNORECASE)
    inner = re.sub(r"(?:\s*<br\s*/?>)+$", "", inner, flags=re.IGNORECASE)
    inner = re.sub(r"(?:<br\s*/?>\s*){2,}", "<br>", inner, flags=re.IGNORECASE)
    inner = _BR.sub("<br>", inner)
    if not inner:
        return lead if lead and not trail else (" " if lead and trail else "")
    return f"{lead}{inner}{trail}"


def _clean_tables(markdown: str) -> str:
    """Clean cell line breaks, drop empty data rows, and drop completely empty columns."""

    def clean(match: re.Match[str]) -> str:
        raw_block = match[0]
        trailing = "\n" if raw_block.endswith("\n") else ""
        lines = raw_block.rstrip("\n").split("\n")
        if len(lines) < 2:
            return raw_block
        parsed: list[list[str]] = []
        for line in lines:
            stripped = line.strip()
            if not (stripped.startswith("|") and stripped.endswith("|")):
                return raw_block
            parsed.append(re.split(r"(?<!\\)\|", stripped[1:-1]))
        ncols = len(parsed[0])
        if ncols < 1 or any(len(row) != ncols for row in parsed):
            return raw_block
        if not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in parsed[1]):
            return raw_block
        cleaned_rows: list[list[str]] = []
        for idx, row in enumerate(parsed):
            if idx == 1:
                cleaned_rows.append(row)
                continue
            new_row = [_clean_cell_breaks(cell) for cell in row]
            if idx >= 2 and not any(cell.strip() for cell in new_row):
                continue
            cleaned_rows.append(new_row)
        rebuilt_lines = ["|" + "|".join(row) + "|" for row in cleaned_rows]
        return "\n".join(rebuilt_lines) + trailing

    return _drop_empty_columns(_TABLE.sub(clean, markdown))


def _has_merged_rows(markdown: str) -> bool:
    """True when any table data row has at least two cells with multi-row line breaks."""
    for match in _TABLE.finditer(markdown):
        lines = match[0].rstrip("\n").split("\n")
        if len(lines) < 3:
            continue
        parsed: list[list[str]] = []
        valid = True
        for line in lines:
            stripped = line.strip()
            if not (stripped.startswith("|") and stripped.endswith("|")):
                valid = False
                break
            parsed.append(re.split(r"(?<!\\)\|", stripped[1:-1]))
        if not valid:
            continue
        ncols = len(parsed[0])
        if ncols < 2 or any(len(row) != ncols for row in parsed):
            continue
        if not all(re.fullmatch(r"\s*:?-+:?\s*", cell) for cell in parsed[1]):
            continue
        for row in parsed[2:]:
            merged_cells = 0
            for cell in row:
                inner = cell.strip()
                inner = re.sub(r"^(?:<br\s*/?>\s*)+", "", inner, flags=re.IGNORECASE)
                inner = re.sub(r"(?:\s*<br\s*/?>)+$", "", inner, flags=re.IGNORECASE)
                if re.search(r"<br\s*/?>\s*<br\s*/?>", inner, re.IGNORECASE) or len(_BR.findall(inner)) >= 2:
                    merged_cells += 1
            if merged_cells >= 2:
                return True
    return False


def rebuild(markdown: str, lines: list[Line]) -> tuple[str, int, int]:
    """Return (markdown, tables rebuilt, tables left as plain text)."""
    done = doubts = 0
    for rows in grids(lines):
        words = " ".join(t for row in rows for t in row if t).split()
        if len(words) > 2000:
            continue
        pattern = r"(?:#+\s+)?" + r"(?:\s|#)+".join(map(re.escape, words))
        places = list(re.finditer(r"(?<![^\s])" + pattern + r"(?!\S)", markdown))
        if len(places) == 1:
            markdown = _put(markdown, *places[0].span(), rows)
            done += 1
        elif (swapped := _replace_merged(markdown, rows)) is not None:
            markdown = swapped
            done += 1
        elif len(rows[0]) >= 3 and not _in_tables(markdown, rows):
            doubts += 1
    for rows in definitions(lines):
        if _in_tables(markdown, rows):
            continue
        # The layout engine reads all the terms first, then all the descriptions.
        if place := _place(markdown, " ".join(t for row in rows for t in row).split()):
            markdown = _put(markdown, *place, rows)
            done += 1
        else:
            doubts += 1
    markdown, split = _split_rows(markdown, lines)
    done += split
    # Several cells of one data row with multi-row line breaks: probably more rows merged into one.
    doubts += int(_has_merged_rows(markdown))
    markdown = _clean_tables(markdown)
    return markdown, done, doubts
