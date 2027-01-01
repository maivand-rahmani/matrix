"""Translate the conversation between the providers' message formats.

Inside Matrix a conversation is a list of Chat Completions messages. A reply
may keep the provider's own blocks under ``_native`` so that the same model
gets them back exactly (reasoning blocks must not be rebuilt by hand).
"""

from __future__ import annotations

import json


def _arguments(call: dict) -> dict:
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _data_url(url: str) -> tuple[str, str]:
    head, _, data = url.partition(",")
    mime = head[5:].split(";")[0] if head.startswith("data:") else "image/jpeg"
    return mime or "image/jpeg", data


def _native(message: dict, kind: str, model: str):
    native = message.get("_native") or {}
    if native.get("kind") == kind and native.get("model") == model:
        return native.get("items")
    return None


def plain_messages(messages: list, provider: str) -> list:
    """Drop private keys, and reasoning written by another provider."""
    cleaned = []
    for message in messages:
        item = {k: v for k, v in message.items() if not str(k).startswith("_")}
        if message.get("_by", provider) != provider:
            item.pop("reasoning_content", None)
        cleaned.append(item)
    return cleaned


# -- Anthropic Messages -------------------------------------------------


def _anthropic_content(content):
    if not isinstance(content, list):
        return str(content or "")
    blocks = []
    for part in content:
        if part.get("type") == "image_url":
            mime, data = _data_url(str((part.get("image_url") or {}).get("url") or ""))
            source = {"type": "base64", "media_type": mime, "data": data}
            blocks.append({"type": "image", "source": source})
        else:
            blocks.append({"type": "text", "text": str(part.get("text") or "")})
    return blocks


def to_anthropic(messages: list, model: str) -> tuple[str, list]:
    """Return ``(system, messages)``. Tool results of one turn share a message."""
    system: list[str] = []
    turns: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            system.append(str(message.get("content") or ""))
            continue
        if role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message.get("tool_call_id") or "",
                "content": str(message.get("content") or ""),
            }
            last = turns[-1] if turns else None
            if last and last["role"] == "user" and isinstance(last["content"], list) \
                    and last["content"][0].get("type") == "tool_result":
                last["content"].append(block)
            else:
                turns.append({"role": "user", "content": [block]})
            continue
        if role == "assistant":
            blocks = _native(message, "anthropic", model)
            if blocks is None:
                blocks = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": str(message["content"])})
                for call in message.get("tool_calls") or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call.get("id") or "",
                            "name": (call.get("function") or {}).get("name") or "",
                            "input": _arguments(call),
                        }
                    )
            if blocks:
                turns.append({"role": "assistant", "content": blocks})
            continue
        turns.append({"role": "user", "content": _anthropic_content(message.get("content"))})
    return "\n\n".join(part for part in system if part), turns


def anthropic_tools(tools: list) -> list:
    return [
        {
            "name": tool["function"]["name"],
            "description": tool["function"].get("description", ""),
            "input_schema": tool["function"].get("parameters")
            or {"type": "object", "properties": {}},
        }
        for tool in tools or []
    ]


def from_anthropic(blocks: list, stop_reason: str, model: str) -> dict:
    text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
    reply = {
        "role": "assistant",
        "content": text.strip(),
        "_native": {"kind": "anthropic", "model": model, "items": blocks},
    }
    calls = [
        {
            "id": block.get("id") or "",
            "type": "function",
            "function": {
                "name": block.get("name") or "",
                "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
            },
        }
        for block in blocks
        if block.get("type") == "tool_use"
    ]
    # A cut-off or refused answer must not run half-written calls.
    if calls and stop_reason == "tool_use":
        reply["tool_calls"] = calls
    if stop_reason == "refusal" and not reply["content"]:
        reply["content"] = "Модель отказалась отвечать на этот запрос."
    return reply


# -- OpenAI Responses -----------------------------------------------------


def _responses_content(content):
    if not isinstance(content, list):
        return str(content or "")
    parts = []
    for part in content:
        if part.get("type") == "image_url":
            url = str((part.get("image_url") or {}).get("url") or "")
            parts.append({"type": "input_image", "image_url": url})
        else:
            parts.append({"type": "input_text", "text": str(part.get("text") or "")})
    return parts


def to_responses(messages: list, model: str) -> tuple[str, list]:
    """Return ``(instructions, input items)``."""
    instructions: list[str] = []
    items: list[dict] = []
    for message in messages:
        role = message.get("role")
        if role == "system":
            instructions.append(str(message.get("content") or ""))
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": message.get("tool_call_id") or "",
                    "output": str(message.get("content") or ""),
                }
            )
        elif role == "assistant":
            native = _native(message, "responses", model)
            if native is not None:
                items.extend(native)
                continue
            if message.get("content"):
                items.append({"role": "assistant", "content": str(message["content"])})
            for call in message.get("tool_calls") or []:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": call.get("id") or "",
                        "name": (call.get("function") or {}).get("name") or "",
                        "arguments": json.dumps(_arguments(call), ensure_ascii=False),
                    }
                )
        else:
            items.append({"role": "user", "content": _responses_content(message.get("content"))})
    return "\n\n".join(part for part in instructions if part), items


def responses_tools(tools: list) -> list:
    return [
        {
            "type": "function",
            "name": tool["function"]["name"],
            "description": tool["function"].get("description", ""),
            "parameters": tool["function"].get("parameters")
            or {"type": "object", "properties": {}},
            "strict": False,  # our schemas have optional parameters
        }
        for tool in tools or []
    ]


def from_responses(output: list, model: str) -> dict:
    texts, calls = [], []
    for item in output or []:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    texts.append(str(part.get("text") or ""))
                elif part.get("type") == "refusal":
                    texts.append(str(part.get("refusal") or ""))
        elif item.get("type") == "function_call":
            calls.append(
                {
                    "id": item.get("call_id") or "",
                    "type": "function",
                    "function": {
                        "name": item.get("name") or "",
                        "arguments": item.get("arguments") or "{}",
                    },
                }
            )
    reply = {
        "role": "assistant",
        "content": "".join(texts).strip(),
        "_native": {"kind": "responses", "model": model, "items": list(output or [])},
    }
    if calls:
        reply["tool_calls"] = calls
    return reply
