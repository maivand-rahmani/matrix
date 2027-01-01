"""SQLite persistence for personal assistant data.

Stores reminders, todos, notes, calendar events and named agent sessions in
the shared SqliteDatabase.  All SQL statements are parameterized and every
mutation commits immediately via the database helper.
"""

from __future__ import annotations

import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    text TEXT NOT NULL,
    action_kind TEXT NOT NULL DEFAULT 'notify',
    kind TEXT NOT NULL DEFAULT 'once',
    next_run_at REAL NOT NULL,
    time_of_day TEXT NOT NULL DEFAULT '',
    weekdays TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    last_run_at REAL
);
CREATE INDEX IF NOT EXISTS idx_reminders_due
    ON reminders(enabled, next_run_at);

CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    text TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    done_at REAL
);
CREATE INDEX IF NOT EXISTS idx_todos_user ON todos(user_id, done);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id, created_at);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    start_at REAL NOT NULL,
    end_at REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id, start_at);

CREATE TABLE IF NOT EXISTS named_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    session_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE(user_id, name)
);
"""


def _norm_name(name) -> str:
    return " ".join(str(name or "").lower().replace("ё", "е").split())


def _norm_query(query) -> str:
    return " ".join(str(query or "").lower().replace("ё", "е").split())


def _row_dict(row) -> dict:
    return dict(row) if row is not None else None


def _parse_weekdays(value) -> list[int]:
    if not value:
        return []
    days = []
    for part in str(value).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            days.append(int(part))
        except ValueError:
            continue
    return days


class PersonalStore:
    """Typed accessors over the personal-data tables."""

    def __init__(self, db):
        self.db = db
        self.db.executescript(SCHEMA)

    # -- reminders ------------------------------------------------------

    @staticmethod
    def _reminder_from_row(row) -> dict:
        data = dict(row)
        data["weekdays"] = _parse_weekdays(data.get("weekdays"))
        data["enabled"] = bool(data.get("enabled"))
        return data

    def add_reminder(
        self,
        user_id: str,
        text: str,
        kind: str,
        next_run_at: float,
        time_of_day: str = "",
        weekdays=(),
        action_kind: str = "notify",
    ) -> int:
        days = ""
        if weekdays:
            days = ",".join(str(int(day)) for day in weekdays)
        return self.db.execute(
            """
            INSERT INTO reminders
                (user_id, text, action_kind, kind, next_run_at,
                 time_of_day, weekdays, enabled, created_at, last_run_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, NULL)
            """,
            (
                str(user_id),
                str(text),
                str(action_kind or "notify"),
                str(kind or "once"),
                float(next_run_at),
                str(time_of_day or ""),
                days,
                time.time(),
            ),
        )

    def list_reminders(self, user_id: str, include_disabled: bool = False):
        if include_disabled:
            rows = self.db.query(
                """
                SELECT * FROM reminders
                WHERE user_id = ?
                ORDER BY next_run_at ASC, id ASC
                """,
                (str(user_id),),
            )
        else:
            rows = self.db.query(
                """
                SELECT * FROM reminders
                WHERE user_id = ? AND enabled = 1
                ORDER BY next_run_at ASC, id ASC
                """,
                (str(user_id),),
            )
        return [self._reminder_from_row(row) for row in rows]

    def due_reminders(self, now_ts: float):
        rows = self.db.query(
            """
            SELECT * FROM reminders
            WHERE enabled = 1 AND next_run_at <= ?
            ORDER BY next_run_at ASC, id ASC
            """,
            (float(now_ts),),
        )
        return [self._reminder_from_row(row) for row in rows]

    def set_reminder_next(
        self,
        id: int,
        next_run_at: float,
        last_run_at: float | None = None,
        enabled: bool = True,
    ) -> None:
        self.db.execute(
            """
            UPDATE reminders
            SET next_run_at = ?,
                enabled = ?,
                last_run_at = COALESCE(?, last_run_at)
            WHERE id = ?
            """,
            (
                float(next_run_at),
                1 if enabled else 0,
                None if last_run_at is None else float(last_run_at),
                int(id),
            ),
        )

    def disable_reminder(self, id: int) -> None:
        self.db.execute(
            "UPDATE reminders SET enabled = 0 WHERE id = ?",
            (int(id),),
        )

    def remove_reminder(
        self,
        user_id: str,
        reminder_id: int | None = None,
        query: str = "",
    ) -> int:
        if reminder_id is not None:
            try:
                rid = int(reminder_id)
            except (TypeError, ValueError):
                return 0
            with self.db.transaction() as conn:
                cursor = conn.execute(
                    "DELETE FROM reminders WHERE user_id = ? AND id = ?",
                    (str(user_id), rid),
                )
                return int(cursor.rowcount or 0)
        needle = _norm_query(query)
        if not needle:
            return 0
        rows = self.db.query(
            "SELECT id, text FROM reminders WHERE user_id = ?",
            (str(user_id),),
        )
        ids = [
            row["id"]
            for row in rows
            if needle in _norm_query(row["text"])
        ]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM reminders WHERE user_id = ? "
                f"AND id IN ({placeholders})",
                [str(user_id), *ids],
            )
            return int(cursor.rowcount or 0)

    def get_reminder(self, user_id: str, reminder_id) -> dict | None:
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            "SELECT * FROM reminders WHERE user_id = ? AND id = ?",
            (str(user_id), rid),
        )
        return self._reminder_from_row(row) if row is not None else None

    def postpone_reminder(
        self, user_id: str, reminder_id, next_run_at: float
    ) -> bool:
        try:
            rid = int(reminder_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE reminders SET next_run_at = ?, enabled = 1 "
                "WHERE user_id = ? AND id = ?",
                (float(next_run_at), str(user_id), rid),
            )
            return bool(cursor.rowcount)

    def clear_reminders(self, user_id: str) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM reminders WHERE user_id = ?",
                (str(user_id),),
            )
            return int(cursor.rowcount or 0)

    # -- todos ----------------------------------------------------------

    @staticmethod
    def _todo_from_row(row) -> dict:
        data = dict(row)
        data["done"] = bool(data.get("done"))
        return data

    def add_todo(self, user_id: str, text: str) -> int:
        return self.db.execute(
            """
            INSERT INTO todos (user_id, text, done, created_at, done_at)
            VALUES (?, ?, 0, ?, NULL)
            """,
            (str(user_id), str(text), time.time()),
        )

    def list_todos(self, user_id: str, include_done: bool = False):
        if include_done:
            rows = self.db.query(
                """
                SELECT * FROM todos
                WHERE user_id = ?
                ORDER BY done ASC, id ASC
                """,
                (str(user_id),),
            )
        else:
            rows = self.db.query(
                """
                SELECT * FROM todos
                WHERE user_id = ? AND done = 0
                ORDER BY id ASC
                """,
                (str(user_id),),
            )
        return [self._todo_from_row(row) for row in rows]

    def _matching_todo_ids(self, user_id: str, query: str):
        needle = _norm_query(query)
        if not needle:
            return []
        rows = self.db.query(
            "SELECT id, text FROM todos WHERE user_id = ? AND done = 0",
            (str(user_id),),
        )
        return [
            row["id"]
            for row in rows
            if needle in _norm_query(row["text"])
        ]

    def complete_todo(self, user_id: str, query: str) -> int:
        ids = self._matching_todo_ids(user_id, query)
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        now = time.time()
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE todos SET done = 1, done_at = ? "
                f"WHERE user_id = ? AND id IN ({placeholders})",
                [now, str(user_id), *ids],
            )
            return int(cursor.rowcount or 0)

    def remove_todo(self, user_id: str, query: str) -> int:
        needle = _norm_query(query)
        if not needle:
            return 0
        rows = self.db.query(
            "SELECT id, text FROM todos WHERE user_id = ?",
            (str(user_id),),
        )
        ids = [
            row["id"]
            for row in rows
            if needle in _norm_query(row["text"])
        ]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM todos WHERE user_id = ? "
                f"AND id IN ({placeholders})",
                [str(user_id), *ids],
            )
            return int(cursor.rowcount or 0)

    def get_todo(self, user_id: str, todo_id) -> dict | None:
        try:
            tid = int(todo_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            "SELECT * FROM todos WHERE user_id = ? AND id = ?",
            (str(user_id), tid),
        )
        return self._todo_from_row(row) if row is not None else None

    def complete_todo_by_id(self, user_id: str, todo_id) -> bool:
        try:
            tid = int(todo_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE todos SET done = 1, done_at = ? "
                "WHERE user_id = ? AND id = ? AND done = 0",
                (time.time(), str(user_id), tid),
            )
            return bool(cursor.rowcount)

    def reopen_todo_by_id(self, user_id: str, todo_id) -> bool:
        try:
            tid = int(todo_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE todos SET done = 0, done_at = NULL "
                "WHERE user_id = ? AND id = ? AND done = 1",
                (str(user_id), tid),
            )
            return bool(cursor.rowcount)

    def remove_todo_by_id(self, user_id: str, todo_id) -> bool:
        try:
            tid = int(todo_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM todos WHERE user_id = ? AND id = ?",
                (str(user_id), tid),
            )
            return bool(cursor.rowcount)

    def clear_todos(self, user_id: str, include_done: bool = False) -> int:
        with self.db.transaction() as conn:
            if include_done:
                cursor = conn.execute(
                    "DELETE FROM todos WHERE user_id = ?",
                    (str(user_id),),
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM todos WHERE user_id = ? AND done = 0",
                    (str(user_id),),
                )
            return int(cursor.rowcount or 0)

    # -- notes ----------------------------------------------------------

    def add_note(self, user_id: str, text: str) -> int:
        return self.db.execute(
            "INSERT INTO notes (user_id, text, created_at) VALUES (?, ?, ?)",
            (str(user_id), str(text), time.time()),
        )

    def list_notes(self, user_id: str, limit: int = 20):
        rows = self.db.query(
            """
            SELECT * FROM notes
            WHERE user_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (str(user_id), int(limit)),
        )
        return [dict(row) for row in rows]

    def remove_note(self, user_id: str, query: str) -> int:
        needle = _norm_query(query)
        if not needle:
            return 0
        rows = self.db.query(
            "SELECT id, text FROM notes WHERE user_id = ?",
            (str(user_id),),
        )
        ids = [
            row["id"]
            for row in rows
            if needle in _norm_query(row["text"])
        ]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM notes WHERE user_id = ? "
                f"AND id IN ({placeholders})",
                [str(user_id), *ids],
            )
            return int(cursor.rowcount or 0)

    def get_note(self, user_id: str, note_id) -> dict | None:
        try:
            nid = int(note_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            "SELECT * FROM notes WHERE user_id = ? AND id = ?",
            (str(user_id), nid),
        )
        return dict(row) if row is not None else None

    def update_note(self, user_id: str, note_id, text: str) -> bool:
        try:
            nid = int(note_id)
        except (TypeError, ValueError):
            return False
        content = str(text or "").strip()
        if not content:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE notes SET text = ? WHERE user_id = ? AND id = ?",
                (content, str(user_id), nid),
            )
            return bool(cursor.rowcount)

    def remove_note_by_id(self, user_id: str, note_id) -> bool:
        try:
            nid = int(note_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM notes WHERE user_id = ? AND id = ?",
                (str(user_id), nid),
            )
            return bool(cursor.rowcount)

    def clear_notes(self, user_id: str) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM notes WHERE user_id = ?",
                (str(user_id),),
            )
            return int(cursor.rowcount or 0)

    # -- events ---------------------------------------------------------

    def add_event(
        self, user_id: str, title: str, start_at: float, end_at=None
    ) -> int:
        return self.db.execute(
            """
            INSERT INTO events (user_id, title, start_at, end_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                str(user_id),
                str(title),
                float(start_at),
                None if end_at is None else float(end_at),
                time.time(),
            ),
        )

    def list_events(self, user_id: str, start_ts: float, end_ts: float):
        rows = self.db.query(
            """
            SELECT * FROM events
            WHERE user_id = ? AND start_at >= ? AND start_at < ?
            ORDER BY start_at ASC, id ASC
            """,
            (str(user_id), float(start_ts), float(end_ts)),
        )
        return [dict(row) for row in rows]

    def remove_event(self, user_id: str, query: str) -> int:
        needle = _norm_query(query)
        if not needle:
            return 0
        rows = self.db.query(
            "SELECT id, title FROM events WHERE user_id = ?",
            (str(user_id),),
        )
        ids = [
            row["id"]
            for row in rows
            if needle in _norm_query(row["title"])
        ]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM events WHERE user_id = ? "
                f"AND id IN ({placeholders})",
                [str(user_id), *ids],
            )
            return int(cursor.rowcount or 0)

    def remove_event_by_id(self, user_id: str, event_id) -> bool:
        try:
            eid = int(event_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM events WHERE user_id = ? AND id = ?",
                (str(user_id), eid),
            )
            return bool(cursor.rowcount)

    def clear_events(self, user_id: str) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM events WHERE user_id = ?",
                (str(user_id),),
            )
            return int(cursor.rowcount or 0)

    # -- named sessions -------------------------------------------------

    def save_named_session(self, user_id: str, name: str, session_id: str) -> None:
        key = _norm_name(name)
        if not key:
            return
        self.db.execute(
            """
            INSERT INTO named_sessions (user_id, name, session_id, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, name)
            DO UPDATE SET session_id = excluded.session_id,
                          created_at = excluded.created_at
            """,
            (str(user_id), key, str(session_id), time.time()),
        )

    def get_named_session(self, user_id: str, name: str):
        key = _norm_name(name)
        if not key:
            return None
        row = self.db.query_one(
            """
            SELECT * FROM named_sessions
            WHERE user_id = ? AND name = ?
            """,
            (str(user_id), key),
        )
        return _row_dict(row)

    def list_named_sessions(self, user_id: str):
        rows = self.db.query(
            """
            SELECT * FROM named_sessions
            WHERE user_id = ?
            ORDER BY name ASC, id ASC
            """,
            (str(user_id),),
        )
        return [dict(row) for row in rows]

    def delete_named_session(self, user_id: str, name: str) -> bool:
        key = _norm_name(name)
        if not key:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM named_sessions WHERE user_id = ? AND name = ?",
                (str(user_id), key),
            )
            return bool(cursor.rowcount)
