"""Registered devices, one-time pairing codes and their jobs."""

from __future__ import annotations

import json
import time

from ...core.nodes import Job, Node

_SCHEMA = """
CREATE TABLE IF NOT EXISTS node_pairings (
    code_hash TEXT PRIMARY KEY,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    token_hash TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    capabilities TEXT NOT NULL DEFAULT '[]',
    allowed TEXT NOT NULL DEFAULT '[]',
    info TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL DEFAULT 0,
    online INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS node_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    node_id INTEGER NOT NULL,
    capability TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    user_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    result TEXT NOT NULL DEFAULT '',
    artifact TEXT NOT NULL DEFAULT '',
    expected INTEGER NOT NULL DEFAULT 0,
    announce INTEGER NOT NULL DEFAULT 1,
    cancel INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    sent_at REAL NOT NULL DEFAULT 0,
    finished_at REAL NOT NULL DEFAULT 0
);
"""


def _node(row) -> Node:
    return Node(
        id=row["id"], name=row["name"], platform=row["platform"], status=row["status"],
        capabilities=json.loads(row["capabilities"] or "[]"),
        allowed=json.loads(row["allowed"] or "[]"), info=json.loads(row["info"] or "{}"),
        created_at=row["created_at"], last_seen=row["last_seen"], online=bool(row["online"]),
    )


def _job(row) -> Job:
    return Job(
        id=row["id"], node_id=row["node_id"], capability=row["capability"],
        args=json.loads(row["args"] or "{}"), user_id=row["user_id"], status=row["status"],
        result=row["result"], artifact=row["artifact"], expected=bool(row["expected"]),
        announce=bool(row["announce"]),
        cancel=bool(row["cancel"]), created_at=row["created_at"], sent_at=row["sent_at"],
        finished_at=row["finished_at"],
    )


def _encode(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return int(value)
    return value


class NodeStore:
    def __init__(self, db):
        self.db = db
        db.executescript(_SCHEMA)

    # -- pairing ----------------------------------------------------------

    def add_pairing(self, code_hash: str, expires_at: float) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO node_pairings (code_hash, expires_at) VALUES (?, ?)",
            (code_hash, expires_at),
        )

    def take_pairing(self, code_hash: str, now: float) -> bool:
        """Use a code once; expired ones are swept on the way."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM node_pairings WHERE expires_at < ?", (now,))
            cursor = conn.execute("DELETE FROM node_pairings WHERE code_hash = ?", (code_hash,))
            return cursor.rowcount == 1

    # -- nodes ------------------------------------------------------------

    def add_node(self, name, token_hash, platform, capabilities) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO nodes (name, token_hash, platform, capabilities, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, token_hash, platform, _encode(list(capabilities)), time.time()),
            )
            return int(cursor.lastrowid)

    def node(self, node_id) -> Node | None:
        row = self.db.query_one("SELECT * FROM nodes WHERE id = ?", (node_id,))
        return _node(row) if row is not None else None

    def by_name(self, name: str) -> Node | None:
        row = self.db.query_one("SELECT * FROM nodes WHERE name = ?", (name,))
        return _node(row) if row is not None else None

    def by_token(self, token_hash: str) -> Node | None:
        row = self.db.query_one("SELECT * FROM nodes WHERE token_hash = ?", (token_hash,))
        return _node(row) if row is not None else None

    def nodes(self) -> list[Node]:
        return [_node(r) for r in self.db.query("SELECT * FROM nodes ORDER BY name")]

    def update_node(self, node_id, **changes) -> None:
        sets = ", ".join(f"{name} = ?" for name in changes)
        self.db.execute(
            f"UPDATE nodes SET {sets} WHERE id = ?",
            (*[_encode(v) for v in changes.values()], node_id),
        )

    def delete_node(self, node_id) -> None:
        self.db.execute("DELETE FROM nodes WHERE id = ?", (node_id,))

    # -- jobs -------------------------------------------------------------

    def add_job(self, node_id, capability, args, user_id, expected, announce=True) -> int:
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO node_jobs (node_id, capability, args, user_id, expected, announce, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (node_id, capability, _encode(dict(args)), user_id, int(expected), int(announce),
                 time.time()),
            )
            return int(cursor.lastrowid)

    def job(self, job_id) -> Job | None:
        row = self.db.query_one("SELECT * FROM node_jobs WHERE id = ?", (job_id,))
        return _job(row) if row is not None else None

    def jobs(self, statuses=(), node_id=None, limit=100) -> list[Job]:
        sql, params, where = "SELECT * FROM node_jobs", [], []
        if statuses:
            where.append(f"status IN ({', '.join('?' * len(statuses))})")
            params += list(statuses)
        if node_id is not None:
            where.append("node_id = ?")
            params.append(node_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        return [_job(r) for r in self.db.query(sql, (*params, limit))][::-1]

    def update_job(self, job_id, only_status: tuple = (), **changes) -> bool:
        sets = ", ".join(f"{name} = ?" for name in changes)
        sql = f"UPDATE node_jobs SET {sets} WHERE id = ?"
        params = [*[_encode(v) for v in changes.values()], job_id]
        if only_status:
            sql += f" AND status IN ({', '.join('?' * len(only_status))})"
            params += list(only_status)
        with self.db.transaction() as conn:
            return conn.execute(sql, params).rowcount == 1
