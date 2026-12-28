"""Consolidated Phase 5 verification harness (safe & noninteractive by default).

Never auto-confirms, never arms live control on startup, and never touches the
user's active desktop unless a supervised live mode is explicitly started.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from jarvis.automation.audio import read_battery_status
from jarvis.automation.catalog import discover_installed_apps
from jarvis.automation.controller import AutomationController

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def _run(cmd: list[str]) -> int:
    print(f"\n>>> {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=ROOT)


def _simulate_demo() -> int:
    ctrl = AutomationController()
    print("=== Phase 5 Simulation-Only Walkthrough (armed=False) ===")
    print(ctrl.status_text())
    print("\n" + ctrl.list_apps_text())
    print(f"\nBattery: {read_battery_status()}")
    for action, tgt, args in (
        ("open_application", "calculator", {}),
        ("focus_application", "chrome", {}),
        ("next_tab", "chrome", {}),
        ("select_tab", "chrome", {"tab_index": 3}),
        ("new_tab", "chrome", {}),
        ("volume_down", None, {}),
        ("show_desktop", None, {}),
        ("reopen_closed_tab", "chrome", {}),
    ):
        res = ctrl.propose(action, target_app=tgt, args=args, force_simulate=True)
        print(f"  - [{res.status.value}] {res.spoken_message}")
    return 0


def _live_instructions(mode: str) -> int:
    fixtures = ROOT / "scripts" / "fixtures" / "tabs"
    print(f"=== Supervised Phase 5 Interactive Guide ({mode}) ===")
    print("Launch JARVIS interactively: .\\run_jarvis.bat")
    if mode == "live-apps":
        print("1. Verify simulation default: Open Calculator")
        print("2. /control on")
        print("3. Open Calculator -> check preview -> /confirm <id>")
        print("4. Minimize Calculator -> /confirm <id> -> Restore Calculator -> /confirm <id>")
        print("5. /control off (returns to simulation)")
    elif mode == "live-tabs":
        print(f"Prepare a DISPOSABLE browser window with these 3 local HTML tabs:\n  {fixtures}")
        print("  (a.html, b.html, c.html)")
        print("1. /control on")
        print("2. /control target chrome   (or edge)")
        print("3. Next tab please -> /confirm <id>")
        print("4. Previous tab -> /confirm <id>")
        print("5. Switch to tab three -> /confirm <id>")
        print("6. Open a new tab -> /confirm <id>")
        print("7. /control off")
    elif mode == "live-audio":
        print("1. /control on")
        print("2. Decrease volume -> inspect starting % -> /confirm <id>")
        print("3. Increase volume -> /confirm <id> (restores starting %)")
        print("4. /control off")
    elif mode == "voice-preview":
        print("1. /tts on -> /voice -> /language en")
        print("2. /listen -> say 'Next tab please' (stays simulation while /control is off)")
        print("3. /listen -> say 'Next step please' (must clarify, never switch tabs!)")
        print("4. /listen -> say 'Say the words next tab' (must stay question!)")
        print("5. Optionally /control on -> /listen 'Open Calculator' -> typed /confirm <id>")
        print("6. /control off -> /tts off -> /text")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS Phase 5 verification runner.")
    parser.add_argument(
        "--mode",
        choices=(
            "offline",
            "doctor",
            "simulate",
            "live-apps",
            "live-tabs",
            "live-audio",
            "voice-preview",
        ),
        default="offline",
    )
    args = parser.parse_args()
    m = args.mode
    if m == "offline":
        rc = _run([PY, "-m", "pytest", "-q"])
        rc |= _run([PY, "-m", "ruff", "check", "src", "tests", "scripts", "main.py"])
        rc |= _run([PY, "main.py", "--doctor"])
        return rc
    if m == "doctor":
        return _run([PY, "main.py", "--doctor"])
    if m == "simulate":
        return _simulate_demo()
    print(f"Installed apps: {len([a for a in discover_installed_apps() if a['installed']])}")
    return _live_instructions(m)


if __name__ == "__main__":
    sys.exit(main())
