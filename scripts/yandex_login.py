#!/usr/bin/env python3
"""Compatibility wrapper for one-time Yandex QR login.

The implementation lives in ``matrix_alice.integrations.yandex.login``.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from matrix_alice.integrations.yandex.login import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
