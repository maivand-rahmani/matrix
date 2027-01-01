#!/usr/bin/env bash
# Vercel build entry point (see ../vercel.json here and /vercel.json at the repo root).
#
# Vercel's build image does not ship the Blood compiler. The repository commits
# the static output in apps/web/dist, produced by `apps/web/build.sh` from Blood source.
# By default this script keeps that artifact and lets Vercel deploy it.
#
# To recompile Blood during a Vercel build (for example on a custom build image
# with Blood 0.0.30 and wasm-ld), set MATRIX_SITE_REBUILD=1. The compiler must
# be on PATH or at ~/.blood/bin/blood.
set -euo pipefail

cd "$(dirname "$0")/.."

if [ "${MATRIX_SITE_REBUILD:-0}" != "1" ] && [ -f dist/index.html ]; then
  echo "matrix site: using committed apps/web/dist (Blood static build artifact)"
  echo "matrix site: set MATRIX_SITE_REBUILD=1 with a Blood toolchain to rebuild on Vercel"
  exit 0
fi

if ! command -v blood >/dev/null 2>&1 && [ ! -x "$HOME/.blood/bin/blood" ]; then
  echo "matrix site: cannot rebuild: Blood compiler not found." >&2
  echo "  Either commit apps/web/dist or use a Vercel build environment with Blood 0.0.30 and wasm-ld." >&2
  exit 1
fi

exec ./build.sh dist
