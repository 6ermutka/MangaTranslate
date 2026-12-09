"""Put the translation back on the cleaned page.

Each translated region gets a rectangle (the bubble's interior, or the text box
when there is no bubble). The text is wrapped and the font size is the largest
one that still fits. The ink colour follows the background, so a translation
stays readable on a dark bubble as well as on a white one. Free text without a
bubble gets a contrasting outline so it stays readable on artwork. Sound
effects are left as drawn art.
"""

from __future__ import annotations

from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import ROOT, settings
from .models import Region

BUNDLED_FONTS = ROOT / "assets" / "fonts"
FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Comic Sans MS Bold.ttf",
    "/System/Library/Fonts/Supplemental/Trebuchet MS Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/opentype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]
LINE_HEIGHT = 1.12
BUBBLE_INSET = 0.10  # share of the bubble kept as margin on each side
MIN_FONT = 6
# A box this much taller than it is wide holds rotated lettering: the source
# was printed vertically along the strip, so the translation is rotated too.
VERTICAL_ASPECT = 2.2


# Letters a font must draw for each supported target language. A font that
# misses them would make `_sanitize` drop letters from the translation.
LANG_SAMPLES = {
    "ru": "ПриветЁё", "uk": "ЇїЄєІіҐґ", "en": "Hello", "es": "ñáéíóú¿¡",
    "de": "äöüßÄÖÜ", "fr": "éèêçàœ", "pt": "ãõçáâ", "it": "àèìòù",
    "pl": "ąćęłńóśźż", "tr": "ğışçöüİ",
}
TYPOGRAPHY = "—«»…"

# Language of the page being typeset. render_page sets it; contextvars keep
# parallel renders in different threads from seeing each other's language.
_lang: ContextVar[str] = ContextVar("typeset_lang", default="ru")
# Font picked by hand for a title. Empty = choose by language.
_font_pick: ContextVar[str] = ContextVar("typeset_font", default="")


@lru_cache(maxsize=4096)
def _covers(path: str, sample: str) -> bool:
    """True when the font draws real glyphs (not the .notdef box) for `sample`."""
    try:
        font = ImageFont.truetype(path, 20)
    except OSError:
        return False
    notdef = bytes(font.getmask(_NOTDEF))
    return all(bytes(font.getmask(ch)) != notdef for ch in sample)


def _covers_cyrillic(path: str) -> bool:
    return _covers(path, LANG_SAMPLES["ru"] + TYPOGRAPHY)


def bundled_fonts() -> list[str]:
    """Fonts shipped in backend/assets/fonts, comic faces first."""
    if not BUNDLED_FONTS.is_dir():
        return []
    fonts = sorted(BUNDLED_FONTS.glob("*.ttf"), key=lambda p: p.name.lower())
    fonts.sort(key=lambda p: 0 if "anime" in p.name.lower() else 1)
    return [str(p) for p in fonts]


@lru_cache(maxsize=16)
def font_for(lang: str) -> str:
    """First font (FONT_PATH, bundled comic faces, system) that has `lang`'s letters."""
    sample = LANG_SAMPLES.get(lang, LANG_SAMPLES["en"])
    candidates = [settings.font_path] if settings.font_path else []
    candidates += bundled_fonts()
    candidates += FONT_CANDIDATES
    for p in candidates:
        if p and Path(p).exists() and _covers(p, sample):
            return p
    raise RuntimeError(
        f"No font with {lang} letters found. Put a .ttf into backend/assets/fonts "
        "or set FONT_PATH in .env"
    )


def _font_path() -> str:
    picked = _font_pick.get()
    if picked:
        return picked
    return font_for(_lang.get())


def available_fonts() -> list[dict[str, str]]:
    """Fonts the reader can pick from: bundled faces, then system ones."""
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for path in [*bundled_fonts(), *FONT_CANDIDATES]:
        if path in seen or not Path(path).exists():
            continue
        seen.add(path)
        out.append({"id": path, "name": Path(path).stem})
    return out


def resolve_font(name: str) -> str:
    """Accept a font id from the API and return a usable path ("" = auto)."""
    if not name:
        return ""
    for font in available_fonts():
        if name in (font["id"], font["name"]):
            return font["id"]
    raise ValueError("шрифт не найден")


@lru_cache(maxsize=256)
def _font_file(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return _font_file(_font_path(), size)


def _target(r: Region) -> tuple[float, float, float, float]:
    bx1, by1, bx2, by2 = r.box
    if not r.bubble:
        return bx1, by1, bx2, by2
    x1: float
    y1: float
    x2: float
    y2: float
    x1, y1, x2, y2 = r.bubble
    px, py = (x2 - x1) * BUBBLE_INSET, (y2 - y1) * BUBBLE_INSET
    x1, y1, x2, y2 = x1 + px, y1 + py, x2 - px, y2 - py
    # never smaller than the text that used to be there
    return min(x1, bx1), min(y1, by1), max(x2, bx2), max(y2, by2)


def _split_long(font: ImageFont.FreeTypeFont, word: str, max_w: float) -> list[str]:
    """Break a word that cannot fit on a line even at the smallest size."""
    parts: list[str] = []
    cur = ""
    for ch in word:
        if font.getlength(cur + ch) <= max_w or not cur:
            cur += ch
        else:
            parts.append(cur)
            cur = ch
    if cur:
        parts.append(cur)
    return parts


def _wrap(font: ImageFont.FreeTypeFont, text: str, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        cur = ""
        for word in para.split():
            trial = f"{cur} {word}".strip()
            if font.getlength(trial) <= max_w:
                cur = trial
                continue
            if cur:
                lines.append(cur)
                cur = ""
            if font.getlength(word) > max_w:
                parts = _split_long(font, word, max_w)
                lines.extend(parts[:-1])
                cur = parts[-1]
            else:
                cur = word
        if cur:
            lines.append(cur)
    return lines or [""]


def _fits(font: ImageFont.FreeTypeFont, lines: list[str], w: float, h: float) -> bool:
    if any(font.getlength(line) > w for line in lines):
        return False
    return len(lines) * font.size * LINE_HEIGHT <= h


def _fit(text: str, w: float, h: float, max_size: int, min_size: int) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    words = text.split()
    for size in range(max_size, min_size - 1, -1):
        font = _font(size)
        if size > min_size and any(font.getlength(wd) > w for wd in words):
            continue  # a word that does not fit on one line: go smaller first
        lines = _wrap(font, text, w)
        if _fits(font, lines, w, h):
            return font, lines
    # Nothing fit: keep the smallest readable size and cut the overflow.
    size = min_size
    font = _font(size)
    lines = _wrap(font, text, w)
    max_lines = max(1, int(h // (size * LINE_HEIGHT)))
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip() + "…"
    return font, lines


def _style(clean_bgr: np.ndarray, x1: float, y1: float, x2: float, y2: float):
    """Pick ink and outline colours from the background under the text."""
    crop = clean_bgr[max(0, int(y1)):max(0, int(y2)), max(0, int(x1)):max(0, int(x2))]
    dark = False
    if crop.size:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        dark = float(np.median(gray)) < 110
    fill = (245, 245, 245) if dark else (12, 12, 12)
    stroke = (15, 15, 15) if dark else (255, 255, 255)
    return fill, stroke


def _outline(has_bubble: bool, size: float) -> int:
    return 0 if has_bubble else max(2, int(size) // 8)


# Marks the font may not have. Arrows, hearts and stars are common in manga
# lettering, so each one gets a substitute the font can actually draw.
SYMBOL_FALLBACK = {
    "★": ("*",),
    "☆": ("*",),
    "✦": ("*",),
    "✧": ("*",),
    "◈": ("*",),
    "•": ("·",),
    "←": ("<-", "<"),
    "→": ("->", ">"),
    "↑": ("^",),
    "↓": ("v",),
    "↔": ("<->",),
    "⇐": ("<=",),
    "⇒": ("=>",),
    "♡": ("♥", "<3"),
    "❤": ("♥", "<3"),
    "♥": ("<3",),
    "♪": ("~",),
    "♫": ("~",),
    "…": ("...",),
    "—": ("-",),
    "–": ("-",),
    "«": ('"',),
    "»": ('"',),
}
_NOTDEF = "\U0010FFFF"


def _glyph_supported(ch: str) -> bool:
    """True when the current font has a real glyph for `ch`."""
    return _covers(_font_path(), ch)


def _sanitize(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch in "\n\t " or _glyph_supported(ch):
            out.append(ch)
            continue
        for alt in SYMBOL_FALLBACK.get(ch, ()):
            if all(_glyph_supported(c) for c in alt):
                out.append(alt)
                break
        # No substitute: drop it rather than draw an empty box.
    return "".join(out)


def _is_vertical(w: float, h: float) -> bool:
    return h > VERTICAL_ASPECT * w


MERGE_OVERLAP = 0.45  # share of the smaller box that must be shared to merge


def _area(box) -> float:
    return max(1.0, (box[2] - box[0]) * (box[3] - box[1]))


def _intersection(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def _contains(outer, inner, tol: float = 0.03) -> bool:
    return _intersection(outer, inner) >= (1.0 - tol) * _area(inner)


def _union(a, b) -> tuple[float, float, float, float]:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _merge_overlaps(regions: list[Region]) -> list[Region]:
    """Join detections that cover the same balloon in shifted boxes.

    Detection sometimes returns two boxes for the same block of text (a
    balloon split into two halves, or one text found twice). Typesetting both
    into overlapping rectangles prints line over line, so their translations
    are concatenated into one region whose box is the union. A box fully
    inside another is left alone: that is a nested strip and `_layout_boxes`
    carves it instead.
    """
    items = [
        r for r in regions
        if (r.translation or "").strip() and r.kind != "sfx"
    ]
    merged: list[Region] = []
    used: set[int] = set()

    for i, first in enumerate(items):
        if first.id in used:
            continue
        used.add(first.id)
        group = [first]
        box = tuple(float(c) for c in first.box)
        for other in items[i + 1:]:
            if other.id in used:
                continue
            share = _intersection(box, other.box) / _area(other.box)
            smaller = min(_area(box), _area(other.box))
            overlap = _intersection(box, other.box) / smaller
            if share < 0.001 or overlap < MERGE_OVERLAP:
                continue
            if _contains(box, other.box) or _contains(other.box, box):
                continue
            box = _union(box, other.box)
            group.append(other)
            used.add(other.id)

        if len(group) == 1:
            merged.append(first)
            continue

        bubbles = [r.bubble for r in group if r.bubble]
        bubble: tuple[float, float, float, float] | None = None
        if bubbles:
            bubble = bubbles[0]
            for extra in bubbles[1:]:
                bubble = _union(bubble, extra)
        text = " ".join((r.translation or "").strip() for r in group)
        source = " ".join((r.source or "").strip() for r in group).strip()
        merged.append(
            first.model_copy(update={
                "box": (int(box[0]), int(box[1]), int(box[2]), int(box[3])),
                "bubble": (
                    None if bubble is None
                    else (int(bubble[0]), int(bubble[1]), int(bubble[2]), int(bubble[3]))
                ),
                "translation": text,
                "source": source,
                "kind": "speech" if any(r.kind == "speech" for r in group) else first.kind,
            })
        )
    return merged


def _layout_boxes(regions: list[Region]) -> dict[int, tuple[float, float, float, float]]:
    """Effective boxes, with nested regions carved out of their parent.

    Detection often returns one big box for a full-height strip and a second
    box for a credits block printed inside that strip; drawing both on the same
    pixels is unreadable, so the parent is cut where the child starts.
    """
    boxes: dict[int, tuple[float, float, float, float]] = {r.id: _target(r) for r in regions}
    GAP = 4.0
    for outer in regions:
        ox1, oy1, ox2, oy2 = boxes[outer.id]
        outer_area = max(1.0, (ox2 - ox1) * (oy2 - oy1))
        for inner in regions:
            if inner.id == outer.id:
                continue
            cx1, cy1, cx2, cy2 = inner.box
            inner_area = (cx2 - cx1) * (cy2 - cy1)
            if inner_area >= 0.5 * outer_area:
                continue
            ix = max(0.0, min(ox2, cx2) - max(ox1, cx1))
            iy = max(0.0, min(oy2, cy2) - max(oy1, cy1))
            if ix * iy < 0.8 * inner_area:
                continue
            if (oy2 - oy1) > (ox2 - ox1):
                if cy1 > oy1 + (oy2 - oy1) * 0.15:
                    oy2 = min(oy2, cy1 - GAP)
                elif cy2 < oy2:
                    oy1 = max(oy1, cy2 + GAP)
            else:
                if cx1 > ox1 + (ox2 - ox1) * 0.15:
                    ox2 = min(ox2, cx1 - GAP)
                elif cx2 < ox2:
                    ox1 = max(ox1, cx2 + GAP)
            boxes[outer.id] = (ox1, oy1, ox2, oy2)

    # Partial overlaps: two boxes sharing a strip. Their translations are
    # centred in their whole box, so a shared strip makes the two texts print
    # on top of each other; the strip is split between them at its mid-line.
    MIN_SIDE = 8.0
    for i, a in enumerate(regions):
        for b in regions[i + 1:]:
            ax1, ay1, ax2, ay2 = boxes[a.id]
            bx1, by1, bx2, by2 = boxes[b.id]
            ox1, oy1 = max(ax1, bx1), max(ay1, by1)
            ox2, oy2 = min(ax2, bx2), min(ay2, by2)
            iw, ih = ox2 - ox1, oy2 - oy1
            if iw <= 2 or ih <= 2:
                continue
            smaller = min((ax2 - ax1) * (ay2 - ay1), (bx2 - bx1) * (by2 - by1))
            if iw * ih < 0.25 * max(1.0, smaller):
                continue  # a sliver at the edge does not push the texts together
            if ih <= iw:  # stacked vertically
                cut = (oy1 + oy2) / 2
                if ay1 + ay2 <= by1 + by2:
                    na = (ax1, ay1, ax2, cut - GAP)
                    nb = (bx1, cut + GAP, bx2, by2)
                else:
                    na = (ax1, cut + GAP, ax2, ay2)
                    nb = (bx1, by1, bx2, cut - GAP)
            else:  # side by side
                cut = (ox1 + ox2) / 2
                if ax1 + ax2 <= bx1 + bx2:
                    na = (ax1, ay1, cut - GAP, ay2)
                    nb = (cut + GAP, by1, bx2, by2)
                else:
                    na = (cut + GAP, ay1, ax2, ay2)
                    nb = (bx1, by1, cut - GAP, by2)
            if min(na[2] - na[0], na[3] - na[1], nb[2] - nb[0], nb[3] - nb[1]) < MIN_SIDE:
                continue  # the split would leave one box unusable
            boxes[a.id], boxes[b.id] = na, nb
    return boxes


def _draw_vertical(im: Image.Image, text: str, box: tuple[float, float, float, float],
                   max_size: int, min_size: int, fill, stroke, has_bubble: bool) -> None:
    """Rotate the block 90° clockwise so it runs along a tall, narrow strip."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    # Text length runs along the long axis; the short axis is the line budget.
    font, lines = _fit(text, h, w, max_size, min_size)
    outline = _outline(has_bubble, font.size)
    step = font.size * LINE_HEIGHT
    canvas = Image.new("RGBA", (max(1, int(h)), max(1, int(w))), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    y = (w - step * len(lines)) / 2
    for line in lines:
        lw = font.getlength(line)
        draw.text(
            ((h - lw) / 2, y), line, font=font, fill=(*fill, 255),
            stroke_width=outline, stroke_fill=(*stroke, 255),
        )
        y += step
    rotated = canvas.rotate(-90, expand=True)  # 90° clockwise: reads top → bottom
    im.paste(rotated, (int(x1), int(y1)), rotated)


def _draw_rotated(im: Image.Image, text: str, box: tuple[float, float, float, float],
                  angle: float, max_size: int, min_size: int, fill, stroke,
                  has_bubble: bool) -> None:
    """Letter the box upright, then turn the block by `angle` degrees.

    The block is centred on the box, so a 90° turn reads down a strip and a
    360° one lands exactly where the upright text was. A turned block can
    reach past its box; that is what the reader asked for when turning it.
    """
    x1, y1, x2, y2 = box
    w, h = max(8.0, x2 - x1), max(8.0, y2 - y1)
    font, lines = _fit(text, w, h, max_size, min_size)
    outline = _outline(has_bubble, font.size)
    step = font.size * LINE_HEIGHT
    canvas = Image.new("RGBA", (int(round(w)), int(round(h))), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    y = (h - step * len(lines)) / 2
    for line in lines:
        lw = font.getlength(line)
        draw.text(
            ((w - lw) / 2, y), line, font=font, fill=(*fill, 255),
            stroke_width=outline, stroke_fill=(*stroke, 255),
        )
        y += step
    # PIL turns counter-clockwise, the region stores clockwise degrees.
    turned = canvas.rotate(-angle, expand=True, resample=Image.BICUBIC)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    im.paste(
        turned,
        (int(round(cx - turned.width / 2)), int(round(cy - turned.height / 2))),
        turned,
    )


def render_page(clean_bgr: np.ndarray, regions: list[Region], lang: str = "ru",
                font: str = "") -> np.ndarray:
    token = _lang.set(lang)
    font_token = _font_pick.set(font)
    try:
        return _render_page(clean_bgr, regions)
    finally:
        _font_pick.reset(font_token)
        _lang.reset(token)


def _render_page(clean_bgr: np.ndarray, regions: list[Region]) -> np.ndarray:
    img_h = clean_bgr.shape[0]
    max_size = max(16, img_h // 30)
    min_size = max(MIN_FONT + 2, img_h // 130)

    im = Image.fromarray(cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(im)
    regions = _merge_overlaps(regions)
    layout = _layout_boxes(regions)
    for r in regions:
        text = _sanitize(r.translation).strip()
        if not text or r.kind == "sfx":
            continue
        x1, y1, x2, y2 = layout[r.id]
        w, h = x2 - x1, y2 - y1
        if w < 8 or h < 8:
            continue
        fill, stroke = _style(clean_bgr, x1, y1, x2, y2)
        has_bubble = bool(r.bubble)

        if abs(r.rotation) > 0.5:
            _draw_rotated(im, text, (x1, y1, x2, y2), r.rotation, max_size, min_size,
                          fill, stroke, has_bubble)
            continue

        if _is_vertical(w, h):
            _draw_vertical(im, text, (x1, y1, x2, y2), max_size, min_size, fill, stroke, has_bubble)
            continue

        font, lines = _fit(text, w, h, max_size, min_size)
        size = font.size
        outline = _outline(has_bubble, size)
        step = size * LINE_HEIGHT
        y = (y1 + y2) / 2 - step * len(lines) / 2
        for line in lines:
            lw = font.getlength(line)
            draw.text(
                ((x1 + x2) / 2 - lw / 2, y), line, font=font, fill=fill,
                stroke_width=outline, stroke_fill=stroke,
            )
            y += step
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
