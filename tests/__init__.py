"""Test package for Matrix Alice."""

import os
import sys
from pathlib import Path

# The CLI reads the installation's .env by itself; a developer's must not leak into tests.
os.environ["MATRIX_ENV_FILE"] = ""

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
