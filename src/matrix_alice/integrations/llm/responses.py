"""OpenAI Responses API: where current OpenAI models accept function tools."""

from __future__ import annotations

import json

from ...core.ai.messages import from_responses, responses_tools, to_responses
from .http_json import JsonApi


class ResponsesStream:
    def __init__(self, on_text=None):
        self.on_text = on_text
        self.text = ""
        self.response = None

    def feed(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return
        data = line[5:].strip()
        if data == b"[DONE]":
            return
        event = json.loads(data)
        kind = event.get("type")
        if kind == "response.output_text.delta":
            self.text += str(event.get("delta") or "")
            if self.on_text is not None:
                try:
                    self.on_text(self.text)
                except Exception:
                    self.on_text = None
        elif kind in ("response.completed", "response.incomplete"):
            self.response = event.get("response") or {}
        elif kind in ("response.failed", "error"):
            raise RuntimeError(f"openai stream error: {str(event)[:200]}")

    def result(self) -> dict:
        if self.response is None:
            raise ConnectionResetError("the model stream ended early")
        return self.response


class ResponsesClient(JsonApi):
    def __init__(self, base_url, api_key, *, pool=None, timeout=90.0, name="openai", **options):
        super().__init__(base_url, name=name, pool=pool, timeout=timeout, **options)
        self.api_key = (api_key or "").strip()

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"}

    def complete(
        self,
        messages,
        *,
        tools=None,
        model,
        reasoning_effort=None,
        max_tokens=None,
        session_id=None,
        timeout=None,
        on_text=None,
    ) -> dict:
        instructions, items = to_responses(messages, model)
        body = {
            "model": model,
            "input": items,
            # Nothing is kept on their side, so reasoning travels with us.
            "store": False,
            "include": ["reasoning.encrypted_content"],
        }
        if instructions:
            body["instructions"] = instructions
        if tools:
            body["tools"] = responses_tools(tools)
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
        if max_tokens:
            body["max_output_tokens"] = int(max_tokens)
        stream = ResponsesStream(on_text) if on_text is not None else None
        data = self.post_optional(
            "/responses",
            body,
            optional=("reasoning", "include"),
            timeout=timeout,
            stream=stream,
        )
        reply = from_responses(data.get("output") or [], model)
        usage = data.get("usage") or {}
        reply["_usage"] = {
            "input": int(usage.get("input_tokens") or 0),
            "output": int(usage.get("output_tokens") or 0),
            "cached": int((usage.get("input_tokens_details") or {}).get("cached_tokens") or 0),
        }
        return reply
