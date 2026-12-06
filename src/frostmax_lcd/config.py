"""Config file handling, shared by the service (daemon.py) and the settings window.

File: ~/.config/frostmax-lcd/config.toml. Missing keys fall back to DEFAULTS,
so an empty or old-style file still works.
"""
import copy
import os
import tomllib

import tomli_w

from .sensors import describe

CONFIG_PATH = os.path.expanduser("~/.config/frostmax-lcd/config.toml")
CACHE_DIR = os.path.expanduser("~/.cache/frostmax-lcd")
PREVIEW_PATH = os.path.join(CACHE_DIR, "preview.png")    # written by the service
STATUS_PATH = os.path.join(CACHE_DIR, "status.json")     # written by the service

MODES = ["stats", "gallery", "clock", "note"]
FITS = ["fill", "fit"]
GALLERY_SOURCES = ["slideshow", "single"]
BACKGROUND_SOURCES = ["none", "file", "gallery"]

DEFAULTS = {
    "brightness": 100,            # 0..100
    "rotation": "normal",         # "normal" or "180"
    "modes": ["stats"],           # one or more of MODES; several = take turns
    "switch_seconds": 30,         # how long each mode shows when taking turns
    "video_fps": 20,              # frame rate for videos/GIFs (screen manages ~25)
    "stats": {
        "tiles": ["cpu_temp", "cpu_usage", "gpu_temp", "gpu_usage"],
        "interval": 2.0,          # seconds between sensor readings
        "background_source": "none",  # "none", "file" (below) or "gallery" (Gallery settings)
        "background": "",         # image, GIF or video file for "file"
        "tile_opacity": 80,       # 0..100 %, how solid the tiles are over a background
    },
    "gallery": {
        "source": "slideshow",    # "slideshow" = a folder, "single" = one file
        "file": "",               # the picture/GIF/video for "single"
        "folder": "~/Pictures",
        "seconds": 10,            # per photo / GIF (videos play to the end)
        "shuffle": False,
        "fit": "fill",            # "fill" = crop to fill the screen, "fit" = black bars
    },
    "clock": {
        "hour24": True,
        "show_seconds": False,
        "show_calendar": True,
        "background": "",
    },
    "note": {
        "text": "Hello from Linux!",
        "size": 40,
        "color": "#ffffff",
        "bg_color": "#101420",
        "background": "",
    },
}


def _merge(base, override):
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _migrate(raw):
    """Accept the first, flat config format (stats = [...], interval = 2.0)."""
    raw = dict(raw)
    if isinstance(raw.get("stats"), list):
        raw["stats"] = {"tiles": raw["stats"]}
    if "interval" in raw:
        raw.setdefault("stats", {})["interval"] = raw.pop("interval")
    # before background_source existed, a non-empty background meant "file"
    st = raw.get("stats")
    if isinstance(st, dict) and "background_source" not in st:
        raw["stats"] = dict(st, background_source="file" if st.get("background") else "none")
    return raw


def validate(cfg):
    """Return a list of problems (empty = OK)."""
    errs = []
    if not 0 <= cfg["brightness"] <= 100:
        errs.append("brightness must be 0-100")
    if cfg["rotation"] not in ("normal", "180"):
        errs.append('rotation must be "normal" or "180"')
    if not cfg["modes"] or any(m not in MODES for m in cfg["modes"]):
        errs.append(f"modes must be one or more of {MODES}")
    if not 1 <= len(cfg["stats"]["tiles"]) <= 6:
        errs.append("stats.tiles must have 1 to 6 entries")
    for t in cfg["stats"]["tiles"]:
        try:
            describe(t)
        except ValueError as e:
            errs.append(str(e))
    if cfg["stats"]["background_source"] not in BACKGROUND_SOURCES:
        errs.append('stats.background_source must be "none", "file" or "gallery"')
    if cfg["gallery"]["source"] not in GALLERY_SOURCES:
        errs.append('gallery.source must be "slideshow" or "single"')
    if cfg["gallery"]["fit"] not in FITS:
        errs.append('gallery.fit must be "fill" or "fit"')
    return errs


def load(path=CONFIG_PATH):
    raw = {}
    if os.path.exists(path):
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    cfg = _merge(DEFAULTS, _migrate(raw))
    errs = validate(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    return cfg


def save(cfg, path=CONFIG_PATH):
    """Write atomically (temp file + rename) so the service never reads half a file."""
    errs = validate(cfg)
    if errs:
        raise ValueError("; ".join(errs))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(b"# Frostmax 240 LCD settings. Edited by the settings window; hand edits are fine too.\n")
        tomli_w.dump(cfg, f)
    os.replace(tmp, path)


def expand(path):
    return os.path.expanduser(path) if path else ""
