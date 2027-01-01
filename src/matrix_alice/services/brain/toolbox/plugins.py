"""Load the user's own tools from a folder of Python files."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from ....observability import log


def load_plugin_tools(folder: str, deps) -> list:
    """Import each ``*.py`` file and collect what its ``build(deps)`` returns."""
    if not str(folder or "").strip():
        return []
    tools: list = []
    for path in sorted(Path(folder).glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(
                f"matrix_alice_plugin_{path.stem}", path
            )
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            tools.extend(module.build(deps))
        except Exception as exc:
            log("plugin failed to load", path.name, repr(exc))
    return tools
