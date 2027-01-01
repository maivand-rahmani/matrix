"""SQLite-backed persistence for per-user dialogue preferences."""

from __future__ import annotations

import time

from ...core.preferences import RESPONSE_STYLES, UserPreferences

_SCHEMA = """
CREATE TABLE IF NOT EXISTS preferences (
    user_id TEXT PRIMARY KEY,
    response_style TEXT NOT NULL DEFAULT 'normal',
    avoid_tech INTEGER NOT NULL DEFAULT 0,
    prefer_telegram INTEGER NOT NULL DEFAULT 0,
    quiet INTEGER NOT NULL DEFAULT 0,
    quiet_start TEXT NOT NULL DEFAULT '',
    quiet_end TEXT NOT NULL DEFAULT '',
    timezone TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
)
"""

_BOOL_FIELDS = ("avoid_tech", "prefer_telegram", "quiet")
_FIELDS = (
    "response_style",
    "avoid_tech",
    "prefer_telegram",
    "quiet",
    "quiet_start",
    "quiet_end",
    "timezone",
)


class PreferencesStore:
    """Read/write user preferences in the shared SQLite database."""

    def __init__(self, db):
        self.db = db
        self.db.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns introduced after the initial schema (safe, idempotent)."""
        rows = self.db.query("PRAGMA table_info(preferences)")
        columns = {row["name"] for row in rows}
        if "timezone" not in columns:
            self.db.execute(
                "ALTER TABLE preferences "
                "ADD COLUMN timezone TEXT NOT NULL DEFAULT ''"
            )

    def get(self, user_id) -> UserPreferences:
        row = self.db.query_one(
            "SELECT response_style, avoid_tech, prefer_telegram, quiet, "
            "quiet_start, quiet_end, timezone "
            "FROM preferences WHERE user_id = ?",
            (str(user_id),),
        )
        if row is None:
            return UserPreferences()
        style = row["response_style"]
        if style not in RESPONSE_STYLES:
            style = "normal"
        return UserPreferences(
            response_style=style,
            avoid_tech=bool(row["avoid_tech"]),
            prefer_telegram=bool(row["prefer_telegram"]),
            quiet=bool(row["quiet"]),
            quiet_start=str(row["quiet_start"] or ""),
            quiet_end=str(row["quiet_end"] or ""),
            timezone=str(row["timezone"] or ""),
        )

    def update(self, user_id, **fields) -> UserPreferences:
        current = self.get(user_id)
        data: dict[str, object] = {
            "response_style": current.response_style,
            "avoid_tech": current.avoid_tech,
            "prefer_telegram": current.prefer_telegram,
            "quiet": current.quiet,
            "quiet_start": current.quiet_start,
            "quiet_end": current.quiet_end,
            "timezone": current.timezone,
        }
        for key, value in fields.items():
            if key not in _FIELDS:
                continue
            if key == "response_style":
                if value in RESPONSE_STYLES:
                    data[key] = value
            elif key in _BOOL_FIELDS:
                data[key] = bool(value)
            else:
                data[key] = str(value or "").strip()

        now = time.time()
        self.db.execute(
            "INSERT INTO preferences ("
            "user_id, response_style, avoid_tech, prefer_telegram, quiet, "
            "quiet_start, quiet_end, timezone, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "response_style=excluded.response_style, "
            "avoid_tech=excluded.avoid_tech, "
            "prefer_telegram=excluded.prefer_telegram, "
            "quiet=excluded.quiet, "
            "quiet_start=excluded.quiet_start, "
            "quiet_end=excluded.quiet_end, "
            "timezone=excluded.timezone, "
            "updated_at=excluded.updated_at",
            (
                str(user_id),
                data["response_style"],
                int(bool(data["avoid_tech"])),
                int(bool(data["prefer_telegram"])),
                int(bool(data["quiet"])),
                data["quiet_start"],
                data["quiet_end"],
                data["timezone"],
                now,
            ),
        )
        return self.get(user_id)

    def clear(self, user_id) -> None:
        self.db.execute(
            "DELETE FROM preferences WHERE user_id = ?", (str(user_id),)
        )
