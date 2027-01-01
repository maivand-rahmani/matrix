"""SQLite-backed storage for long-term memory, transcript and summaries.

All access goes through the shared :class:`SqliteDatabase` wrapper (single
connection guarded by a re-entrant lock).  Every query is parameterized.
Transcript search uses FTS5 when the SQLite build supports it and falls back
to LIKE matching otherwise.  Schema changes are applied with safe ALTER TABLE
migrations so existing databases keep working.
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timezone

from ...core.memory.retrieval import is_expired, select_relevant

_BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    importance REAL NOT NULL DEFAULT 1.0,
    expires_at TEXT,
    last_used_at REAL NOT NULL DEFAULT 0.0,
    use_count INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT '',
    trust TEXT NOT NULL DEFAULT 'confirmed',
    subject TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    superseded_by INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, kind, content)
);
CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id);
CREATE TABLE IF NOT EXISTS transcript (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'yandex',
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transcript_user ON transcript(user_id, ts);
CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL,
    from_transcript_id INTEGER NOT NULL DEFAULT 0,
    to_transcript_id INTEGER NOT NULL DEFAULT 0,
    message_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_summaries_user ON summaries(user_id, created_at);
"""

_MEMORY_COLUMN_MIGRATIONS = (
    (
        "importance",
        "ALTER TABLE memories ADD COLUMN importance REAL NOT NULL DEFAULT 1.0",
    ),
    ("expires_at", "ALTER TABLE memories ADD COLUMN expires_at TEXT"),
    (
        "last_used_at",
        "ALTER TABLE memories ADD COLUMN last_used_at REAL NOT NULL DEFAULT 0.0",
    ),
    (
        "use_count",
        "ALTER TABLE memories ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "source",
        "ALTER TABLE memories ADD COLUMN source TEXT NOT NULL DEFAULT ''",
    ),
    (
        "trust",
        "ALTER TABLE memories ADD COLUMN trust TEXT NOT NULL DEFAULT 'confirmed'",
    ),
    ("subject", "ALTER TABLE memories ADD COLUMN subject TEXT NOT NULL DEFAULT ''"),
    ("status", "ALTER TABLE memories ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"),
    (
        "superseded_by",
        "ALTER TABLE memories ADD COLUMN superseded_by INTEGER NOT NULL DEFAULT 0",
    ),
)

_SUMMARY_COLUMN_MIGRATIONS = (
    (
        "from_transcript_id",
        "ALTER TABLE summaries ADD COLUMN from_transcript_id "
        "INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "to_transcript_id",
        "ALTER TABLE summaries ADD COLUMN to_transcript_id "
        "INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "message_count",
        "ALTER TABLE summaries ADD COLUMN message_count "
        "INTEGER NOT NULL DEFAULT 0",
    ),
)

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS transcript_fts USING fts5(
    content,
    content='transcript',
    content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS transcript_ai AFTER INSERT ON transcript BEGIN
    INSERT INTO transcript_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS transcript_ad AFTER DELETE ON transcript BEGIN
    INSERT INTO transcript_fts(transcript_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS transcript_au AFTER UPDATE ON transcript BEGIN
    INSERT INTO transcript_fts(transcript_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
    INSERT INTO transcript_fts(rowid, content) VALUES (new.id, new.content);
END;
"""

_FTS_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)

_FACT_COLUMNS = (
    "id, user_id, kind, content, created_at, updated_at, importance, "
    "expires_at, last_used_at, use_count, source, trust, subject, status, superseded_by"
)
_SUMMARY_COLUMNS = (
    "id, user_id, content, created_at, from_transcript_id, "
    "to_transcript_id, message_count"
)

_UNSET = object()


def _fts_query(query: str) -> str:
    """Turn free-form text into a safe FTS5 OR query."""
    tokens: list[str] = []
    for token in _FTS_TOKEN_RE.findall(query or ""):
        if token not in tokens:
            tokens.append(token)
        if len(tokens) >= 8:
            break
    return " OR ".join(f'"{token}"' for token in tokens)


def _like_pattern(query: str) -> str:
    escaped = (
        (query or "")
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def _row_to_dict(row) -> dict:
    return {key: row[key] for key in row.keys()}


def _normalize_expires_at(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(
                float(value), tz=timezone.utc
            ).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    return text or None


def _iso_now(now: float) -> str:
    return datetime.fromtimestamp(now, tz=timezone.utc).isoformat(
        timespec="seconds"
    )


def _as_int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value, default=1.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


class MemoryStore:
    """Persistent facts, conversation transcript and summaries per user."""

    def __init__(self, db):
        self.db = db
        self._fts_enabled = False
        self.db.executescript(_BASE_SCHEMA)
        self._ensure_columns("memories", _MEMORY_COLUMN_MIGRATIONS)
        self._ensure_columns("summaries", _SUMMARY_COLUMN_MIGRATIONS)
        self._init_fts()

    def _ensure_columns(self, table, migrations):
        rows = self.db.query(f"PRAGMA table_info({table})")
        existing = {row["name"] for row in rows}
        for name, statement in migrations:
            if name in existing:
                continue
            try:
                self.db.execute(statement)
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
            existing.add(name)

    def _init_fts(self):
        try:
            self.db.executescript(_FTS_SCHEMA)
            self._fts_enabled = True
        except sqlite3.Error:
            self._fts_enabled = False

    # -- facts ---------------------------------------------------------

    def add_fact(
        self,
        user_id,
        content,
        kind="fact",
        importance=1.0,
        expires_at=None,
        source="",
        trust="confirmed",
        subject="",
        status="active",
    ) -> int:
        now = time.time()
        weight = _as_float(importance, 1.0)
        expires = _normalize_expires_at(expires_at)
        source_text = str(source or "")
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO memories "
                "(user_id, kind, content, created_at, updated_at, importance, "
                " expires_at, last_used_at, use_count, source, trust, subject, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, 0, ?, ?, ?, ?)",
                (
                    user_id,
                    kind,
                    content,
                    now,
                    now,
                    weight,
                    expires,
                    source_text,
                    trust,
                    str(subject or ""),
                    status,
                ),
            )
            if cursor.rowcount == 0:
                return 0
            return int(cursor.lastrowid or 0)

    def get_fact(self, fact_id) -> dict | None:
        row = self.db.query_one(
            f"SELECT {_FACT_COLUMNS} FROM memories WHERE id = ?",
            (_as_int(fact_id, 0),),
        )
        return _row_to_dict(row) if row is not None else None

    def list_facts(self, user_id, limit=50, include_expired=False, now=None):
        lim = max(0, _as_int(limit, 0))
        if lim <= 0:
            return []
        if include_expired:
            rows = self.db.query(
                f"SELECT {_FACT_COLUMNS} FROM memories WHERE user_id = ? "
                "AND status != 'superseded' ORDER BY created_at DESC, id DESC LIMIT ?",
                (user_id, lim),
            )
        else:
            current = time.time() if now is None else _as_float(now, time.time())
            rows = self.db.query(
                f"SELECT {_FACT_COLUMNS} FROM memories WHERE user_id = ? "
                "AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?) "
                "AND status != 'superseded' ORDER BY created_at DESC, id DESC LIMIT ?",
                (user_id, _iso_now(current), lim),
            )
        return [_row_to_dict(row) for row in rows]

    def count_facts(self, user_id, include_expired=False, now=None) -> int:
        if include_expired:
            row = self.db.query_one(
                "SELECT COUNT(*) AS total FROM memories WHERE user_id = ?",
                (user_id,),
            )
        else:
            current = time.time() if now is None else _as_float(now, time.time())
            row = self.db.query_one(
                "SELECT COUNT(*) AS total FROM memories WHERE user_id = ? "
                "AND (expires_at IS NULL OR expires_at = '' OR expires_at > ?)",
                (user_id, _iso_now(current)),
            )
        return int(row["total"]) if row is not None else 0

    def search_facts(
        self, user_id, query, limit=5, include_expired=False
    ) -> list[dict]:
        needle = str(query or "").strip()
        if not needle:
            return []
        lim = max(0, _as_int(limit, 0))
        if lim <= 0:
            return []
        candidates = self.list_facts(
            user_id,
            limit=max(200, lim * 20),
            include_expired=include_expired,
        )
        return select_relevant(
            needle,
            candidates,
            limit=lim,
            include_expired=include_expired,
            require_query_match=True,
        )

    def update_fact(
        self,
        fact_id,
        importance=None,
        expires_at=_UNSET,
        source=None,
    ) -> bool:
        clauses: list[str] = []
        params: list = []
        if importance is not None:
            clauses.append("importance = ?")
            params.append(_as_float(importance, 1.0))
        if expires_at is not _UNSET:
            clauses.append("expires_at = ?")
            params.append(_normalize_expires_at(expires_at))
        if source is not None:
            clauses.append("source = ?")
            params.append(str(source))
        if not clauses:
            return False
        clauses.append("updated_at = ?")
        params.append(time.time())
        params.append(_as_int(fact_id, 0))
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE memories SET " + ", ".join(clauses) + " WHERE id = ?",
                tuple(params),
            )
            return bool(cursor.rowcount)

    def mark_fact(self, user_id, fact_id, *, status=None, trust=None, superseded_by=None) -> bool:
        changes = {"status": status, "trust": trust, "superseded_by": superseded_by}
        changes = {k: v for k, v in changes.items() if v is not None}
        if not changes:
            return False
        sets = ", ".join(f"{name} = ?" for name in changes)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE memories SET {sets}, updated_at = ? WHERE id = ? AND user_id = ?",
                (*changes.values(), time.time(), _as_int(fact_id, 0), user_id),
            )
            return bool(cursor.rowcount)

    def delete_fact(self, user_id, fact_id) -> bool:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM memories WHERE id = ? AND user_id = ?", (_as_int(fact_id, 0), user_id)
            )
            return bool(cursor.rowcount)

    def transcript_users(self) -> list[str]:
        return [row["user_id"] for row in self.db.query("SELECT DISTINCT user_id FROM transcript")]

    def touch_fact(self, fact_id, used_at=None) -> bool:
        stamp = time.time() if used_at is None else _as_float(used_at, time.time())
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE memories SET use_count = use_count + 1, "
                "last_used_at = ? WHERE id = ?",
                (stamp, _as_int(fact_id, 0)),
            )
            return bool(cursor.rowcount)

    def use_facts(self, fact_ids, used_at=None) -> int:
        ids: list[int] = []
        for raw in fact_ids or []:
            value = _as_int(raw, 0)
            if value > 0 and value not in ids:
                ids.append(value)
        if not ids:
            return 0
        stamp = time.time() if used_at is None else _as_float(used_at, time.time())
        placeholders = ",".join("?" for _ in ids)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE memories SET use_count = use_count + 1, "
                f"last_used_at = ? WHERE id IN ({placeholders})",
                tuple([stamp, *ids]),
            )
            return int(cursor.rowcount or 0)

    def expire_facts(self, user_id=None, now=None) -> int:
        current = time.time() if now is None else _as_float(now, time.time())
        if user_id is None:
            rows = self.db.query(
                "SELECT id, expires_at FROM memories "
                "WHERE expires_at IS NOT NULL AND expires_at != ''"
            )
        else:
            rows = self.db.query(
                "SELECT id, expires_at FROM memories "
                "WHERE user_id = ? AND expires_at IS NOT NULL "
                "AND expires_at != ''",
                (user_id,),
            )
        expired_ids = [
            int(row["id"])
            for row in rows
            if is_expired({"expires_at": row["expires_at"]}, current)
        ]
        if not expired_ids:
            return 0
        removed = 0
        with self.db.transaction() as conn:
            for start in range(0, len(expired_ids), 500):
                batch = expired_ids[start : start + 500]
                placeholders = ",".join("?" for _ in batch)
                cursor = conn.execute(
                    f"DELETE FROM memories WHERE id IN ({placeholders})",
                    tuple(batch),
                )
                removed += int(cursor.rowcount or 0)
        return removed

    delete_expired_facts = expire_facts

    def delete_facts_matching(self, user_id, query) -> int:
        needle = (query or "").strip()
        if not needle:
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM memories WHERE user_id = ? "
                "AND content LIKE ? ESCAPE '\\'",
                (user_id, _like_pattern(needle)),
            )
            return int(cursor.rowcount or 0)

    def clear_facts(self, user_id) -> None:
        self.db.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))

    # -- transcript ----------------------------------------------------

    def add_transcript(
        self, user_id, role, content, transport="yandex"
    ) -> int:
        now = time.time()
        row_id = self.db.execute(
            "INSERT INTO transcript (user_id, role, content, transport, ts) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, role, content, transport, now),
        )
        return int(row_id or 0)

    def recent_transcript(self, user_id, limit=20) -> list[dict]:
        rows = self.db.query(
            "SELECT id, user_id, role, content, ts FROM ("
            "  SELECT id, user_id, role, content, ts FROM transcript "
            "  WHERE user_id = ? ORDER BY ts DESC, id DESC LIMIT ?"
            ") recent ORDER BY ts ASC, id ASC",
            (user_id, max(0, _as_int(limit, 0))),
        )
        return [_row_to_dict(row) for row in rows]

    def transcript_after(self, user_id, after_id=0, limit=100) -> list[dict]:
        lim = max(0, _as_int(limit, 0))
        if lim <= 0:
            return []
        rows = self.db.query(
            "SELECT id, user_id, role, content, ts FROM transcript "
            "WHERE user_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
            (user_id, _as_int(after_id, 0), lim),
        )
        return [_row_to_dict(row) for row in rows]

    def count_transcript_after(self, user_id, after_id=0) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS total FROM transcript "
            "WHERE user_id = ? AND id > ?",
            (user_id, _as_int(after_id, 0)),
        )
        return int(row["total"]) if row is not None else 0

    def search_transcript(self, user_id, query, limit=5) -> list[dict]:
        if not (query or "").strip():
            return []
        lim = max(0, _as_int(limit, 0))
        if lim <= 0:
            return []

        if self._fts_enabled:
            fts_query = _fts_query(query)
            if not fts_query:
                return []
            try:
                rows = self.db.query(
                    "SELECT t.id, t.user_id, t.role, t.content, t.ts "
                    "FROM transcript_fts "
                    "JOIN transcript AS t ON t.id = transcript_fts.rowid "
                    "WHERE transcript_fts MATCH ? AND t.user_id = ? "
                    "ORDER BY t.ts DESC, t.id DESC LIMIT ?",
                    (fts_query, user_id, lim),
                )
                return [_row_to_dict(row) for row in rows]
            except sqlite3.OperationalError:
                pass

        rows = self.db.query(
            "SELECT id, user_id, role, content, ts FROM transcript "
            "WHERE user_id = ? AND content LIKE ? ESCAPE '\\' "
            "ORDER BY ts DESC, id DESC LIMIT ?",
            (user_id, _like_pattern(query.strip()), lim),
        )
        return [_row_to_dict(row) for row in rows]

    def count_transcript(self, user_id) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS total FROM transcript WHERE user_id = ?",
            (user_id,),
        )
        return int(row["total"]) if row is not None else 0

    def delete_transcript(self, user_id, before_id=None) -> int:
        with self.db.transaction() as conn:
            if before_id is None:
                cursor = conn.execute(
                    "DELETE FROM transcript WHERE user_id = ?", (user_id,)
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM transcript WHERE user_id = ? AND id < ?",
                    (user_id, _as_int(before_id, 0)),
                )
            return int(cursor.rowcount or 0)

    def prune_transcript(
        self,
        user_id=None,
        max_messages=None,
        max_age_days=None,
        now=None,
        keep=None,
    ) -> int:
        """Delete old transcript rows by age and/or per-user message cap."""
        limit_messages = keep if keep is not None else max_messages
        keep_count = None
        if limit_messages is not None:
            keep_count = max(0, _as_int(limit_messages, 0))
        age_days = None
        if max_age_days is not None:
            try:
                age_days = float(max_age_days)
            except (TypeError, ValueError):
                age_days = None
        if keep_count is None and (age_days is None or age_days <= 0):
            return 0

        current = time.time() if now is None else _as_float(now, time.time())
        if user_id is None:
            rows = self.db.query("SELECT DISTINCT user_id FROM transcript")
            users = [row["user_id"] for row in rows]
        else:
            users = [user_id]

        removed = 0
        for uid in users:
            with self.db.transaction() as conn:
                if age_days is not None and age_days > 0:
                    cutoff = current - age_days * 86400.0
                    cursor = conn.execute(
                        "DELETE FROM transcript WHERE user_id = ? AND ts < ?",
                        (uid, cutoff),
                    )
                    removed += int(cursor.rowcount or 0)
                if keep_count is not None:
                    if keep_count <= 0:
                        cursor = conn.execute(
                            "DELETE FROM transcript WHERE user_id = ?", (uid,)
                        )
                        removed += int(cursor.rowcount or 0)
                    else:
                        row = conn.execute(
                            "SELECT COUNT(*) AS total FROM transcript "
                            "WHERE user_id = ?",
                            (uid,),
                        ).fetchone()
                        total = int(row["total"]) if row is not None else 0
                        excess = total - keep_count
                        if excess > 0:
                            cursor = conn.execute(
                                "DELETE FROM transcript WHERE id IN ("
                                "  SELECT id FROM transcript WHERE user_id = ? "
                                "  ORDER BY ts ASC, id ASC LIMIT ?"
                                ")",
                                (uid, excess),
                            )
                            removed += int(cursor.rowcount or 0)
        return removed

    def prune_history(self, *args, **kwargs) -> int:
        return self.prune_transcript(*args, **kwargs)

    # -- summaries -----------------------------------------------------

    def add_summary(
        self,
        user_id,
        content,
        from_transcript_id=0,
        to_transcript_id=0,
        message_count=0,
    ) -> int:
        now = time.time()
        row_id = self.db.execute(
            "INSERT INTO summaries "
            "(user_id, content, created_at, from_transcript_id, "
            " to_transcript_id, message_count) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                user_id,
                content,
                now,
                max(0, _as_int(from_transcript_id, 0)),
                max(0, _as_int(to_transcript_id, 0)),
                max(0, _as_int(message_count, 0)),
            ),
        )
        return int(row_id or 0)

    def list_summaries(self, user_id, limit=5) -> list[dict]:
        rows = self.db.query(
            f"SELECT {_SUMMARY_COLUMNS} FROM summaries "
            "WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (user_id, max(0, _as_int(limit, 0))),
        )
        return [_row_to_dict(row) for row in rows]

    def get_summary_coverage(self, user_id) -> dict:
        row = self.db.query_one(
            "SELECT COUNT(*) AS summaries, "
            "COALESCE(MAX(to_transcript_id), 0) AS last_transcript_id, "
            "COALESCE(SUM(message_count), 0) AS message_count "
            "FROM summaries WHERE user_id = ?",
            (user_id,),
        )
        last_id = int(row["last_transcript_id"]) if row is not None else 0
        return {
            "last_transcript_id": last_id,
            "to_transcript_id": last_id,
            "summaries": int(row["summaries"]) if row is not None else 0,
            "message_count": (
                int(row["message_count"]) if row is not None else 0
            ),
        }

    # -- stats / maintenance -------------------------------------------

    def stats(self, user_id=None, now=None) -> dict:
        current = time.time() if now is None else _as_float(now, time.time())
        if user_id is None:
            fact_rows = self.db.query(
                "SELECT id, kind, expires_at FROM memories"
            )
            transcript_row = self.db.query_one(
                "SELECT COUNT(*) AS total, MIN(ts) AS oldest, "
                "MAX(ts) AS newest FROM transcript"
            )
            summary_row = self.db.query_one(
                "SELECT COUNT(*) AS total, "
                "COALESCE(MAX(to_transcript_id), 0) AS last_id, "
                "COALESCE(SUM(message_count), 0) AS messages FROM summaries"
            )
            user_rows = self.db.query(
                "SELECT DISTINCT user_id FROM transcript "
                "UNION SELECT DISTINCT user_id FROM memories "
                "UNION SELECT DISTINCT user_id FROM summaries"
            )
            users = [row["user_id"] for row in user_rows]
        else:
            fact_rows = self.db.query(
                "SELECT id, kind, expires_at FROM memories WHERE user_id = ?",
                (user_id,),
            )
            transcript_row = self.db.query_one(
                "SELECT COUNT(*) AS total, MIN(ts) AS oldest, "
                "MAX(ts) AS newest FROM transcript WHERE user_id = ?",
                (user_id,),
            )
            summary_row = self.db.query_one(
                "SELECT COUNT(*) AS total, "
                "COALESCE(MAX(to_transcript_id), 0) AS last_id, "
                "COALESCE(SUM(message_count), 0) AS messages FROM summaries "
                "WHERE user_id = ?",
                (user_id,),
            )
            users = [user_id]

        total_facts = len(fact_rows)
        expired = sum(
            1
            for row in fact_rows
            if is_expired({"expires_at": row["expires_at"]}, current)
        )
        profile = sum(1 for row in fact_rows if row["kind"] == "profile")
        transcript_total = int(transcript_row["total"]) if transcript_row else 0
        oldest_ts = (
            float(transcript_row["oldest"])
            if transcript_row and transcript_row["oldest"] is not None
            else 0.0
        )
        newest_ts = (
            float(transcript_row["newest"])
            if transcript_row and transcript_row["newest"] is not None
            else 0.0
        )
        summary_count = int(summary_row["total"]) if summary_row else 0
        last_summary_id = int(summary_row["last_id"]) if summary_row else 0
        summarized_messages = int(summary_row["messages"]) if summary_row else 0
        unsummarized = 0
        if user_id is not None:
            unsummarized = self.count_transcript_after(user_id, last_summary_id)
        else:
            for uid in users:
                coverage = self.get_summary_coverage(uid)
                unsummarized += self.count_transcript_after(
                    uid, coverage["last_transcript_id"]
                )
        return {
            "facts": total_facts,
            "facts_total": total_facts,
            "active_facts": total_facts - expired,
            "expired_facts": expired,
            "profile_facts": profile,
            "transcript": transcript_total,
            "transcript_total": transcript_total,
            "summaries": summary_count,
            "summaries_total": summary_count,
            "summarized_messages": summarized_messages,
            "summarized_transcript": summarized_messages,
            "last_summary_transcript_id": last_summary_id,
            "summary_coverage": last_summary_id,
            "unsummarized_transcript": unsummarized,
            "oldest_transcript_ts": oldest_ts,
            "newest_transcript_ts": newest_ts,
        }

    # -- maintenance ---------------------------------------------------

    def clear_user(self, user_id) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM summaries WHERE user_id = ?", (user_id,)
            )
            conn.execute(
                "DELETE FROM transcript WHERE user_id = ?", (user_id,)
            )
            conn.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
