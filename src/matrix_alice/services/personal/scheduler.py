"""Background scheduler that fires due reminders via an injected executor."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from ...core.planning import DEFAULT_TZ, next_occurrence
from ...observability import log

_RECURRING_KINDS = ("daily", "weekly", "weekdays")
_RETRY_RESULT_STATES = {
    "busy",
    "failed",
    "error",
    "retry",
    "blocked",
    "busy_new_command",
    "занят",
    "ошибка",
}


class ReminderExecutionError(Exception):
    """Base error raised by a reminder executor."""


class RetryableReminderError(ReminderExecutionError):
    """Signal that a reminder execution should be retried with backoff."""


class ReminderBusyError(RetryableReminderError):
    """Signal that the assistant was busy and the reminder can be retried."""


class BoundedExecutor:
    """Small bounded task pool used for asynchronous reminder dispatch.

    Thread count is capped by ``max_workers`` and the number of outstanding
    tasks (queued + running) is capped by the same value, so repeated ticks
    cannot grow an unbounded queue/thread set.
    """

    def __init__(self, max_workers: int = 4, thread_name_prefix: str = ""):
        self.max_workers = max(1, int(max_workers or 1))
        self._pool = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix=thread_name_prefix or "matrix-alice-pool",
        )
        self._slots = threading.BoundedSemaphore(self.max_workers)
        self._lock = threading.Lock()
        self._pending = 0
        self._closed = False

    @property
    def pending(self) -> int:
        with self._lock:
            return self._pending

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def submit(self, fn, *args, **kwargs):
        with self._lock:
            if self._closed:
                return None
        if not self._slots.acquire(blocking=False):
            return None
        with self._lock:
            if self._closed:
                closed = True
            else:
                closed = False
                self._pending += 1
        if closed:
            self._slots.release()
            return None
        try:
            future = self._pool.submit(fn, *args, **kwargs)
        except RuntimeError:
            with self._lock:
                self._pending = max(0, self._pending - 1)
            self._slots.release()
            return None

        def _on_done(_future):
            with self._lock:
                self._pending = max(0, self._pending - 1)
            self._slots.release()

        future.add_done_callback(_on_done)
        return future

    def shutdown(self, wait: bool = False, cancel_futures: bool = False):
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)
        except TypeError:
            self._pool.shutdown(wait=wait)


def _normalize_tz(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value.strip()
    key = getattr(value, "key", None)
    if isinstance(key, str) and key.strip():
        return key.strip()
    name = getattr(value, "zone", None) or getattr(value, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    return str(value).strip()


def _extract_pref_timezone(prefs) -> str:
    if prefs is None:
        return ""
    if isinstance(prefs, dict):
        for key in ("timezone", "tz", "timezone_name"):
            value = _normalize_tz(prefs.get(key))
            if value:
                return value
        return ""
    for attr in ("timezone", "tz", "timezone_name"):
        value = _normalize_tz(getattr(prefs, attr, None))
        if value:
            return value
    return ""


def _call_timezone_source(source, user_id) -> str:
    if source is None:
        return ""
    if callable(source):
        try:
            value = _normalize_tz(source(user_id))
        except Exception:
            value = ""
        if value:
            return value
    for method_name in (
        "timezone_for",
        "resolve_timezone",
        "get_timezone",
        "timezone",
        "tz_for",
    ):
        method = getattr(source, method_name, None)
        if not callable(method):
            continue
        try:
            value = _normalize_tz(method(user_id))
        except Exception:
            continue
        if value:
            return value
    getter = getattr(source, "get", None)
    if callable(getter):
        try:
            prefs = getter(user_id)
        except Exception:
            prefs = None
        value = _extract_pref_timezone(prefs)
        if value:
            return value
    return ""


def classify_executor_result(result) -> tuple[bool, str]:
    """Return ``(should_retry, error_text)`` for an executor return value."""
    if result is None or result is True:
        return False, ""
    if result is False:
        return False, ""
    if isinstance(result, str):
        low = result.strip().lower()
        if low in _RETRY_RESULT_STATES or low.startswith("busy"):
            return True, result.strip()
        return False, ""
    if isinstance(result, dict):
        status = str(
            result.get("status") or result.get("state") or ""
        ).strip().lower()
        retry_flag = bool(
            result.get("retry")
            or result.get("retryable")
            or result.get("busy")
        )
        should_retry = (
            retry_flag
            or status in _RETRY_RESULT_STATES
            or status.startswith("busy")
        )
        error = (
            result.get("error")
            or result.get("reason")
            or result.get("message")
            or result.get("detail")
            or ""
        )
        if should_retry and not error:
            error = status or "retry requested"
        return should_retry, str(error or "").strip()
    status = getattr(result, "status", None)
    status_low = (
        str(status).strip().lower() if isinstance(status, str) else ""
    )
    retry_flag = bool(
        getattr(result, "retry", False)
        or getattr(result, "retryable", False)
        or getattr(result, "busy", False)
    )
    should_retry = (
        retry_flag
        or status_low in _RETRY_RESULT_STATES
        or status_low.startswith("busy")
    )
    error = (
        getattr(result, "error", None)
        or getattr(result, "reason", None)
        or getattr(result, "message", None)
        or ""
    )
    if should_retry and not error:
        error = status_low or "retry requested"
    return should_retry, str(error or "").strip()


class SchedulerService:
    """Polls due reminders, executes them and reschedules recurring ones."""

    def __init__(
        self,
        store,
        settings,
        executor,
        now_fn=None,
        timezone_resolver=None,
        preferences=None,
        *,
        max_workers: int | None = None,
        async_dispatch: bool | None = None,
    ):
        self.store = store
        self.settings = settings
        self.executor = executor
        self._now_fn = now_fn or time.time
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self.timezone_resolver = timezone_resolver
        self.preferences = preferences
        self._retry_state: dict = {}
        self._in_flight: set = set()

        if max_workers is None:
            max_workers = getattr(self.settings, "scheduler_max_workers", 4)
        try:
            self.max_workers = max(1, int(max_workers))
        except (TypeError, ValueError):
            self.max_workers = 4
        if async_dispatch is None:
            async_dispatch = bool(
                getattr(self.settings, "scheduler_async_dispatch", False)
            )
        self.async_dispatch = bool(async_dispatch)
        self._bounded: BoundedExecutor | None = None

    def _now(self) -> float:
        return float(self._now_fn())

    @property
    def tz_name(self) -> str:
        return getattr(self.settings, "user_timezone", DEFAULT_TZ) or DEFAULT_TZ

    def resolve_timezone(self, user_id) -> str:
        value = _call_timezone_source(self.timezone_resolver, user_id)
        if not value:
            value = _call_timezone_source(self.preferences, user_id)
        return value or self.tz_name

    def _ensure_bounded(self) -> BoundedExecutor:
        with self._lock:
            if self._bounded is None or self._bounded.closed:
                self._bounded = BoundedExecutor(
                    self.max_workers,
                    thread_name_prefix="matrix-alice-scheduler",
                )
            return self._bounded

    @property
    def bounded_executor(self) -> BoundedExecutor:
        return self._ensure_bounded()

    @property
    def running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    # -- retry policy ---------------------------------------------------

    def _retry_max_attempts(self) -> int:
        raw = getattr(self.settings, "scheduler_retry_attempts", 3)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 3
        return max(1, value)

    def _retry_base_backoff(self) -> float:
        raw = getattr(self.settings, "scheduler_retry_backoff_seconds", 60.0)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 60.0
        return max(0.0, value)

    def _retry_max_backoff(self) -> float:
        raw = getattr(
            self.settings, "scheduler_retry_max_backoff_seconds", 3600.0
        )
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 3600.0
        return max(0.0, value)

    def _backoff_delay(self, failure_number: int) -> float:
        base = self._retry_base_backoff()
        cap = self._retry_max_backoff()
        delay = base * (2 ** max(0, int(failure_number) - 1))
        if cap > 0:
            delay = min(delay, cap)
        return max(0.0, delay)

    def retry_state(self, reminder_id) -> dict | None:
        with self._lock:
            info = self._retry_state.get(reminder_id)
            return dict(info) if info is not None else None

    # -- one polling step ------------------------------------------------

    def tick(self, now_ts=None) -> list[dict]:
        now = self._now() if now_ts is None else float(now_ts)
        if self.async_dispatch:
            return self._tick_async(now)
        processed: list[dict] = []
        with self._lock:
            due = self.store.due_reminders(now)
            for reminder in due:
                try:
                    self._process_reminder(reminder, now)
                except Exception as exc:  # pragma: no cover - defensive
                    log(
                        "scheduler reminder processing failed",
                        reminder.get("id"),
                        exc,
                    )
                processed.append(reminder)
        return processed

    def _tick_async(self, now: float) -> list[dict]:
        submitted: list[dict] = []
        with self._lock:
            bounded = self._ensure_bounded()
            due = self.store.due_reminders(now)
            for reminder in due:
                rid = reminder.get("id")
                if rid is not None and rid in self._in_flight:
                    continue
                if rid is not None:
                    self._in_flight.add(rid)
                future = bounded.submit(
                    self._run_async_reminder, reminder, now
                )
                if future is None:
                    if rid is not None:
                        self._in_flight.discard(rid)
                    continue
                submitted.append(reminder)
        return submitted

    def _run_async_reminder(self, reminder, now):
        rid = reminder.get("id")
        try:
            self._process_reminder(reminder, now)
        except Exception as exc:
            log("scheduler reminder processing failed", rid, exc)
        finally:
            if rid is not None:
                with self._lock:
                    self._in_flight.discard(rid)

    def _process_reminder(self, reminder: dict, now: float) -> None:
        reminder_id = reminder.get("id")
        user_id = reminder.get("user_id")
        tz_name = self.resolve_timezone(user_id)
        action_kind = str(reminder.get("action_kind") or "notify")
        with self._lock:
            state = self._retry_state.get(reminder_id) or {}
            if state.get("exhausted"):
                attempt = 1
            else:
                attempt = int(state.get("failures") or 0) + 1

        view = dict(reminder)
        view["timezone"] = tz_name
        view["tz_name"] = tz_name
        view["user_timezone"] = tz_name
        view["attempt"] = attempt
        view["retry_attempt"] = attempt
        view["retry_failures"] = max(0, attempt - 1)

        retryable = False
        error_text = ""
        try:
            result = self.executor(view)
        except Exception as exc:  # executor must never kill the loop
            error_text = str(exc) or exc.__class__.__name__
            if isinstance(exc, RetryableReminderError):
                retryable = True
            elif action_kind == "agent":
                retryable = True
            log("scheduler executor failed", reminder_id, exc)
        else:
            retryable, error_text = classify_executor_result(result)
            if retryable:
                log(
                    "scheduler executor reported retryable failure",
                    reminder_id,
                    error_text,
                )

        with self._lock:
            self._apply_outcome(
                reminder,
                now,
                tz_name,
                retryable=retryable,
                error_text=error_text,
                attempt=attempt,
            )

    def _apply_outcome(
        self,
        reminder: dict,
        now: float,
        tz_name: str,
        *,
        retryable: bool,
        error_text: str,
        attempt: int,
    ) -> None:
        reminder_id = reminder.get("id")
        kind = str(reminder.get("kind") or "once")
        if retryable:
            failures = max(1, int(attempt))
            max_attempts = self._retry_max_attempts()
            if failures < max_attempts:
                delay = self._backoff_delay(failures)
                retry_at = now + delay
                self._retry_state[reminder_id] = {
                    "attempt": failures,
                    "attempts": failures,
                    "failures": failures,
                    "max_attempts": max_attempts,
                    "next_retry_at": retry_at,
                    "backoff_seconds": delay,
                    "last_error": error_text,
                    "last_attempt_at": now,
                    "exhausted": False,
                }
                try:
                    self.store.set_reminder_next(
                        reminder_id,
                        retry_at,
                        last_run_at=now,
                        enabled=True,
                    )
                except Exception as exc:
                    log(
                        "scheduler retry reschedule failed",
                        reminder_id,
                        exc,
                    )
                return
            self._retry_state[reminder_id] = {
                "attempt": failures,
                "attempts": failures,
                "failures": failures,
                "max_attempts": max_attempts,
                "next_retry_at": None,
                "backoff_seconds": 0.0,
                "last_error": error_text,
                "last_attempt_at": now,
                "exhausted": True,
            }
            log(
                "scheduler reminder retries exhausted",
                reminder_id,
                error_text,
            )
        else:
            self._retry_state.pop(reminder_id, None)

        try:
            if kind in _RECURRING_KINDS:
                next_ts = next_occurrence(reminder, now, tz_name)
                if next_ts <= now:
                    next_ts = now + 60.0
                self.store.set_reminder_next(
                    reminder_id,
                    next_ts,
                    last_run_at=now,
                    enabled=True,
                )
            else:
                self.store.set_reminder_next(
                    reminder_id,
                    reminder.get("next_run_at", now),
                    last_run_at=now,
                    enabled=False,
                )
        except Exception as exc:
            log("scheduler reschedule failed", reminder_id, exc)

    # -- background thread -----------------------------------------------

    def run_forever(self) -> None:
        poll = getattr(self.settings, "scheduler_poll", 5.0)
        try:
            poll = float(poll)
        except (TypeError, ValueError):
            poll = 5.0
        if poll <= 0:
            poll = 0.01
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                log("scheduler tick failed", exc)
            self._stop.wait(poll)

    def _run_loop(self) -> None:
        self.run_forever()

    def start(self) -> bool:
        if not getattr(self.settings, "scheduler_enabled", True):
            return False
        if self.running:
            return False
        self._stop.clear()
        with self._lock:
            self._in_flight.clear()
            self._ensure_bounded()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="matrix-alice-scheduler",
            daemon=True,
        )
        self._thread.start()
        return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=self._poll_timeout(timeout))
        self._thread = None
        with self._lock:
            bounded = self._bounded
            self._bounded = None
            self._in_flight.clear()
        if bounded is not None:
            bounded.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _poll_timeout(default: float) -> float:
        return max(0.1, float(default))
