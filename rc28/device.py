"""USB HID driver for the Icom RC-28 remote encoder.

Protocol notes (verified against the device's HID report descriptor and two
independent reverse-engineering projects: wfview and FlexRC-28):

  * No report IDs. Input and output reports are 32 bytes.
  * Input report layout:
        byte 0 : 0x01 for a dial/button report, 0x02 for a firmware reply
        byte 1 : dial velocity (0 = stopped, 1..16 = speed)
        byte 2 : 0x00
        byte 3 : direction, 0x01 = clockwise, 0x02 = counter-clockwise
        byte 4 : 0x00
        byte 5 : button bitmask, active low
                 bit 0 = PTT, bit 1 = F-1, bit 2 = F-2
        byte 6..8 : ASCII "210" (debug padding)
  * Output report layout (on the wire):
        byte 0 : 0x01 (LED command)
        byte 1 : LED bitmask, active low
                 bit 0 = TX, bit 1 = F-1, bit 2 = F-2, bit 3 = LINK
        rest   : zero

hidapi's convention is that the first byte of a write buffer is the report ID
(0x00 for this unnumbered device), so the 32-byte report is sent with a
leading 0x00. Reads are delivered payload-first by IOKit.
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass, field

import hid

VENDOR_ID = 0x0C26
PRODUCT_ID = 0x001E
INPUT_REPORT_SIZE = 32
OUTPUT_REPORT_SIZE = 32

BUTTON_PTT = 0x01
BUTTON_F1 = 0x02
BUTTON_F2 = 0x04
BUTTON_NAMES = ((BUTTON_PTT, "PTT"), (BUTTON_F1, "F-1"), (BUTTON_F2, "F-2"))

LED_TX = 0x01
LED_F1 = 0x02
LED_F2 = 0x04
LED_LINK = 0x08
LEDS_OFF = 0x0F  # active low: all bits set = all LEDs off

_shared_checked = False
_shared_ok = False


def shared_access_enabled() -> bool:
    """Put hidapi into non-exclusive (shared) mode where supported.

    On macOS hidapi defaults to ``kIOHIDOptionsTypeSeizeDevice``, which locks
    every other application out of the device. Other RC-28 apps (SDRControl,
    SDRReceiver, ...) then cannot read the dial. Switching to
    ``kIOHIDOptionsTypeNone`` lets all of them receive input reports.

    The setting is process-wide and must be applied before opening a device.
    """
    global _shared_checked, _shared_ok
    if _shared_checked:
        return _shared_ok
    _shared_checked = True

    if sys.platform != "darwin":
        _shared_ok = True
        return True

    try:
        import ctypes

        lib = ctypes.CDLL(hid.__file__)
        setter = lib.hid_darwin_set_open_exclusive
        setter.argtypes = [ctypes.c_int]
        setter.restype = None
        setter(0)

        getter = lib.hid_darwin_get_open_exclusive
        getter.argtypes = []
        getter.restype = ctypes.c_int
        _shared_ok = getter() == 0
    except Exception:  # noqa: BLE001 - older hidapi or unexpected build
        _shared_ok = False
    return _shared_ok


@dataclass(frozen=True)
class Report:
    """A decoded RC-28 input report."""

    direction: int = 0  # +1 = up/clockwise, -1 = down/counter-clockwise
    velocity: int = 0  # 0 = no movement, otherwise 1..n
    buttons: int = 0  # bitmask of pressed buttons
    firmware: str | None = None
    raw: bytes = field(default=b"", repr=False)

    @property
    def moved(self) -> bool:
        return self.direction != 0 and self.velocity > 0


def parse_report(data: bytes) -> Report | None:
    """Decode a raw 32-byte input report.

    Tolerates a leading 0x00 report-ID byte so the same parser works on
    hidapi builds that prepend one (Linux hidraw, some Windows builds).
    """
    if not data:
        return None

    data = bytes(data)
    if len(data) >= 3 and data[0] == 0x00 and data[1] in (0x01, 0x02):
        data = data[1:]

    if len(data) < 6:
        return Report(raw=data)
    if data[0] == 0x02:
        text = data[1:].split(b"\x00", 1)[0].decode("ascii", "replace").strip()
        return Report(firmware=text, raw=data)
    if data[0] != 0x01:
        return Report(raw=data)

    buttons = (~data[5]) & 0x07

    direction = 0
    velocity = 0
    if data[3] in (1, 2) and data[1] > 0:
        direction = 1 if data[3] == 1 else -1
        velocity = data[1]

    return Report(direction=direction, velocity=velocity, buttons=buttons, raw=data)


def describe(report: Report | None) -> str:
    """Human-readable one-line description, used by the monitor tool and debug log."""
    if report is None:
        return "no report"
    if report.firmware is not None:
        return f"firmware version {report.firmware or '?'}"
    parts: list[str] = []
    if report.moved:
        parts.append(f"dial {'+' if report.direction > 0 else '-'}{report.velocity}")
    pressed = [name for bit, name in BUTTON_NAMES if report.buttons & bit]
    if pressed:
        parts.append("buttons " + "+".join(pressed))
    return ", ".join(parts) if parts else "idle"


class RC28Device:
    """Thread-safe wrapper around one RC-28 HID interface."""

    def __init__(self, serial: str | None = None, logger: logging.Logger | None = None) -> None:
        self.serial = serial
        self.logger = logger or logging.getLogger("rc28.device")
        self.info: dict | None = None
        self._dev: hid.device | None = None
        self._lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------
    @staticmethod
    def enumerate(serial: str | None = None) -> list[dict]:
        devices = [
            info
            for info in hid.enumerate(VENDOR_ID, PRODUCT_ID)
            if info.get("interface_number", 0) == 0
        ]
        if serial:
            devices = [info for info in devices if info.get("serial_number") == serial]
        # The device exposes two usage pages on the same path; prefer the vendor one.
        devices.sort(key=lambda info: 0 if info.get("usage_page") == 0xFF00 else 1)
        return devices

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._dev is not None

    def open(self) -> bool:
        # Must happen before the first open; see shared_access_enabled().
        shared_access_enabled()
        with self._lock:
            if self._dev is not None:
                return True
            try:
                candidates = self.enumerate(self.serial)
                if not candidates:
                    return False
                info = candidates[0]
                dev = hid.device()
                dev.open_path(info["path"])
                dev.set_nonblocking(0)
                self._dev = dev
                self.info = info
                return True
            except Exception as exc:  # noqa: BLE001 - hidapi raises OSError/ValueError
                self.logger.debug("Could not open RC-28: %s", exc)
                self.info = None
                return False

    def close(self) -> None:
        with self._lock:
            dev, self._dev = self._dev, None
            if dev is not None:
                try:
                    dev.close()
                except Exception:  # noqa: BLE001
                    pass

    def serial_number(self) -> str | None:
        info = self.info
        return info.get("serial_number") if info else None

    # -- I/O ---------------------------------------------------------------
    def read(self, timeout_ms: int = 200) -> bytes:
        """Return one input report, or b'' on timeout. Raises on device loss."""
        with self._lock:
            dev = self._dev
            if dev is None:
                return b""
            data = dev.read(INPUT_REPORT_SIZE, timeout_ms=timeout_ms)
        return bytes(data) if data else b""

    def write_leds(self, mask: int) -> bool:
        """Set the LED bitmask (active low). Returns True on success."""
        # Leading 0x00 = report ID for hidapi; it is stripped before transmission.
        payload = bytes([0x00, 0x01, mask & LEDS_OFF]) + bytes(OUTPUT_REPORT_SIZE - 2)
        with self._lock:
            dev = self._dev
            if dev is None:
                return False
            try:
                written = dev.write(payload)
                return written == len(payload)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("LED write failed: %s", exc)
                return False
