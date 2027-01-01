#!/usr/bin/env bash
# Tail the webhook log, showing only the useful lines.
set -euo pipefail

VPS="${VPS:?укажите VPS=user@host}"
MODE="${1:-all}"

case "$MODE" in
  all)    PATTERN='session created|session deleted|answer|answer trigger sent|pull answer|Yandex command|TTS|progress|jev |agent failed|wait error|duplicate|cancelled' ;;
  raw)    PATTERN='.' ;;
  yandex) PATTERN='YandexDialogs|BODY' ;;
  *)      PATTERN="$MODE" ;;
esac

ssh "$VPS" "sudo -u deploy /srv/bin/svc logs matrix-alice -f 2>&1" \
  | grep --line-buffered -E "$PATTERN"
