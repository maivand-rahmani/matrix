"""Telegram's signed launch data: who opened the Mini App.

https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
The page is reachable from the internet, so nothing is trusted but a signature
made with the bot token.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE_SEC = 12 * 3600
# A little clock difference between Telegram and this server.
SKEW_SEC = 300
MAX_BYTES = 8192


class AuthError(Exception):
    """``reason`` is a short word for the log; it never carries the data."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _sign(fields: dict, token: str) -> str:
    check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()


def validate(init_data, token: str, *, now: float | None = None, max_age: float = MAX_AGE_SEC) -> dict:
    """The Telegram user behind ``init_data``; raises :class:`AuthError`."""
    if not token:
        raise AuthError("no_token")
    if not isinstance(init_data, str) or not init_data or len(init_data) > MAX_BYTES:
        raise AuthError("missing")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise AuthError("malformed") from None
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise AuthError("repeated_field")
    given = fields.pop("hash", "")
    # compare_digest takes only ASCII text.
    if not given or not given.isascii() or not hmac.compare_digest(_sign(fields, token), given):
        raise AuthError("signature")
    try:
        signed_at = int(fields["auth_date"])
        user = json.loads(fields["user"])
        user_id = int(user["id"])
    except (KeyError, TypeError, ValueError):
        raise AuthError("no_user") from None
    age = (time.time() if now is None else now) - signed_at
    if age > max_age or age < -SKEW_SEC:
        raise AuthError("expired")
    return {**user, "id": user_id}
