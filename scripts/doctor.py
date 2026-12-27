"""Standalone system diagnostics runner for PROJECT JARVIS."""

from __future__ import annotations

import argparse
import json
import sys

from jarvis.core.config import load_config
from jarvis.diagnostics.health_check import format_report_text, report_to_dict, run_diagnostics


def main() -> int:
    parser = argparse.ArgumentParser(description="Run JARVIS system diagnostics.")
    parser.add_argument("--json", action="store_true", help="Output report as JSON.")
    args = parser.parse_args()

    config = load_config()
    checks = run_diagnostics(config)
    if args.json:
        print(json.dumps(report_to_dict(checks), indent=2))
    else:
        print(format_report_text(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
