"""Daily limits on background work and on money."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Budget:
    background_tokens_day: int = 0  # 0: no limit
    cost_usd_day: float = 0.0  # 0: no limit; counts only models with a price


@dataclass(frozen=True)
class UsageTotals:
    background_tokens: int = 0
    cost_usd: float = 0.0


def cost_of(input_tokens: int, output_tokens: int, price) -> float | None:
    """``price`` is ``(input, output)`` USD per million tokens, or ``None``."""
    if not price or price[0] is None or price[1] is None:
        return None
    return (input_tokens * float(price[0]) + output_tokens * float(price[1])) / 1e6


def check_budget(budget: Budget, totals: UsageTotals, *, background: bool, paid: bool) -> str:
    """Why the call may not be made now, or ``""``."""
    if background and budget.background_tokens_day:
        if totals.background_tokens >= budget.background_tokens_day:
            return "дневной лимит токенов фоновой работы исчерпан"
    if paid and budget.cost_usd_day and totals.cost_usd >= budget.cost_usd_day:
        return "дневной лимит расходов исчерпан"
    return ""
