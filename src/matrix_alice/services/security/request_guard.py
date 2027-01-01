"""Request guard for webhook and debug endpoints."""

from __future__ import annotations

from dataclasses import dataclass

from ...core.safety.security import (
    RateLimiter,
    check_skill_id,
    has_forwarding_headers,
    parse_allowlist,
    user_allowed,
)


@dataclass
class GuardResult:
    allowed: bool = True
    status: int = 200
    error: str = ""
    reason: str = ""


def _primary_user_id(payload) -> str:
    """Deterministically pick the first user id present in the payload."""
    if not isinstance(payload, dict):
        return ""
    session = payload.get("session")
    if isinstance(session, dict):
        user = session.get("user")
        if isinstance(user, dict):
            user_id = user.get("user_id")
            if isinstance(user_id, str) and user_id.strip():
                return user_id.strip()
        user_id = session.get("user_id")
        if isinstance(user_id, str) and user_id.strip():
            return user_id.strip()
    user_id = payload.get("user_id")
    if isinstance(user_id, str) and user_id.strip():
        return user_id.strip()
    return ""


class RequestGuard:
    """Deterministic preflight checks for webhooks and debug routes."""

    def __init__(self, settings, limiter=None):
        self.settings = settings
        if limiter is None:
            limiter = RateLimiter(
                settings.webhook_rate_limit_per_min,
                settings.webhook_rate_limit_burst,
            )
        self.limiter = limiter

    def check_webhook(
        self, payload: dict, headers=None, client_ip: str = ""
    ) -> GuardResult:
        if self.settings.webhook_verify_skill_id and not check_skill_id(
            payload, self.settings.webhook_skill_id
        ):
            return GuardResult(
                allowed=False,
                status=403,
                error="forbidden skill",
                reason="skill_id does not match",
            )
        allowlist = parse_allowlist(self.settings.webhook_user_allowlist)
        if (
            self.settings.webhook_verify_skill_id
            and not self.settings.webhook_skill_id
            and not allowlist
        ):
            # An unconfigured webhook would let anyone drive the assistant.
            return GuardResult(
                allowed=False,
                status=403,
                error="webhook is not configured",
                reason="set WEBHOOK_SKILL_ID or WEBHOOK_USER_ALLOWLIST",
            )
        if allowlist and not user_allowed(payload, allowlist):
            return GuardResult(
                allowed=False,
                status=403,
                error="forbidden user",
                reason="user is not in the allowlist",
            )
        key = _primary_user_id(payload)
        if not key:
            client = client_ip.strip() if isinstance(client_ip, str) else ""
            key = client or "anonymous"
        if not self.limiter.allow(key):
            return GuardResult(
                allowed=False,
                status=429,
                error="rate limit exceeded",
                reason=f"rate limit exceeded for {key}",
            )
        return GuardResult()

    def check_debug(self, headers) -> GuardResult:
        """Debug endpoints (/test, /jev) are local-only unless overridden."""
        if self.settings.debug_endpoints_allow_remote:
            return GuardResult()
        if has_forwarding_headers(headers):
            return GuardResult(
                allowed=False,
                status=403,
                error="debug endpoints are local only",
                reason="forwarding header present",
            )
        return GuardResult()
