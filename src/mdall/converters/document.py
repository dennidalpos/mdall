"""Office, web, e-mail and e-book files, through Docling's format parsers (no models)."""

from __future__ import annotations

import functools
import io
import re
import zipfile
from pathlib import Path

from ..core.models import ASSET_SCHEME, ConversionError, Job, Options, Result
from ..core.textio import decode

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIPPED = {
    *("docx", "dotx", "docm", "dotm", "pptx", "potx", "ppsx", "pptm", "potm", "ppsm"),
    *("xlsx", "xlsm", "xltx", "xltm", "odt", "ott", "ods", "ots", "odp", "otp", "epub"),
}
_RENAME = {"tsv": "csv", "oga": "ogg"}
_TEXTUAL = {"csv", "tsv", "tex", "latex", "adoc", "asciidoc", "ics", "ical", "wiki", "wikitext"}
_UNIT = {"ppt": "slide", "pps": "slide", "pot": "slide", "odp": "slide", "otp": "slide", "key": "slide",
         "xls": "sheet", "xlt": "sheet", "ods": "sheet", "ots": "sheet", "num": "sheet"}  # fmt: skip
_FORMULA = re.compile(rb"<f\b[^>]*(?:/>|>[^<]*</f>)\s*(?:<v\s*/>|<v></v>)?\s*</c>")


@functools.lru_cache(maxsize=1)
def _converter():
    from docling.datamodel.backend_options import EmailBackendOptions, HTMLBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.document_converter import DocumentConverter, EmailFormatOption, HTMLFormatOption

    # Remote and local fetches are off by default in every backend, and stay off.
    return DocumentConverter(
        format_options={
            InputFormat.HTML: HTMLFormatOption(backend_options=HTMLBackendOptions(infer_furniture=False)),
            InputFormat.EMAIL: EmailFormatOption(backend_options=EmailBackendOptions(list_attachments=True)),
        }
    )


def _check(data: bytes, ext: str) -> None:
    if ext in _ZIPPED:
        if data.startswith(_OLE):
            raise ConversionError("password_protected", "The document is protected by a password")
        if not zipfile.is_zipfile(io.BytesIO(data)):
            raise ConversionError("corrupt_file", f"The file is not a valid .{ext} document")


def _uncalculated(data: bytes) -> int:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
        return sum(len(_FORMULA.findall(z.read(n))) for n in sheets)


def _tidy_spaces(document) -> None:
    """Drop the spaces used to place text on the page. They mean nothing to a reader of the text."""
    from docling_core.types.doc.labels import DocItemLabel

    for item in document.texts:
        if item.label not in (DocItemLabel.CODE, DocItemLabel.FORMULA):
            text = re.sub(r" *\n *", "\n", re.sub(r"[ \t\xa0]{2,}", " ", item.text))
            # A piece of a sentence, such as a bold word, needs the space next to it.
            part = item.parent and getattr(item.parent.resolve(document), "label", "") == "inline"
            item.text = text if part else text.strip()


def convert(job: Job, options: Options, ext: str) -> Result:
    return convert_bytes(job.source.read_bytes(), Path(job.name).stem, ext)


def convert_bytes(data: bytes, stem: str, ext: str) -> Result:
    from docling.datamodel.base_models import DocumentStream
    from docling_core.types.doc.base import ImageRefMode
    from docling_core.types.doc.document import ContentLayer

    _check(data, ext)
    result = Result("", "docling")
    if ext in _TEXTUAL:
        text, guessed = decode(data)
        if guessed:
            result.warn("encoding_guessed", f"Not UTF-8, read as {guessed}")
        data = text.encode()
    stream = DocumentStream(name=f"document.{_RENAME.get(ext, ext)}", stream=io.BytesIO(data))
    document = _converter().convert(stream).document
    if ext[:2] in ("do", "od", "ot"):
        _tidy_spaces(document)

    for number, picture in enumerate(document.pictures, 1):
        try:
            image = picture.get_image(document)
        except Exception:
            image = None
        if image is None:
            continue
        name = f"image-{number}.png"
        buffer = io.BytesIO()
        (image if image.mode in ("RGB", "RGBA", "L") else image.convert("RGBA")).save(buffer, "PNG")
        result.assets[name] = buffer.getvalue()
        picture.image.uri = Path(f"mdall-asset/{name}")

    def export(layer: ContentLayer, page: int | None = None) -> str:
        text = document.export_to_markdown(
            image_mode=ImageRefMode.REFERENCED,
            included_content_layers={layer},
            page_no=page,
            escape_html=False,
            escape_underscores=False,
            compact_tables=True,
        )
        return re.sub(r"\]\(<?mdall-asset[/\\]([^)>]+)>?\)", rf"]({ASSET_SCHEME}\1)", text).strip()

    whole = export(ContentLayer.BODY)
    unit = _UNIT.get(ext[:3])
    pages = sorted(document.pages) if unit else []
    names = [g.name for g in document.groups if g.label == "sheet"] if unit == "sheet" else []
    parts = []
    for i, page in enumerate(pages):
        text = export(ContentLayer.BODY, page)
        heading = f"<!-- {unit}: {page} -->"
        if len(names) == len(pages):
            heading += f"\n\n## {names[i]}"
        notes = export(ContentLayer.NOTES, page)
        if notes:
            text += f"\n\n**Speaker notes:** {notes}" if unit == "slide" else f"\n\n**Comments:** {notes}"
        parts.append(f"{heading}\n\n{text}".strip())
    by_page = "\n\n".join(parts)
    # Items without a position are not in any page. Prefer the whole text if some are missing.
    if pages and len(re.findall(r"\w+", by_page)) >= len(re.findall(r"\w+", whole)):
        result.markdown = by_page
        result.metadata[f"{unit}s"] = len(pages)
    else:
        result.markdown = whole
        if notes := export(ContentLayer.NOTES):
            result.markdown += f"\n\n## Comments and notes\n\n{notes}"
    if furniture := export(ContentLayer.FURNITURE):
        if ext.startswith("do"):
            result.markdown += f"\n\n## Page headers and footers\n\n{furniture}"
        else:
            words = len(furniture.split())
            result.warn("boilerplate_omitted", f"Left out {words} words marked as header, footer or navigation")

    if title := re.search(r"^#{1,2} +(.+)$", whole, re.M):
        result.title = title[1].strip()
    if result.assets:
        result.warn("images_not_read", f"{len(result.assets)} images saved next to the text, not read or described")
    if ext in ("eml", "msg") and (names := attachments(data, ext)):
        result.metadata["attachments"] = names
        result.warn("attachments_not_converted", f"Attachments listed but not converted: {', '.join(names)}")
    if ext.startswith("xl") and (count := _uncalculated(data)):
        result.warn("formula_without_value", f"{count} formulas have no saved result. Open and save the file in Excel")
    if not result.markdown.strip():
        result.warn("no_text_found", "The document has no readable text")
    return result


def attachments(data: bytes, ext: str) -> list[str]:
    if ext == "eml":
        import email
        import email.policy

        message = email.message_from_bytes(data, policy=email.policy.default)
        return [p.get_filename() or p.get_content_type() for p in message.iter_attachments()]
    from oxmsg import Message

    return [a.file_name or "unnamed" for a in Message.load(io.BytesIO(data)).attachments]
