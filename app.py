"""Compatibility launcher for Matrix Alice.

The implementation lives in ``src/matrix_alice``.  This file remains so
``python3 app.py`` (including the legacy systemd command) keeps working.
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from matrix_alice.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["serve"]))
