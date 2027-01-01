"""Every internal process that calls a model, and how its model is chosen.

A role without its own setting follows its parent, so one model is enough to
start and any process can be moved elsewhere on its own.
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import BILLING_PAID, KIND_OPENCODE, ModelRef, Provider, parse_ref


@dataclass(frozen=True)
class Role:
    name: str
    title_ru: str
    title_en: str
    parent: str = ""
    needs_tools: bool = False
    effort: str = ""  # default reasoning effort, "" follows the parent


ROLES: dict[str, Role] = {
    role.name: role
    for role in (
        Role("dialogue", "Диалог", "Dialogue", needs_tools=True, effort="low"),
        Role("tools", "Шаги с инструментами", "Tool follow-ups", "dialogue", True),
        Role("reasoning", "Сложные рассуждения", "Deep reasoning", "dialogue", effort="high"),
        Role("planning", "Планирование целей", "Goal planning", "reasoning"),
        Role("autonomy", "Решения по целям", "Goal decisions", "planning"),
        Role("research", "Сбор информации для целей", "Research steps", "dialogue", True),
        Role("watch", "Фоновые проверки", "Background checks", "dialogue", True),
        Role("triage", "Разбор событий", "Event triage", "watch"),
        Role("summary", "Резюме разговоров", "Summaries", "dialogue", effort="low"),
        Role("memory", "Память", "Memory", "summary"),
        Role("agent", "Задачи агента (OpenCode)", "Agent tasks"),
        Role("vision", "Изображения", "Images"),
        Role("stt", "Распознавание речи", "Speech to text"),
        Role("tts", "Синтез речи", "Text to speech"),
    )
}

# These do nothing until the user picks a model for them.
OPTIONAL_ROLES = ("agent", "vision", "stt", "tts")


@dataclass(frozen=True)
class RoleChoice:
    """The settled answer for one role."""

    model: str = ""  # "provider/model" or a bare model id
    effort: str = ""
    max_tokens: int = 0
    fallback: tuple = ()


def _chain(name: str) -> list[str]:
    chain = []
    while name and name in ROLES and name not in chain:
        chain.append(name)
        name = ROLES[name].parent
    return chain


def resolve_choice(name: str, configured: dict, defaults: dict) -> RoleChoice:
    """Merge a role's own setting with its parents' and the built-in defaults.

    What the user set anywhere up the chain beats every built-in default, and
    a role's own default beats its parent's.
    """
    layers = [configured.get(step) or {} for step in _chain(name)]
    layers += [defaults.get(step) or {} for step in _chain(name)]

    def first(key, empty):
        for layer in layers:
            value = layer.get(key)
            if value:
                return value
        return empty

    return RoleChoice(
        model=str(first("model", "")),
        effort=str(first("effort", "")),
        max_tokens=int(first("max_tokens", 0)),
        fallback=tuple(first("fallback", ())),
    )


@dataclass(frozen=True)
class Candidate:
    provider: Provider
    ref: ModelRef


def plan_candidates(
    choice: RoleChoice,
    providers: dict,
    *,
    default_provider: str,
    usable=lambda provider: True,
    needs_tools: bool = False,
    allow_paid_fallback: bool = False,
) -> list[Candidate]:
    """The models to try, in order.

    A fallback never moves from something already paid for (a subscription, a
    local model) to a per-token paid one unless the user allowed it.
    """
    found: list[Candidate] = []
    first_billing = None
    for text in (choice.model, *choice.fallback):
        ref = parse_ref(text, providers, default_provider)
        if ref is None:
            continue
        provider = providers.get(ref.provider)
        if first_billing is None and provider is not None:
            first_billing = provider.billing
        if provider is None or not provider.enabled or not usable(provider):
            continue
        if needs_tools and provider.kind == KIND_OPENCODE:
            continue
        if (
            provider.billing == BILLING_PAID
            and first_billing != BILLING_PAID
            and not allow_paid_fallback
        ):
            continue
        candidate = Candidate(provider, ref)
        if candidate not in found:
            found.append(candidate)
    return found
