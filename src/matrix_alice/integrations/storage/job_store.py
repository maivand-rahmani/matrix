"""SQLite-backed storage for background/agent job tracking."""

from __future__ import annotations

import json
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    command TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    background INTEGER NOT NULL DEFAULT 0,
    started_at REAL NOT NULL,
    finished_at REAL,
    result TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    updated_at REAL,
    session_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, started_at);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
"""

_MIGRATION_COLUMNS = (
    ("attempts", "INTEGER NOT NULL DEFAULT 1"),
    ("max_attempts", "INTEGER NOT NULL DEFAULT 3"),
    ("updated_at", "REAL"),
    ("session_id", "TEXT NOT NULL DEFAULT ''"),
    ("kind", "TEXT NOT NULL DEFAULT ''"),
    ("payload", "TEXT NOT NULL DEFAULT ''"),
)

_COLUMNS = (
    "id, user_id, command, status, background, started_at, finished_at, "
    "result, error, attempts, max_attempts, updated_at, session_id, kind, "
    "payload"
)

_UNSET = object()


def _encode_payload(payload) -> str:
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    try:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return str(payload)


def _safe_int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class JobStore:
    """Persistence for task jobs in the shared SQLite database."""

    def __init__(self, db):
        self.db = db
        self.db.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Safely add newer columns/indexes to an existing jobs table."""
        rows = self.db.query("PRAGMA table_info(jobs)")
        existing = set()
        for row in rows:
            try:
                existing.add(row["name"])
            except (KeyError, TypeError, IndexError):
                existing.add(row[1])
        for name, definition in _MIGRATION_COLUMNS:
            if name in existing:
                continue
            try:
                self.db.execute(
                    f"ALTER TABLE jobs ADD COLUMN {name} {definition}"
                )
            except Exception:
                # A concurrent process may have added the column first.
                pass
        # Backfill updated_at for legacy rows using their start timestamp.
        try:
            self.db.execute(
                "UPDATE jobs SET updated_at = started_at "
                "WHERE updated_at IS NULL"
            )
        except Exception:
            pass
        try:
            self.db.executescript(
                "CREATE INDEX IF NOT EXISTS idx_jobs_updated "
                "ON jobs(status, updated_at);"
            )
        except Exception:
            pass

    @staticmethod
    def _row_to_dict(row) -> dict:
        data = dict(row)
        data["background"] = bool(data.get("background"))
        data["attempts"] = _safe_int(data.get("attempts"), 1)
        data["max_attempts"] = max(
            1, _safe_int(data.get("max_attempts"), 3)
        )
        data["session_id"] = str(data.get("session_id") or "")
        data["kind"] = str(data.get("kind") or "")
        data["payload"] = str(data.get("payload") or "")
        return data

    def create(
        self,
        user_id: str,
        command: str,
        background: bool = False,
        started_at: float | None = None,
        *,
        kind: str = "",
        session_id: str = "",
        payload="",
        max_attempts: int | None = None,
        attempts: int = 1,
    ) -> int:
        ts = time.time() if started_at is None else float(started_at)
        max_a = (
            3 if max_attempts is None else _safe_int(max_attempts, 3)
        )
        max_a = max(1, max_a)
        att = max(0, min(_safe_int(attempts, 1), max_a))
        row_id = self.db.execute(
            """
            INSERT INTO jobs
                (user_id, command, status, background, started_at,
                 finished_at, result, error, attempts, max_attempts,
                 updated_at, session_id, kind, payload)
            VALUES (?, ?, 'running', ?, ?, NULL, '', '', ?, ?, ?, ?, ?, ?)
            """,
            (
                str(user_id or ""),
                str(command or ""),
                1 if background else 0,
                ts,
                att,
                max_a,
                ts,
                str(session_id or ""),
                str(kind or ""),
                _encode_payload(payload),
            ),
        )
        return int(row_id or 0)

    def finish(
        self,
        job_id: int,
        status: str,
        result: str = "",
        error: str = "",
        finished_at: float | None = None,
        *,
        updated_at: float | None = None,
        attempts: int | None = None,
    ) -> None:
        ts = time.time() if finished_at is None else float(finished_at)
        upd = ts if updated_at is None else float(updated_at)
        if attempts is None:
            self.db.execute(
                """
                UPDATE jobs
                SET status = ?, result = ?, error = ?, finished_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    str(status or ""),
                    str(result or ""),
                    str(error or ""),
                    ts,
                    upd,
                    int(job_id),
                ),
            )
        else:
            self.db.execute(
                """
                UPDATE jobs
                SET status = ?, result = ?, error = ?, finished_at = ?,
                    updated_at = ?, attempts = ?
                WHERE id = ?
                """,
                (
                    str(status or ""),
                    str(result or ""),
                    str(error or ""),
                    ts,
                    upd,
                    _safe_int(attempts, 1),
                    int(job_id),
                ),
            )

    def mark_status(
        self,
        job_id: int,
        status: str,
        *,
        result: str | None = None,
        error: str | None = None,
        updated_at: float | None = None,
        finished_at=_UNSET,
        attempts: int | None = None,
    ) -> dict | None:
        """Update lifecycle fields, leaving omitted values untouched."""
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return None
        ts = time.time() if updated_at is None else float(updated_at)
        fields = ["status = ?", "updated_at = ?"]
        params: list = [str(status or ""), ts]
        if result is not None:
            fields.append("result = ?")
            params.append(str(result or ""))
        if error is not None:
            fields.append("error = ?")
            params.append(str(error or ""))
        if finished_at is not _UNSET:
            fields.append("finished_at = ?")
            params.append(None if finished_at is None else float(finished_at))
        if attempts is not None:
            fields.append("attempts = ?")
            params.append(_safe_int(attempts, 1))
        params.append(numeric_id)
        self.db.execute(
            f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?",
            tuple(params),
        )
        return self.get(numeric_id)

    def mark_result(
        self,
        job_id: int,
        result: str,
        status: str | None = None,
        error: str | None = None,
        updated_at: float | None = None,
    ) -> dict | None:
        fields = ["result = ?", "updated_at = ?"]
        params: list = [
            str(result or ""),
            time.time() if updated_at is None else float(updated_at),
        ]
        if status is not None:
            fields.append("status = ?")
            params.append(str(status or ""))
        if error is not None:
            fields.append("error = ?")
            params.append(str(error or ""))
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return None
        params.append(numeric_id)
        self.db.execute(
            f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?",
            tuple(params),
        )
        return self.get(numeric_id)

    def mark_attempt(
        self,
        job_id: int,
        attempts: int | None = None,
        *,
        status: str | None = None,
        error: str | None = None,
        updated_at: float | None = None,
    ) -> dict | None:
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return None
        current = self.get(numeric_id)
        if current is None:
            return None
        if attempts is None:
            new_attempts = _safe_int(current.get("attempts"), 0) + 1
        else:
            new_attempts = _safe_int(attempts, 0)
        fields = ["attempts = ?", "updated_at = ?"]
        params: list = [
            new_attempts,
            time.time() if updated_at is None else float(updated_at),
        ]
        if status is not None:
            fields.append("status = ?")
            params.append(str(status or ""))
        if error is not None:
            fields.append("error = ?")
            params.append(str(error or ""))
        params.append(numeric_id)
        self.db.execute(
            f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?",
            tuple(params),
        )
        return self.get(numeric_id)

    mark_attempts = mark_attempt

    def recover_stale(
        self,
        now: float | None = None,
        stale_after: float | None = None,
        reason: str | None = None,
    ) -> list[dict]:
        """Recover running jobs left behind by a crash/stale worker.

        With ``stale_after=None`` every running job is treated as an orphan
        (startup recovery).  When a positive age is supplied, only running
        jobs whose ``updated_at``/``started_at`` is older than the threshold
        are recovered.  A job with attempts left is moved to ``retry`` and
        its attempt counter is advanced; exhausted jobs are marked
        ``failed``.  Both carry the reason in ``error``.
        """
        ts = time.time() if now is None else float(now)
        if stale_after is None:
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "WHERE status = 'running' "
                "ORDER BY started_at ASC, id ASC"
            )
        else:
            threshold = ts - max(0.0, float(stale_after))
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "WHERE status = 'running' "
                "AND COALESCE(updated_at, started_at) <= ? "
                "ORDER BY started_at ASC, id ASC",
                (threshold,),
            )
        message = str(
            reason or "stale/orphaned running job recovered"
        ).strip() or "stale/orphaned running job recovered"
        recovered: list[dict] = []
        for row in rows:
            job = self._row_to_dict(row)
            job_id = _safe_int(job.get("id"), 0)
            attempts = max(0, _safe_int(job.get("attempts"), 1))
            max_attempts = max(
                1, _safe_int(job.get("max_attempts"), 3)
            )
            if attempts < max_attempts:
                new_attempts = attempts + 1
                status = "retry"
                finished_at = None
            else:
                new_attempts = attempts
                status = "failed"
                finished_at = ts
            self.db.execute(
                """
                UPDATE jobs
                SET status = ?, attempts = ?, error = ?, updated_at = ?,
                    finished_at = ?
                WHERE id = ? AND status = 'running'
                """,
                (
                    status,
                    new_attempts,
                    message,
                    ts,
                    finished_at,
                    job_id,
                ),
            )
            updated = self.get(job_id)
            if updated is not None:
                recovered.append(updated)
        return recovered

    recover_stale_running = recover_stale

    def recover_orphans(
        self,
        now: float | None = None,
        reason: str | None = None,
    ) -> list[dict]:
        return self.recover_stale(
            now=now, stale_after=None, reason=reason
        )

    def get(self, job_id: int) -> dict | None:
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return None
        row = self.db.query_one(
            f"SELECT {_COLUMNS} FROM jobs WHERE id = ?",
            (numeric_id,),
        )
        return self._row_to_dict(row) if row is not None else None

    def find_by_id(
        self, job_id: int, user_id: str | None = None
    ) -> dict | None:
        job = self.get(job_id)
        if job is None:
            return None
        if user_id is not None and str(job.get("user_id") or "") != str(
            user_id
        ):
            return None
        return job

    def list_active(self, user_id: str | None = None) -> list[dict]:
        if user_id is None:
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "WHERE status = 'running' "
                "ORDER BY started_at DESC, id DESC"
            )
        else:
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "WHERE status = 'running' AND user_id = ? "
                "ORDER BY started_at DESC, id DESC",
                (str(user_id),),
            )
        return [self._row_to_dict(row) for row in rows]

    def list_failed(self, user_id: str | None = None, limit: int = 20) -> list[dict]:
        """Jobs that failed and were not dismissed, newest first."""
        clause, params = "", []
        if user_id is not None:
            clause, params = " AND user_id = ?", [str(user_id)]
        rows = self.db.query(
            f"SELECT {_COLUMNS} FROM jobs "
            f"WHERE status IN ('failed', 'error'){clause} "
            "ORDER BY COALESCE(finished_at, updated_at, started_at) DESC, id DESC LIMIT ?",
            (*params, max(0, int(limit))),
        )
        return [self._row_to_dict(row) for row in rows]

    def list_recent(
        self, user_id: str | None = None, limit: int = 5
    ) -> list[dict]:
        try:
            lim = int(limit)
        except (TypeError, ValueError):
            lim = 5
        if lim <= 0:
            return []
        if user_id is None:
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                (lim,),
            )
        else:
            rows = self.db.query(
                f"SELECT {_COLUMNS} FROM jobs "
                "WHERE user_id = ? "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                (str(user_id), lim),
            )
        return [self._row_to_dict(row) for row in rows]

    def purge_old(
        self,
        older_than_seconds: float | None = None,
        now: float | None = None,
    ) -> int:
        """Delete finished/terminal jobs older than the retention window."""
        if older_than_seconds is None:
            older_than_seconds = 30 * 86400
        try:
            seconds = float(older_than_seconds)
        except (TypeError, ValueError):
            return 0
        if seconds <= 0:
            return 0
        ts = time.time() if now is None else float(now)
        cutoff = ts - seconds
        with self.db.transaction() as conn:
            cursor = conn.execute(
                """
                DELETE FROM jobs
                WHERE status NOT IN ('running', 'retry')
                  AND COALESCE(finished_at, updated_at, started_at) < ?
                """,
                (cutoff,),
            )
            return int(cursor.rowcount or 0)

    def purge(
        self,
        older_than_seconds: float | None = None,
        now: float | None = None,
    ) -> int:
        return self.purge_old(older_than_seconds=older_than_seconds, now=now)

    def count(
        self, status: str | None = None, user_id: str | None = None
    ) -> int:
        clauses: list[str] = []
        params: list = []
        if status is not None:
            clauses.append("status = ?")
            params.append(str(status))
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(str(user_id))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        row = self.db.query_one(
            f"SELECT COUNT(*) AS n FROM jobs{where}", tuple(params)
        )
        if row is None:
            return 0
        try:
            return int(row["n"])
        except (KeyError, TypeError, IndexError):
            return int(row[0])

    def stats(self) -> dict:
        rows = self.db.query(
            "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status"
        )
        by_status: dict[str, int] = {}
        for row in rows:
            try:
                status = str(row["status"] or "")
                count = int(row["n"])
            except (KeyError, TypeError, IndexError):
                status = str(row[0] or "")
                count = int(row[1])
            by_status[status] = count
        total = sum(by_status.values())
        done = sum(
            by_status.get(key, 0) for key in ("done", "success", "ok")
        )
        failed = sum(
            by_status.get(key, 0) for key in ("failed", "error")
        )
        cancelled = sum(
            by_status.get(key, 0)
            for key in ("cancelled", "canceled", "cancel")
        )
        running = by_status.get("running", 0)
        retry = by_status.get("retry", 0)
        return {
            "total": total,
            "running": running,
            "retry": retry,
            "active": running + retry,
            "done": done,
            "failed": failed,
            "cancelled": cancelled,
            "by_status": by_status,
        }
