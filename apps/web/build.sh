#!/usr/bin/env bash
# Build the Matrix site from Blood source into ./dist (or $1).
#
# Requirements:
#   - Blood 0.0.30 on PATH or at ~/.blood/bin/blood
#   - clang/LLVM for the native build
#   - network access once for `blood` to fetch blood-web at the pinned commit
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v blood >/dev/null 2>&1; then
  if [ -x "$HOME/.blood/bin/blood" ]; then
    export PATH="$HOME/.blood/bin:$PATH"
  else
    echo "matrix site: blood compiler not found." >&2
    echo "  install Blood 0.0.30: $HOME/.blood/bin/blood (or set PATH to include it)" >&2
    exit 1
  fi
fi

OUT_DIR="${1:-dist}"
if [ "$OUT_DIR" = "dist" ] && [ -n "${SITE_ORIGIN:-}" ]; then
  echo "matrix site: building with SITE_ORIGIN=$SITE_ORIGIN"
fi

mkdir -p .build

echo "==> building static site generator"
blood build app.main -o .build/site-builder --opt z

echo "==> generating $OUT_DIR/"
./.build/site-builder "$OUT_DIR"
