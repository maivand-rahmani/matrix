import json
import unittest

from matrix_alice.integrations.http import HttpResponse
from matrix_alice.integrations.llm.opencode_go import OpenCodeGoClient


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


def json_response(payload, status=200):
    return HttpResponse(
        status=status,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode(),
    )


class OpenCodeGoClientTests(unittest.TestCase):
    def test_unavailable_without_key(self):
        client = OpenCodeGoClient("https://go.test", "", "model")
        self.assertFalse(client.available)
        with self.assertRaises(RuntimeError):
            client.chat([{"role": "user", "content": "привет"}])

    def test_chat_request_and_response_parsing(self):
        pool = FakePool(
            json_response(
                {"choices": [{"message": {"content": "  Привет!  "}}]}
            )
        )
        client = OpenCodeGoClient(
            "https://go.test/",
            " oc_sk_key ",
            "glm-test",
            max_tokens=123,
            pool=pool,
        )
        self.assertTrue(client.available)
        answer = client.chat(
            [{"role": "user", "content": "привет"}],
            session_id="alice-u1",
        )
        self.assertEqual(answer, "Привет!")
        method, url, kwargs = pool.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://go.test/openai/v1/chat/completions")
        headers = kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer oc_sk_key")
        self.assertEqual(headers["User-Agent"], "matrix-alice/1.0")
        self.assertEqual(headers["x-opencode-session"], "alice-u1")
        body = json.loads(kwargs["body"].decode())
        self.assertEqual(body["model"], "glm-test")
        self.assertEqual(body["max_tokens"], 123)
        self.assertEqual(body["messages"][0]["content"], "привет")

    def test_model_and_reasoning_effort_override(self):
        pool = FakePool(
            json_response({"choices": [{"message": {"content": "ок"}}]})
        )
        client = OpenCodeGoClient(
            "https://go.test", "key", "default-model", pool=pool
        )
        self.assertEqual(
            client.chat(
                [{"role": "user", "content": "x"}],
                model="other-model",
                reasoning_effort="high",
            ),
            "ок",
        )
        body = json.loads(pool.calls[0][2]["body"].decode())
        self.assertEqual(body["model"], "other-model")
        self.assertEqual(body["reasoning_effort"], "high")

    def test_http_error_and_content_parts(self):
        client = OpenCodeGoClient(
            "https://go.test",
            "key",
            "model",
            pool=FakePool(
                json_response({"error": "bad"}, status=500)
            ),
        )
        with self.assertRaises(RuntimeError):
            client.chat([{"role": "user", "content": "x"}])
        parts_pool = FakePool(
            json_response(
                {
                    "choices": [
                        {
                            "message": {
                                "content": [{"type": "text", "text": "раз"}]
                            }
                        }
                    ]
                }
            )
        )
        parts_client = OpenCodeGoClient(
            "https://go.test", "key", "model", pool=parts_pool
        )
        self.assertEqual(
            parts_client.chat([{"role": "user", "content": "x"}]), "раз"
        )
        bad_client = OpenCodeGoClient(
            "https://go.test",
            "key",
            "model",
            pool=FakePool(HttpResponse(200, {}, b"{}")),
        )
        with self.assertRaises(RuntimeError):
            bad_client.chat([{"role": "user", "content": "x"}])


if __name__ == "__main__":
    unittest.main()
