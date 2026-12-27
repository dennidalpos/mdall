"""Text recognition with Tesseract, the only neural network mdall uses."""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from ..core.models import ConversionError, Options, Result
from ..core.resources import tessdata

LOW = 70  # below this confidence the text needs a check
CLEAR = 60  # in a poor image, words below this are more often wrong than right
USELESS = 35  # below this it is noise from a picture without text
LARGEST = 10_000  # pixels: larger images are reduced
ENLARGED = 6000  # pixels: larger images are not enlarged
GAP = "[?]"  # stands for words that could not be read
MISSED = "<!-- ocr: words missed at first, out of order -->"  # what follows is not in its place in the text
# A good mean can hide an area read badly. The two limits forgive odd words, logos and stamps.
BAD_SHARE = 0.15  # of the characters, in lines below CLEAR
BAD_CHARS = 40  # about a line of text
HALVED = 2500  # pixels: larger images are halved to look for skipped text, which is three times faster


@functools.lru_cache(maxsize=2)
def _engine(languages: str):
    import tesserocr

    # Its image library reports harmless details of the layout on stderr. Real failures raise.
    tesserocr.set_leptonica_log_level(tesserocr.LeptLogLevel.NONE)
    folder = tessdata()
    missing = [name for name in languages.split("+") if not (Path(folder) / f"{name.lstrip('~')}.traineddata").is_file()]
    if missing:
        raise ConversionError("ocr_data_missing", f"There is no text recognition data for: {', '.join(missing)}")
    return tesserocr.PyTessBaseAPI(path=folder, lang=languages, psm=tesserocr.PSM.AUTO)


def _read(image: Image.Image, languages: str, dpi: int) -> tuple[str, int]:
    engine = _engine(languages)
    engine.SetImage(image)
    engine.SetSourceResolution(dpi)
    text = engine.GetUTF8Text().strip()
    return text, engine.MeanTextConf() if text else 0


def _found(languages: str, level: int) -> Iterator[tuple[Any, str]]:
    """The lines or words of the last image read, with their text."""
    import tesserocr

    for item in tesserocr.iterate_level(_engine(languages).GetIterator(), level):
        try:
            text = item.GetUTF8Text(level)
        except RuntimeError:  # a picture, not text
            continue
        yield item, text


def _join(words: Iterable[str]) -> str:
    """One gap stands for all the unreadable words in a row. Equal words in a row are all there: "1250 1250"."""
    return re.sub(r"\[\?\]( \[\?\])+", GAP, " ".join(words))


def _patchy(languages: str) -> bool:
    """Whether much of the text just read by `_read` is in lines that are probably wrong."""
    import tesserocr

    line = tesserocr.RIL.TEXTLINE
    total = bad = 0
    for item, text in _found(languages, line):
        size = len("".join(text.split()))
        total += size
        if item.Confidence(line) < CLEAR:
            bad += size
    return bad >= BAD_CHARS and bad > total * BAD_SHARE


def _skipped(image: Image.Image, languages: str, dpi: int) -> str:
    """The text left in the image just read by `_read` once the words it found are erased, or "" if it is little."""
    import tesserocr

    word, line = tesserocr.RIL.WORD, tesserocr.RIL.TEXTLINE
    step = 2 if max(image.size) > HALVED else 1
    rest = image.reduce(step)
    draw = ImageDraw.Draw(rest)
    for item, text in _found(languages, word):
        if re.search(r"\w", text):  # not the lines and boxes read as signs: they can hold skipped text
            draw.rectangle([edge / step for edge in item.BoundingBox(word)], fill=255)
    engine = _engine(languages)
    engine.SetPageSegMode(tesserocr.PSM.SPARSE_TEXT)  # words anywhere, without a layout
    # Black and white decided inch by inch: with one limit for the whole page, pale text next to black vanishes.
    engine.SetVariable("thresholding_method", "1")
    engine.SetVariable("thresholding_tile_size", "1")
    try:
        engine.SetImage(rest)
        engine.SetSourceResolution(max(dpi // step, 70))
        engine.Recognize()
        # Short or doubtful words are often pieces of pictures.
        letters = 0
        lines = []
        for _, found in itertools.groupby(_found(languages, word), lambda pair: pair[0].BoundingBox(line)):
            words = [(text.strip(), item.Confidence(word) >= LOW) for item, text in found]
            sure = [text for text, good in words if good]
            sizes = (len(re.findall(r"[^\W\d_]", text)) for text in sure)
            letters += sum(size for size in sizes if size >= 3)
            if any(len(re.findall(r"[^\W_]", text)) >= 3 for text in sure):
                # Beside a real word a short one counts too, as in "Step 2". Other signs are mostly edges of boxes.
                kept = (text if good else GAP for text, good in words if re.search(r"[^\W_]|[%€$£&+]", text))
                lines.append(_join(kept))
        # As a list, unrelated words stay apart and nothing in them can go on after the block, or hide what follows.
        return "\n".join(f"- {text}" for text in lines).replace("<!--", "<! --") if letters >= BAD_CHARS else ""
    finally:
        engine.SetPageSegMode(tesserocr.PSM.AUTO)
        engine.SetVariable("thresholding_method", "0")


def _clear(image: Image.Image, languages: str, dpi: int) -> tuple[str, bool]:
    """The text of a poor image without the guesses, and whether something was left out."""
    import tesserocr

    word, line = tesserocr.RIL.WORD, tesserocr.RIL.TEXTLINE
    engine = _engine(languages)
    engine.SetImage(image)
    engine.SetSourceResolution(dpi)
    engine.Recognize()
    lines: list[list[tuple[str, float]]] = []
    for item, text in _found(languages, word):
        text = text.strip()
        if item.IsAtBeginningOf(line) or not lines:
            lines.append([])
        if text:
            lines[-1].append((text, item.Confidence(word)))
    kept = []
    gaps = False
    for words in filter(None, lines):
        size = sum(len(text) for text, _ in words)
        if sum(len(text) * confidence for text, confidence in words) / size >= CLEAR:
            kept.append(" ".join(text for text, _ in words))
            continue
        gaps = True
        sure = [text if c >= CLEAR and len(re.findall(r"\w", text)) >= 4 else GAP for text, c in words]
        if any(text != GAP for text in sure):
            kept.append(_join(sure))
    return "\n".join(kept), gaps


def recognize(image: Image.Image, options: Options, dpi: int = 0) -> tuple[str, int, str]:
    """Return (text, confidence 0-100, what is wrong with a part of the text, or "").

    Words found only by a second look are at the end of the text, after MISSED.
    """
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    if image.mode.startswith(("I", "F")):  # more than 8 bits: Pillow would cut the values, not scale them
        image = image.convert("I" if image.mode.startswith("I") else "F").convert("F")
        low, high = image.getextrema()
        if high > low:
            scale = 255 / (high - low)
            image = image.point(lambda value: value * scale - low * scale)
    image = ImageOps.grayscale(image)
    if max(image.size) > LARGEST:
        image.thumbnail((LARGEST, LARGEST))
    dpi = dpi if 70 <= dpi <= 1200 else 200
    text, confidence = _read(image, options.languages, dpi)
    if confidence >= LOW:
        # The text stays whole: with a good mean, even the doubtful lines are often right.
        if _patchy(options.languages):
            return text, confidence, "parts of the image were read badly"
        if skipped := _skipped(image, options.languages, dpi):
            doubt = "some text was skipped at first, its words were added at the end, out of order"
            return f"{text}\n\n{MISSED}\n\n{skipped}", confidence, doubt
        return text, confidence, ""
    upright = image
    for angle in (90, 270, 180):
        turned = image.rotate(angle, expand=True)
        found = _read(turned, options.languages, dpi)[1]
        # Upside-down noise can score a little better, so ask for a clear gain.
        if found > confidence + 15:
            confidence, upright = found, turned
    best = upright
    for scale in (2, 3):
        if max(upright.size) * scale <= ENLARGED:
            larger = upright.resize((upright.width * scale, upright.height * scale), Image.Resampling.LANCZOS)
            found = _read(larger, options.languages, dpi)[1]
            if found > confidence:
                confidence, best = found, larger
    if confidence < USELESS:
        return "", confidence, ""
    text, gaps = _clear(best, options.languages, dpi)
    return text, confidence, f"unreadable words were left out ({GAP})" if gaps else ""


def note(result: Result, where: str, confidence: int, doubt: str) -> None:
    result.warn("ocr_used", f"{where}: text read from an image, confidence {confidence}%")
    if doubt:
        result.warn("ocr_low_confidence", f"{where}: {doubt}, check against the original")
    elif confidence < LOW:
        result.warn("ocr_low_confidence", f"{where}: confidence {confidence}%, check against the original")
