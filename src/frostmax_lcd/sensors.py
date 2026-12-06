"""Read system sensors natively on Linux.

Each stat has a key (used in config.toml), a short label for the screen,
a unit, and a range used to fill the bar under the value.
A reading of None means "not available" and is shown as "--".
"""
import glob
import logging
import os

import psutil

log = logging.getLogger("sensors")

# key: (label, unit, bar_min, bar_max)
STATS = {
    "cpu_temp":  ("CPU",      "°C",  25, 100),
    "cpu_usage": ("CPU LOAD", "%",    0, 100),
    "cpu_freq":  ("CPU CLK",  "GHz",  0, 6.0),     # bar max replaced by the real max at startup
    "gpu_temp":  ("GPU",      "°C",  25, 90),
    "gpu_usage": ("GPU LOAD", "%",    0, 100),
    "gpu_mem":   ("VRAM",     "%",    0, 100),
    "ram_usage": ("RAM",      "%",    0, 100),
}


def describe(key):
    """Label/unit/range for a stat key, including 'fan:<chip>:<n>' entries."""
    if key in STATS:
        return STATS[key]
    if key.startswith("fan:"):
        _, _, n = key.split(":")
        return (f"FAN {n}", "RPM", 0, 3000)
    raise ValueError(f"unknown stat '{key}'")


# CPU temperature drivers, best first: (hwmon name, preferred sensor labels)
CPU_TEMP_DRIVERS = [
    ("coretemp", ("Package id 0",)),          # Intel
    ("k10temp", ("Tctl", "Tdie")),            # AMD Ryzen
    ("zenpower", ("Tdie", "Tctl")),           # AMD Ryzen, alternative driver
    ("cpu_thermal", ()),                       # Raspberry Pi and other ARM boards
]


def _read_int(path):
    try:
        with open(path) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


class Sensors:
    def __init__(self):
        psutil.cpu_percent(interval=None)      # first call only primes the counter
        f = psutil.cpu_freq()
        if f and f.max:
            lbl, unit, lo, _ = STATS["cpu_freq"]
            STATS["cpu_freq"] = (lbl, unit, lo, round(f.max / 1000, 1))

        # GPU: NVIDIA through NVML, otherwise an AMD card through the amdgpu driver
        self.nvml = None
        self.amd = None
        try:
            import pynvml                       # provided by the nvidia-ml-py package
            pynvml.nvmlInit()
            self.nvml = pynvml
            self.gpu = pynvml.nvmlDeviceGetHandleByIndex(0)
        except Exception:
            self.amd = self._find_amdgpu()
        if self.nvml:
            log.info("GPU stats: NVIDIA")
        elif self.amd:
            log.info("GPU stats: AMD (%s)", self.amd)
        else:
            log.info("GPU stats: no NVIDIA or AMD GPU found, GPU tiles will show --")

    @staticmethod
    def _find_amdgpu():
        """The /sys/class/drm/cardN/device folder of the first AMD GPU, or None."""
        for dev in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
            try:
                if open(os.path.join(dev, "vendor")).read().strip() == "0x1002":
                    return dev
            except OSError:
                continue
        return None

    # ---- individual readers ----

    def cpu_temp(self):
        """CPU package temperature from the first CPU temperature driver found."""
        all_temps = psutil.sensors_temperatures()
        for driver, labels in CPU_TEMP_DRIVERS:
            temps = all_temps.get(driver)
            if not temps:
                continue
            for want in labels:
                for t in temps:
                    if t.label == want:
                        return t.current
            return max(t.current for t in temps)
        return None

    def cpu_usage(self):
        return psutil.cpu_percent(interval=None)   # % since the previous call

    def cpu_freq(self):
        f = psutil.cpu_freq()
        return f.current / 1000 if f else None     # MHz -> GHz

    def ram_usage(self):
        return psutil.virtual_memory().percent

    def gpu_temp(self):
        if self.nvml:
            return self.nvml.nvmlDeviceGetTemperature(self.gpu, self.nvml.NVML_TEMPERATURE_GPU)
        if self.amd:
            for f in sorted(glob.glob(os.path.join(self.amd, "hwmon/hwmon*/temp1_input"))):
                v = _read_int(f)
                if v is not None:
                    return v / 1000
        return None

    def gpu_usage(self):
        if self.nvml:
            return self.nvml.nvmlDeviceGetUtilizationRates(self.gpu).gpu
        if self.amd:
            return _read_int(os.path.join(self.amd, "gpu_busy_percent"))
        return None

    def gpu_mem(self):
        if self.nvml:
            m = self.nvml.nvmlDeviceGetMemoryInfo(self.gpu)
            return 100 * m.used / m.total
        if self.amd:
            used = _read_int(os.path.join(self.amd, "mem_info_vram_used"))
            total = _read_int(os.path.join(self.amd, "mem_info_vram_total"))
            return 100 * used / total if used is not None and total else None
        return None

    @staticmethod
    def fan(chip, n):
        """fanN_input of the hwmon chip with this name (needs a fan driver, see README)."""
        for d in glob.glob("/sys/class/hwmon/hwmon*"):
            try:
                if open(os.path.join(d, "name")).read().strip() == chip:
                    return int(open(os.path.join(d, f"fan{n}_input")).read())
            except OSError:
                continue
        return None

    # ---- all at once ----

    def read(self, keys):
        """Return {key: value or None} for the requested stat keys."""
        out = {}
        for key in keys:
            try:
                if key.startswith("fan:"):
                    _, chip, n = key.split(":")
                    out[key] = self.fan(chip, n)
                else:
                    out[key] = getattr(self, key)()
            except Exception as e:                  # one broken sensor must not stop the screen
                log.debug("reading %s failed: %s", key, e)
                out[key] = None
        return out
