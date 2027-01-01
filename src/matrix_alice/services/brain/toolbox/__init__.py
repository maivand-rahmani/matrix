"""Every ability of the agent, one module per subject.

To add one, write a module with ``build(deps) -> list[Tool]`` and list it in
``MODULES``; or drop such a file into ``PLUGINS_DIR`` without touching the code.
A module offers only the tools whose services are configured.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import goals, memory, outside, personal, server, speech, web, workspace
from .plugins import load_plugin_tools

MODULES = (speech, memory, goals, personal, outside, web, server, workspace)


@dataclass
class Deps:
    """Services the tools work with. Anything may be ``None``."""

    settings: object
    memory: object = None
    personal: object = None
    workspace: object = None
    tasks: object = None
    monitor: object = None
    yandex: object = None
    delivery: object = None
    telegram: object = None
    fetch_page: object = None
    calendar: object = None
    mailbox: object = None
    goals: object = None
    nodes: object = None
    weather: object = None


def build_tools(deps: Deps) -> list:
    tools = [tool for module in MODULES for tool in module.build(deps)]
    names = {tool.name for tool in tools}
    for tool in load_plugin_tools(getattr(deps.settings, "plugins_dir", ""), deps):
        if tool.name not in names:  # a plugin cannot replace a built-in tool
            names.add(tool.name)
            tools.append(tool)
    return tools
