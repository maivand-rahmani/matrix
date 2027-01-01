"""Anthropic Messages API, spoken with the standard library."""

from __future__ import annotations

import json

from ...core.ai.messages import anthropic_tools, from_anthropic, to_anthropic
from .http_json import JsonApi

API_VERSION = "2026-10-21"
# The answer must have room for the model's thinking as well.
MIN_MAX_TOKENS = 16000
# These models can hand a declined request to another one on the server.
_FALLBACK_PREFIXES = ("claude-fable-5", "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicStream:
    """Rebuild the content blocks from server-sent events, exactly as sent."""

    def __init__(self, on_text=None):
        self.on_text = on_text
        self.blocks: dict[int, dict] = {}
        self._json: dict[int, str] = {}
        self.usage: dict = {}
        self.stop_reason = ""
        self.finished = False
        self._text = ""

    def feed(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return
        event = json.loads(line[5:].strip())
        kind = event.get("type")
        if kind == "message_start":
            self.usage.update((event.get("message") or {}).get("usage") or {})
        elif kind == "content_block_start":
            self.blocks[event["index"]] = dict(event.get("content_block") or {})
        elif kind == "content_block_delta":
            self._delta(event["index"], event.get("delta") or {})
        elif kind == "content_block_stop":
            raw = self._json.pop(event["index"], None)
            if raw is not None:
                self.blocks[event["index"]]["input"] = json.loads(raw or "{}")
        elif kind == "message_delta":
            self.stop_reason = (event.get("delta") or {}).get("stop_reason") or ""
            self.usage.update(event.get("usage") or {})
        elif kind == "message_stop":
            self.finished = True
        elif kind == "error":
            raise RuntimeError(f"anthropic stream error: {event.get('error')}")

    def _delta(self, index: int, delta: dict) -> None:
        block = self.blocks.setdefault(index, {"type": "text", "text": ""})
        kind = delta.get("type")
        if kind == "text_delta":
            block["text"] = block.get("text", "") + delta.get("text", "")
            self._text += delta.get("text", "")
            if self.on_text is not None:
                try:
                    self.on_text(self._text)
                except Exception:
                    self.on_text = None
        elif kind == "input_json_delta":
            self._json[index] = self._json.get(index, "") + delta.get("partial_json", "")
        elif kind == "thinking_delta":
            block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
        elif kind == "signature_delta":
            block["signature"] = block.get("signature", "") + delta.get("signature", "")

    def result(self) -> dict:
        if not self.finished:
            raise ConnectionResetError("the model stream ended early")
        return {
            "content": [self.blocks[i] for i in sorted(self.blocks)],
            "stop_reason": self.stop_reason,
            "usage": self.usage,
        }


def _usage(raw: dict) -> dict:
    cached = int(raw.get("cache_read_input_tokens") or 0)
    written = int(raw.get("cache_creation_input_tokens") or 0)
    return {
        "input": int(raw.get("input_tokens") or 0) + cached + written,
        "output": int(raw.get("output_tokens") or 0),
        "cached": cached,
    }


class AnthropicClient(JsonApi):
    def __init__(self, base_url, api_key, *, pool=None, timeout=90.0, name="anthropic", **options):
        super().__init__(base_url, name=name, pool=pool, timeout=timeout, **options)
        self.api_key = (api_key or "").strip()

    def headers(self) -> dict:
        return {"x-api-key": self.api_key, "anthropic-version": API_VERSION}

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
        system, turns = to_anthropic(messages, model)
        body = {
            "model": model,
            "messages": turns,
            "max_tokens": max(int(max_tokens or 0), MIN_MAX_TOKENS),
            # Repeated turns of one tool loop are read from the cache.
            "cache_control": {"type": "ephemeral"},
        }
        if system:
            body["system"] = system
        if tools:
            body["tools"] = anthropic_tools(tools)
        if reasoning_effort:
            body["output_config"] = {"effort": reasoning_effort}
        headers = {}
        if model.startswith(_FALLBACK_PREFIXES) and "api.anthropic.com" in self.base_url:
            headers["anthropic-beta"] = _FALLBACK_BETA
            body["fallbacks"] = "default"
        stream = AnthropicStream(on_text) if on_text is not None else None
        data = self.post_optional(
            "/v1/messages",
            body,
            optional=("output_config", "fallbacks", "cache_control"),
            headers=headers,
            timeout=timeout,
            stream=stream,
        )
        reply = from_anthropic(
            data.get("content") or [], str(data.get("stop_reason") or ""), model
        )
        reply["_usage"] = _usage(data.get("usage") or {})
        return reply
