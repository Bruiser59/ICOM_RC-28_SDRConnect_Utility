#!/usr/bin/env python3
"""Offline self-test for the report parser and tuning engine.

Run:  .venv/bin/python tools/selftest.py
"""

from __future__ import annotations

import copy
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rc28.app import App  # noqa: E402
from rc28.config import DEFAULT_CONFIG, Config  # noqa: E402
from rc28.device import LEDS_OFF, describe, parse_report, shared_access_enabled  # noqa: E402
from rc28.tuner import Tuner  # noqa: E402


def report(velocity: int = 0, direction: int = 0, buttons: int = 0x07, prefix: bool = False) -> bytes:
    data = bytes([0x01, velocity, 0x00, direction, 0x00, buttons, 0x32, 0x31, 0x30] + [0] * 23)
    return (b"\x00" + data) if prefix else data


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}{(' - ' + detail) if detail and not condition else ''}")
    if not condition:
        raise SystemExit(1)


class FakeClient:
    def __init__(self) -> None:
        self.value: int | None = 5_850_000
        self.sets: list[int] = []

    def set(self, prop: str, value) -> None:
        assert prop == "device_vfo_frequency"
        self.value = int(value)
        self.sets.append(self.value)

    def vfo(self) -> int | None:
        return self.value


def main() -> int:
    # --- parser -----------------------------------------------------------
    idle = parse_report(report())
    check("idle report has no buttons", idle is not None and idle.buttons == 0, describe(idle))

    ptt = parse_report(report(buttons=0x06))
    check("PTT (0x06) maps to bit 0", ptt is not None and ptt.buttons == 0x01, describe(ptt))

    f1 = parse_report(report(buttons=0x05))
    check("F-1 (0x05) maps to bit 1", f1 is not None and f1.buttons == 0x02, describe(f1))

    f2 = parse_report(report(buttons=0x03))
    check("F-2 (0x03) maps to bit 2", f2 is not None and f2.buttons == 0x04, describe(f2))

    up = parse_report(report(velocity=5, direction=0x01))
    check("clockwise dial is positive", up is not None and up.direction == 1 and up.velocity == 5, describe(up))

    down = parse_report(report(velocity=3, direction=0x02))
    check("counter-clockwise dial is negative", down is not None and down.direction == -1 and down.velocity == 3, describe(down))

    stopped = parse_report(report(velocity=0, direction=0x01))
    check("direction with zero velocity is ignored", stopped is not None and not stopped.moved, describe(stopped))

    prefixed = parse_report(report(velocity=2, direction=0x02, buttons=0x05, prefix=True))
    check("leading report ID is tolerated", prefixed is not None and prefixed.direction == -1 and prefixed.buttons == 0x02, describe(prefixed))

    firmware = parse_report(bytes([0x02]) + b"102 3210\x00" + bytes(23))
    check("firmware reply decoded", firmware is not None and firmware.firmware == "102 3210", describe(firmware))

    check("short report is safe", parse_report(b"\x01\x02") is not None)
    check("empty report is safe", parse_report(b"") is None)
    check("LED off mask is 0x0F", LEDS_OFF == 0x0F)

    # --- tuner ------------------------------------------------------------
    config = Config(DEFAULT_CONFIG)
    client = FakeClient()
    tuner = Tuner(client, config)
    check("default step is 1 kHz", tuner.step_hz == 1000, str(tuner.step_hz))

    tuner.add(3)
    tuner.flush()
    check("3 clicks up moves 3 kHz", client.value == 5_853_000, str(client.value))
    check("tuner tracks applied frequency", tuner.current_hz() == 5_853_000)

    tuner.add(-2)
    tuner.flush()
    check("2 clicks down moves back 2 kHz", client.value == 5_851_000, str(client.value))

    tuner.step_next()
    check("step_next -> 2.5 kHz", tuner.step_hz == 2500, tuner.step_label)
    tuner.step_prev()
    check("step_prev -> 1 kHz", tuner.step_hz == 1000, tuner.step_label)

    tuner.set_fine(True)
    tuner.add(4)
    tuner.flush()
    check("fine mode divides step by 10", client.value == 5_851_400, str(client.value))
    tuner.set_fine(False)

    tuner.jump_to(14_200_000)
    check("jump_to sets absolute frequency", client.value == 14_200_000)
    tuner.add(1)
    tuner.flush()
    check("tuning continues from jump target", client.value == 14_201_000)

    tuner.jump_to(-5)
    check("frequency is clamped to minimum", client.value == 1000, str(client.value))

    # --- app wiring (button bindings) ------------------------------------
    app = App(Config(DEFAULT_CONFIG), logging.getLogger("selftest"), dry_run=True)
    app.tuner.on_vfo_changed(5_850_000)

    app._handle_report(parse_report(report(velocity=4, direction=0x01)))
    app.tuner.flush()
    check("app routes dial to SDRconnect", app.client.vfo() == 5_854_000, str(app.client.vfo()))

    app._handle_report(parse_report(report(buttons=0x03)))  # F-2 press
    check("F-2 binding steps up", app.tuner.step_hz == 2500, app.tuner.step_label)
    app._handle_report(parse_report(report(buttons=0x07)))  # release
    check("release does not repeat the step", app.tuner.step_hz == 2500, app.tuner.step_label)

    app._handle_report(parse_report(report(buttons=0x05)))  # F-1 press
    check("F-1 binding steps down", app.tuner.step_hz == 1000, app.tuner.step_label)
    app._handle_report(parse_report(report(buttons=0x07)))

    app._handle_report(parse_report(report(buttons=0x06)))  # PTT press
    check("PTT binding toggles mute", app.client.state("audio_mute") == "true")
    app._handle_report(parse_report(report(buttons=0x07)))

    fine_config = copy.deepcopy(DEFAULT_CONFIG)
    fine_config["buttons"]["ptt"] = {"press": "fine_hold", "release": "fine_hold"}
    fine_app = App(Config(fine_config), logging.getLogger("selftest"), dry_run=True)
    fine_app._handle_report(parse_report(report(buttons=0x06)))
    check("fine_hold engages on press", fine_app.tuner.fine)
    fine_app._handle_report(parse_report(report(buttons=0x07)))
    check("fine_hold releases", not fine_app.tuner.fine)

    # --- coexistence ------------------------------------------------------
    check("hidapi opens shared (non-exclusive) on this platform", shared_access_enabled())

    default_app = App(Config(DEFAULT_CONFIG), logging.getLogger("selftest"), dry_run=True)
    check("LEDs are off by default", not default_app.leds_enabled)
    leds_app = App(
        Config(DEFAULT_CONFIG), logging.getLogger("selftest"), dry_run=True, force_leds=True
    )
    check("--leds forces LEDs on", leds_app.leds_enabled)

    no_tune_config = copy.deepcopy(DEFAULT_CONFIG)
    no_tune_config["tuning"]["enabled"] = False
    quiet = App(Config(no_tune_config), logging.getLogger("selftest"), dry_run=True)
    quiet.tuner.on_vfo_changed(10_000_000)
    quiet._handle_report(parse_report(report(velocity=5, direction=0x01)))
    quiet.tuner.flush()
    check("dial ignored when tuning.disabled", quiet.client.vfo() == 0, str(quiet.client.vfo()))
    quiet._handle_report(parse_report(report(buttons=0x03)))
    check("buttons still work when tuning.disabled", quiet.tuner.step_hz == 2500)

    print("\nAll tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
