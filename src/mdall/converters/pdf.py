"""PDF: layout from OpenDataLoader, checked page by page against the raw text layer."""

from __future__ import annotations

import ctypes
import importlib.resources
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from ..core.models import ASSET_SCHEME, ConversionError, Job, Options, Result
from ..core.resources import NO_WINDOW, java
from ..core.textio import squeeze
from . import ocr
from .pdf_clean import Headings, edges, running, strip_margin_lines, strip_margins, unbox_images, words
from .pdf_tables import as_form, lines_of, loose_form, rebuild

_PAGE = "<!-- mdall-page-7f3a: %page-number% -->"
_PAGE_RE = re.compile(r"<!-- mdall-page-7f3a: (\d+) -->")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(<?input_images/([^)>]+)>?\)")
# A word split between two lines. PDFium marks most of the hyphens with a control character.
_HYPHEN = re.compile(r"[\xad\x02\ufffe](?:\r?\n)?|(?<=[^\W\d_])-\r?\n(?=[^\W\d_])")
# The layout engine writes Markdown for browsers. An agent reads the source, so keep plain characters.
_ENTITIES = (("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&"))
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"})


def _short(path: Path) -> str:
    """The Java launcher cannot read paths outside the system code page. Use the 8.3 form."""
    text = str(path)
    if text.isascii() or sys.platform != "win32":
        return text
    buffer = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetShortPathNameW(text, buffer, len(buffer))
    return buffer.value if size else text


def _layout(folder: Path, timeout: float) -> dict[int, str]:
    jar = importlib.resources.files("opendataloader_pdf") / "jar" / "opendataloader-pdf-cli.jar"
    # Relative ASCII names, whatever the document is called.
    command = [java(), "-Djava.io.tmpdir=.", "-Djava.awt.headless=true", "-jar", _short(Path(str(jar))), "input.pdf"]
    command += ["-o", "out", "-f", "markdown", "-q", "--image-output", "external"]
    # The default ratio (0.17) glues words together in justified text.
    command += ["--markdown-page-separator", _PAGE, "--space-ratio", "0.12"]
    # Without this it also drops boxes and table rows that come back on a nearby page.
    command += ["--include-header-footer"]
    done = subprocess.run(command, cwd=folder, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, check=False)
    output = folder / "out" / "input.md"
    if done.returncode or not output.exists():
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip()[-300:] or f"exit code {done.returncode}")
    markdown = output.read_text("utf-8").translate(_LIGATURES)
    for entity, char in _ENTITIES:
        markdown = markdown.replace(entity, char)
    pieces = _PAGE_RE.split(unbox_images(markdown))
    return {int(number): text.strip() for number, text in zip(pieces[1::2], pieces[2::2], strict=True)}


def _coverage(want: Counter[str], actual: str) -> float:
    """Share of the words of the text layer that are in the Markdown."""
    missing = want - words(actual)
    if not missing:
        return 1.0
    # The text layer often has no space between two table cells: look for long words without spaces.
    letters = squeeze(actual)
    lost = sum(n for word, n in missing.items() if len(word) < 8 or squeeze(word) not in letters)
    return 1 - lost / want.total()


def _hidden_text(page: pdfium.PdfPage) -> bool:
    """Scanners lay the text they recognize, invisible, over the picture of the page."""
    hidden = total = 0
    alpha = ctypes.c_uint()
    rest = [ctypes.c_uint() for _ in range(3)]
    for item in page.get_objects([raw.FPDF_PAGEOBJ_TEXT]):
        total += 1
        invisible = raw.FPDFTextObj_GetTextRenderMode(item.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE
        if invisible or (raw.FPDFPageObj_GetFillColor(item.raw, *rest, alpha) and alpha.value == 0):
            hidden += 1
    return hidden > 0.8 * total


def _image_share(page: pdfium.PdfPage) -> float:
    width, height = page.get_size()
    best = 0.0
    for item in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        left, bottom, right, top = item.get_bounds()
        best = max(best, (min(right, width) - max(left, 0)) * (min(top, height) - max(bottom, 0)) / (width * height))
    return best


def _broken(text: str) -> bool:
    """The font has no usable character map, so the text layer is gibberish."""
    bad = sum(c == "\ufffd" or "\ue000" <= c <= "\uf8ff" for c in text)
    return bad > len(text) * 0.2


def _pages(numbers: list[int]) -> str:
    return ("page " if len(numbers) == 1 else "pages ") + ", ".join(map(str, numbers))


def convert(job: Job, options: Options, ext: str) -> Result:
    result = Result("", "opendataloader-pdf")
    with tempfile.TemporaryDirectory(prefix="mdall-pdf-", ignore_cleanup_errors=True) as tmp:
        folder = Path(tmp)
        shutil.copyfile(job.source, folder / "input.pdf")
        try:
            document = pdfium.PdfDocument(folder / "input.pdf")
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower():
                raise ConversionError("password_protected", "The PDF is protected by a password") from e
            raise ConversionError("corrupt_file", f"The PDF cannot be read: {e}") from e
        try:
            _fill(result, document, folder, options)
        finally:
            document.close()
    return result


def _fill(result: Result, document: pdfium.PdfDocument, folder: Path, options: Options) -> None:
    result.title = (document.get_metadata_dict().get("Title") or "").strip()
    result.metadata = {"pages": len(document)}
    try:
        layout = _layout(folder, options.timeout)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        layout = {}
        result.warn("layout_engine_failed", f"Plain text only, without headings and tables ({' '.join(str(e).split())[:200]})")
    failed = not layout
    parts: list[str] = []
    unread: list[int] = []
    empty: list[int] = []
    low: list[int] = []
    traced: list[int] = []
    rebuilt: list[int] = []
    unsure: list[int] = []
    positions = []
    borders = []
    for page in document:
        textpage = page.get_textpage()
        positions.append(lines_of(textpage))
        borders.append(edges(positions[-1], page.get_height()))
        textpage.close()
        page.close()
    margins = running(borders)
    headings = Headings(document)
    for number, page in enumerate(document, 1):
        margin = margins[number - 1]
        textpage = page.get_textpage()
        text = textpage.get_text_bounded().translate(_LIGATURES)
        body = layout.get(number, "")
        letters = len("".join(text.split()))
        share = _image_share(page)
        broken = letters > 0 and _broken(text)
        scanned = letters < 20 or broken or (share > 0.5 and letters < 200)
        if letters >= 20 and not broken and share > 0.8 and _hidden_text(page):
            traced.append(number)
            pictures = "\n\n".join(m[0] for m in _IMAGE_RE.finditer(body))
            plain = strip_margin_lines(as_form(positions[number - 1]) or _HYPHEN.sub("", text), margin)
            body = f"{pictures}\n\n<!-- text recognized by the scanner -->\n\n{plain}".strip()
        elif letters and not broken:
            body = headings.fix(number, strip_margins(body, margin))
            body, done, doubts = rebuild(body, positions[number - 1])
            form = loose_form(body, positions[number - 1], text) if doubts else ""
            if done and not form:
                rebuilt.append(number)
            if doubts:  # also for a form: its rows are safe, but an empty cell no longer shows
                unsure.append(number)
            want = words(_HYPHEN.sub("", text)) - margin
            covered = _coverage(want, body)
            if form:
                pictures = "\n\n".join(m[0] for m in _IMAGE_RE.finditer(body))
                body = f"{pictures}\n\n{strip_margin_lines(form, margin)}".strip()
            elif failed or covered < 0.5:
                pictures = "\n\n".join(m[0] for m in _IMAGE_RE.finditer(body))
                body = f"{pictures}\n\n{strip_margin_lines(_HYPHEN.sub('', text), margin)}".strip()
                if not failed:
                    low.append(number)
            elif covered < 0.8 and letters > 100:
                low.append(number)
        if scanned:
            # Match the resolution of ordinary scans. More pixels do not read better.
            scale = min(300 / 72, ocr.LARGEST / max(page.get_size()))  # a poster would fill the memory
            image = page.render(scale=scale).to_pil()
            blank = image.convert("L").getextrema()[0] > 200
            if options.ocr == "off":
                if not blank and (share > 0.05 or broken):
                    unread.append(number)
            elif not blank:
                read, confidence, doubt = ocr.recognize(image, options, round(scale * 72))
                # The words out of order do not count: only the main text tells if the page was already read.
                main = read.partition(ocr.MISSED)[0]
                if read and (broken or _coverage(words(main), text) < 0.8):
                    ocr.note(result, f"page {number}", confidence, doubt)
                    body = f"{'' if broken else body}\n\n<!-- ocr: confidence {confidence}% -->\n\n{read}".strip()
                elif not read and letters < 20:
                    empty.append(number)
        parts.append(f"<!-- page: {number} -->\n\n{body}".strip())
        textpage.close()
        page.close()
    if unread:
        result.warn("text_not_extracted", f"{_pages(unread)}: scanned, and text recognition is off")
    if empty:
        result.warn("no_text_found", f"{_pages(empty)}: only graphics, no readable text")
    if traced:
        result.warn("scanner_text", f"{_pages(traced)}: text recognized by the scanner, it can contain mistakes")
    if low:
        result.warn("text_coverage_low", f"{_pages(low)}: some text may be missing or out of order")
    if rebuilt:
        result.warn("table_rebuilt", f"{_pages(rebuilt)}: table rebuilt from word positions")
    if unsure:
        result.warn("table_uncertain", f"{_pages(unsure)}: a table may have lost its rows or columns")

    images = folder / "out" / "input_images"

    def link(match: re.Match[str]) -> str:
        path = images / match[2]
        if path.parent == images and path.is_file():
            result.assets[path.name] = path.read_bytes()
            return f"![{match[1] or 'image'}]({ASSET_SCHEME}{path.name})"
        return "<!-- image not available -->"

    result.markdown = _IMAGE_RE.sub(link, "\n\n".join(parts))
