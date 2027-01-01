import json
import unittest
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.llm.jev import JevClient


class FakePool:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.error:
            raise self.error
        return self.response


class JevClientTests(unittest.TestCase):
    def test_parses_full_decision_including_tier(self):
        answers = {
            "session_action": {"choice": "new"},
            "intent": {"choice": "task"},
            "route": {"choice": "web"},
            "execution": {"choice": "agent"},
            "tier": {"choice": "deep"},
            "ack": {"choice": "ack_long"},
            "telegram": {"noul": 0.8},
            "risky": {"noul": 0.1},
        }
        pool = FakePool(
            HttpResponse(
                200,
                {"content-type": "application/json"},
                json.dumps({"answers": answers}).encode(),
            )
        )
        settings = Settings()
        client = JevClient(settings, pool=pool)
        st = SimpleNamespace(
            dialog_mode=True,
            busy=False,
            current_command="",
            last_answer="",
        )
        decision = client.decide("сложная задача", st)
        self.assertEqual(decision["tier"], "deep")
        self.assertEqual(decision["execution"], "agent")
        self.assertEqual(decision["telegram"], 0.8)
        self.assertIn("ms", decision)
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, settings.jev_url)
        self.assertEqual(kwargs["headers"]["User-Agent"], "matrix-alice/1.0")

    def test_failure_trips_circuit_breaker(self):
        settings = Settings(jev_cooldown_sec=60)
        pool = FakePool(error=RuntimeError("down"))
        client = JevClient(settings, pool=pool)
        st = SimpleNamespace(
            dialog_mode=True,
            busy=False,
            current_command="",
            last_answer="",
        )
        self.assertEqual(
            client.decide("привет", st), {"_jev_unavailable": True}
        )
        self.assertEqual(
            client.decide("ещё", st), {"_jev_unavailable": True}
        )
        self.assertEqual(len(pool.calls), 1)

    def test_disabled_returns_unavailable_marker(self):
        settings = Settings(jev_enabled=False)
        pool = FakePool(error=RuntimeError("should not be called"))
        client = JevClient(settings, pool=pool)
        st = SimpleNamespace(
            dialog_mode=True,
            busy=False,
            current_command="",
            last_answer="",
        )
        self.assertEqual(
            client.decide("привет", st), {"_jev_unavailable": True}
        )
        self.assertEqual(pool.calls, [])


if __name__ == "__main__":
    unittest.main()
