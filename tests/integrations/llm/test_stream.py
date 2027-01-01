import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from matrix_alice.integrations.llm.opencode_go import OpenCodeGoClient
from matrix_alice.integrations.llm.stream import CompletionStream


def event(delta, finish=None):
    choice = {"delta": delta, "finish_reason": finish}
    return b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n"


class CompletionStreamTests(unittest.TestCase):
    def test_text_and_split_tool_call_are_joined(self):
        seen = []
        stream = CompletionStream(seen.append)
        for line in (
            event({"content": "При"}),
            b"\n",
            event({"content": "вет"}),
            event({"tool_calls": [{"index": 0, "id": "c1",
                                   "function": {"name": "say", "arguments": '{"te'}}]}),
            event({"tool_calls": [{"index": 0, "function": {"arguments": 'xt": 1}'}}]},
                  "tool_calls"),
            b"data: [DONE]\n",
        ):
            stream.feed(line)
        message = stream.message()
        self.assertEqual(seen, ["При", "Привет"])
        self.assertEqual(message["content"], "Привет")
        self.assertEqual(
            message["tool_calls"][0]["function"],
            {"name": "say", "arguments": '{"text": 1}'},
        )

    def test_a_cut_off_stream_is_not_an_answer(self):
        stream = CompletionStream()
        stream.feed(event({"content": "полов"}))
        with self.assertRaises(ConnectionResetError):
            stream.message()

    def test_client_streams_over_a_real_connection(self):
        bodies = []

        class Model(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers["Content-Length"])
                bodies.append(json.loads(self.rfile.read(length)))
                out = event({"content": "Раз "}) + event({"content": "два"}, "stop")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = OpenCodeGoClient(
            f"http://127.0.0.1:{server.server_port}", "k", "m", timeout=5
        )
        self.addCleanup(client.pool.close)
        seen = []
        for _ in range(2):  # the second call reuses the connection
            reply = client.complete([{"role": "user", "content": "x"}], on_text=seen.append)
            self.assertEqual(reply["content"], "Раз два")
        self.assertTrue(bodies[0]["stream"])
        self.assertEqual(seen[:2], ["Раз ", "Раз два"])


if __name__ == "__main__":
    unittest.main()
