"""Client transport for the local Matrix owner API."""

from __future__ import annotations

import http.client
import json

CLI_PATH = "/cli/v1"
CLI_STOP_PATH = "/cli/v1/stop"


def request(port: int, token: str, verb: str, args: dict) -> tuple[int, dict]:
    path = CLI_STOP_PATH if verb == "runtime.stop" else CLI_PATH
    body = json.dumps({"verb": verb, "args": args}, allow_nan=False).encode()
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=130)
    try:
        client.request("POST", path, body=body, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        })
        response = client.getresponse()
        payload = json.loads(response.read())
        if not isinstance(payload, dict):
            raise ValueError("the response was not a JSON object")
        return response.status, payload
    finally:
        client.close()
