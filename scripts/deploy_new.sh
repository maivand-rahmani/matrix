#!/usr/bin/env bash
# Build and deploy Matrix Alice as a Docker Compose service on the new VPS.
# Files are uploaded as build context; remote .env and data/ are never
# overwritten by the upload and never printed.
set -euo pipefail

VPS_NEW="${VPS_NEW:-}"
DEPLOY_LOCAL="${DEPLOY_LOCAL:-0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REMOTE_ROOT="/srv/services/matrix-alice"

# The script normally connects over SSH. On the production host itself,
# explicitly opt in to running the same commands locally as root.
remote() {
  if [ "$DEPLOY_LOCAL" = "1" ]; then
    if [ "$#" -eq 1 ]; then
      bash -c "$1"
    else
      "$@"
    fi
  else
    ssh "$VPS_NEW" "$@"
  fi
}

if [ "$DEPLOY_LOCAL" != "0" ] && [ "$DEPLOY_LOCAL" != "1" ]; then
  echo "ERROR: DEPLOY_LOCAL must be 0 or 1" >&2
  exit 1
fi
if [ "$DEPLOY_LOCAL" = "1" ]; then
  if [ "$(id -u)" != "0" ]; then
    echo "ERROR: local deployment requires root (use sudo)" >&2
    exit 1
  fi
  if [ ! -f "$REMOTE_ROOT/compose.yaml" ] || [ ! -x /srv/bin/svc ]; then
    echo "ERROR: existing local matrix-alice service not found" >&2
    exit 1
  fi
fi

if [ "$DEPLOY_LOCAL" = "0" ] && [ -z "$VPS_NEW" ]; then
  echo "ERROR: set VPS_NEW=user@host, or DEPLOY_LOCAL=1 on the server itself" >&2
  exit 1
fi

echo "→ syntax check"
python3 -m compileall -q "$ROOT/src" "$ROOT/app.py"
echo "  ok"

if [ "${SKIP_TESTS:-0}" != "1" ]; then
  echo "→ tests"
  "$ROOT/scripts/test.sh" >/dev/null
  echo "  ok"
fi

echo "→ ensure remote directories exist"
remote bash -s -- "$REMOTE_ROOT" <<'REMOTE_PREP'
set -euo pipefail
root="$1"
if ! id deploy >/dev/null 2>&1 || ! getent group devs >/dev/null 2>&1; then
  echo "ERROR: deploy user or devs group missing; run scripts/provision_new_server.sh first" >&2
  exit 1
fi
if [ ! -d "$root" ]; then
  install -d -o deploy -g devs -m 2775 "$root"
  echo "  created $root"
else
  # Ensure group devs can traverse the service directory for `svc`.
  chown deploy:devs "$root"
  chmod 2775 "$root"
fi
if [ ! -d "$root/data" ]; then
  install -d -o deploy -g deploy -m 750 "$root/data"
  echo "  created $root/data"
else
  chown deploy:deploy "$root/data"
  chmod 750 "$root/data"
fi
REMOTE_PREP
echo "  ok"

echo "→ check remote .env"
if [ -n "${ENV_FILE:-}" ]; then
  if [ ! -f "$ENV_FILE" ]; then
    echo "ERROR: ENV_FILE=$ENV_FILE does not exist" >&2
    exit 1
  fi
  echo "  uploading ENV_FILE → $REMOTE_ROOT/.env (never printed)"
  remote "umask 077 && cat > '$REMOTE_ROOT/.env.tmp'" < "$ENV_FILE"
  remote "chown deploy:devs '$REMOTE_ROOT/.env.tmp' && chmod 600 '$REMOTE_ROOT/.env.tmp' && mv -f '$REMOTE_ROOT/.env.tmp' '$REMOTE_ROOT/.env'"
  echo "  ok"
elif remote "test -f '$REMOTE_ROOT/.env'"; then
  echo "  ok (existing .env preserved)"
else
  echo "ERROR: $VPS_NEW:$REMOTE_ROOT/.env is missing." >&2
  echo "       Create it first from deploy/docker/.env.example (owner deploy:devs, mode 600)," >&2
  echo "       or re-run with ENV_FILE=/path/to/local/.env." >&2
  exit 1
fi

# The published address lives in the server's .env. Without it the new
# compose file would listen on 127.0.0.1 only and a reverse proxy on another
# address would lose the service, so stop before changing anything.
BIND_ADDRESS="$(remote "sed -n 's/^BIND_ADDRESS=//p' '$REMOTE_ROOT/.env' | tail -n 1")"
if [ -z "$BIND_ADDRESS" ]; then
  echo "ERROR: add BIND_ADDRESS=<address the proxy connects to> to $REMOTE_ROOT/.env" >&2
  echo "       (127.0.0.1 if the proxy runs on the same host)" >&2
  exit 1
fi
TUNNEL_URL="http://$BIND_ADDRESS:8080/"

# The skill ID is no longer built into the code. Without it (or a user
# allowlist) every request from the speaker is refused, so stop here too.
env_value() { remote "sed -n 's/^$1=//p' '$REMOTE_ROOT/.env' | tail -n 1"; }
if [ -z "$(env_value WEBHOOK_SKILL_ID)" ] && [ -z "$(env_value WEBHOOK_USER_ALLOWLIST)" ]; then
  case "$(env_value WEBHOOK_VERIFY_SKILL_ID | tr '[:upper:]' '[:lower:]')" in
    0|false|no|off) ;;
    *)
      echo "ERROR: add WEBHOOK_SKILL_ID=<your Yandex Dialogs skill ID> to $REMOTE_ROOT/.env" >&2
      echo "       (without it Alice refuses every request)" >&2
      exit 1
      ;;
  esac
fi

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/matrix-alice-deploy.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT

cp "$ROOT/deploy/docker/Dockerfile" "$STAGE/Dockerfile"
cp "$ROOT/deploy/docker/compose.yaml" "$STAGE/compose.yaml"
cp "$ROOT/deploy/docker/.dockerignore" "$STAGE/.dockerignore"
cp "$ROOT/deploy/docker/.env.example" "$STAGE/matrix-alice.env.example"
cp "$ROOT/requirements.txt" "$ROOT/app.py" "$STAGE/"
mkdir -p "$STAGE/src"
COPYFILE_DISABLE=1 tar --no-xattrs \
  -C "$ROOT/src" --exclude='__pycache__' --exclude='*.pyc' \
  --exclude='*.pyo' --exclude='._*' --exclude='.DS_Store' -cf - . \
  | tar -C "$STAGE/src" -xf -

echo "→ upload build context ($REMOTE_ROOT)"
COPYFILE_DISABLE=1 tar --no-xattrs -C "$STAGE" -cf - . \
  | remote "tar --no-same-owner -C '$REMOTE_ROOT' -xf -"
remote bash -s -- "$REMOTE_ROOT" <<'REMOTE_FIXUP'
set -euo pipefail
root="$1"
# New code is here, so `matrix update` must not trust the old commit stamp.
rm -f "$root/.matrix-commit"
find "$root/src" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
find "$root" -maxdepth 2 -name '._*' -delete 2>/dev/null || true
# tar restores the staging dir mode; restore the service directory mode.
chown deploy:devs "$root"
chmod 2775 "$root"
chown -R deploy:devs "$root/src"
chown deploy:devs "$root/Dockerfile" "$root/compose.yaml" "$root/.dockerignore" \
  "$root/requirements.txt" "$root/app.py" "$root/matrix-alice.env.example"
chmod 644 "$root/Dockerfile" "$root/compose.yaml" "$root/.dockerignore" \
  "$root/requirements.txt" "$root/app.py" "$root/matrix-alice.env.example"
REMOTE_FIXUP
echo "  ok"

echo "→ svc up matrix-alice (build + start as deploy)"
if ! remote bash -s -- "$REMOTE_ROOT" <<'REMOTE_UP'
set -euo pipefail
root="$1"
# Docker Compose evaluates `.` relative to the process cwd; run from the
# service directory as deploy so it can stat the project directory.
sudo -u deploy bash -c "cd '$root' && exec /srv/bin/svc up matrix-alice"
REMOTE_UP
then
  echo "ERROR: svc up matrix-alice failed" >&2
  remote 'timeout 15 sudo -u deploy /srv/bin/svc logs matrix-alice 2>&1 | tail -n 80' || true
  exit 1
fi

echo "→ smoke check $TUNNEL_URL"
if ! remote bash -s -- "$TUNNEL_URL" <<'REMOTE_SMOKE'
set -euo pipefail
url="$1"
out=""
for _ in $(seq 1 10); do
  if out="$(curl -fsS -m 5 "$url" 2>/dev/null)"; then
    printf '%s\n' "$out"
    exit 0
  fi
  sleep 2
done
echo "ERROR: health check failed ($url, 10 attempts)" >&2
exit 1
REMOTE_SMOKE
then
  echo "ERROR: smoke check failed; last service logs:" >&2
  remote 'timeout 15 sudo -u deploy /srv/bin/svc logs matrix-alice 2>&1 | tail -n 80' || true
  exit 1
fi

if [ "$DEPLOY_LOCAL" = "1" ]; then
  echo "✓ deployed matrix-alice locally ($TUNNEL_URL)"
else
  echo "✓ deployed matrix-alice to $VPS_NEW ($TUNNEL_URL)"
fi
