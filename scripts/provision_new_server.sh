#!/usr/bin/env bash
# One-time idempotent provisioning for the new Matrix Alice server.
# Does NOT deploy the application and does NOT touch Caddy, DNS or any other
# service. Never prints secret values.
set -euo pipefail

VPS_NEW="${VPS_NEW:?укажите VPS_NEW=user@host}"
WORKSPACE_DIR="/home/developer/matrix-workspace"
SERVICE_DIR="/srv/services/matrix-alice"

echo "→ provisioning $VPS_NEW (idempotent; no secret values are printed)"

ssh "$VPS_NEW" bash -s -- "$WORKSPACE_DIR" "$SERVICE_DIR" "${BIND_ADDRESS:-127.0.0.1}" <<'REMOTE_PROVISION'
set -euo pipefail
workspace="$1"
service_dir="$2"
opencode_bind="$3"
secret_file="/root/.secrets/matrix-opencode-password"
opencode_env="/etc/matrix-opencode.env"
override_dir="/etc/systemd/system/opencode-serve.service.d"
override_file="$override_dir/override.conf"

# 1) Workspace used as OpenCode working directory.
if ! id developer >/dev/null 2>&1; then
  echo "ERROR: user 'developer' does not exist on the server" >&2
  exit 1
fi
if [ ! -d "$workspace" ]; then
  install -d -o developer -g developer -m 750 "$workspace"
  echo "  ✓ created workspace $workspace (developer:developer)"
else
  chown developer:developer "$workspace"
  echo "  ✓ workspace exists: $workspace"
fi

# 2) Stable OpenCode HTTP Basic password (never printed).
mkdir -p /root/.secrets
chmod 700 /root/.secrets
if [ ! -s "$secret_file" ]; then
  (
    umask 077
    if command -v openssl >/dev/null 2>&1; then
      openssl rand -hex 24 > "$secret_file"
    else
      python3 -c 'import secrets; print(secrets.token_hex(24))' > "$secret_file"
    fi
  )
  chmod 600 "$secret_file"
  echo "  ✓ generated OpenCode password secret ($secret_file)"
else
  chmod 600 "$secret_file"
  echo "  ✓ OpenCode password secret exists ($secret_file)"
fi

# 3) systemd environment drop-in for opencode-serve (mode 600, root only).
env_status="$(
  umask 077
  tmp_env="$(mktemp /etc/matrix-opencode.env.XXXXXX)"
  pw="$(cat "$secret_file")"
  printf 'OPENCODE_SERVER_PASSWORD=%s\n' "$pw" > "$tmp_env"
  chown root:root "$tmp_env"
  chmod 600 "$tmp_env"
  if [ -f "$opencode_env" ] && cmp -s "$tmp_env" "$opencode_env"; then
    rm -f "$tmp_env"
    echo unchanged
  else
    mv -f "$tmp_env" "$opencode_env"
    echo changed
  fi
)"
env_changed=0
if [ "$env_status" = "changed" ]; then
  env_changed=1
  echo "  ✓ wrote $opencode_env (mode 600)"
else
  echo "  ✓ $opencode_env up to date"
fi

# 4) systemd override making opencode-serve load the env file.
install -d -m 755 "$override_dir"
tmp_override="$(mktemp "$override_dir/.override.conf.XXXXXX")"
printf '[Service]\nEnvironmentFile=%s\n' "$opencode_env" > "$tmp_override"
chmod 644 "$tmp_override"
override_changed=0
if [ -f "$override_file" ] && cmp -s "$tmp_override" "$override_file"; then
  rm -f "$tmp_override"
  echo "  ✓ $override_file up to date"
else
  mv -f "$tmp_override" "$override_file"
  chown root:root "$override_file"
  chmod 644 "$override_file"
  override_changed=1
  echo "  ✓ installed $override_file"
fi

# 5) Restart opencode-serve only when configuration changed or it is down.
need_restart=0
if [ "$env_changed" = "1" ] || [ "$override_changed" = "1" ]; then
  need_restart=1
fi
if ! systemctl is-active --quiet opencode-serve; then
  need_restart=1
fi
if [ "$need_restart" = "1" ]; then
  systemctl daemon-reload
  systemctl restart opencode-serve
  sleep 2
fi
if ! systemctl is-active --quiet opencode-serve; then
  echo "ERROR: opencode-serve is not active after provisioning" >&2
  exit 1
fi
echo "  ✓ opencode-serve active with $opencode_env"

# 6) Verify HTTP Basic auth without exposing the password on the command line.
code="$(
  printf 'user = "opencode:%s"\n' "$(cat "$secret_file")" \
    | curl -sS -m 8 -K - -o /dev/null -w '%{http_code}' \
        "http://${opencode_bind}:4096/api/info" 2>/dev/null || true
)"
if [ "$code" = "200" ]; then
  echo "  ✓ OpenCode HTTP API auth ok (HTTP 200)"
else
  echo "ERROR: OpenCode HTTP API check failed (HTTP ${code:-no-response}); password not printed." >&2
  echo "       Check that opencode-serve loads OPENCODE_SERVER_PASSWORD from $opencode_env" >&2
  echo "       (if the installed OpenCode version does not support that variable, adjust manually)." >&2
  exit 1
fi

# 7) Service directories (never touch existing .env or data).
if ! id deploy >/dev/null 2>&1 || ! getent group devs >/dev/null 2>&1; then
  echo "ERROR: deploy user or devs group is missing on the server" >&2
  exit 1
fi
if [ ! -d "$service_dir" ]; then
  install -d -o deploy -g devs -m 2775 "$service_dir"
  echo "  ✓ created $service_dir (deploy:devs, 2775)"
else
  chown deploy:devs "$service_dir"
  chmod 2775 "$service_dir"
  echo "  ✓ $service_dir exists (ensured deploy:devs, 2775)"
fi
if [ ! -d "$service_dir/data" ]; then
  install -d -o deploy -g deploy -m 750 "$service_dir/data"
  echo "  ✓ created $service_dir/data (deploy:deploy, 750)"
else
  chown deploy:deploy "$service_dir/data"
  chmod 750 "$service_dir/data"
  echo "  ✓ $service_dir/data exists (ensured deploy:deploy, 750)"
fi
REMOTE_PROVISION

echo "✓ provisioning complete for $VPS_NEW"
