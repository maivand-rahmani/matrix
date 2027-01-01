"""The durable queue of events and who has already handled each."""

from __future__ import annotations

import json
import time

from ...core.events import Event

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bus_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    key TEXT UNIQUE,
    untrusted INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS bus_handled (
    event_id INTEGER NOT NULL,
    handler TEXT NOT NULL,
    PRIMARY KEY (event_id, handler)
);
CREATE INDEX IF NOT EXISTS idx_bus_due ON bus_events(status, next_attempt_at);
"""


def _event(row) -> Event:
    return Event(
        type=row["type"], subject=row["subject"], payload=json.loads(row["payload"] or "{}"),
        source=row["source"], user_id=row["user_id"], key=row["key"] or "",
        untrusted=bool(row["untrusted"]), id=row["id"], created_at=row["created_at"],
        attempts=row["attempts"],
    )


class EventStore:
    def __init__(self, db):
        self.db = db
        db.executescript(_SCHEMA)

    def add(self, event: Event) -> int:
        """The new event's id, or 0 when its key was already seen."""
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO bus_events (type, subject, payload, source, user_id, key, "
                "untrusted, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.type, event.subject[:500],
                    json.dumps(event.payload, ensure_ascii=False)[:20000],
                    event.source, event.user_id, event.key or None,
                    int(event.untrusted), event.created_at or time.time(),
                ),
            )
            return int(cursor.lastrowid) if cursor.rowcount else 0

    def due(self, now: float, limit: int = 100) -> list[Event]:
        rows = self.db.query(
            "SELECT * FROM bus_events WHERE status = 'new' AND next_attempt_at <= ? ORDER BY id LIMIT ?",
            (now, limit),
        )
        return [_event(row) for row in rows]

    def next_due_at(self) -> float | None:
        row = self.db.query_one("SELECT MIN(next_attempt_at) AS at FROM bus_events WHERE status = 'new'")
        return None if row is None or row["at"] is None else float(row["at"])

    def handled(self, event_id) -> set[str]:
        rows = self.db.query("SELECT handler FROM bus_handled WHERE event_id = ?", (event_id,))
        return {row["handler"] for row in rows}

    def mark(self, event_id, handler: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO bus_handled (event_id, handler) VALUES (?, ?)",
            (event_id, handler),
        )

    def finish(self, event_id, status="done", outcome="") -> None:
        self.db.execute(
            "UPDATE bus_events SET status = ?, outcome = ? WHERE id = ?",
            (status, outcome[:500], event_id),
        )

    def retry(self, event_id, at: float, error: str) -> None:
        self.db.execute(
            "UPDATE bus_events SET attempts = attempts + 1, next_attempt_at = ?, outcome = ? WHERE id = ?",
            (at, error[:500], event_id),
        )

    def recent(self, limit: int = 20) -> list[dict]:
        rows = self.db.query(
            "SELECT id, type, subject, source, status, outcome, created_at FROM bus_events "
            "ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in rows]

    def prune(self, before: float) -> int:
        """Drop old settled events; their keys are forgotten with them."""
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM bus_handled WHERE event_id IN "
                "(SELECT id FROM bus_events WHERE status != 'new' AND created_at < ?)",
                (before,),
            )
            return conn.execute(
                "DELETE FROM bus_events WHERE status != 'new' AND created_at < ?", (before,)
            ).rowcount
