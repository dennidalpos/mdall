"""Text recognition with Tesseract, the only neural network mdall uses."""

from __future__ import annotations

import functools
import itertools
import re
from pathlib import Path

from PIL import Image, ImageOps

from ..core.models import ConversionError, Options, Result
from ..core.resources import tessdata

LOW = 70  # below this confidence the text needs a check
CLEAR = 60  # in a poor image, words below this are more often wrong than right
USELESS = 35  # below this it is noise from a picture without text
LARGEST = 10_000  # pixels: larger images are reduced
ENLARGED = 6000  # pixels: larger images are not enlarged
GAP = "[?]"  # stands for words that could not be read
# A good mean can hide an area read badly. The two limits forgive odd words, logos and stamps.
BAD_SHARE = 0.15  # of the characters, in lines below CLEAR
BAD_CHARS = 40  # about a line of text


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


def _patchy(languages: str) -> bool:
    """Whether much of the text just read by `_read` is in lines that are probably wrong."""
    import tesserocr

    line = tesserocr.RIL.TEXTLINE
    total = bad = 0
    for item in tesserocr.iterate_level(_engine(languages).GetIterator(), line):
        try:
            size = len("".join(item.GetUTF8Text(line).split()))
        except RuntimeError:  # a picture, not text
            continue
        total += size
        if item.Confidence(line) < CLEAR:
            bad += size
    return bad >= BAD_CHARS and bad > total * BAD_SHARE


def _clear(image: Image.Image, languages: str, dpi: int) -> tuple[str, bool]:
    """The text of a poor image without the guesses, and whether something was left out."""
    import tesserocr

    word, line = tesserocr.RIL.WORD, tesserocr.RIL.TEXTLINE
    engine = _engine(languages)
    engine.SetImage(image)
    engine.SetSourceResolution(dpi)
    engine.Recognize()
    lines: list[list[tuple[str, float]]] = []
    for item in tesserocr.iterate_level(engine.GetIterator(), word):
        try:
            text = item.GetUTF8Text(word).strip()
        except RuntimeError:  # a picture, not text
            continue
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
            kept.append(" ".join(text for text, _ in itertools.groupby(sure)))
    return "\n".join(kept), gaps


def recognize(image: Image.Image, options: Options, dpi: int = 0) -> tuple[str, int, str]:
    """Return (text, confidence 0-100, what is wrong with a part of the text, or "")."""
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
        doubt = "parts of the image were read badly" if _patchy(options.languages) else ""
        return text, confidence, doubt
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
