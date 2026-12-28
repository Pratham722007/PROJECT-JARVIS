"""Enumerate Windows microphone input devices without recording audio."""

from __future__ import annotations

import argparse
import sys

from jarvis.core.config import load_config
from jarvis.speech.microphone import (
    format_device_list,
    is_sounddevice_available,
    list_input_devices,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect available microphone input devices (no audio recorded)."
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Optional device index or substring to highlight.",
    )
    args = parser.parse_args()

    if not is_sounddevice_available():
        print("[UNAVAILABLE] sounddevice is not installed in .venv.")
        print("Install with: .\\.venv\\Scripts\\python.exe -m pip install sounddevice numpy")
        return 1

    config = load_config()
    selected = args.device if args.device is not None else config.speech.device
    try:
        devices = list_input_devices(selected_device=selected)
    except Exception as exc:
        print(f"[ERROR] Failed querying input devices: {exc}")
        return 1

    print(format_device_list(devices))
    return 0 if devices else 2


if __name__ == "__main__":
    sys.exit(main())
