"""
image_generator.py
==================
Renders the Index terminal-style Prescript card (800x1000 PNG, pitch black).

* Emblem  : loads ``assets/emblem.png`` (or ``./emblem.png``) when present,
            otherwise draws a geometric pointing-hand-and-flower in code.
            Either way it gets a multi-pass Gaussian cyan glow (#00A8FF).
* Text    : centered white monospace with a #38B6FF outer glow, 3-5 lines.
* HUD     : faint corner brackets + scanlines, and a dark-cyan footer stamp.
* Urgent  : electric cyan/white pulsing border rings and a [URGENT DIRECTIVE] header.

Font lookup order: $FONT_PATH, assets/font.ttf, ./font.ttf (bundled DotGothic16 pixel font),
common system monospace fonts,
then Pillow's built-in font (works, but is not monospaced).
"""

from __future__ import annotations

import io
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from dotenv import load_dotenv
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"

WIDTH, HEIGHT = 800, 1000
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
GLOW_CYAN = (0, 168, 255)  # #00A8FF  emblem glow
TEXT_GLOW = (56, 182, 255)  # #38B6FF  text glow
ELECTRIC = (0, 240, 255)  # urgent border
FAINT_CYAN = (16, 96, 128)  # footer stamp
DIM_CYAN = (0, 52, 74)  # HUD brackets, normal border

EMBLEM_BOX = 440  # art size (px) before the glow padding
EMBLEM_PAD = 130  # room for the glow to fade out completely
EMBLEM_TOP = 10  # y of the padded emblem layer (art itself starts at EMBLEM_TOP + EMBLEM_PAD)
TEXT_REGION = (630, 900)  # vertical band where the Prescript text is centered
TEXT_MAX_WIDTH = 680
MAX_LINES = 5

# --------------------------------------------------------------------------- #
# FONTS
# --------------------------------------------------------------------------- #

_FONT_PATHS = [
    os.getenv("FONT_PATH", ""),
    str(ASSETS_DIR / "font.ttf"),
    str(ASSETS_DIR / "font.otf"),
    str(BASE_DIR / "font.ttf"),  # bundled DejaVu Sans Mono (flat repo layout, cloud-friendly)
    # Linux
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/liberation-mono/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
    "/usr/share/fonts/truetype/ubuntu/UbuntuMono-R.ttf",
    # macOS
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Monaco.ttf",
    "/Library/Fonts/Courier New.ttf",
    # Windows
    "C:/Windows/Fonts/consola.ttf",
    "C:/Windows/Fonts/lucon.ttf",
    "C:/Windows/Fonts/cour.ttf",
    # bare names (Pillow also searches the platform font directories)
    "DejaVuSansMono.ttf",
    "LiberationMono-Regular.ttf",
    "consola.ttf",
    "cour.ttf",
]


@lru_cache(maxsize=32)
def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_PATHS:
        if not path:
            continue
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:  # Pillow >= 10.1
        return ImageFont.load_default(size)
    except TypeError:  # pragma: no cover - very old Pillow
        return ImageFont.load_default()


# --------------------------------------------------------------------------- #
# GLOW HELPERS
# --------------------------------------------------------------------------- #

def _glow(mask: Image.Image, color: Tuple[int, int, int], passes: List[Tuple[float, float]]) -> Image.Image:
    """Multi-pass Gaussian glow. ``passes`` = [(blur radius, gain), ...]. Returns RGB on black."""
    out = Image.new("RGB", mask.size, BLACK)
    for radius, gain in passes:
        blurred = mask.filter(ImageFilter.GaussianBlur(radius))
        if gain != 1.0:
            blurred = blurred.point(lambda v, g=gain: min(255, int(v * g)))
        tinted = ImageOps.colorize(blurred, black=BLACK, white=color)
        out = ImageChops.add(out, tinted)
    return out


# --------------------------------------------------------------------------- #
# EMBLEM
# --------------------------------------------------------------------------- #

def _ellipse_points(cx: float, cy: float, rx: float, ry: float, angle_deg: float, n: int = 64):
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        pts.append((cx + x * ca - y * sa, cy + x * sa + y * ca))
    return pts


def _draw_emblem_art(size: int = EMBLEM_BOX) -> Image.Image:
    """Programmatic pointing-hand-and-flower, white line art on black (RGB)."""
    ss = 3  # supersampling factor
    s = size / 440.0 * ss

    def sc(v):
        return v * s

    def box(x0, y0, x1, y1):
        return (sc(x0), sc(y0), sc(x1), sc(y1))

    big = size * ss
    line = max(3, int(2.4 * ss))

    # 1) Hand silhouette = union of shapes, then outlined (no inner overlap lines).
    sil = Image.new("L", (big, big), 0)
    d = ImageDraw.Draw(sil)
    d.rounded_rectangle(box(196, 118, 240, 330), radius=sc(22), fill=255)  # index finger
    d.rounded_rectangle(box(242, 205, 282, 330), radius=sc(20), fill=255)  # middle (folded)
    d.rounded_rectangle(box(284, 220, 320, 330), radius=sc(18), fill=255)  # ring
    d.rounded_rectangle(box(322, 240, 352, 330), radius=sc(15), fill=255)  # pinky
    d.rounded_rectangle(box(176, 285, 356, 402), radius=sc(40), fill=255)  # palm
    thumb = [(sc(x), sc(y)) for x, y in _ellipse_points(176, 336, 19, 52, -24)]
    d.polygon(thumb, fill=255)

    k = line * 2 + 1
    outline = ImageChops.subtract(sil.filter(ImageFilter.MaxFilter(k)), sil.filter(ImageFilter.MinFilter(k)))
    art = Image.new("L", (big, big), 0)
    art = ImageChops.lighter(art, outline)

    # 2) Inner detail lines: finger separators, knuckles, cuff.
    ad = ImageDraw.Draw(art)
    w = line
    ad.line([(sc(241), sc(212)), (sc(241), sc(300))], fill=255, width=w)
    ad.line([(sc(283), sc(226)), (sc(283), sc(300))], fill=255, width=w)
    ad.line([(sc(321), sc(244)), (sc(321), sc(300))], fill=255, width=w)
    ad.line([(sc(206), sc(416)), (sc(326), sc(416))], fill=255, width=w)  # cuff lines
    ad.line([(sc(214), sc(430)), (sc(318), sc(430))], fill=255, width=w)

    # 3) Flower hovering above the fingertip.
    fx, fy = 218, 62
    for i in range(8):
        ang = i * 45
        px = fx + 26 * math.cos(math.radians(ang))
        py = fy + 26 * math.sin(math.radians(ang))
        pts = [(sc(x), sc(y)) for x, y in _ellipse_points(px, py, 10, 22, ang + 90)]
        ad.polygon(pts, fill=0)  # knock out whatever is beneath the petal
        ad.line(pts + [pts[0]], fill=255, width=w, joint="curve")
    ad.ellipse(box(fx - 11, fy - 11, fx + 11, fy + 11), fill=0, outline=255, width=w)
    # stem tying the flower to the hand
    ad.line([(sc(fx), sc(fy + 52)), (sc(fx), sc(112))], fill=255, width=w)

    art = art.resize((size, size), Image.LANCZOS)

    rgb = Image.new("RGB", (size, size), BLACK)
    rgb.paste(Image.new("RGB", (size, size), WHITE), mask=art)

    # cyan flower core
    core = Image.new("L", (size * ss, size * ss), 0)
    ImageDraw.Draw(core).ellipse(box(fx - 6, fy - 6, fx + 6, fy + 6), fill=255)
    core = core.resize((size, size), Image.LANCZOS)
    rgb.paste(Image.new("RGB", (size, size), (120, 220, 255)), mask=core)
    return rgb


def _load_custom_emblem() -> Optional[Image.Image]:
    """
    Load emblem.png (transparent or black background). It is flattened on black,
    trimmed of empty margins and scaled to fit the emblem box, up or down.
    """
    for candidate in (ASSETS_DIR / "emblem.png", BASE_DIR / "emblem.png"):
        if candidate.is_file():
            try:
                img = Image.open(candidate).convert("RGBA")
            except OSError:
                continue
            flat = Image.new("RGB", img.size, BLACK)
            flat.paste(img, mask=img.getchannel("A"))
            bbox = flat.convert("L").point(lambda v: 255 if v > 6 else 0).getbbox()
            if bbox:
                flat = flat.crop(bbox)
            fitted = ImageOps.contain(flat, (EMBLEM_BOX - 40, EMBLEM_BOX - 40), Image.LANCZOS)
            out = Image.new("RGB", (EMBLEM_BOX, EMBLEM_BOX), BLACK)
            out.paste(fitted, ((EMBLEM_BOX - fitted.width) // 2, (EMBLEM_BOX - fitted.height) // 2))
            return out
    return None


@lru_cache(maxsize=1)
def _emblem_layer() -> Image.Image:
    """Emblem + multi-pass cyan glow on black, padded so the glow is not clipped."""
    custom = _load_custom_emblem()
    art = custom or _draw_emblem_art()
    # Custom logos usually ship with their own glow: add only a faint, deeper-blue halo so the
    # logo keeps its original colors instead of washing out toward cyan.
    halo_gain = 0.22 if custom is not None else 1.0
    halo_color = (20, 70, 220) if custom is not None else GLOW_CYAN
    size = EMBLEM_BOX + 2 * EMBLEM_PAD
    padded = Image.new("RGB", (size, size), BLACK)
    # Center on the artwork's visual bounding box, not on its canvas.
    bbox = art.convert("L").point(lambda v: 255 if v > 16 else 0).getbbox()
    dx = (EMBLEM_BOX - (bbox[0] + bbox[2])) // 2 if bbox else 0
    padded.paste(art, (EMBLEM_PAD + dx, EMBLEM_PAD))
    mask = padded.convert("L")
    mask = ImageOps.autocontrast(mask)
    halo = _glow(mask, halo_color, [(r, g * halo_gain) for r, g in ((40, 0.9), (22, 1.0), (10, 1.2), (4, 1.4))])
    return ImageChops.add(halo, padded)


# --------------------------------------------------------------------------- #
# TEXT LAYOUT
# --------------------------------------------------------------------------- #

def _wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> List[str]:
    lines: List[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if font.getlength(trial) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _fit_text(text: str) -> Tuple[ImageFont.FreeTypeFont, List[str], int]:
    """Largest font size that wraps into at most MAX_LINES lines."""
    for size in (48, 40, 32, 28, 24, 20):  # DotGothic16 is crispest at 16 / 32 / 48
        font = _font(size)
        lines = _wrap(text, font, TEXT_MAX_WIDTH)
        if len(lines) <= MAX_LINES:
            return font, lines, size
    font = _font(16)
    return font, _wrap(text, font, TEXT_MAX_WIDTH)[:MAX_LINES], 16


# --------------------------------------------------------------------------- #
# CARD
# --------------------------------------------------------------------------- #

def _hud_base() -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BLACK)
    d = ImageDraw.Draw(img)
    for y in range(0, HEIGHT, 4):  # barely-there scanlines
        d.line([(0, y), (WIDTH, y)], fill=(0, 5, 8))
    return img


def _corner_brackets(d: ImageDraw.ImageDraw, inset: int, length: int, color, width: int = 2) -> None:
    x0, y0, x1, y1 = inset, inset, WIDTH - inset, HEIGHT - inset
    for (cx, cy, dx, dy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
        d.line([(cx, cy), (cx + dx * length, cy)], fill=color, width=width)
        d.line([(cx, cy), (cx, cy + dy * length)], fill=color, width=width)


def _urgent_border(canvas: Image.Image) -> Image.Image:
    """Static 'pulse': concentric rings that fade outward, plus a bright white edge."""
    ring_mask = Image.new("L", (WIDTH, HEIGHT), 0)
    rd = ImageDraw.Draw(ring_mask)
    for inset, level, width in ((14, 255, 3), (26, 170, 2), (38, 105, 2), (50, 60, 1)):
        rd.rectangle([inset, inset, WIDTH - inset, HEIGHT - inset], outline=level, width=width)
    glow = _glow(ring_mask, ELECTRIC, [(18, 1.2), (8, 1.4), (3, 1.2)])
    canvas = ImageChops.add(canvas, glow)
    ring_color = Image.new("RGB", (WIDTH, HEIGHT), ELECTRIC)
    canvas.paste(ring_color, mask=ring_mask.point(lambda v: v if v < 250 else 0))
    d = ImageDraw.Draw(canvas)
    d.rectangle([14, 14, WIDTH - 14, HEIGHT - 14], outline=WHITE, width=3)
    return canvas


def render_prescript_card(
    text: str,
    level: int,
    rank: str,
    prescript_id: int,
    urgent: bool = False,
) -> io.BytesIO:
    """Render the card and return PNG bytes in a BytesIO (position 0)."""
    canvas = _hud_base()
    d = ImageDraw.Draw(canvas)

    # border / HUD
    if urgent:
        canvas = _urgent_border(canvas)
        d = ImageDraw.Draw(canvas)
        _corner_brackets(d, 62, 46, ELECTRIC, 3)
    else:
        d.rectangle([18, 18, WIDTH - 18, HEIGHT - 18], outline=(4, 22, 32), width=1)
        _corner_brackets(d, 34, 34, DIM_CYAN, 2)

    # emblem
    emblem = _emblem_layer()
    canvas.paste(ImageChops.add(canvas.crop((((WIDTH - emblem.width) // 2), EMBLEM_TOP,
                                             ((WIDTH - emblem.width) // 2) + emblem.width,
                                             EMBLEM_TOP + emblem.height)), emblem),
                 ((WIDTH - emblem.width) // 2, EMBLEM_TOP))
    d = ImageDraw.Draw(canvas)

    # urgent header
    if urgent:
        header_font = _font(32)
        header = "[URGENT DIRECTIVE]"
        hmask = Image.new("L", (WIDTH, HEIGHT), 0)
        ImageDraw.Draw(hmask).text((WIDTH // 2, 74), header, font=header_font, fill=255, anchor="mm")
        canvas = ImageChops.add(canvas, _glow(hmask, ELECTRIC, [(12, 1.3), (5, 1.4)]))
        d = ImageDraw.Draw(canvas)
        d.text((WIDTH // 2, 74), header, font=header_font, fill=(225, 255, 255), anchor="mm")

    # prescript text
    font, lines, size = _fit_text(text)
    line_h = int(size * 1.4)
    block_h = line_h * len(lines)
    top = TEXT_REGION[0] + max(0, (TEXT_REGION[1] - TEXT_REGION[0] - block_h) // 2)

    tmask = Image.new("L", (WIDTH, HEIGHT), 0)
    td = ImageDraw.Draw(tmask)
    for i, line in enumerate(lines):
        td.text((WIDTH // 2, top + i * line_h), line, font=font, fill=255, anchor="ma")
    canvas = ImageChops.add(canvas, _glow(tmask, TEXT_GLOW, [(9, 0.9), (4, 1.0)]))
    d = ImageDraw.Draw(canvas)
    for i, line in enumerate(lines):
        d.text((WIDTH // 2, top + i * line_h), line, font=font, fill=WHITE, anchor="ma")

    # footer stamp
    stamp = f"RESEARCH LV. {level} // {rank.upper()} // PRESCRIPT #{prescript_id:06d}"
    stamp_font = _font(16)
    while stamp_font.getlength(stamp) > WIDTH - 120 and stamp_font.size > 10:
        stamp_font = _font(stamp_font.size - 1)
    stamp_y = HEIGHT - (74 if urgent else 52)
    d.text((WIDTH // 2, stamp_y), stamp, font=stamp_font, fill=FAINT_CYAN, anchor="mm")

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf


if __name__ == "__main__":  # python image_generator.py  -> writes preview PNGs
    sample = "Upon seeing the color blue, pour a glass of water and leave it untouched while keeping your left hand in your pocket. The Will of the City is absolute."
    for name, urgent in (("preview_normal.png", False), ("preview_urgent.png", True)):
        Path(name).write_bytes(render_prescript_card(sample, 7, "Proselyte", 42, urgent).getvalue())
        print("wrote", name)
