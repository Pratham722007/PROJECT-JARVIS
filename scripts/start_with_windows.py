"""Switch "Start with Windows" on or off, like the JARVIS menu. Usage: on | off | status"""

from __future__ import annotations

import sys
from pathlib import Path

from jarvis.runtime.lifecycle import StartWithWindows


def main() -> int:
    wish = sys.argv[1] if len(sys.argv) == 2 else ""
    startup = StartWithWindows(Path(__file__).resolve().parents[1])
    if wish == "on":
        print(startup.enable())
    elif wish == "off":
        print(startup.disable())
    elif wish != "status":
        print("Usage: start_with_windows.py on | off | status")
        return 2
    print(f"Start with Windows is {'on' if startup.is_ours() else 'off'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
