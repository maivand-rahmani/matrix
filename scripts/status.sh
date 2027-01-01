#!/usr/bin/env bash
# Full health check of the Matrix Alice stack on the main server.
set -uo pipefail

VPS="${VPS:?укажите VPS=user@host}"
SECOND_SERVER="${SECOND_SERVER_SSH:-}"
PUBLIC_URL="${PUBLIC_URL:?укажите PUBLIC_URL=https://ваш-домен/}"
BIND_ADDRESS="${BIND_ADDRESS:-127.0.0.1}"
LOCAL_HEALTH_URL="${LOCAL_HEALTH_URL:-http://$BIND_ADDRESS:8080/}"
OPENCODE_URL="${OPENCODE_URL:-http://$BIND_ADDRESS:4096}"
fail=0

check() {
  local name="$1" result="$2"
  if [ "$result" = "ok" ]; then
    printf '  ✓ %s\n' "$name"
  else
    printf '  ✗ %s\n' "$name"
    fail=1
  fi
}

echo "Matrix Alice — health check"
echo

echo "Main server services:"
container=$(ssh "$VPS" 'docker ps --filter "name=svc-matrix-alice" --format "{{.Names}} {{.Status}}" 2>/dev/null | head -n 1') || container=""
if printf '%s' "$container" | grep -qE '^svc-matrix-alice.*\bUp\b' && ! printf '%s' "$container" | grep -qi 'unhealthy'; then
  check "matrix-alice container (${container})" ok
else
  check "matrix-alice container" "${container:-not running}"
fi

opencode_state=$(ssh "$VPS" 'systemctl is-active opencode-serve 2>/dev/null') || opencode_state=""
check "opencode-serve.service" "$([ "$opencode_state" = "active" ] && echo ok || echo "${opencode_state:-inactive}")"

echo
echo "Endpoints:"
health=$(ssh "$VPS" "curl -sS -m 5 '$LOCAL_HEALTH_URL' 2>/dev/null") || health=""
if printf '%s' "$health" | grep -q '"status": "ok"'; then
  check "webhook health ($LOCAL_HEALTH_URL)" ok
else
  check "webhook health ($LOCAL_HEALTH_URL)" "${health:-no response}"
fi
if printf '%s' "$health" | grep -q '"yandex_configured": true'; then
  check "yandex x-token configured" ok
else
  check "yandex x-token configured" "false"
fi
if printf '%s' "$health" | grep -q '"direct_configured": true'; then
  check "opencode go direct key configured" ok
else
  check "opencode go direct key configured" "false"
fi
for field in telegram_configured memory_enabled scheduler_running; do
  if printf '%s' "$health" | grep -q "\"$field\": true"; then
    printf '  ✓ %s\n' "$field"
  else
    printf '  – %s: false (optional)\n' "$field"
  fi
done

r=$(curl -sS -m 10 -o /dev/null -w "%{http_code}" "$PUBLIC_URL" 2>/dev/null) || r=""
check "https public ($PUBLIC_URL)" "$([ "$r" = "200" ] && echo ok || echo "${r:-no response}")"

r=$(ssh "$VPS" 'PW=$(cat /root/.secrets/matrix-opencode-password); curl -sS -m 5 -u "opencode:$PW" -o /dev/null -w "%{http_code}" '"$OPENCODE_URL"'/api/info 2>/dev/null') || r=""
check "opencode api ($OPENCODE_URL)" "$([ "$r" = "200" ] && echo ok || echo "${r:-no response}")"

session=$(ssh "$VPS" 'python3 - <<"PY" 2>/dev/null
import json
try:
    d=json.load(open("/srv/services/matrix-alice/data/yandex-session.json"))
except Exception:
    print("error")
else:
    print("ok" if d.get("csrf") and d.get("cookies") and d.get("device") else "incomplete")
PY' 2>/dev/null) || session=""
check "yandex session cache (cookies/csrf/device)" "$([ "$session" = "ok" ] && echo ok || echo "${session:-missing}")"

echo
if [ -n "$SECOND_SERVER" ]; then
echo "Second server (optional):"
second_host=$(ssh "$VPS" "sudo -u developer ssh -o BatchMode=yes -o ConnectTimeout=6 '$SECOND_SERVER' hostname 2>/dev/null") || second_host=""
if [ -n "$second_host" ]; then
  printf '  ✓ ssh %s (%s)\n' "$SECOND_SERVER" "$second_host"
else
  printf '  – ssh %s unreachable (optional)\n' "$SECOND_SERVER"
fi

echo
fi

echo
echo "Last agent runs:"
ssh "$VPS" 'timeout 15 sudo -u deploy /srv/bin/svc logs matrix-alice 2>&1 | grep -E "request timing|session created|direct answer|direct failed|answer|agent failed|answer trigger sent|pull answer" | tail -8' | sed 's/^/  /'

echo
if [ "$fail" -eq 0 ]; then
  echo "✓ all good"
else
  echo "✗ problems found — see docs/troubleshooting.md"
fi
exit "$fail"
