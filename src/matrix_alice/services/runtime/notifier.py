"""Tell the user, but not in the middle of the night."""

from __future__ import annotations

import json
import threading
from datetime import datetime

from ...observability import log
from ..brain.watch import in_quiet_hours

STATE_KEY = "runtime:queued"
MAX_QUEUED = 30


class Notifier:
    def __init__(self, send, *, state=None, quiet="", now=lambda user_id: datetime.now()):
        self.send = send  # (user_id, text, buttons) -> bool
        self.state = state
        self.quiet = quiet
        self.now = now  # the user's local time
        self.on_sent = lambda user_id, text: None
        self._queue: list = self._load()
        self._lock = threading.Lock()

    def _load(self) -> list:
        raw = self.state.get_state(STATE_KEY) if self.state else None
        try:
            return json.loads(raw) if raw else []
        except ValueError:
            return []

    def _save(self) -> None:
        if self.state:
            try:
                self.state.set_state(STATE_KEY, json.dumps(self._queue, ensure_ascii=False))
            except Exception as exc:
                log("notifications not saved", type(exc).__name__)

    def _quiet_now(self, user_id) -> bool:
        return bool(self.quiet) and in_quiet_hours(self.quiet, self.now(user_id))

    def _deliver(self, user_id, text, buttons) -> bool:
        try:
            sent = bool(self.send(user_id, text, buttons))
        except Exception as exc:
            log("notification failed", type(exc).__name__)
            return False
        if sent:
            self.on_sent(user_id, text)
        return sent

    def notify(self, user_id, text, buttons=None, *, urgent: bool = False) -> bool:
        """``True`` when it went out now; otherwise it waits in the queue."""
        if not user_id:
            return False
        if (urgent or not self._quiet_now(user_id)) and self._deliver(user_id, text, buttons):
            return True
        with self._lock:
            self._queue.append([user_id, text, buttons])
            del self._queue[:-MAX_QUEUED]
            self._save()
        return False

    def flush(self) -> int:
        with self._lock:
            waiting = list(self._queue)
        sent = 0
        for item in waiting:
            user_id, text, buttons = item
            if self._quiet_now(user_id) or not self._deliver(user_id, text, buttons):
                continue
            sent += 1
            with self._lock:
                if item in self._queue:
                    self._queue.remove(item)
                self._save()
        return sent
