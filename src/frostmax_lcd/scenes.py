"""The display modes: stats, gallery, clock+calendar, note.

Every scene has:
  frame(now) -> (PIL image 320x240, seconds until it should be redrawn)
  pause()    -> release videos etc. while another mode is showing
  resume()   -> pick up again
"""
import calendar
import datetime
import logging
import os
import random
import textwrap

from PIL import Image, ImageColor, ImageDraw

from .config import expand
from .lcd import WIDTH, HEIGHT
from .media import is_media, open_media
from .render import BG, LABEL, VALUE, font, message, render

log = logging.getLogger("scenes")
ACCENT = (255, 170, 40)


class Scene:
    """Base: handles an optional background picture/GIF/video."""

    def __init__(self, cfg, background=""):
        self.cfg = cfg
        self.bg_path = expand(background)
        self.bg = None
        self.bg_error = None

    def resume(self):
        if self.bg_path and self.bg is None:
            try:
                self.bg = open_media(self.bg_path, "fill", self.cfg["video_fps"], loop=True)
                self.bg_error = None
            except (OSError, ValueError) as e:
                self.bg_error = str(e)
                log.warning("background: %s", e)

    def pause(self):
        if self.bg:
            self.bg.close()
            self.bg = None

    def background(self, now):
        """(image or None, delay or None)."""
        if not self.bg:
            return None, None
        return self.bg.frame(now)


def _min_delay(*delays):
    ds = [d for d in delays if d is not None]
    return min(ds) if ds else None


class StatsScene(Scene):
    """Stat tiles over nothing, one file, or whatever the Gallery tab is set to."""

    def __init__(self, cfg, sensors):
        s = cfg["stats"]
        source = s["background_source"]
        super().__init__(cfg, s["background"] if source == "file" else "")
        self.gallery = GalleryScene(cfg) if source == "gallery" else None
        self.sensors, self.tiles = sensors, s["tiles"]
        self.values, self.next_read = {}, 0.0

    def resume(self):
        super().resume()
        if self.gallery:
            self.gallery.resume()

    def pause(self):
        super().pause()
        if self.gallery:
            self.gallery.pause()

    def background(self, now):
        if self.gallery:
            return self.gallery.frame(now)       # slideshow / single file from the Gallery tab
        return super().background(now)

    def frame(self, now):
        s = self.cfg["stats"]
        if now >= self.next_read:
            self.values = self.sensors.read(self.tiles)
            self.next_read = now + s["interval"]
        bg, bg_delay = self.background(now)
        img = render(self.values, self.tiles, bg, s["tile_opacity"])
        return img, _min_delay(bg_delay, self.next_read - now)


class ClockScene(Scene):
    def __init__(self, cfg):
        super().__init__(cfg, cfg["clock"]["background"])

    def frame(self, now):
        c = self.cfg["clock"]
        bg, bg_delay = self.background(now)
        img = bg.copy() if bg is not None else Image.new("RGB", (WIDTH, HEIGHT), BG)
        d = ImageDraw.Draw(img)
        st = 2 if bg is not None else 0                   # text outline over pictures
        t = datetime.datetime.now()

        fmt = ("%H:%M" if c["hour24"] else "%I:%M").replace("%M", "%M:%S" if c["show_seconds"] else "%M")
        time_text = t.strftime(fmt).lstrip("0") if not c["hour24"] else t.strftime(fmt)
        ampm = "" if c["hour24"] else t.strftime(" %p")
        date_text = f"{t:%A}, {t:%B} {t.day}"

        if c["show_calendar"]:
            size = 50 if c["show_seconds"] else 60
            d.text((WIDTH // 2, 44), time_text + ampm, font=font(size), fill=VALUE, anchor="mm", stroke_width=st, stroke_fill=BG)
            d.text((WIDTH // 2, 92), date_text, font=font(17), fill=ACCENT, anchor="mm", stroke_width=st, stroke_fill=BG)
            self._month(d, t, top=112, st=st)
        else:
            size = 66 if c["show_seconds"] else 84
            d.text((WIDTH // 2, 100), time_text, font=font(size), fill=VALUE, anchor="mm", stroke_width=st, stroke_fill=BG)
            d.text((WIDTH // 2, 168), (ampm.strip() + "  " if ampm else "") + date_text,
                   font=font(20), fill=ACCENT, anchor="mm", stroke_width=st, stroke_fill=BG)

        # redraw on the next second (or minute), sooner if the background moves
        tick = 1.0 if c["show_seconds"] else 60 - t.second
        return img, _min_delay(bg_delay, tick - t.microsecond / 1e6)

    @staticmethod
    def _month(d, t, top, st):
        """Small month grid, Monday first, today highlighted."""
        colw, rowh, left = 40, 17, 20
        for i, name in enumerate(["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]):
            d.text((left + i * colw + colw // 2, top + 8), name, font=font(12), fill=LABEL,
                   anchor="mm", stroke_width=st, stroke_fill=BG)
        for r, week in enumerate(calendar.Calendar(firstweekday=0).monthdayscalendar(t.year, t.month)):
            for i, day in enumerate(week):
                if not day:
                    continue
                cx, cy = left + i * colw + colw // 2, top + 8 + (r + 1) * rowh
                if day == t.day:
                    d.rounded_rectangle([cx - 13, cy - 8, cx + 13, cy + 8], radius=6, fill=ACCENT)
                    d.text((cx, cy), str(day), font=font(13), fill=BG, anchor="mm")
                else:
                    d.text((cx, cy), str(day), font=font(13), fill=VALUE, anchor="mm", stroke_width=st, stroke_fill=BG)


class NoteScene(Scene):
    def __init__(self, cfg):
        super().__init__(cfg, cfg["note"]["background"])

    def frame(self, now):
        n = self.cfg["note"]
        bg, bg_delay = self.background(now)
        try:
            colour = ImageColor.getrgb(n["color"])
            bg_colour = ImageColor.getrgb(n["bg_color"])
        except ValueError:
            colour, bg_colour = VALUE, BG
        img = bg.copy() if bg is not None else Image.new("RGB", (WIDTH, HEIGHT), bg_colour)
        d = ImageDraw.Draw(img)

        # wrap the text; shrink the font until it fits on screen
        size = int(n["size"])
        while True:
            f = font(size)
            avg = d.textlength("abcdefghijklmnopqrstuvwxyz", font=f) / 26
            width_chars = max(int((WIDTH - 20) / avg), 1)
            lines = []
            for para in n["text"].splitlines() or [""]:
                lines += textwrap.wrap(para, width_chars) or [""]
            text = "\n".join(lines)
            box = d.multiline_textbbox((0, 0), text, font=f, align="center")
            if (box[2] - box[0] <= WIDTH - 16 and box[3] - box[1] <= HEIGHT - 16) or size <= 10:
                break
            size -= 2
        d.multiline_text((WIDTH // 2, HEIGHT // 2), text, font=f, fill=colour, anchor="mm", align="center",
                         stroke_width=2 if bg is not None else 0, stroke_fill=(0, 0, 0))
        return img, bg_delay


class GalleryScene(Scene):
    """Either one picture/GIF/video (looping), or a slideshow of a folder:
    photos and GIFs for N seconds each, videos to the end."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.files, self.pos = [], -1
        self.item, self.item_start = None, 0.0

    def _scan(self):
        g = self.cfg["gallery"]
        folder = expand(g["folder"])
        try:
            names = sorted(n for n in os.listdir(folder) if is_media(n) and not n.startswith("."))
        except OSError as e:
            log.warning("gallery: %s", e)
            names = []
        self.files = [os.path.join(folder, n) for n in names]
        if g["shuffle"]:
            random.shuffle(self.files)

    def _next(self, now):
        """Open the next file that works; rescan the folder after the last one."""
        self._close_item()
        for _ in range(len(self.files) + 1):
            self.pos += 1
            if not 0 <= self.pos < len(self.files):
                self._scan()
                self.pos = 0
                if not self.files:
                    return
            path = self.files[self.pos]
            try:
                self.item = open_media(path, self.cfg["gallery"]["fit"], self.cfg["video_fps"], loop=False)
                self.item_start = now
                log.debug("gallery: %s", path)
                return
            except (OSError, ValueError) as e:
                log.warning("gallery: skipping %s: %s", path, e)

    def _close_item(self):
        if self.item:
            self.item.close()
            self.item = None

    def pause(self):
        self._close_item()

    def resume(self):
        pass                                              # next frame() opens a file

    def _single_frame(self, now):
        """Show one file; GIFs and videos loop forever."""
        g = self.cfg["gallery"]
        if not g["file"]:
            return message("No picture chosen", "Settings > Gallery"), 5.0
        if self.item is None:
            try:
                self.item = open_media(g["file"], g["fit"], self.cfg["video_fps"], loop=True)
            except (OSError, ValueError) as e:
                return message("Can't show file", str(e)), 5.0
        return self.item.frame(now)

    def frame(self, now):
        g = self.cfg["gallery"]
        if g["source"] == "single":
            return self._single_frame(now)
        if self.item is None:
            self.pos = max(self.pos - 1, -1)               # reopen the file we were on
            self._next(now)
        elif self.item.finished or (not hasattr(self.item, "proc") and now - self.item_start >= g["seconds"]):
            self._next(now)                                # photo/GIF time is up, or video ended
        if self.item is None:
            return message("No pictures found", expand(g["folder"])), 5.0
        img, delay = self.item.frame(now)
        if self.item.finished:                             # video just ended: move on right away
            return img, 0.0
        if not hasattr(self.item, "proc"):                 # photo/GIF: also wake when its time is up
            delay = _min_delay(delay, self.item_start + g["seconds"] - now)
        return img, delay


def make_scene(mode, cfg, sensors):
    return {"stats": lambda: StatsScene(cfg, sensors),
            "gallery": lambda: GalleryScene(cfg),
            "clock": lambda: ClockScene(cfg),
            "note": lambda: NoteScene(cfg)}[mode]()
