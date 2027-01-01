"""SQLite-backed durable delivery outbox and bridge state.

The outbox keeps failed deliveries (Telegram first) so they can be retried
with exponential backoff even across process restarts.  The same store also
persists the Telegram long-polling update offset in a small key/value table.
"""

from __future__ import annotations

import json
import sqlite3
import time

from ...observability import log

_OUTBOX_TABLE = "delivery_outbox"
_STATE_TABLE = "bridge_state"

_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS delivery_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL DEFAULT '',
    recipient TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    parse_mode TEXT,
    buttons TEXT,
    dedupe_key TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0,
    delivered_at REAL
);
CREATE TABLE IF NOT EXISTS bridge_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
"""

_OUTBOX_COLUMN_DEFS = {
    "channel": "TEXT NOT NULL DEFAULT ''",
    "recipient": "TEXT NOT NULL DEFAULT ''",
    "text": "TEXT NOT NULL DEFAULT ''",
    "payload": "TEXT NOT NULL DEFAULT '{}'",
    "parse_mode": "TEXT",
    "buttons": "TEXT",
    "dedupe_key": "TEXT",
    "status": "TEXT NOT NULL DEFAULT 'pending'",
    "attempts": "INTEGER NOT NULL DEFAULT 0",
    "max_attempts": "INTEGER NOT NULL DEFAULT 5",
    "next_attempt_at": "REAL NOT NULL DEFAULT 0",
    "last_error": "TEXT NOT NULL DEFAULT ''",
    "created_at": "REAL NOT NULL DEFAULT 0",
    "updated_at": "REAL NOT NULL DEFAULT 0",
    "delivered_at": "REAL",
}

_STATE_COLUMN_DEFS = {
    "value": "TEXT NOT NULL DEFAULT ''",
    "updated_at": "REAL NOT NULL DEFAULT 0",
}

_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_delivery_outbox_due "
    "ON delivery_outbox(status, next_attempt_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_delivery_outbox_dedupe "
    "ON delivery_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL",
)

_COLUMNS = (
    "id, channel, recipient, text, payload, parse_mode, buttons, "
    "dedupe_key, status, attempts, max_attempts, next_attempt_at, "
    "last_error, created_at, updated_at, delivered_at"
)

_INSERT_SQL = (
    "INSERT INTO delivery_outbox ("
    "channel, recipient, text, payload, parse_mode, buttons, dedupe_key, "
    "status, attempts, max_attempts, next_attempt_at, last_error, "
    "created_at, updated_at, delivered_at"
    ") VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, '', ?, ?, NULL)"
)

BRIDGE_OFFSET_KEY = "telegram_update_offset"


def _first_attr(settings, names, default):
    if settings is None:
        return default
    for name in names:
        if not hasattr(settings, name):
            continue
        value = getattr(settings, name)
        if value is not None:
            return value
    return default


def _positive_float(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return number


def _positive_int(value, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return number


def _json_text(value, default):
    if value is None:
        return default
    if isinstance(value, str):
        return value
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    except (TypeError, ValueError):
        return default


class OutboxStore:
    """Durable delivery queue plus Telegram bridge state in SQLite."""

    def __init__(
        self,
        db,
        settings=None,
        *,
        backoff_base=None,
        backoff_cap=None,
        max_attempts=None,
        now_fn=None,
    ):
        self.db = db
        self.settings = settings
        self._now_fn = now_fn or time.time
        if backoff_base is None:
            backoff_base = _first_attr(
                settings,
                (
                    "delivery_outbox_backoff_base",
                    "delivery_outbox_backoff_seconds",
                    "delivery_retry_backoff_base",
                    "outbox_backoff_base",
                ),
                2.0,
            )
        if backoff_cap is None:
            backoff_cap = _first_attr(
                settings,
                (
                    "delivery_outbox_backoff_max",
                    "delivery_outbox_max_backoff_seconds",
                    "delivery_outbox_backoff_cap",
                    "delivery_retry_backoff_max",
                    "delivery_retry_backoff_cap",
                    "outbox_backoff_max",
                    "outbox_backoff_cap",
                ),
                3600.0,
            )
        if max_attempts is None:
            max_attempts = _first_attr(
                settings,
                (
                    "delivery_outbox_max_attempts",
                    "delivery_retry_max_attempts",
                    "outbox_max_attempts",
                ),
                5,
            )
        self.backoff_base = _positive_float(backoff_base, 2.0)
        cap = _positive_float(backoff_cap, 3600.0)
        self.backoff_cap = max(self.backoff_base, cap)
        self.max_attempts = _positive_int(max_attempts, 5)
        self._ensure_schema()

    # -- schema / migrations ---------------------------------------------

    def _ensure_schema(self):
        self.db.executescript(_BASE_SCHEMA)
        self._migrate_columns(_OUTBOX_TABLE, _OUTBOX_COLUMN_DEFS)
        self._migrate_columns(_STATE_TABLE, _STATE_COLUMN_DEFS)
        for statement in _INDEX_STATEMENTS:
            try:
                self.db.executescript(statement)
            except sqlite3.DatabaseError as exc:
                # Existing duplicate rows in a migrated database must not
                # prevent the store from opening; enqueue still checks the
                # dedupe key before inserting.
                log("outbox index migration skipped", repr(exc))

    def _migrate_columns(self, table: str, column_defs: dict) -> None:
        try:
            rows = self.db.query(f"PRAGMA table_info({table})")
        except sqlite3.DatabaseError as exc:
            log("outbox schema inspection failed", table, repr(exc))
            return
        existing = {str(row["name"]) for row in rows}
        for name, ddl in column_defs.items():
            if name in existing:
                continue
            try:
                self.db.execute(
                    f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"
                )
            except sqlite3.DatabaseError as exc:
                log("outbox column migration failed", table, name, repr(exc))

    # -- helpers ---------------------------------------------------------

    def _now(self) -> float:
        try:
            return float(self._now_fn())
        except Exception:
            return time.time()

    @staticmethod
    def _row_to_dict(row) -> dict:
        payload_raw = row["payload"]
        buttons_raw = row["buttons"]
        try:
            payload = json.loads(payload_raw) if payload_raw else {}
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        buttons = None
        if buttons_raw:
            try:
                buttons = json.loads(buttons_raw)
            except (TypeError, ValueError):
                buttons = buttons_raw
        return {
            "id": int(row["id"]),
            "channel": str(row["channel"] or ""),
            "recipient": str(row["recipient"] or ""),
            "text": str(row["text"] or ""),
            "payload": payload,
            "parse_mode": row["parse_mode"],
            "buttons": buttons,
            "dedupe_key": row["dedupe_key"],
            "status": str(row["status"] or "pending"),
            "attempts": int(row["attempts"] or 0),
            "max_attempts": _row_max_attempts(row),
            "next_attempt_at": float(row["next_attempt_at"] or 0.0),
            "last_error": str(row["last_error"] or ""),
            "created_at": float(row["created_at"] or 0.0),
            "updated_at": float(row["updated_at"] or 0.0),
            "delivered_at": (
                float(row["delivered_at"])
                if row["delivered_at"] is not None
                else None
            ),
        }

    # -- enqueue / query -------------------------------------------------

    def enqueue(
        self,
        channel,
        recipient,
        text,
        *,
        payload=None,
        parse_mode=None,
        buttons=None,
        dedupe_key=None,
        max_attempts=None,
        now=None,
        next_attempt_at=None,
    ) -> int:
        now_ts = self._now() if now is None else float(now)
        due_ts = now_ts if next_attempt_at is None else float(next_attempt_at)
        key = str(dedupe_key).strip() if dedupe_key is not None else ""
        key = key or None
        resolved_max = _positive_int(max_attempts, self.max_attempts)
        params = (
            str(channel or ""),
            str(recipient or ""),
            str(text or ""),
            _json_text(payload, "{}"),
            str(parse_mode) if parse_mode is not None else None,
            _json_text(buttons, None),
            key,
            resolved_max,
            due_ts,
            now_ts,
            now_ts,
        )
        with self.db.transaction() as conn:
            if key is not None:
                row = conn.execute(
                    f"SELECT id FROM {_OUTBOX_TABLE} WHERE dedupe_key = ?",
                    (key,),
                ).fetchone()
                if row is not None:
                    return int(row["id"])
            cursor = conn.execute(_INSERT_SQL, params)
            return int(cursor.lastrowid or 0)

    def get(self, entry_id: int) -> dict | None:
        row = self.db.query_one(
            f"SELECT {_COLUMNS} FROM {_OUTBOX_TABLE} WHERE id = ?",
            (int(entry_id),),
        )
        return self._row_to_dict(row) if row is not None else None

    def pending_due(self, now=None, limit: int = 50) -> list[dict]:
        now_ts = self._now() if now is None else float(now)
        try:
            lim = int(limit)
        except (TypeError, ValueError):
            lim = 50
        if lim <= 0:
            return []
        rows = self.db.query(
            f"SELECT {_COLUMNS} FROM {_OUTBOX_TABLE} "
            "WHERE status IN ('pending', 'failed') "
            "AND attempts < max_attempts "
            "AND next_attempt_at <= ? "
            "ORDER BY next_attempt_at ASC, id ASC LIMIT ?",
            (now_ts, lim),
        )
        return [self._row_to_dict(row) for row in rows]

    # -- state transitions -----------------------------------------------

    def mark_sending(self, entry_id: int, now=None) -> bool:
        now_ts = self._now() if now is None else float(now)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE {_OUTBOX_TABLE} "
                "SET status = 'sending', updated_at = ? "
                "WHERE id = ? AND status IN ('pending', 'failed') "
                "AND attempts < max_attempts",
                (now_ts, int(entry_id)),
            )
            return cursor.rowcount > 0

    def claim(self, entry_id: int, now=None) -> bool:
        return self.mark_sending(entry_id, now=now)

    def mark_delivered(self, entry_id: int, now=None) -> bool:
        now_ts = self._now() if now is None else float(now)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE {_OUTBOX_TABLE} "
                "SET status = 'delivered', delivered_at = ?, updated_at = ?, "
                "last_error = '' "
                "WHERE id = ? AND status != 'delivered'",
                (now_ts, now_ts, int(entry_id)),
            )
            return cursor.rowcount > 0

    def mark_failed(self, entry_id: int, error="", now=None) -> bool:
        now_ts = self._now() if now is None else float(now)
        error_text = str(error or "")[:1000]
        with self.db.transaction() as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM {_OUTBOX_TABLE} WHERE id = ?",
                (int(entry_id),),
            ).fetchone()
            if row is None or row["status"] == "delivered":
                return False
            attempts = int(row["attempts"] or 0) + 1
            max_attempts = _positive_int(
                row["max_attempts"], self.max_attempts
            )
            terminal = attempts >= max_attempts
            if terminal:
                delay = 0.0
            else:
                exponent = min(attempts - 1, 30)
                delay = min(
                    self.backoff_cap, self.backoff_base * (2 ** exponent)
                )
            next_attempt = now_ts + delay
            cursor = conn.execute(
                f"UPDATE {_OUTBOX_TABLE} "
                "SET status = 'failed', attempts = ?, next_attempt_at = ?, "
                "last_error = ?, updated_at = ? WHERE id = ?",
                (
                    attempts,
                    next_attempt,
                    error_text,
                    now_ts,
                    int(entry_id),
                ),
            )
            return cursor.rowcount > 0

    # -- maintenance -----------------------------------------------------

    def _cutoff(
        self,
        now,
        older_than,
        default_age: float,
        before=None,
        older_than_seconds=None,
    ) -> float:
        if before is not None:
            try:
                return float(before)
            except (TypeError, ValueError):
                pass
        now_ts = self._now() if now is None else float(now)
        raw_age = (
            older_than_seconds if older_than_seconds is not None else older_than
        )
        try:
            age = max(0.0, float(raw_age))
        except (TypeError, ValueError):
            age = default_age
        return now_ts - age

    def purge_delivered(
        self,
        older_than: float = 0.0,
        now=None,
        *,
        before=None,
        older_than_seconds=None,
    ) -> int:
        cutoff = self._cutoff(
            now,
            older_than or 0.0,
            0.0,
            before=before,
            older_than_seconds=older_than_seconds,
        )
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM {_OUTBOX_TABLE} "
                "WHERE status = 'delivered' "
                "AND COALESCE(delivered_at, updated_at) <= ?",
                (cutoff,),
            )
            return cursor.rowcount

    def purge_old(
        self,
        max_age: float = 7 * 86400.0,
        now=None,
        *,
        before=None,
        older_than_seconds=None,
        older_than=None,
    ) -> int:
        selected_age = (
            older_than_seconds
            if older_than_seconds is not None
            else (older_than if older_than is not None else max_age)
        )
        cutoff = self._cutoff(
            now,
            selected_age,
            7 * 86400.0,
            before=before,
            older_than_seconds=older_than_seconds,
        )
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"DELETE FROM {_OUTBOX_TABLE} "
                "WHERE (status = 'delivered' "
                "AND COALESCE(delivered_at, updated_at) <= ?) "
                "OR (status = 'failed' AND attempts >= max_attempts "
                "AND updated_at <= ?)",
                (cutoff, cutoff),
            )
            return cursor.rowcount

    def purge(self, *args, **kwargs) -> int:
        return self.purge_old(*args, **kwargs)

    def count(self, status=None) -> int:
        if status is None:
            row = self.db.query_one(
                f"SELECT COUNT(*) AS n FROM {_OUTBOX_TABLE}"
            )
        else:
            row = self.db.query_one(
                f"SELECT COUNT(*) AS n FROM {_OUTBOX_TABLE} "
                "WHERE status = ?",
                (str(status),),
            )
        return int(row["n"] or 0) if row is not None else 0

    def stats(self) -> dict:
        counts = {
            "pending": 0,
            "sending": 0,
            "delivered": 0,
            "failed": 0,
            "total": 0,
        }
        rows = self.db.query(
            f"SELECT status, COUNT(*) AS n FROM {_OUTBOX_TABLE} "
            "GROUP BY status"
        )
        for row in rows:
            status = str(row["status"] or "")
            count = int(row["n"] or 0)
            counts[status] = count
            counts["total"] += count
        return counts

    # -- Telegram bridge state -------------------------------------------

    def get_state(self, key, default=None):
        row = self.db.query_one(
            f"SELECT value FROM {_STATE_TABLE} WHERE key = ?",
            (str(key),),
        )
        if row is None:
            return default
        return str(row["value"])

    def set_state(self, key, value, now=None) -> None:
        now_ts = self._now() if now is None else float(now)
        self.db.execute(
            f"INSERT INTO {_STATE_TABLE} (key, value, updated_at) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET "
            "value = excluded.value, updated_at = excluded.updated_at",
            (str(key), str(value), now_ts),
        )

    def get_telegram_offset(self) -> int | None:
        raw = self.get_state(BRIDGE_OFFSET_KEY)
        if raw is None or raw == "":
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    def set_telegram_offset(self, offset, now=None) -> None:
        if offset is None:
            return
        self.set_state(BRIDGE_OFFSET_KEY, int(offset), now=now)

    def load_offset(self) -> int | None:
        return self.get_telegram_offset()

    def save_offset(self, offset, now=None) -> None:
        self.set_telegram_offset(offset, now=now)


def _row_max_attempts(row) -> int:
    """Fallback when a legacy row has no max_attempts value."""
    try:
        value = int(row["max_attempts"])
    except (KeyError, IndexError, TypeError, ValueError):
        return 5
    return value if value > 0 else 5
