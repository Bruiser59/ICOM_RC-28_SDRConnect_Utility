#!/usr/bin/env python3
"""Raw RC-28 monitor: verifies the stick is sending what the driver expects.

Run with the project virtualenv:

    .venv/bin/python tools/monitor.py

Turn the dial and press the buttons; each report is printed with a decode.
Ctrl+C to stop.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rc28.device import LEDS_OFF, RC28Device, describe, parse_report, shared_access_enabled  # noqa: E402


def main() -> int:
    devices = RC28Device.enumerate()
    if not devices:
        print("No RC-28 found. Is it plugged in?")
        return 1

    print(f"Found {len(devices)} RC-28 interface(s):")
    for info in devices:
        print(f"  {info.get('serial_number', '?')}  usage_page=0x{info.get('usage_page', 0):04x}")

    print("HID shared mode:", "yes" if shared_access_enabled() else "NO (other apps may be locked out)")

    device = RC28Device()
    if not device.open():
        print("Could not open the RC-28 (check Input Monitoring permission).")
        return 1

    print(f"\nListening to {device.serial_number() or 'RC-28'}. Ctrl+C to stop.\n")
    device.write_leds(LEDS_OFF)
    started = time.monotonic()
    try:
        while True:
            try:
                data = device.read(timeout_ms=500)
            except Exception as exc:  # noqa: BLE001
                print(f"Read failed: {exc}")
                return 1
            if data:
                report = parse_report(data)
                stamp = time.monotonic() - started
                print(f"[{stamp:8.3f}] {describe(report):<28} raw: {data.hex(' ')}")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        device.write_leds(LEDS_OFF)
        device.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
