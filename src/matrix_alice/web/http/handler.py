"""Threaded HTTP handler for Yandex Dialogs webhook and debug endpoints."""

from __future__ import annotations

import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

from ...core.dialogue.voice_markup import build_tts
from ...observability import get_trace_id, log, trace_scope
from ...services.miniapp import service as miniapp
from ..yandex import CORS, parse_yandex_request, yandex_response_payload
from . import api


class MatrixAliceHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    @property
    def application(self):
        return self.server.application

    def _log(self, method, raw):
        log(method, self.path)
        for k, v in self.headers.items():
            log("  H", k, v)
        if raw:
            log("  BODY", raw.decode("utf-8", errors="replace"))

    def _respond(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in CORS.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _say(self, text, end=False, *, tts="", buttons=()):
        self._respond(
            yandex_response_payload(text, end_session=end, tts=tts, buttons=buttons)
        )

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(n) if n > 0 else b""

    def _audit_denial(self, action, reason, *, status=None):
        audit = getattr(self.application, "audit", None)
        if audit is None:
            return
        recorder = getattr(audit, "record_denial", None)
        if not callable(recorder):
            record = getattr(audit, "record", None)
            if not callable(record):
                return
            try:
                record(
                    action,
                    channel="http",
                    risk="webhook",
                    decision="denied",
                    summary=str(reason or ""),
                    trace_id=get_trace_id(),
                )
            except Exception as exc:
                log("audit denial failed", repr(exc))
            return
        try:
            recorder(
                action,
                reason=str(reason or ""),
                channel="http",
                risk="webhook",
                detail={"status": status},
                trace_id=get_trace_id(),
            )
        except Exception as exc:
            log("audit denial failed", repr(exc))

    def _guard_debug(self) -> bool:
        guard = getattr(self.application, "guard", None)
        if guard is None:
            return True
        result = guard.check_debug(self.headers)
        if not result.allowed:
            log("debug endpoint denied", result.reason)
            self._audit_denial(
                "debug_endpoint_denied", result.reason, status=result.status
            )
            self._respond({"error": result.error}, result.status)
            return False
        return True

    def do_OPTIONS(self):
        self._log("OPTIONS", b"")
        self._respond({"status": "ok"})

    @staticmethod
    def _safe_call(obj, names):
        for name in names:
            fn = getattr(obj, name, None)
            if callable(fn):
                try:
                    result = fn()
                except Exception:
                    continue
                if result is not None:
                    return result
        return None

    def _providers_health(self):
        app = self.application
        providers = {}
        for name, attr in (
            ("opencode", "opencode"),
            ("opencode_go", "opencode_go"),
            ("direct", "direct"),
            ("yandex", "yandex"),
        ):
            obj = getattr(app, attr, None)
            if obj is None:
                continue
            state = self._safe_call(
                obj, ("provider_state", "health", "circuit_state")
            )
            if isinstance(state, dict):
                providers[name] = state
            else:
                info = {}
                for key in ("available", "model", "base_url"):
                    if hasattr(obj, key):
                        info[key] = getattr(obj, key)
                if info:
                    providers[name] = info
        if not providers:
            if hasattr(app, "direct_available"):
                providers["direct"] = {
                    "available": bool(getattr(app, "direct_available", False))
                }
            if hasattr(app, "yandex_available"):
                providers["yandex"] = {
                    "available": bool(getattr(app, "yandex_available", False))
                }
        return providers

    def _health_payload(self):
        app = self.application
        components = {}
        if any(hasattr(app, name) for name in ("db", "stores")):
            storage_ready = bool(
                getattr(app, "db", None) is not None
                or getattr(app, "stores", None)
            )
            components["storage"] = {
                "status": "ok" if storage_ready else "degraded",
                "ready": storage_ready,
            }
        if any(hasattr(app, name) for name in ("memory", "memory_enabled")):
            memory_enabled = bool(getattr(app, "memory_enabled", False))
            components["memory"] = {
                "status": "ok" if memory_enabled else "disabled",
                "enabled": memory_enabled,
            }
        if any(hasattr(app, name) for name in ("metrics", "metrics_enabled")):
            metrics_enabled = bool(getattr(app, "metrics_enabled", False))
            components["metrics"] = {
                "status": "ok" if metrics_enabled else "disabled",
                "enabled": metrics_enabled,
            }
        if hasattr(app, "scheduler_running"):
            running = bool(getattr(app, "scheduler_running", False))
            components["scheduler"] = {
                "status": "ok" if running else "idle",
                "running": running,
            }
        if hasattr(app, "telegram_available"):
            configured = bool(getattr(app, "telegram_available", False))
            telegram_info = {
                "status": "ok" if configured else "disabled",
                "configured": configured,
            }
            channel = getattr(app, "telegram_channel", None)
            if channel is not None:
                try:
                    telegram_info["bot_configured"] = bool(
                        getattr(channel, "bot_configured", False)
                    )
                except Exception:
                    pass
            policy = getattr(app, "telegram_policy", None)
            if policy is not None:
                try:
                    telegram_info["access_mode"] = str(
                        getattr(policy, "access_mode", "") or ""
                    )
                except Exception:
                    pass
            alerts = getattr(app, "telegram_alerts", None)
            if alerts is not None and callable(getattr(alerts, "status", None)):
                try:
                    alert_status = alerts.status() or {}
                    telegram_info["alerts_active"] = int(
                        alert_status.get("active_count") or 0
                    )
                    telegram_info["alerts_muted"] = bool(
                        alert_status.get("muted", False)
                    )
                except Exception:
                    pass
            if configured and not telegram_info.get("bot_configured", True):
                telegram_info["status"] = "degraded"
            components["telegram"] = telegram_info
        if hasattr(app, "maintenance"):
            maintenance = getattr(app, "maintenance", None)
            status = "disabled"
            detail = {}
            if maintenance is not None and hasattr(maintenance, "status"):
                try:
                    detail = maintenance.status() or {}
                except Exception:
                    detail = {}
                status = "ok" if detail.get("running") else "idle"
            elif maintenance is not None:
                status = "ok"
            components["maintenance"] = {"status": status, **detail}
        providers = self._providers_health()

        def _problem(info, fatal=False):
            if not isinstance(info, dict):
                return False
            status = str(info.get("status") or "").lower()
            state = str(info.get("state") or "").lower()
            if fatal:
                return status == "error" or state == "open"
            return status in ("degraded", "error", "open") or state in (
                "open",
                "half-open",
                "half_open",
            )

        infos = list(components.values()) + list(providers.values())
        degraded = any(_problem(info) for info in infos)
        failed = any(_problem(info, fatal=True) for info in infos)
        return {
            "status": "degraded" if degraded else "ok",
            "ready": not failed,
            "degraded": degraded,
            "service": "matrix-alice",
            "yandex_configured": bool(
                getattr(app, "yandex_available", False)
            ),
            "direct_configured": bool(
                getattr(app, "direct_available", False)
            ),
            "telegram_configured": bool(
                getattr(app, "telegram_available", False)
            ),
            "memory_enabled": bool(
                getattr(app, "memory_enabled", False)
            ),
            "metrics_enabled": bool(
                getattr(app, "metrics_enabled", False)
            ),
            "scheduler_running": bool(
                getattr(app, "scheduler_running", False)
            ),
            "components": components,
            "providers": providers,
            "ts": datetime.now().isoformat(),
        }

    def _audit(self):
        if not self._guard_debug():
            return
        parsed = urlsplit(self.path)
        params = parse_qs(parsed.query)
        try:
            limit = max(1, min(500, int((params.get("limit") or ["50"])[0])))
        except (TypeError, ValueError):
            limit = 50
        app = self.application
        audit = getattr(app, "audit", None)
        events = []
        if audit is not None:
            for name in ("recent", "list_events", "list"):
                fn = getattr(audit, name, None)
                if callable(fn):
                    try:
                        events = fn(limit) or []
                    except Exception as exc:
                        log("audit query failed", repr(exc))
                    break
        self._respond({
            "status": "ok",
            "limit": limit,
            "events": list(events),
        })

    def _stats(self):
        if not self._guard_debug():
            return
        parsed = urlsplit(self.path)
        params = parse_qs(parsed.query)
        raw_days = (params.get("days") or ["7"])[0]
        try:
            days = int(raw_days)
        except (TypeError, ValueError):
            days = 7
        if days < 1:
            days = 1
        metrics = getattr(self.application, "metrics", None)
        summary = {}
        if metrics is not None:
            try:
                summary = metrics.summary(days)
            except Exception as exc:
                log("stats failed", repr(exc))
                summary = {}
        self._respond({"status": "ok", "days": days, "summary": summary})

    def do_GET(self):
        with trace_scope():
            self._do_GET()

    def _miniapp(self):
        app = getattr(self.application, "miniapp", None)
        return app if app is not None and app.url else None

    def _send(
        self,
        status,
        body: bytes,
        content_type: str,
        headers=(),
        cache_control: str = "no-store",
    ):
        """A Mini App answer with explicit caching and no cross-origin headers."""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in headers:
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _request_has_body(self) -> bool:
        if self.headers.get("Transfer-Encoding"):
            return True
        length = self.headers.get("Content-Length")
        if length is None:
            return False
        try:
            return int(length) != 0
        except ValueError:
            return True

    def _miniapp_off(self):
        """The app is off: refuse before reading or logging the request body."""
        if self._request_has_body():
            self.close_connection = True
        payload = json.dumps({"error": "Mini App is off"}, ensure_ascii=False).encode()
        self._send(404, payload, "application/json; charset=utf-8")

    def _is_miniapp_asset_path(self, path: str) -> bool:
        base = miniapp.ASSET_PATH.rstrip("/")
        return path == base or path.startswith(miniapp.ASSET_PATH)

    def _miniapp_asset(self, path: str, query: str = ""):
        """Serve only the enumerated Mini App asset manifest."""
        app = self._miniapp()
        if app is None:
            self._miniapp_off()
            return
        if self._request_has_body():
            self.close_connection = True
        if self.command != "GET":
            status, error = 405, "method_not_allowed"
        elif query:
            status, error = 404, "not_found"
        else:
            asset = miniapp.get_asset(path)
            if asset is None:
                status, error = 404, "not_found"
            else:
                body, content_type = asset
                cache = (
                    "public, max-age=31536000, immutable"
                    if path.startswith(miniapp.VERSIONED_ASSET_PREFIX)
                    else "no-store"
                )
                self._send(200, body, content_type, cache_control=cache)
                return
        self._send(
            status,
            json.dumps({"error": error}).encode(),
            "application/json; charset=utf-8",
        )

    def _miniapp_call(self, app):
        """The body holds Telegram's sign-in data, so nothing of it is logged."""
        if self.headers.get("Transfer-Encoding"):
            length = -1
        else:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
        if not 0 <= length <= miniapp.MAX_BODY:
            self.close_connection = True
            status, payload = 413, {"error": "too_large"}
        else:
            status, payload = app.handle(self.rfile.read(length))
        body = json.dumps(payload, ensure_ascii=False).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _do_GET(self):
        raw = urlsplit(self.path)
        if self._is_miniapp_asset_path(raw.path):
            self._miniapp_asset(raw.path, raw.query)
            return
        path = raw.path.rstrip("/")
        if path == miniapp.PATH:
            app = self._miniapp()
            if app is None:
                self._miniapp_off()
            else:
                if self._request_has_body():
                    self.close_connection = True
                self._send(
                    200,
                    app.html,
                    "text/html; charset=utf-8",
                    (("Content-Security-Policy", app.policy),),
                )
            return
        raw = self._body()
        self._log("GET", raw)
        if path == "/stats":
            self._stats()
            return
        if path == "/audit":
            self._audit()
            return
        if path == "/health":
            self._respond(self._health_payload())
            return
        if path == "/readyz":
            payload = self._health_payload()
            self._respond(payload, 200 if payload.get("ready") else 503)
            return
        self._respond(self._health_payload())

    def do_HEAD(self):
        with trace_scope():
            raw = urlsplit(self.path)
            if self._is_miniapp_asset_path(raw.path):
                self._miniapp_asset(raw.path, raw.query)
                return
            self._body()
            self._log("HEAD", b"")
            self._respond({"status": "ok"})

    def do_POST(self):
        with trace_scope():
            self._do_POST()

    def _api(self, path):
        ip = self.client_address[0] if self.client_address else ""
        status, payload = api.handle(
            self.application, path, self.headers, ip, lambda n: self.rfile.read(n) if n else b""
        )
        # A refused request may leave its body unread.
        self.close_connection = status >= 400
        self._respond(payload, status)
        if path == api.CLI_STOP_PATH and status == 200 and payload.get("status") == "stopping":
            self.server.shutdown()

    def _do_POST(self):
        raw = urlsplit(self.path)
        if self._is_miniapp_asset_path(raw.path):
            self._miniapp_asset(raw.path, raw.query)
            return
        path = raw.path.rstrip("/")
        if path == miniapp.API_PATH:
            app = self._miniapp()
            if app is None:
                self._miniapp_off()
            else:
                self._miniapp_call(app)
            return
        if path == miniapp.PATH:
            if self._request_has_body():
                self.close_connection = True
            self._send(
                405,
                json.dumps({"error": "method_not_allowed"}).encode(),
                "application/json; charset=utf-8",
            )
            return
        if path.startswith(api.PREFIXES):
            self._api(path)
            return
        raw = self._body()
        self._log("POST", raw)
        try:
            data = json.loads(raw or b"{}")
            if not isinstance(data, dict):
                data = {}
        except Exception as exc:
            log("JSON ERROR", exc)
            data = {}

        path = urlsplit(self.path).path.rstrip("/")
        if path == "/test":
            if not self._guard_debug():
                return
            status, payload = self.application.conversation.handle_test(data)
            self._respond(payload, status)
            return

        if path == "/jev":
            if not self._guard_debug():
                return
            status, payload = self.application.conversation.handle_jev(data)
            self._respond(payload, status)
            return

        guard = getattr(self.application, "guard", None)
        if guard is not None:
            client_ip = ""
            try:
                if self.client_address:
                    client_ip = self.client_address[0]
            except Exception:
                client_ip = ""
            result = guard.check_webhook(
                data, headers=self.headers, client_ip=client_ip
            )
            if not result.allowed:
                log("webhook denied", result.status, result.reason)
                self._audit_denial(
                    "webhook_denied", result.reason, status=result.status
                )
                self._respond({"error": result.error}, status=result.status)
                return

        request = parse_yandex_request(data)
        reply = self.application.conversation.handle_yandex(request)
        # Speech markup and buttons are protocol matters, so they are added here.
        self._say(
            reply.text,
            end=reply.end_session,
            tts=build_tts(reply.tts or reply.text, self._pronunciations()),
            buttons=reply.buttons if request.has_screen else (),
        )

    def _pronunciations(self) -> list:
        voice = getattr(self.application.conversation, "voice_brain", None)
        words = getattr(voice, "pronunciations", None)
        try:
            return words() if callable(words) else []
        except Exception as exc:
            log("pronunciations unavailable", repr(exc))
            return []

    def log_message(self, fmt, *args):
        log("  LOG", fmt % args)
