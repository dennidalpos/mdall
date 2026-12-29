"""Text recognition with Tesseract, the only neural network mdall uses."""

from __future__ import annotations

import functools
import itertools
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from ..core.clean import clean_ocr_output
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


def _configure(engine, sauvola: bool) -> None:
    engine.SetVariable("thresholding_method", "1" if sauvola else "0")
    if sauvola:
        engine.SetVariable("thresholding_tile_size", "1")


def _flatten(image: Image.Image) -> Image.Image:
    """Divide out uneven lighting or colored security patterns so text stands out on white."""
    step = 4 if min(image.size) >= 120 else 1
    radius = max(4, min(image.size) // (30 * step))
    small = image.reduce(step) if step > 1 else image
    background = small.filter(ImageFilter.BoxBlur(radius))
    if step > 1:
        background = background.resize(image.size, Image.Resampling.BILINEAR)
    pixels = bytes(min(255, (g * 255) // b) if b > 0 else g for g, b in zip(image.tobytes(), background.tobytes(), strict=True))
    return ImageOps.autocontrast(Image.frombytes("L", image.size, pixels), cutoff=1)


def _words(text: str) -> int:
    return len(re.findall(r"[^\W_]{2,}", text))


def _score(text: str, confidence: int) -> float:
    """Balance confidence with how many real words were read, so a few noisy words do not win."""
    count = _words(text)
    return confidence * (count**0.25) if confidence >= USELESS and count else 0.0


def _read(image: Image.Image, languages: str, dpi: int, sauvola: bool = False) -> tuple[str, int]:
    engine = _engine(languages)
    _configure(engine, sauvola)
    engine.SetImage(image)
    engine.SetSourceResolution(dpi)
    text = clean_ocr_output(engine.GetUTF8Text())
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
        # As a list, unrelated words stay apart and nothing in them can go on after it, or hide what follows.
        return "\n".join(f"- {text}" for text in lines).replace("<!--", "<! --") if letters >= BAD_CHARS else ""
    finally:
        engine.SetPageSegMode(tesserocr.PSM.AUTO)
        engine.SetVariable("thresholding_method", "0")


def _clear(image: Image.Image, languages: str, dpi: int, sauvola: bool = False) -> tuple[str, bool]:
    """The text of a poor image without the guesses, and whether something was left out."""
    import tesserocr

    word, line = tesserocr.RIL.WORD, tesserocr.RIL.TEXTLINE
    engine = _engine(languages)
    _configure(engine, sauvola)
    try:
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
        return clean_ocr_output("\n".join(kept)), gaps
    finally:
        _configure(engine, False)


def _is_color(image: Image.Image) -> bool:
    """Whether an RGB image has enough saturation for channel splitting to help."""
    if image.mode != "RGB":
        return False
    small = image.reduce(max(1, min(image.size) // 100))
    rgb = small.tobytes()
    if not rgb:
        return False
    diffs = 0
    pixels = len(rgb) // 3
    for i in range(0, len(rgb), 3):
        r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
        if max(r, g, b) - min(r, g, b) >= 24:
            diffs += 1
    return diffs > pixels * 0.03


def _channel_extremes(image: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Return (max_channel, min_channel) grayscale views of an RGB image.

    max_channel drops colored security patterns/highlighters behind dark ink.
    min_channel darkens colored text (e.g. orange/red headings) on light paper.
    """
    r, g, b = image.split()
    hi = ImageChops.lighter(ImageChops.lighter(r, g), b)
    lo = ImageChops.darker(ImageChops.darker(r, g), b)
    return hi, lo


def recognize(image: Image.Image, options: Options, dpi: int = 0) -> tuple[str, str, int, str]:
    """Return (text, words found only by a second look, confidence 0-100, what is wrong with a part of the text, or "").

    The place of the words of the second look in the text is not known: they go after it.
    """
    if options.ocr_mode == "deep":
        from . import ocr_deep

        return ocr_deep.recognize(image, options, dpi)
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    if image.mode.startswith(("I", "F")):  # more than 8 bits: Pillow would cut the values, not scale them
        image = image.convert("I" if image.mode.startswith("I") else "F").convert("F")
        low, high = image.getextrema()
        if high > low:
            scale = 255 / (high - low)
            image = image.point(lambda value: value * scale - low * scale)
    color_rgb = image.convert("RGB") if image.mode in ("RGB", "CMYK") else None
    if color_rgb and max(color_rgb.size) > LARGEST:
        color_rgb.thumbnail((LARGEST, LARGEST))
    use_color = color_rgb is not None and _is_color(color_rgb)
    image = ImageOps.grayscale(color_rgb if color_rgb is not None else image)
    if max(image.size) > LARGEST:
        image.thumbnail((LARGEST, LARGEST))
    dpi = dpi if 70 <= dpi <= 1200 else 200
    engine = _engine(options.languages)
    try:
        text, confidence = _read(image, options.languages, dpi)
        if confidence >= LOW:
            # Upscale only small grayscale screenshots/flyers, never dropping characters.
            if min(image.size) < 700 and confidence < 82 and max(image.size) * 2 <= ENLARGED:
                up2 = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
                cand_text, cand_conf = _read(up2, options.languages, dpi)
                orig_chars = len("".join(text.split()))
                cand_chars = len("".join(cand_text.split()))
                if cand_conf >= confidence + 3 and cand_chars >= orig_chars:
                    text, confidence = cand_text, cand_conf
                    image = up2
                else:
                    _read(image, options.languages, dpi)  # keep iterator aligned with winning image
            # The text stays whole: with a good mean, even the doubtful lines are often right.
            if _patchy(options.languages):
                candidates: list[tuple[Image.Image, bool]] = [(image, True), (_flatten(image), False)]
                if min(image.size) < 1000 and max(image.size) * 2 <= ENLARGED:
                    up2 = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
                    candidates.append((up2, False))
                best_cand: tuple[str, int, bool, float] | None = None
                for cand_img, cand_sauv in candidates:
                    cand_text, cand_conf = _read(cand_img, options.languages, dpi, cand_sauv)
                    cand_patchy = _patchy(options.languages) if cand_conf >= LOW else True
                    cand_score = _score(cand_text, cand_conf)
                    if best_cand is None or cand_score > best_cand[3]:
                        best_cand = (cand_text, cand_conf, cand_patchy, cand_score)
                if (
                    best_cand
                    and best_cand[1] >= confidence + 8
                    and _words(best_cand[0]) >= _words(text) * 0.85
                    and len("".join(best_cand[0].split())) >= len("".join(text.split())) * 0.90
                ):
                    return (
                        best_cand[0],
                        "",
                        best_cand[1],
                        "parts of the image were read badly" if best_cand[2] else "",
                    )
                return text, "", confidence, "parts of the image were read badly"
            if skipped := _skipped(image, options.languages, dpi):
                return text, skipped, confidence, "some text was skipped at first, its words were added at the end, out of order"
            return text, "", confidence, ""

        best_img, best_sauv, best_text, best_conf, best_patchy = image, False, text, confidence, True
        best_score = _score(text, confidence)

        def try_cand(cand_img: Image.Image, cand_sauv: bool, min_char_ratio: float = 0.0) -> None:
            nonlocal best_img, best_sauv, best_text, best_conf, best_patchy, best_score
            cand_text, cand_conf = _read(cand_img, options.languages, dpi, cand_sauv)
            if min_char_ratio > 0:
                orig_chars = len("".join(best_text.split()))
                cand_chars = len("".join(cand_text.split()))
                if orig_chars > 0 and cand_chars < orig_chars * min_char_ratio:
                    return
            cand_patchy = _patchy(options.languages) if cand_conf >= LOW else True
            cand_score = _score(cand_text, cand_conf)
            if cand_score > best_score:
                best_img, best_sauv, best_text, best_conf, best_patchy, best_score = (
                    cand_img,
                    cand_sauv,
                    cand_text,
                    cand_conf,
                    cand_patchy,
                    cand_score,
                )

        # 1. Try flattened and Sauvola (2 fast passes). Guard against binarization dropping characters.
        flat = _flatten(image)
        try_cand(flat, False, min_char_ratio=0.90)
        if best_conf < LOW or best_patchy:
            try_cand(image, True, min_char_ratio=0.90)
        if best_conf >= LOW and not best_patchy:
            return best_text, "", best_conf, ""

        # 2. For colored docs, try max-channel flattened (guarded so colored text is not dropped).
        if use_color and color_rgb is not None:
            max_ch, _ = _channel_extremes(color_rgb)
            try_cand(_flatten(max_ch), False, min_char_ratio=0.90)
        if best_conf >= LOW and not best_patchy:
            return best_text, "", best_conf, ""

        # 3. Only try rotations when genuinely unreadable (< 55), not upright 60%+ scans.
        upright = image
        if best_conf < 55:
            rot_conf = confidence
            rot_score = _score(text, confidence)
            for angle in (90, 270, 180):
                turned = image.rotate(angle, expand=True)
                found_text, found_conf = _read(turned, options.languages, dpi)
                found_patchy = _patchy(options.languages) if found_conf >= LOW else True
                found_score = _score(found_text, found_conf)
                # Upside-down noise can score a little better, so ask for a clear gain.
                if found_conf > rot_conf + 15 and found_score > rot_score:
                    upright, rot_conf, rot_score = turned, found_conf, found_score
                if found_score > best_score:
                    best_img, best_sauv, best_text, best_conf, best_patchy, best_score = (
                        turned,
                        False,
                        found_text,
                        found_conf,
                        found_patchy,
                        found_score,
                    )
                if best_conf < USELESS:
                    flat_turned = _flatten(turned)
                    ft_text, ft_conf = _read(flat_turned, options.languages, dpi)
                    ft_patchy = _patchy(options.languages) if ft_conf >= LOW else True
                    ft_score = _score(ft_text, ft_conf)
                    if ft_conf > best_conf + 15 and ft_score > best_score:
                        upright = turned
                        best_img, best_sauv, best_text, best_conf, best_patchy, best_score = (
                            flat_turned,
                            False,
                            ft_text,
                            ft_conf,
                            ft_patchy,
                            ft_score,
                        )
            if upright is not image:
                try_cand(_flatten(upright), False)

        # 4. Capped upscaling: 2x when < LOW, flat 2x only if < 60, 3x only if < 55.
        if best_conf < LOW and max(upright.size) * 2 <= ENLARGED:
            larger = upright.resize((upright.width * 2, upright.height * 2), Image.Resampling.LANCZOS)
            try_cand(larger, False)
            if best_conf < 60:
                try_cand(_flatten(larger), False)
        if best_conf < 55 and max(upright.size) * 3 <= ENLARGED:
            larger = upright.resize((upright.width * 3, upright.height * 3), Image.Resampling.LANCZOS)
            try_cand(larger, False)

        if best_conf < USELESS or best_score == 0:
            return "", "", best_conf, ""
        if best_conf >= LOW:
            return best_text, "", best_conf, "parts of the image were read badly" if best_patchy else ""
        clean_text, gaps = _clear(best_img, options.languages, dpi, sauvola=best_sauv)
        return clean_text, "", best_conf, f"unreadable words were left out ({GAP})" if gaps else ""
    finally:
        _configure(engine, False)


def note(result: Result, where: str, confidence: int, doubt: str) -> None:
    result.warn("ocr_used", f"{where}: text read from an image, confidence {confidence}%")
    if doubt:
        result.warn("ocr_low_confidence", f"{where}: {doubt}, check against the original")
    elif confidence < LOW:
        result.warn("ocr_low_confidence", f"{where}: confidence {confidence}%, check against the original")
