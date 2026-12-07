# Frostmax 240 LCD for Linux

Use the 2.4" screen on the **Rosewill Frostmax 240 LCD** AIO cooler on Linux.
The official RW.exe app only runs on Windows; this replaces it.

- **Stats**: CPU and GPU temperature and load, CPU clock, RAM and VRAM use, in 1–6 tiles
- **Backgrounds**: a picture, GIF, video or slideshow behind the stats
- **Gallery**: one picture/GIF/video, or a slideshow of a folder
- **Clock & calendar** and **Note** (your own text)
- Several modes can take turns
- **Settings window** with a live preview of the screen
- Starts at login, and recovers by itself after sleep or unplugging

> Not affiliated with or endorsed by Rosewill or GAMDIAS. The screen protocol
> was worked out independently for interoperability; see [PROTOCOL.md](PROTOCOL.md).
> Use at your own risk.

## Supported hardware

| | |
|---|---|
| Cooler | Rosewill Frostmax 240 LCD. The screen shows up as USB `1b80:b556` ("HWCX USB Btldr"). Check with `lsusb \| grep 1b80`. |
| CPU temperature | Intel (`coretemp`), AMD Ryzen (`k10temp` / `zenpower`) |
| GPU stats | NVIDIA (proprietary driver), AMD (`amdgpu`) |
| Linux | any desktop distribution with systemd and Python 3.11 or newer |

Tested on CachyOS (Arch) with KDE Plasma, an Intel Core Ultra 7 and an NVIDIA
RTX 3070. AMD CPU/GPU support and other distributions are written to work but
haven't been tested yet. Reports are welcome.

Other GAMDIAS "ZeusCast" screens may use the same protocol under a different
USB ID, but only `1b80:b556` is enabled.

## Install

**1. Install the requirements** for your distribution:

| Distribution | Command |
|---|---|
| Arch, CachyOS, Manjaro, EndeavourOS | `sudo pacman -S --needed python ffmpeg` |
| Debian 12+, Ubuntu 24.04+, Mint 22+ | `sudo apt install python3 python3-venv ffmpeg` |
| Fedora | `sudo dnf install python3 ffmpeg-free`. For H.264 (most .mp4) videos you need the full `ffmpeg` from RPM Fusion. |
| openSUSE Tumbleweed | `sudo zypper install python3 ffmpeg` |

Ubuntu 22.04 and Debian 11 ship Python 3.10, which is too old.

**2. Download this project and run the installer** as your normal user (not with sudo):

```sh
git clone https://github.com/RobAdk/Frostmax-240-LCD.git frostmax-lcd
cd frostmax-lcd
./install.sh
```

The installer:
- puts the app in `~/.local/share/frostmax-lcd`
- adds **Frostmax 240 LCD** to your application menu
- starts a background service, which also starts at every login
- asks for your sudo password once, to install a small udev rule (a system
  rule for when a device is plugged in). The rule lets you use the screen
  without joining a group, and stops ModemManager from probing it as a modem.
  Use `./install.sh --no-udev` to skip it; then add yourself to the group that
  owns `/dev/ttyACM0` (`dialout` on most distributions, `uucp` on Arch) and log
  out and back in.

Within a few seconds the cooler should show your CPU and GPU stats.

**Updating:** download the new version and run `./install.sh` again. Your
settings are kept.

## Using it

Open **Frostmax 240 LCD** from the application menu (or run `frostmax-lcd-settings`):

- **General**: which screens to show (tick several to take turns, drag to set
  the order), brightness, rotation, video frame rate
- **Stats**: up to 6 tiles, update rate, background (none, a file, or the gallery)
- **Gallery**: a single picture/GIF/video, or a slideshow of a folder
- **Clock**: 12/24-hour, seconds, month calendar, background
- **Note**: your text, size, colours, background

Press **Apply**, and the screen changes within about a second. The preview on
the left shows what the screen is showing. Closing the window doesn't stop the
screen: a background service does the work.

Settings are stored in `~/.config/frostmax-lcd/config.toml`. You can also edit
that file by hand; every option is explained in
[packaging/config.example.toml](packaging/config.example.toml).

### Commands

| What | Command |
|---|---|
| Settings window | `frostmax-lcd-settings` |
| Is the service running? | `systemctl --user status frostmax-lcd` |
| Live log | `journalctl --user -u frostmax-lcd -f` |
| Restart / stop / start | `systemctl --user restart frostmax-lcd` (or `stop`, `start`) |
| Don't start at login | `systemctl --user disable frostmax-lcd` |
| Connection test | `systemctl --user stop frostmax-lcd && frostmax-lcd-test` |

## Troubleshooting

- **Nothing on the screen**: run `systemctl --user status frostmax-lcd` and
  `journalctl --user -u frostmax-lcd -n 30`.
- **Screen stays black, log says "running at USB 12 Mbit/s"**: the screen
  powered up badly (seen after a BIOS update) and fell back to USB 1.1. Shut
  down, switch the PC off at the power supply for a few seconds, and start it
  again. A normal reboot doesn't cut USB power, so it won't help.
- **"screen not found"**: `lsusb | grep 1b80` should list `1b80:b556`. If not,
  check the cooler's USB cable to the motherboard's USB 2.0 header.
- **"Permission denied" on /dev/ttyACM0**: the udev rule isn't installed (run
  `./install.sh` again), or with `--no-udev` you're not in the right group
  (see Install).
- **"in use by another program"**: only one program can drive the screen at a
  time. Stop the service before running `frostmax-lcd-test`.
- **The Rosewill logo appears, then black**: normal for a second or two after
  connecting.
- **GPU tiles show `--`**: NVIDIA needs the proprietary driver (`nvidia-smi`
  should work). Intel GPUs aren't supported.
- **A video doesn't play**: test it with `ffplay yourfile.mp4`. If ffmpeg can't
  play it, neither can this app. On Fedora, see the RPM Fusion note above.
- **Text looks plain/pixelated**: no bold sans font found. Install `noto-fonts`
  or `fonts-dejavu`.

### Fan and pump speed

Fan speeds come from the motherboard's fan-controller chip. Many boards need an
extra kernel driver for it (e.g. `it87` or `nct6775`) before Linux shows the
speeds. Once `ls /sys/class/hwmon/hwmon*/fan*_input` lists fans, they appear as
tile choices in the settings window.

## Uninstall

```sh
./uninstall.sh            # keeps your settings
./uninstall.sh --purge    # also deletes ~/.config/frostmax-lcd
```

## How it works

The screen is a simple framebuffer: the app draws every frame (320×240 pixels,
RGB565) and sends it over a USB serial port. The screen has no idea what a
"temperature" is. The full protocol is in [PROTOCOL.md](PROTOCOL.md).

| File | What it does |
|---|---|
| `src/frostmax_lcd/lcd.py` | Screen protocol: find the port, handshake, send frames, settings |
| `src/frostmax_lcd/daemon.py` | The background service: modes, config reload, reconnects, sleep/resume |
| `src/frostmax_lcd/scenes.py` | Display modes: stats, gallery, clock, note |
| `src/frostmax_lcd/media.py` | Pictures, GIFs and videos (via ffmpeg) → frames |
| `src/frostmax_lcd/render.py` | Draws the stat tiles |
| `src/frostmax_lcd/sensors.py` | Reads CPU/GPU/RAM stats |
| `src/frostmax_lcd/config.py` | Settings file: defaults, checks, saving |
| `src/frostmax_lcd/settings.py` | The settings window (Qt / PySide6) |
| `packaging/` | udev rule, systemd unit, menu entry, example config |

**Safety:** the screen's firmware updater is started by command byte `0x80`.
The code only ever sends the five command bytes needed for normal operation
(`00 01 05 08 10`) and refuses anything else, so it can't start a firmware
update by accident.

### Development

```sh
python3 -m venv .venv
.venv/bin/pip install -e .              # editable install: code changes apply on restart
systemctl --user stop frostmax-lcd      # free the screen
.venv/bin/frostmax-lcd -v               # run in the terminal with debug output
```

## License

MIT, see [LICENSE](LICENSE).
