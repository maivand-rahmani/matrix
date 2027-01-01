"""One quiet loop: handle events, move goals, run what is due, then sleep.

No model is called by the loop itself. It sleeps until the next goal is due or
something is published, and looks at the database now and then for changes made
from the command line.
"""

from __future__ import annotations

import threading
import time

from ...observability import log

MAX_SLEEP_SEC = 30.0
MIN_SLEEP_SEC = 1.0


class Runtime:
    def __init__(self, bus, engine, notifier=None, *, periodic=(), clock=time.time):
        self.bus = bus
        self.engine = engine
        self.notifier = notifier
        self.periodic = [[name, every, work, 0.0] for name, every, work in periodic]
        self.clock = clock
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        bus.on_publish = self.wake
        engine.goals.wake = self.wake

    def wake(self) -> None:
        self._wake.set()

    def tick(self) -> None:
        """Everything that is due right now. Safe to call from a test."""
        now = self.clock()
        for job in self.periodic:
            name, every, work, last = job
            if now - last >= every:
                job[3] = now
                self._safely(name, work)
        self._safely("events", self.bus.dispatch)
        self._safely("goals", self.engine.run_due)
        # Goals may have published; handle that before sleeping.
        self._safely("events", self.bus.dispatch)
        if self.notifier is not None:
            self._safely("notifications", self.notifier.flush)

    @staticmethod
    def _safely(name, work) -> None:
        try:
            work()
        except Exception as exc:  # the loop must survive anything
            log("runtime", name, "failed", type(exc).__name__, str(exc)[:200])

    def sleep_seconds(self) -> float:
        now = self.clock()
        times = [last + every for _name, every, _work, last in self.periodic]
        goal = self.engine.next_wake()
        event = self.bus.store.next_due_at()
        times += [t for t in (goal, event) if t is not None]
        wait = min(times) - now if times else MAX_SLEEP_SEC
        return max(MIN_SLEEP_SEC, min(MAX_SLEEP_SEC, wait))

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="matrix-runtime", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            self.tick()
            self._wake.wait(self.sleep_seconds())
