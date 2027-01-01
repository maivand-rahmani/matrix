"""What a tool is and what it gets when it runs.

Adding an ability to the agent means building one more :class:`Tool`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

ACCESS_READ = "read"  # only looks
ACCESS_WRITE = "write"  # changes the agent's own data or the home
ACCESS_HOST = "host"  # runs work on the server


@dataclass
class ToolContext:
    """Facts about the current request, shared by every tool call in it."""

    user_id: str = ""
    channel: str = "telegram"
    user_text: str = ""
    unattended: bool = False
    say: Callable[[str], bool] = lambda text: False
    cancelled: Callable[[], bool] = lambda: False
    # True once text written by somebody else (a web page, a file) was read.
    tainted: bool = False
    # Everything the model was shown; used to tell a followed link from a built one.
    seen_text: str = ""
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Tool:
    """One ability of the agent."""

    name: str
    description: str
    run: Callable[[ToolContext, dict], str]
    parameters: dict = field(default_factory=dict)
    required: tuple = ()
    access: str = ACCESS_READ
    # The output carries text written by other people.
    untrusted: bool = False
    # Name of the argument that holds a URL the tool will open.
    url_argument: str = ""
    # Short line shown to the user while the tool runs.
    status: str = ""
    status_en: str = ""


def tool_schema(tool: Tool) -> dict:
    """OpenAI-style function declaration for one tool."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": {
                "type": "object",
                "properties": dict(tool.parameters),
                "required": list(tool.required),
            },
        },
    }


def text_param(description: str) -> dict:
    return {"type": "string", "description": description}


def int_param(description: str) -> dict:
    return {"type": "integer", "description": description}


def bool_param(description: str) -> dict:
    return {"type": "boolean", "description": description}


def choice_param(description: str, *choices: str) -> dict:
    return {"type": "string", "description": description, "enum": list(choices)}
