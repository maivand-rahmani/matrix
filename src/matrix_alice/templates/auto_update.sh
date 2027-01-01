#!/usr/bin/env bash
# Manage automatic updates of the Matrix server on this computer.
#
#   bash auto_update.sh on|off|status|run
#
# `matrix update auto` runs it here and `matrix update main auto` sends it over
# SSH. It keeps its own clone of Matrix, so the server needs no checkout, and
# leaves the work to the Python code in that clone.
#
# MATRIX_AUTO_HOME          where the clone and the updater's memory live
# MATRIX_REPO, MATRIX_REF   where the code comes from
set -euo pipefail

ACTION="${1:-status}"
REPO="${MATRIX_REPO:-https://github.com/maivand-rahmani/matrix.git}"
REF="${MATRIX_REF:-main}"

die() {
  printf 'error: %s\n' "$1" >&2
  [ -z "${2:-}" ] || printf '  try: %s\n' "$2" >&2
  exit 1
}

if [ "$(id -u)" = 0 ]; then
  HOME_DIR="${MATRIX_AUTO_HOME:-/var/lib/matrix-auto-update}"
else
  HOME_DIR="${MATRIX_AUTO_HOME:-$HOME/.local/share/matrix-auto-update}"
fi
CLONE="$HOME_DIR/repo"

if [ ! -d "$CLONE/.git" ] && [ "$ACTION" != on ]; then
  if [ "${MATRIX_JSON:-}" = 1 ]; then
    printf '{"enabled":false}\n'
  else
    printf 'Automatic updates of the server are off.\n  Turn them on: matrix update main auto on\n'
  fi
  exit 0
fi

command -v git >/dev/null 2>&1 || die "git is not installed on $(uname -n)" "install git and run again"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null ||
  die "automatic updates need Python 3.10 or newer on $(uname -n)" "install it and run again"

if [ "$ACTION" = on ]; then
  mkdir -p "$HOME_DIR"
  [ -d "$CLONE/.git" ] || git clone --quiet --branch "$REF" "$REPO" "$CLONE" ||
    die "could not download Matrix" "check this server's network access"
  git -C "$CLONE" fetch --quiet origin "$REF" || die "could not download Matrix"
  git -C "$CLONE" checkout --quiet --detach FETCH_HEAD
fi

[ -f "$CLONE/src/matrix_alice/services/updates/server.py" ] ||
  die "the $REF branch has no automatic updater yet" "update it first: matrix update main"

exec env PYTHONPATH="$CLONE/src" MATRIX_AUTO_HOME="$HOME_DIR" \
  python3 -m matrix_alice update auto "$ACTION" --server
