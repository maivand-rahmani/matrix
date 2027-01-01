"""One row for every model call: who asked, which model, how much."""

from __future__ import annotations

import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS model_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL,
    ok INTEGER NOT NULL DEFAULT 1,
    ms INTEGER NOT NULL DEFAULT 0,
    background INTEGER NOT NULL DEFAULT 0,
    estimated INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_model_usage_ts ON model_usage(ts);
"""

_COLUMNS = (
    "ts", "role", "provider", "model", "input_tokens", "output_tokens",
    "cached_tokens", "cost_usd", "ok", "ms", "background", "estimated", "error",
)


class UsageStore:
    def __init__(self, db):
        self.db = db
        db.executescript(_SCHEMA)

    def add(self, **row) -> None:
        row.setdefault("ts", time.time())
        names = [name for name in _COLUMNS if name in row]
        marks = ",".join("?" for _ in names)
        self.db.execute(
            f"INSERT INTO model_usage ({','.join(names)}) VALUES ({marks})",
            tuple(row[name] for name in names),
        )

    def totals_since(self, since: float) -> dict:
        row = self.db.query_one(
            "SELECT COALESCE(SUM(CASE WHEN background = 1 THEN input_tokens + output_tokens END), 0) AS background_tokens, "
            "COALESCE(SUM(cost_usd), 0) AS cost_usd FROM model_usage WHERE ts >= ?",
            (since,),
        )
        return {"background_tokens": int(row["background_tokens"]), "cost_usd": float(row["cost_usd"])}

    def summary(self, since: float) -> list[dict]:
        rows = self.db.query(
            "SELECT provider, model, role, COUNT(*) AS calls, SUM(1 - ok) AS errors, "
            "SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens, "
            "SUM(cost_usd) AS cost_usd, MAX(estimated) AS estimated FROM model_usage "
            "WHERE ts >= ? GROUP BY provider, model, role ORDER BY calls DESC",
            (since,),
        )
        return [dict(row) for row in rows]

    def prune(self, before: float) -> int:
        with self.db.transaction() as conn:
            return conn.execute("DELETE FROM model_usage WHERE ts < ?", (before,)).rowcount
