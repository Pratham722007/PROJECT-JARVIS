"""Allow running JARVIS via `python -m jarvis`."""

import sys

from jarvis.interfaces.cli import main

if __name__ == "__main__":
    sys.exit(main())
