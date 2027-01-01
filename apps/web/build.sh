#!/usr/bin/env bash
# Build the Matrix site from Blood source into ./dist (or $1).
#
# Requirements:
#   - Blood 0.0.30 on PATH or at ~/.blood/bin/blood
#   - wasm-ld (lld) for the documentation search island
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

for candidate in "${BLOOD_WASM_LD:-}" "$(command -v wasm-ld || true)" /usr/bin/wasm-ld-18; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then export BLOOD_WASM_LD="$candidate"; break; fi
done
mkdir -p .build

echo "==> building the search island (wasm32)"
blood build app.islands.bw_call -o .build/islands.wasm --emit cdylib \
  --target wasm32-unknown-unknown --opt z --lto full

echo "==> building static site generator"
blood build app.main -o .build/site-builder --opt z

echo "==> generating $OUT_DIR/"
./.build/site-builder "$OUT_DIR" .build/islands.wasm
