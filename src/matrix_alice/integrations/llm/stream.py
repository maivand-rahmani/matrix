"""Put a streamed chat completion (server-sent events) back together."""

from __future__ import annotations

import json


class CompletionStream:
    """Feed it the lines of the response, then ask for the whole message."""

    def __init__(self, on_text=None):
        self.on_text = on_text
        self.content = ""
        self.reasoning = ""
        self.calls: dict[int, dict] = {}
        self.finished = False
        self.usage = None
        self._other = b""  # a plain JSON answer from a server that did not stream

    def feed(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            if line.strip() and not line.startswith((b":", b"event:", b"id:")):
                self._other += line
            return
        data = line[5:].strip()
        if data == b"[DONE]":
            self.finished = True
            return
        chunk = json.loads(data)
        if chunk.get("usage"):
            self.usage = chunk["usage"]
        choices = chunk.get("choices") or []
        if not choices:
            return
        if choices[0].get("finish_reason"):
            self.finished = True
        delta = choices[0].get("delta") or {}
        self.reasoning += str(delta.get("reasoning_content") or "")
        for part in delta.get("tool_calls") or []:
            self._add_call(part)
        if delta.get("content"):
            self.content += str(delta["content"])
            if self.on_text is not None:
                try:
                    self.on_text(self.content)
                except Exception:
                    # Showing progress must never lose the answer.
                    self.on_text = None

    def _add_call(self, part: dict) -> None:
        call = self.calls.setdefault(
            int(part.get("index") or 0),
            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
        )
        call["id"] = part.get("id") or call["id"]
        function = part.get("function") or {}
        call["function"]["name"] += str(function.get("name") or "")
        call["function"]["arguments"] += str(function.get("arguments") or "")

    def message(self) -> dict:
        """The assistant message; raises if the stream broke off."""
        if self._other and not (self.content or self.calls):
            return json.loads(self._other)["choices"][0]["message"]
        if not self.finished:
            raise ConnectionResetError("the model stream ended early")
        message = {"role": "assistant", "content": self.content}
        if self.calls:
            message["tool_calls"] = [self.calls[i] for i in sorted(self.calls)]
        if self.reasoning:
            message["reasoning_content"] = self.reasoning
        return message
