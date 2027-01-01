"""Model and thinking policy: choose a model per task tier.

Tiers are intentionally small and explicit:
- quick: fast chat, short status checks, trivial facts;
- standard: normal tasks, lookups, small code changes;
- deep: complex multi-step work, debugging, architecture, long analysis.
"""

from __future__ import annotations

from dataclasses import dataclass

TIER_QUICK = "quick"
TIER_STANDARD = "standard"
TIER_DEEP = "deep"
TIERS = (TIER_QUICK, TIER_STANDARD, TIER_DEEP)


@dataclass(frozen=True)
class AgentModel:
    """OpenCode model reference with an optional reasoning variant."""

    provider: str
    model: str
    variant: str = ""

    @property
    def key(self) -> str:
        suffix = f"/{self.variant}" if self.variant else ""
        return f"{self.provider}/{self.model}{suffix}"


@dataclass(frozen=True)
class DirectModel:
    """Model and reasoning effort for the direct OpenCode Go path."""

    model: str
    reasoning_effort: str = ""

    @property
    def key(self) -> str:
        suffix = f"/{self.reasoning_effort}" if self.reasoning_effort else ""
        return f"{self.model}{suffix}"


def decision_tier(decision) -> str:
    """Return a valid tier, with a deterministic fallback for old decisions."""
    decision = decision or {}
    tier = decision.get("tier")
    if tier in TIERS:
        return tier
    ack = decision.get("ack")
    if ack == "ack_long":
        return TIER_DEEP
    if ack in ("ack_check", "ack_chat") or decision.get("intent") == "smalltalk":
        return TIER_QUICK
    if decision.get("route") == "web" or ack == "ack_research":
        return TIER_STANDARD
    return TIER_STANDARD


def choose_direct_model(decision, settings, override=None) -> DirectModel:
    """Pick the direct-answer model/effort for the classified tier.

    ``override`` (a :class:`DirectModel` or a parsed override) replaces the
    tier-policy choice when explicitly configured.
    """
    if override is not None:
        if isinstance(override, DirectModel):
            return override
        key = getattr(override, "key", None)
        if isinstance(key, str) and key:
            model, _, effort = key.partition("/")
            return DirectModel(model, effort)
        raw = str(override or "").strip()
        if raw:
            model, _, effort = raw.partition("/")
            return DirectModel(model.strip(), effort.strip())
    tier = decision_tier(decision)
    if tier == TIER_DEEP and settings.direct_deep_model:
        return DirectModel(
            settings.direct_deep_model,
            (settings.direct_deep_reasoning_effort or "").strip(),
        )
    return DirectModel(
        settings.opencode_go_model,
        (settings.direct_reasoning_effort or "").strip(),
    )


def choose_agent_model(decision, settings, override=None):
    """Pick the OpenCode agent model/variant for the classified tier."""
    if override is not None:
        if isinstance(override, AgentModel):
            return override
        key = getattr(override, "key", None)
        if isinstance(key, str) and key:
            parts = key.split("/")
            if len(parts) >= 2 and parts[0] and parts[1]:
                return AgentModel(
                    parts[0], parts[1], parts[2] if len(parts) > 2 else ""
                )
        raw = str(override or "").strip()
        if raw:
            parts = raw.split("/")
            if len(parts) >= 2 and parts[0] and parts[1]:
                return AgentModel(
                    parts[0], parts[1], parts[2] if len(parts) > 2 else ""
                )
    provider = (getattr(settings, "agent_model_provider", "") or "").strip()
    if not provider:
        return None
    tier = decision_tier(decision)
    if tier == TIER_QUICK:
        model = settings.agent_model_quick
        variant = settings.agent_variant_quick
    elif tier == TIER_DEEP:
        model = settings.agent_model_deep
        variant = settings.agent_variant_deep
    else:
        model = settings.agent_model_standard
        variant = settings.agent_variant_standard
    model = (model or "").strip()
    if not model:
        return None
    return AgentModel(provider, model, (variant or "").strip())
