#!/usr/bin/env python3
"""Developer test (needs: pip install -e .; stop the service first): keep sending frames, like the Windows app does.

Timeline (about 95 s):
  0-3 s    handshake, then wait 3 s so the boot logo can finish
  phase A  30 s: BLUE frames "A 1..30", one per second, frames only
  phase B  send the same timeout settings as the Windows app
           (connect timeout 50, sleep timeout 5, NOT saved to flash),
           then 30 s of GREEN frames "B 1..30"
  phase C  30 s: stop sending but keep the port open, to see whether the
           last frame stays or the screen times out

Sends only: handshake, get-info, frame commands, and two 0x08 settings
packets without the save flag.
"""
import time

from PIL import Image, ImageDraw

from frostmax_lcd import lcd
from frostmax_lcd.render import font

BIG = font(110)
SMALL = font(20)
T0 = time.monotonic()


def log(msg):
    print(f"[{time.monotonic() - T0:5.1f}s] {msg}", flush=True)


def frame(label, color):
    img = Image.new("RGB", (lcd.WIDTH, lcd.HEIGHT), color)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, lcd.WIDTH - 1, lcd.HEIGHT - 1], outline=(255, 255, 255), width=3)
    d.text((10, 8), "TOP-LEFT", font=SMALL, fill=(255, 220, 0))   # shows orientation
    d.text((lcd.WIDTH // 2, lcd.HEIGHT // 2 + 5), label, font=BIG, fill=(255, 255, 255), anchor="mm")
    return lcd.image_to_rgb565(img)


def stream(dev, phase, color, seconds):
    for n in range(1, seconds + 1):
        t = time.monotonic()
        chunks = dev.send_frame(frame(f"{phase} {n}", color))
        if n == 1:
            log(f"phase {phase}: first frame used {len(chunks)} chunks {chunks[:6]}{'...' if len(chunks) > 6 else ''}, "
                f"took {1000 * (time.monotonic() - t):.0f} ms")
        time.sleep(max(0.0, 1.0 - (time.monotonic() - t)))
    log(f"phase {phase}: sent {seconds} frames")


def main():
    with lcd.Lcd() as dev:
        log(f"handshake OK on {dev.port}: {dev.info['reply']!r}")
        time.sleep(3)

        stream(dev, "A", (0, 40, 140), 30)

        log("phase B: sending connect timeout 50, sleep timeout 5 (not saved)")
        dev.verbose = True
        dev.set_params(connect_timeout=50)
        dev.set_params(sleep_timeout=5)
        dev.verbose = False
        stream(dev, "B", (0, 110, 40), 30)

        log("phase C: no more frames for 30 s, port stays open")
        time.sleep(30)
    log("port closed, done")


if __name__ == "__main__":
    main()
