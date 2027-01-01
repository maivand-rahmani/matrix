"""OpenCode session context management: compact or rotate overfull sessions."""

from __future__ import annotations

import threading
import time

from ...observability import log

DEFAULT_COMPACT_TOKENS = 150000
DEFAULT_MAX_COMPACTIONS = 2
DEFAULT_COMPACT_RETRIES = 2
DEFAULT_RETRY_DELAY_SECONDS = 0.5
DEFAULT_COMPACT_DELIVERY = "steer"

_FAILED_COMPACTION_STATUSES = {
    "failed",
    "error",
    "errored",
    "cancelled",
    "canceled",
    "aborted",
}

_USAGE_TOP_KEYS = (
    "estimatedTotal",
    "estimated_total",
    "estimated",
    "tokens",
    "total",
    "totalTokens",
    "total_tokens",
    "used",
    "usedTokens",
    "contextTokens",
    "context_tokens",
)
_USAGE_WINDOW_KEYS = (
    "measured",
    "estimated",
    "tokens",
    "total",
    "used",
    "contextTokens",
    "context_tokens",
)


def _number(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(float(value.strip())))
        except ValueError:
            return 0
    return 0


def usage_tokens(usage) -> int:
    """Extract the maximum estimated/measured token count from usage data."""
    if not isinstance(usage, dict):
        return 0
    if (
        isinstance(usage.get("data"), dict)
        and not any(key in usage for key in _USAGE_TOP_KEYS + ("window",))
    ):
        usage = usage["data"]
    values = [
        _number(usage.get(key))
        for key in _USAGE_TOP_KEYS
        if key in usage
    ]
    for container_key in ("window", "context"):
        window = usage.get(container_key)
        if isinstance(window, dict):
            values.extend(
                _number(window.get(key))
                for key in _USAGE_WINDOW_KEYS
                if key in window
            )
    return max(values) if values else 0


def _compaction_state(inbox) -> str | None:
    """Return ``pending``/``failed`` when inbox has a compaction item."""
    if not isinstance(inbox, list):
        return None
    found = False
    for item in inbox:
        if not isinstance(item, dict):
            continue
        kind = item.get("type") or item.get("kind")
        if kind != "compaction":
            continue
        status = str(item.get("status") or item.get("state") or "").lower()
        if status in _FAILED_COMPACTION_STATUSES:
            return "failed"
        found = True
    return "pending" if found else None


def _int_setting(settings, names, default, minimum=0) -> int:
    for name in names:
        value = getattr(settings, name, None)
        if value is not None:
            try:
                return max(minimum, int(value))
            except (TypeError, ValueError):
                pass
    return default


def _float_setting(settings, names, default, minimum=0.0) -> float:
    for name in names:
        value = getattr(settings, name, None)
        if value is not None:
            try:
                return max(minimum, float(value))
            except (TypeError, ValueError):
                pass
    return default


class SessionContextManager:
    """Synchronous helper that compacts or rotates agent sessions.

    The client may be a real :class:`OpenCodeClient` or any object exposing
    compatible ``context_usage``, ``compact_session``, ``session_inbox``
    methods.  Missing methods and usage errors degrade to reusing the current
    session unchanged.
    """

    def __init__(self, client, settings, sleep=None, on_event=None):
        self.client = client
        self.settings = settings
        self._sleep = sleep or time.sleep
        self.on_event = on_event
        self.threshold = _int_setting(
            settings,
            ("agent_context_compact_tokens",),
            DEFAULT_COMPACT_TOKENS,
            minimum=0,
        )
        self.max_compactions = _int_setting(
            settings,
            ("agent_context_max_compactions",),
            DEFAULT_MAX_COMPACTIONS,
            minimum=0,
        )
        self.compact_retries = _int_setting(
            settings,
            (
                "agent_context_compact_max_retries",
                "agent_context_compact_retries",
                "agent_context_retries",
                "agent_context_max_compactions_retries",
            ),
            DEFAULT_COMPACT_RETRIES,
            minimum=1,
        )
        self.retry_delay_seconds = _float_setting(
            settings,
            (
                "agent_context_compact_retry_delay_sec",
                "agent_context_compact_retry_delay_seconds",
                "agent_context_compact_retry_delay",
            ),
            DEFAULT_RETRY_DELAY_SECONDS,
            minimum=0.0,
        )
        delivery = str(
            getattr(
                settings,
                "agent_context_compact_delivery",
                DEFAULT_COMPACT_DELIVERY,
            )
            or DEFAULT_COMPACT_DELIVERY
        ).strip()
        if delivery not in ("steer", "queue"):
            delivery = DEFAULT_COMPACT_DELIVERY
        self.delivery = delivery
        self._lock = threading.Lock()
        self._compaction_counts: dict[str, int] = {}
        self._stats: dict[str, object] = {
            "last_event": "",
            "last_session": "",
            "last_tokens": 0,
            "last_threshold": self.threshold,
            "last_compacted_at": 0.0,
            "last_rotated_at": 0.0,
            "compaction_failures": 0,
            "consecutive_failures": 0,
            "unavailable": 0,
            "last_error": "",
        }

    # -- client wrappers -------------------------------------------------

    def _has(self, name) -> bool:
        return callable(getattr(self.client, name, None))

    def _context_usage(self, session_id):
        method = getattr(self.client, "context_usage", None)
        if not callable(method):
            return None
        try:
            return method(session_id)
        except Exception as exc:
            log("context usage failed", session_id, repr(exc))
            return None

    def _inbox_state(self, session_id):
        method = getattr(self.client, "session_inbox", None)
        if not callable(method):
            return None
        try:
            inbox = method(session_id)
        except Exception as exc:
            log("session inbox failed", session_id, repr(exc))
            return None
        return _compaction_state(inbox)

    def _compaction_count(self, session_id) -> int:
        with self._lock:
            return int(self._compaction_counts.get(session_id, 0))

    def _increment_compaction(self, session_id) -> int:
        with self._lock:
            value = int(self._compaction_counts.get(session_id, 0)) + 1
            self._compaction_counts[session_id] = value
            return value

    def _clear_compaction_count(self, session_id) -> None:
        with self._lock:
            self._compaction_counts.pop(session_id, None)

    def _emit(self, event: str, **fields) -> None:
        payload = {"event": event, "ts": time.time(), **fields}
        with self._lock:
            self._stats["last_event"] = event
            if fields.get("session"):
                self._stats["last_session"] = str(fields["session"])
            if "tokens" in fields:
                self._stats["last_tokens"] = int(fields.get("tokens") or 0)
            if event == "context compacted":
                self._stats["last_compacted_at"] = payload["ts"]
                self._stats["consecutive_failures"] = 0
            elif event == "session rotated":
                self._stats["last_rotated_at"] = payload["ts"]
                self._stats["consecutive_failures"] = 0
            elif event in (
                "compaction request failed",
                "context still over threshold after compaction",
                "compaction unsupported",
                "max compactions reached",
                "compaction failed in inbox",
            ):
                self._stats["compaction_failures"] = (
                    int(self._stats.get("compaction_failures") or 0) + 1
                )
                self._stats["consecutive_failures"] = (
                    int(self._stats.get("consecutive_failures") or 0) + 1
                )
                self._stats["last_error"] = event
            elif event in ("context management unavailable", "context_usage unavailable"):
                self._stats["unavailable"] = (
                    int(self._stats.get("unavailable") or 0) + 1
                )
        callback = self.on_event
        if callable(callback):
            try:
                callback(payload)
            except Exception as exc:
                log("session context event failed", repr(exc))

    def stats(self, session_id=None) -> dict:
        with self._lock:
            data = dict(self._stats)
            if session_id:
                data["compactions"] = int(
                    self._compaction_counts.get(session_id, 0)
                )
            else:
                data["compactions"] = sum(self._compaction_counts.values())
            data["threshold"] = self.threshold
            data["max_compactions"] = self.max_compactions
            return data

    def inspect(self, session_id) -> dict:
        """Return context usage and inbox status for diagnostics."""
        if not session_id:
            return {"session": "", "available": False, "tokens": 0}
        has_usage = self._has("context_usage")
        usage = self._context_usage(session_id) if has_usage else None
        tokens = usage_tokens(usage) if usage is not None else 0
        inbox = self._inbox_state(session_id)
        result = {
            "session": session_id,
            "available": usage is not None,
            "tokens": tokens,
            "threshold": self.threshold,
            "percent": round((tokens / self.threshold) * 100, 1)
            if self.threshold
            else 0.0,
            "over_threshold": bool(tokens and tokens > self.threshold),
            "inbox": inbox or "",
            "compactions": self._compaction_count(session_id),
            "max_compactions": self.max_compactions,
            "stats": self.stats(session_id),
        }
        return result

    def compact_now(self, session_id, delivery=None):
        """Request manual compaction; returns a structured status dict."""
        if not session_id:
            return {"ok": False, "reason": "no_session"}
        if not self._has("compact_session"):
            return {"ok": False, "reason": "unsupported"}
        selected = delivery or self.delivery
        if selected not in ("steer", "queue"):
            selected = self.delivery
        before = self._context_usage(session_id)
        tokens_before = usage_tokens(before) if before is not None else 0
        inbox_state = self._inbox_state(session_id)
        if inbox_state == "pending":
            self._emit(
                "compaction already pending",
                session=session_id,
                tokens=tokens_before,
            )
            return {
                "ok": True,
                "pending": True,
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
                "message": "Сжатие уже выполняется.",
            }
        count = self._compaction_count(session_id)
        if self.max_compactions and count >= self.max_compactions:
            return {
                "ok": False,
                "reason": "max_compactions",
                "message": "Достигнут лимит попыток сжатия для сессии.",
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
            }
        self._increment_compaction(session_id)
        try:
            result = self.client.compact_session(
                session_id, delivery=selected
            )
        except Exception as exc:
            self._emit(
                "compaction request failed",
                session=session_id,
                tokens=tokens_before,
                error=repr(exc),
            )
            return {
                "ok": False,
                "reason": "error",
                "error": repr(exc),
                "message": "Не удалось запустить сжатие.",
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
            }
        if result is None or result is False:
            self._emit(
                "compaction unsupported",
                session=session_id,
                tokens=tokens_before,
            )
            return {
                "ok": False,
                "reason": "unsupported",
                "message": "Сервер не поддерживает сжатие контекста.",
                "tokens_before": tokens_before,
                "tokens_after": tokens_before,
            }
        self._emit(
            "compaction requested",
            session=session_id,
            tokens=tokens_before,
            attempt=self._compaction_count(session_id),
        )
        tokens_after = tokens_before
        verified = False
        for attempt in range(self.compact_retries):
            if attempt > 0 and self.retry_delay_seconds > 0:
                self._sleep(self.retry_delay_seconds)
            current = self._context_usage(session_id)
            if current is None:
                break
            tokens_after = usage_tokens(current)
            if tokens_before and tokens_after <= tokens_before:
                verified = True
            if self._inbox_state(session_id) == "failed":
                self._emit(
                    "compaction failed in inbox",
                    session=session_id,
                    tokens=tokens_after,
                )
                return {
                    "ok": False,
                    "reason": "inbox_failed",
                    "message": "Сжатие завершилось ошибкой.",
                    "tokens_before": tokens_before,
                    "tokens_after": tokens_after,
                }
            if tokens_after < tokens_before:
                verified = True
                break
        payload = {
            "ok": True,
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "verified": verified,
            "message": "Сжатие запущено."
            if not verified
            else "Контекст сжат.",
        }
        self._emit(
            "context compacted" if verified else "compaction requested",
            session=session_id,
            tokens=tokens_after,
        )
        return payload

    # -- public API ------------------------------------------------------

    def maybe_compact(
        self,
        session_id,
        create_session=None,
        *,
        user_id="",
        delivery=None,
        create_args=(),
        create_kwargs=None,
    ):
        """Compact or rotate ``session_id`` when context usage is too high.

        Returns the session id to use (the same one, or a newly created one
        when rotation was needed).  Never raises for compaction/usage errors;
        only a failing ``create_session`` callback is propagated.
        """
        if not session_id:
            return session_id
        if not self._has("context_usage"):
            log(
                "context management unavailable",
                "user",
                user_id,
                "session",
                session_id,
                "reason",
                "context_usage missing",
            )
            self._emit(
                "context management unavailable",
                session=session_id,
                reason="context_usage missing",
            )
            return session_id
        usage = self._context_usage(session_id)
        if usage is None:
            log(
                "context management skipped",
                "user",
                user_id,
                "session",
                session_id,
                "reason",
                "context_usage unavailable",
            )
            self._emit(
                "context_usage unavailable",
                session=session_id,
            )
            return session_id
        tokens = usage_tokens(usage)
        if tokens <= self.threshold:
            return session_id

        log(
            "context usage over threshold",
            "user",
            user_id,
            "session",
            session_id,
            "tokens",
            tokens,
            "threshold",
            self.threshold,
        )
        self._emit(
            "context usage over threshold",
            session=session_id,
            tokens=tokens,
        )
        selected_delivery = delivery or self.delivery
        if selected_delivery not in ("steer", "queue"):
            selected_delivery = self.delivery

        compact_ok = False
        compact_failed = False
        inbox_state = self._inbox_state(session_id)
        if inbox_state == "pending":
            log(
                "compaction already pending",
                "user",
                user_id,
                "session",
                session_id,
                "tokens",
                tokens,
            )
            compact_ok = True
        elif not self._has("compact_session"):
            log(
                "compaction unsupported",
                "user",
                user_id,
                "session",
                session_id,
                "reason",
                "compact_session missing",
            )
            compact_failed = True
        else:
            count = self._compaction_count(session_id)
            if count >= self.max_compactions:
                log(
                    "max compactions reached",
                    "user",
                    user_id,
                    "session",
                    session_id,
                    "compactions",
                    count,
                    "max",
                    self.max_compactions,
                )
                compact_failed = True
            else:
                count = self._increment_compaction(session_id)
                try:
                    result = self.client.compact_session(
                        session_id, delivery=selected_delivery
                    )
                except Exception as exc:
                    log(
                        "compaction request failed",
                        "user",
                        user_id,
                        "session",
                        session_id,
                        "delivery",
                        selected_delivery,
                        repr(exc),
                    )
                    compact_failed = True
                else:
                    if result is None or result is False:
                        log(
                            "compaction unsupported by server",
                            "user",
                            user_id,
                            "session",
                            session_id,
                        )
                        compact_failed = True
                    else:
                        compact_ok = True
                        log(
                            "compaction requested",
                            "user",
                            user_id,
                            "session",
                            session_id,
                            "tokens",
                            tokens,
                            "threshold",
                            self.threshold,
                            "delivery",
                            selected_delivery,
                            "attempt",
                            count,
                        )

        if compact_ok:
            tokens_after = tokens
            verified = False
            for attempt in range(self.compact_retries):
                if attempt > 0 and self.retry_delay_seconds > 0:
                    self._sleep(self.retry_delay_seconds)
                current = self._context_usage(session_id)
                if current is None:
                    log(
                        "compaction verification unavailable",
                        "user",
                        user_id,
                        "session",
                        session_id,
                    )
                    break
                tokens_after = usage_tokens(current)
                if tokens_after <= self.threshold:
                    verified = True
                    break
                if self._inbox_state(session_id) == "failed":
                    log(
                        "compaction failed in inbox",
                        "user",
                        user_id,
                        "session",
                        session_id,
                    )
                    break
            if verified:
                self._emit(
                    "context compacted",
                    session=session_id,
                    tokens=tokens_after,
                )
                log(
                    "context compacted",
                    "user",
                    user_id,
                    "session",
                    session_id,
                    "tokens_before",
                    tokens,
                    "tokens_after",
                    tokens_after,
                    "threshold",
                    self.threshold,
                )
                return session_id
            log(
                "context still over threshold after compaction",
                "user",
                user_id,
                "session",
                session_id,
                "tokens",
                tokens_after,
                "threshold",
                self.threshold,
            )
            compact_failed = True

        if callable(create_session):
            new_sid = self._create_session(
                create_session, create_args, create_kwargs
            )
            if new_sid:
                self._clear_compaction_count(session_id)
                self._emit(
                    "session rotated",
                    session=new_sid,
                    tokens=tokens,
                )
                log(
                    "session rotated",
                    "user",
                    user_id,
                    "old_session",
                    session_id,
                    "new_session",
                    new_sid,
                    "tokens",
                    tokens,
                    "threshold",
                    self.threshold,
                )
                return new_sid
            log(
                "session rotation returned no id",
                "user",
                user_id,
                "session",
                session_id,
            )
            return session_id
        log(
            "session over context threshold but rotation unavailable",
            "user",
            user_id,
            "session",
            session_id,
            "tokens",
            tokens,
            "threshold",
            self.threshold,
        )
        return session_id

    def ensure_session(
        self,
        user_id,
        existing_sid,
        create_session=None,
        *,
        force_new=False,
        delivery=None,
        create_args=(),
        create_kwargs=None,
    ):
        """Return a reusable session id, compacting or rotating when needed."""
        if existing_sid and not force_new:
            return self.maybe_compact(
                existing_sid,
                create_session,
                user_id=user_id,
                delivery=delivery,
                create_args=create_args,
                create_kwargs=create_kwargs,
            )
        if not callable(create_session):
            return existing_sid or ""
        new_sid = self._create_session(
            create_session, create_args, create_kwargs
        )
        if new_sid:
            log(
                "session created",
                "user",
                user_id,
                "session",
                new_sid,
                "fresh",
                True,
            )
        return new_sid

    @staticmethod
    def _create_session(create_session, create_args=(), create_kwargs=None):
        args = tuple(create_args or ())
        kwargs = dict(create_kwargs or {})
        return create_session(*args, **kwargs)
