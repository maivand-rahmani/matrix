#!/usr/bin/env bash
# Run the Matrix Alice unit test suite.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m unittest discover -s "$ROOT/tests" -t "$ROOT" -v "$@"
