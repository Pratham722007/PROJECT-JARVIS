"""Top-level launcher entry point for JARVIS."""

from __future__ import annotations

import os
import sys

# For this program only: numpy otherwise reserves about 350 MiB that JARVIS never uses.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")


def _run() -> int:
    try:
        from jarvis.interfaces.cli import main
    except ModuleNotFoundError as exc:
        print(
            "[ERROR] The 'jarvis' package is not installed in this Python environment.\n"
            "Run: .\\.venv\\Scripts\\python.exe -m pip install "
            "--no-build-isolation --no-deps -e .\n"
            f"Details: {exc}",
            file=sys.stderr,
        )
        return 1
    return main()


if __name__ == "__main__":
    sys.exit(_run())
