"""What Matrix may do on its own (pure rules).

The level and the limits are the user's. The model never changes them and
never approves its own step.
"""

from __future__ import annotations

OFF = "off"  # nothing in the background
OBSERVE = "observe"  # plans and reports, runs nothing
ASSIST = "assist"  # runs steps that only read; asks for the rest
ACT = "act"  # also runs ordinary server and device work
AUTONOMY_LEVELS = (OFF, OBSERVE, ASSIST, ACT)
DEFAULT_AUTONOMY = ASSIST

LIMIT_DEFAULTS = {
    "background_tokens_day": 2_000_000,
    "cost_usd_day": 0.0,  # 0: no money limit
    "steps_day": 60,
    "parallel_steps": 2,
    "step_minutes": 60,
}

# How much a step can change the world.
EFFECT_NONE = "none"  # thinking, asking, waiting
EFFECT_READ = "read"  # looking things up
EFFECT_CHANGE = "change"  # work on a server or a device

RUN = "run"
ASK = "ask"
HOLD = "hold"


def decide(level: str, effect: str, *, destructive: bool = False, tainted: bool = False) -> str:
    """Whether a step runs now, waits for the user's yes, or is not run at all.

    ``tainted`` means the step was planned after reading somebody else's text,
    so anything it changes needs the user's own yes at every level.
    """
    if level in (OFF, OBSERVE):
        return HOLD
    if effect != EFFECT_CHANGE:
        return RUN
    if destructive or tainted or level != ACT:
        return ASK
    return RUN
