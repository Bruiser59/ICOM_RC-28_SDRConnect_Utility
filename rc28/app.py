"""Wires the RC-28, the tuning engine and SDRconnect together."""

from __future__ import annotations

import logging
import signal
import threading
import time

from .actions import Actions
from .config import Config
from .device import (
    BUTTON_F1,
    BUTTON_F2,
    BUTTON_PTT,
    LED_F1,
    LED_F2,
    LED_LINK,
    LED_TX,
    LEDS_OFF,
    RC28Device,
    describe,
    parse_report,
    shared_access_enabled,
)
from .sdrconnect import OfflineClient, SdrConnectClient
from .tuner import Tuner

# Config keys for the three physical buttons.
ACTION_BUTTONS = ((BUTTON_PTT, "ptt"), (BUTTON_F1, "f1"), (BUTTON_F2, "f2"))


class App:
    def __init__(
        self,
        config: Config,
        logger: logging.Logger | None = None,
        *,
        dry_run: bool = False,
        no_leds: bool = False,
        force_leds: bool = False,
        verbose: bool = False,
    ) -> None:
        self.config = config
        self.logger = logger or logging.getLogger("rc28")
        self.verbose = verbose
        self.dry_run = dry_run
        # LEDs are off by default so we do not overwrite another RC-28 app's LEDs.
        self.leds_enabled = (
            bool(config.get("leds.enabled", False)) or force_leds
        ) and not no_leds

        if dry_run:
            self.client: SdrConnectClient | OfflineClient = OfflineClient(self.logger)
        else:
            self.client = SdrConnectClient(
                url=config.get("sdrconnect.url", "ws://127.0.0.1:5454"),
                device=config.get("sdrconnect.device", "primary"),
                logger=self.logger,
                reconnect_interval=config.get("sdrconnect.reconnect_interval_s", 2.0),
            )

        self.client.on_connection = self._on_connection
        self.client.on_property = self._on_property

        self.tuner = Tuner(self.client, config, self.logger)
        self.actions = Actions(self)

        self.device = RC28Device(
            serial=config.get("device.serial") or None,
            logger=self.logger,
        )

        self._stop = threading.Event()
        self._open_failures = 0
        self._pressed = 0
        self._led_mask: int | None = None
        self._flush_thread: threading.Thread | None = None
        self._status_period = max(10.0, float(config.get("status_interval_s", 60)))

    # -- public ------------------------------------------------------------
    def request_stop(self, *_args) -> None:
        self._stop.set()

    def run(self) -> int:
        self._install_signal_handlers()
        self.logger.info("RC-28 -> SDRconnect bridge starting (dry run: %s)", self.dry_run)
        if shared_access_enabled():
            self.logger.info("HID shared mode: other apps can use the RC-28 at the same time")
        else:
            self.logger.warning(
                "HID shared mode unavailable; this process may lock other RC-28 apps out"
            )
        if not self.tuner.enabled:
            self.logger.info("Dial tuning disabled by config; buttons still work")
        self.client.start()

        try:
            if not self.client.wait_connected(3.0):
                self.logger.warning(
                    "SDRconnect is not reachable yet; retrying in the background"
                )

            self._flush_thread = threading.Thread(
                target=self._flush_loop, name="tune-flush", daemon=True
            )
            self._flush_thread.start()

            self._hid_loop()
        except KeyboardInterrupt:
            pass
        finally:
            self._shutdown()
        return 0

    def on_step_changed(self) -> None:
        """Called by Actions after a step change; keeps status output fresh."""
        self.logger.debug("Step is now %s", self.tuner.step_label)

    # -- SDRconnect callbacks (called from the WebSocket thread) ------------
    def _on_connection(self, connected: bool) -> None:
        if self._stop.is_set():
            return
        if connected:
            self.logger.info("SDRconnect online")
        else:
            self.logger.warning("SDRconnect offline; will keep retrying")
        self._refresh_leds()

    def _on_property(self, prop: str, value: str) -> None:
        if prop == "device_vfo_frequency":
            try:
                self.tuner.on_vfo_changed(int(value))
            except (TypeError, ValueError):
                pass
        elif prop == "audio_mute":
            self._refresh_leds()

    # -- main loops --------------------------------------------------------
    def _hid_loop(self) -> None:
        next_status = 0.0
        while not self._stop.is_set():
            if not self.device.is_open:
                if self.device.open():
                    serial = self.device.serial_number() or "?"
                    self.logger.info("RC-28 connected (%s)", serial)
                    self._open_failures = 0
                    self._led_mask = None
                    self._refresh_leds()
                else:
                    self._open_failures += 1
                    if self._open_failures == 5:
                        self.logger.warning(
                            "RC-28 not available; another application may be using it "
                            "exclusively or it is unplugged"
                        )
                    else:
                        self.logger.debug("Waiting for an RC-28...")
                    self._sleep(1.0)
                    continue

            try:
                data = self.device.read(timeout_ms=200)
            except Exception as exc:  # noqa: BLE001 - device unplugged / I/O error
                self.logger.warning("RC-28 read failed (%s); reconnecting", exc)
                self.device.close()
                self._led_mask = None
                self._sleep(0.5)
                continue

            if data:
                report = parse_report(data)
                if self.verbose:
                    self.logger.debug("HID %s | %s", data.hex(" "), describe(report))
                if report is not None:
                    if report.firmware is not None:
                        self.logger.info("RC-28 firmware %s", report.firmware or "unknown")
                    else:
                        self._handle_report(report)

            now = time.monotonic()
            if now >= next_status:
                self._log_status()
                next_status = now + self._status_period

            self._refresh_leds()

    def _flush_loop(self) -> None:
        interval = 1.0 / max(1, int(self.config.get("tuning.flush_hz", 25)))
        while not self._stop.is_set():
            self.tuner.flush()
            self._stop.wait(interval)

    def _sleep(self, seconds: float) -> None:
        self._stop.wait(seconds)

    # -- events ------------------------------------------------------------
    def _handle_report(self, report) -> None:
        # Buttons first: a held PTT may enable fine tuning for this very report.
        self._handle_buttons(report.buttons)
        if report.moved:
            self.tuner.add(report.velocity * report.direction)

    def _handle_buttons(self, pressed: int) -> None:
        changed = pressed ^ self._pressed
        if changed:
            for bit, name in ACTION_BUTTONS:
                if not changed & bit:
                    continue
                phase = "press" if pressed & bit else "release"
                action = self._action_for(name, phase)
                if action:
                    self.actions.run(action, phase)
            self._pressed = pressed
            self._refresh_leds()

    def _action_for(self, button: str, phase: str) -> str | None:
        binding = self.config.get(f"buttons.{button}")
        if isinstance(binding, str):
            return binding if phase == "press" else None
        if isinstance(binding, dict):
            value = binding.get(phase)
            return str(value) if value else None
        return None

    # -- LEDs --------------------------------------------------------------
    def _desired_led_mask(self) -> int:
        mask = LEDS_OFF  # active low: set bits are off
        if self.client.connected:
            mask &= ~LED_LINK
        if (self.client.state("audio_mute") or "false").lower() == "true":
            mask &= ~LED_TX
        if self._pressed & BUTTON_F1:
            mask &= ~LED_F1
        if self._pressed & BUTTON_F2:
            mask &= ~LED_F2
        return mask

    def _refresh_leds(self) -> None:
        if not self.leds_enabled or not self.device.is_open:
            return
        mask = self._desired_led_mask()
        if mask == self._led_mask:
            return
        if self.device.write_leds(mask):
            self._led_mask = mask

    # -- status / shutdown -------------------------------------------------
    def _log_status(self) -> None:
        state = "connected" if self.client.connected else "disconnected"
        self.logger.info(
            "%s | %s | SDRconnect %s | RC-28 %s",
            self.tuner.status_line(),
            (self.client.state("demodulator") or "?"),
            state,
            "ok" if self.device.is_open else "not found",
        )

    def _shutdown(self) -> None:
        self._stop.set()
        self.logger.info("Shutting down")
        if self.leds_enabled and self.device.is_open:
            self.device.write_leds(LEDS_OFF)
        self.device.close()
        self.client.stop()
        if self._flush_thread is not None:
            self._flush_thread.join(timeout=2)

    def _install_signal_handlers(self) -> None:
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, self.request_stop)
            except ValueError:
                # Not on the main thread (e.g. embedded use); ignore.
                pass
