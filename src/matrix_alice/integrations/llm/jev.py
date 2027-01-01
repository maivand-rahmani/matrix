"""Jev (TypeSafe System One) structured decision client."""

from __future__ import annotations

import json
import threading
import time

from ...core.dialogue.decisions import JEV_QUESTIONS, build_jev_state
from ...observability import log
from ..http import HttpConnectionPool


class JevClient:
    """Fast structured decisions with a circuit breaker and graceful fallback.

    The free endpoint is currently unauthenticated; the paid model uses
    /root/.secrets/jev-api-key.  If Jev is down, a marker decision
    (``_jev_unavailable``) lets the deterministic heuristics in the
    conversation service win.
    """

    def __init__(self, settings, api_key="", pool=None):
        self.url = settings.jev_url
        self.model = settings.jev_model
        self.timeout = settings.jev_timeout
        self.api_key = api_key
        self.enabled = settings.jev_enabled
        self.cooldown_sec = settings.jev_cooldown_sec
        self.send_context = settings.jev_send_context
        self.pool = pool or HttpConnectionPool(default_timeout=self.timeout)
        self._lock = threading.Lock()
        self._disabled_until = 0.0

    def decide(self, text, st):
        """Fast structured decision. Returns an unavailable marker on failure."""
        if not self.enabled:
            return {"_jev_unavailable": True}
        with self._lock:
            if time.time() < self._disabled_until:
                return {"_jev_unavailable": True}
        body = {
            "model": self.model,
            "state": build_jev_state(text, st, self.send_context),
            "questions": JEV_QUESTIONS,
        }
        headers = {
            "Content-Type": "application/json",
            # Cloudflare rejects Python's default User-Agent (error 1010).
            "User-Agent": "matrix-alice/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        started = time.time()
        try:
            resp = self.pool.request(
                "POST",
                self.url,
                headers=headers,
                body=json.dumps(body, ensure_ascii=False).encode(),
                timeout=self.timeout,
            )
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}")
            data = resp.json()
        except Exception as exc:
            log("jev failed", repr(exc))
            with self._lock:
                self._disabled_until = time.time() + self.cooldown_sec
            return {"_jev_unavailable": True}
        answers = data.get("answers") or {}
        decision = {
            "session_action": (answers.get("session_action") or {}).get("choice"),
            "intent": (answers.get("intent") or {}).get("choice"),
            "route": (answers.get("route") or {}).get("choice"),
            "execution": (answers.get("execution") or {}).get("choice"),
            "tier": (answers.get("tier") or {}).get("choice"),
            "ack": (answers.get("ack") or {}).get("choice"),
            "telegram": float((answers.get("telegram") or {}).get("noul") or 0.0),
            "risky": float((answers.get("risky") or {}).get("noul") or 0.0),
            "ms": int((time.time() - started) * 1000),
        }
        log("jev", decision)
        return decision
