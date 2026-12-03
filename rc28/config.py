"""Configuration loading for the RC-28 / SDRconnect bridge."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "sdrconnect": {
        "url": "ws://127.0.0.1:5454",
        "device": "primary",
        "reconnect_interval_s": 2.0,
    },
    "device": {
        "serial": None,
        "invert_dial": False,
        "velocity_cap": 12,
    },
    "tuning": {
        "enabled": True,
        "steps_hz": [10, 100, 500, 1000, 2500, 5000, 9000, 10000, 12500, 25000, 100000],
        "default_step_hz": 1000,
        "flush_hz": 25,
        "fine_factor": 10,
        "min_hz": 1000,
        "max_hz": 2000000000,
        "max_pending_hz": 20000000,
        "center_offset_hz": 0,
    },
    "buttons": {
        "ptt": {"press": "mute_toggle"},
        "f1": {"press": "step_prev"},
        "f2": {"press": "step_next"},
    },
    # Off by default: other RC-28 apps may also drive the LEDs, and writes
    # from two applications would overwrite each other.
    "leds": {
        "enabled": False,
    },
    "modes": ["LSB", "USB", "CW", "AM", "NFM", "WFM"],
    "bands": [
        {"name": "160m", "hz": 1900000},
        {"name": "80m", "hz": 3700000},
        {"name": "60m", "hz": 5350000},
        {"name": "40m", "hz": 7100000},
        {"name": "30m", "hz": 10125000},
        {"name": "20m", "hz": 14200000},
        {"name": "17m", "hz": 18120000},
        {"name": "15m", "hz": 21250000},
        {"name": "12m", "hz": 24940000},
        {"name": "10m", "hz": 28500000},
        {"name": "6m", "hz": 50150000},
        {"name": "2m", "hz": 146520000},
        {"name": "70cm", "hz": 446000000},
    ],
    "status_interval_s": 60,
}


def _deep_merge(base: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _normalize_steps(data: dict) -> None:
    tuning = data["tuning"]
    steps = tuning.get("steps_hz") or DEFAULT_CONFIG["tuning"]["steps_hz"]
    cleaned: list[int] = []
    for value in steps:
        try:
            hz = int(value)
        except (TypeError, ValueError):
            continue
        if hz > 0 and hz not in cleaned:
            cleaned.append(hz)
    if not cleaned:
        cleaned = list(DEFAULT_CONFIG["tuning"]["steps_hz"])
    tuning["steps_hz"] = sorted(cleaned)

    default = tuning.get("default_step_hz")
    try:
        default = int(default)
    except (TypeError, ValueError):
        default = DEFAULT_CONFIG["tuning"]["default_step_hz"]
    if default not in tuning["steps_hz"]:
        default = min(tuning["steps_hz"], key=lambda hz: abs(hz - default))
    tuning["default_step_hz"] = default

    tuning["enabled"] = bool(tuning.get("enabled", True))
    tuning["flush_hz"] = max(1, min(60, int(tuning.get("flush_hz", 25))))
    tuning["fine_factor"] = max(1, int(tuning.get("fine_factor", 10)))
    tuning["velocity_cap"] = max(1, int(data["device"].get("velocity_cap", 12)))
    data["device"]["velocity_cap"] = tuning["velocity_cap"]


def _validate(data: dict) -> None:
    if not isinstance(data.get("sdrconnect"), dict):
        data["sdrconnect"] = copy.deepcopy(DEFAULT_CONFIG["sdrconnect"])
    if not isinstance(data.get("device"), dict):
        data["device"] = copy.deepcopy(DEFAULT_CONFIG["device"])
    if not isinstance(data.get("tuning"), dict):
        data["tuning"] = copy.deepcopy(DEFAULT_CONFIG["tuning"])
    if not isinstance(data.get("buttons"), dict):
        data["buttons"] = copy.deepcopy(DEFAULT_CONFIG["buttons"])
    if not isinstance(data.get("leds"), dict):
        data["leds"] = copy.deepcopy(DEFAULT_CONFIG["leds"])
    if not isinstance(data.get("bands"), list):
        data["bands"] = copy.deepcopy(DEFAULT_CONFIG["bands"])
    if not isinstance(data.get("modes"), list) or not data["modes"]:
        data["modes"] = copy.deepcopy(DEFAULT_CONFIG["modes"])

    _normalize_steps(data)


class Config:
    """Small helper around the nested configuration dictionary."""

    def __init__(self, data: dict[str, Any], path: Path | None = None) -> None:
        self.data = data
        self.path = Path(path) if path is not None else None

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save(self) -> None:
        if self.path is None:
            return
        self.path.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")


def load_config(path: str | Path) -> Config:
    """Load a JSON config, merging over defaults. Creates the file if missing."""
    config_path = Path(path)
    if config_path.exists():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read config {config_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError(f"Config {config_path} must contain a JSON object")
        data = _deep_merge(copy.deepcopy(DEFAULT_CONFIG), raw)
    else:
        data = copy.deepcopy(DEFAULT_CONFIG)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    _validate(data)
    return Config(data, config_path)
