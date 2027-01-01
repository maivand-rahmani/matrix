"""Debug the OpenCode API used by Matrix Alice.

Run on the VPS (or any host with the secret available):
    PYTHONPATH=/opt/matrix-alice/src python3 scripts/oc_probe.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from matrix_alice.config import load_settings  # noqa: E402
from matrix_alice.integrations.llm.opencode import OpenCodeClient  # noqa: E402
from matrix_alice.observability import read_secret  # noqa: E402


def main():
    settings = load_settings()
    password = read_secret(settings.opencode_password_path)
    client = OpenCodeClient(
        settings.opencode_base_url,
        settings.opencode_user,
        password,
        default_timeout=settings.agent_timeout,
    )
    sid = client.create_session("oc-probe", settings.opencode_dir)
    print("sid:", sid)

    status, response = client.prompt(
        sid, "Reply exactly: OC-PROBE-OK. Do not use any tools."
    )
    print("prompt:", status, json.dumps(response, ensure_ascii=False)[:400])

    try:
        status, response = client.wait(sid)
        print("wait:", status, json.dumps(response, ensure_ascii=False)[:400])
    except Exception as exc:
        print("wait failed:", exc)

    messages = client.list_messages(sid, limit=4)
    print("messages:", json.dumps(messages, ensure_ascii=False)[:2500])


if __name__ == "__main__":
    main()
