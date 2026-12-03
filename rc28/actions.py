"""Button action dispatch for the RC-28."""

from __future__ import annotations

import logging

from .tuner import format_hz

MODE_FALLBACK = ("LSB", "USB", "CW", "AM", "NFM", "WFM")


class Actions:
    """Maps action names from config.json to SDRconnect operations.

    ``run()`` is called from the HID thread. Every action receives the phase
    ("press" or "release") so hold-style bindings such as ``fine_hold`` work.
    """

    def __init__(self, app) -> None:
        self.app = app
        self.logger: logging.Logger = app.logger
        self.config = app.config
        self.tuner = app.tuner
        self.client = app.client

    def run(self, name: str, phase: str = "press") -> None:
        if not name or name in ("none", "noop", ""):
            return
        handler = getattr(self, f"action_{name}", None)
        if handler is None:
            self.logger.warning("Unknown button action %r (phase %s)", name, phase)
            return
        try:
            handler(phase)
        except Exception:  # noqa: BLE001 - a bad binding must not kill the daemon
            self.logger.exception("Button action %r failed", name)

    # -- tuning ------------------------------------------------------------
    def action_step_next(self, phase: str) -> None:
        self.tuner.step_next()
        self._announce_step()

    def action_step_prev(self, phase: str) -> None:
        self.tuner.step_prev()
        self._announce_step()

    action_step_up = action_step_next
    action_step_down = action_step_prev

    def action_tune_up(self, phase: str) -> None:
        self.tuner.add(1)

    def action_tune_down(self, phase: str) -> None:
        self.tuner.add(-1)

    def action_fine_hold(self, phase: str) -> None:
        enabled = phase == "press"
        self.tuner.set_fine(enabled)
        self.logger.info("Fine tuning %s", "on" if enabled else "off")

    # -- receiver ----------------------------------------------------------
    def action_mute_toggle(self, phase: str) -> None:
        current = (self.client.state("audio_mute") or "false").lower()
        new_value = "false" if current == "true" else "true"
        self.client.set("audio_mute", new_value)
        self.logger.info("Audio %s", "unmuted" if new_value == "false" else "muted")

    def action_squelch_toggle(self, phase: str) -> None:
        current = (self.client.state("squelch_enable") or "false").lower()
        new_value = "false" if current == "true" else "true"
        self.client.set("squelch_enable", new_value)
        self.logger.info("Squelch %s", "on" if new_value == "true" else "off")

    def action_mode_next(self, phase: str) -> None:
        self._cycle_mode(+1)

    def action_mode_prev(self, phase: str) -> None:
        self._cycle_mode(-1)

    # -- frequency navigation ---------------------------------------------
    def action_center_to_vfo(self, phase: str) -> None:
        if not self.tuner.enabled:
            return
        vfo = self.tuner.current_hz() or self.client.vfo()
        if not vfo:
            return
        offset = int(self.config.get("tuning.center_offset_hz", 0))
        center = vfo + offset
        self.client.set("device_center_frequency", center)
        self.logger.info("Center frequency -> %s", format_hz(center))

    def action_vfo_to_center(self, phase: str) -> None:
        center = self.client.state("device_center_frequency")
        try:
            hz = int(center) if center is not None else None
        except (TypeError, ValueError):
            hz = None
        if hz:
            self.tuner.jump_to(hz)
            self.logger.info("VFO -> center %s", format_hz(hz))

    def action_band_next(self, phase: str) -> None:
        self._hop_band(+1)

    def action_band_prev(self, phase: str) -> None:
        self._hop_band(-1)

    # -- helpers -----------------------------------------------------------
    def _announce_step(self) -> None:
        position = self.tuner.index + 1
        total = len(self.tuner.steps)
        self.logger.info("Step %s (%d/%d)", self.tuner.step_label, position, total)
        self.app.on_step_changed()

    def _cycle_mode(self, direction: int) -> None:
        modes = [str(mode).upper() for mode in self.config.get("modes", MODE_FALLBACK)]
        current = (self.client.state("demodulator") or "").upper()
        try:
            index = modes.index(current)
        except ValueError:
            index = 0
            if direction < 0:
                index = len(modes) - 1
        mode = modes[(index + direction) % len(modes)]
        self.client.set("demodulator", mode)
        self.logger.info("Mode %s", mode)

    def _hop_band(self, direction: int) -> None:
        if not self.tuner.enabled:
            return
        bands = sorted(
            (
                band
                for band in self.config.get("bands", [])
                if isinstance(band, dict) and "hz" in band
            ),
            key=lambda band: int(band.get("hz", 0)),
        )
        if not bands:
            return
        current = self.tuner.current_hz() or self.client.vfo() or 0
        candidates = [
            band
            for band in bands
            if (int(band["hz"]) > current) == (direction > 0) and int(band["hz"]) != current
        ]
        if not candidates:
            band = bands[0] if direction > 0 else bands[-1]
        else:
            band = min(candidates, key=lambda b: abs(int(b["hz"]) - current))
        hz = int(band["hz"])
        self.tuner.jump_to(hz)
        self.logger.info("Band %s (%s)", band.get("name", "?"), format_hz(hz))
