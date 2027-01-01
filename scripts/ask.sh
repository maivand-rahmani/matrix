#!/usr/bin/env bash
# Send a command straight to the webhook, bypassing Alice.
set -euo pipefail

VPS="${VPS:?укажите VPS=user@host}"
CMD="${*:-проверь сервер}"

payload=$(python3 -c 'import json,sys; print(json.dumps({"command": sys.argv[1]}))' "$CMD")

ssh "$VPS" "curl -sS -m 10 -X POST http://${BIND_ADDRESS:-127.0.0.1}:8080/test -H 'Content-Type: application/json' -d '$payload'"
echo
echo "→ watch the result with: scripts/logs.sh"
