"""Command line entry point: python -m rc28"""

from __future__ import annotations

import argparse
import fcntl
import logging
import sys
from pathlib import Path

from . import __version__
from .app import App
from .config import load_config
from .device import PRODUCT_ID, VENDOR_ID, RC28Device
from .tuner import format_hz

LOGGER_NAME = "rc28"


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rc28",
        description=(
            "Use an Icom RC-28 remote encoder to tune SDRplay SDRconnect "
            "through its WebSocket API."
        ),
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="config file (default: config.json next to this project)",
    )
    parser.add_argument("--url", help="SDRconnect WebSocket URL (default from config)")
    parser.add_argument(
        "--step",
        type=int,
        metavar="HZ",
        help="initial tuning step in Hz (e.g. 1000)",
    )
    parser.add_argument(
        "--serial",
        metavar="SERIAL",
        help="RC-28 serial number, if more than one is connected",
    )
    led_group = parser.add_mutually_exclusive_group()
    led_group.add_argument(
        "--leds",
        action="store_true",
        help="drive the RC-28 LEDs even if disabled in config",
    )
    led_group.add_argument("--no-leds", action="store_true", help="never drive the RC-28 LEDs")
    parser.add_argument(
        "--no-tune",
        action="store_true",
        help="ignore the dial (use when another app tunes SDRconnect from the same RC-28)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="run without SDRconnect and only log what would be tuned",
    )
    parser.add_argument("--list-devices", action="store_true", help="list connected RC-28s")
    parser.add_argument("-v", "--verbose", action="store_true", help="log every HID report")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _acquire_instance_lock():
    """Return an open, locked file handle, or None if another instance runs."""
    lock_path = _project_root() / ".rc28.lock"
    try:
        handle = lock_path.open("w")
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return handle


def _configure_logging(verbose: bool) -> None:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
        )
        logger.addHandler(handler)


def _list_devices() -> int:
    devices = RC28Device.enumerate()
    if not devices:
        print(f"No RC-28 found (USB {VENDOR_ID:04x}:{PRODUCT_ID:04x}).")
        return 1
    seen: set = set()
    for info in devices:
        path = info.get("path")
        if path in seen:
            continue
        seen.add(path)
        shown_path = path.hex() if isinstance(path, bytes) else path
        print(
            f"{info.get('serial_number', '?')}  path={shown_path}  "
            f"usage_page=0x{int(info.get('usage_page', 0)):04x}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.list_devices:
        return _list_devices()

    config_path = Path(args.config) if args.config else _project_root() / "config.json"
    try:
        config = load_config(config_path)
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.url:
        config.set("sdrconnect.url", args.url)
    if args.serial:
        config.set("device.serial", args.serial)
    if args.step:
        if args.step <= 0:
            print("--step must be a positive number of Hz", file=sys.stderr)
            return 2
        steps = config.get("tuning.steps_hz")
        if args.step not in steps:
            config.set("tuning.steps_hz", sorted(set(steps + [args.step])))
        config.set("tuning.default_step_hz", args.step)
    if args.no_tune:
        config.set("tuning.enabled", False)

    lock = _acquire_instance_lock()
    if lock is None:
        print("Another rc28 instance is already running.", file=sys.stderr)
        return 3

    _configure_logging(args.verbose)
    logger = logging.getLogger(LOGGER_NAME)

    app = App(
        config,
        logger,
        dry_run=args.dry_run,
        no_leds=args.no_leds,
        force_leds=args.leds,
        verbose=args.verbose,
    )

    logger.info("Initial step: %s", format_hz(config.get("tuning.default_step_hz")))
    logger.info("Config: %s", config.path)

    return app.run()
