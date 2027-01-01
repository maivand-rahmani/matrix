"""Shared desired state for station-level always-on voice availability.

The mode is one global station-level preference stored through
:class:`ConfigService` in a file-backed :class:`ConfigStore`.  This service
only records and transitions that desired mode.  It never sends Yandex
actions, starts timers, opens a voice session, or reports observed runtime
metrics: the runtime session remains explicitly unknown until something else
observes it.

Transitions read and write the mode in one SQLite ``BEGIN IMMEDIATE``
transaction so concurrent connections and processes cannot overwrite a
``disable`` with a stale ``resume``.
"""

from __future__ import annotations

import json
import time

from ...integrations.storage.config_store import ConfigStore
from ...observability import log
from ..config import ConfigError

OFF = "off"
ON = "on"
PAUSED = "paused"
MODES = (OFF, ON, PAUSED)
MODE_KEY = "always_on.mode"
SESSION_STATE = "unknown"
RUNTIME_STATE = "unverified"
PERSISTENCE_STATE = "durable"

_SELECT_MODE = "SELECT value FROM matrix_config WHERE key = ?"
_UPSERT_MODE = (
    "INSERT INTO matrix_config (key, value, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
    "updated_at = excluded.updated_at"
)


class AlwaysOnService:
    """Explicit desired-mode transitions with durable persistence only.

    The degraded ``ConfigService`` (in-memory store) and ``:memory:`` SQLite
    databases are refused rather than pretending a change was saved.
    """

    def __init__(self, config):
        self.config = config

    # -- public API -------------------------------------------------------

    def status(self) -> dict:
        _, db = self._store()
        try:
            row = db.query_one(_SELECT_MODE, (MODE_KEY,))
        except Exception as exc:
            log("always-on mode read failed", type(exc).__name__)
            raise ConfigError("always-on: не удалось прочитать режим") from None
        raw = row["value"] if row is not None else None
        return self._status(self._decode_mode(raw))

    def enable(self, *, actor: str = "cli") -> dict:
        return self._transition("enable", actor=actor)

    def disable(self, *, actor: str = "cli") -> dict:
        return self._transition("disable", actor=actor)

    def pause(self, *, actor: str = "cli") -> dict:
        return self._transition("pause", actor=actor)

    def resume(self, *, actor: str = "cli") -> dict:
        return self._transition("resume", actor=actor)

    # -- internals --------------------------------------------------------

    @staticmethod
    def _status(mode: str) -> dict:
        return {
            "mode": mode,
            "session": SESSION_STATE,
            "runtime": RUNTIME_STATE,
            "persistence": PERSISTENCE_STATE,
        }

    def _store(self):
        store = getattr(self.config, "store", None)
        if not isinstance(store, ConfigStore):
            raise ConfigError(
                "always-on: хранилище недоступно (нужен durable ConfigStore)"
            )
        db = getattr(store, "db", None)
        path = str(getattr(db, "path", "") or "")
        if not path or path == ":memory:" or path.startswith("file::memory:"):
            raise ConfigError(
                "always-on: хранилище недоступно (нужен файловый ConfigStore)"
            )
        return store, db

    @staticmethod
    def _decode_mode(raw) -> str:
        if raw is None:
            return OFF
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            log("always-on mode decode failed")
            raise ConfigError("always-on: повреждённый режим в хранилище") from None
        if value not in MODES:
            raise ConfigError("always-on: неизвестный сохранённый режим")
        return value

    @staticmethod
    def _next_mode(action: str, current: str) -> str:
        if action == "enable":
            return ON
        if action == "disable":
            return OFF
        if action == "pause":
            if current == OFF:
                raise ConfigError(
                    "always-on: режим off; pause не включает его — сначала enable"
                )
            return PAUSED
        if action == "resume":
            if current == OFF:
                raise ConfigError(
                    "always-on: режим off; resume не включает его — сначала enable"
                )
            return ON
        raise AssertionError(f"unknown always-on action: {action}")

    def _transition(self, action: str, *, actor: str) -> dict:
        _, db = self._store()
        try:
            with db.transaction() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(_SELECT_MODE, (MODE_KEY,)).fetchone()
                raw = row["value"] if row is not None else None
                current = self._decode_mode(raw)
                mode = self._next_mode(action, current)
                conn.execute(
                    _UPSERT_MODE,
                    (MODE_KEY, json.dumps(mode, ensure_ascii=False), time.time()),
                )
        except ConfigError:
            raise
        except Exception as exc:
            log("always-on mode transition failed", type(exc).__name__)
            raise ConfigError("always-on: не удалось сохранить режим") from None
        self._record_audit(actor)
        return self._status(mode)

    def _record_audit(self, actor: str) -> None:
        record = getattr(self.config, "_record", None)
        if not callable(record):
            return
        try:
            record("config_set", MODE_KEY, actor)
        except Exception as exc:
            log("always-on audit failed", type(exc).__name__)
