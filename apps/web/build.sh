#!/usr/bin/env bash
# Build the Matrix site from Blood source into ./dist (or $1).
#
# Requirements:
#   - Blood 0.0.30 on PATH or at ~/.blood/bin/blood
#   - clang/LLVM with a wasm-ld linker (wasm-ld or wasm-ld-18) for the island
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

if [ -z "${BLOOD_WASM_LD:-}" ]; then
  for candidate in "$(command -v wasm-ld 2>/dev/null || true)" \
                   "$(command -v wasm-ld-18 2>/dev/null || true)" \
                   /usr/bin/wasm-ld-18 /usr/bin/wasm-ld; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      export BLOOD_WASM_LD="$candidate"
      break
    fi
  done
fi
if [ -z "${BLOOD_WASM_LD:-}" ] || [ ! -x "$BLOOD_WASM_LD" ]; then
  echo "matrix site: wasm-ld not found (install lld-18 or set BLOOD_WASM_LD=/path/to/wasm-ld)." >&2
  exit 1
fi

OUT_DIR="${1:-dist}"
if [ "$OUT_DIR" = "dist" ] && [ -n "${SITE_ORIGIN:-}" ]; then
  echo "matrix site: building with SITE_ORIGIN=$SITE_ORIGIN"
fi

mkdir -p .build

echo "==> building autonomy-governor island (wasm32-unknown-unknown, BLOOD_WASM_LD=$BLOOD_WASM_LD)"
BLOOD_WASM_LD="$BLOOD_WASM_LD" blood build features.autonomy_governor.bw_call \
  -o .build/autonomy.wasm \
  --emit cdylib \
  --target wasm32-unknown-unknown \
  --opt z --lto full

echo "==> building static site generator"
blood build app.main -o .build/site-builder --opt z

echo "==> generating $OUT_DIR/"
./.build/site-builder "$OUT_DIR" .build/autonomy.wasm
