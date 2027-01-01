"""Owner-scoped storage for Mini App OpenCode task run requests.

A run request is created with a fresh random bearer token, but only the
token's SHA-256 digest is persisted.  Claiming a request is an atomic
single-winner transition in SQLite so separate processes/connections cannot
launch the same task twice.  Ambiguous ``starting`` records are never swept
or reset automatically.
"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS miniapp_run_requests (
    token_hash TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'starting', 'started', 'failed')),
    job_id INTEGER CHECK (job_id IS NULL OR job_id > 0)
);
CREATE INDEX IF NOT EXISTS idx_miniapp_run_requests_owner
    ON miniapp_run_requests(owner_id, created_at);
"""

_COLUMNS = (
    "owner_id, payload, reason, state, job_id, created_at, expires_at"
)


def _require_owner(owner_id) -> str:
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise ValueError("owner_id must be a non-empty string")
    return owner_id


def _lookup(token, owner_id):
    """Validate lookup inputs and derive the stored token digest."""
    if not isinstance(token, str) or not token.strip():
        return None
    if not isinstance(owner_id, str) or not owner_id.strip():
        return None
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return digest, owner_id


def _validate_ttl(ttl_seconds) -> float:
    if isinstance(ttl_seconds, bool) or not isinstance(
        ttl_seconds, (int, float)
    ):
        raise ValueError("ttl_seconds must be a positive finite number")
    ttl = float(ttl_seconds)
    if not math.isfinite(ttl) or ttl <= 0:
        raise ValueError("ttl_seconds must be a positive finite number")
    return ttl


def _encode_payload(payload) -> str:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        decoded = json.loads(encoded)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("payload must be a JSON object") from exc
    if not isinstance(decoded, dict) or decoded != payload:
        raise ValueError("payload must be a JSON object")
    return encoded


def _row_value(row, key: str, index: int):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return row[index]


def _build_record(row) -> dict:
    raw_payload = _row_value(row, "payload", 1)
    payload = json.loads(raw_payload)
    if not isinstance(payload, dict):
        raise ValueError("stored payload is not a JSON object")
    job_id = _row_value(row, "job_id", 4)
    return {
        "owner_id": _row_value(row, "owner_id", 0),
        "payload": payload,
        "reason": str(_row_value(row, "reason", 2) or ""),
        "state": str(_row_value(row, "state", 3) or ""),
        "job_id": None if job_id is None else int(job_id),
        "created_at": float(_row_value(row, "created_at", 5)),
        "expires_at": float(_row_value(row, "expires_at", 6)),
    }


class MiniAppRunStore:
    """Persistent, owner-scoped one-shot run request storage."""

    def __init__(self, db, *, clock=time.time, ttl_seconds=300):
        self.db = db
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        self.db.executescript(_SCHEMA)

    def _now(self) -> float:
        raw = self._clock()
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError("clock must return a finite timestamp")
        try:
            now = float(raw)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("clock must return a finite timestamp") from exc
        if not math.isfinite(now):
            raise ValueError("clock must return a finite timestamp")
        return now

    def create(self, owner_id, payload, reason="") -> str:
        """Persist a new pending request and return its raw bearer token."""
        owner = _require_owner(owner_id)
        encoded = _encode_payload(payload)
        if reason is None:
            reason_text = ""
        elif isinstance(reason, str):
            reason_text = reason
        else:
            raise ValueError("reason must be a string")
        ttl = _validate_ttl(self._ttl_seconds)
        created_at = self._now()
        expires_at = created_at + ttl
        if not math.isfinite(expires_at):
            raise ValueError("expires_at must be finite")
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        self.db.execute(
            """
            INSERT INTO miniapp_run_requests
                (token_hash, owner_id, payload, reason, created_at,
                 expires_at, state, job_id)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL)
            """,
            (digest, owner, encoded, reason_text, created_at, expires_at),
        )
        return token

    def inspect(self, token, owner_id) -> dict | None:
        key = _lookup(token, owner_id)
        if key is None:
            return None
        digest, owner = key
        row = self.db.query_one(
            f"SELECT {_COLUMNS} FROM miniapp_run_requests "
            "WHERE token_hash = ? AND owner_id = ?",
            (digest, owner),
        )
        if row is None:
            return None
        return _build_record(row)

    def find_by_job(self, owner_id, job_id) -> dict | None:
        """Return the owner's run request for a launched job, if any."""
        owner = _require_owner(owner_id)
        if (
            isinstance(job_id, bool)
            or not isinstance(job_id, int)
            or job_id <= 0
        ):
            return None
        row = self.db.query_one(
            f"SELECT {_COLUMNS} FROM miniapp_run_requests "
            "WHERE owner_id = ? AND job_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (owner, job_id),
        )
        if row is None:
            return None
        return _build_record(row)

    def claim(self, token, owner_id) -> tuple[str, dict | None]:
        key = _lookup(token, owner_id)
        if key is None:
            return "missing", None
        digest, owner = key
        with self.db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM miniapp_run_requests "
                "WHERE token_hash = ? AND owner_id = ?",
                (digest, owner),
            ).fetchone()
            if row is None:
                return "missing", None
            record = _build_record(row)
            state = record["state"]
            if state == "pending":
                now = self._now()
                if now >= record["expires_at"]:
                    return "expired", record
                cursor = conn.execute(
                    "UPDATE miniapp_run_requests SET state = 'starting' "
                    "WHERE token_hash = ? AND owner_id = ? "
                    "AND state = 'pending'",
                    (digest, owner),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("run request claim lost atomicity")
                record = dict(record)
                record["state"] = "starting"
                return "claimed", record
            if state == "starting":
                return "in_progress", record
            if state == "started":
                return "started", record
            if state == "failed":
                return "failed", record
            raise RuntimeError("unknown run request state")

    def invalidate_pending(self, token, owner_id) -> tuple[str, dict | None]:
        """Atomically fail a pending request so it can never be claimed.

        Returns ``("invalidated", record)`` only when this call moved the
        request from ``pending`` to ``failed``.  If another caller already
        claimed it, the current outcome is reported without changing it.
        """
        key = _lookup(token, owner_id)
        if key is None:
            return "missing", None
        digest, owner = key
        with self.db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM miniapp_run_requests "
                "WHERE token_hash = ? AND owner_id = ?",
                (digest, owner),
            ).fetchone()
            if row is None:
                return "missing", None
            record = _build_record(row)
            state = record["state"]
            if state == "pending":
                now = self._now()
                if now >= record["expires_at"]:
                    return "expired", record
                cursor = conn.execute(
                    "UPDATE miniapp_run_requests SET state = 'failed' "
                    "WHERE token_hash = ? AND owner_id = ? "
                    "AND state = 'pending'",
                    (digest, owner),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError(
                        "run request invalidation lost atomicity"
                    )
                record = dict(record)
                record["state"] = "failed"
                return "invalidated", record
            if state == "starting":
                return "in_progress", record
            if state == "started":
                return "started", record
            if state == "failed":
                return "failed", record
            raise RuntimeError("unknown run request state")

    def mark_started(self, token, owner_id, job_id) -> bool:
        if (
            isinstance(job_id, bool)
            or not isinstance(job_id, int)
            or job_id <= 0
        ):
            raise ValueError("job_id must be a positive integer")
        key = _lookup(token, owner_id)
        if key is None:
            return False
        digest, owner = key
        with self.db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT state, job_id FROM miniapp_run_requests "
                "WHERE token_hash = ? AND owner_id = ?",
                (digest, owner),
            ).fetchone()
            if row is None:
                return False
            state = _row_value(row, "state", 0)
            existing_job = _row_value(row, "job_id", 1)
            if state == "starting":
                cursor = conn.execute(
                    "UPDATE miniapp_run_requests "
                    "SET state = 'started', job_id = ? "
                    "WHERE token_hash = ? AND owner_id = ? "
                    "AND state = 'starting'",
                    (job_id, digest, owner),
                )
                return cursor.rowcount == 1
            if state == "started":
                return existing_job is not None and int(existing_job) == job_id
            return False

    def mark_failed(self, token, owner_id) -> bool:
        key = _lookup(token, owner_id)
        if key is None:
            return False
        digest, owner = key
        with self.db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT state FROM miniapp_run_requests "
                "WHERE token_hash = ? AND owner_id = ?",
                (digest, owner),
            ).fetchone()
            if row is None:
                return False
            state = _row_value(row, "state", 0)
            if state == "starting":
                cursor = conn.execute(
                    "UPDATE miniapp_run_requests SET state = 'failed' "
                    "WHERE token_hash = ? AND owner_id = ? "
                    "AND state = 'starting'",
                    (digest, owner),
                )
                return cursor.rowcount == 1
            return state == "failed"
