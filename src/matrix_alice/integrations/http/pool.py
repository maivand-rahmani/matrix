"""Thread-safe keep-alive HTTP(S) connection pool using only the stdlib.

Every external integration (OpenCode, Jev, OpenCode Go) uses this pool so
TLS/TCP handshakes and DNS lookups are reused between requests.  Connections
are never shared concurrently: a caller borrows one from its origin queue and
returns it after the response has been read completely.
"""

from __future__ import annotations

import http.client
import json
import queue
import socket
import ssl
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

_STALE_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    BrokenPipeError,
    ConnectionResetError,
)


@dataclass(frozen=True)
class HttpResponse:
    """Minimal response object returned by :class:`HttpConnectionPool`."""

    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))


class _Origin:
    def __init__(self, scheme, host, port, max_per_host, ssl_context):
        self.scheme = scheme
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.connections: queue.LifoQueue = queue.LifoQueue(
            maxsize=max(1, int(max_per_host))
        )


class HttpConnectionPool:
    """Reusable HTTP/1.1 keep-alive connections keyed by origin."""

    def __init__(self, max_per_host: int = 6, default_timeout: float = 30.0):
        self.max_per_host = max_per_host
        self.default_timeout = default_timeout
        self._origins: dict[tuple[str, str, int], _Origin] = {}
        self._lock = threading.Lock()
        self._ssl_context = ssl.create_default_context()

    # --- origin / connection management --------------------------------

    def _origin(self, scheme: str, host: str, port: int) -> _Origin:
        key = (scheme, host, port)
        with self._lock:
            origin = self._origins.get(key)
            if origin is None:
                origin = _Origin(
                    scheme,
                    host,
                    port,
                    self.max_per_host,
                    self._ssl_context,
                )
                self._origins[key] = origin
            return origin

    def _new_connection(self, origin: _Origin, timeout: float):
        if origin.scheme == "https":
            conn = http.client.HTTPSConnection(
                origin.host,
                origin.port,
                timeout=timeout,
                context=origin.ssl_context,
            )
        else:
            conn = http.client.HTTPConnection(
                origin.host, origin.port, timeout=timeout
            )
        conn.connect()
        try:
            if conn.sock is not None:
                conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        return conn

    def _take(self, origin: _Origin, timeout: float):
        try:
            return origin.connections.get_nowait(), True
        except queue.Empty:
            return self._new_connection(origin, timeout), False

    def _release(self, origin: _Origin, conn) -> None:
        try:
            origin.connections.put_nowait(conn)
            return
        except queue.Full:
            pass
        self._close_connection(conn)

    @staticmethod
    def _close_connection(conn) -> None:
        try:
            conn.close()
        except Exception:
            pass

    @staticmethod
    def _parse_url(url: str):
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname
        if scheme not in ("http", "https") or not host:
            raise ValueError(f"unsupported URL: {url}")
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        return scheme, host, port, path

    # --- public API -----------------------------------------------------

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | str | None = None,
        timeout: float | None = None,
        retry_stale: bool = True,
    ) -> HttpResponse:
        """Perform one HTTP request, reusing a pooled connection when possible."""
        scheme, host, port, path = self._parse_url(url)
        origin = self._origin(scheme, host, port)
        timeout = self.default_timeout if timeout is None else timeout
        payload = body.encode("utf-8") if isinstance(body, str) else body
        req_headers = dict(headers or {})
        req_headers.setdefault("Connection", "keep-alive")

        attempts = 2 if retry_stale else 1
        for attempt in range(attempts):
            conn = None
            reused = False
            try:
                conn, reused = self._take(origin, timeout)
                if conn.sock is not None:
                    conn.sock.settimeout(timeout)
                conn.timeout = timeout
                conn.request(method, path, body=payload, headers=req_headers)
                resp = conn.getresponse()
                data = resp.read()
                status = resp.status
                resp_headers = {
                    key.lower(): value for key, value in resp.getheaders()
                }
                if (
                    resp.will_close
                    or resp_headers.get("connection", "").lower() == "close"
                ):
                    self._close_connection(conn)
                else:
                    self._release(origin, conn)
                return HttpResponse(status, resp_headers, data)
            except _STALE_ERRORS:
                if conn is not None:
                    self._close_connection(conn)
                if reused and attempt + 1 < attempts:
                    continue
                raise
            except Exception:
                if conn is not None:
                    self._close_connection(conn)
                raise
        raise RuntimeError("HTTP request failed")

    def stream(
        self,
        method: str,
        url: str,
        on_line,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Like :meth:`request`, but pass a 200 body to ``on_line`` as it comes.

        The returned body is empty then; an error body is returned whole.
        """
        scheme, host, port, path = self._parse_url(url)
        origin = self._origin(scheme, host, port)
        timeout = self.default_timeout if timeout is None else timeout
        payload = body.encode("utf-8") if isinstance(body, str) else body
        req_headers = dict(headers or {})
        req_headers.setdefault("Connection", "keep-alive")
        for attempt in range(2):
            conn, reused = self._take(origin, timeout)
            try:
                if conn.sock is not None:
                    conn.sock.settimeout(timeout)
                conn.timeout = timeout
                conn.request(method, path, body=payload, headers=req_headers)
                resp = conn.getresponse()
            except _STALE_ERRORS:
                self._close_connection(conn)
                if reused and attempt == 0:
                    continue
                raise
            except Exception:
                self._close_connection(conn)
                raise
            try:
                resp_headers = {k.lower(): v for k, v in resp.getheaders()}
                data = b""
                if resp.status == 200:
                    while line := resp.readline():
                        on_line(line)
                    # Python 3.10 only frees the connection for reuse after read().
                    resp.read()
                else:
                    data = resp.read()
            except Exception:
                self._close_connection(conn)
                raise
            if resp.will_close:
                self._close_connection(conn)
            else:
                self._release(origin, conn)
            return HttpResponse(resp.status, resp_headers, data)
        raise RuntimeError("HTTP request failed")

    def warm(self, url: str, count: int = 1, timeout: float = 5.0) -> None:
        """Open TCP/TLS connections ahead of time and keep them in the pool."""
        scheme, host, port, _ = self._parse_url(url)
        origin = self._origin(scheme, host, port)
        for _ in range(max(0, int(count))):
            conn = None
            try:
                conn = self._new_connection(origin, timeout)
                if conn.sock is not None:
                    conn.sock.settimeout(self.default_timeout)
                self._release(origin, conn)
            except Exception:
                if conn is not None:
                    self._close_connection(conn)
                break

    def close(self) -> None:
        with self._lock:
            origins = list(self._origins.values())
            self._origins.clear()
        for origin in origins:
            while True:
                try:
                    conn = origin.connections.get_nowait()
                except queue.Empty:
                    break
                self._close_connection(conn)
