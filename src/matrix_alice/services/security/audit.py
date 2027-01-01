"""Security audit service for risky actions, confirmations and denials.

Thin, fault-tolerant layer over :class:`AuditStore`.  A missing store (for
example in degraded/no-SQLite mode) turns every operation into a safe no-op.
"""

from __future__ import annotations

from ...integrations.storage.audit_store import (
    DEFAULT_DETAIL_MAX_CHARS,
    AuditStore,
)


class AuditService:
    """Record and query security audit events.

    ``store`` may be ``None``; all write/query methods tolerate it and return
    ``None``/empty results.  Store failures are swallowed on a best-effort
    basis so audit logging never breaks the main request path.
    """

    def __init__(
        self,
        store: AuditStore | None = None,
        *,
        redact: bool = True,
        max_detail_chars=DEFAULT_DETAIL_MAX_CHARS,
    ):
        self.store = store
        self.redact = bool(redact)
        self.max_detail_chars = max_detail_chars

    @property
    def enabled(self) -> bool:
        return self.store is not None

    # -- writes ---------------------------------------------------------

    def record(
        self,
        action,
        *,
        user_id="",
        channel="",
        risk="",
        decision="",
        detail=None,
        summary="",
        trace_id="",
        ts=None,
    ):
        if self.store is None:
            return None
        try:
            return self.store.add(
                action,
                user_id=user_id,
                channel=channel,
                risk=risk,
                decision=decision,
                detail=detail,
                summary=summary,
                trace_id=trace_id,
                ts=ts,
                redact=self.redact,
                max_detail_chars=self.max_detail_chars,
            )
        except Exception:
            return None

    def record_risky_action(
        self,
        action,
        *,
        user_id="",
        channel="",
        risk="risky",
        decision="risky",
        detail=None,
        summary="",
        trace_id="",
        ts=None,
    ):
        """Record a destructive/risky action flagged by the policy."""
        return self.record(
            action,
            user_id=user_id,
            channel=channel,
            risk=risk,
            decision=decision,
            detail=detail,
            summary=summary,
            trace_id=trace_id,
            ts=ts,
        )

    # Short alias matching the common call site wording.
    record_risky = record_risky_action

    def record_confirmation(
        self,
        action,
        *,
        confirmed=None,
        user_id="",
        channel="",
        risk="",
        decision="",
        detail=None,
        summary="",
        trace_id="",
        ts=None,
    ):
        """Record confirmation request/outcome (``confirmed`` may be None)."""
        if not decision:
            if confirmed is None:
                decision = "confirmation_requested"
            elif confirmed:
                decision = "confirmed"
            else:
                decision = "rejected"
        return self.record(
            action,
            user_id=user_id,
            channel=channel,
            risk=risk,
            decision=decision,
            detail=detail,
            summary=summary,
            trace_id=trace_id,
            ts=ts,
        )

    def record_denial(
        self,
        action,
        *,
        reason="",
        user_id="",
        channel="",
        risk="",
        decision="denied",
        detail=None,
        summary="",
        trace_id="",
        ts=None,
    ):
        """Record a denied operation or declined confirmation."""
        if not summary and reason:
            summary = reason
        return self.record(
            action,
            user_id=user_id,
            channel=channel,
            risk=risk,
            decision=decision,
            detail=detail,
            summary=summary,
            trace_id=trace_id,
            ts=ts,
        )

    def record_policy_block(
        self,
        action,
        *,
        policy="",
        reason="",
        user_id="",
        channel="",
        risk="",
        decision="blocked",
        detail=None,
        summary="",
        trace_id="",
        ts=None,
    ):
        """Record a deterministic policy/agent-policy block."""
        if not risk and policy:
            risk = policy
        if not summary:
            summary = reason or policy
        if isinstance(detail, dict):
            detail = dict(detail)
            if policy:
                detail.setdefault("policy", str(policy))
            if reason:
                detail.setdefault("reason", str(reason))
        elif detail is None and (policy or reason):
            detail = {
                "policy": str(policy or ""),
                "reason": str(reason or ""),
            }
        return self.record(
            action,
            user_id=user_id,
            channel=channel,
            risk=risk,
            decision=decision,
            detail=detail,
            summary=summary,
            trace_id=trace_id,
            ts=ts,
        )

    record_policy_denial = record_policy_block

    # -- queries --------------------------------------------------------

    def query(self, **filters):
        if self.store is None:
            return []
        try:
            return self.store.list(**filters)
        except Exception:
            return []

    def recent(self, limit=100):
        if self.store is None:
            return []
        try:
            return self.store.recent(limit=limit)
        except Exception:
            return []

    def count(self, **filters):
        if self.store is None:
            return 0
        try:
            return self.store.count(**filters)
        except Exception:
            return 0

    def purge_before(self, ts=None, *, before=None, cutoff=None, now=None):
        if self.store is None:
            return 0
        value = ts
        if value is None:
            value = before if before is not None else cutoff
        if value is None:
            return 0
        try:
            return self.store.purge_before(value)
        except Exception:
            return 0

    def purge_older_than(self, max_age_seconds, now=None):
        if self.store is None:
            return 0
        try:
            return self.store.purge_older_than(
                max_age_seconds, now=now
            )
        except Exception:
            return 0


__all__ = ["AuditService"]
