import json
import unittest

from matrix_alice.core.ai.messages import to_anthropic, to_responses
from matrix_alice.integrations.llm.anthropic import AnthropicClient
from matrix_alice.integrations.llm.responses import ResponsesClient

TOOLS = [{"type": "function", "function": {"name": "look", "description": "d", "parameters": {"type": "object", "properties": {}}}}]
TALK = [
    {"role": "system", "content": "be brief"},
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "look", "arguments": "{}"}},
        {"id": "c2", "type": "function", "function": {"name": "look", "arguments": "{}"}},
    ]},
    {"role": "tool", "tool_call_id": "c1", "content": "one"},
    {"role": "tool", "tool_call_id": "c2", "content": "two"},
]


class Response:
    def __init__(self, status, payload):
        self.status, self.payload, self.headers = status, payload, {}
        self.text = json.dumps(payload)

    def json(self):
        return self.payload


class Pool:
    def __init__(self, *responses):
        self.responses, self.sent = list(responses), []

    def request(self, method, url, **options):
        self.sent.append((url, options["headers"], json.loads(options["body"])))
        return self.responses.pop(0)

    def stream(self, method, url, on_line, **options):
        self.sent.append((url, options["headers"], json.loads(options["body"])))
        response = self.responses.pop(0)
        for event in response.payload:
            on_line(b"data: " + json.dumps(event).encode() + b"\n")
        return response


class AnthropicTests(unittest.TestCase):
    def test_tool_results_of_one_turn_travel_together(self):
        system, turns = to_anthropic(TALK, "m")
        self.assertEqual(system, "be brief")
        self.assertEqual([t["role"] for t in turns], ["user", "assistant", "user"])
        self.assertEqual(len(turns[2]["content"]), 2)

    def test_call_and_blocks_are_replayed_as_sent(self):
        blocks = [
            {"type": "thinking", "thinking": "", "signature": "s"},
            {"type": "tool_use", "id": "t1", "name": "look", "input": {"q": 1}},
        ]
        pool = Pool(Response(200, {"content": blocks, "stop_reason": "tool_use", "usage": {"input_tokens": 3, "output_tokens": 2}}))
        client = AnthropicClient("https://api.anthropic.com", "k", pool=pool)
        reply = client.complete(TALK[:2], tools=TOOLS, model="claude-opus-5-6", reasoning_effort="high")
        url, headers, body = pool.sent[0]
        self.assertTrue(url.endswith("/v1/messages"))
        self.assertEqual(headers["x-api-key"], "k")
        self.assertEqual(body["output_config"], {"effort": "high"})
        self.assertEqual(body["fallbacks"], "default")
        self.assertNotIn("temperature", body)
        self.assertEqual(reply["tool_calls"][0]["function"]["name"], "look")
        self.assertEqual(reply["_usage"]["input"], 3)
        self.assertEqual(to_anthropic([reply], "claude-opus-5-6")[1][0]["content"], blocks)

    def test_a_rejected_option_is_dropped(self):
        pool = Pool(Response(400, {"error": "effort"}), Response(200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn"}))
        client = AnthropicClient("https://api.anthropic.com", "k", pool=pool)
        self.assertEqual(client.complete(TALK[:2], model="claude-haiku-4-5", reasoning_effort="low")["content"], "ok")
        self.assertNotIn("output_config", pool.sent[1][2])

    def test_streamed_text_and_tool_input(self):
        events = [
            {"type": "message_start", "message": {"usage": {"input_tokens": 4}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t", "name": "look", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"q":'}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "2}"}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 7}},
            {"type": "message_stop"},
        ]
        pool = Pool(Response(200, events))
        seen = []
        reply = AnthropicClient("https://x", "k", pool=pool).complete(TALK[:2], model="m", on_text=seen.append)
        self.assertEqual(seen, ["Hi"])
        self.assertEqual(json.loads(reply["tool_calls"][0]["function"]["arguments"]), {"q": 2})


class ResponsesTests(unittest.TestCase):
    def test_tool_loop_uses_call_ids(self):
        instructions, items = to_responses(TALK, "m")
        self.assertEqual(instructions, "be brief")
        self.assertEqual([i.get("type") for i in items[1:]], ["function_call", "function_call", "function_call_output", "function_call_output"])

    def test_reasoning_items_go_back_unchanged(self):
        output = [
            {"type": "reasoning", "id": "r", "encrypted_content": "x"},
            {"type": "function_call", "call_id": "c9", "name": "look", "arguments": "{}"},
        ]
        pool = Pool(Response(200, {"output": output, "usage": {"input_tokens": 2, "output_tokens": 1}}))
        client = ResponsesClient("https://api.openai.com/v1", "k", pool=pool)
        reply = client.complete(TALK[:2], tools=TOOLS, model="gpt-x", reasoning_effort="low")
        body = pool.sent[0][2]
        self.assertFalse(body["store"])
        self.assertEqual(body["tools"][0]["name"], "look")
        self.assertEqual(body["reasoning"], {"effort": "low"})
        self.assertEqual(to_responses([reply], "gpt-x")[1], output)


if __name__ == "__main__":
    unittest.main()
