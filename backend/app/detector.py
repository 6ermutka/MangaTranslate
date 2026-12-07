"""Bubble and text detection with ogkalu/comic-text-and-bubble-detector.

The ONNX export takes `images` (N,3,640,640, RGB in 0..1, plain resize, no
normalisation) and `orig_target_sizes` (N,2 = W,H) and returns labels, boxes
(x1,y1,x2,y2 in original pixels) and scores.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import cv2
import numpy as np
import onnxruntime as ort
from huggingface_hub import hf_hub_download

from .config import settings

log = logging.getLogger("detector")
LABELS = ("bubble", "text_bubble", "text_free")
INPUT_SIZE = 640


@dataclass
class Detection:
    label: str
    box: tuple[int, int, int, int]
    score: float


@dataclass
class TextRegion:
    box: tuple[int, int, int, int]
    bubble: tuple[int, int, int, int] | None
    free: bool


def model_path() -> str:
    local = settings.models_dir / settings.detector_file
    if local.exists():
        return str(local)
    return hf_hub_download(
        settings.detector_repo,
        settings.detector_file,
        local_dir=settings.models_dir,
        revision=settings.detector_revision or None,
    )


def _build_session(use_coreml: bool) -> ort.InferenceSession:
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    providers = ["CPUExecutionProvider"]
    if use_coreml and "CoreMLExecutionProvider" in ort.get_available_providers():
        providers = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    return ort.InferenceSession(model_path(), opts, providers=providers)


_session_lock = threading.Lock()
_session_cache: ort.InferenceSession | None = None


def _session() -> ort.InferenceSession:
    global _session_cache
    with _session_lock:
        if _session_cache is None:
            _session_cache = _build_session(settings.detector_use_coreml)
        return _session_cache


def _cpu_session() -> ort.InferenceSession:
    """Rebuild on CPU after the accelerator refused to run the model."""
    global _session_cache
    with _session_lock:
        _session_cache = _build_session(False)
        return _session_cache


def detect(image_bgr: np.ndarray, threshold: float | None = None) -> list[Detection]:
    threshold = settings.detector_threshold if threshold is None else threshold
    h, w = image_bgr.shape[:2]
    rgb = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB)
    x = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_LINEAR)
    x = (x.astype(np.float32) / 255.0).transpose(2, 0, 1)[None]
    feeds = {"images": x, "orig_target_sizes": np.array([[w, h]], dtype=np.int64)}
    session = _session()
    try:
        labels, boxes, scores = session.run(None, feeds)
    except Exception as e:
        if "CoreMLExecutionProvider" not in session.get_providers():
            raise
        # CoreML partitions this model badly and fails on some pages at run
        # time; rebuild the whole session on CPU and carry on.
        log.warning("CoreML inference failed (%s); falling back to CPU", e)
        labels, boxes, scores = _cpu_session().run(None, feeds)
    out: list[Detection] = []
    for lab, box, sc in zip(labels[0], boxes[0], scores[0], strict=False):
        if sc < threshold:
            continue
        x1, y1, x2, y2 = box
        x1, x2 = int(max(0, x1)), int(min(w, x2))
        y1, y2 = int(max(0, y1)), int(min(h, y2))
        if x2 - x1 < 4 or y2 - y1 < 4:
            continue
        out.append(Detection(LABELS[int(lab)], (x1, y1, x2, y2), float(sc)))
    return _nms(out)


def _iou(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if not inter:
        return 0.0
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])  # noqa: E731
    return inter / (area(a) + area(b) - inter)


def _nms(dets: list[Detection], thr: float = 0.6) -> list[Detection]:
    dets = sorted(dets, key=lambda d: d.score, reverse=True)
    kept: list[Detection] = []
    for d in dets:
        if all(k.label != d.label or _iou(k.box, d.box) < thr for k in kept):
            kept.append(d)
    return kept


def _containment(inner, outer) -> float:
    ix = max(0, min(inner[2], outer[2]) - max(inner[0], outer[0]))
    iy = max(0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return (ix * iy) / area if area else 0.0


def text_regions(dets: list[Detection], rtl: bool = False) -> list[TextRegion]:
    """Pair every text box with the bubble that contains it, in reading order."""
    bubbles = [d.box for d in dets if d.label == "bubble"]
    regions: list[TextRegion] = []
    for d in dets:
        if d.label == "bubble":
            continue
        best, best_c = None, 0.0
        for b in bubbles:
            c = _containment(d.box, b)
            if c > best_c:
                best, best_c = b, c
        bubble = best if best_c >= 0.6 else None
        regions.append(TextRegion(d.box, bubble, free=bubble is None))
    return reading_order(regions, rtl=rtl)


def reading_order(regions: list[TextRegion], rtl: bool = False) -> list[TextRegion]:
    """Rough reading order: rows top to bottom, then left to right (or RTL for manga)."""
    if not regions:
        return regions
    heights = sorted(r.box[3] - r.box[1] for r in regions)
    band = max(24, heights[len(heights) // 2] // 2)
    key_x = (lambda r: -r.box[0]) if rtl else (lambda r: r.box[0])
    return sorted(regions, key=lambda r: (r.box[1] // band, key_x(r)))
