import json
import unittest
from types import SimpleNamespace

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

    def test_create_session_strict_options_rejects_without_fallback(self):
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
        with self.assertRaises(RuntimeError):
            client.create_session(
                "title",
                "/dir",
                model=model,
                agent="build",
                strict_options=True,
            )
        self.assertEqual(len(pool.calls), 1)
        body = json.loads(pool.calls[0][2]["body"].decode())
        self.assertEqual(
            body["model"],
            {
                "providerID": "opencode-go",
                "id": "deepseek-v4.1-flash-fast",
                "variant": "low",
            },
        )
        self.assertEqual(body["agent"], "build")

    def test_create_session_strict_options_is_one_attempt_even_on_retryable(self):
        pool = FakePool(
            [
                json_response({"error": "down"}, status=503),
                json_response({"data": {"id": "sid-1"}}),
            ]
        )
        client = OpenCodeClient(
            "http://oc.test",
            "user",
            "pass",
            default_timeout=5,
            pool=pool,
            retry_attempts=3,
            sleep=lambda _: None,
        )
        with self.assertRaises(RuntimeError):
            client.create_session(
                "title", "/dir", model="opencode-go/model/low", strict_options=True
            )
        self.assertEqual(len(pool.calls), 1)

    def test_create_session_strict_options_keeps_model_and_agent_with_permissions(self):
        pool = FakePool([json_response({"data": {"id": "sid-1"}})])
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        sid = client.create_session(
            "title",
            "/dir",
            model="opencode-go/model/high",
            agent="build",
            permissions=[{"action": "read", "resource": "*", "effect": "allow"}],
            strict_options=True,
        )
        self.assertEqual(sid, "sid-1")
        body = json.loads(pool.calls[0][2]["body"].decode())
        self.assertEqual(
            body["model"],
            {
                "providerID": "opencode-go",
                "id": "model",
                "variant": "high",
            },
        )
        self.assertEqual(body["agent"], "build")
        self.assertEqual(
            body["permissions"],
            [{"action": "read", "resource": "*", "effect": "allow"}],
        )

    def test_create_session_strict_options_rejects_malformed_models_without_request(self):
        malformed = [
            "provider",
            "provider/",
            "/provider/model",
            "provider//model",
            "provider/model/",
            "provider/model low",
            "provider/bad!model",
            "provider/model/bad!variant",
            "provider/model/low/extra",
            "provider/model/low/extra/more",
            {},
            {"providerID": "provider"},
            {"providerID": "", "id": "model"},
            {"providerID": "provider", "id": ""},
            {"providerID": "provider", "id": "model", "variant": ""},
            {"providerID": "provider", "id": "model", "variant": 1},
            {"providerID": 1, "id": "model"},
            {"providerID": "provider", "id": "model/extra"},
            {"providerID": "provider", "id": "model", "variant": "low/extra"},
            {"providerID": "provider", "id": "bad!model"},
            object(),
            SimpleNamespace(provider="provider", model=""),
            SimpleNamespace(provider="provider", model="model", variant=1),
            SimpleNamespace(provider="provider", model="bad!model"),
            AgentModel("", "model"),
            AgentModel("provider", "model", "low/extra"),
            AgentModel("provider", "bad!model"),
            AgentModel("provider", "model", None),
            123,
            ["provider", "model"],
            True,
        ]
        for model in malformed:
            with self.subTest(model=model):
                pool = FakePool(
                    [json_response({"data": {"id": "sid-1"}})]
                )
                client = OpenCodeClient(
                    "http://oc.test",
                    "user",
                    "pass",
                    default_timeout=5,
                    pool=pool,
                )
                with self.assertRaises(ValueError):
                    client.create_session(
                        "title",
                        "/dir",
                        model=model,
                        strict_options=True,
                    )
                self.assertEqual(pool.calls, [])

    def test_create_session_strict_options_accepts_exact_valid_refs(self):
        cases = [
            (
                "opencode-go/model",
                {"providerID": "opencode-go", "id": "model"},
            ),
            (
                "opencode-go/model/high",
                {
                    "providerID": "opencode-go",
                    "id": "model",
                    "variant": "high",
                },
            ),
            (
                AgentModel("opencode-go", "model", "low"),
                {
                    "providerID": "opencode-go",
                    "id": "model",
                    "variant": "low",
                },
            ),
            (
                {"providerID": "opencode-go", "id": "model"},
                {"providerID": "opencode-go", "id": "model"},
            ),
            (
                {
                    "providerID": "opencode-go",
                    "id": "model",
                    "variant": "max",
                },
                {
                    "providerID": "opencode-go",
                    "id": "model",
                    "variant": "max",
                },
            ),
            (
                SimpleNamespace(
                    provider="opencode-go", model="model", variant="medium"
                ),
                {
                    "providerID": "opencode-go",
                    "id": "model",
                    "variant": "medium",
                },
            ),
        ]
        for model, expected in cases:
            with self.subTest(model=model):
                pool = FakePool(
                    [json_response({"data": {"id": "sid-1"}})]
                )
                client = OpenCodeClient(
                    "http://oc.test",
                    "user",
                    "pass",
                    default_timeout=5,
                    pool=pool,
                )
                sid = client.create_session(
                    "title",
                    "/dir",
                    model=model,
                    agent="build",
                    strict_options=True,
                )
                self.assertEqual(sid, "sid-1")
                self.assertEqual(len(pool.calls), 1)
                body = json.loads(pool.calls[0][2]["body"].decode())
                self.assertEqual(body["model"], expected)
                self.assertEqual(body["agent"], "build")

    def test_create_session_strict_options_empty_model_keeps_auto_default(self):
        for model in (None, "", "   "):
            with self.subTest(model=model):
                pool = FakePool(
                    [json_response({"data": {"id": "sid-1"}})]
                )
                client = OpenCodeClient(
                    "http://oc.test",
                    "user",
                    "pass",
                    default_timeout=5,
                    pool=pool,
                )
                sid = client.create_session(
                    "title",
                    "/dir",
                    model=model,
                    agent="build",
                    strict_options=True,
                )
                self.assertEqual(sid, "sid-1")
                self.assertEqual(len(pool.calls), 1)
                body = json.loads(pool.calls[0][2]["body"].decode())
                self.assertNotIn("model", body)
                self.assertEqual(body["agent"], "build")

    def test_create_session_default_mode_keeps_agent_fallback(self):
        pool = FakePool(
            [
                RuntimeError("agent rejected"),
                json_response({"data": {"id": "sid-1"}}),
            ]
        )
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        sid = client.create_session("title", "/dir", agent="build")
        self.assertEqual(sid, "sid-1")
        self.assertEqual(len(pool.calls), 2)
        first = json.loads(pool.calls[0][2]["body"].decode())
        second = json.loads(pool.calls[1][2]["body"].decode())
        self.assertEqual(first["agent"], "build")
        self.assertNotIn("agent", second)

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

    def test_list_directory_resolves_and_sorts_host_directories(self):
        pool = FakePool([
            json_response({
                "location": {"directory": "/srv"},
                "data": [
                    {"path": "work/beta", "type": "directory"},
                    {"path": "../shared", "type": "directory"},
                    {"path": "work/alpha", "type": "directory"},
                    {"path": "work/beta", "type": "directory"},
                    {"path": "./work/alpha/", "type": "directory"},
                    {"path": "/abs/dir", "type": "dir"},
                    {"path": "ignored.txt", "type": "file"},
                    {"path": "other", "type": "unknown"},
                    {"path": "", "type": "directory"},
                    {"path": 7, "type": "directory"},
                    "bad-row",
                ],
            })
        ])
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        result = client.list_directory("/srv/my work")
        self.assertEqual(
            result,
            {
                "directory": "/srv",
                "entries": [
                    "/srv/work/alpha",
                    "/srv/work/beta",
                    "/abs/dir",
                    "/shared",
                ],
            },
        )
        self.assertEqual(len(pool.calls), 1)
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "GET")
        self.assertEqual(
            url, "http://oc.test/api/fs/list?path=%2Fsrv%2Fmy%20work"
        )
        self.assertIsNone(kwargs["body"])
        self.assertEqual(kwargs["timeout"], 20)

    def test_list_directory_falls_back_to_requested_base_and_rejects_bad_shape(self):
        pool = FakePool([
            json_response({
                "data": [{"path": "sub", "type": "directory"}],
            }),
            json_response(["not", "a", "dict"]),
            json_response({"location": {"directory": "/srv"}, "data": "bad"}),
        ])
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        self.assertEqual(
            client.list_directory("/srv/root/"),
            {"directory": "/srv/root", "entries": ["/srv/root/sub"]},
        )
        with self.assertRaises(ValueError):
            client.list_directory("/srv")
        with self.assertRaises(ValueError):
            client.list_directory("/srv")

    def test_list_directory_maps_missing_path_to_file_not_found(self):
        pool = FakePool([
            json_response({"error": "not found"}, status=404),
        ])
        client = OpenCodeClient(
            "http://oc.test", "user", "pass", default_timeout=5, pool=pool
        )
        with self.assertRaises(FileNotFoundError):
            client.list_directory("/srv/missing")
        self.assertEqual(len(pool.calls), 1)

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
