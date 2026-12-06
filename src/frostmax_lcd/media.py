"""Pictures, GIFs and videos, turned into 320x240 frames for the screen.

open_media(path) returns an object with:
  frame(now)  -> (PIL image, seconds until the picture changes, or None if it never does)
  finished    -> True once a video that doesn't loop has reached its end
  close()     -> stop ffmpeg / free memory
"""
import logging
import os
import subprocess
import time

from PIL import Image, ImageOps, ImageSequence

from .lcd import WIDTH, HEIGHT

log = logging.getLogger("media")

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
ANIM_EXT = {".gif"}                       # animated webp is detected by frame count
VIDEO_EXT = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".wmv", ".flv"}
MEDIA_EXT = IMAGE_EXT | ANIM_EXT | VIDEO_EXT
MAX_ANIM_FRAMES = 400                     # ~90 MB at most for one GIF in memory


def is_media(path):
    return os.path.splitext(path)[1].lower() in MEDIA_EXT


def fit_image(img, fit="fill"):
    """Scale to 320x240: 'fill' crops the overflow, 'fit' adds black bars."""
    img = ImageOps.exif_transpose(img).convert("RGB")     # respect phone photo rotation
    if fit == "fill":
        return ImageOps.fit(img, (WIDTH, HEIGHT), Image.Resampling.LANCZOS)
    return ImageOps.pad(img, (WIDTH, HEIGHT), Image.Resampling.LANCZOS, color=(0, 0, 0))


class StillMedia:
    finished = False

    def __init__(self, path, fit):
        with Image.open(path) as im:
            self.img = fit_image(im, fit)

    def frame(self, now):
        return self.img, None

    def close(self):
        pass


class AnimatedMedia:
    """GIF / animated WebP: all frames decoded up front, played by their own timing."""
    finished = False

    def __init__(self, path, fit):
        self.frames, self.durations = [], []
        with Image.open(path) as im:
            for i, fr in enumerate(ImageSequence.Iterator(im)):
                if i >= MAX_ANIM_FRAMES:
                    break
                self.frames.append(fit_image(fr.convert("RGBA"), fit))
                self.durations.append(max(fr.info.get("duration", 100), 20) / 1000)
        self.total = sum(self.durations)
        self.start = time.monotonic()

    def frame(self, now):
        t = (now - self.start) % self.total               # loop forever
        for img, d in zip(self.frames, self.durations):
            if t < d:
                return img, d - t
            t -= d
        return self.frames[-1], self.durations[-1]

    def close(self):
        self.frames = []


class VideoMedia:
    """Any video ffmpeg can read, decoded to raw 320x240 RGB frames through a pipe."""

    def __init__(self, path, fit, fps, loop):
        self.fps, self.finished = fps, False
        if fit == "fill":
            vf = f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT}"
        else:
            vf = (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
                  f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2")
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error"]
        if loop:
            cmd += ["-stream_loop", "-1"]                   # repeat forever
        cmd += ["-i", path, "-an", "-vf", f"{vf},fps={fps}",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.size = WIDTH * HEIGHT * 3
        self.start = time.monotonic()
        self.index = -1                                     # number of the frame we hold
        self.img = Image.new("RGB", (WIDTH, HEIGHT))

    def _read(self):
        data = self.proc.stdout.read(self.size)
        if len(data) < self.size:                           # end of video (or ffmpeg error)
            self.finished = True
            return False
        self.img = Image.frombytes("RGB", (WIDTH, HEIGHT), data)
        self.index += 1
        return True

    def frame(self, now):
        # Which frame should be on screen now? Skip any we're late for.
        target = int((now - self.start) * self.fps)
        while not self.finished and self.index < target:
            self._read()
        next_change = self.start + (self.index + 1) / self.fps - now
        return self.img, max(next_change, 0.0)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.stdout.close()
        self.proc.wait()


def open_media(path, fit="fill", fps=20, loop=True):
    """Open a picture/GIF/video file. Raises OSError/ValueError if it can't be used."""
    path = os.path.expanduser(path)
    ext = os.path.splitext(path)[1].lower()
    if not os.path.isfile(path):
        raise OSError(f"file not found: {path}")
    if ext in VIDEO_EXT:
        return VideoMedia(path, fit, fps, loop)
    if ext in ANIM_EXT or ext == ".webp":
        with Image.open(path) as im:
            animated = getattr(im, "n_frames", 1) > 1
        if animated:
            return AnimatedMedia(path, fit)
    if ext in IMAGE_EXT or ext in ANIM_EXT:
        return StillMedia(path, fit)
    raise ValueError(f"not a picture or video: {path}")
