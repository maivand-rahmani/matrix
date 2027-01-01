#!/usr/bin/env bash
# Pull a full snapshot of the live Matrix Alice stack from the VPS into backups/<date>/.
# Includes configs, units, code, secrets, and runtime state. Store securely.
set -euo pipefail

VPS="${VPS:?укажите VPS=user@host}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAMP="${1:-$(date +%Y-%m-%d_%H%M%S)}"
OUT="$ROOT/backups/$STAMP"

mkdir -p "$OUT"/{opt/matrix-alice,etc/caddy,etc/systemd,home-deploy/.config/opencode,root/.secrets,logs,state}

echo "→ backup to $OUT"

echo "  pulling files"
ssh "$VPS" 'tar -C /opt/matrix-alice -cf - .' | tar -C "$OUT/opt/matrix-alice" -xf - 2>/dev/null || true
scp -q "$VPS:/etc/caddy/Caddyfile" "$OUT/etc/caddy/Caddyfile" 2>/dev/null || true
scp -q "$VPS:/etc/systemd/system/caddy.service" "$OUT/etc/systemd/caddy.service" 2>/dev/null || true
scp -q "$VPS:/etc/systemd/system/matrix-alice.service" "$OUT/etc/systemd/matrix-alice.service" 2>/dev/null || true
scp -q "$VPS:/etc/systemd/system/opencode-serve.service" "$OUT/etc/systemd/opencode-serve.service" 2>/dev/null || true
scp -q "$VPS:/home/deploy/.config/opencode/service.json" "$OUT/home-deploy/.config/opencode/service.json" 2>/dev/null || true
scp -q "$VPS:/home/deploy/.config/opencode/cli.json" "$OUT/home-deploy/.config/opencode/cli.json" 2>/dev/null || true
scp -q "$VPS:/root/.secrets/opencode-deploy-password" "$OUT/root/.secrets/opencode-deploy-password" 2>/dev/null || true
scp -q "$VPS:/root/.secrets/opencode-go-api-key" "$OUT/root/.secrets/opencode-go-api-key" 2>/dev/null || true
scp -q "$VPS:/root/.secrets/yandex-x-token" "$OUT/root/.secrets/yandex-x-token" 2>/dev/null || true
scp -q "$VPS:/root/.secrets/jev-api-key" "$OUT/root/.secrets/jev-api-key" 2>/dev/null || true
scp -q "$VPS:/root/.secrets/homeassistant-token" "$OUT/root/.secrets/homeassistant-token" 2>/dev/null || true
ssh "$VPS" 'tail -n 500 /var/log/matrix-alice.log 2>/dev/null' > "$OUT/logs/matrix-alice.tail.log" || true

echo "  capturing state"
ssh "$VPS" '
set +e
echo "=== date ==="; date -Is
echo "=== host ==="; hostnamectl 2>/dev/null | head -20
echo "=== ip ==="; ip -4 -o addr show scope global
echo "=== units ==="; systemctl is-enabled caddy matrix-alice opencode-serve 2>&1
systemctl --no-pager -l status caddy matrix-alice opencode-serve 2>&1 | head -120
echo "=== opencode info ==="; curl -sS -m 5 http://100.64.0.10:65535/api/info 2>&1
echo "=== tailscale ==="; tailscale status 2>&1 | head -40
echo "=== versions ==="; /usr/local/bin/caddy version 2>&1; python3 --version 2>&1; opencode --version 2>&1 | head -5
echo "=== files ==="; ls -la /opt/matrix-alice /opt/matrix-alice/src /etc/caddy /root/.secrets 2>&1
' > "$OUT/state/vps-state.txt" 2>&1 || true

cat > "$OUT/MANIFEST.md" <<EOF
# Backup $STAMP

Pulled from VPS \`$VPS\` on $(date -Is).

## Contents
- \`opt/matrix-alice/\` — deployed package (\`src/matrix_alice/\`), compatibility \`app.py\`
- \`etc/caddy/Caddyfile\`, \`etc/systemd/\` — reverse proxy and service units
- \`home-deploy/.config/opencode/\` — OpenCode service config (includes password in service.json)
- \`root/.secrets/\` — OpenCode password, Yandex x-token and optional Jev/HA tokens (**sensitive**)
- \`logs/matrix-alice.tail.log\` — recent webhook log
- \`state/vps-state.txt\` — runtime status, versions, IPs, tailscale

## Restore (high level)
1. Copy units to \`/etc/systemd/system/\` and Caddyfile to \`/etc/caddy/\`.
2. Copy \`src/\` and \`app.py\` to \`/opt/matrix-alice/\`, secrets to \`/root/.secrets/\` (chmod 600).
3. Restore \`/home/deploy/.config/opencode/\` for user \`deploy\`.
4. \`systemctl daemon-reload && systemctl enable --now caddy matrix-alice opencode-serve\`.
5. Verify with \`scripts/status.sh\`.

Do not commit \`root/.secrets/\` or \`home-deploy/.config/opencode/service.json\` to a public repo.
EOF

echo "✓ backup complete: $OUT"
du -sh "$OUT" 2>/dev/null || true
