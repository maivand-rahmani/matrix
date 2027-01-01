import json
import unittest
from types import SimpleNamespace

from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.llm.opencode import OpenCodeClient
from matrix_alice.integrations.llm.resilience import (
    CircuitOpenError,
    HttpStatusError,
)


class FakePool:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def json_response(payload, status=200):
    return HttpResponse(
        status=status,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode(),
    )


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_client(pool, **kwargs):
    kwargs.setdefault("default_timeout", 5)
    if "settings" not in kwargs:
        kwargs.setdefault("retry_attempts", 1)
    kwargs.setdefault("sleep", lambda _: None)
    return OpenCodeClient(
        "http://oc.test", "user", "pass", pool=pool, **kwargs
    )


class OpenCodeContextMethodsTests(unittest.TestCase):
    def test_context_usage_path_auth_and_parse(self):
        pool = FakePool(
            [
                json_response(
                    {
                        "data": {
                            "estimatedTotal": 1234,
                            "window": {"measured": 1000},
                        }
                    }
                )
            ]
        )
        client = make_client(pool)
        usage = client.context_usage("ses_1")
        self.assertEqual(
            usage, {"estimatedTotal": 1234, "window": {"measured": 1000}}
        )
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(
            url,
            "http://oc.test/api/experimental/session/ses_1/context/usage",
        )
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Basic dXNlcjpwYXNz"
        )
        self.assertIsNone(kwargs["body"])

    def test_context_usage_quotes_session_and_tolerates_unsupported(self):
        pool = FakePool(
            [
                json_response({"data": {"estimatedTotal": 5}}),
                json_response({"error": "not found"}, status=404),
                HttpResponse(200, {}, b"not-json"),
            ]
        )
        client = make_client(pool)
        self.assertEqual(
            client.context_usage("ses/1"), {"estimatedTotal": 5}
        )
        self.assertIn(
            "/api/experimental/session/ses%2F1/context/usage",
            pool.calls[0][1],
        )
        self.assertEqual(client.context_usage("sid-1"), {})
        self.assertEqual(client.context_usage("sid-1"), {})

    def test_compact_session_delivery_validation_and_unsupported(self):
        pool = FakePool(
            [
                json_response({"data": {"ok": True}}),
                HttpResponse(204, {}, b""),
                json_response({"error": "no endpoint"}, status=404),
                HttpResponse(200, {}, b"garbage"),
            ]
        )
        client = make_client(pool)
        result = client.compact_session("ses_1", delivery="queue")
        self.assertEqual(result, {"ok": True})
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "http://oc.test/api/session/ses_1/compact")
        self.assertEqual(
            json.loads(kwargs["body"].decode()), {"delivery": "queue"}
        )
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Basic dXNlcjpwYXNz"
        )
        self.assertEqual(client.compact_session("ses_1"), {})
        self.assertIsNone(client.compact_session("ses_1"))
        self.assertEqual(client.compact_session("ses_1"), {})
        calls_before = len(pool.calls)
        with self.assertRaises(ValueError):
            client.compact_session("ses_1", delivery="immediate")
        self.assertEqual(len(pool.calls), calls_before)

    def test_session_inbox_parsing_and_unsupported(self):
        pool = FakePool(
            [
                json_response(
                    {"data": [{"type": "compaction", "status": "queued"}]}
                ),
                json_response({"data": {"not": "a list"}}),
                json_response([{"type": "compaction"}]),
                json_response({"error": "gone"}, status=405),
                HttpResponse(200, {}, b"not-json"),
            ]
        )
        client = make_client(pool)
        self.assertEqual(
            client.session_inbox("ses_1"),
            [{"type": "compaction", "status": "queued"}],
        )
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(url, "http://oc.test/api/session/ses_1/inbox")
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Basic dXNlcjpwYXNz"
        )
        self.assertEqual(client.session_inbox("ses_1"), [])
        self.assertEqual(
            client.session_inbox("ses_1"), [{"type": "compaction"}]
        )
        self.assertEqual(client.session_inbox("ses_1"), [])
        self.assertEqual(client.session_inbox("ses_1"), [])


class OpenCodeResilienceTests(unittest.TestCase):
    def test_reads_retry_transient_failure_with_backoff(self):
        sleeps = []
        pool = FakePool(
            [
                HttpResponse(503, {}, b"down"),
                json_response({"data": [{"id": "m1"}]}),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=3,
            retry_backoff_seconds=0.25,
            sleep=sleeps.append,
        )
        messages = client.list_messages("ses_1")
        self.assertEqual(messages, [{"id": "m1"}])
        self.assertEqual(len(pool.calls), 2)
        self.assertEqual(sleeps, [0.25])

    def test_create_session_retries_transient_failure(self):
        sleeps = []
        pool = FakePool(
            [
                HttpResponse(503, {}, b"down"),
                json_response({"data": {"id": "sid-1"}}),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=2,
            retry_backoff_seconds=0.1,
            sleep=sleeps.append,
        )
        self.assertEqual(client.create_session("t", "/dir"), "sid-1")
        self.assertEqual(len(pool.calls), 2)
        self.assertEqual(sleeps, [0.1])

    def test_non_transient_get_is_not_retried(self):
        sleeps = []
        pool = FakePool([json_response({"error": "missing"}, status=404)])
        client = make_client(
            pool,
            retry_attempts=3,
            retry_backoff_seconds=1,
            sleep=sleeps.append,
        )
        with self.assertRaises(HttpStatusError) as ctx:
            client.list_sessions()
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(len(pool.calls), 1)
        self.assertEqual(sleeps, [])

    def test_prompt_is_not_retried_to_avoid_duplicate_turns(self):
        sleeps = []
        pool = FakePool(
            [
                HttpResponse(503, {}, b"down"),
                json_response({"data": {"ok": True}}),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=3,
            retry_backoff_seconds=1,
            sleep=sleeps.append,
        )
        with self.assertRaises(HttpStatusError):
            client.prompt("ses_1", "hello")
        self.assertEqual(len(pool.calls), 1)
        self.assertEqual(sleeps, [])

    def test_circuit_opens_blocks_calls_and_recovers_after_timeout(self):
        clock = FakeClock()
        pool = FakePool(
            [
                HttpResponse(503, {}, b"down"),
                HttpResponse(503, {}, b"down"),
                json_response({"data": []}),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=1,
            circuit_failure_threshold=2,
            circuit_recovery_seconds=30,
            clock=clock,
        )
        with self.assertRaises(HttpStatusError):
            client.list_projects()
        with self.assertRaises(HttpStatusError):
            client.list_projects()
        with self.assertRaises(CircuitOpenError):
            client.list_projects()
        self.assertEqual(len(pool.calls), 2)
        self.assertEqual(client.circuit_state, "open")
        state = client.provider_state()
        self.assertEqual(state["provider"], "opencode")
        self.assertEqual(state["state"], "open")
        self.assertFalse(state["healthy"])
        self.assertEqual(state["circuit"]["failures"], 2)
        self.assertEqual(state["retry"]["max_attempts"], 1)
        self.assertEqual(client.health(), state)

        clock.advance(30)
        self.assertEqual(client.circuit_state, "half_open")
        self.assertEqual(client.list_projects(), [])
        self.assertEqual(len(pool.calls), 3)
        self.assertEqual(client.circuit_state, "closed")
        self.assertTrue(client.provider_state()["healthy"])

    def test_settings_and_explicit_overrides(self):
        settings = SimpleNamespace(
            llm_retry_attempts=4,
            llm_retry_backoff_seconds=0.5,
            llm_circuit_failure_threshold=3,
            llm_circuit_recovery_seconds=12.0,
        )
        client = make_client(FakePool([]), settings=settings)
        self.assertEqual(client.retry_attempts, 4)
        self.assertEqual(client.retry_backoff_seconds, 0.5)
        self.assertEqual(client.circuit_failure_threshold, 3)
        self.assertEqual(client.circuit_recovery_seconds, 12.0)
        overridden = make_client(
            FakePool([]),
            settings=settings,
            retry_attempts=2,
            retry_backoff_seconds=0.1,
            circuit_failure_threshold=1,
            circuit_recovery_seconds=2,
        )
        self.assertEqual(overridden.retry_attempts, 2)
        self.assertEqual(overridden.retry_backoff_seconds, 0.1)
        self.assertEqual(overridden.circuit_failure_threshold, 1)
        self.assertEqual(overridden.circuit_recovery_seconds, 2)


if __name__ == "__main__":
    unittest.main()
