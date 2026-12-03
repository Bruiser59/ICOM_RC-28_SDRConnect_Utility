"""Tuning state: step size, dial accumulation and coalesced VFO updates."""

from __future__ import annotations

import logging
import threading
import time
from typing import Protocol


class VfoClient(Protocol):
    def set(self, prop: str, value: str | int) -> None: ...
    def vfo(self) -> int | None: ...


def format_hz(hz: int) -> str:
    """Format a frequency or step for display."""
    if hz >= 1_000_000:
        return f"{hz / 1_000_000:.6f} MHz".replace(".000000", "")
    if hz >= 1_000:
        value = hz / 1_000
        return f"{value:g} kHz"
    return f"{hz} Hz"


def _step_label(hz: int) -> str:
    if hz >= 1_000:
        value = hz / 1_000
        return f"{value:g} kHz"
    return f"{hz} Hz"


class Tuner:
    """Turns dial counts into absolute VFO frequency updates.

    SDRconnect's API sets absolute frequencies, so deltas are accumulated and
    applied against the last known VFO value at a fixed rate. This keeps the
    dial responsive without flooding the WebSocket with one message per click.
    """

    def __init__(self, client: VfoClient, config, logger: logging.Logger | None = None) -> None:
        self.client = client
        self.logger = logger or logging.getLogger("rc28.tuner")

        self.enabled = bool(config.get("tuning.enabled", True))
        self.steps = list(config.get("tuning.steps_hz"))
        self.index = self.steps.index(config.get("tuning.default_step_hz"))
        self.flush_hz = config.get("tuning.flush_hz", 25)
        self.fine_factor = config.get("tuning.fine_factor", 10)
        self.min_hz = config.get("tuning.min_hz", 1000)
        self.max_hz = config.get("tuning.max_hz", 2_000_000_000)
        self.max_pending_hz = config.get("tuning.max_pending_hz", 20_000_000)
        self.velocity_cap = config.get("device.velocity_cap", 12)
        self.invert = config.get("device.invert_dial", False)

        self._lock = threading.Lock()
        self._pending = 0
        self._actual: int | None = None
        self._fine = False
        self.last_target: int | None = None

    # -- state -------------------------------------------------------------
    @property
    def step_hz(self) -> int:
        return self.steps[self.index]

    @property
    def step_label(self) -> str:
        return _step_label(self.step_hz)

    @property
    def fine(self) -> bool:
        with self._lock:
            return self._fine

    def current_hz(self) -> int | None:
        with self._lock:
            return self._actual

    def on_vfo_changed(self, hz: int) -> None:
        with self._lock:
            self._actual = hz

    # -- controls ----------------------------------------------------------
    def set_step_index(self, index: int) -> int:
        with self._lock:
            self.index = index % len(self.steps)
            return self.steps[self.index]

    def step_next(self) -> int:
        return self.set_step_index(self.index + 1)

    def step_prev(self) -> int:
        return self.set_step_index(self.index - 1)

    def set_fine(self, enabled: bool) -> None:
        with self._lock:
            self._fine = enabled

    def add(self, counts: int) -> None:
        """Accumulate dial movement. ``counts`` is signed and velocity-weighted."""
        if counts == 0 or not self.enabled:
            return
        counts = max(-self.velocity_cap, min(self.velocity_cap, counts))
        if self.invert:
            counts = -counts
        with self._lock:
            step = self.steps[self.index]
            if self._fine:
                step = max(1, step // self.fine_factor)
            self._pending = max(
                -self.max_pending_hz, min(self.max_pending_hz, self._pending + counts * step)
            )

    def jump_to(self, hz: int) -> None:
        """Set an absolute frequency immediately (band buttons etc.)."""
        if not self.enabled:
            return
        target = self._clamp(hz)
        with self._lock:
            self._pending = 0
            self._actual = target
            self.last_target = target
        self.client.set("device_vfo_frequency", target)

    # -- output ------------------------------------------------------------
    def flush(self) -> None:
        with self._lock:
            pending = self._pending
            self._pending = 0
            base = self._actual

        if pending == 0:
            return

        if base is None:
            base = self.client.vfo()
            if base is None:
                with self._lock:
                    self._pending += pending
                return

        target = self._clamp(base + pending)
        with self._lock:
            self._actual = target
            self.last_target = target

        self.client.set("device_vfo_frequency", target)
        self.logger.debug(
            "Tune %s Hz -> %s (%s step%s)",
            f"{pending:+d}",
            format_hz(target),
            self.step_label,
            ", fine" if self.fine else "",
        )

    def _clamp(self, hz: int) -> int:
        return max(self.min_hz, min(self.max_hz, int(hz)))

    def status_line(self) -> str:
        with self._lock:
            hz = self._actual
            fine = self._fine
        frequency = format_hz(hz) if hz is not None else "unknown"
        return f"{frequency} | step {self.step_label}{' (fine)' if fine else ''}"
