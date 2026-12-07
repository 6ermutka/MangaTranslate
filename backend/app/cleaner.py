"""Remove original lettering from a page.

Text inside a bubble: find the bubble's flat interior (the bright connected
area around the text), and repaint the text box with the interior colour,
clipped to that interior so the bubble outline survives.

Free text or textured bubbles: mask the glyph pixels and inpaint them.
LaMa can replace the inpaint step later without changing the interface.
"""

from __future__ import annotations

import cv2
import numpy as np

from .models import Region

PAD = 5


def clean_page(image_bgr: np.ndarray, regions: list[Region]) -> np.ndarray:
    out = image_bgr.copy()
    inpaint_mask = np.zeros(out.shape[:2], np.uint8)
    for r in regions:
        if r.kind == "sfx":
            continue  # keep sound effects drawn as art
        if r.bubble and _fill_in_bubble(out, r):
            continue
        _glyph_mask(image_bgr, r.box, inpaint_mask)
    if inpaint_mask.any():
        out = cv2.inpaint(out, inpaint_mask, 4, cv2.INPAINT_NS)
    return out


def _expand(box, pad, w, h):
    x1, y1, x2, y2 = box
    return max(0, x1 - pad), max(0, y1 - pad), min(w, x2 + pad), min(h, y2 + pad)


def _fill_in_bubble(img: np.ndarray, r: Region) -> bool:
    h, w = img.shape[:2]
    bx1, by1, bx2, by2 = _expand(r.bubble, 2, w, h)
    crop = img[by1:by2, bx1:bx2]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

    tx1, ty1, tx2, ty2 = r.box
    tx1, ty1, tx2, ty2 = tx1 - bx1, ty1 - by1, tx2 - bx1, ty2 - by1
    text_zone = np.zeros_like(gray)
    cv2.rectangle(text_zone, (tx1 - PAD, ty1 - PAD), (tx2 + PAD, ty2 + PAD), 255, -1)

    # Background brightness: pixels around the text but inside the bubble box
    ring = cv2.bitwise_and(cv2.dilate(text_zone, np.ones((15, 15), np.uint8)), cv2.bitwise_not(text_zone))
    samples = gray[ring > 0]
    if samples.size < 30:
        return False
    bg_level = np.percentile(samples, 75)
    if bg_level < 120:
        return False  # dark bubble: leave it to inpaint

    bright = (gray > bg_level - 45).astype(np.uint8) * 255
    bright = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    n, lbl, _stats, _ = cv2.connectedComponentsWithStats(bright, connectivity=4)
    if n < 2:
        return False
    ring_labels = lbl[(ring > 0) & (bright > 0)]
    if ring_labels.size == 0:
        return False
    interior_id = np.bincount(ring_labels).argmax()
    interior = (lbl == interior_id).astype(np.uint8) * 255

    # Fill holes (the glyphs) so the interior is solid, then pull away from the outline
    contours, _ = cv2.findContours(interior, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    solid = np.zeros_like(interior)
    cv2.drawContours(solid, contours, -1, 255, -1)
    solid = cv2.erode(solid, np.ones((5, 5), np.uint8))

    area = cv2.bitwise_and(solid, text_zone)
    if area.sum() / 255 < 0.5 * (tx2 - tx1) * (ty2 - ty1):
        return False

    colour = np.median(crop[(interior > 0) & (ring > 0)], axis=0)
    if np.std(crop[(interior > 0) & (ring > 0)].astype(np.float32)) > 28:
        return False  # gradient or screentone: inpaint instead
    crop[area > 0] = colour.astype(np.uint8)
    return True


def _glyph_mask(img: np.ndarray, box, mask: np.ndarray) -> None:
    h, w = img.shape[:2]
    x1, y1, x2, y2 = _expand(box, 3, w, h)
    gray = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    # Glyphs differ from their surroundings: dark text on light or light on dark
    blur = cv2.medianBlur(gray, 21 if min(gray.shape) > 25 else 3)
    diff = cv2.absdiff(gray, blur)
    _, m = cv2.threshold(diff, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    m = cv2.dilate(m, np.ones((5, 5), np.uint8), iterations=2)
    mask[y1:y2, x1:x2] |= m
