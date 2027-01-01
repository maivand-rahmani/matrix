"""A model behind an OpenCode server, used for text only.

OpenCode holds the provider login itself (a ChatGPT subscription, for one), so
Matrix never sees a token. The session may use no tools: it only writes text.
"""

from __future__ import annotations

from ...core.text import extract_answer

NO_TOOLS = [{"action": "*", "resource": "*", "effect": "deny"}]
_NAMES = {"system": "Инструкции", "user": "Пользователь", "assistant": "Ты", "tool": "Инструмент"}


def transcript(messages: list) -> str:
    parts = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            content = " ".join(str(p.get("text") or "") for p in content)
        if content:
            parts.append(f"## {_NAMES.get(message.get('role'), 'Пользователь')}\n{content}")
    parts.append("## Ты\nОтветь на последнее сообщение. Только текст ответа.")
    return "\n\n".join(parts)


class OpenCodeTextClient:
    def __init__(self, opencode, provider_id: str, directory: str):
        self.opencode = opencode
        self.provider_id = provider_id
        self.directory = directory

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
        if tools:
            raise RuntimeError("an OpenCode session cannot call Matrix tools")
        ref = {"providerID": self.provider_id, "id": model}
        if reasoning_effort:
            ref["variant"] = reasoning_effort
        session = self.opencode.create_session(
            "matrix:text", self.directory, model=ref, permissions=NO_TOOLS
        )
        try:
            self.opencode.prompt(session, transcript(messages))
            self.opencode.wait(session)
            answer = extract_answer(self.opencode.list_messages(session, limit=10))
        finally:
            try:
                self.opencode.delete_session(session)
            except Exception:
                pass
        if not answer:
            raise RuntimeError("OpenCode returned no answer")
        return {"role": "assistant", "content": answer.strip()}
