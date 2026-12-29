"""Local offline neural OCR using RapidOCR (PP-OCRv5 Latin ONNX on CPU)."""

from __future__ import annotations

import functools
import itertools
import re
from statistics import median
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from ..core.clean import clean_ocr_output
from ..core.models import ConversionError, Options
from ..core.resources import rapidocr_dir

LOW = 80  # legal-grade threshold: below this, always flag for manual check
USELESS = 35
BAD_SCORE = 0.75
BAD_SHARE = 0.15
BAD_CHARS = 25
LARGEST = 10_000
ENLARGED = 6000
MIN_SMALL = 700
MAX_DET_SIDE = 2048

_DET_MODEL = "PP-OCRv6_det_small.onnx"
_CLS_MODEL = "ch_ppocr_mobile_v2.0_cls_mobile.onnx"
_REC_MODEL = "latin_PP-OCRv5_rec_mobile.onnx"


@functools.lru_cache(maxsize=1)
def _engine():
    from rapidocr import EngineType, RapidOCR

    models = rapidocr_dir()
    det = models / _DET_MODEL
    cls = models / _CLS_MODEL
    rec = models / _REC_MODEL
    missing = [p.name for p in (det, cls, rec) if not p.is_file()]
    if missing:
        raise ConversionError("ocr_data_missing", f"Missing deep OCR models: {', '.join(missing)}")
    return RapidOCR(
        params={
            "Global.log_level": "error",
            "Global.text_score": 0.3,
            "Global.use_det": True,
            "Global.use_cls": False,
            "Global.use_rec": True,
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.engine_type": EngineType.ONNXRUNTIME,
            "Det.model_path": str(det),
            "Det.limit_type": "max",
            "Det.limit_side_len": MAX_DET_SIDE,
            "Det.box_thresh": 0.35,
            "Det.unclip_ratio": 1.6,
            "Cls.engine_type": EngineType.ONNXRUNTIME,
            "Cls.model_path": str(cls),
            "Rec.engine_type": EngineType.ONNXRUNTIME,
            "Rec.model_path": str(rec),
        }
    )


def _prepare(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA", "P"):
        rgba = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
    if image.mode.startswith(("I", "F")):
        gray = image.convert("I" if image.mode.startswith("I") else "F").convert("F")
        low, high = gray.getextrema()
        if high > low:
            scale = 255 / (high - low)
            gray = gray.point(lambda value: value * scale - low * scale)
        image = gray
    rgb = image.convert("RGB")
    if max(rgb.size) > LARGEST:
        rgb = rgb.copy()
        rgb.thumbnail((LARGEST, LARGEST))
    if min(rgb.size) < MIN_SMALL and max(rgb.size) * 2 <= ENLARGED:
        rgb = rgb.resize((rgb.width * 2, rgb.height * 2), Image.Resampling.LANCZOS)
    return rgb


def _enhance(image: Image.Image) -> Image.Image:
    """Flatten uneven lighting/security tints while keeping RGB contrast crisp."""
    gray = ImageOps.grayscale(image)
    step = 4 if min(gray.size) >= 120 else 1
    radius = max(4, min(gray.size) // (30 * step))
    small = gray.reduce(step) if step > 1 else gray
    background = small.filter(ImageFilter.BoxBlur(radius))
    if step > 1:
        background = background.resize(gray.size, Image.Resampling.BILINEAR)
    g = np.asarray(gray, dtype=np.uint16)
    b = np.asarray(background, dtype=np.uint16)
    flat = np.where(b > 0, np.minimum(255, (g * 255) // np.maximum(b, 1)), g).astype(np.uint8)
    return ImageOps.autocontrast(Image.fromarray(flat, mode="L"), cutoff=1).convert("RGB")


_UPPER_UNDERSCORE = re.compile(r"(?<![\w@/.:])[A-Za-zÀ-ÿ0-9]+(?:_[A-Za-zÀ-ÿ0-9]+)+(?![\w.@])")
_TOKEN_WORD = re.compile(r"\b[A-Za-zÀ-ÿ0-9]+\b")


def _clean_ocr_text(text: str) -> str:
    """Fix conservative Latin OCR micro-artifacts without touching codes or snake_case."""

    def fix_underscore(match: re.Match[str]) -> str:
        token = match[0]
        if any(c.isupper() for c in token):
            return re.sub(r"(?<=[A-Za-zÀ-ÿ0-9])_(?=[A-Za-zÀ-ÿ0-9])", " ", token)
        return token

    def fix_confusion(match: re.Match[str]) -> str:
        tok = match[0]
        if "0" in tok and re.fullmatch(r"[A-ZÀ-Ÿ0]+", tok) and sum(c != "0" for c in tok) >= 4:
            return tok.replace("0", "O")
        if "O" in tok and re.fullmatch(r"[0-9O]+", tok) and sum(c != "O" for c in tok) >= 3:
            return tok.replace("O", "0")
        return tok

    text = _UPPER_UNDERSCORE.sub(fix_underscore, text)
    return _TOKEN_WORD.sub(fix_confusion, text)


def _extract_items(output: Any) -> list[dict[str, Any]]:
    boxes = getattr(output, "boxes", None)
    txts = getattr(output, "txts", None)
    scores = getattr(output, "scores", None)
    if boxes is None or not txts or not scores:
        return []
    items: list[dict[str, Any]] = []
    for quad, text, score in zip(boxes, txts, scores, strict=False):
        cleaned = _clean_ocr_text(str(text).strip())
        if not cleaned:
            continue
        conf = float(score)
        if conf < 0.45 and len(cleaned) <= 4:
            continue
        xs = [float(pt[0]) for pt in quad]
        ys = [float(pt[1]) for pt in quad]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        items.append(
            {
                "text": cleaned,
                "score": conf,
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y1,
                "cx": (x0 + x1) / 2,
                "cy": (y0 + y1) / 2,
                "w": max(1.0, x1 - x0),
                "h": max(1.0, y1 - y0),
            }
        )
    return items


def _group_lines(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group boxes onto visual lines without vertical snowballing or horizontal collisions."""
    if not items:
        return []
    ordered = sorted(items, key=lambda it: (it["cy"], it["x0"]))
    lines: list[list[dict[str, Any]]] = []
    for item in ordered:
        best_idx = -1
        best_dist = float("inf")
        for idx, line in enumerate(lines):
            line_cy = sum(it["cy"] for it in line) / len(line)
            line_h = median(it["h"] for it in line)
            dist = abs(item["cy"] - line_cy)
            if dist > 0.45 * min(line_h, item["h"]):
                continue
            # Refuse to merge two boxes stacked vertically over the same x-span.
            collides = any(
                min(existing["x1"], item["x1"]) - max(existing["x0"], item["x0"]) > 0.25 * min(existing["w"], item["w"])
                for existing in line
            )
            if collides:
                continue
            if dist < best_dist:
                best_dist = dist
                best_idx = idx
        if best_idx >= 0:
            lines[best_idx].append(item)
        else:
            lines.append([item])
    for line in lines:
        line.sort(key=lambda it: it["x0"])
    lines.sort(key=lambda line: sum(it["cy"] for it in line) / len(line))
    return lines


def _format_lines(items: list[dict[str, Any]]) -> str:
    lines = _group_lines(items)
    if not lines:
        return ""
    char_widths = [it["w"] / len(it["text"]) for it in items if len(it["text"]) >= 2]
    med_cw = median(char_widths) if char_widths else median(it["h"] * 0.5 for it in items)
    line_heights = [max(it["h"] for it in line) for line in lines]
    med_h = median(line_heights)

    rendered: list[str] = []
    prev_y1: float | None = None
    for line in lines:
        y0 = min(it["y0"] for it in line)
        y1 = max(it["y1"] for it in line)
        lh = max(it["h"] for it in line)
        if prev_y1 is not None and (y0 - prev_y1) > max(1.25 * med_h, 0.9 * lh):
            rendered.append("")
        parts = [line[0]["text"]]
        for prev, curr in itertools.pairwise(line):
            gap = curr["x0"] - prev["x1"]
            sep = "   " if gap > max(med_cw * 2.2, lh * 1.1) else " "
            parts.append(sep + curr["text"])
        rendered.append("".join(parts))
        prev_y1 = y1
    return "\n".join(rendered)


_AMOUNT_MARK = re.compile(r"[€%=]|\d+[.,]\d{2}")


def _line_texts(lines: list[list[dict[str, Any]]]) -> list[str]:
    return [" ".join(i["text"] for i in line) for line in lines]


def _looks_like_prose(lines: list[list[dict[str, Any]]]) -> bool:
    if len(lines) < 4:
        return False
    texts = _line_texts(lines)
    med_len = median(len(t) for t in texts)
    med_words = median(len(t.split()) for t in texts)
    marked = sum(bool(_AMOUNT_MARK.search(t)) for t in texts)
    return med_len >= 42 and med_words >= 6 and marked / len(texts) < 0.40


def _looks_like_amounts(lines: list[list[dict[str, Any]]]) -> bool:
    if not lines:
        return False
    texts = _line_texts(lines)
    return sum(bool(_AMOUNT_MARK.search(t)) for t in texts) / len(texts) >= 0.45


def _is_aligned_table(left_items: list[dict[str, Any]], right_items: list[dict[str, Any]], gap: float, span: float) -> bool:
    """True when left/right sides are aligned columns of one table/form rather than independent columns."""
    left_lines = _group_lines(left_items)
    right_lines = _group_lines(right_items)
    if not left_lines or not right_lines:
        return True
    left_y = [sum(i["cy"] for i in line) / len(line) for line in left_lines]
    right_y = [sum(i["cy"] for i in line) / len(line) for line in right_lines]
    med_h = median(it["h"] for it in (*left_items, *right_items))
    side_by_side = sum(any(abs(ly - ry) < 1.25 * med_h for ry in right_y) for ly in left_y)
    if side_by_side < 3:
        return True
    paired = sum(any(abs(ly - ry) < 0.55 * med_h for ry in right_y) for ly in left_y)
    aligned_ratio = paired / min(len(left_y), len(right_y))
    if aligned_ratio < 0.65:
        return False
    # Always split when either side is wide running prose (e.g. textbook body beside a sidebar).
    if _looks_like_prose(left_lines) or _looks_like_prose(right_lines):
        return False
    # Never split a price/amount column off its labels in a form or receipt.
    if _looks_like_amounts(right_lines) and not _looks_like_amounts(left_lines):
        return True
    # Aligned rows: only split if BOTH sides are substantial independent columns (e.g. two side-by-side tables).
    left_len = median(sum(len(i["text"]) for i in line) for line in left_lines)
    right_len = median(sum(len(i["text"]) for i in line) for line in right_lines)
    left_tokens = median(len(" ".join(i["text"] for i in line).split()) for line in left_lines)
    right_tokens = median(len(" ".join(i["text"] for i in line).split()) for line in right_lines)
    both_substantial = left_tokens >= 3 and right_tokens >= 3 and left_len >= 16 and right_len >= 16
    return not (both_substantial and gap >= 0.03 * span)


def _find_vertical_gutter(items: list[dict[str, Any]]) -> tuple[float, float, float] | None:
    """Find a wide vertical whitespace gutter dividing a multi-column block.

    Returns (split_x, block_y0, block_y1) when a clean vertical split exists across
    a contiguous block of lines with at least 3 lines on each side.
    """
    if len(items) < 6:
        return None
    min_x = min(it["x0"] for it in items)
    max_x = max(it["x1"] for it in items)
    span = max_x - min_x
    if span < 120:
        return None

    min_gap = max(14.0, 0.03 * span)
    edges = sorted({it["x1"] for it in items if min_x + 0.15 * span <= it["x1"] <= max_x - 0.15 * span})
    if not edges:
        return None

    # First check whole-region gutter (most common: two-column page or side-by-side tables).
    best: tuple[float, float, float, float] | None = None  # (gap_width, split_x, y0, y1)
    for left_edge in edges:
        right_candidates = [it["x0"] for it in items if it["x0"] > left_edge]
        if not right_candidates:
            continue
        right_edge = min(right_candidates)
        gap = right_edge - left_edge
        if gap < min_gap:
            continue
        split_x = (left_edge + right_edge) / 2
        left_items = [it for it in items if it["x1"] <= split_x]
        right_items = [it for it in items if it["x0"] >= split_x]
        bridges = [it for it in items if it["x0"] < split_x < it["x1"]]
        if bridges or len(left_items) + len(right_items) != len(items):
            continue
        if len(_group_lines(left_items)) >= 3 and len(_group_lines(right_items)) >= 3:
            if _is_aligned_table(left_items, right_items, gap, span):
                continue
            y0 = min(it["y0"] for it in items)
            y1 = max(it["y1"] for it in items)
            if best is None or gap > best[0]:
                best = (gap, split_x, y0, y1)

    if best is not None:
        return best[1], best[2], best[3]

    # Second pass: tolerate full-width header/footer lines by looking for the largest
    # contiguous vertical band of items that contains no bridges across a candidate split.
    sample_step = max(8.0, span / 40)
    x = min_x + 0.18 * span
    end_x = max_x - 0.18 * span
    best_band: tuple[int, float, float, float] | None = None  # (count, split_x, y0, y1)
    while x <= end_x:
        bridges = sorted((it["y0"], it["y1"]) for it in items if it["x0"] < x < it["x1"])
        if len(bridges) <= max(4, len(items) // 5):
            intervals: list[tuple[float, float]] = []
            cur = min(it["y0"] for it in items) - 1
            for by0, by1 in bridges:
                if by0 > cur:
                    intervals.append((cur, by0))
                cur = max(cur, by1)
            intervals.append((cur, max(it["y1"] for it in items) + 1))

            for iy0, iy1 in intervals:
                band = [it for it in items if it["y0"] >= iy0 and it["y1"] <= iy1]
                if len(band) < 6:
                    continue
                left_b = [it for it in band if it["x1"] <= x]
                right_b = [it for it in band if it["x0"] >= x]
                if not left_b or not right_b:
                    continue
                gap = min(it["x0"] for it in right_b) - max(it["x1"] for it in left_b)
                if gap < min_gap:
                    continue
                if len(_group_lines(left_b)) >= 3 and len(_group_lines(right_b)) >= 3:
                    if _is_aligned_table(left_b, right_b, gap, span):
                        continue
                    split_x = (max(it["x1"] for it in left_b) + min(it["x0"] for it in right_b)) / 2
                    by0_band = min(it["y0"] for it in band)
                    by1_band = max(it["y1"] for it in band)
                    score = len(band)
                    if best_band is None or score > best_band[0]:
                        best_band = (score, split_x, by0_band, by1_band)
        x += sample_step

    if best_band is not None:
        return best_band[1], best_band[2], best_band[3]
    return None


def _order_region(items: list[dict[str, Any]], depth: int = 0) -> str:
    if not items:
        return ""
    if depth >= 3:
        return _format_lines(items)
    split = _find_vertical_gutter(items)
    if split is None:
        return _format_lines(items)
    split_x, by0, by1 = split
    above = [it for it in items if it["y1"] <= by0 - 0.1]
    below = [it for it in items if it["y0"] >= by1 + 0.1]
    middle = [it for it in items if it not in above and it not in below]
    left = [it for it in middle if it["x1"] <= split_x]
    right = [it for it in middle if it["x0"] >= split_x]
    if not (left and right):
        return _format_lines(items)
    blocks = [
        _order_region(above, depth + 1),
        _order_region(left, depth + 1),
        _order_region(right, depth + 1),
        _order_region(below, depth + 1),
    ]
    return "\n\n".join(b for b in blocks if b.strip())


def _metrics(items: list[dict[str, Any]]) -> tuple[int, int, float, int]:
    total = sum(len(it["text"]) for it in items)
    if not total:
        return 0, 0, 1.0, 0
    weighted = sum(len(it["text"]) * it["score"] for it in items) / total
    bad = sum(len(it["text"]) for it in items if it["score"] < BAD_SCORE)
    words = len(re.findall(r"[^\W_]{2,}", " ".join(it["text"] for it in items)))
    return round(weighted * 100), bad, bad / total, words


def _score(mean_conf: int, words: int) -> float:
    return mean_conf * (words**0.25) if mean_conf >= USELESS and words else 0.0


def _run(image: Image.Image) -> tuple[list[dict[str, Any]], int, int, float, int]:
    output = _engine()(image)
    items = _extract_items(output)
    mean_conf, bad_chars, bad_share, words = _metrics(items)
    return items, mean_conf, bad_chars, bad_share, words


def recognize(image: Image.Image, options: Options, dpi: int = 0) -> tuple[str, str, int, str]:
    """Return (text, "", confidence 0-100, doubt description or "")."""
    prepared = _prepare(image)
    best_items, best_conf, best_bad, best_share, best_words = _run(prepared)
    best_score = _score(best_conf, best_words)

    if not best_items or best_conf < 72 or sum(len(it["text"]) for it in best_items) < 15:
        for angle in (90, 270, 180):
            turned = prepared.rotate(angle, expand=True)
            items, conf, bad, share, words = _run(turned)
            cand_score = _score(conf, words)
            if cand_score > best_score * 1.08 and conf >= best_conf + 5:
                best_items, best_conf, best_bad, best_share, best_words, best_score = (
                    items,
                    conf,
                    bad,
                    share,
                    words,
                    cand_score,
                )
        if not best_items or best_conf < LOW:
            enhanced = _enhance(prepared)
            items, conf, bad, share, words = _run(enhanced)
            cand_score = _score(conf, words)
            if cand_score > best_score * 1.05:
                best_items, best_conf, best_bad, best_share, best_words, best_score = (
                    items,
                    conf,
                    bad,
                    share,
                    words,
                    cand_score,
                )

    if not best_items or best_conf < USELESS:
        return "", "", best_conf, ""

    text = clean_ocr_output(_order_region(best_items))
    if not text:
        return "", "", best_conf, ""

    doubt = ""
    if best_conf < LOW:
        doubt = f"confidence {best_conf}%"
    elif best_bad >= BAD_CHARS and best_share > BAD_SHARE:
        doubt = "parts of the image were read with low confidence"
    return text, "", best_conf, doubt
