"""Deliver each event to its handlers, at least once, never twice after success."""

from __future__ import annotations

import time

from ...core.events import Event, matches
from ...observability import log

MAX_ATTEMPTS = 6
FIRST_RETRY_SEC = 15.0


class EventBus:
    def __init__(self, store, *, clock=time.time):
        self.store = store
        self.clock = clock
        self.on_publish = lambda: None
        self._handlers: list = []  # (name, patterns, handle, batch)

    def subscribe(self, name: str, patterns, handle, *, batch: bool = False) -> None:
        """``handle(event)``, or ``handle(events)`` for a batch handler."""
        self._handlers.append((name, tuple(patterns), handle, batch))

    def publish(self, type, subject="", payload=None, *, key="", source="", user_id="", untrusted=False) -> int:
        event = Event(
            type=type, subject=" ".join(str(subject).split()), payload=dict(payload or {}),
            key=key, source=source, user_id=user_id, untrusted=untrusted, created_at=self.clock(),
        )
        number = self.store.add(event)
        if number:
            self.on_publish()
        return number

    def dispatch(self, limit: int = 100) -> int:
        events = self.store.due(self.clock(), limit)
        if not events:
            return 0
        done = {event.id: self.store.handled(event.id) for event in events}
        errors: dict[int, str] = {}
        for name, patterns, handle, batch in self._handlers:
            wanted = [
                event for event in events
                if name not in done[event.id] and any(p == "*" or matches(event, p) for p in patterns)
            ]
            groups = [wanted] if batch else [[event] for event in wanted]
            for group in filter(None, groups):
                try:
                    handle(group if batch else group[0])
                except Exception as exc:
                    log("event handler failed", name, type(exc).__name__, str(exc)[:200])
                    for event in group:
                        errors[event.id] = f"{name}: {type(exc).__name__}"
                    continue
                for event in group:
                    self.store.mark(event.id, name)
        for event in events:
            error = errors.get(event.id)
            if error is None:
                self.store.finish(event.id)
            elif event.attempts + 1 >= MAX_ATTEMPTS:
                self.store.finish(event.id, "dead", error)
            else:
                self.store.retry(event.id, self.clock() + FIRST_RETRY_SEC * 2**event.attempts, error)
        return len(events)
