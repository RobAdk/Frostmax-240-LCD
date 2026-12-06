"""Draw the 320x240 screen image from sensor readings.

Layout: a grid of tiles (2x1 for 1-2 stats, 2x2 for 3-4, 3x2 for 5-6).
Each tile shows a label, a big value and a bar whose colour goes
green -> yellow -> red as the value rises. Tiles can sit semi-transparently
on top of a background picture/video frame.
"""
import os
import subprocess

from PIL import Image, ImageDraw, ImageFont

from .lcd import WIDTH, HEIGHT
from .sensors import describe

FONT_CANDIDATES = [                          # common locations on Arch, Debian/Ubuntu, Fedora
    "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
]
BG = (8, 10, 16)
TILE_BG = (22, 26, 36)
LABEL = (150, 160, 180)
VALUE = (245, 245, 250)
BAR_BG = (45, 50, 62)

_font_cache = {}
_font_path = None


def font_path():
    """A bold sans-serif font file: ask fontconfig first, then try known paths."""
    global _font_path
    if _font_path is None:
        _font_path = ""
        try:
            out = subprocess.run(["fc-match", "-f", "%{file}", "sans-serif:bold"],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            if out.lower().endswith((".ttf", ".otf")) and os.path.exists(out):
                _font_path = out
        except (OSError, subprocess.SubprocessError):
            pass
        if not _font_path:
            _font_path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), "")
    return _font_path


def font(size):
    if size not in _font_cache:
        path = font_path()
        _font_cache[size] = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    return _font_cache[size]


def bar_colour(frac):
    """0.0 = green, 0.5 = yellow, 1.0 = red."""
    frac = min(max(frac, 0.0), 1.0)
    if frac < 0.5:
        return (int(510 * frac), 200, 60)
    return (255, int(200 - 330 * (frac - 0.5)), 50)


def fmt(value, unit):
    if value is None:
        return "--"
    if unit == "GHz":
        return f"{value:.1f}"
    return f"{value:.0f}"


def grid_for(n):
    if n <= 2:
        return 2, 1
    if n <= 4:
        return 2, 2
    return 3, 2


def render(values, stats, background=None, opacity=80):
    """values: {key: number or None}; stats: ordered list of keys (max 6).

    background: optional 320x240 PIL image behind the tiles.
    opacity: 0..100, how solid the tile boxes are (only matters with a background).
    """
    stats = stats[:6]
    base = background.convert("RGB") if background is not None else Image.new("RGB", (WIDTH, HEIGHT), BG)
    # Draw tile boxes on a transparent layer, then blend that layer over the base.
    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    alpha = 255 if background is None else int(255 * min(max(opacity, 0), 100) / 100)
    boxes = ImageDraw.Draw(layer)
    cols, rows = grid_for(len(stats))
    gap = 6
    tw = (WIDTH - gap * (cols + 1)) // cols
    th = (HEIGHT - gap * (rows + 1)) // rows
    value_size = 52 if cols == 2 else 40

    for i, key in enumerate(stats):
        label, unit, lo, hi = describe(key)
        x = gap + (i % cols) * (tw + gap)
        y = gap + (i // cols) * (th + gap)
        boxes.rounded_rectangle([x, y, x + tw, y + th], radius=10, fill=TILE_BG + (alpha,))

    img = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
    d = ImageDraw.Draw(img)
    for i, key in enumerate(stats):
        label, unit, lo, hi = describe(key)
        x = gap + (i % cols) * (tw + gap)
        y = gap + (i // cols) * (th + gap)
        # dark outline keeps text readable on bright backgrounds
        stroke = 0 if background is None else 2
        d.text((x + 10, y + 8), label, font=font(16), fill=LABEL, stroke_width=stroke, stroke_fill=BG)

        # big number, with the unit drawn smaller right after it
        v = values.get(key)
        text = fmt(v, unit)
        cx, cy = x + tw // 2, y + th // 2 + 4
        big, small = font(value_size), font(18)
        w_big = d.textlength(text, font=big)
        w_unit = d.textlength(unit, font=small) if v is not None else 0
        left = cx - (w_big + w_unit) / 2
        d.text((left, cy), text, font=big, fill=VALUE, anchor="lm", stroke_width=stroke, stroke_fill=BG)
        if v is not None:
            d.text((left + w_big + 2, cy - value_size * 0.18), unit, font=small, fill=LABEL, anchor="lm",
                   stroke_width=stroke, stroke_fill=BG)

        # bar along the bottom of the tile
        bx0, bx1, by = x + 10, x + tw - 10, y + th - 14
        d.rounded_rectangle([bx0, by, bx1, by + 6], radius=3, fill=BAR_BG)
        if v is not None:
            frac = (v - lo) / (hi - lo)
            fill_to = bx0 + int((bx1 - bx0) * min(max(frac, 0), 1))
            if fill_to > bx0 + 4:
                d.rounded_rectangle([bx0, by, fill_to, by + 6], radius=3, fill=bar_colour(frac))
    return img


def message(title, detail="", bg=BG):
    """A plain screen with a short message (e.g. "No pictures found")."""
    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    d = ImageDraw.Draw(img)
    d.text((WIDTH // 2, HEIGHT // 2 - 16), title, font=font(24), fill=VALUE, anchor="mm")
    if detail:
        d.text((WIDTH // 2, HEIGHT // 2 + 20), detail[:40], font=font(14), fill=LABEL, anchor="mm")
    return img
