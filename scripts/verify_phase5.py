"""Consolidated Phase 5 / 5.1 verification harness (safe & noninteractive by default).

Never auto-confirms, never arms live control on startup, and never touches the
user's active desktop unless a supervised live mode is explicitly started.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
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


def test_browser_argv(exe: str, profile: Path) -> list[str]:
    """Command line for one throwaway window holding exactly fixture tabs A, B and C."""
    tabs = ROOT / "scripts" / "fixtures" / "tabs"
    return [
        exe, f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
        "--disable-sync", "--new-window",
        *((tabs / name).as_uri() for name in ("a.html", "b.html", "c.html")),
    ]


def _test_window_is_open() -> bool:
    """True when an unminimized browser window already holds exactly tabs A, B and C."""
    from jarvis.automation.browser import diagnose_browser_tab_strip
    from jarvis.automation.windows import enumerate_approved_windows

    return any(
        diagnose_browser_tab_strip(win).marker_classification == ("A", "B", "C")
        for app_id in ("chrome", "edge")
        for win in enumerate_approved_windows(app_id=app_id)
        if win.window_state != "minimized"
    )


def _open_test_browser() -> int:
    from jarvis.automation.catalog import resolve_trusted_executable

    if _test_window_is_open():
        print("A test window with tabs A, B and C is already open, so no new one was started.")
        return 0
    exe = resolve_trusted_executable("chrome") or resolve_trusted_executable("edge")
    if exe is None:
        print("[ERROR] Neither Chrome nor Edge was found.", file=sys.stderr)
        return 1
    profile = Path(tempfile.mkdtemp(prefix="jarvis_test_browser_"))
    subprocess.Popen(
        test_browser_argv(str(exe), profile), stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print("Opened a separate test window with tabs A, B and C. Your own browser is untouched.")
    print("Leave it open; the tab checks will point it out.")
    print(f"Temporary profile (safe to delete after closing the window): {profile}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="JARVIS Phase 5 / 5.1 verification runner.")
    parser.add_argument(
        "--mode",
        choices=(
            "offline",
            "doctor",
            "simulate",
            "preflight",
            "live-apps",
            "live-tabs",
            "live-audio",
            "voice-preview",
            "live-suite",
            "apps-only",
            "tabs-only",
            "retry-blocked",
            "open-test-browser",
        ),
        default="offline",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=None,
        help="Optional directory for timestamped reports (default: benchmarks/).",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Historical Phase 5.1 JSON report path for --mode retry-blocked.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview selected cases and write a dry-run report without arming live control.",
    )
    parser.add_argument(
        "--open-test-browser",
        action="store_true",
        help="First open a separate throwaway browser window with test tabs A, B and C.",
    )
    parser.add_argument(
        "--confirm-timeout",
        type=float,
        default=15.0,
        help="Per-action confirmation timeout in seconds (3-60, default: 15).",
    )
    parser.add_argument(
        "--include-skipped",
        action="store_true",
        help="Include SKIPPED cases when running --mode retry-blocked.",
    )
    parser.add_argument(
        "--include-cancelled",
        action="store_true",
        help="Include CANCELLED cases when running --mode retry-blocked.",
    )
    args = parser.parse_args()
    m = args.mode
    if m == "open-test-browser":
        return _open_test_browser()
    if m == "preflight":
        from jarvis.automation.live_suite import run_preflight

        run_preflight(ROOT)
        return 0
    if m in {"live-suite", "apps-only", "tabs-only", "retry-blocked"}:
        if args.open_test_browser and not args.dry_run and _open_test_browser() != 0:
            return 1
        from jarvis.automation.live_suite import run_live_suite

        try:
            report, _, _ = run_live_suite(
                ROOT,
                mode=m,
                report_dir=args.report_dir,
                source_report_path=args.report,
                dry_run=args.dry_run,
                confirm_timeout_s=args.confirm_timeout,
                include_skipped=args.include_skipped,
                include_cancelled=args.include_cancelled,
            )
        except ValueError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 2
        if report.failed:
            return 1
        # 3 = incomplete: blocked, cancelled, skipped, partial or unverified checks remain.
        return 0 if args.dry_run or report.passed == len(report.cases) else 3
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
