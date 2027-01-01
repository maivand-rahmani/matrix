import json
import unittest

from matrix_alice.core.agent.model_policy import AgentModel
from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.llm.opencode import OpenCodeClient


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


class OpenCodeClientTests(unittest.TestCase):
    def test_create_session_with_model_and_fallback(self):
        pool = FakePool(
            [
                RuntimeError("model rejected"),
                json_response({"data": {"id": "sid-1"}}),
            ]
        )
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        model = AgentModel("opencode-go", "deepseek-v4.1-flash-fast", "low")
        sid = client.create_session("title", "/dir", model=model)
        self.assertEqual(sid, "sid-1")
        self.assertEqual(len(pool.calls), 2)
        first_body = json.loads(pool.calls[0][2]["body"].decode())
        self.assertEqual(
            first_body["model"],
            {
                "providerID": "opencode-go",
                "id": "deepseek-v4.1-flash-fast",
                "variant": "low",
            },
        )
        second_body = json.loads(pool.calls[1][2]["body"].decode())
        self.assertNotIn("model", second_body)
        self.assertEqual(
            pool.calls[0][2]["headers"]["Authorization"],
            "Basic dXNlcjpwYXNz",
        )

    def test_set_model_and_empty_wait_response(self):
        pool = FakePool(
            [
                json_response({}),
                HttpResponse(204, {}, b""),
            ]
        )
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        model = AgentModel("opencode-go", "deepseek-v4.1-flash-fast", "max")
        self.assertTrue(client.set_model("sid-1", model))
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "http://oc.test/api/session/sid-1/model")
        body = json.loads(kwargs["body"].decode())
        self.assertEqual(
            body["model"],
            {
                "providerID": "opencode-go",
                "id": "deepseek-v4.1-flash-fast",
                "variant": "max",
            },
        )
        self.assertEqual(client.wait("sid-1"), (204, None))

    def test_session_listing_helpers(self):
        pool = FakePool(
            [
                json_response({"data": [{"id": "ses_1"}]}),
                json_response({"data": {"ses_1": {"type": "running"}}}),
                json_response({"data": {"id": "ses_1", "title": "t"}}),
                json_response([{"id": "p1"}]),
            ]
        )
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        self.assertEqual(client.list_sessions(limit=10), [{"id": "ses_1"}])
        self.assertEqual(
            client.list_active_sessions(),
            {"ses_1": {"type": "running"}},
        )
        self.assertEqual(client.get_session("ses_1")["id"], "ses_1")
        self.assertEqual(client.list_projects(), [{"id": "p1"}])
        self.assertIn(
            "/api/session?limit=10&order=desc&parentID=null",
            pool.calls[0][1],
        )


if __name__ == "__main__":
    unittest.main()
