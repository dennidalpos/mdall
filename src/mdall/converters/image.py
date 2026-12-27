from __future__ import annotations

import math

from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from ..core.models import ASSET_SCHEME, ConversionError, Job, Options, Result
from . import ocr

_EXIF = {271: "camera_make", 272: "camera_model", 306: "date", 270: "description"}


def convert(job: Job, options: Options, ext: str) -> Result:
    name = job.rel.rsplit("/", 1)[-1]
    asset = f"original.{ext}"
    result = Result("", "image", assets={asset: job.source.read_bytes()})
    parts = [f"# {name}", f"![{name}]({ASSET_SCHEME}{asset})"]
    try:
        with Image.open(job.source) as image:
            result.metadata = {"width": image.width, "height": image.height}
            # The position (GPS) is left out on purpose.
            exif = image.getexif()
            result.metadata |= {key: str(exif[tag]).strip("\x00 ") for tag, key in _EXIF.items() if tag in exif}
            frames = getattr(image, "n_frames", 1) if ext in ("tif", "tiff") else 1
            if frames > 1:
                result.metadata["pages"] = frames
            if options.ocr == "off":
                result.warn("text_not_extracted", "Text recognition is off, any text in the image was not read")
            else:
                for number, frame in enumerate(ImageSequence.Iterator(image), 1):
                    if number > frames:
                        break
                    where = f"page {number}" if frames > 1 else "image"
                    dpi = float((image.info.get("dpi") or (0,))[0])
                    dpi = int(dpi) if math.isfinite(dpi) else 0
                    text, confidence, doubt = ocr.recognize(ImageOps.exif_transpose(frame), options, dpi)
                    if frames > 1:
                        parts.append(f"<!-- page: {number} -->")
                    if text:
                        ocr.note(result, where, confidence, doubt)
                        parts += [f"<!-- ocr: confidence {confidence}% -->", text]
                    else:
                        result.warn("no_text_found", f"{where}: no readable text, the picture is not described")
    except (UnidentifiedImageError, Image.DecompressionBombError, SyntaxError) as e:
        raise ConversionError("corrupt_file", f"The image cannot be read: {e}") from e
    result.markdown = "\n\n".join(parts)
    return result
