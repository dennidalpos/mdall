"""Text recognition with Tesseract, the only neural network mdall uses."""

from __future__ import annotations

import functools

from PIL import Image, ImageOps

from ..core.models import Options, Result
from ..core.resources import tessdata

LOW = 70  # below this confidence the text needs a check
USELESS = 35  # below this it is noise from a picture without text


@functools.lru_cache(maxsize=2)
def _engine(languages: str):
    import tesserocr

    return tesserocr.PyTessBaseAPI(path=tessdata(), lang=languages, psm=tesserocr.PSM.AUTO)


def _read(image: Image.Image, languages: str, dpi: int) -> tuple[str, int]:
    engine = _engine(languages)
    engine.SetImage(image)
    engine.SetSourceResolution(dpi)
    text = engine.GetUTF8Text().strip()
    return text, engine.MeanTextConf() if text else 0


def recognize(image: Image.Image, options: Options, dpi: int = 0) -> tuple[str, int]:
    """Return (text, confidence 0-100), trying the other orientations if the first is poor."""
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    image = ImageOps.grayscale(image)
    if max(image.size) > 10000:
        image.thumbnail((10000, 10000))
    dpi = dpi if 70 <= dpi <= 1200 else 200
    best = _read(image, options.languages, dpi)
    if best[1] < LOW:
        for angle in (90, 270, 180):
            other = _read(image.rotate(angle, expand=True), options.languages, dpi)
            # Upside-down noise can score a little better, so ask for a clear gain.
            if other[1] > best[1] + 15:
                best = other
    return best if best[1] >= USELESS else ("", best[1])


def note(result: Result, where: str, confidence: int) -> None:
    result.warn("ocr_used", f"{where}: text read from an image, confidence {confidence}%")
    if confidence < LOW:
        result.warn("ocr_low_confidence", f"{where}: confidence {confidence}%, check against the original")
