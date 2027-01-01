"""Short ways to type a command, turned into the full form before parsing.

Everything else (help, routing to the main server, output) then sees only the
full command, so a shortcut can never behave differently from it.
"""

from __future__ import annotations

import re

from .services.control.catalog import OPERATIONS
from .terminal_help import FIELDS

# The word alone shows the list; followed by an action it changes things.
_LISTS = {
    "task": ["command", "tasks"],
    "tasks": ["command", "tasks"],
    "note": ["command", "notes"],
    "notes": ["command", "notes"],
    "calendar": ["command", "calendar"],
    "weather": ["screen", "weather"],
    "speaker": ["screen", "speaker"],
    "today": ["screen", "today"],
    "plan": ["screen", "plan"],
}
_AREAS = {
    "task": "task", "tasks": "task", "note": "note", "notes": "note", "calendar": "calendar",
    "reminder": "reminder", "weather": "weather", "speaker": "speaker", "job": "job",
    "notify": "notify", "settings": "settings", "watch": "watch",
}

#: What the help shows.
EXAMPLES = (
    ("tasks", "task add Buy milk", "task done 3"),
    ("notes", "note add Wifi is 12345678"),
    ("today", "plan", "weather", "calendar"),
    ("start", "stop"),
)

_KEY_VALUE = re.compile(r"[a-z_]+=")


def required_fields(verb: str) -> list[str]:
    """The fields an action cannot do without, in the order you would say them."""
    spec = FIELDS.get(verb, "")
    spec = spec.split(" and any of")[0]
    spec = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", spec)
    return re.findall(r"(\w+)=", spec)


def _named_fields(words: list[str]) -> list[str]:
    """`task add Buy milk` is `task add text="Buy milk"`."""
    area, action, rest = words[1], words[2], words[3:]
    if action not in OPERATIONS.get(area, ()):
        return words
    fields = required_fields(f"{area}.{action}")
    given, free, options = [], [], []
    position = 0
    while position < len(rest):
        word = rest[position]
        if word.startswith("--"):
            options.append(word)
            if word in ("--port", "--input-json") and position + 1 < len(rest):
                position += 1
                options.append(rest[position])
        elif _KEY_VALUE.match(word):
            given.append(word)
        else:
            free.append(word)
        position += 1
    taken = {word.split("=", 1)[0] for word in given}
    missing = [name for name in fields if name not in taken]
    if not free or not missing or "--input-json" in options:
        return words
    # One word each; the last field takes whatever is left, spaces and all.
    named = [f"{name}={word}" for name, word in zip(missing[:-1], free)]
    remainder = free[len(named):]
    if remainder:
        named.append(f"{missing[len(named)]}={' '.join(remainder)}")
    return ["control", area, action, *given, *named, *options]


def _global_options_first(words: list[str]) -> list[str]:
    """`matrix doctor --local` means the same as `matrix --local doctor`."""
    front, rest = [], []
    position = 0
    while position < len(words):
        word = words[position]
        if word == "--":
            rest.extend(words[position:])
            break
        if word == "--local":
            front.append(word)
        elif word == "--env-file" and position + 1 < len(words):
            front += [word, words[position + 1]]
            position += 1
        elif word.startswith("--env-file="):
            front.append(word)
        else:
            rest.append(word)
        position += 1
    return front + rest


def _command_at(words: list[str]) -> int:
    position = 0
    while position < len(words) and words[position].startswith("-"):
        position += 2 if words[position] == "--env-file" else 1
    return position


def expand(words: list[str], commands: set[str]) -> list[str]:
    """The full command for what was typed; ``commands`` are the real ones."""
    words = _global_options_first(words)
    at = _command_at(words)
    before, words = words[:at], words[at:]
    if not words:
        return before
    name, rest = words[0], words[1:]
    if name == "help" and rest and rest[0] in commands | set(_AREAS) | set(_LISTS):
        return expand([*before, *rest, "--help"], commands)
    if name in ("start", "stop"):
        return [*before, "runtime", name, *rest]
    if name == "remind" and rest and not rest[0].startswith("-"):
        name, rest = "reminder", ["add", *rest]
        words = [name, *rest]
    if name in _AREAS or name in _LISTS:
        area = _AREAS.get(name)
        actions = OPERATIONS.get(area, ()) if area else ()
        if rest and rest[0] in actions:
            words = _named_fields(["control", area, *rest])
        elif area and rest[:1] in (["-h"], ["--help"]):
            words = ["control", area, *rest]
        elif name in _LISTS and all(word.startswith("-") or word.isdigit() for word in rest):
            kind, target = _LISTS[name]
            # `command` reads everything after the name as its words, options too.
            words = [kind, *rest, target] if kind == "command" else [kind, target, *rest]
        elif area:
            # A wrong or missing action: the parser lists the right ones.
            words = ["control", area, *rest]
    elif name == "control" and len(rest) > 1:
        words = _named_fields(words)
    return before + words
