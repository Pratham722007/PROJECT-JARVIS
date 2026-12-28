"""Consolidated Phase 3.5 verification entry point (offline-safe by default).

Default invocation runs NO microphone recording, NO downloads, and NO heavy LLM inference.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def _run(cmd: list[str]) -> int:
    print(f"\n>>> {' '.join(cmd)}")
    return subprocess.call(cmd, cwd=ROOT)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Consolidated JARVIS Phase 3.5 verification runner."
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "replay", "preflight", "conv", "controls", "voice", "ram"),
        default="offline",
        help="Verification mode (default: offline — zero mic, zero downloads, zero LLM).",
    )
    args = parser.parse_args()

    if args.mode == "offline":
        rc = _run([PY, "-m", "pytest", "-q"])
        rc |= _run([PY, "-m", "ruff", "check", "src", "tests", "scripts", "main.py"])
        rc |= _run([PY, "main.py", "--doctor"])
        return rc
    if args.mode == "replay":
        return _run([PY, "scripts/eval_voice_live.py", "--offline-demo"])
    if args.mode == "preflight":
        return _run([PY, "scripts/check_ollama.py"])
    if args.mode == "conv":
        return _run([PY, "scripts/eval_conversation_live.py", "--live"])
    if args.mode == "controls":
        return _run(
            [PY, "scripts/eval_voice_live.py", "--live", "--controls-only", "--language", "en"]
        )
    if args.mode == "voice":
        return _run([PY, "scripts/eval_voice_live.py", "--live", "--language", "en"])
    if args.mode == "ram":
        return _run([PY, "scripts/benchmark_memory_phase25.py"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
