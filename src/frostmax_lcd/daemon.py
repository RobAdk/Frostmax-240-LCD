#!/usr/bin/env python3
"""Frostmax 240 LCD driver: drives the screen on the Rosewill Frostmax 240 cooler.

Run in a terminal:   frostmax-lcd -v      (Ctrl+C to stop)
Run as a service:    systemctl --user start frostmax-lcd (set up by install.sh)

Settings: ~/.config/frostmax-lcd/config.toml (or the settings window). Changes are
picked up within about a second; no restart needed.
"""
import argparse
import json
import logging
import os
import signal
import threading
import time

from . import config
from . import lcd
from .scenes import make_scene
from .sensors import Sensors

# Same values the Windows app sends after connecting / when the PC goes away.
CONNECT_TIMEOUT_RUNNING = 50
CONNECT_TIMEOUT_EXIT = 5
SLEEP_TIMEOUT = 5
KEEPALIVE = 2.0            # send a frame at least this often, even if nothing changed
PREVIEW_EVERY = 1.0        # seconds between preview.png updates for the settings window

log = logging.getLogger("frostmax-lcd")
stop = threading.Event()   # set by Ctrl+C / systemctl stop


# ---------- files shared with the settings window ----------

def write_atomic(path, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def write_status(**fields):
    fields["updated"] = time.time()
    write_atomic(config.STATUS_PATH, json.dumps(fields).encode())


def save_preview(img):
    tmp = config.PREVIEW_PATH + ".tmp"
    os.makedirs(config.CACHE_DIR, exist_ok=True)
    img.save(tmp, format="PNG")
    os.replace(tmp, config.PREVIEW_PATH)


# ---------- config ----------

class ConfigWatcher:
    """Reloads the config file when it changes on disk."""

    def __init__(self, path):
        self.path, self.mtime, self.next_check = path, None, 0.0
        self.cfg = self._load(initial=True)

    def _stamp(self):
        try:
            return os.stat(self.path).st_mtime_ns
        except FileNotFoundError:
            return None

    def _load(self, initial=False):
        self.mtime = self._stamp()
        try:
            cfg = config.load(self.path)
            log.info("config %s: %s", "loaded" if initial else "reloaded",
                     self.path if self.mtime else "(defaults, no file yet)")
            return cfg
        except Exception as e:                  # bad TOML or bad values
            log.error("config problem, %s: %s", "using defaults" if initial else "keeping previous settings", e)
            return config.load("/nonexistent") if initial else self.cfg

    def changed(self):
        """True if the file changed and was reloaded (checked at most once a second)."""
        now = time.monotonic()
        if now < self.next_check:
            return False
        self.next_check = now + 1.0
        if self._stamp() == self.mtime:
            return False
        old = self.cfg
        self.cfg = self._load()
        return self.cfg is not old


# ---------- screen settings ----------

def apply_settings(dev, cfg, force_timeouts=True):
    """Bring brightness/rotation in line with the config; save to flash only if changed."""
    want_rot = lcd.ROTATION_NORMAL if cfg["rotation"] == "normal" else lcd.ROTATION_180
    want_bri = int(cfg["brightness"])
    have = (dev.info["rotation"], dev.info["brightness"])
    if have != (want_rot, want_bri):
        log.info("screen settings: rotation %s->%s, brightness %s->%s (saved)", have[0], want_rot, have[1], want_bri)
        dev.set_params(rotation=want_rot, brightness=want_bri, save=True)
        dev.info["rotation"], dev.info["brightness"] = want_rot, want_bri
    if force_timeouts:
        dev.set_params(connect_timeout=CONNECT_TIMEOUT_RUNNING)
        dev.set_params(sleep_timeout=SLEEP_TIMEOUT)


# ---------- mode switching ----------

class Display:
    """Holds one scene per enabled mode and takes turns between them."""

    def __init__(self, cfg, sensors):
        self.cfg = cfg
        self.modes = list(dict.fromkeys(cfg["modes"]))      # drop duplicates, keep order
        self.scenes = {m: make_scene(m, cfg, sensors) for m in self.modes}
        self.index = 0
        self.switch_at = time.monotonic() + cfg["switch_seconds"]
        self.current.resume()

    @property
    def mode(self):
        return self.modes[self.index]

    @property
    def current(self):
        return self.scenes[self.mode]

    def frame(self, now):
        if len(self.modes) > 1 and now >= self.switch_at:
            self.current.pause()
            self.index = (self.index + 1) % len(self.modes)
            self.current.resume()
            self.switch_at = now + self.cfg["switch_seconds"]
            log.debug("mode: %s", self.mode)
        img, delay = self.current.frame(now)
        if len(self.modes) > 1:
            delay = min(delay if delay is not None else KEEPALIVE, self.switch_at - now)
        return img, delay

    def close(self):
        for s in self.scenes.values():
            s.pause()


# ---------- main loop ----------

def suspend_offset():
    """Grows by the time the PC spent suspended.

    CLOCK_BOOTTIME keeps counting during suspend, CLOCK_MONOTONIC doesn't,
    so their difference jumps after a sleep/resume.
    """
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()


def run_session(dev, watcher, sensors):
    """Send frames until the device fails, the PC suspends, or we're asked to stop."""
    display = Display(watcher.cfg, sensors)
    offset = suspend_offset()
    next_preview = 0.0
    try:
        while not stop.is_set():
            if watcher.changed():
                display.close()
                apply_settings(dev, watcher.cfg, force_timeouts=False)
                display = Display(watcher.cfg, sensors)

            now = time.monotonic()
            img, delay = display.frame(now)
            dev.send_frame(lcd.image_to_rgb565(img))

            if now >= next_preview:
                save_preview(img)
                write_status(state="connected", port=dev.port, mode=display.mode,
                             fw=dev.info["fw_byte"], resolution=dev.info["resolution"])
                next_preview = now + PREVIEW_EVERY

            # sleep until the picture changes (at least every KEEPALIVE s); wakes early on stop
            delay = KEEPALIVE if delay is None else delay
            stop.wait(min(max(delay - (time.monotonic() - now), 0.0), KEEPALIVE, 1.0))

            later = suspend_offset()
            if later - offset > 2:
                log.info("system was suspended for ~%.0f s, reconnecting", later - offset)
                return
            offset = later
    finally:
        display.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--config", default=config.CONFIG_PATH)
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")

    # Ctrl+C (SIGINT) and `systemctl stop` (SIGTERM) both end the loop cleanly.
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    watcher = ConfigWatcher(args.config)
    sensors = Sensors()
    waiting_logged = False

    while not stop.is_set():
        watcher.changed()
        port = lcd.find_port()
        if not port:
            if not waiting_logged:
                log.info("screen not found, waiting for it to appear...")
                write_status(state="waiting", message="screen not found")
                waiting_logged = True
            stop.wait(3)
            continue
        waiting_logged = False

        dev = lcd.Lcd(port)
        try:
            dev.open()
            info = dev.handshake()
            log.info("connected on %s (%s, fw byte 0x%02X)", port, info["resolution"], info["fw_byte"])
            speed = lcd.usb_speed(port)
            if speed is not None and speed < 480:
                log.warning("screen is running at USB %g Mbit/s instead of 480; it may stay "
                            "black. Shut down and power the PC off fully, then start it again "
                            "(a normal reboot is not enough)", speed)
            apply_settings(dev, watcher.cfg)
            run_session(dev, watcher, sensors)
            if stop.is_set():
                # like the Windows app at logoff: let the screen notice quickly that we're gone
                dev.set_params(connect_timeout=CONNECT_TIMEOUT_EXIT)
        except lcd.LcdError as e:
            log.warning("lost the screen: %s; retrying", e)
            write_status(state="error", message=str(e))
            stop.wait(2)
        finally:
            dev.close()
    write_status(state="stopped")
    log.info("stopped")


if __name__ == "__main__":
    main()
