"""Step 1 of a check: READ the artwork.

Local OCR (RapidOCR / ONNX) turns the image into text lines with bounding boxes and a confidence. We add a pixel
measurement of each line's cap height (used for the "MRP/net quantity at least as large as the ingredient text" rule),
because OCR boxes include descenders and are too coarse for a size comparison.

This module makes no pass/fail decisions. It only returns data. Results are cached by image hash so a given image
always yields the same lines.
"""
import hashlib
import json
import threading
from collections import Counter

import cv2
import numpy as np

from .config import CACHE_DIR

_engine = None
_engine_lock = threading.Lock()


def _ocr():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR

        _engine = RapidOCR()
    return _engine


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def cap_height(gray: np.ndarray, bbox) -> float | None:
    """Height in pixels of capitals/ascenders on the line's baseline (descenders ignored)."""
    x0, y0, x1, y1 = bbox
    pad = 2
    h, w = gray.shape
    crop = gray[max(0, y0 - pad) : min(h, y1 + pad), max(0, x0 - pad) : min(w, x1 + pad)]
    if crop.size == 0:
        return None
    _, bw = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
    ch, cw = bw.shape
    comps = []
    for i in range(1, n):
        x, y, cw_i, ch_i, area = stats[i]
        if area < 3 or ch_i < 2:
            continue
        if ch_i >= ch - 1 or (cw_i > 0.6 * cw and ch_i <= 3):  # box borders / rules, not glyphs
            continue
        comps.append((y + ch_i, ch_i))
    if not comps:
        return None
    cnt = Counter(b for b, _ in comps)
    baseline = max(cnt, key=lambda b: cnt[b] + cnt.get(b - 1, 0) + cnt.get(b + 1, 0))
    on_baseline = [hh for b, hh in comps if abs(b - baseline) <= 1]
    return float(np.percentile(on_baseline, 90))


def _run_ocr(img: np.ndarray, scale: float = 1.0, x_off: int = 0) -> list:
    """OCR `img` (optionally upscaled) and return lines in the ORIGINAL image's coordinates."""
    src = img if scale == 1.0 else cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    with _engine_lock:
        result, _ = _ocr()(src)
    out = []
    for box, text, conf in result or []:
        xs = [p[0] / scale + x_off for p in box]
        ys = [p[1] / scale for p in box]
        out.append({"text": text.strip(), "bbox": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))], "conf": float(conf)})
    return out


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def _space_ratio(t: str) -> float:
    return t.count(" ") / max(1, len(t))


def _merge_passes(base: list, extra: list) -> list:
    """OCR sometimes drops the spaces in a line at one scale and keeps them at another. Where a second pass read the
    same region with clearly better spacing and the same letters, take its text. Lines only the second pass saw are added."""
    from .textutil import norm, ratio

    merged = [dict(l) for l in base]
    for e in extra:
        best = max(merged, key=lambda b: _iou(b["bbox"], e["bbox"]), default=None)
        if best is not None and _iou(best["bbox"], e["bbox"]) > 0.5:
            if _space_ratio(e["text"]) > _space_ratio(best["text"]) + 0.03 and ratio(norm(e["text"]), norm(best["text"])) >= 0.85:
                best["text"] = e["text"]
                best["conf"] = max(best["conf"], e["conf"])
        elif e["conf"] >= 0.6:
            merged.append(dict(e))
    return merged


def extract_image(image_bytes: bytes, use_cache: bool = True) -> dict:
    digest = sha256_bytes(image_bytes)
    cache_file = CACHE_DIR / f"{digest}.json"
    if use_cache and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not decode the uploaded file as an image")
    height, width = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    half = width // 2
    raw = _run_ocr(img, 1.0)
    # second look at each panel at 1.5x: repairs dropped spaces and recovers lines the first pass missed
    extra = _run_ocr(img[:, :half], 1.5, 0) + _run_ocr(img[:, half:], 1.5, half)
    lines = []
    for l in _merge_passes(raw, extra):
        bbox = l["bbox"]
        cx = (bbox[0] + bbox[2]) / 2
        lines.append(
            {
                "panel": "front" if cx < width / 2 else "back",
                "text": l["text"],
                "bbox": bbox,
                "conf": round(l["conf"], 3),
                "cap_h": cap_height(gray, bbox),
            }
        )
    lines.sort(key=lambda l: (l["panel"] != "front", l["bbox"][1], l["bbox"][0]))
    for i, l in enumerate(lines):
        l["id"] = i
    data = {"sha256": digest, "width": width, "height": height, "lines": lines}
    cache_file.write_text(json.dumps(data), encoding="utf-8")
    return data
