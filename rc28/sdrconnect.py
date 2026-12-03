"""Minimal client for SDRconnect's WebSocket API.

Protocol (SDRconnect WebSocket API 1.0.x):

    client -> {"event_type": "set_property", "property": "...", "value": "..."}
    client -> {"event_type": "get_property", "property": "...", "value": ""}
    server -> {"event_type": "property_changed" | "get_property_response",
               "property": "...", "value": "...", "device": "primary"}

All values travel as strings. Frequencies are in Hz.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from typing import Callable

import websocket

INITIAL_PROPERTIES = (
    "device_vfo_frequency",
    "device_center_frequency",
    "demodulator",
    "audio_mute",
    "squelch_enable",
    "device_sample_rate",
)

VFO_PROPERTY = "device_vfo_frequency"
CENTER_PROPERTY = "device_center_frequency"


class SdrConnectClient:
    """Background WebSocket client with automatic reconnect and cached state."""

    def __init__(
        self,
        url: str,
        device: str = "primary",
        logger: logging.Logger | None = None,
        reconnect_interval: float = 2.0,
    ) -> None:
        self.url = url
        self.device = device
        self.logger = logger or logging.getLogger("rc28.sdrconnect")
        self.reconnect_interval = max(0.5, float(reconnect_interval))

        self.on_connection: Callable[[bool], None] | None = None
        self.on_property: Callable[[str, str], None] | None = None

        self._state: dict[str, str] = {}
        self._state_lock = threading.Lock()
        self._outbox: queue.SimpleQueue[dict] = queue.SimpleQueue()
        self._connected = False
        self._was_connected = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws: websocket.WebSocket | None = None
        self._connected_event = threading.Event()
        self._failures = 0

    # -- public API --------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="sdrconnect-ws", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._thread is not None:
            self._thread.join(timeout=3)

    def wait_connected(self, timeout: float) -> bool:
        return self._connected_event.wait(timeout)

    def state(self, prop: str, default: str | None = None) -> str | None:
        with self._state_lock:
            return self._state.get(prop, default)

    def snapshot(self) -> dict[str, str]:
        with self._state_lock:
            return dict(self._state)

    def vfo(self) -> int | None:
        value = self.state(VFO_PROPERTY)
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def set(self, prop: str, value: str | int) -> None:
        if not self._connected:
            self.logger.debug("Not connected; dropping set %s=%s", prop, value)
            return
        self._outbox.put({"event_type": "set_property", "property": prop, "value": str(value)})

    def get(self, prop: str) -> None:
        if not self._connected:
            return
        self._outbox.put({"event_type": "get_property", "property": prop, "value": ""})

    # -- internals ---------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            ws = None
            try:
                ws = websocket.create_connection(self.url, timeout=3)
                ws.settimeout(0.1)
                self._ws = ws
                self._connected = True
                self._failures = 0
                self.logger.info("Connected to SDRconnect at %s", self.url)
                self._connected_event.set()
                self._notify_connection(True)

                for prop in INITIAL_PROPERTIES:
                    self._send(ws, {"event_type": "get_property", "property": prop, "value": ""})

                while not self._stop.is_set():
                    self._drain_outbox(ws)
                    try:
                        message = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if isinstance(message, str):
                        self._handle_message(message)
            except Exception as exc:  # noqa: BLE001 - reconnect on any failure
                if not self._stop.is_set():
                    self._failures += 1
                    if self._failures == 1:
                        self.logger.warning("SDRconnect connection lost: %s", exc)
                    else:
                        self.logger.debug("SDRconnect reconnect failed: %s", exc)
            finally:
                self._connected = False
                self._connected_event.clear()
                self._ws = None
                if ws is not None:
                    try:
                        ws.close()
                    except Exception:  # noqa: BLE001
                        pass
                self._notify_connection(False)

            self._stop.wait(self.reconnect_interval)

    def _send(self, ws: websocket.WebSocket, message: dict) -> None:
        payload = dict(message)
        payload.setdefault("device", self.device)
        ws.send(json.dumps(payload))

    def _drain_outbox(self, ws: websocket.WebSocket) -> None:
        while True:
            try:
                message = self._outbox.get_nowait()
            except queue.Empty:
                return
            self._send(ws, message)

    def _handle_message(self, text: str) -> None:
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            return
        if not isinstance(message, dict):
            return
        event_type = message.get("event_type")
        if event_type not in ("property_changed", "get_property_response"):
            return
        prop = message.get("property")
        if not isinstance(prop, str):
            return
        value = message.get("value")
        with self._state_lock:
            self._state[prop] = value if isinstance(value, str) else "" if value is None else str(value)

        callback = self.on_property
        if callback is not None:
            try:
                callback(prop, self._state[prop])
            except Exception:  # noqa: BLE001
                self.logger.exception("on_property callback failed")

    def _notify_connection(self, connected: bool) -> None:
        if connected == self._was_connected:
            return
        self._was_connected = connected
        callback = self.on_connection
        if callback is not None:
            try:
                callback(connected)
            except Exception:  # noqa: BLE001
                self.logger.exception("on_connection callback failed")


class OfflineClient:
    """Stand-in used by --dry-run so tuning math can be exercised without SDRconnect."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger or logging.getLogger("rc28.dryrun")
        self._vfo = 0
        self._state = {
            VFO_PROPERTY: "0",
            CENTER_PROPERTY: "0",
            "demodulator": "LSB",
            "audio_mute": "false",
            "squelch_enable": "false",
        }

    connected = True
    on_connection = None
    on_property = None

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def wait_connected(self, timeout: float) -> bool:
        return True

    def state(self, prop: str, default: str | None = None) -> str | None:
        return self._state.get(prop, default)

    def snapshot(self) -> dict[str, str]:
        return dict(self._state)

    def vfo(self) -> int | None:
        return self._vfo

    def set(self, prop: str, value: str | int) -> None:
        self._state[prop] = str(value)
        if prop == VFO_PROPERTY:
            self._vfo = int(value)
            self.logger.info("DRY-RUN would tune VFO to %s Hz", value)

    def get(self, prop: str) -> None:
        pass
