"""Minimal OpenCode HTTP API client used by the agent service."""

from __future__ import annotations

import base64
import json
import posixpath
import time
from urllib.parse import quote

from ...core.safety.agent_policy import build_permission_rules
from ...core.telegram.settings import parse_agent_model_ref
from ...observability import log
from ..http import HttpConnectionPool
from .resilience import (
    CircuitOpenError,
    HttpStatusError,
    circuit_breaker_from_settings,
    error_status,
    is_transient_error,
    retry_call,
    retry_policy_from_settings,
)

_UNSUPPORTED_STATUSES = {400, 404, 405, 501}


def _model_ref(model):
    """Convert an AgentModel (or dict) into the OpenCode API model ref."""
    if model is None:
        return None
    if isinstance(model, dict):
        return dict(model)
    provider = getattr(model, "provider", "")
    model_id = getattr(model, "model", "")
    if not provider or not model_id:
        return None
    ref = {"providerID": provider, "id": model_id}
    variant = getattr(model, "variant", "")
    if variant:
        ref["variant"] = variant
    return ref


def _strict_model_ref(model):
    """Validate an explicit strict model option without silent fallback."""
    if model is None:
        return None
    if isinstance(model, str):
        raw = model.strip()
        if not raw:
            return None
        parts = raw.split("/")
        if len(parts) not in (2, 3) or any(not part.strip() for part in parts):
            raise ValueError("invalid model reference")
        return _model_ref(parse_agent_model_ref(raw))

    if isinstance(model, dict):
        provider = model.get("providerID")
        model_id = model.get("id")
        variant = model.get("variant", "")
        variant_present = "variant" in model
    else:
        provider = getattr(model, "provider", None)
        model_id = getattr(model, "model", None)
        variant = getattr(model, "variant", "")
        variant_present = bool(variant)
    if (
        not isinstance(provider, str)
        or not isinstance(model_id, str)
        or not isinstance(variant, str)
        or not provider.strip()
        or not model_id.strip()
    ):
        raise ValueError("invalid model reference")
    if variant_present and not variant.strip():
        raise ValueError("invalid model reference")
    provider = provider.strip()
    model_id = model_id.strip()
    variant = variant.strip()
    if "/" in provider or "/" in model_id or "/" in variant:
        raise ValueError("invalid model reference")
    raw = f"{provider}/{model_id}"
    if variant:
        raw = f"{raw}/{variant}"
    return _model_ref(parse_agent_model_ref(raw))


def _model_key(model) -> str:
    return str(getattr(model, "key", model))


def _session_path(session_id) -> str:
    return quote(str(session_id), safe="")


class OpenCodeClient:
    """Thin wrapper around the OpenCode HTTP API."""

    def __init__(
        self,
        base_url,
        user,
        password,
        default_timeout=900,
        pool=None,
        retry_attempts=None,
        retry_backoff_seconds=None,
        circuit_failure_threshold=None,
        circuit_recovery_seconds=None,
        settings=None,
        sleep=None,
        clock=None,
        permission_profile_enabled=None,
        project_root=None,
    ):
        self.base_url = base_url
        self.default_timeout = default_timeout
        self.pool = pool or HttpConnectionPool(default_timeout=default_timeout)
        self.auth = "Basic " + base64.b64encode(
            f"{user}:{password}".encode()
        ).decode()
        self.settings = settings
        self.permission_profile_enabled = permission_profile_enabled
        self.project_root = project_root
        self.retry_policy = retry_policy_from_settings(
            settings,
            max_attempts=retry_attempts,
            base_delay=retry_backoff_seconds,
        )
        self.breaker = circuit_breaker_from_settings(
            settings,
            failure_threshold=circuit_failure_threshold,
            recovery_timeout=circuit_recovery_seconds,
            clock=clock,
            name="opencode",
        )
        self.circuit_breaker = self.breaker
        self.retry_attempts = self.retry_policy.max_attempts
        self.retry_backoff_seconds = self.retry_policy.base_delay
        self.circuit_failure_threshold = self.breaker.failure_threshold
        self.circuit_recovery_seconds = self.breaker.recovery_timeout
        self._sleep = sleep or time.sleep

    @property
    def circuit_state(self):
        return self.breaker.state

    def provider_state(self):
        """Return provider health/circuit/retry information."""
        circuit = self.breaker.snapshot()
        return {
            "provider": "opencode",
            "base_url": self.base_url,
            "state": circuit["state"],
            "healthy": circuit["state"] != "open",
            "circuit": circuit,
            "retry": self.retry_policy.snapshot(),
        }

    def health(self):
        return self.provider_state()

    def request(
        self,
        method,
        path,
        body=None,
        timeout=None,
        retry_safe=None,
    ):
        if timeout is None:
            timeout = self.default_timeout
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": self.auth}
        if data:
            headers["Content-Type"] = "application/json"
        if retry_safe is None:
            retry_safe = method.upper() in ("GET", "HEAD")

        def attempt():
            if not self.breaker.allow():
                raise CircuitOpenError(
                    f"OpenCode circuit breaker is open for {method} {path}",
                    provider="opencode",
                )
            try:
                resp = self.pool.request(
                    method,
                    self.base_url + path,
                    headers=headers,
                    body=data,
                    timeout=timeout,
                )
                if resp.status >= 400:
                    raise HttpStatusError(
                        f"OpenCode {method} {path} -> {resp.status}: "
                        f"{resp.text[:200]}",
                        status=resp.status,
                    )
                payload = resp.json() if resp.body else None
            except Exception as exc:
                if is_transient_error(exc):
                    self.breaker.record_failure(exc)
                else:
                    # Non-transient HTTP errors still mean the provider answered.
                    self.breaker.record_success()
                raise
            self.breaker.record_success()
            return resp.status, payload

        if retry_safe:
            return retry_call(
                attempt,
                policy=self.retry_policy,
                sleep=self._sleep,
            )
        return attempt()

    def _permission_profile_enabled(self) -> bool:
        if self.permission_profile_enabled is not None:
            return bool(self.permission_profile_enabled)
        if self.settings is not None:
            return bool(
                getattr(
                    self.settings,
                    "agent_permission_profile_enabled",
                    True,
                )
            )
        return True

    def _session_payload(self, title, directory, model, agent=None, permissions=None):
        if permissions is not None:
            permissions = list(permissions)
        elif self._permission_profile_enabled():
            permissions = build_permission_rules(
                self.project_root or directory
            )
        else:
            permissions = [
                {"action": "*", "resource": "*", "effect": "allow"}
            ]
        body = {
            "title": title,
            "location": {"directory": directory},
            "permissions": permissions,
        }
        ref = _model_ref(model)
        if ref:
            body["model"] = ref
        agent_id = str(agent or "").strip()
        if agent_id:
            body["agent"] = agent_id
        return body

    def create_session(
        self,
        title,
        directory,
        model=None,
        agent=None,
        permissions=None,
        *,
        strict_options=False,
    ):
        created = None
        if strict_options:
            strict_model = _strict_model_ref(model)
            _, created = self.request(
                "POST",
                "/api/session",
                self._session_payload(
                    title, directory, strict_model, agent, permissions
                ),
                timeout=30,
                retry_safe=False,
            )
        else:
            attempts = [(model, agent)]
            if permissions is not None:
                agent = None
            if agent:
                attempts.append((model, None))
            # Text-only sessions keep the chosen model: the user picked it.
            if model is not None and permissions is None:
                attempts.append((None, agent))
            if (model is not None or agent) and permissions is None and attempts[-1] != (None, None):
                attempts.append((None, None))
            last_error = None
            for index, (try_model, try_agent) in enumerate(attempts):
                try:
                    _, created = self.request(
                        "POST",
                        "/api/session",
                        self._session_payload(
                            title, directory, try_model, try_agent, permissions
                        ),
                        timeout=30,
                        retry_safe=True,
                    )
                    if index:
                        log(
                            "agent session created with fallback",
                            _model_key(model) if model is not None else "",
                            str(agent or ""),
                            "fallback_model",
                            _model_key(try_model) if try_model is not None else "",
                            "fallback_agent",
                            str(try_agent or ""),
                        )
                    break
                except Exception as exc:
                    last_error = exc
                    if try_model is None and try_agent is None and len(attempts) == 1:
                        raise
                    log(
                        "agent session option unavailable, retrying",
                        _model_key(try_model) if try_model is not None else "",
                        str(try_agent or ""),
                        repr(exc),
                    )
            else:
                raise last_error or RuntimeError("session create failed")
        sid = (created or {}).get("data") or {}
        sid = sid.get("id") if isinstance(sid, dict) else None
        if not sid:
            raise RuntimeError("no session id in response")
        return sid

    def set_model(self, session_id, model):
        """Switch the model for an existing session; log and keep old on error."""
        ref = _model_ref(model)
        if not ref:
            return False
        try:
            self.request(
                "POST",
                f"/api/session/{_session_path(session_id)}/model",
                {"model": ref},
                timeout=20,
                retry_safe=True,
            )
            return True
        except Exception as exc:
            log("agent model switch failed", _model_key(model), repr(exc))
            return False

    def set_agent(self, session_id, agent):
        """Switch the agent for an existing session; keep old on error."""
        agent_id = str(agent or "").strip()
        if not agent_id:
            return False
        try:
            self.request(
                "POST",
                f"/api/session/{_session_path(session_id)}/agent",
                {"agent": agent_id},
                timeout=20,
                retry_safe=True,
            )
            return True
        except Exception as exc:
            log("agent switch failed", agent_id, repr(exc))
            return False

    def delete_session(self, session_id):
        return self.request(
            "DELETE",
            f"/api/session/{_session_path(session_id)}",
            timeout=20,
            retry_safe=True,
        )

    def interrupt(self, session_id):
        return self.request(
            "POST",
            f"/api/session/{_session_path(session_id)}/interrupt",
            {},
            timeout=20,
            retry_safe=True,
        )

    def prompt(self, session_id, text):
        # Never retry: a duplicated prompt would run the agent turn twice.
        return self.request(
            "POST",
            f"/api/session/{_session_path(session_id)}/prompt",
            {"text": text},
            retry_safe=False,
        )

    def wait(self, session_id):
        # Long-running and potentially side-effectful if replayed.
        return self.request(
            "POST",
            f"/api/experimental/session/{_session_path(session_id)}/wait",
            {},
            timeout=self.default_timeout,
            retry_safe=False,
        )

    def list_messages(self, session_id, limit=30, order="desc", timeout=30):
        _, payload = self.request(
            "GET",
            f"/api/session/{_session_path(session_id)}/message"
            f"?order={order}&limit={limit}",
            timeout=timeout,
            retry_safe=True,
        )
        return (payload or {}).get("data") or []

    def list_sessions(self, limit=50, order="desc", parent_id="null", timeout=30):
        query = f"limit={int(limit)}&order={quote(str(order))}"
        if parent_id is not None:
            query += f"&parentID={quote(str(parent_id))}"
        _, payload = self.request(
            "GET",
            f"/api/session?{query}",
            timeout=timeout,
            retry_safe=True,
        )
        if isinstance(payload, dict):
            return payload.get("data") or []
        return payload or []

    def list_active_sessions(self, timeout=20):
        _, payload = self.request(
            "GET",
            "/api/session/active",
            timeout=timeout,
            retry_safe=True,
        )
        if isinstance(payload, dict):
            data = payload.get("data")
            return data if isinstance(data, dict) else {}
        return {}

    def get_session(self, session_id, timeout=20):
        _, payload = self.request(
            "GET",
            f"/api/session/{_session_path(session_id)}",
            timeout=timeout,
            retry_safe=True,
        )
        if isinstance(payload, dict):
            return payload.get("data") or {}
        return payload or {}

    def list_projects(self, timeout=20):
        _, payload = self.request(
            "GET", "/api/project", timeout=timeout, retry_safe=True
        )
        if isinstance(payload, dict):
            return payload.get("data") or []
        return payload or []

    def list_agents(self, timeout=20):
        """Return available OpenCode agents from ``GET /api/agent``."""
        _, payload = self.request(
            "GET", "/api/agent", timeout=timeout, retry_safe=True
        )
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list):
                return data
            items = payload.get("agents")
            if isinstance(items, list):
                return items
            return []
        return payload if isinstance(payload, list) else []

    def list_models(self, timeout=20):
        """Return available OpenCode models from ``GET /api/model``."""
        _, payload = self.request(
            "GET", "/api/model", timeout=timeout, retry_safe=True
        )
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list):
                return data
            items = payload.get("models")
            if isinstance(items, list):
                return items
            return []
        return payload if isinstance(payload, list) else []

    def list_directory(self, path, timeout=20):
        """List subdirectories below ``path`` through ``GET /api/fs/list``.

        OpenCode returns entry paths relative to ``location.directory`` (often
        the project root, with ``../`` for paths outside it).  This method
        resolves them to absolute POSIX paths and keeps directories only.
        A missing path (HTTP 404) raises :class:`FileNotFoundError`.
        """
        requested = str(path or "")
        try:
            _, payload = self.request(
                "GET",
                "/api/fs/list?path=" + quote(requested, safe=""),
                timeout=timeout,
                retry_safe=True,
            )
        except Exception as exc:
            if error_status(exc) == 404:
                raise FileNotFoundError(requested) from None
            raise
        if not isinstance(payload, dict):
            raise ValueError("directory list malformed")
        location = payload.get("location")
        base = ""
        if isinstance(location, dict):
            raw_base = location.get("directory")
            if isinstance(raw_base, str):
                base = raw_base.strip()
        if not base or not base.startswith("/"):
            base = requested if requested.startswith("/") else "/"
        base = posixpath.normpath(base)
        if not base.startswith("/"):
            base = "/" + base.lstrip("/")
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise ValueError("directory list malformed")
        entries = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            kind = str(row.get("type") or "").strip().lower()
            if kind not in ("directory", "dir"):
                continue
            raw = row.get("path")
            if not isinstance(raw, str) or not raw.strip():
                continue
            raw = raw.strip()
            candidate = (
                raw
                if raw.startswith("/")
                else posixpath.join(base, raw)
            )
            candidate = posixpath.normpath(candidate)
            if not candidate.startswith("/") or candidate in seen:
                continue
            seen.add(candidate)
            entries.append(candidate)
        entries.sort(key=lambda item: (posixpath.basename(item).casefold(), item))
        return {"directory": base, "entries": entries}

    # -- context management ---------------------------------------------

    def context_usage(self, session_id, timeout=20):
        """Return context usage data for ``session_id``.

        Unsupported endpoints and malformed payloads degrade to ``{}`` so
        callers can keep working without server-side usage support.
        """
        try:
            _, payload = self.request(
                "GET",
                f"/api/experimental/session/{_session_path(session_id)}"
                "/context/usage",
                timeout=timeout,
                retry_safe=True,
            )
        except Exception as exc:
            if error_status(exc) in _UNSUPPORTED_STATUSES:
                log("context usage unsupported", session_id, repr(exc))
                return {}
            if isinstance(exc, (TypeError, ValueError)):
                log("context usage malformed", session_id, repr(exc))
                return {}
            raise
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict):
                return data
            return payload
        return {}

    def compact_session(self, session_id, delivery="steer", timeout=30):
        """Request compaction of ``session_id``.

        Returns parsed response data (``{}`` for an empty successful response)
        or ``None`` when the endpoint is unsupported.
        """
        if delivery not in ("steer", "queue"):
            raise ValueError("delivery must be 'steer' or 'queue'")
        try:
            _, payload = self.request(
                "POST",
                f"/api/session/{_session_path(session_id)}/compact",
                {"delivery": delivery},
                timeout=timeout,
                retry_safe=False,
            )
        except Exception as exc:
            if error_status(exc) in _UNSUPPORTED_STATUSES:
                log("session compact unsupported", session_id, repr(exc))
                return None
            if isinstance(exc, (TypeError, ValueError)):
                log("session compact malformed", session_id, repr(exc))
                return {}
            raise
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict):
                return data
            return payload
        return payload if payload is not None else {}

    def session_inbox(self, session_id, timeout=20):
        """Return pending session inbox items; ``[]`` when unsupported."""
        try:
            _, payload = self.request(
                "GET",
                f"/api/session/{_session_path(session_id)}/inbox",
                timeout=timeout,
                retry_safe=True,
            )
        except Exception as exc:
            if error_status(exc) in _UNSUPPORTED_STATUSES:
                log("session inbox unsupported", session_id, repr(exc))
                return []
            if isinstance(exc, (TypeError, ValueError)):
                log("session inbox malformed", session_id, repr(exc))
                return []
            raise
        if isinstance(payload, dict):
            data = payload.get("data")
            return data if isinstance(data, list) else []
        if isinstance(payload, list):
            return payload
        return []
