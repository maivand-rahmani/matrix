"""When a tool call needs the user's own yes before it runs.

The decision is made here in code, never by the model, because the model can be
talked into things by text it read on a page or in a file.
"""

from __future__ import annotations

from ..safety.risk import evaluate_risk
from .tools import ACCESS_HOST, ACCESS_WRITE, Tool, ToolContext

UNTRUSTED_REASON = "перед этим я читала чужой текст (страницу или файл)"
BUILT_LINK_REASON = "такой ссылки не было ни в вашем сообщении, ни на странице"
DESTRUCTIVE_REASON = "действие что-то удаляет, останавливает или перезаписывает"


def _argument_text(arguments: dict) -> str:
    return " ".join(str(value) for value in (arguments or {}).values())


def confirmation_reason(tool: Tool, arguments: dict, context: ToolContext) -> str:
    """Return why the call must wait for a yes, or "" when it may run now."""
    if tool.url_argument and context.tainted:
        url = str((arguments or {}).get(tool.url_argument) or "").strip()
        # A link that was already shown cannot carry data taken from the chat.
        if url and url not in context.seen_text and url not in context.user_text:
            return BUILT_LINK_REASON
    if tool.access not in (ACCESS_WRITE, ACCESS_HOST):
        return ""
    if context.tainted:
        return UNTRUSTED_REASON
    if tool.access != ACCESS_HOST:
        return ""
    if (arguments or {}).get("destructive"):
        return DESTRUCTIVE_REASON
    for text in (_argument_text(arguments), context.user_text):
        risk = evaluate_risk(text)
        if risk.risky:
            return risk.reason
    return ""
