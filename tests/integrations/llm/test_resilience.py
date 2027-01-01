import errno
import ssl
import unittest
from types import SimpleNamespace
from unittest import mock

from matrix_alice.integrations.llm.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    HttpStatusError,
    RetryPolicy,
    circuit_breaker_from_settings,
    error_status,
    is_transient_error,
    retry_call,
    retry_policy_from_settings,
)


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class CircuitBreakerTests(unittest.TestCase):
    def test_opens_after_threshold_and_half_open_probe(self):
        clock = FakeClock()
        breaker = CircuitBreaker(
            failure_threshold=2,
            recovery_timeout=10,
            clock=clock,
            name="test",
        )
        self.assertEqual(breaker.state, "closed")
        self.assertTrue(breaker.allow())
        breaker.record_failure("one")
        self.assertEqual(breaker.state, "closed")
        self.assertEqual(breaker.snapshot()["failures"], 1)
        self.assertTrue(breaker.allow())
        breaker.record_failure("two")
        self.assertEqual(breaker.state, "open")
        self.assertFalse(breaker.allow())
        snap = breaker.snapshot()
        self.assertEqual(snap["state"], "open")
        self.assertEqual(snap["failures"], 2)
        self.assertEqual(snap["failure_threshold"], 2)
        self.assertEqual(snap["recovery_timeout_seconds"], 10)
        self.assertAlmostEqual(snap["recovery_remaining_seconds"], 10)
        self.assertEqual(snap["total_failures"], 2)
        self.assertEqual(snap["last_error"], "two")

        clock.advance(10)
        self.assertEqual(breaker.state, "half_open")
        self.assertEqual(breaker.snapshot()["recovery_remaining_seconds"], 0)
        self.assertTrue(breaker.allow())
        # Only one half-open probe may run at a time.
        self.assertFalse(breaker.allow())
        self.assertTrue(breaker.snapshot()["half_open_probe_in_flight"])
        breaker.record_success()
        self.assertEqual(breaker.state, "closed")
        snap = breaker.snapshot()
        self.assertEqual(snap["failures"], 0)
        self.assertEqual(snap["total_successes"], 1)
        self.assertFalse(snap["half_open_probe_in_flight"])
        self.assertTrue(breaker.allow())

    def test_failed_half_open_probe_reopens_and_reset_closes(self):
        clock = FakeClock()
        breaker = CircuitBreaker(
            failure_threshold=1, recovery_timeout=5, clock=clock
        )
        self.assertTrue(breaker.allow())
        breaker.record_failure()
        self.assertEqual(breaker.state, "open")
        clock.advance(5)
        self.assertEqual(breaker.state, "half_open")
        self.assertTrue(breaker.allow())
        breaker.record_failure("probe failed")
        self.assertEqual(breaker.state, "open")
        self.assertEqual(breaker.snapshot()["recovery_remaining_seconds"], 5)
        self.assertFalse(breaker.allow())
        breaker.reset()
        self.assertEqual(breaker.state, "closed")
        self.assertTrue(breaker.allow())

    def test_validation_and_settings_factory(self):
        with self.assertRaises(ValueError):
            CircuitBreaker(failure_threshold=0)
        with self.assertRaises(ValueError):
            CircuitBreaker(recovery_timeout=-1)
        settings = SimpleNamespace(
            llm_circuit_failure_threshold=3,
            llm_circuit_recovery_seconds=12.5,
        )
        breaker = circuit_breaker_from_settings(settings, name="svc")
        self.assertEqual(breaker.failure_threshold, 3)
        self.assertEqual(breaker.recovery_timeout, 12.5)
        self.assertEqual(breaker.name, "svc")
        overridden = circuit_breaker_from_settings(
            settings, failure_threshold=7, recovery_timeout=1
        )
        self.assertEqual(overridden.failure_threshold, 7)
        self.assertEqual(overridden.recovery_timeout, 1)


class RetryPolicyTests(unittest.TestCase):
    def test_deterministic_exponential_backoff_and_cap(self):
        policy = RetryPolicy(
            max_attempts=5,
            base_delay=0.5,
            max_delay=3.0,
            jitter=0.0,
        )
        self.assertEqual(
            [policy.delay_for(i) for i in (1, 2, 3, 4)],
            [0.5, 1.0, 2.0, 3.0],
        )
        self.assertEqual(policy.snapshot()["jitter"], 0.0)

    def test_optional_jitter_is_applied(self):
        policy = RetryPolicy(
            max_attempts=2,
            base_delay=1.0,
            max_delay=5.0,
            jitter=0.2,
        )
        with mock.patch(
            "matrix_alice.integrations.llm.resilience.random.uniform",
            return_value=0.1,
        ) as uniform:
            self.assertAlmostEqual(policy.delay_for(1), 1.1)
        uniform.assert_called_once_with(0.0, 0.2)

    def test_retry_call_retries_transient_and_injects_sleep(self):
        calls = []
        sleeps = []
        errors = [
            TimeoutError("timed out"),
            ConnectionError("reset"),
            HttpStatusError("busy", status=503),
        ]

        def func():
            calls.append(1)
            if errors:
                raise errors.pop(0)
            return "ok"

        retries = []
        result = retry_call(
            func,
            policy=RetryPolicy(
                max_attempts=4, base_delay=0.5, max_delay=10.0
            ),
            sleep=sleeps.append,
            on_retry=lambda exc, attempt, delay: retries.append(
                (type(exc).__name__, attempt, delay)
            ),
        )
        self.assertEqual(result, "ok")
        self.assertEqual(len(calls), 4)
        self.assertEqual(sleeps, [0.5, 1.0, 2.0])
        self.assertEqual(
            retries,
            [
                ("TimeoutError", 1, 0.5),
                ("ConnectionError", 2, 1.0),
                ("HttpStatusError", 3, 2.0),
            ],
        )

    def test_retry_call_is_bounded_and_preserves_last_error(self):
        calls = []
        sleeps = []

        def func():
            calls.append(1)
            raise HttpStatusError("provider down", status=502)

        with self.assertRaises(HttpStatusError) as ctx:
            retry_call(
                func,
                policy=RetryPolicy(
                    max_attempts=3, base_delay=0.25, max_delay=1.0
                ),
                sleep=sleeps.append,
            )
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [0.25, 0.5])
        self.assertEqual(ctx.exception.status, 502)

    def test_non_transient_errors_are_not_retried(self):
        for exc in (
            HttpStatusError("bad request", status=400),
            HttpStatusError("unauthorized", status=401),
            HttpStatusError("not found", status=404),
            RuntimeError("model rejected"),
            ValueError("bad payload"),
        ):
            calls = []
            sleeps = []

            def func(error=exc):
                calls.append(1)
                raise error

            with self.assertRaises(type(exc)):
                retry_call(
                    func,
                    policy=RetryPolicy(max_attempts=3, base_delay=1),
                    sleep=sleeps.append,
                )
            self.assertEqual(len(calls), 1, exc)
            self.assertEqual(sleeps, [], exc)

    def test_transient_classification(self):
        for exc in (
            TimeoutError("timeout"),
            ConnectionResetError("reset"),
            OSError(errno.ETIMEDOUT, "timeout"),
            HttpStatusError("rate limited", status=429),
            HttpStatusError("server error", status=500),
            HttpStatusError("unavailable", status=599),
            RuntimeError("OpenCode Go HTTP 503: down"),
            RuntimeError("OpenCode POST /api/session -> 502: bad"),
        ):
            self.assertTrue(is_transient_error(exc), exc)
        for exc in (
            CircuitOpenError("open"),
            HttpStatusError("bad", status=408),
            HttpStatusError("bad", status=422),
            RuntimeError("OpenCode Go HTTP 400: bad"),
            ssl.SSLCertVerificationError("cert"),
            OSError(errno.EACCES, "denied"),
            "not an exception",
        ):
            self.assertFalse(is_transient_error(exc), exc)

    def test_error_status_extraction(self):
        self.assertEqual(error_status(HttpStatusError("x", 418)), 418)
        self.assertEqual(error_status(RuntimeError("HTTP 429 slow down")), 429)
        self.assertEqual(error_status(RuntimeError("-> 504 timeout")), 504)
        self.assertIsNone(error_status(RuntimeError("plain failure")))

    def test_validation_and_settings_factory(self):
        with self.assertRaises(ValueError):
            RetryPolicy(max_attempts=0)
        with self.assertRaises(ValueError):
            RetryPolicy(base_delay=-1)
        with self.assertRaises(ValueError):
            RetryPolicy(jitter=-1)
        settings = SimpleNamespace(
            llm_retry_attempts=4,
            llm_retry_backoff_seconds=0.75,
            llm_retry_max_backoff_seconds=4,
            llm_retry_jitter=0.1,
        )
        policy = retry_policy_from_settings(settings)
        self.assertEqual(policy.max_attempts, 4)
        self.assertEqual(policy.base_delay, 0.75)
        self.assertEqual(policy.max_delay, 4)
        self.assertEqual(policy.jitter, 0.1)
        override = retry_policy_from_settings(
            settings, max_attempts=2, base_delay=0.1
        )
        self.assertEqual(override.max_attempts, 2)
        self.assertEqual(override.base_delay, 0.1)


if __name__ == "__main__":
    unittest.main()
