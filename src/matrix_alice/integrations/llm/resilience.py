"""Reusable resilience primitives for LLM HTTP clients.

The module is pure-ish: it performs no I/O itself.  Time and sleep are
injectable so retry/breaker behaviour can be tested deterministically.
"""

from __future__ import annotations

import errno
import http.client
import random
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass

DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF_SECONDS = 0.5
DEFAULT_RETRY_MAX_BACKOFF_SECONDS = 2.0
DEFAULT_RETRY_JITTER = 0.0
DEFAULT_CIRCUIT_FAILURE_THRESHOLD = 5
DEFAULT_CIRCUIT_RECOVERY_SECONDS = 30.0

STATE_CLOSED = "closed"
STATE_OPEN = "open"
STATE_HALF_OPEN = "half_open"

_STATUS_IN_MESSAGE = re.compile(r"(?:HTTP\s*|->\s*)(\d{3})\b")

_TRANSIENT_ERRNOS = {
    errno.ECONNABORTED,
    errno.ECONNREFUSED,
    errno.ECONNRESET,
    errno.ETIMEDOUT,
    errno.EPIPE,
    errno.EHOSTUNREACH,
    errno.ENETUNREACH,
    errno.ENETDOWN,
    errno.EHOSTDOWN,
}

_TRANSIENT_EXCEPTIONS = (
    TimeoutError,
    socket.timeout,
    ConnectionError,
    ConnectionResetError,
    ConnectionRefusedError,
    ConnectionAbortedError,
    BrokenPipeError,
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    http.client.IncompleteRead,
    socket.gaierror,
)


class HttpStatusError(RuntimeError):
    """HTTP error carrying the response status for retry classification."""

    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status = status
        self.status_code = status
        try:
            self.retry_after = max(0.0, float(retry_after))
        except (TypeError, ValueError):
            self.retry_after = None


class CircuitOpenError(RuntimeError):
    """Raised when a circuit breaker rejects a call."""

    def __init__(self, message="circuit breaker is open", provider=""):
        super().__init__(message)
        self.provider = provider


def error_status(exc) -> int | None:
    """Best-effort HTTP status extraction from an exception."""
    for attr in ("status", "status_code"):
        value = getattr(exc, attr, None)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                pass
    match = _STATUS_IN_MESSAGE.search(str(exc or ""))
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def is_transient_error(exc) -> bool:
    """Return True only for failures that are safe/useful to retry.

    Retries are limited to timeouts, connection failures and HTTP 429/5xx.
    Other 4xx responses (400/401/403/404/...) are never retried.  Generic
    unknown runtime errors are treated as non-transient unless their message
    carries an explicit transient HTTP status.
    """
    if isinstance(exc, CircuitOpenError):
        return False
    status = error_status(exc)
    if status is not None:
        return status == 429 or 500 <= status <= 599
    if isinstance(exc, ssl.SSLError):
        return False
    if isinstance(exc, _TRANSIENT_EXCEPTIONS):
        return True
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in _TRANSIENT_ERRNOS
    return False


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded exponential backoff policy.

    ``jitter`` defaults to 0 so tests and production defaults are
    deterministic.  When set, it adds a random fraction ``[0, delay * jitter]``.
    """

    max_attempts: int = DEFAULT_RETRY_ATTEMPTS
    base_delay: float = DEFAULT_RETRY_BACKOFF_SECONDS
    max_delay: float | None = DEFAULT_RETRY_MAX_BACKOFF_SECONDS
    jitter: float = DEFAULT_RETRY_JITTER
    multiplier: float = 2.0

    def __post_init__(self):
        if int(self.max_attempts) < 1:
            raise ValueError("max_attempts must be >= 1")
        if float(self.base_delay) < 0:
            raise ValueError("base_delay must be >= 0")
        if self.max_delay is not None and float(self.max_delay) < 0:
            raise ValueError("max_delay must be >= 0")
        if float(self.jitter) < 0:
            raise ValueError("jitter must be >= 0")
        if float(self.multiplier) < 1:
            raise ValueError("multiplier must be >= 1")

    def delay_for(self, failed_attempt: int) -> float:
        """Delay before the next attempt after a 1-based failed attempt."""
        attempt = max(1, int(failed_attempt))
        delay = max(0.0, float(self.base_delay)) * (
            float(self.multiplier) ** (attempt - 1)
        )
        if self.max_delay is not None:
            delay = min(delay, max(0.0, float(self.max_delay)))
        if self.jitter > 0 and delay > 0:
            delay += random.uniform(0.0, delay * float(self.jitter))
        return max(0.0, delay)

    def snapshot(self) -> dict:
        return {
            "max_attempts": int(self.max_attempts),
            "base_delay": float(self.base_delay),
            "max_delay": None if self.max_delay is None else float(self.max_delay),
            "jitter": float(self.jitter),
            "multiplier": float(self.multiplier),
        }


def retry_call(
    func,
    policy: RetryPolicy | None = None,
    sleep=None,
    retry_if=None,
    on_retry=None,
):
    """Call ``func`` retrying only classified transient failures."""
    policy = policy or RetryPolicy()
    sleep = sleep or time.sleep
    retry_if = retry_if or is_transient_error
    attempts = max(1, int(policy.max_attempts))
    for attempt in range(1, attempts + 1):
        try:
            return func()
        except Exception as exc:
            if attempt >= attempts or not retry_if(exc):
                raise
            delay = policy.delay_for(attempt)
            if on_retry is not None:
                on_retry(exc, attempt, delay)
            if delay > 0:
                sleep(delay)
    raise RuntimeError("retry loop exhausted")  # pragma: no cover


def retry_policy_from_settings(
    settings=None,
    max_attempts=None,
    base_delay=None,
    max_delay=None,
    jitter=None,
) -> RetryPolicy:
    """Build a policy from explicit args or ``llm_*`` settings attributes."""

    def pick(explicit, attr, default):
        if explicit is not None:
            return explicit
        if settings is not None:
            value = getattr(settings, attr, None)
            if value is not None:
                return value
        return default

    return RetryPolicy(
        max_attempts=int(
            pick(max_attempts, "llm_retry_attempts", DEFAULT_RETRY_ATTEMPTS)
        ),
        base_delay=float(
            pick(
                base_delay,
                "llm_retry_backoff_seconds",
                DEFAULT_RETRY_BACKOFF_SECONDS,
            )
        ),
        max_delay=float(
            pick(
                max_delay,
                "llm_retry_max_backoff_seconds",
                DEFAULT_RETRY_MAX_BACKOFF_SECONDS,
            )
        ),
        jitter=float(pick(jitter, "llm_retry_jitter", DEFAULT_RETRY_JITTER)),
    )


class CircuitBreaker:
    """Thread-safe failure threshold circuit breaker with half-open probe."""

    def __init__(
        self,
        failure_threshold=DEFAULT_CIRCUIT_FAILURE_THRESHOLD,
        recovery_timeout=DEFAULT_CIRCUIT_RECOVERY_SECONDS,
        clock=None,
        name="",
    ):
        threshold = int(failure_threshold)
        if threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        recovery = float(recovery_timeout)
        if recovery < 0:
            raise ValueError("recovery_timeout must be >= 0")
        self.failure_threshold = threshold
        self.recovery_timeout = recovery
        self.name = name or "provider"
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._state = STATE_CLOSED
        self._failures = 0
        self._opened_at = None
        self._probe_in_flight = False
        self._total_failures = 0
        self._total_successes = 0
        self._last_failure_at = None
        self._last_success_at = None
        self._last_error = ""

    def _refresh_locked(self) -> None:
        if self._state == STATE_OPEN and self._opened_at is not None:
            elapsed = self._clock() - self._opened_at
            if elapsed >= self.recovery_timeout:
                self._state = STATE_HALF_OPEN
                self._probe_in_flight = False

    @property
    def state(self) -> str:
        with self._lock:
            self._refresh_locked()
            return self._state

    def allow(self) -> bool:
        """Return True when a call may proceed; permits one half-open probe."""
        with self._lock:
            self._refresh_locked()
            if self._state == STATE_CLOSED:
                return True
            if self._state == STATE_OPEN:
                return False
            if self._probe_in_flight:
                return False
            self._probe_in_flight = True
            return True

    def record_success(self) -> None:
        with self._lock:
            now = self._clock()
            self._state = STATE_CLOSED
            self._failures = 0
            self._opened_at = None
            self._probe_in_flight = False
            self._total_successes += 1
            self._last_success_at = now

    def record_failure(self, error=None) -> None:
        with self._lock:
            self._refresh_locked()
            now = self._clock()
            self._failures += 1
            self._total_failures += 1
            self._last_failure_at = now
            if error is not None:
                self._last_error = str(error)[:200]
            if self._state == STATE_HALF_OPEN:
                self._state = STATE_OPEN
                self._opened_at = now
                self._probe_in_flight = False
            elif self._state == STATE_CLOSED:
                if self._failures >= self.failure_threshold:
                    self._state = STATE_OPEN
                    self._opened_at = now
                    self._probe_in_flight = False

    def reset(self) -> None:
        with self._lock:
            self._state = STATE_CLOSED
            self._failures = 0
            self._opened_at = None
            self._probe_in_flight = False

    def snapshot(self) -> dict:
        with self._lock:
            self._refresh_locked()
            now = self._clock()
            remaining = 0.0
            if self._state == STATE_OPEN and self._opened_at is not None:
                remaining = max(
                    0.0, self.recovery_timeout - (now - self._opened_at)
                )
            return {
                "name": self.name,
                "state": self._state,
                "failures": self._failures,
                "failure_threshold": self.failure_threshold,
                "recovery_timeout_seconds": self.recovery_timeout,
                "recovery_remaining_seconds": remaining,
                "half_open_probe_in_flight": bool(self._probe_in_flight),
                "total_failures": self._total_failures,
                "total_successes": self._total_successes,
                "last_error": self._last_error,
                "last_failure_at": self._last_failure_at,
                "last_success_at": self._last_success_at,
            }


def circuit_breaker_from_settings(
    settings=None,
    failure_threshold=None,
    recovery_timeout=None,
    clock=None,
    name="",
) -> CircuitBreaker:
    """Build a breaker from explicit args or ``llm_circuit_*`` settings."""

    def pick(explicit, attr, default):
        if explicit is not None:
            return explicit
        if settings is not None:
            value = getattr(settings, attr, None)
            if value is not None:
                return value
        return default

    return CircuitBreaker(
        failure_threshold=int(
            pick(
                failure_threshold,
                "llm_circuit_failure_threshold",
                DEFAULT_CIRCUIT_FAILURE_THRESHOLD,
            )
        ),
        recovery_timeout=float(
            pick(
                recovery_timeout,
                "llm_circuit_recovery_seconds",
                DEFAULT_CIRCUIT_RECOVERY_SECONDS,
            )
        ),
        clock=clock,
        name=name,
    )


__all__ = [
    "CircuitBreaker",
    "CircuitOpenError",
    "DEFAULT_CIRCUIT_FAILURE_THRESHOLD",
    "DEFAULT_CIRCUIT_RECOVERY_SECONDS",
    "DEFAULT_RETRY_ATTEMPTS",
    "DEFAULT_RETRY_BACKOFF_SECONDS",
    "HttpStatusError",
    "RetryPolicy",
    "STATE_CLOSED",
    "STATE_HALF_OPEN",
    "STATE_OPEN",
    "circuit_breaker_from_settings",
    "error_status",
    "is_transient_error",
    "retry_call",
    "retry_policy_from_settings",
]
