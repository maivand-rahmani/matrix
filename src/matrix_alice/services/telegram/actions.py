"""Opaque callback action tokens with owner/TTL checks and one-time consume."""

from __future__ import annotations

import secrets

from ...observability import log

_FALLBACK_ACTIONS: dict[str, dict] = {}
_FALLBACK_LOCK = __import__("threading").Lock()
_FALLBACK_MAX = 500


def _new_token() -> str:
    return secrets.token_urlsafe(9)[:12]


class TelegramActionService:
    """Create and claim opaque ``act:<token>`` callback payloads.

    With a :class:`TelegramStore` tokens are persisted in SQLite and survive a
    restart.  In degraded mode a bounded in-memory map keeps buttons working
    for short-lived single-process sessions.
    """

    def __init__(self, store=None, *, now_fn=None, default_ttl=900):
        self.store = store
        self.default_ttl = float(default_ttl or 900)
        self._now = now_fn or __import__("time").time

    @property
    def persistent(self) -> bool:
        return self.store is not None

    def create(
        self,
        action: str,
        payload=None,
        *,
        chat_id="",
        user_id="",
        message_id=None,
        ttl_seconds=None,
        one_time=True,
    ) -> str:
        """Create an action and return callback_data (``act:<token>``)."""
        token = _new_token()
        ttl = self.default_ttl if ttl_seconds is None else float(ttl_seconds)
        if self.store is not None:
            try:
                self.store.create_action(
                    token,
                    action,
                    payload or {},
                    chat_id=chat_id,
                    user_id=user_id,
                    message_id=message_id,
                    ttl_seconds=ttl,
                    one_time=one_time,
                )
                return f"act:{token}"
            except Exception as exc:
                log("telegram action create failed", repr(exc))
        now = float(self._now())
        entry = {
            "token": token,
            "action": str(action or ""),
            "payload": payload if isinstance(payload, dict) else {},
            "chat_id": str(chat_id or ""),
            "user_id": str(user_id or ""),
            "message_id": message_id,
            "created_at": now,
            "expires_at": now + max(1.0, ttl),
            "used_at": None,
            "one_time": bool(one_time),
        }
        with _FALLBACK_LOCK:
            if len(_FALLBACK_ACTIONS) >= _FALLBACK_MAX:
                cutoff = now
                for key in list(_FALLBACK_ACTIONS)[:100]:
                    item = _FALLBACK_ACTIONS.get(key)
                    if item is None or item.get("expires_at", 0) <= cutoff:
                        _FALLBACK_ACTIONS.pop(key, None)
            _FALLBACK_ACTIONS[token] = entry
        return f"act:{token}"

    def get(self, token) -> dict | None:
        if self.store is not None:
            try:
                row = self.store.get_action(token)
                if row is not None:
                    return row
            except Exception as exc:
                log("telegram action get failed", repr(exc))
        with _FALLBACK_LOCK:
            entry = _FALLBACK_ACTIONS.get(str(token or ""))
            if entry is None:
                return None
            if float(entry.get("expires_at") or 0) <= float(self._now()):
                _FALLBACK_ACTIONS.pop(str(token or ""), None)
                return None
            return dict(entry)

    def claim(self, token, *, user_id="", chat_id="") -> dict | None:
        """Validate owner/TTL and atomically consume a one-time action."""
        if self.store is not None:
            try:
                row = self.store.claim_action(
                    token, user_id=user_id, chat_id=chat_id
                )
                if row is not None:
                    return row
            except Exception as exc:
                log("telegram action claim failed", repr(exc))
        now = float(self._now())
        with _FALLBACK_LOCK:
            entry = _FALLBACK_ACTIONS.get(str(token or ""))
            if entry is None:
                return None
            if float(entry.get("expires_at") or 0) <= now:
                _FALLBACK_ACTIONS.pop(str(token or ""), None)
                return None
            if entry.get("used_at") is not None:
                return None
            if (
                user_id
                and entry.get("user_id")
                and str(user_id) != str(entry.get("user_id"))
            ):
                return None
            if (
                chat_id
                and entry.get("chat_id")
                and str(chat_id) != str(entry.get("chat_id"))
            ):
                return None
            if entry.get("one_time", True):
                entry["used_at"] = now
            return dict(entry)

    def callback_data(self, action, payload=None, **kwargs) -> str:
        return self.create(action, payload, **kwargs)


__all__ = ["TelegramActionService"]
