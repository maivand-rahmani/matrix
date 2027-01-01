"""SQLite-backed store for request and answer metrics."""

from __future__ import annotations

import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    inline INTEGER NOT NULL DEFAULT 0,
    total_ms INTEGER NOT NULL DEFAULT 0,
    jev_ms INTEGER NOT NULL DEFAULT 0,
    answer_ms INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_metrics_ts ON metrics(ts);
CREATE INDEX IF NOT EXISTS idx_metrics_kind ON metrics(kind);
"""

_COLUMNS = (
    "id, ts, kind, path, user_id, tier, model, inline, total_ms, jev_ms, "
    "answer_ms, ok, detail"
)


class MetricsStore:
    """Persistence for request/answer timing rows in the shared SQLite DB."""

    def __init__(self, db):
        self.db = db
        self.db.executescript(_SCHEMA)

    @staticmethod
    def _row_to_dict(row) -> dict:
        return {
            "id": row["id"],
            "ts": row["ts"],
            "kind": row["kind"],
            "path": row["path"],
            "user_id": row["user_id"],
            "tier": row["tier"],
            "model": row["model"],
            "inline": bool(row["inline"]),
            "total_ms": row["total_ms"],
            "jev_ms": row["jev_ms"],
            "answer_ms": row["answer_ms"],
            "ok": bool(row["ok"]),
            "detail": row["detail"],
        }

    def record(
        self,
        kind,
        *,
        ts=None,
        path="",
        user_id="",
        tier="",
        model="",
        inline=False,
        total_ms=0,
        jev_ms=0,
        answer_ms=0,
        ok=True,
        detail="",
    ) -> int:
        if ts is None:
            ts = time.time()
        row_id = self.db.execute(
            "INSERT INTO metrics ("
            "ts, kind, path, user_id, tier, model, inline, total_ms, jev_ms, "
            "answer_ms, ok, detail"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                float(ts),
                str(kind),
                str(path),
                str(user_id),
                str(tier),
                str(model),
                1 if inline else 0,
                int(total_ms or 0),
                int(jev_ms or 0),
                int(answer_ms or 0),
                1 if ok else 0,
                str(detail),
            ),
        )
        return int(row_id or 0)

    def recent(self, limit=100) -> list[dict]:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 100
        if limit <= 0:
            return []
        rows = self.db.query(
            f"SELECT {_COLUMNS} FROM metrics "
            "ORDER BY ts DESC, id DESC LIMIT ?",
            (limit,),
        )
        return [self._row_to_dict(row) for row in rows]

    def rows_since(self, since_ts) -> list[dict]:
        rows = self.db.query(
            f"SELECT {_COLUMNS} FROM metrics "
            "WHERE ts >= ? ORDER BY ts ASC, id ASC",
            (float(since_ts),),
        )
        return [self._row_to_dict(row) for row in rows]

    def purge_before(self, ts) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM metrics WHERE ts < ?", (float(ts),)
            )
            return int(cursor.rowcount or 0)
