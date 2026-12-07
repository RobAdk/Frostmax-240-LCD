"""Low-level driver for the Rosewill Frostmax / GAMDIAS ZeusCast B556 LCD.

Implements the protocol described in PROTOCOL.md. This module only talks to
the screen; it knows nothing about sensors or drawing.

SAFETY: every command packet goes through _send_cmd(), which refuses any
command byte not in ALLOWED_COMMANDS. In particular 0x80 (firmware update)
can never be sent from this code.
"""
import os
import random
import re
import time

import numpy as np
import serial
import serial.tools.list_ports

VID, PID = 0x1B80, 0xB556
WIDTH, HEIGHT = 320, 240
FRAME_BYTES = WIDTH * HEIGHT * 2          # RGB565 = 2 bytes per pixel -> 153600

# Command IDs (byte 0 of each 16-byte packet). See PROTOCOL.md section 4.
CMD_PROBE = 0x00
CMD_HANDSHAKE = 0x01
CMD_FRAME = 0x05
CMD_SET = 0x08
CMD_INFO = 0x10
ALLOWED_COMMANDS = {CMD_PROBE, CMD_HANDSHAKE, CMD_FRAME, CMD_SET, CMD_INFO}
FORBIDDEN_COMMANDS = {0x80}                # firmware update (OTA): never send

ROTATION_NORMAL = 2
ROTATION_180 = 0
UNCHANGED = 0xFF                           # "leave as is" for rotation/brightness


class LcdError(Exception):
    """Something went wrong talking to the screen (unplugged, no reply, ...)."""


def find_port():
    """Return the /dev/ttyACMx path of the screen, or None if it isn't plugged in."""
    for p in serial.tools.list_ports.comports():
        if p.vid == VID and p.pid == PID:
            return p.device
    return None


def usb_speed(port):
    """USB link speed of the screen in Mbit/s (480 = USB 2.0), or None if unknown.

    The screen normally runs at 480. After a bad power-up (seen on the first
    boot after a BIOS update) it can come up at 12 (USB 1.1): it then accepts
    frames but stays black until the PC is fully powered off.
    """
    tty = os.path.basename(port)
    try:
        iface = os.path.realpath(f"/sys/class/tty/{tty}/device")   # .../3-12.4:1.0
        with open(os.path.join(os.path.dirname(iface), "speed")) as f:
            return float(f.read().strip())
    except (OSError, ValueError):
        return None


def image_to_rgb565(img):
    """Convert a 320x240 Pillow image to the screen's big-endian RGB565 bytes."""
    if img.size != (WIDTH, HEIGHT):
        raise ValueError(f"image must be {WIDTH}x{HEIGHT}, got {img.size}")
    a = np.asarray(img.convert("RGB"), dtype=np.uint16)          # shape (240, 320, 3)
    v = ((a[..., 0] >> 3) << 11) | ((a[..., 1] >> 2) << 5) | (a[..., 2] >> 3)
    return v.astype(">u2").tobytes()                              # ">u2" = big-endian 16-bit


class Lcd:
    def __init__(self, port=None, verbose=False):
        self.port = port or find_port()
        if not self.port:
            raise LcdError("screen 1b80:b556 not found")
        self.verbose = verbose
        self.ser = None
        self.info = None                   # filled in by handshake()

    # ---------- connection ----------

    def open(self):
        """Open the serial port with the same settings as the Windows DLL."""
        s = serial.Serial()
        s.port = self.port
        s.baudrate = 1_000_000             # ignored by USB CDC, set to match Windows
        s.bytesize, s.parity, s.stopbits = 8, serial.PARITY_NONE, serial.STOPBITS_ONE
        s.xonxoff = s.rtscts = s.dsrdtr = False
        s.dtr = False                      # Windows app keeps DTR and RTS off;
        s.rts = False                      # setting them before open() applies on open
        s.timeout = 0.5
        s.write_timeout = 2
        s.exclusive = True                 # lock the port: a second program gets "busy"
        try:
            s.open()
        except (serial.SerialException, OSError) as e:
            if "lock" in str(e).lower() or "busy" in str(e).lower():
                raise LcdError(f"{self.port} is in use by another program "
                               "(is the frostmax-lcd service running?)") from e
            raise LcdError(f"cannot open {self.port}: {e}") from e
        s.reset_input_buffer()             # = PurgeComm on Windows
        s.reset_output_buffer()
        self.ser = s

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None

    def __enter__(self):
        self.open()
        self.handshake()
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- raw I/O ----------

    def _log(self, msg):
        if self.verbose:
            print(msg)

    def _send_cmd(self, packet):
        """Send one 16-byte command packet, after the safety check."""
        packet = bytes(packet)
        if len(packet) != 16:
            raise ValueError("command packets are exactly 16 bytes")
        cmd = packet[0]
        if cmd in FORBIDDEN_COMMANDS or cmd not in ALLOWED_COMMANDS:
            raise RuntimeError(f"refusing to send command byte 0x{cmd:02X} (not on the safe list)")
        self._log(f"  -> {packet.hex(' ')}")
        self._write(packet)

    def _write(self, data):
        try:
            self.ser.write(data)
            self.ser.flush()
        except (serial.SerialException, OSError) as e:
            raise LcdError(f"write failed: {e}") from e

    def _read(self, n, timeout):
        """Read exactly n bytes or return what arrived before the timeout."""
        try:
            self.ser.timeout = timeout
            data = self.ser.read(n)
        except (serial.SerialException, OSError) as e:
            raise LcdError(f"read failed: {e}") from e
        self._log(f"  <- {data.hex(' ') or '(nothing)'}")
        return data

    # ---------- protocol ----------

    @staticmethod
    def make_challenge():
        """Build the random 16-byte challenge packet (PROTOCOL.md section 5, step 3)."""
        b = [CMD_HANDSHAKE] + [random.randrange(256) for _ in range(15)]
        b[4] = ((b[2] + b[3]) & 0xFF) ^ b[1]
        b[8] = ((b[5] + b[6]) & 0xFF) ^ b[7]
        b[9] = ~b[10] & 0xFF
        b[11] = (-sum(b[1:11])) & 0xFF
        return bytes(b)

    def handshake(self):
        """Do the HWCX-TECH handshake and read device info. Returns the info dict."""
        self.ser.reset_input_buffer()
        self._log("handshake: VRFY0, VRFY1")
        self._send_cmd(b"\x01HWCX-TECH-VRFY0")
        self._send_cmd(b"\x01HWCX-TECH-VRFY1")

        self._log("handshake: challenge")
        self._send_cmd(self.make_challenge())
        reply = self._read(17, timeout=1.0)
        if len(reply) != 17 or not reply.startswith(b"HWCXTECH-"):
            raise LcdError(f"bad handshake reply: {reply!r}")
        # reply looks like b"HWCXTECH-320x240n": keep just "320x240"
        m = re.match(rb"(\d+)x(\d+)", reply[9:])
        res_text = m.group(0).decode() if m else reply[9:].decode("ascii", "replace")

        self._log("handshake: get info")
        self._send_cmd(bytes([CMD_INFO]) + bytes(15))
        info = self._read(32, timeout=1.0)
        if len(info) != 32:
            raise LcdError(f"short info reply ({len(info)} bytes)")
        v = info[6]
        self.info = {
            "reply": reply,
            "resolution": res_text,
            "fw_byte": v,
            "fw_version": f"{(v >> 4) + 1}.{v & 0x0F}",   # how the app seems to show it (guess)
            "rotation": info[12],
            "brightness": info[13],
            "raw_info": info,
        }
        return self.info

    def send_frame(self, frame):
        """Send one full frame of RGB565 bytes (PROTOCOL.md section 6).

        Returns the list of chunk sizes used (handy for debugging).
        """
        if len(frame) != FRAME_BYTES:
            raise ValueError(f"frame must be {FRAME_BYTES} bytes")
        offset, first = 0, 1
        chunks = []
        while offset < FRAME_BYTES:
            # Ask how much the screen can take right now ("credit"), retry up to 1 s.
            deadline = time.monotonic() + 1.0
            while True:
                self._send_cmd(bytes([CMD_FRAME, first]) + bytes(14))
                r = self._read(2, timeout=0.2)
                credit = int.from_bytes(r, "little") if len(r) == 2 else 0
                if credit >= 512:
                    break
                if time.monotonic() > deadline:
                    raise LcdError(f"screen gave no buffer space (last reply {r!r})")
            chunk = min((credit // 512) * 512, FRAME_BYTES - offset)
            self._write(frame[offset:offset + chunk])
            chunks.append(chunk)
            offset += chunk
            first = 0
        return chunks

    def set_params(self, rotation=UNCHANGED, brightness=UNCHANGED,
                   connect_timeout=0, sleep_timeout=0, save=False):
        """Command 0x08. 0xFF = leave rotation/brightness as is; 0 = leave timeouts as is.

        save=True writes the settings to the screen's flash; use it sparingly.
        """
        p = bytearray(16)
        p[0] = CMD_SET
        p[1] = rotation & 0xFF
        p[2] = brightness & 0xFF
        p[3] = connect_timeout & 0xFF
        p[4] = sleep_timeout & 0xFF
        p[15] = 0x53 if save else 0x00
        self._send_cmd(p)

    def probe(self):
        """Liveness check the DLL uses on USB events. Write-only."""
        self._send_cmd(b"\x00HWCX-TECH-VRFY3")
