import json
import unittest
from types import SimpleNamespace

from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.llm.opencode_go import OpenCodeGoClient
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


def ok_response(text):
    return json_response(
        {"choices": [{"message": {"content": text}}]}
    )


class FakeClock:
    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_client(pool, **kwargs):
    kwargs.setdefault("sleep", lambda _: None)
    kwargs.setdefault("retry_attempts", 1)
    return OpenCodeGoClient(
        "https://go.test",
        "key",
        "primary-model",
        pool=pool,
        **kwargs,
    )


class OpenCodeGoResilienceTests(unittest.TestCase):
    def test_chat_retries_transient_with_exponential_backoff(self):
        sleeps = []
        pool = FakePool(
            [
                json_response({"error": "down"}, status=500),
                json_response({"error": "slow"}, status=429),
                ok_response("  answer  "),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=3,
            retry_backoff_seconds=0.5,
            sleep=sleeps.append,
        )
        result = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(result, "answer")
        self.assertEqual(len(pool.calls), 3)
        self.assertEqual(sleeps, [0.5, 1.0])

    def test_400_is_not_retried(self):
        sleeps = []
        pool = FakePool([json_response({"error": "bad"}, status=400)])
        client = make_client(
            pool,
            retry_attempts=3,
            retry_backoff_seconds=1.0,
            sleep=sleeps.append,
        )
        with self.assertRaises(HttpStatusError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(len(pool.calls), 1)
        self.assertEqual(sleeps, [])

    def test_circuit_opens_recovers_and_exposes_state(self):
        clock = FakeClock()
        pool = FakePool(
            [
                json_response({"error": "down"}, status=503),
                json_response({"error": "down"}, status=503),
                ok_response("recovered"),
            ]
        )
        client = make_client(
            pool,
            retry_attempts=1,
            circuit_failure_threshold=2,
            circuit_recovery_seconds=30,
            clock=clock,
        )
        for _ in range(2):
            with self.assertRaises(HttpStatusError):
                client.chat([{"role": "user", "content": "hi"}])
        with self.assertRaises(CircuitOpenError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(pool.calls), 2)
        self.assertEqual(client.circuit_state, "open")
        state = client.provider_state()
        self.assertEqual(state["provider"], "opencode-go")
        self.assertEqual(state["state"], "open")
        self.assertFalse(state["healthy"])
        self.assertEqual(state["fallback_model"], "")
        self.assertEqual(state["circuit"]["failures"], 2)
        self.assertEqual(client.health(), state)

        clock.advance(30)
        self.assertEqual(client.circuit_state, "half_open")
        self.assertEqual(
            client.chat([{"role": "user", "content": "hi"}]), "recovered"
        )
        self.assertEqual(len(pool.calls), 3)
        self.assertEqual(client.circuit_state, "closed")
        self.assertTrue(client.provider_state()["healthy"])

    def test_fallback_model_is_tried_and_surfaced(self):
        pool = FakePool(
            [
                json_response({"error": "model gone"}, status=404),
                ok_response("fallback answer"),
            ]
        )
        client = make_client(
            pool,
            fallback_model="fallback-model",
            retry_attempts=2,
            retry_backoff_seconds=0.1,
        )
        self.assertEqual(client.fallback_model, "fallback-model")
        self.assertEqual(
            client.model_candidates(), ["primary-model", "fallback-model"]
        )
        self.assertEqual(
            client.model_candidates("other"), ["other", "fallback-model"]
        )
        result = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(result, "fallback answer")
        self.assertEqual(len(pool.calls), 2)
        body1 = json.loads(pool.calls[0][2]["body"].decode())
        body2 = json.loads(pool.calls[1][2]["body"].decode())
        self.assertEqual(body1["model"], "primary-model")
        self.assertEqual(body2["model"], "fallback-model")
        state = client.provider_state()
        self.assertEqual(state["model"], "primary-model")
        self.assertEqual(state["fallback_model"], "fallback-model")
        self.assertTrue(state["healthy"])

    def test_fallback_model_from_settings_and_auth_errors(self):
        settings = SimpleNamespace(
            direct_fallback_model="  fb-model  ",
            llm_retry_attempts=4,
            llm_retry_backoff_seconds=0.2,
            llm_circuit_failure_threshold=3,
            llm_circuit_recovery_seconds=15,
        )
        pool = FakePool([json_response({"error": "bad key"}, status=401)])
        client = OpenCodeGoClient(
            "https://go.test",
            "key",
            "primary-model",
            pool=pool,
            settings=settings,
            sleep=lambda _: None,
        )
        self.assertEqual(client.fallback_model, "fb-model")
        self.assertEqual(client.retry_attempts, 4)
        self.assertEqual(client.retry_backoff_seconds, 0.2)
        self.assertEqual(client.circuit_failure_threshold, 3)
        self.assertEqual(client.circuit_recovery_seconds, 15)
        with self.assertRaises(HttpStatusError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.status, 401)
        # Auth errors are not retried and do not try the fallback model.
        self.assertEqual(len(pool.calls), 1)

    def test_fallback_not_used_when_circuit_opens(self):
        pool = FakePool([json_response({"error": "down"}, status=503)])
        client = make_client(
            pool,
            fallback_model="fallback-model",
            retry_attempts=1,
            circuit_failure_threshold=1,
            circuit_recovery_seconds=30,
        )
        with self.assertRaises(HttpStatusError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(len(pool.calls), 1)
        self.assertEqual(client.circuit_state, "open")

    def test_fallback_skipped_when_same_as_primary(self):
        pool = FakePool([json_response({"error": "gone"}, status=404)])
        client = make_client(pool, fallback_model="primary-model")
        self.assertEqual(client.model_candidates(), ["primary-model"])
        with self.assertRaises(HttpStatusError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(pool.calls), 1)


if __name__ == "__main__":
    unittest.main()
