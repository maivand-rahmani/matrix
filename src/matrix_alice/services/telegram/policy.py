"""Access roles, allowlists, rate limits and notification policy."""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime, timezone

from ...observability import log

ROLE_ORDER = {
    "blocked": 0,
    "readonly": 1,
    "user": 2,
    "admin": 3,
    "owner": 4,
}

_READONLY_COMMANDS = {
    "start",
    "menu",
    "help",
    "ping",
    "version",
    "status",
    "sessions",
    "uptime",
    "profile",
    "whoami",
    "settings",
    "disk",
    "servers",
    "jobs",
    "context",
    "digest",
    "search",
    "calendar",
}


def _split_ids(raw) -> set[str]:
    result = set()
    for part in str(raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        result.add(item)
        if item.startswith("tg:"):
            result.add(item[3:])
        else:
            result.add(f"tg:{item}")
    return result


def _parse_hhmm(value: str) -> int | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        hour, minute = raw.split(":", 1)
        h = int(hour)
        m = int(minute)
    except (TypeError, ValueError):
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


def _in_quiet_range(minutes: int, start: int, end: int) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


class RateLimiter:
    """Small in-memory sliding-window rate limiter per key."""

    def __init__(self, now_fn=time.time):
        self._now = now_fn
        self._lock = threading.Lock()
        self._hits: dict[str, deque] = {}
        self._last: dict[str, float] = {}

    def allow(
        self,
        key,
        *,
        per_minute: int = 60,
        burst: int = 20,
        min_interval: float = 0.0,
    ) -> tuple[bool, float]:
        now = float(self._now())
        per_minute = max(0, int(per_minute or 0))
        burst = max(1, int(burst or 1))
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                hits = deque()
                self._hits[key] = hits
            cutoff = now - 60.0
            while hits and hits[0] < cutoff:
                hits.popleft()
            if min_interval > 0:
                last = self._last.get(key)
                if last is not None and now - last < min_interval:
                    return False, max(0.1, min_interval - (now - last))
            if per_minute and len(hits) >= per_minute:
                retry = max(0.1, 60.0 - (now - hits[0]))
                return False, retry
            recent = 0
            cutoff_burst = now - max(1.0, 60.0 / max(1, burst))
            for ts in reversed(hits):
                if ts < cutoff_burst:
                    break
                recent += 1
            if recent >= burst:
                return False, max(0.1, 1.0)
            hits.append(now)
            self._last[key] = now
            if len(self._hits) > 5000:
                for dead_key in list(self._hits)[:500]:
                    if dead_key != key and not self._hits.get(dead_key):
                        self._hits.pop(dead_key, None)
            return True, 0.0

    def reset(self, key=None):
        with self._lock:
            if key is None:
                self._hits.clear()
                self._last.clear()
            else:
                self._hits.pop(key, None)
                self._last.pop(key, None)


class TelegramPolicy:
    """Determines roles, command permissions and proactive notification rules."""

    def __init__(self, settings, store=None, now_fn=time.time):
        self.settings = settings
        self.store = store
        self._now = now_fn
        self.owner_ids = _split_ids(
            getattr(settings, "telegram_owner_user_ids", "")
        )
        default_chat = str(
            getattr(settings, "telegram_chat_id", "") or ""
        ).strip()
        if default_chat:
            self.owner_ids.update(_split_ids(default_chat))
        self.allowed_chat_ids = _split_ids(
            getattr(settings, "telegram_allowed_chat_ids", "")
        )
        self.allowed_user_ids = _split_ids(
            getattr(settings, "telegram_allowed_user_ids", "")
        )
        self.access_mode = (
            str(getattr(settings, "telegram_access_mode", "allowlist") or "allowlist")
            .strip()
            .lower()
        )
        if self.access_mode not in ("allowlist", "open", "default-chat"):
            self.access_mode = "allowlist"
        self.default_chat_id = default_chat
        self.rate_limiter = RateLimiter(now_fn=now_fn)

    @property
    def has_allowlist(self) -> bool:
        return bool(self.allowed_chat_ids or self.allowed_user_ids)

    def is_owner(self, user_id, chat_id="") -> bool:
        candidates = {str(user_id or ""), f"tg:{user_id}" if user_id else ""}
        chat = str(chat_id or "")
        if chat and chat in self.owner_ids:
            return True
        if f"tg:{user_id}" in self.owner_ids:
            return True
        return bool(candidates & self.owner_ids)

    def _chat_allowed(self, chat_id) -> bool:
        if not self.allowed_chat_ids:
            return True
        return str(chat_id or "") in self.allowed_chat_ids

    def _user_allowed(self, user_id, chat_id="") -> bool:
        if not self.allowed_user_ids:
            return True
        candidates = {str(user_id or ""), f"tg:{user_id}" if user_id else ""}
        candidates.add(str(chat_id or ""))
        return bool(candidates & self.allowed_user_ids)

    def role_for(
        self,
        user_id,
        chat_id="",
        chat_type="private",
        chat_record=None,
    ) -> str:
        user = str(user_id or "").strip()
        chat = str(chat_id or "").strip()
        if self.is_owner(user, chat):
            return "owner"
        record = chat_record
        if record is None and self.store is not None:
            try:
                record = self.store.get_chat(chat)
            except Exception:
                record = None
        stored_role = str((record or {}).get("role") or "").strip().lower()
        if stored_role == "blocked":
            return "blocked"
        if self.access_mode == "open":
            if stored_role in ("admin", "readonly", "user"):
                return stored_role
            return "user"
        if self.access_mode == "default-chat":
            allowed = bool(self.default_chat_id) and (
                chat == self.default_chat_id
                or f"tg:{chat}" == self.default_chat_id
                or f"tg:{user}" == self.default_chat_id
            )
            if not allowed:
                return "blocked"
            if stored_role in ("admin", "readonly", "user"):
                return stored_role
            return "admin"
        # allowlist mode
        if not self._chat_allowed(chat):
            return "blocked"
        if not self._user_allowed(user, chat):
            return "blocked"
        is_group = str(chat_type or "private") not in ("private", "channel")
        if is_group and not self.has_allowlist:
            return "blocked"
        if stored_role in ("admin", "readonly", "user"):
            return stored_role
        if self.allowed_user_ids and user and str(user) in self.allowed_user_ids:
            return "admin"
        return "user"

    @staticmethod
    def can_command(role: str, spec) -> bool:
        level = ROLE_ORDER.get(str(role or "blocked"), 0)
        if level <= 0:
            return False
        roles = tuple(getattr(spec, "roles", ()) or ("user",))
        requires_admin = "admin" in roles
        if requires_admin:
            return level >= ROLE_ORDER["admin"]
        if level <= ROLE_ORDER["readonly"]:
            return getattr(spec, "name", "") in _READONLY_COMMANDS
        return level >= ROLE_ORDER["user"]

    def check_rate(self, chat_id, user_id) -> tuple[bool, float]:
        key = f"{chat_id}:{user_id}"
        try:
            per_min = int(getattr(self.settings, "telegram_rate_limit_per_min", 60))
            burst = int(getattr(self.settings, "telegram_rate_limit_burst", 20))
        except (TypeError, ValueError):
            per_min, burst = 60, 20
        return self.rate_limiter.allow(
            key, per_minute=per_min, burst=burst
        )

    def _tzinfo(self):
        name = str(getattr(self.settings, "user_timezone", "") or "").strip()
        if name:
            try:
                from ...core.preferences import timezone_from_name

                tz = timezone_from_name(name)
                if tz is not None:
                    return tz
            except Exception:
                pass
        return timezone.utc

    def is_quiet(self, chat_record, now=None) -> bool:
        record = chat_record or {}
        start = _parse_hhmm(record.get("quiet_start"))
        end = _parse_hhmm(record.get("quiet_end"))
        if start is None or end is None:
            return False
        ts = float(self._now() if now is None else now)
        local = datetime.fromtimestamp(ts, self._tzinfo())
        minutes = local.hour * 60 + local.minute
        return _in_quiet_range(minutes, start, end)

    def notifications_allowed(
        self, chat_id, *, critical: bool = False, chat_record=None, now=None
    ) -> bool:
        ts = float(self._now() if now is None else now)
        if self.store is not None and chat_record is None:
            try:
                chat_record = self.store.get_chat(chat_id)
            except Exception:
                chat_record = None
        record = chat_record or {}
        if record and not record.get("notifications_enabled", True):
            return False
        muted_until = record.get("muted_until")
        if muted_until:
            try:
                if float(muted_until) > ts:
                    return False
            except (TypeError, ValueError):
                pass
        if not critical and self.is_quiet(record, now=ts):
            return False
        if not critical and self.store is not None:
            try:
                muted = self.store.get_alerts_muted_until()
                if muted and float(muted) > ts:
                    return False
            except Exception:
                pass
        return True

    def audit_denial(self, reason, *, user_id="", chat_id="", action=""):
        log(
            "telegram access denied",
            "reason",
            reason,
            "user",
            user_id,
            "chat",
            chat_id,
            "action",
            action,
        )


__all__ = ["RateLimiter", "TelegramPolicy", "ROLE_ORDER"]
