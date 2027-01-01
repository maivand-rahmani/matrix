"""Talk to an MCP server started as a program: one short session per request.

The current protocol needs no handshake; older servers do, so when the probe
fails the classic ``initialize`` exchange is used.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time

from ... import __version__

PROTOCOL = "2026-07-28"
LEGACY_PROTOCOL = "2025-06-18"
PROBE_SEC = 5.0
MAX_MESSAGE_CHARS = 400_000
CLIENT = {"name": "matrix-alice", "version": __version__}


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, command: list, *, cwd: str = "", env: dict | None = None, timeout: float = 60.0):
        self.command = command
        self.cwd = cwd or None
        self.env = env
        self.timeout = timeout

    def list_tools(self) -> list[dict]:
        return self._session(lambda call: call("tools/list", {}).get("tools") or [])

    def call_tool(self, name: str, arguments: dict) -> str:
        def work(call):
            result = call("tools/call", {"name": name, "arguments": arguments})
            parts = [
                str(item.get("text")) if item.get("type") == "text" else f"[{item.get('type')}]"
                for item in result.get("content") or []
                if isinstance(item, dict)
            ]
            text = "\n".join(parts) or json.dumps(result.get("structuredContent") or {}, ensure_ascii=False)
            return f"Ошибка инструмента: {text}" if result.get("isError") else text

        return self._session(work)

    # -- the wire ---------------------------------------------------------

    def _session(self, work):
        try:
            process = subprocess.Popen(
                self.command, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", errors="replace",
            )
        except OSError as exc:
            raise McpError(f"MCP server not started: {exc}") from exc
        lines: queue.Queue = queue.Queue()

        def read():
            for line in process.stdout:
                if len(line) <= MAX_MESSAGE_CHARS:
                    lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        deadline = time.monotonic() + self.timeout
        number = [0]
        meta: dict = {}

        def send(message: dict) -> None:
            try:
                process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                process.stdin.flush()
            except OSError as exc:
                raise McpError("MCP server closed the connection") from exc

        def call(method: str, params: dict, wait: float = 0.0) -> dict:
            number[0] += 1
            ident = number[0]
            send({"id": ident, "method": method, "params": {**params, **meta}})
            until = min(deadline, time.monotonic() + wait) if wait else deadline
            while True:
                left = until - time.monotonic()
                if left <= 0:
                    raise McpError(f"{method}: no answer in time")
                try:
                    line = lines.get(timeout=left)
                except queue.Empty:
                    continue
                if line is None:
                    raise McpError("MCP server stopped")
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("method") and "id" in message:
                    send({"id": message["id"], "error": {"code": -32601, "message": "not supported"}})
                    continue
                if message.get("id") != ident:
                    continue
                if "error" in message:
                    raise McpError(str((message["error"] or {}).get("message") or "error")[:300])
                return message.get("result") or {}

        try:
            try:
                modern = {"_meta": {
                    "io.modelcontextprotocol/protocolVersion": PROTOCOL,
                    "io.modelcontextprotocol/clientInfo": CLIENT,
                    "io.modelcontextprotocol/clientCapabilities": {},
                }}
                meta.update(modern)
                call("server/discover", {}, PROBE_SEC)
            except McpError:
                if process.poll() is not None:
                    raise
                meta.clear()
                call("initialize", {"protocolVersion": LEGACY_PROTOCOL, "capabilities": {},
                                    "clientInfo": CLIENT})
                send({"method": "notifications/initialized"})
            return work(call)
        finally:
            try:
                process.stdin.close()
            except OSError:
                pass
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
