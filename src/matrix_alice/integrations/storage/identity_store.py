"""SQLite-backed persistence for unified cross-channel identities.

Stores channel identities mapped to a canonical profile id plus short-lived
one-time link codes.  Initialization is idempotent and migrates pre-existing
tables by adding missing optional columns.
"""

from __future__ import annotations

import time

from ...core.identity import (
    IdentityRecord,
    LinkCode,
    normalize_identity,
)

_TABLES = """
CREATE TABLE IF NOT EXISTS identities (
    user_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL DEFAULT 'yandex',
    canonical_user_id TEXT NOT NULL DEFAULT '',
    linked_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS identity_link_codes (
    code TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT 'yandex',
    canonical_user_id TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL DEFAULT 0,
    used_at REAL
);
"""

_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_identities_canonical
    ON identities(canonical_user_id);
CREATE INDEX IF NOT EXISTS idx_identity_codes_user
    ON identity_link_codes(user_id);
"""

_IDENTITY_COLUMNS = (
    ("user_id", "TEXT"),
    ("channel", "TEXT NOT NULL DEFAULT 'yandex'"),
    ("canonical_user_id", "TEXT NOT NULL DEFAULT ''"),
    ("linked_at", "REAL NOT NULL DEFAULT 0"),
)

_CODE_COLUMNS = (
    ("code", "TEXT"),
    ("user_id", "TEXT NOT NULL DEFAULT ''"),
    ("channel", "TEXT NOT NULL DEFAULT 'yandex'"),
    ("canonical_user_id", "TEXT NOT NULL DEFAULT ''"),
    ("created_at", "REAL NOT NULL DEFAULT 0"),
    ("expires_at", "REAL NOT NULL DEFAULT 0"),
    ("used_at", "REAL"),
)


class IdentityStore:
    """Typed accessors for identity mappings and one-time link codes."""

    def __init__(self, db):
        self.db = db
        self._init_schema()

    # -- schema / migration ---------------------------------------------

    def _init_schema(self) -> None:
        self.db.executescript(_TABLES)
        self._ensure_columns("identities", _IDENTITY_COLUMNS)
        self._ensure_columns("identity_link_codes", _CODE_COLUMNS)
        # Backfill canonical ids for legacy rows created before migration.
        self.db.execute(
            "UPDATE identities SET canonical_user_id = user_id "
            "WHERE canonical_user_id IS NULL OR canonical_user_id = ''"
        )
        self.db.execute(
            "UPDATE identities SET channel = 'telegram' "
            "WHERE user_id LIKE 'tg:%' AND channel = 'yandex'"
        )
        self.db.execute(
            "UPDATE identity_link_codes SET canonical_user_id = user_id "
            "WHERE canonical_user_id IS NULL OR canonical_user_id = ''"
        )
        self.db.executescript(_INDEXES)

    def _ensure_columns(self, table: str, columns) -> None:
        rows = self.db.query(f"PRAGMA table_info({table})")
        existing = {row["name"] for row in rows}
        for name, definition in columns:
            if name in existing:
                continue
            # SQLite cannot add a PRIMARY KEY column via ALTER TABLE.
            safe_definition = definition.replace("PRIMARY KEY", "")
            self.db.execute(
                f"ALTER TABLE {table} ADD COLUMN {name} {safe_definition}"
            )

    # -- identities ------------------------------------------------------

    @staticmethod
    def _record_from_row(row) -> IdentityRecord:
        return IdentityRecord(
            user_id=str(row["user_id"]),
            channel=str(row["channel"] or "yandex"),
            canonical_user_id=str(row["canonical_user_id"] or row["user_id"]),
            linked_at=float(row["linked_at"] or 0.0),
        )

    def get_identity(self, user_id, channel=None) -> IdentityRecord | None:
        _, key = normalize_identity(user_id, channel)
        if not key:
            return None
        row = self.db.query_one(
            "SELECT user_id, channel, canonical_user_id, linked_at "
            "FROM identities WHERE user_id = ?",
            (key,),
        )
        if row is None:
            return None
        return self._record_from_row(row)

    def get_canonical_id(self, user_id, channel=None) -> str | None:
        record = self.get_identity(user_id, channel)
        if record is None:
            return None
        return record.canonical_user_id or record.user_id

    # Common aliases for callers.
    resolve_canonical_id = get_canonical_id
    canonical_id = get_canonical_id
    resolve = get_canonical_id

    def link_identity(
        self,
        user_id,
        channel=None,
        canonical_user_id=None,
        linked_at: float | None = None,
    ) -> str:
        normalized_channel, key = normalize_identity(user_id, channel)
        canonical = str(canonical_user_id or key).strip() or key
        timestamp = time.time() if linked_at is None else float(linked_at)
        self.db.execute(
            "INSERT INTO identities "
            "(user_id, channel, canonical_user_id, linked_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "channel = excluded.channel, "
            "canonical_user_id = excluded.canonical_user_id, "
            "linked_at = excluded.linked_at",
            (key, normalized_channel, canonical, timestamp),
        )
        return canonical

    def repoint_canonical(self, old_canonical, new_canonical) -> int:
        """Move every identity of one profile to another."""
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE identities SET canonical_user_id = ? "
                "WHERE canonical_user_id = ?",
                (str(new_canonical), str(old_canonical)),
            )
            return cursor.rowcount

    def unlink_identity(self, user_id, channel=None) -> bool:
        _, key = normalize_identity(user_id, channel)
        if not key:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM identities WHERE user_id = ?", (key,)
            )
            return int(cursor.rowcount or 0) > 0

    unlink = unlink_identity

    def unlink_canonical(self, canonical_user_id) -> int:
        canonical = str(canonical_user_id or "").strip()
        if not canonical:
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM identities WHERE canonical_user_id = ?",
                (canonical,),
            )
            return int(cursor.rowcount or 0)

    def list_identities(self, canonical_user_id) -> list[IdentityRecord]:
        canonical = str(canonical_user_id or "").strip()
        if not canonical:
            return []
        rows = self.db.query(
            "SELECT user_id, channel, canonical_user_id, linked_at "
            "FROM identities WHERE canonical_user_id = ? "
            "ORDER BY channel ASC, linked_at ASC, user_id ASC",
            (canonical,),
        )
        return [self._record_from_row(row) for row in rows]

    def all_identities(self) -> list[IdentityRecord]:
        rows = self.db.query(
            "SELECT user_id, channel, canonical_user_id, linked_at "
            "FROM identities ORDER BY canonical_user_id, channel, user_id"
        )
        return [self._record_from_row(row) for row in rows]

    # -- one-time link codes --------------------------------------------

    @staticmethod
    def _code_from_row(row) -> LinkCode:
        used_at = row["used_at"]
        return LinkCode(
            code=str(row["code"]),
            user_id=str(row["user_id"]),
            channel=str(row["channel"] or "yandex"),
            canonical_user_id=str(
                row["canonical_user_id"] or row["user_id"]
            ),
            created_at=float(row["created_at"] or 0.0),
            expires_at=float(row["expires_at"] or 0.0),
            used_at=None if used_at is None else float(used_at),
        )

    def save_link_code(
        self,
        code: str,
        user_id,
        channel=None,
        canonical_user_id=None,
        created_at: float | None = None,
        expires_at: float = 0.0,
    ) -> LinkCode:
        normalized_channel, key = normalize_identity(user_id, channel)
        canonical = str(canonical_user_id or key).strip() or key
        timestamp = time.time() if created_at is None else float(created_at)
        self.db.execute(
            "INSERT INTO identity_link_codes "
            "(code, user_id, channel, canonical_user_id, created_at, "
            "expires_at, used_at) "
            "VALUES (?, ?, ?, ?, ?, ?, NULL) "
            "ON CONFLICT(code) DO UPDATE SET "
            "user_id = excluded.user_id, "
            "channel = excluded.channel, "
            "canonical_user_id = excluded.canonical_user_id, "
            "created_at = excluded.created_at, "
            "expires_at = excluded.expires_at, "
            "used_at = NULL",
            (
                str(code),
                key,
                normalized_channel,
                canonical,
                timestamp,
                float(expires_at),
            ),
        )
        return LinkCode(
            code=str(code),
            user_id=key,
            channel=normalized_channel,
            canonical_user_id=canonical,
            created_at=timestamp,
            expires_at=float(expires_at),
            used_at=None,
        )

    # Friendly aliases.
    save_code = save_link_code
    create_link_code = save_link_code

    def get_code(self, code) -> LinkCode | None:
        key = str(code or "").strip()
        if not key:
            return None
        row = self.db.query_one(
            "SELECT code, user_id, channel, canonical_user_id, created_at, "
            "expires_at, used_at FROM identity_link_codes WHERE code = ?",
            (key,),
        )
        if row is None:
            return None
        return self._code_from_row(row)

    get_link_code = get_code

    def consume_code(self, code, now: float) -> bool:
        """Atomically mark an unused code as used; return True if consumed."""
        key = str(code or "").strip()
        if not key:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE identity_link_codes SET used_at = ? "
                "WHERE code = ? AND used_at IS NULL",
                (float(now), key),
            )
            return int(cursor.rowcount or 0) > 0

    mark_code_used = consume_code

    def delete_codes_for_identity(self, user_id, channel=None) -> int:
        _, key = normalize_identity(user_id, channel)
        if not key:
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM identity_link_codes "
                "WHERE user_id = ? AND used_at IS NULL",
                (key,),
            )
            return int(cursor.rowcount or 0)

    delete_codes_for_user = delete_codes_for_identity

    def delete_code(self, code) -> bool:
        key = str(code or "").strip()
        if not key:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM identity_link_codes WHERE code = ?", (key,)
            )
            return int(cursor.rowcount or 0) > 0

    def cleanup_expired_codes(self, now: float) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM identity_link_codes WHERE expires_at <= ?",
                (float(now),),
            )
            return int(cursor.rowcount or 0)


__all__ = ["IdentityStore"]
