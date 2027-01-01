"""Read what a model proposed for a goal, and keep only what makes sense."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .models import ASK, NODE, STEP_KINDS, THINK, WAIT, Step

MAX_STEPS_AT_ONCE = 12
MAX_CRITERIA = 8


@dataclass
class Plan:
    criteria: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    summary: str = ""


@dataclass
class Review:
    done: bool = False
    criteria_met: list = field(default_factory=list)
    summary: str = ""
    steps: list = field(default_factory=list)
    drop: list = field(default_factory=list)  # step numbers no longer needed
    question: str = ""
    next_check_hours: float = 24.0


def _json_object(text: str) -> dict | None:
    value = str(text or "")
    start, end = value.find("{"), value.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(value[start : end + 1])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _line(value, limit: int) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def parse_steps(items, first_number: int) -> list:
    """New steps, numbered from ``first_number``; they may only follow earlier ones."""
    steps: list[Step] = []
    renumber: dict[int, int] = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or len(steps) >= MAX_STEPS_AT_ONCE:
            continue
        title = _line(item.get("title"), 160)
        instructions = _line(item.get("do") or item.get("instructions"), 1500) or title
        if not title:
            continue
        number = first_number + len(steps)
        renumber[_int(item.get("n")) or number] = number
        after = []
        for raw in item.get("after") or []:
            earlier = renumber.get(_int(raw), _int(raw))
            if 0 < earlier < number and earlier not in after:
                after.append(earlier)
        kind = str(item.get("kind") or THINK)
        step = Step(
            number=number,
            title=title,
            instructions=instructions,
            kind=kind if kind in STEP_KINDS else THINK,
            after=after,
            destructive=item.get("destructive") is True,
        )
        if step.kind == WAIT:
            step.wait_for = _line(item.get("wait_for"), 200)
            if not step.wait_for:
                step.kind = ASK
        if step.kind == NODE:
            step.capability = _line(item.get("capability"), 60) or "shell"
            step.node = _line(item.get("node"), 60)
        steps.append(step)
    return steps


def parse_plan(text: str) -> Plan | None:
    data = _json_object(text)
    if data is None:
        return None
    steps = parse_steps(data.get("steps"), 1)
    if not steps:
        return None
    criteria = [_line(c, 200) for c in data.get("criteria") or [] if str(c).strip()]
    return Plan(criteria[:MAX_CRITERIA], steps, _line(data.get("summary"), 600))


def parse_review(text: str, next_number: int) -> Review | None:
    data = _json_object(text)
    if data is None:
        return None
    try:
        hours = float(data.get("next_check_hours") or 24)
    except (TypeError, ValueError):
        hours = 24.0
    return Review(
        done=data.get("done") is True,
        criteria_met=[c is True for c in data.get("criteria_met") or []],
        summary=_line(data.get("summary"), 800),
        steps=parse_steps(data.get("new_steps"), next_number),
        drop=[_int(n) for n in data.get("drop") or [] if _int(n) > 0],
        question=_line(data.get("question"), 500),
        next_check_hours=min(168.0, max(1.0, hours)),
    )
