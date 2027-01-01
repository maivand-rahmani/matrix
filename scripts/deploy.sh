#!/usr/bin/env bash
# Deploy the Matrix Alice package and webhook to the VPS.
set -euo pipefail

DEPLOY_LOCAL="${DEPLOY_LOCAL:-0}"
if [ "$DEPLOY_LOCAL" = "1" ]; then
  # On the server itself (`matrix update`): the same steps without SSH.
  if [ "$(id -u)" != "0" ]; then
    echo "ERROR: local deployment requires root (use sudo)" >&2
    exit 1
  fi
  VPS=local
  ssh() { shift; if [ "$#" -eq 1 ]; then bash -c "$1"; else "$@"; fi; }
  scp() { if [ "$1" = "-q" ]; then shift; fi; cp -- "$1" "${2#*:}"; }
else
  VPS="${VPS:?укажите VPS=user@host}"
fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
REMOTE_ROOT="/opt/matrix-alice"
BACKUP_ROOT="/root/matrix-alice-backups"
BACKUP_DIR="$BACKUP_ROOT/$STAMP"
KEEP_BACKUPS="${KEEP_BACKUPS:-5}"

echo "→ syntax check"
python3 -m compileall -q "$ROOT/src" "$ROOT/app.py"
echo "  ok"

if [ "${SKIP_TESTS:-0}" != "1" ]; then
  echo "→ tests"
  "$ROOT/scripts/test.sh" >/dev/null
  echo "  ok"
fi

echo "→ pre-deploy backup on VPS ($BACKUP_DIR)"
ssh "$VPS" bash -s -- "$REMOTE_ROOT" "$BACKUP_DIR" "$KEEP_BACKUPS" <<'REMOTE_BACKUP'
set -euo pipefail
opt="$1"
backup="$2"
keep="$3"
backup_root="$(dirname "$backup")"

items=()
if [ -d "$opt/src" ]; then items+=(src); fi
if [ -f "$opt/app.py" ]; then items+=(app.py); fi
if [ "${#items[@]}" -gt 0 ]; then
  mkdir -p "$backup"
  tar -C "$opt" -cf "$backup/code.tar" "${items[@]}"
  echo "  saved ${items[*]} → $backup/code.tar"
else
  echo "  nothing to back up (no $opt/src or $opt/app.py yet)"
fi

# Keep only the newest $keep backups (names are sortable timestamps).
shopt -s nullglob
entries=("$backup_root"/*/)
count="${#entries[@]}"
if [ "$count" -gt "$keep" ]; then
  for ((i = 0; i < count - keep; i++)); do
    rm -rf -- "${entries[$i]}"
  done
fi
REMOTE_BACKUP
echo "  ok"

echo "→ upload package + compatibility app.py"
# New code is coming, so `matrix update` must not trust the old commit stamp.
ssh "$VPS" "mkdir -p $REMOTE_ROOT/src && rm -f $REMOTE_ROOT/.matrix-commit"
COPYFILE_DISABLE=1 tar --no-xattrs -C "$ROOT" -cf - \
  --exclude='*/__pycache__' --exclude='*.pyc' src app.py \
  | ssh "$VPS" 'tar -C /opt/matrix-alice -xf -'
# Remove pre-refactor root modules and macOS resource-fork artifacts.
ssh "$VPS" 'rm -f /opt/matrix-alice/yandex_quasar.py /opt/matrix-alice/oc_probe.py; rm -rf /opt/matrix-alice/__pycache__; find /opt/matrix-alice -name "._*" -delete; find /opt/matrix-alice/src -name __pycache__ -type d -prune -exec rm -rf {} +'

echo "→ upload env example"
# Only the example is copied; /etc/matrix-alice.env is never touched by deploy.
scp -q "$ROOT/deploy/matrix-alice.env.example" "$VPS:$REMOTE_ROOT/matrix-alice.env.example"

echo "→ upload systemd units"
scp -q "$ROOT/deploy/matrix-alice.service" "$VPS:/etc/systemd/system/matrix-alice.service"
scp -q "$ROOT/deploy/opencode-serve.service" "$VPS:/etc/systemd/system/opencode-serve.service"

echo "→ restart matrix-alice + smoke test"
if ! ssh "$VPS" bash -s -- "$REMOTE_ROOT" "$BACKUP_DIR" <<'REMOTE_RESTART'
set -euo pipefail
opt="$1"
backup="$2"
smoke_url="http://127.0.0.1:8080/"

smoke() {
  local out
  for _ in 1 2 3 4 5; do
    if out="$(curl -fsS -m 5 "$smoke_url" 2>/dev/null)"; then
      printf '%s\n' "$out"
      return 0
    fi
    sleep 1
  done
  return 1
}

rollback() {
  if [ -f "$backup/code.tar" ]; then
    echo "  restoring code from $backup/code.tar" >&2
    rm -rf -- "$opt/src"
    tar -C "$opt" -xf "$backup/code.tar"
  else
    echo "  no backup archive at $backup/code.tar; code not restored" >&2
  fi
  systemctl daemon-reload || true
  systemctl restart matrix-alice || true
  if smoke >/dev/null; then
    echo "  rollback smoke check ok" >&2
  else
    echo "  rollback smoke check FAILED" >&2
  fi
}

systemctl daemon-reload
if ! systemctl restart matrix-alice; then
  echo "ERROR: systemctl restart matrix-alice failed" >&2
  rollback
  exit 1
fi

active=0
for _ in 1 2 3 4 5; do
  if systemctl is-active --quiet matrix-alice; then
    active=1
    break
  fi
  sleep 1
done
if [ "$active" != "1" ]; then
  echo "ERROR: matrix-alice is not active after restart" >&2
  rollback
  exit 1
fi

if ! smoke; then
  echo "ERROR: smoke test failed ($smoke_url, 5 attempts)" >&2
  rollback
  exit 1
fi
REMOTE_RESTART
then
  echo "✗ deploy failed: restart or smoke test failed; previous version restored on VPS (if backup existed)" >&2
  exit 1
fi

echo "✓ deployed (backup: $BACKUP_DIR)"
