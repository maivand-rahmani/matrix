"""SQLite persistence for the Telegram command/widget layer.

Tables cover chat access/notifications, surface-scoped channel settings,
opaque callback action tokens, command journal, widget state, templates,
processed update ids and alert deduplication state.  All migrations are
idempotent and all writes are parameterized.
"""

from __future__ import annotations

import json
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS telegram_chats (
    chat_id TEXT PRIMARY KEY,
    chat_type TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    canonical_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    notifications_enabled INTEGER NOT NULL DEFAULT 1,
    muted_until REAL,
    quiet_start TEXT NOT NULL DEFAULT '',
    quiet_end TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    last_seen_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS channel_settings (
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    surface TEXT NOT NULL DEFAULT '',
    key TEXT NOT NULL,
    value TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0,
    updated_by TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (scope_type, scope_id, surface, key)
);
CREATE INDEX IF NOT EXISTS idx_channel_settings_scope
    ON channel_settings(scope_type, scope_id);

CREATE TABLE IF NOT EXISTS telegram_actions (
    token TEXT PRIMARY KEY,
    action TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    chat_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    message_id INTEGER,
    created_at REAL NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL DEFAULT 0,
    used_at REAL,
    one_time INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_telegram_actions_expires
    ON telegram_actions(expires_at);

CREATE TABLE IF NOT EXISTS telegram_command_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL DEFAULT 0,
    trace_id TEXT NOT NULL DEFAULT '',
    chat_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL DEFAULT '',
    command TEXT NOT NULL DEFAULT '',
    args_redacted TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_telegram_command_log_ts
    ON telegram_command_log(ts);

CREATE TABLE IF NOT EXISTS telegram_widgets (
    chat_id TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    widget_type TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    caption TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_telegram_widgets_expires
    ON telegram_widgets(expires_at);

CREATE TABLE IF NOT EXISTS telegram_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0,
    UNIQUE(user_id, name)
);

CREATE TABLE IF NOT EXISTS telegram_export_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL DEFAULT '',
    chat_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    format TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    file_path TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    finished_at REAL,
    error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS telegram_processed_updates (
    update_id INTEGER PRIMARY KEY,
    ts REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS telegram_alert_state (
    key TEXT PRIMARY KEY,
    severity TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    last_sent_at REAL NOT NULL DEFAULT 0,
    muted_until REAL,
    updated_at REAL NOT NULL DEFAULT 0
);
"""


def _now(now=None) -> float:
    return time.time() if now is None else float(now)


def _decode_payload(value):
    try:
        return json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}


class TelegramStore:
    """Typed accessors for the Telegram tables."""

    def __init__(self, db, settings=None, now_fn=None):
        self.db = db
        self.settings = settings
        self._now_fn = now_fn or time.time
        self.db.executescript(SCHEMA)

    def _ts(self, now=None) -> float:
        if now is not None:
            return float(now)
        try:
            return float(self._now_fn())
        except Exception:
            return time.time()

    # -- chats -----------------------------------------------------------

    @staticmethod
    def _chat_row(row) -> dict | None:
        if row is None:
            return None
        data = dict(row)
        data["notifications_enabled"] = bool(data.get("notifications_enabled"))
        return data

    def upsert_chat(
        self,
        chat_id,
        *,
        chat_type="",
        title="",
        username="",
        user_id="",
        canonical_id="",
        role="",
        now=None,
    ) -> dict:
        chat_id = str(chat_id)
        ts = self._ts(now)
        self.db.execute(
            """
            INSERT INTO telegram_chats
                (chat_id, chat_type, title, username, user_id, canonical_id,
                 role, notifications_enabled, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                chat_type = COALESCE(NULLIF(excluded.chat_type, ''),
                                     telegram_chats.chat_type),
                title = COALESCE(NULLIF(excluded.title, ''),
                                 telegram_chats.title),
                username = COALESCE(NULLIF(excluded.username, ''),
                                    telegram_chats.username),
                user_id = COALESCE(NULLIF(excluded.user_id, ''),
                                   telegram_chats.user_id),
                canonical_id = COALESCE(NULLIF(excluded.canonical_id, ''),
                                        telegram_chats.canonical_id),
                role = COALESCE(NULLIF(excluded.role, ''),
                                telegram_chats.role),
                last_seen_at = excluded.last_seen_at
            """,
            (
                chat_id,
                str(chat_type or ""),
                str(title or ""),
                str(username or ""),
                str(user_id or ""),
                str(canonical_id or ""),
                str(role or ""),
                ts,
                ts,
            ),
        )
        return self.get_chat(chat_id) or {}

    def get_chat(self, chat_id) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM telegram_chats WHERE chat_id = ?",
            (str(chat_id),),
        )
        return self._chat_row(row)

    def set_chat_role(self, chat_id, role, now=None) -> None:
        self.upsert_chat(chat_id, role=str(role or ""), now=now)

    def set_notifications_enabled(self, chat_id, enabled: bool, now=None) -> None:
        self._ensure_chat(chat_id, now=now)
        self.db.execute(
            "UPDATE telegram_chats SET notifications_enabled = ?, "
            "last_seen_at = ? WHERE chat_id = ?",
            (1 if enabled else 0, self._ts(now), str(chat_id)),
        )

    def set_muted_until(self, chat_id, muted_until, now=None) -> None:
        self._ensure_chat(chat_id, now=now)
        self.db.execute(
            "UPDATE telegram_chats SET muted_until = ?, last_seen_at = ? "
            "WHERE chat_id = ?",
            (
                None if muted_until is None else float(muted_until),
                self._ts(now),
                str(chat_id),
            ),
        )

    def set_quiet_hours(
        self, chat_id, quiet_start="", quiet_end="", now=None
    ) -> None:
        self._ensure_chat(chat_id, now=now)
        self.db.execute(
            "UPDATE telegram_chats SET quiet_start = ?, quiet_end = ?, "
            "last_seen_at = ? WHERE chat_id = ?",
            (
                str(quiet_start or ""),
                str(quiet_end or ""),
                self._ts(now),
                str(chat_id),
            ),
        )

    def _ensure_chat(self, chat_id, now=None) -> None:
        ts = self._ts(now)
        self.db.execute(
            "INSERT OR IGNORE INTO telegram_chats "
            "(chat_id, created_at, last_seen_at) VALUES (?, ?, ?)",
            (str(chat_id), ts, ts),
        )

    def update_chat_identity(
        self, chat_id, *, user_id="", canonical_id="", now=None
    ) -> None:
        self._ensure_chat(chat_id, now=now)
        self.db.execute(
            "UPDATE telegram_chats SET "
            "user_id = COALESCE(NULLIF(?, ''), user_id), "
            "canonical_id = COALESCE(NULLIF(?, ''), canonical_id), "
            "last_seen_at = ? WHERE chat_id = ?",
            (str(user_id or ""), str(canonical_id or ""), self._ts(now), str(chat_id)),
        )

    def list_chats(self, limit: int = 100) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM telegram_chats ORDER BY last_seen_at DESC "
            "LIMIT ?",
            (max(1, int(limit)),),
        )
        return [self._chat_row(row) for row in rows if row is not None]

    def migrate_chat_canonical(self, old_id, new_id) -> None:
        old = str(old_id or "").strip()
        new = str(new_id or "").strip()
        if not old or not new or old == new:
            return
        self.db.execute(
            "UPDATE telegram_chats SET canonical_id = ? "
            "WHERE canonical_id = ?",
            (new, old),
        )

    # -- channel settings ------------------------------------------------

    def set_setting(
        self,
        scope_type,
        scope_id,
        surface,
        key,
        value,
        *,
        updated_by="",
        now=None,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO channel_settings
                (scope_type, scope_id, surface, key, value, updated_at,
                 updated_by)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope_type, scope_id, surface, key)
            DO UPDATE SET value = excluded.value,
                          updated_at = excluded.updated_at,
                          updated_by = excluded.updated_by
            """,
            (
                str(scope_type or ""),
                str(scope_id or ""),
                str(surface or ""),
                str(key or ""),
                str(value if value is not None else ""),
                self._ts(now),
                str(updated_by or ""),
            ),
        )

    def get_setting(
        self, scope_type, scope_id, surface, key
    ) -> str | None:
        row = self.db.query_one(
            "SELECT value FROM channel_settings WHERE scope_type = ? "
            "AND scope_id = ? AND surface = ? AND key = ?",
            (
                str(scope_type or ""),
                str(scope_id or ""),
                str(surface or ""),
                str(key or ""),
            ),
        )
        return None if row is None else str(row["value"])

    def delete_setting(
        self, scope_type, scope_id, surface, key
    ) -> bool:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM channel_settings WHERE scope_type = ? "
                "AND scope_id = ? AND surface = ? AND key = ?",
                (
                    str(scope_type or ""),
                    str(scope_id or ""),
                    str(surface or ""),
                    str(key or ""),
                ),
            )
            return bool(cursor.rowcount)

    def list_settings(
        self,
        *,
        scope_type=None,
        scope_id=None,
        surface=None,
        key=None,
    ) -> list[dict]:
        clauses = []
        params = []
        for column, value in (
            ("scope_type", scope_type),
            ("scope_id", scope_id),
            ("surface", surface),
            ("key", key),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(str(value))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.db.query(
            "SELECT * FROM channel_settings" + where
            + " ORDER BY scope_type, scope_id, surface, key",
            tuple(params),
        )
        return [dict(row) for row in rows]

    def migrate_user_settings(self, old_user_id, new_user_id) -> int:
        old = str(old_user_id or "").strip()
        new = str(new_user_id or "").strip()
        if not old or not new or old == new:
            return 0
        rows = self.list_settings(
            scope_type="user", scope_id=old
        )
        moved = 0
        with self.db.transaction() as conn:
            for row in rows:
                existing = conn.execute(
                    "SELECT 1 FROM channel_settings WHERE scope_type='user' "
                    "AND scope_id=? AND surface=? AND key=?",
                    (new, row["surface"], row["key"]),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO channel_settings "
                        "(scope_type, scope_id, surface, key, value, "
                        "updated_at, updated_by) "
                        "VALUES ('user', ?, ?, ?, ?, ?, ?)",
                        (
                            new,
                            row["surface"],
                            row["key"],
                            row["value"],
                            row["updated_at"],
                            row["updated_by"],
                        ),
                    )
                    moved += 1
            conn.execute(
                "DELETE FROM channel_settings WHERE scope_type='user' "
                "AND scope_id=?",
                (old,),
            )
        return moved

    # -- actions ---------------------------------------------------------

    def create_action(
        self,
        token,
        action,
        payload=None,
        *,
        chat_id="",
        user_id="",
        message_id=None,
        ttl_seconds: float = 900,
        one_time: bool = True,
        now=None,
    ) -> dict:
        ts = self._ts(now)
        expires_at = ts + max(1.0, float(ttl_seconds))
        try:
            payload_json = json.dumps(
                payload if payload is not None else {},
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            )
        except (TypeError, ValueError):
            payload_json = "{}"
        self.db.execute(
            """
            INSERT OR REPLACE INTO telegram_actions
                (token, action, payload_json, chat_id, user_id, message_id,
                 created_at, expires_at, used_at, one_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                str(token),
                str(action or ""),
                payload_json,
                str(chat_id or ""),
                str(user_id or ""),
                None if message_id is None else int(message_id),
                ts,
                expires_at,
                1 if one_time else 0,
            ),
        )
        return {
            "token": str(token),
            "action": str(action or ""),
            "payload": payload if payload is not None else {},
            "chat_id": str(chat_id or ""),
            "user_id": str(user_id or ""),
            "message_id": message_id,
            "created_at": ts,
            "expires_at": expires_at,
            "one_time": bool(one_time),
        }

    @staticmethod
    def _action_row(row) -> dict | None:
        if row is None:
            return None
        data = dict(row)
        data["payload"] = _decode_payload(data.get("payload_json"))
        data["one_time"] = bool(data.get("one_time", 1))
        return data

    def get_action(self, token) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM telegram_actions WHERE token = ?",
            (str(token or ""),),
        )
        return self._action_row(row)

    def claim_action(
        self,
        token,
        *,
        user_id=None,
        chat_id=None,
        now=None,
    ) -> dict | None:
        """Validate and atomically consume a one-time action token."""
        ts = self._ts(now)
        row_dict = None
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM telegram_actions WHERE token = ?",
                (str(token or ""),),
            ).fetchone()
            if row is None:
                return None
            data = dict(row)
            if float(data.get("expires_at") or 0) <= ts:
                return None
            if data.get("used_at") is not None:
                return None
            if user_id is not None and str(data.get("user_id") or "") and str(
                user_id
            ) != str(data.get("user_id")):
                return None
            if chat_id is not None and str(data.get("chat_id") or "") and str(
                chat_id
            ) != str(data.get("chat_id")):
                return None
            if bool(data.get("one_time", 1)):
                cursor = conn.execute(
                    "UPDATE telegram_actions SET used_at = ? "
                    "WHERE token = ? AND used_at IS NULL",
                    (ts, str(token)),
                )
                if not cursor.rowcount:
                    return None
            data["used_at"] = ts if bool(data.get("one_time", 1)) else data.get("used_at")
            row_dict = data
        return self._action_row(row_dict) if row_dict is not None else None

    def purge_expired_actions(self, now=None, include_used: bool = True) -> int:
        ts = self._ts(now)
        with self.db.transaction() as conn:
            if include_used:
                cursor = conn.execute(
                    "DELETE FROM telegram_actions "
                    "WHERE expires_at <= ? OR used_at IS NOT NULL",
                    (ts,),
                )
            else:
                cursor = conn.execute(
                    "DELETE FROM telegram_actions WHERE expires_at <= ?",
                    (ts,),
                )
            return int(cursor.rowcount or 0)

    # -- command log -----------------------------------------------------

    def log_command(
        self,
        *,
        chat_id="",
        user_id="",
        command="",
        args_redacted="",
        source="message",
        result="ok",
        duration_ms: int = 0,
        error="",
        trace_id="",
        ts=None,
    ) -> int:
        row_id = self.db.execute(
            """
            INSERT INTO telegram_command_log
                (ts, trace_id, chat_id, user_id, command, args_redacted,
                 source, result, duration_ms, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self._ts(ts),
                str(trace_id or ""),
                str(chat_id or ""),
                str(user_id or ""),
                str(command or "")[:120],
                str(args_redacted or "")[:500],
                str(source or ""),
                str(result or ""),
                int(duration_ms or 0),
                str(error or "")[:500],
            ),
        )
        return int(row_id or 0)

    def recent_commands(
        self,
        limit: int = 50,
        *,
        user_id=None,
        result=None,
    ) -> list[dict]:
        clauses = []
        params = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(str(user_id))
        if result is not None:
            clauses.append("result = ?")
            params.append(str(result))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.db.query(
            "SELECT * FROM telegram_command_log"
            + where
            + " ORDER BY ts DESC, id DESC LIMIT ?",
            tuple(params) + (max(1, int(limit)),),
        )
        return [dict(row) for row in rows]

    def purge_commands(self, before) -> int:
        try:
            cutoff = float(before)
        except (TypeError, ValueError):
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM telegram_command_log WHERE ts < ?",
                (cutoff,),
            )
            return int(cursor.rowcount or 0)

    # -- widgets ---------------------------------------------------------

    def save_widget(
        self,
        chat_id,
        message_id,
        widget_type,
        state_json,
        *,
        caption="",
        ttl_seconds=86400,
        now=None,
    ) -> None:
        ts = self._ts(now)
        expires_at = ts + max(1.0, float(ttl_seconds))
        self.db.execute(
            """
            INSERT INTO telegram_widgets
                (chat_id, message_id, widget_type, state_json, caption,
                 created_at, updated_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                widget_type = excluded.widget_type,
                state_json = excluded.state_json,
                caption = excluded.caption,
                updated_at = excluded.updated_at,
                expires_at = excluded.expires_at
            """,
            (
                str(chat_id),
                int(message_id),
                str(widget_type or ""),
                str(state_json or "{}"),
                str(caption or ""),
                ts,
                ts,
                expires_at,
            ),
        )

    def get_widget(self, chat_id, message_id) -> dict | None:
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            "SELECT * FROM telegram_widgets "
            "WHERE chat_id = ? AND message_id = ?",
            (str(chat_id), mid),
        )
        return dict(row) if row is not None else None

    def update_widget_state(
        self, chat_id, message_id, state_json, *, now=None
    ) -> bool:
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE telegram_widgets SET state_json = ?, updated_at = ? "
                "WHERE chat_id = ? AND message_id = ?",
                (str(state_json or "{}"), self._ts(now), str(chat_id), mid),
            )
            return bool(cursor.rowcount)

    def delete_widget(self, chat_id, message_id) -> bool:
        try:
            mid = int(message_id)
        except (TypeError, ValueError):
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM telegram_widgets "
                "WHERE chat_id = ? AND message_id = ?",
                (str(chat_id), mid),
            )
            return bool(cursor.rowcount)

    def list_widgets(
        self,
        *,
        now=None,
        active_only: bool = True,
        limit: int = 100,
        widget_type=None,
    ) -> list[dict]:
        clauses = []
        params = []
        if active_only:
            clauses.append("expires_at > ?")
            params.append(self._ts(now))
        if widget_type is not None:
            clauses.append("widget_type = ?")
            params.append(str(widget_type))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.db.query(
            "SELECT * FROM telegram_widgets"
            + where
            + " ORDER BY updated_at ASC LIMIT ?",
            tuple(params) + (max(1, int(limit)),),
        )
        return [dict(row) for row in rows]

    def count_widgets(self, now=None) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM telegram_widgets WHERE expires_at > ?",
            (self._ts(now),),
        )
        return int(row["n"]) if row is not None else 0

    def purge_expired_widgets(self, now=None) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM telegram_widgets WHERE expires_at <= ?",
                (self._ts(now),),
            )
            return int(cursor.rowcount or 0)

    # -- templates -------------------------------------------------------

    @staticmethod
    def _norm_template_name(name) -> str:
        return " ".join(str(name or "").lower().replace("ё", "е").split())

    def upsert_template(
        self, user_id, name, text, *, now=None
    ) -> bool:
        key = self._norm_template_name(name)
        content = str(text or "").strip()
        if not key or not content:
            return False
        ts = self._ts(now)
        self.db.execute(
            """
            INSERT INTO telegram_templates
                (user_id, name, text, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, name) DO UPDATE SET
                text = excluded.text,
                updated_at = excluded.updated_at
            """,
            (str(user_id or ""), key, content, ts, ts),
        )
        return True

    def list_templates(self, user_id) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM telegram_templates WHERE user_id = ? "
            "ORDER BY name ASC, id ASC",
            (str(user_id or ""),),
        )
        return [dict(row) for row in rows]

    def get_template(self, user_id, name) -> dict | None:
        key = self._norm_template_name(name)
        if not key:
            return None
        row = self.db.query_one(
            "SELECT * FROM telegram_templates "
            "WHERE user_id = ? AND name = ?",
            (str(user_id or ""), key),
        )
        return dict(row) if row is not None else None

    def delete_template(self, user_id, name) -> bool:
        key = self._norm_template_name(name)
        if not key:
            return False
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM telegram_templates "
                "WHERE user_id = ? AND name = ?",
                (str(user_id or ""), key),
            )
            return bool(cursor.rowcount)

    def migrate_user_templates(self, old_user_id, new_user_id) -> int:
        old = str(old_user_id or "").strip()
        new = str(new_user_id or "").strip()
        if not old or not new or old == new:
            return 0
        rows = self.list_templates(old)
        moved = 0
        with self.db.transaction() as conn:
            for row in rows:
                existing = conn.execute(
                    "SELECT 1 FROM telegram_templates "
                    "WHERE user_id = ? AND name = ?",
                    (new, row["name"]),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO telegram_templates "
                        "(user_id, name, text, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            new,
                            row["name"],
                            row["text"],
                            row["created_at"],
                            row["updated_at"],
                        ),
                    )
                    moved += 1
            conn.execute(
                "DELETE FROM telegram_templates WHERE user_id = ?", (old,)
            )
        return moved

    # -- export jobs -----------------------------------------------------

    def create_export_job(
        self,
        user_id,
        chat_id,
        kind,
        fmt,
        *,
        status="pending",
        now=None,
    ) -> int:
        return int(
            self.db.execute(
                "INSERT INTO telegram_export_jobs "
                "(user_id, chat_id, kind, format, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    str(user_id or ""),
                    str(chat_id or ""),
                    str(kind or ""),
                    str(fmt or ""),
                    str(status or ""),
                    self._ts(now),
                ),
            )
            or 0
        )

    def finish_export_job(
        self,
        job_id,
        *,
        status="done",
        file_path="",
        error="",
        now=None,
    ) -> None:
        self.db.execute(
            "UPDATE telegram_export_jobs SET status = ?, file_path = ?, "
            "error = ?, finished_at = ? WHERE id = ?",
            (
                str(status or ""),
                str(file_path or ""),
                str(error or "")[:500],
                self._ts(now),
                int(job_id),
            ),
        )

    # -- processed updates ----------------------------------------------

    def mark_update_seen(
        self, update_id, *, now=None, ttl_seconds=86400
    ) -> bool:
        """Record update_id; return True when it is new, False on duplicate."""
        try:
            uid = int(update_id)
        except (TypeError, ValueError):
            return True
        ts = self._ts(now)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO telegram_processed_updates "
                "(update_id, ts) VALUES (?, ?)",
                (uid, ts),
            )
            if cursor.rowcount:
                conn.execute(
                    "DELETE FROM telegram_processed_updates WHERE ts < ?",
                    (ts - max(60.0, float(ttl_seconds or 86400)),),
                )
                return True
            return False

    def is_update_seen(self, update_id) -> bool:
        try:
            uid = int(update_id)
        except (TypeError, ValueError):
            return False
        row = self.db.query_one(
            "SELECT 1 FROM telegram_processed_updates WHERE update_id = ?",
            (uid,),
        )
        return row is not None

    def purge_seen_updates(self, before) -> int:
        try:
            cutoff = float(before)
        except (TypeError, ValueError):
            return 0
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "DELETE FROM telegram_processed_updates WHERE ts < ?",
                (cutoff,),
            )
            return int(cursor.rowcount or 0)

    # -- alert state -----------------------------------------------------

    def get_alert(self, key) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM telegram_alert_state WHERE key = ?",
            (str(key or ""),),
        )
        if row is None:
            return None
        data = dict(row)
        data["active"] = bool(data.get("active"))
        return data

    def list_alert_states(self) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM telegram_alert_state ORDER BY updated_at DESC"
        )
        result = []
        for row in rows:
            data = dict(row)
            data["active"] = bool(data.get("active"))
            result.append(data)
        return result

    def set_alert(
        self,
        key,
        *,
        severity="",
        active=False,
        message="",
        last_sent_at=None,
        muted_until=None,
        now=None,
    ) -> None:
        ts = self._ts(now)
        existing = self.get_alert(key)
        if last_sent_at is None and existing is not None:
            last_sent_at = existing.get("last_sent_at")
        if muted_until is None and existing is not None and key != "__mute__":
            muted_until = existing.get("muted_until")
        self.db.execute(
            """
            INSERT INTO telegram_alert_state
                (key, severity, active, message, last_sent_at, muted_until,
                 updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                severity = excluded.severity,
                active = excluded.active,
                message = excluded.message,
                last_sent_at = excluded.last_sent_at,
                muted_until = excluded.muted_until,
                updated_at = excluded.updated_at
            """,
            (
                str(key or ""),
                str(severity or ""),
                1 if active else 0,
                str(message or "")[:500],
                float(last_sent_at or 0),
                None if muted_until is None else float(muted_until),
                ts,
            ),
        )

    def set_alerts_muted_until(self, muted_until, now=None) -> None:
        self.set_alert(
            "__mute__",
            severity="mute",
            active=False,
            message="",
            muted_until=muted_until,
            now=now,
        )

    def get_alerts_muted_until(self) -> float:
        row = self.get_alert("__mute__")
        if not row or row.get("muted_until") is None:
            return 0.0
        try:
            return float(row["muted_until"])
        except (TypeError, ValueError):
            return 0.0

    # -- housekeeping ----------------------------------------------------

    def purge_expired(self, now=None) -> dict:
        ts = self._ts(now)
        actions = self.purge_expired_actions(now=ts)
        widgets = self.purge_expired_widgets(now=ts)
        updates = self.purge_seen_updates(ts - 86400.0)
        return {
            "actions": actions,
            "widgets": widgets,
            "updates": updates,
        }

    def purge_before(self, before) -> int:
        """Purge command journal rows older than ``before`` (maintenance)."""
        return self.purge_commands(before)

    purge_old = purge_before

    def stats(self, now=None) -> dict:
        def _count(table):
            row = self.db.query_one(f"SELECT COUNT(*) AS n FROM {table}")
            return int(row["n"]) if row is not None else 0

        ts = self._ts(now)
        return {
            "chats": _count("telegram_chats"),
            "settings": _count("channel_settings"),
            "actions": _count("telegram_actions"),
            "commands": _count("telegram_command_log"),
            "widgets": self.count_widgets(now=ts),
            "templates": _count("telegram_templates"),
        }


__all__ = ["TelegramStore", "SCHEMA"]
