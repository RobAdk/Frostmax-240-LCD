#!/usr/bin/env python3
"""First contact test: handshake + one fixed frame.

Sends only: VRFY0, VRFY1, challenge, get-info, and one frame.
No settings commands, nothing saved to flash.

Run:  frostmax-lcd-test    (stop the service first: systemctl --user stop frostmax-lcd)
"""
from PIL import Image, ImageDraw

from . import lcd
from .render import font


def make_test_image(text="42"):
    img = Image.new("RGB", (lcd.WIDTH, lcd.HEIGHT), (0, 40, 120))   # dark blue
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, lcd.WIDTH - 1, lcd.HEIGHT - 1], outline=(255, 255, 255), width=3)
    d.text((lcd.WIDTH // 2, lcd.HEIGHT // 2 - 10), text, font=font(120),
           fill=(255, 255, 255), anchor="mm")
    d.text((lcd.WIDTH // 2, lcd.HEIGHT - 30), "frostmax-lcd test",
           font=font(18), fill=(255, 200, 0), anchor="mm")
    return img


def main():
    port = lcd.find_port()
    print(f"screen found at: {port}")
    if not port:
        print("No 1b80:b556 device. Is the cooler's USB cable connected? Check with: lsusb | grep 1b80")
        return 1

    try:
        return _talk(port)
    except lcd.LcdError as e:
        print(f"\nFAILED: {e}")
        return 1


def _talk(port):
    with lcd.Lcd(port, verbose=True) as dev:     # opens + handshakes
        i = dev.info
        print("\nhandshake OK")
        print(f"  reply:       {i['reply']!r}")
        print(f"  resolution:  {i['resolution']}")
        print(f"  firmware:    byte 0x{i['fw_byte']:02X} (~v{i['fw_version']})")
        print(f"  rotation:    {i['rotation']}  (2 = normal, 0 = 180°)")
        print(f"  brightness:  {i['brightness']}")
        print(f"  raw info:    {i['raw_info'].hex(' ')}")

        print("\nsending one test frame...")
        dev.verbose = False                       # don't print 300 chunk requests
        dev.send_frame(lcd.image_to_rgb565(make_test_image()))
        print("frame sent. The screen should show a blue background with '42'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
