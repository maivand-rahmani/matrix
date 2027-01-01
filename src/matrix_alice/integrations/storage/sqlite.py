"""Shared SQLite database helper used by persistent stores.

The assistant keeps a small amount of durable state (long-term memory,
reminders, preferences, metrics, delivery outbox).  All of it lives in one
SQLite file.  A single connection guarded by a re-entrant lock keeps the
concurrency model simple and predictable for the low-volume webhook workload.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager


class SqliteDatabase:
    """Thread-safe SQLite wrapper with WAL and short transactions."""

    def __init__(self, path):
        self.path = str(path)
        if self.path != ":memory:":
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, timeout=10.0
        )
        self._conn.row_factory = sqlite3.Row
        try:
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.DatabaseError:
            pass

    def executescript(self, script):
        with self._lock:
            self._conn.executescript(script)
            self._conn.commit()

    def execute(self, sql, params=()):
        with self._lock:
            cursor = self._conn.execute(sql, params)
            self._conn.commit()
            return cursor.lastrowid

    def query(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql, params=()):
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    @contextmanager
    def transaction(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
