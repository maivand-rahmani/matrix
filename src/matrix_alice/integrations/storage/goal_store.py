"""Goals, their steps and the journal of what happened to each."""

from __future__ import annotations

import json
import time
from dataclasses import fields

from ...core.goals import Goal, Step

_SCHEMA = """
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    criteria TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    priority INTEGER NOT NULL DEFAULT 2,
    deadline TEXT NOT NULL DEFAULT '',
    autonomy TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    tainted INTEGER NOT NULL DEFAULT 0,
    next_wake_at REAL NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS goal_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id INTEGER NOT NULL,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    instructions TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'think',
    after TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT NOT NULL DEFAULT '',
    destructive INTEGER NOT NULL DEFAULT 0,
    tainted INTEGER NOT NULL DEFAULT 0,
    approved INTEGER NOT NULL DEFAULT 0,
    wait_for TEXT NOT NULL DEFAULT '',
    capability TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL DEFAULT '',
    ref TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    finished_at REAL NOT NULL DEFAULT 0,
    UNIQUE(goal_id, number)
);
CREATE TABLE IF NOT EXISTS goal_journal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_goal_steps ON goal_steps(goal_id);
CREATE INDEX IF NOT EXISTS idx_goal_journal ON goal_journal(goal_id, id);
"""

_JSON = {"criteria", "after"}
_BOOL = {"tainted", "destructive", "approved"}


def _encode(name, value):
    if name in _JSON:
        return json.dumps(list(value or []), ensure_ascii=False)
    if name in _BOOL:
        return int(bool(value))
    return value


def _decode(cls, row):
    data = {}
    for item in fields(cls):
        value = row[item.name]
        if item.name in _JSON:
            value = json.loads(value or "[]")
        elif item.name in _BOOL:
            value = bool(value)
        data[item.name] = value
    return cls(**data)


class GoalStore:
    def __init__(self, db):
        self.db = db
        db.executescript(_SCHEMA)

    def _insert(self, table, record) -> int:
        names = [f.name for f in fields(record) if f.name != "id"]
        marks = ",".join("?" for _ in names)
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"INSERT INTO {table} ({','.join(names)}) VALUES ({marks})",
                tuple(_encode(n, getattr(record, n)) for n in names),
            )
            return int(cursor.lastrowid)

    def _update(self, table, record_id, changes: dict, where: str = "", args=()) -> bool:
        sets = ", ".join(f"{name} = ?" for name in changes)
        values = [_encode(n, v) for n, v in changes.items()]
        with self.db.transaction() as conn:
            cursor = conn.execute(
                f"UPDATE {table} SET {sets} WHERE id = ?{where}", (*values, record_id, *args)
            )
            return bool(cursor.rowcount)

    # -- goals ------------------------------------------------------------

    def add(self, goal: Goal) -> Goal:
        goal.created_at = goal.updated_at = goal.created_at or time.time()
        goal.id = self._insert("goals", goal)
        return goal

    def get(self, goal_id) -> Goal | None:
        row = self.db.query_one("SELECT * FROM goals WHERE id = ?", (int(goal_id),))
        return _decode(Goal, row) if row is not None else None

    def list(self, user_id=None, statuses=()) -> list[Goal]:
        clauses, args = [], []
        if user_id is not None:
            clauses.append("user_id = ?")
            args.append(user_id)
        if statuses:
            clauses.append(f"status IN ({','.join('?' for _ in statuses)})")
            args.extend(statuses)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.query(f"SELECT * FROM goals{where} ORDER BY priority, id", tuple(args))
        return [_decode(Goal, row) for row in rows]

    def update(self, goal_id, **changes) -> bool:
        changes.setdefault("updated_at", time.time())
        return self._update("goals", int(goal_id), changes)

    def sleep_goal(self, goal_id, at: float, *, claimed: float) -> None:
        """Set the next wake unless something asked for attention meanwhile."""
        self._update("goals", int(goal_id), {"next_wake_at": at}, " AND next_wake_at = ?", (claimed,))

    # -- steps ------------------------------------------------------------

    def add_step(self, step: Step) -> Step:
        step.created_at = step.created_at or time.time()
        step.id = self._insert("goal_steps", step)
        return step

    def step(self, step_id) -> Step | None:
        row = self.db.query_one("SELECT * FROM goal_steps WHERE id = ?", (int(step_id),))
        return _decode(Step, row) if row is not None else None

    def steps(self, goal_id) -> list[Step]:
        rows = self.db.query(
            "SELECT * FROM goal_steps WHERE goal_id = ? ORDER BY number", (int(goal_id),)
        )
        return [_decode(Step, row) for row in rows]

    def steps_where(self, *, statuses=(), ref: str = "") -> list[Step]:
        if ref:
            rows = self.db.query("SELECT * FROM goal_steps WHERE ref = ?", (ref,))
        else:
            marks = ",".join("?" for _ in statuses)
            rows = self.db.query(
                f"SELECT * FROM goal_steps WHERE status IN ({marks}) ORDER BY id", tuple(statuses)
            )
        return [_decode(Step, row) for row in rows]

    def update_step(self, step_id, *, only_status: str = "", **changes) -> bool:
        """Change a step; with ``only_status`` only if it still has that status."""
        where = " AND status = ?" if only_status else ""
        args = (only_status,) if only_status else ()
        return self._update("goal_steps", int(step_id), changes, where, args)

    def count_starts(self, since: float) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM goal_journal WHERE kind = 'start' AND ts >= ?", (since,)
        )
        return int(row["n"])

    # -- journal ----------------------------------------------------------

    def log(self, goal_id, kind: str, text: str) -> None:
        self.db.execute(
            "INSERT INTO goal_journal (goal_id, ts, kind, text) VALUES (?, ?, ?, ?)",
            (int(goal_id), time.time(), kind, str(text)[:4000]),
        )

    def journal(self, goal_id, limit=20) -> list[dict]:
        rows = self.db.query(
            "SELECT ts, kind, text FROM goal_journal WHERE goal_id = ? ORDER BY id DESC LIMIT ?",
            (int(goal_id), limit),
        )
        return [dict(row) for row in reversed(rows)]

    def count_journal(self, goal_id, kind: str, since: float) -> int:
        row = self.db.query_one(
            "SELECT COUNT(*) AS n FROM goal_journal WHERE goal_id = ? AND kind = ? AND ts >= ?",
            (int(goal_id), kind, since),
        )
        return int(row["n"])
