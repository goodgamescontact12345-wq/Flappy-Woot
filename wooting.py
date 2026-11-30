"""Minimal ctypes bindings for the official Wooting Analog and RGB SDKs.

Only the handful of calls a small game needs are wrapped.

Analog SDK: https://github.com/WootingKb/wooting-analog-sdk
RGB SDK:    https://github.com/WootingKb/wooting-rgb-sdk
"""

import ctypes
import glob
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# in a one-file build the bundled vendor folder is unpacked into _MEIPASS
VENDOR = os.path.join(getattr(sys, "_MEIPASS", HERE), "vendor")

# USB HID keyboard usage ids (the Analog SDK's default keycode mode).
KEY_D = 0x07
KEY_F = 0x09
KEY_S = 0x16
KEY_ESC = 0x29

# Fixed matrix size the RGB SDK's full-buffer call always expects,
# regardless of how many rows/columns the connected board actually has.
RGB_MATRIX_ROWS = 6
RGB_MATRIX_COLS = 21


class WootingError(RuntimeError):
    pass


def _loader():
    return ctypes.WinDLL if os.name == "nt" else ctypes.CDLL


def _system_dirs():
    if os.name != "nt":
        return []
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"),
             os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")]
    dirs = []
    for root in roots:
        dirs.append(root)
        dirs.extend(glob.glob(os.path.join(root, "Wooting", "*")))
        dirs.append(os.path.join(root, "Wooting", "Analog SDK"))
    return [d for d in dirs if d]


def _load_library(names, search_dirs):
    load = _loader()
    candidates = [os.path.join(d, n) for d in search_dirs for n in names]
    candidates.extend(names)  # bare name -> normal OS search path
    failures = []
    for path in candidates:
        try:
            return load(path)
        except OSError as exc:
            failures.append(f"{path}: {exc}")
    raise WootingError(
        "could not load the Wooting SDK library. Tried:\n  "
        + "\n  ".join(failures)
    )


_ANALOG_ERRORS = {
    -2000: "the Analog SDK is not initialised",
    -1999: "no analog device was found",
    -1998: "the device was disconnected",
    -1997: "the Analog SDK reported a generic failure",
    -1996: "an invalid argument was passed",
    -1995: "the Analog SDK plugins are not installed (run Wootility once)",
    -1990: "the Analog SDK could not be found",
}


class Analog:
    """Reads how far each key is pressed, 0.0 (released) to 1.0 (bottomed out)."""

    def __init__(self):
        self.lib = _load_library(
            ["wooting_analog_sdk_dist.dll", "wooting_analog_sdk.dll"],
            [VENDOR] + _system_dirs(),
        )
        lib = self.lib
        lib.wooting_analog_initialise.argtypes = []
        lib.wooting_analog_initialise.restype = ctypes.c_int
        lib.wooting_analog_read_analog.argtypes = [ctypes.c_ushort]
        lib.wooting_analog_read_analog.restype = ctypes.c_float
        lib.wooting_analog_uninitialise.argtypes = []
        lib.wooting_analog_uninitialise.restype = ctypes.c_int
        self._open = False

        devices = lib.wooting_analog_initialise()
        if devices < 0:
            raise WootingError(
                _ANALOG_ERRORS.get(devices, f"the Analog SDK failed ({devices})")
            )
        self._open = True
        self.device_count = devices

    def read(self, keycode: int) -> float:
        value = self.lib.wooting_analog_read_analog(keycode)
        if value is None:
            return 0.0
        return 0.0 if value < 0.0 else 1.0 if value > 1.0 else value

    def close(self):
        if self._open:
            self._open = False
            try:
                self.lib.wooting_analog_uninitialise()
            except OSError:
                pass


class _UsbMeta(ctypes.Structure):
    _fields_ = [
        ("connected", ctypes.c_bool),
        ("model", ctypes.c_char_p),
        ("max_rows", ctypes.c_uint8),
        ("max_columns", ctypes.c_uint8),
        ("led_index_max", ctypes.c_uint8),
        ("device_type", ctypes.c_int),
        ("v2_interface", ctypes.c_bool),
        ("layout", ctypes.c_int),
        ("uses_small_packets", ctypes.c_bool),
        ("uses_multi_report", ctypes.c_bool),
    ]


class RGB:
    """Paints the keyboard. Every call is best-effort: no keyboard, no problem."""

    def __init__(self, max_fps: float = 25.0):
        self.enabled = False
        self.lib = None
        self.rows = RGB_MATRIX_ROWS
        self.cols = RGB_MATRIX_COLS
        self.home_row = 2
        self.model = ""
        self._min_interval = 1.0 / max_fps
        self._last_send = 0.0
        try:
            lib = _load_library(
                ["wooting-rgb-sdk64.dll", "wooting-rgb-sdk.dll"],
                [VENDOR] + _system_dirs(),
            )
            lib.wooting_rgb_kbd_connected.restype = ctypes.c_bool
            lib.wooting_rgb_array_set_full.argtypes = [ctypes.POINTER(ctypes.c_uint8)]
            lib.wooting_rgb_array_set_full.restype = ctypes.c_bool
            lib.wooting_rgb_array_set_single.argtypes = [
                ctypes.c_uint8, ctypes.c_uint8,
                ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint8,
            ]
            lib.wooting_rgb_array_set_single.restype = ctypes.c_bool
            lib.wooting_rgb_array_update_keyboard.restype = ctypes.c_bool
            lib.wooting_rgb_reset.restype = ctypes.c_bool
            lib.wooting_rgb_reset_rgb.restype = ctypes.c_bool
            lib.wooting_rgb_close.restype = ctypes.c_bool
            lib.wooting_rgb_device_info.restype = ctypes.POINTER(_UsbMeta)
            if not lib.wooting_rgb_kbd_connected():
                return
            self.lib = lib
            self.enabled = True
            meta = lib.wooting_rgb_device_info()
            if meta:
                info = meta.contents
                self.rows = info.max_rows or RGB_MATRIX_ROWS
                self.cols = info.max_columns or RGB_MATRIX_COLS
                if info.model:
                    self.model = info.model.decode("utf-8", "replace")
            # Home row (A S D F ...) index: 5-row 60% boards start at 2,
            # TKL/75%/80% boards with a function row start at 3.
            self.home_row = 2 if self.rows <= 5 else 3
        except (WootingError, OSError):
            self.lib = None
            self.enabled = False

    def paint(self, ambient, keys):
        """ambient: (r, g, b) for the whole board. keys: [(row, col, (r, g, b))]"""
        if not self.enabled:
            return
        now = time.perf_counter()
        if now - self._last_send < self._min_interval:
            return
        self._last_send = now
        try:
            buffer = bytearray(bytes(ambient) * (RGB_MATRIX_ROWS * RGB_MATRIX_COLS))
            self.lib.wooting_rgb_array_set_full(
                (ctypes.c_uint8 * len(buffer)).from_buffer(buffer)
            )
            for row, col, (r, g, b) in keys:
                if 0 <= row < self.rows and 0 <= col < self.cols:
                    self.lib.wooting_rgb_array_set_single(row, col, r, g, b)
            self.lib.wooting_rgb_array_update_keyboard()
        except OSError:
            self.enabled = False

    def close(self):
        """Hand the keyboard back to its own lighting."""
        self.enabled = False
        if self.lib is None:
            return
        try:
            # reset() restores the colours; close() restores them AND releases
            # the device handle, which is what the SDK asks for on exit
            self.lib.wooting_rgb_reset()
            self.lib.wooting_rgb_close()
            # the USB writes are asynchronous: leave time for them to land
            # before the process tears the handle down
            time.sleep(0.25)
        except OSError:
            pass


class Keyboard:
    """Both SDKs, one handle."""

    def __init__(self, rgb=True):
        self.analog = Analog()
        self.rgb = RGB() if rgb else None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def read(self, keycode: int) -> float:
        return self.analog.read(keycode)

    def close(self):
        if self.rgb is not None:
            self.rgb.close()
        self.analog.close()


if __name__ == "__main__":
    # Quick hardware check: python wooting.py
    try:
        kb = Keyboard()
    except WootingError as exc:
        print("Wooting SDK unavailable:", exc)
        sys.exit(2)
    print(f"analog devices: {kb.analog.device_count}")
    print(f"rgb: {'on - ' + kb.rgb.model if kb.rgb and kb.rgb.enabled else 'off'}")
    if kb.rgb and kb.rgb.enabled:
        print(f"matrix: {kb.rgb.rows} rows x {kb.rgb.cols} cols")
    print("Hold S / D / F for two seconds to see pressure...")
    try:
        end = time.time() + 2.0
        while time.time() < end:
            values = [kb.read(k) for k in (KEY_S, KEY_D, KEY_F)]
            print("  ".join(f"{v:0.2f}" for v in values), end="\r")
            time.sleep(0.05)
        print()
    finally:
        kb.close()
