from __future__ import annotations

import math

import pillow_heif
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from ..core.clean import clean_markdown
from ..core.models import ConversionError, Job, Options, Result
from . import ocr

pillow_heif.register_heif_opener()


def convert(job: Job, options: Options, ext: str) -> Result:
    result = Result("", "image")
    parts = []
    try:
        with Image.open(job.source) as image:
            frames = getattr(image, "n_frames", 1) if ext in ("tif", "tiff") else 1
            if options.ocr == "off":
                result.warn("text_not_extracted", "Text recognition is off, any text in the image was not read")
            else:
                for number, frame in enumerate(ImageSequence.Iterator(image), 1):
                    if number > frames:
                        break
                    where = f"page {number}" if frames > 1 else "image"
                    dpi = float((image.info.get("dpi") or (0,))[0])
                    dpi = int(dpi) if math.isfinite(dpi) else 0
                    text, missed, confidence, doubt = ocr.recognize(ImageOps.exif_transpose(frame), options, dpi)
                    if text:
                        ocr.note(result, where, confidence, doubt)
                        parts += filter(None, (text, missed))
                    else:
                        result.warn("no_text_found", f"{where}: no readable text, the picture is not described")
    except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError, ValueError, EOFError) as e:
        raise ConversionError("corrupt_file", f"The image cannot be read: {e}") from e
    except OSError as e:
        if isinstance(e, (FileNotFoundError, PermissionError)):
            raise
        raise ConversionError("corrupt_file", f"The image cannot be read: {e}") from e
    result.markdown = clean_markdown("\n\n".join(parts), compact_pdf_tables=False)
    return result
