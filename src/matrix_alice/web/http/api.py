"""The token-protected API: devices, outside channels and outside events.

Nothing here is logged with its body: it can carry file contents.
"""

from __future__ import annotations

import hmac
import json
from ipaddress import ip_address
import threading
import time

from ... import __version__
from ...core.nodes import private_address
from ...integrations.http.terminal import CLI_PATH, CLI_STOP_PATH
from ...observability import log
from ...services.brain import BrainRequest
from ...services.nodes import NodeError

PREFIXES = ("/node/v1/", "/channel/v1/", "/events/v1", CLI_PATH)
MAX_BODY = 8 * 1024 * 1024
MAX_FAILURES = 10
FAILURE_WINDOW_SEC = 600.0
REPLY_WAIT_SEC = 120.0

_failures: dict[str, list] = {}
_lock = threading.Lock()


def _bearer(headers) -> str:
    kind, _, token = str(headers.get("Authorization") or "").partition(" ")
    return token.strip() if kind.lower() == "bearer" else ""


def _blocked(ip: str) -> bool:
    now = time.time()
    with _lock:
        recent = [t for t in _failures.get(ip, []) if now - t < FAILURE_WINDOW_SEC]
        _failures[ip] = recent
        return len(recent) >= MAX_FAILURES


def _failed(ip: str) -> None:
    with _lock:
        _failures.setdefault(ip, []).append(time.time())
        while len(_failures) > 1000:
            _failures.pop(next(iter(_failures)))


def local_only(ip: str, headers) -> bool:
    """From this machine, the home network or Tailscale, even through a proxy.

    A proxy on the way (``tailscale serve``, nginx) names who it passes on;
    every one of them must be private too.
    """
    if not private_address(ip) or headers.get("Forwarded"):
        return False
    passed = [
        part.strip()
        for name in ("X-Forwarded-For", "X-Real-IP")
        for part in str(headers.get(name) or "").split(",")
        if part.strip()
    ]
    return all(private_address(address) for address in passed)


def handle(application, path: str, headers, ip: str, read) -> tuple[int, dict]:
    """``(status, payload)``; ``read(limit)`` returns the request body."""
    settings = application.settings
    if _blocked(ip):
        return 429, {"error": "too many failed attempts"}
    try:
        length = int(headers.get("Content-Length") or 0)
    except ValueError:
        return 400, {"error": "bad length"}
    if length > MAX_BODY or length < 0:
        return 413, {"error": "too large"}

    if path in (CLI_PATH, CLI_STOP_PATH):
        if length > 32 * 1024:
            return 413, {"error": "too large"}
        return _cli(application, path, headers, ip, lambda: read(length))

    if path.startswith("/node/v1/"):
        nodes = getattr(application, "nodes", None)
        if nodes is None:
            return 404, {"error": "devices are off"}
        if not settings.nodes_allow_public and not local_only(ip, headers):
            return 403, {"error": "devices connect over the local network or Tailscale"}
        node = None
        if path != "/node/v1/register":
            node = nodes.authenticate(_bearer(headers))
            if node is None:
                _failed(ip)
                return 401, {"error": "unknown device"}
        data = _json(read(length))
        if data is None:
            return 400, {"error": "bad json"}
        if path == "/node/v1/register":
            try:
                token = nodes.register(
                    data.get("code"), str(data.get("name") or ""),
                    data.get("platform"), data.get("capabilities"),
                )
            except NodeError as exc:
                _failed(ip)
                return 403, {"error": str(exc)}
            return 200, {"token": token}
        if path == "/node/v1/poll":
            return 200, nodes.poll(
                node, capabilities=data.get("capabilities"), info=data.get("info"),
                running=data.get("running") or (), wait=data.get("wait") or 0,
            )
        if path == "/node/v1/result":
            accepted = nodes.result(
                node, data.get("job"), data.get("ok") is True,
                str(data.get("result") or ""), data.get("artifact"),
            )
            return 200, {"accepted": accepted}
        return 404, {"error": "unknown path"}

    # Channels and events of extensions and other programs of the owner.
    token = settings.api_token
    if not token:
        return 404, {"error": "API is off: set MATRIX_API_TOKEN"}
    if not hmac.compare_digest(_bearer(headers).encode(), token.encode()):
        _failed(ip)
        return 401, {"error": "bad token"}
    data = _json(read(length))
    if data is None:
        return 400, {"error": "bad json"}
    if path == "/events/v1":
        return _publish_event(application, data)
    if path == "/channel/v1/message":
        return _message(application, data)
    return 404, {"error": "unknown path"}


def _cli(application, path, headers, ip, read) -> tuple[int, dict]:
    try:
        loopback = ip_address(ip).is_loopback
    except ValueError:
        loopback = False
    forwarded = any(
        name in headers for name in ("Forwarded", "X-Forwarded-For", "X-Real-IP", "Origin")
    )
    if not loopback or forwarded:
        return 403, {"error": "the CLI API requires a direct loopback connection"}
    token = application.settings.cli_token
    terminal = getattr(application, "terminal", None)
    if not token or token == application.settings.api_token or terminal is None:
        return 404, {"error": "set a separate MATRIX_CLI_TOKEN on the server"}
    if not hmac.compare_digest(_bearer(headers).encode(), token.encode()):
        _failed(ip)
        return 401, {"error": "bad CLI token"}
    if headers.get("Transfer-Encoding"):
        return 400, {"error": "bad request framing"}
    data = _json(read())
    if data is None:
        return 400, {"error": "bad json"}
    verb = data.get("verb")
    if verb == "runtime.status":
        return 200, {"ok": True, "status": "running", "version": __version__}
    if path == CLI_STOP_PATH and verb == "runtime.stop":
        return 200, {"ok": True, "status": "stopping"}
    if verb in ("chat.cancel", "chat.new"):
        brain = getattr(application, "brain", None)
        if brain is None:
            return 503, {"error": "the agent is off"}
        if verb == "chat.cancel":
            return 200, {"ok": True, "cancelled": brain.cancel(terminal.owner())}
        brain.reset(terminal.owner())
        return 200, {"ok": True, "say": "new conversation"}
    if verb == "chat":
        args = data.get("args")
        if not isinstance(args, dict):
            return 400, {"error": "bad_request"}
        return _message(application, {"text": args.get("text")}, owner=terminal.owner(), channel="cli")
    if verb == "events.publish":
        args = data.get("args")
        if not isinstance(args, dict):
            return 400, {"error": "bad_request"}
        return _publish_event(application, args)
    try:
        return terminal.run(data)
    except Exception as exc:
        log("terminal action failed", type(exc).__name__)
        return 500, {"error": "failed"}


def _publish_event(application, data) -> tuple[int, dict]:
    autonomy = getattr(application, "autonomy", None)
    kind = str(data.get("type") or "").strip()[:60]
    if autonomy is None or not kind:
        return 400, {"error": "type is required"}
    number = autonomy.publish(
        f"api.{kind}", str(data.get("subject") or "")[:500], data.get("payload") or {},
        key=f"api:{data['key']}" if data.get("key") else "", source="api", untrusted=True,
    )
    return 200, {"id": number, "duplicate": not number}


def _json(raw: bytes) -> dict | None:
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _message(application, data, *, owner=None, channel="api") -> tuple[int, dict]:
    brain = getattr(application, "brain", None)
    text = str(data.get("text") or "").strip()[:8000]
    if brain is None or not brain.available:
        return 503, {"error": "the agent is off"}
    if not text:
        return 400, {"error": "text is required"}
    if owner is None:
        chat = brain.owner_chat()
        owner = f"tg:{chat}" if chat else "api:owner"
    done = threading.Event()
    replies: list = []

    def on_reply(reply):
        replies.append(reply)
        done.set()

    brain.submit(
        BrainRequest(
            user_id=owner,
            channel=channel, text=text, on_reply=on_reply,
            untrusted=data.get("untrusted") is True,
        )
    )
    if not done.wait(REPLY_WAIT_SEC):
        log("api reply timed out")
        return 504, {"error": "no reply yet"}
    reply = replies[0]
    return 200, {"text": reply.text, "needs_confirmation": reply.needs_confirmation}
