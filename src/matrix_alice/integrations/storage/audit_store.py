"""SQLite-backed audit event store for security-relevant actions.

Rows record risky actions, confirmations, denials and policy blocks in the
shared :class:`SqliteDatabase`.  The schema is created with ``IF NOT EXISTS``
and missing columns are added in place for safe migration from earlier
schemas.  Detail payloads may be redacted and truncated before storage.
"""

from __future__ import annotations

import json
import time

from ...core.safety.redaction import redact_text

DEFAULT_DETAIL_MAX_CHARS = 4000

_TABLE = """
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL DEFAULT '',
    risk TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    trace_id TEXT NOT NULL DEFAULT ''
);
"""

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_audit_events_ts ON audit_events(ts);
CREATE INDEX IF NOT EXISTS idx_audit_events_user ON audit_events(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_audit_events_action ON audit_events(action);
CREATE INDEX IF NOT EXISTS idx_audit_events_decision
    ON audit_events(decision);
"""

# Columns added for schema migration. ``id`` is part of the original table.
_COLUMN_DEFS: tuple[tuple[str, str], ...] = (
    ("ts", "REAL NOT NULL DEFAULT 0"),
    ("user_id", "TEXT NOT NULL DEFAULT ''"),
    ("channel", "TEXT NOT NULL DEFAULT ''"),
    ("action", "TEXT NOT NULL DEFAULT ''"),
    ("risk", "TEXT NOT NULL DEFAULT ''"),
    ("decision", "TEXT NOT NULL DEFAULT ''"),
    ("detail", "TEXT NOT NULL DEFAULT ''"),
    ("summary", "TEXT NOT NULL DEFAULT ''"),
    ("trace_id", "TEXT NOT NULL DEFAULT ''"),
)

_COLUMNS = (
    "id, ts, user_id, channel, action, risk, decision, detail, summary, "
    "trace_id"
)

_FILTER_TEXT_COLUMNS = ("user_id", "channel", "action", "risk", "decision")


class AuditStore:
    """Persistence for audit events in the shared SQLite database."""

    def __init__(self, db):
        self.db = db
        self.db.executescript(_TABLE)
        self._migrate()
        self.db.executescript(_INDEXES)

    def _migrate(self) -> None:
        rows = self.db.query("PRAGMA table_info(audit_events)")
        existing = {row["name"] for row in rows}
        for name, definition in _COLUMN_DEFS:
            if name not in existing:
                self.db.execute(
                    f"ALTER TABLE audit_events ADD COLUMN {name} {definition}"
                )

    @staticmethod
    def _row_to_dict(row) -> dict:
        data = dict(row)
        if "id" in data:
            data["id"] = int(data["id"])
        if "ts" in data:
            try:
                data["ts"] = float(data["ts"])
            except (TypeError, ValueError):
                data["ts"] = 0.0
        return data

    @staticmethod
    def _prepare_detail(detail, *, redact: bool, max_chars) -> str:
        if detail is None:
            return ""
        if isinstance(detail, str):
            text = detail
        else:
            try:
                text = json.dumps(
                    detail, ensure_ascii=False, sort_keys=True, default=str
                )
            except (TypeError, ValueError):
                text = str(detail)
        if redact:
            text = redact_text(text)
        if max_chars is not None:
            try:
                limit = int(max_chars)
            except (TypeError, ValueError):
                limit = 0
            if limit > 0 and len(text) > limit:
                text = text[:limit]
        return text

    def add(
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
        redact: bool = True,
        max_detail_chars=DEFAULT_DETAIL_MAX_CHARS,
    ) -> int:
        if ts is None:
            ts = time.time()
        detail_text = self._prepare_detail(
            detail, redact=bool(redact), max_chars=max_detail_chars
        )
        summary_text = str(summary or "")
        if redact:
            summary_text = redact_text(summary_text)
        row_id = self.db.execute(
            """
            INSERT INTO audit_events
                (ts, user_id, channel, action, risk, decision, detail,
                 summary, trace_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                float(ts),
                str(user_id or ""),
                str(channel or ""),
                str(action or ""),
                str(risk or ""),
                str(decision or ""),
                detail_text,
                summary_text,
                str(trace_id or ""),
            ),
        )
        return int(row_id or 0)

    @staticmethod
    def _where(
        *,
        user_id=None,
        channel=None,
        action=None,
        risk=None,
        decision=None,
        since=None,
        until=None,
    ) -> tuple[str, tuple]:
        clauses: list[str] = []
        params: list = []
        values = {
            "user_id": user_id,
            "channel": channel,
            "action": action,
            "risk": risk,
            "decision": decision,
        }
        for name in _FILTER_TEXT_COLUMNS:
            value = values[name]
            if value is not None and str(value) != "":
                clauses.append(f"{name} = ?")
                params.append(str(value))
        if since is not None:
            clauses.append("ts >= ?")
            params.append(float(since))
        if until is not None:
            clauses.append("ts <= ?")
            params.append(float(until))
        if not clauses:
            return "", ()
        return " WHERE " + " AND ".join(clauses), tuple(params)

    def list(
        self,
        *,
        user_id=None,
        channel=None,
        action=None,
        risk=None,
        decision=None,
        since=None,
        until=None,
        limit: int = 100,
        offset: int = 0,
        order: str = "desc",
    ) -> list[dict]:
        try:
            lim = int(limit)
        except (TypeError, ValueError):
            lim = 100
        if lim <= 0:
            return []
        try:
            off = max(0, int(offset))
        except (TypeError, ValueError):
            off = 0
        direction = "ASC" if str(order).lower() == "asc" else "DESC"
        where, params = self._where(
            user_id=user_id,
            channel=channel,
            action=action,
            risk=risk,
            decision=decision,
            since=since,
            until=until,
        )
        rows = self.db.query(
            f"SELECT {_COLUMNS} FROM audit_events{where} "
            f"ORDER BY ts {direction}, id {direction} LIMIT ? OFFSET ?",
            params + (lim, off),
        )
        return [self._row_to_dict(row) for row in rows]

    def recent(self, limit: int = 100) -> list[dict]:
        return self.list(limit=limit)

    def get(self, event_id) -> dict | None:
        try:
            eid = int(event_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            f"SELECT {_COLUMNS} FROM audit_events WHERE id = ?",
            (eid,),
        )
        return self._row_to_dict(row) if row is not None else None

    def count(
        self,
        *,
        user_id=None,
        channel=None,
        action=None,
        risk=None,
        decision=None,
        since=None,
        until=None,
    ) -> int:
        where, params = self._where(
            user_id=user_id,
            channel=channel,
            action=action,
            risk=risk,
            decision=decision,
            since=since,
            until=until,
        )
        row = self.db.query_one(
            f"SELECT COUNT(*) AS n FROM audit_events{where}", params
        )
        return int(row["n"]) if row is not None else 0

    def purge_before(self, ts=None, *, before=None, cutoff=None) -> int:
        value = ts
        if value is None:
            value = before if before is not None else cutoff
        if value is None:
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM audit_events WHERE ts < ?", (float(value),)
            )
            return int(cursor.rowcount or 0)

    def purge_older_than(self, max_age_seconds, now=None) -> int:
        """Delete events older than ``max_age_seconds`` seconds.

        Non-positive values are treated as disabled and delete nothing.
        """
        try:
            age = float(max_age_seconds)
        except (TypeError, ValueError):
            return 0
        if age <= 0:
            return 0
        current = time.time() if now is None else float(now)
        return self.purge_before(current - age)

    def purge_older_than_days(self, days, now=None) -> int:
        try:
            value = float(days)
        except (TypeError, ValueError):
            return 0
        if value <= 0:
            return 0
        return self.purge_older_than(value * 86400.0, now=now)

    # Friendly alias for maintenance callers.
    purge_retention = purge_older_than


__all__ = ["AuditStore", "DEFAULT_DETAIL_MAX_CHARS"]
