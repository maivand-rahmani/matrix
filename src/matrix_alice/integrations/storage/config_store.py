"""Settings changed at run time, shared by every process that opens the file."""

from __future__ import annotations

import json
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS matrix_config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


class ConfigStore:
    def __init__(self, db):
        self.db = db
        db.executescript(_SCHEMA)

    def get(self, key: str, default=None):
        row = self.db.query_one("SELECT value FROM matrix_config WHERE key = ?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except ValueError:
            return default

    def set(self, key: str, value) -> None:
        self.db.execute(
            "INSERT INTO matrix_config (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
            "updated_at = excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), time.time()),
        )

    def delete(self, key: str) -> bool:
        with self.db.transaction() as conn:
            return bool(conn.execute("DELETE FROM matrix_config WHERE key = ?", (key,)).rowcount)

    def items(self, prefix: str) -> dict:
        """Every value under ``prefix``, keyed by what follows it."""
        rows = self.db.query(
            "SELECT key, value FROM matrix_config WHERE substr(key, 1, ?) = ? ORDER BY key",
            (len(prefix), prefix),
        )
        found = {}
        for row in rows:
            try:
                found[row["key"][len(prefix):]] = json.loads(row["value"])
            except ValueError:
                continue
        return found
