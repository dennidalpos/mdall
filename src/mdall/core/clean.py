"""Conservative post-processing for extracted Markdown and OCR text.

Removes invisible/control characters, trailing whitespace, dot-leader TOC padding,
decorative underscore rules, empty dash placeholder rows, 1x1 box tables,
degenerate ultra-sparse PDF grids, malformed heading markers, and OCR micro-noise
without dropping or rewriting meaningful document text.
"""

from __future__ import annotations

import re

# Zero-width, BOM, soft hyphen, and stray C0/C1 control characters (keep \n and \t).
_INVISIBLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u00ad\u200b-\u200d\u2060\ufeff]")
# Unicode space variants normalized to ordinary ASCII space.
_UNICODE_SPACES = re.compile(r"[\xa0\u1680\u2000-\u200a\u202f\u205f\u3000]")
# Fenced code blocks (``` or ~~~) are passed through untouched.
_FENCE_OPEN = re.compile(r"^[ \t]*(`{3,}|~{3,})")
# Markdown table block.
_TABLE = re.compile(r"(?:^[ ]*\|.*(?:\n|\Z))+", re.M)
_SEP_CELL = re.compile(r"\s*:?-+:?\s*")
_BR_TAG = re.compile(r"<br\s*/?>", re.IGNORECASE)

# Orphan TOC dot-leader line (only dots, spaces, optional page number).
_ORPHAN_DOTS = re.compile(r"^[ \t]*(?:\.{3,}|(?:\.[ \t]+){3,}\.?)[ \t]*\d*[ \t]*$")
# Inline TOC dot leaders (4+ consecutive dots, or 4+ spaced dots). Preserves normal 3-dot ellipsis "...".
_INLINE_DOTS = re.compile(r"[ \t]*(?:\.{4,}|(?:\.[ \t]+){4,}\.?)[ \t]*")
# Standalone decorative underscore / signature lines (4+ underscores not attached to alphanumerics).
_DECORATIVE_UNDERSCORES = re.compile(r"(?<![A-Za-z0-9])_{4,}(?![A-Za-z0-9])")
# Placeholder lines containing 2+ space-separated dashes (e.g. "-   -"), never touching "---".
_DASH_PLACEHOLDER = re.compile(r"^[ \t]*[-–—](?:[ \t]+[-–—])+[ \t]*$")
# Heading with spurious leading list bullet (e.g. "# - 1 Sede").
_HEADING_BULLET = re.compile(r"^(#{1,6})[ \t]+-[ \t]+(\S.*)$")

# OCR-specific patterns.
_OCR_HYPHEN_WRAP = re.compile(r"(?<=[^\W\d_])-[ \t]*\n[ \t]*(?=[a-zà-öø-ÿ])")
_OCR_DASH_MINUS = re.compile(r"(?<!\S)[—–](?=\d)")
_OCR_MULTI_TIMES = re.compile(r"(?:[ \t]*×){2,}[ \t]*")
_OCR_KEEP_LINE = re.compile(r"[^\W_]|\[\?\]|[€$£%]")


def _normalize_chars(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", text)
    return _UNICODE_SPACES.sub(" ", text)


def _parse_table(raw_block: str) -> tuple[list[list[str]], str] | None:
    trailing = "\n" if raw_block.endswith("\n") else ""
    lines = raw_block.rstrip("\n").split("\n")
    if len(lines) < 2:
        return None
    parsed: list[list[str]] = []
    for line in lines:
        stripped = line.strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            return None
        parsed.append(re.split(r"(?<!\\)\|", stripped[1:-1]))
    ncols = len(parsed[0])
    if ncols < 1 or any(len(row) != ncols for row in parsed):
        return None
    if not all(_SEP_CELL.fullmatch(cell) for cell in parsed[1]):
        return None
    return parsed, trailing


def _tidy_cell(cell: str) -> str:
    """Normalize internal spaces inside a table cell while keeping edge padding style."""
    if not cell.strip():
        return " " if cell else ""
    lead = " " if cell.startswith(" ") else ""
    trail = " " if cell.endswith(" ") else ""
    inner = re.sub(r"[ \t]{2,}", " ", cell.strip())
    return f"{lead}{inner}{trail}"


def _clean_markdown_tables(text: str, *, compact_pdf_tables: bool) -> str:
    """Unwrap 1x1 box tables, tidy cell spaces, and (for PDFs) compact degenerate sparse grids."""

    def transform(match: re.Match[str]) -> str:
        raw_block = match[0]
        result = _parse_table(raw_block)
        if result is None:
            return raw_block
        parsed, trailing = result
        ncols = len(parsed[0])

        # 1x1 header-only box table: decorative bordered box, not tabular data.
        if ncols == 1 and len(parsed) == 2:
            raw_cell = parsed[0][0]
            parts = [re.sub(r"[ \t]{2,}", " ", part).strip() for part in _BR_TAG.split(raw_cell)]
            lines = [p for p in parts if p]
            return ("\n".join(lines) + trailing) if lines else ""

        # Tidy internal cell spaces in non-separator rows.
        cleaned: list[list[str]] = [row if idx == 1 else [_tidy_cell(cell) for cell in row] for idx, row in enumerate(parsed)]

        if compact_pdf_tables:
            # Step A: drop columns completely empty in every non-separator row.
            if ncols > 1:
                non_sep = [row for idx, row in enumerate(cleaned) if idx != 1]
                keep = [col for col in range(ncols) if any(row[col].strip() for row in non_sep)]
                if keep and len(keep) < ncols:
                    cleaned = [[row[col] for col in keep] for row in cleaned]
                    ncols = len(keep)

            # Step B: for real tables with a populated header row (>=75% filled) and >=3 data rows,
            # drop columns whose data rows are all empty and whose header is a plain label (no <br>, no digits).
            if ncols > 1 and len(cleaned) >= 5:
                header = cleaned[0]
                data_only = cleaned[2:]
                header_fill = sum(bool(cell.strip()) for cell in header) / ncols
                if header_fill >= 0.75:
                    keep = [
                        col
                        for col in range(ncols)
                        if any(row[col].strip() for row in data_only)
                        or bool(_BR_TAG.search(header[col]))
                        or bool(re.search(r"\d", header[col]))
                    ]
                    if keep and len(keep) < ncols:
                        cleaned = [[row[col] for col in keep] for row in cleaned]
                        ncols = len(keep)

            # Step C: re-check if pruning left a 1x1 header-only box table.
            if ncols == 1 and len(cleaned) == 2:
                parts = [re.sub(r"[ \t]{2,}", " ", part).strip() for part in _BR_TAG.split(cleaned[0][0])]
                lines = [p for p in parts if p]
                return ("\n".join(lines) + trailing) if lines else ""

            # Step D: compact degenerate ultra-sparse PDF layout grids (e.g. multi-section payslips).
            non_sep = [row for idx, row in enumerate(cleaned) if idx != 1]
            if ncols >= 10 and len(non_sep) >= 4:
                total_cells = ncols * len(non_sep)
                empty_cells = sum(1 for row in non_sep for cell in row if not cell.strip())
                if empty_cells / total_cells >= 0.75:
                    compacted_lines: list[str] = []
                    for row in non_sep:
                        values = []
                        for cell in row:
                            flat = re.sub(r"[ \t]{2,}", " ", _BR_TAG.sub(" ", cell)).strip()
                            if flat:
                                values.append(flat)
                        if values:
                            compacted_lines.append(" | ".join(values))
                    return ("\n".join(compacted_lines) + trailing) if compacted_lines else ""

        rebuilt = ["|" + "|".join(row) + "|" for row in cleaned]
        return "\n".join(rebuilt) + trailing

    return _TABLE.sub(transform, text)


def _clean_prose_line(line: str) -> str | None:
    """Clean a single non-table, non-code line. Returns None to drop the line."""
    line = line.rstrip(" \t")
    if not line:
        return ""
    if _ORPHAN_DOTS.match(line):
        return None
    if _DASH_PLACEHOLDER.match(line):
        return None
    if re.fullmatch(r"[ \t]*_{4,}[ \t]*", line):
        return None

    # Compress inline TOC dot leaders (4+ dots) to a single space.
    if "...." in line or ". . . ." in line:
        line = _INLINE_DOTS.sub(" ", line).rstrip(" \t")
        if not line:
            return None

    # Remove decorative underscore / signature lines without touching identifiers.
    if "____" in line:
        line = _DECORATIVE_UNDERSCORES.sub(" ", line)
        line = re.sub(r"[ \t]{2,}", " ", line).strip()
        if not line:
            return None

    # Fix heading with spurious leading bullet ("# - 1 Sede" -> "# 1 Sede").
    if m := _HEADING_BULLET.match(line):
        line = f"{m[1]} {m[2]}"

    return line


def clean_markdown(text: str, *, compact_pdf_tables: bool = False) -> str:
    """Clean extracted Markdown while leaving fenced code blocks untouched."""
    if not text:
        return ""
    text = _normalize_chars(text)

    # Split into fenced code segments and normal Markdown segments so code is never altered.
    lines = text.split("\n")
    segments: list[tuple[bool, list[str]]] = []  # (is_code, lines)
    fence_char = ""
    fence_len = 0
    buf: list[str] = []
    in_code = False

    for line in lines:
        if not in_code:
            if m := _FENCE_OPEN.match(line):
                if buf:
                    segments.append((False, buf))
                    buf = []
                in_code = True
                fence_char = m[1][0]
                fence_len = len(m[1])
                buf = [line]
            else:
                buf.append(line)
        else:
            buf.append(line)
            stripped = line.strip()
            if stripped and set(stripped) == {fence_char} and len(stripped) >= fence_len:
                segments.append((True, buf))
                buf = []
                in_code = False
                fence_char = ""
                fence_len = 0
    if buf:
        segments.append((in_code, buf))

    out_segments: list[str] = []
    for is_code, seg_lines in segments:
        if is_code:
            out_segments.append("\n".join(seg_lines))
            continue
        chunk = "\n".join(seg_lines)
        chunk = _clean_markdown_tables(chunk, compact_pdf_tables=compact_pdf_tables)
        cleaned_lines: list[str] = []
        for raw_line in chunk.split("\n"):
            if raw_line.lstrip().startswith("|"):
                cleaned_lines.append(raw_line.rstrip(" \t"))
                continue
            cleaned = _clean_prose_line(raw_line)
            if cleaned is not None:
                cleaned_lines.append(cleaned)
        # Collapse runs of 3+ consecutive single-dash-only lines (empty printed form rows).
        collapsed: list[str] = []
        i = 0
        while i < len(cleaned_lines):
            if re.fullmatch(r"[ \t]*-[ \t]*", cleaned_lines[i]):
                j = i
                while j < len(cleaned_lines) and re.fullmatch(r"[ \t]*-[ \t]*", cleaned_lines[j]):
                    j += 1
                if j - i < 3:
                    collapsed.extend(cleaned_lines[i:j])
                i = j
            else:
                collapsed.append(cleaned_lines[i])
                i += 1
        out_segments.append("\n".join(collapsed))

    joined = "\n".join(out_segments)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def clean_ocr_output(text: str) -> str:
    """Conservative cleanup for OCR text (RapidOCR and Tesseract).

    - Normalizes invisible/control chars and Unicode spaces.
    - Strips trailing whitespace per line.
    - Rejoins words hyphenated across line breaks in prose (e.g. "ce-\\nlebra" -> "celebra").
    - Normalizes em/en-dash minus signs before numbers (e.g. "—0.10" -> "-0.10").
    - Strips repeated inline multiplication-sign noise (e.g. "× × × ×").
    - Drops standalone symbol-only OCR noise lines (e.g. "××", "*", "* *"), preserving "[?]".
    """
    if not text:
        return ""
    text = _normalize_chars(text)
    lines = [line.rstrip(" \t") for line in text.split("\n")]
    text = "\n".join(lines)
    text = _OCR_HYPHEN_WRAP.sub("", text)
    text = _OCR_DASH_MINUS.sub("-", text)

    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            cleaned_lines.append("")
            continue
        if "×" in line:
            line = _OCR_MULTI_TIMES.sub(" ", line).strip()
        if not line:
            continue
        if not _OCR_KEEP_LINE.search(line):
            continue
        cleaned_lines.append(line.rstrip(" \t"))

    return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned_lines)).strip()
