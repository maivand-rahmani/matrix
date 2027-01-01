"""Core webhook security helpers: rate limiting, allowlists and headers.

Pure, in-process logic with no I/O so it stays deterministic in tests.
"""

from __future__ import annotations

import threading
import time


class RateLimiter:
    """Thread-safe per-key token bucket rate limiter.

    ``rate_per_min`` is the sustained number of allowed requests per minute
    for each key; ``burst`` is the bucket capacity (maximum immediate burst).
    Non-positive configuration fails closed (all requests denied).
    """

    def __init__(self, rate_per_min, burst, clock=time.monotonic):
        try:
            self.rate_per_min = float(rate_per_min)
        except (TypeError, ValueError):
            self.rate_per_min = 0.0
        try:
            self.burst = float(burst)
        except (TypeError, ValueError):
            self.burst = 0.0
        self.clock = clock
        self._rate_per_sec = self.rate_per_min / 60.0
        self._lock = threading.Lock()
        self._buckets: dict[object, tuple[float, float]] = {}

    def allow(self, key) -> bool:
        """Consume one token for ``key``; False when the bucket is empty."""
        if self.rate_per_min <= 0 or self.burst <= 0:
            return False
        now = float(self.clock())
        with self._lock:
            tokens, last = self._buckets.get(key, (self.burst, now))
            elapsed = now - last
            if elapsed > 0:
                tokens = min(self.burst, tokens + elapsed * self._rate_per_sec)
                last = now
            if tokens >= 1.0:
                tokens -= 1.0
                allowed = True
            else:
                allowed = False
            self._buckets[key] = (tokens, last)
            return allowed


def check_skill_id(payload: dict, expected: str) -> bool:
    """True when the payload carries ``expected`` as its skill id.

    An empty ``expected`` disables the check.  The session-level skill id
    takes precedence over a top-level one, mirroring the webhook payload.
    """
    if not expected:
        return True
    if not isinstance(payload, dict):
        return False
    session = payload.get("session")
    actual = session.get("skill_id") if isinstance(session, dict) else None
    if not actual:
        actual = payload.get("skill_id")
    return isinstance(actual, str) and actual == expected


def parse_allowlist(raw: str) -> set[str]:
    """Parse a comma/space separated allowlist string into a set of ids."""
    if not raw:
        return set()
    text = str(raw).replace(",", " ")
    return {part.strip() for part in text.split() if part.strip()}


def _clean_user_id(value) -> str:
    if isinstance(value, str):
        value = value.strip()
        if value:
            return value
    return ""


def extract_user_ids(payload: dict) -> set[str]:
    """Extract all non-empty string user ids from known payload locations."""
    ids: set[str] = set()
    if not isinstance(payload, dict):
        return ids
    session = payload.get("session")
    if isinstance(session, dict):
        user = session.get("user")
        if isinstance(user, dict):
            user_id = _clean_user_id(user.get("user_id"))
            if user_id:
                ids.add(user_id)
        user_id = _clean_user_id(session.get("user_id"))
        if user_id:
            ids.add(user_id)
    user_id = _clean_user_id(payload.get("user_id"))
    if user_id:
        ids.add(user_id)
    return ids


def user_allowed(payload: dict, allowlist: set[str]) -> bool:
    """True when the allowlist is empty or a payload user id is listed."""
    allowed = set(allowlist or ())
    if not allowed:
        return True
    return bool(extract_user_ids(payload) & allowed)


_FORWARDING_HEADERS = frozenset({"x-forwarded-for", "forwarded"})


def _header_items(headers):
    if headers is None:
        return []
    if hasattr(headers, "items"):
        try:
            return list(headers.items())
        except Exception:
            pass
    try:
        return list(headers)
    except TypeError:
        return []


def has_forwarding_headers(headers) -> bool:
    """Case-insensitive presence of a non-empty X-Forwarded-For/Forwarded.

    Header containers may be plain dicts, lists of pairs, or
    ``email.message.Message`` style objects exposing ``items()``.
    """
    for key, value in _header_items(headers):
        try:
            name = str(key).strip().lower()
        except Exception:
            continue
        if name not in _FORWARDING_HEADERS:
            continue
        if isinstance(value, (list, tuple)):
            if any(str(item).strip() for item in value):
                return True
        elif value is not None and str(value).strip():
            return True
    return False
