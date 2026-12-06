# Rosewill Frostmax 240 LCD / GAMDIAS ZeusCast B556: screen protocol

How the Windows app (RW.exe + LcdComm.dll) talks to the 2.4" pump-head screen.
Worked out from decompiled C# (`decompiled/RW/`) and static disassembly of the
native `LcdComm.dll` (`tools/disasm.py`). Addresses like `0x180001e20` point into
LcdComm.dll so each claim can be checked again.

Status: read from code, **handshake and frame sending confirmed on the real device
(2026-12-06)**. Items marked ❓ are still open.

---

## 1. Big picture

- The screen is a **dumb framebuffer**. The PC draws the whole screen (background,
  text, gauges, sensor numbers) as a 320×240 image and sends the raw pixels.
  There is **no "show CPU temp = 55" command**. Sensor values are just pixels in
  the image.
- RW.exe (C#) does the drawing and sensor reading. LcdComm.dll (native C/C++)
  owns the serial port and the wire protocol.
- Device entry in RW.exe (`GACommonFunction/DeviceRegistry.cs`, key `"B556"`):
  `Pname="Rosewill LCD"`, `LCDWidth=320`, `LCDHeight=240`, `DefaultFps=30`,
  `Protocol=COM_SDK`, page `AuraKKLCDMain`.

## 2. Device identification

| Item | Value |
|---|---|
| USB VID:PID | `1b80:b556` |
| USB strings | manufacturer `HWCX`, product `USB Btldr` (udev serial `HWCX_USB_Btldr`) |
| Linux driver | `cdc_acm` → `/dev/ttyACMn` |
| How RW.exe finds it | `SetUsbID([0x1B80B556])` (decimal 461419862), then LcdComm uses `SetupDi*` + registry `PortName` to find the COM port |

The product name says "Btldr", but this is the device's **normal running mode**
(handshake and frames work in it). Firmware flashing is entered only by an
explicit command (see §8).

Not related: `04b4:f02f` (Cypress) is the "Game Keyboard" (USB HID).

## 3. Serial settings (`0x180002ad4`, the open routine)

| Setting | Value |
|---|---|
| Baud | 1,000,000 (set at `0x180001e6b`; USB CDC ignores it, but we set it anyway) |
| Format | 8 data bits, no parity, 1 stop bit (8N1) |
| DTR | **off** (`fDtrControl = DTR_CONTROL_DISABLE`) |
| RTS | **off** (`fRtsControl = RTS_CONTROL_DISABLE`) |
| Flow control | none: no CTS/DSR, no XON/XOFF |
| Buffers | `SetupComm(1024, 1024)`, `PurgeComm(all)` after open |
| Timeouts | set per call (see below) |

Close (`0x180001dc0`) just closes the handle. **No goodbye packet.**

## 4. Packet basics

- **Every command is exactly 16 bytes.** Byte 0 is the command ID.
- There is no checksum, length field or framing byte on ordinary commands.
- Multi-byte numbers in replies are **little-endian**.
- Pixel data is sent as raw bytes **between** command packets (see §6).

### Command IDs seen

| Byte 0 | Name | Direction / reply | Safe? |
|---|---|---|---|
| `0x00` | liveness probe `00 "HWCX-TECH-VRFY3"` | write only, no reply | ✅ |
| `0x01` | handshake (VRFY0, VRFY1, challenge) | challenge → 17-byte reply | ✅ |
| `0x05` | frame-chunk request | → 2-byte credit | ✅ |
| `0x08` | set parameters (rotation/brightness/timeouts/save) | write only, no reply | ✅ (careful with save, §7) |
| `0x10` | get device info | → 32-byte reply | ✅ |
| **`0x80`** | **START FIRMWARE UPDATE (OTA)** | → `'A'`, then flashing | ⛔ **NEVER SEND** |

The Linux driver will **only** send packets whose byte 0 is in
`{0x00, 0x01, 0x05, 0x08, 0x10}` and will refuse anything else.

## 5. Handshake (`0x180001e20`)

Run once right after opening the port. Timeouts are 100 ms each.

1. **Send** `01 48 57 43 58 2D 54 45 43 48 2D 56 52 46 59 30`
   = `0x01` + ASCII `HWCX-TECH-VRFY0` (16 bytes)
2. **Send** `0x01` + ASCII `HWCX-TECH-VRFY1`
3. **Send a challenge**: byte 0 = `0x01`, bytes 1..15 random (`rand() & 0xFF`), then
   overwrite these bytes, in this order:
   - `b[4]  = ((b[2] + b[3]) & 0xFF) ^ b[1]`
   - `b[8]  = ((b[5] + b[6]) & 0xFF) ^ b[7]`
   - `b[9]  = ~b[10] & 0xFF`
   - `b[11] = (-(b[1] + b[2] + … + b[10])) & 0xFF`   (sum taken *after* the three lines above)
   - `b[12..15]` stay random
4. **Read 17 bytes.** They must start with ASCII `HWCXTECH-` (9 bytes). Bytes 9..16
   are the resolution as text, e.g. `320x240` (the DLL logs `verify %u x %u`).
   If the prefix is wrong, it's "unknown device" and the port is closed.
   The host does **not** check the reply against the challenge. The device
   presumably checks the challenge and won't answer if it's wrong.
5. **Send** `10 00 00 … 00` (get info).
6. **Read 32 bytes** (`info`):
   | Offset | Meaning |
   |---|---|
   | 0..5 | ASCII model code, observed `XK008\0` |
   | 6 | firmware version byte `v` (app shows major `(v>>4)+1`, raw `v`) |
   | 12 | current rotation (see §7) |
   | 13 | current brightness 0..100 |
   | 16..31 | unique ID: the DLL computes CRC-32 (poly `0x04C11DB7`, MSB-first, init 0, no final XOR) and clears the low 2 bits → "UUID" |

The device is now "connected".

## 6. Sending a frame (`PlayOneRGBFrame`, `0x1800014d0`)

### Pixel format
- **320 × 240, RGB565, big-endian** (high byte first), row-major, top-left first.
  `pixel = (R>>3)<<11 | (G>>2)<<5 | (B>>3)` → bytes `[pixel>>8, pixel&0xFF]`
  (from C# `HIDB54E_B550.ConvertToRGB565`).
- Frame size = 320·240·2 = **153,600 bytes**. The DLL refuses sizes that aren't a
  multiple of 512 (153,600 = 300 × 512).

### Credit-based chunking
```
offset = 0
first  = 1
while offset < 153600:
    loop (give up after 1 s total):
        send   [0x05, first, 0 × 14]           # 16 bytes, 2 s write timeout
        read   2 bytes, 200 ms timeout          # credit = uint16 little-endian
        if got 2 bytes and credit >= 512: break
    chunk = min(largest multiple of 512 <= credit, 153600 - offset)
    write  frame[offset : offset+chunk]         # raw pixels, 5 s timeout
    offset += chunk
    first   = 0
```
`first = 1` marks the start of a new frame. Any write or read failure closes
the port and starts a reconnect.

## 7. Settings command `0x08` (`SetDeviceDirect` and wrappers)

16 bytes, write-only, 2 s timeout, no reply:

| Byte | Meaning | "leave unchanged" value |
|---|---|---|
| 0 | `0x08` | – |
| 1 | rotation | `0xFF` |
| 2 | brightness 0..100 | `0xFF` |
| 3 | connect timeout | `0x00` ❓ |
| 4 | sleep timeout | `0x00` ❓ |
| 5..14 | `0x00` | – |
| 15 | `0x53` (`'S'`) = **save to flash**, else `0x00` | – |

What each exported function sends:

| Function | Bytes 0..4, 15 |
|---|---|
| `SetDeviceDegree(d)` | `08 d FF 00 00 … 00` |
| `SetDeviceBrightness(b)` | `08 FF b 00 00 … 00` |
| `SetDeviceConnectTimeout(t)` | `08 FF FF t 00 … 00` |
| `SetDeviceSleepTimeout(t)` | `08 FF FF 00 t … 00` |
| `SetDeviceSaveParam()` | `08 FF FF 00 00 … 53` |
| `SetDeviceParam(d, b, save)` | `08 d b 00 00 … (save ? 53 : 00)` |

Rotation values used by the app: **`2` = normal, `0` = 180°**. Values 1 and 3 are
never used ❓ (maybe 90°/270°, but the image is 320×240, not square).

How RW.exe uses these:
- Every brightness or rotation change goes through `SetDeviceParam(…, save=1)`.
  That means **every slider move writes to the screen's flash**.
- Brightness slider 0..100, default 100.

## 8. Firmware update: never send (`StartOTA`, `0x18000187c`)

For reference only, so the driver can block it:
- Command `0x80` + 15 zero bytes → device answers `'A'` (`0x41`) and enters flash mode.
- Then 264-byte (`0x108`) firmware blocks, each acked with `0x01`, then a closing `0x80` packet.
- The image is checked with CRC-32 (`0x04C11DB7`), magic `0x88888888`.

RW.exe's C# wrapper for this device has `SendFirmwareByFile` as an empty stub,
so the Windows app never calls this for the B556. Our driver will never send
`0x80` and will block any unknown command byte.

## 9. Session flow in RW.exe (`AuraKKLCDMain.xaml.cs`)

On connect (`~line 940`):
1. `UsbDeviceEvent()`: find COM ports, open new ones, run the §5 handshake
2. `GetDevices()`: read the resolution/UUID list
3. `GetDeviceParam(0)`: rotation + brightness (cached from info bytes 12/13)
4. `SetDeviceConnectTimeout(50)` → `08 FF FF 32 00 …`
5. `SetDeviceSleepTimeout(5)` → `08 FF FF 00 05 …`

While running:
- Default theme `DataStreamLiteTheme2`: sensors are read and a new frame is
  drawn **every 2 seconds** (`osdTimer.Interval = 2 s`).
- Video, GIF or screen-capture backgrounds: frames as fast as possible, up to 30 fps.
- The app sends a new frame only when its queue is empty (`GetQueueCount() < 1`).

On suspend or logoff (`~line 2100`): `SetDeviceConnectTimeout(5)` → `08 FF FF 05 00 …`,
then stops sending. Presumably the screen notices sooner that the host is gone.

Rescan on USB events (`0x1800022dc`): for ports already open it writes the probe
`00 "HWCX-TECH-VRFY3"` (100 ms). If the write fails, it closes and reopens.

## 10. Open questions ❓

1. **Timeout units and behaviour.** Observed 2026-12-06: with connect timeout 50, the
   screen turns off about 30 s after the PC suspends (frames stop), and it keeps the
   last frame for at least 30 s while the port stays open. Exact units still unknown.
   Original note: Connect timeout 50 and sleep timeout 5: seconds?
   minutes? What does the screen show when they expire (its own fallback, or
   blank)? Can be found by testing.
2. **Does `0x00` in bytes 3/4 mean "unchanged" or "disabled"?** RW.exe sends
   brightness/rotation packets with bytes 3/4 = 0 *after* setting the timeouts
   and still works, so "unchanged" is the likely answer.
3. **Flash wear.** RW.exe saves (`0x53`) on every brightness or rotation change. The
   driver could send with save=0 at runtime and save only when the config value
   actually changes.
4. ~~17th reply byte~~: observed reply is `HWCXTECH-320x240n` (trailing `n`).
   Observed info: `58 4b 30 30 38 00 05 19 00 c9 2a 2f 02 64 34 0c cd ab ae 7c 48 bc c3 e4 ff ff ff ff 00 00 00 00`
   (model `XK008`, fw byte `0x05`, rotation 2, brightness 100).

## 11. Linux mapping

| Windows | Linux / pyserial |
|---|---|
| SetupDi + registry PortName | `serial.tools.list_ports` → match `vid=0x1B80, pid=0xB556` |
| `CreateFileA("\\\\.\\COMn")` | `serial.Serial()` with `dtr=False, rts=False` set *before* `open()` |
| DCB 8N1, 1 Mbaud | `baudrate=1_000_000, bytesize=8, parity='N', stopbits=1, xonxoff=False, rtscts=False, dsrdtr=False` |
| per-call timeouts | `ser.timeout` / `ser.write_timeout` |
| WM_DEVICECHANGE / rescan | catch `SerialException`/`OSError`, close, poll for the device, handshake again |
