"""A goal, its steps and which of them can move."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..autonomy import EFFECT_CHANGE, EFFECT_NONE, EFFECT_READ
from ..safety.risk import evaluate_risk

GOAL_ACTIVE = "active"
GOAL_PAUSED = "paused"
GOAL_COMPLETED = "completed"
GOAL_CANCELLED = "cancelled"

# Kinds of step.
THINK = "think"  # reason about what is already known
RESEARCH = "research"  # look things up with reading tools
SERVER = "server"  # work for the agent executor on the server
NODE = "node"  # an action on one of the user's devices
ASK = "ask"  # a question for the user
WAIT = "wait"  # until an event or a time
STEP_KINDS = (THINK, RESEARCH, SERVER, NODE, ASK, WAIT)

STEP_PENDING = "pending"
STEP_APPROVAL = "approval"  # waits for the user's yes
STEP_RUNNING = "running"
STEP_WAITING = "waiting"  # for an answer, an event or a device
STEP_DONE = "done"
STEP_FAILED = "failed"
STEP_SKIPPED = "skipped"
_CLOSED = (STEP_DONE, STEP_FAILED, STEP_SKIPPED)

# Node capabilities that only look.
READING_CAPABILITIES = ("system.info", "files.read")


@dataclass
class Goal:
    id: int
    user_id: str
    title: str
    description: str = ""
    criteria: list = field(default_factory=list)
    status: str = GOAL_ACTIVE
    priority: int = 2  # 1 high, 3 low
    deadline: str = ""  # YYYY-MM-DD
    autonomy: str = ""  # "" follows the global level
    summary: str = ""
    tainted: bool = False  # somebody else's text has informed it
    next_wake_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0


@dataclass
class Step:
    id: int = 0
    goal_id: int = 0
    number: int = 0
    title: str = ""
    instructions: str = ""
    kind: str = THINK
    after: list = field(default_factory=list)  # numbers of earlier steps
    status: str = STEP_PENDING
    result: str = ""
    destructive: bool = False
    tainted: bool = False
    approved: bool = False
    wait_for: str = ""  # event pattern, or "time:<timestamp>"
    capability: str = ""  # for a node step
    node: str = ""  # a device the user or the plan asked for
    ref: str = ""  # "task:<n>" or "job:<id>" while something runs it
    attempts: int = 0
    created_at: float = 0.0
    finished_at: float = 0.0


def is_open(step: Step) -> bool:
    return step.status not in _CLOSED


def effect_of(step: Step) -> str:
    if step.kind in (THINK, ASK, WAIT):
        return EFFECT_NONE
    if step.kind == RESEARCH:
        return EFFECT_READ
    if step.kind == NODE and step.capability in READING_CAPABILITIES:
        return EFFECT_READ
    return EFFECT_CHANGE


def is_destructive(step: Step) -> bool:
    return step.destructive or evaluate_risk(f"{step.title}. {step.instructions}").risky


def ready_steps(steps: list) -> list:
    """Pending steps whose earlier steps are all settled well."""
    status = {s.number: s.status for s in steps}
    return [
        s
        for s in sorted(steps, key=lambda s: s.number)
        if s.status == STEP_PENDING
        and all(status.get(n) in (STEP_DONE, STEP_SKIPPED) for n in s.after)
    ]


def stranded_steps(steps: list) -> list:
    """Pending steps that can never run because an earlier one failed."""
    status = {s.number: s.status for s in steps}
    return [
        s
        for s in steps
        if s.status == STEP_PENDING and any(status.get(n) == STEP_FAILED for n in s.after)
    ]


def progress(steps: list) -> tuple[int, int]:
    return sum(s.status == STEP_DONE for s in steps), sum(s.status != STEP_SKIPPED for s in steps)
