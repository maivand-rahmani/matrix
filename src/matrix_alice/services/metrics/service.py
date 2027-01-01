"""Request metrics service: recording and summary statistics."""

from __future__ import annotations

import math
import time

from ...observability import log


def _percentile(values, percentile) -> int:
    """Linear-interpolated percentile, rounded to an int (0 for no values)."""
    if not values:
        return 0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return int(round(ordered[0]))
    rank = (len(ordered) - 1) * (float(percentile) / 100.0)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return int(round(ordered[low]))
    weight = rank - low
    value = ordered[low] * (1.0 - weight) + ordered[high] * weight
    return int(round(value))


def _row_ms(row: dict) -> float:
    """Prefer total_ms when positive, otherwise fall back to answer_ms."""
    try:
        total = float(row.get("total_ms") or 0)
    except (TypeError, ValueError):
        total = 0.0
    if total > 0:
        return total
    try:
        return float(row.get("answer_ms") or 0)
    except (TypeError, ValueError):
        return 0.0


def _group_stats(rows: list[dict]) -> dict:
    count = len(rows)
    if not count:
        return {
            "count": 0,
            "errors": 0,
            "avg_ms": 0,
            "p50_ms": 0,
            "p95_ms": 0,
        }
    errors = sum(1 for row in rows if not row.get("ok"))
    values = [_row_ms(row) for row in rows]
    return {
        "count": count,
        "errors": errors,
        "avg_ms": int(round(sum(values) / count)),
        "p50_ms": _percentile(values, 50),
        "p95_ms": _percentile(values, 95),
    }


def _group_by(rows: list[dict], key: str) -> dict:
    buckets: dict[str, list[dict]] = {}
    for row in rows:
        value = row.get(key) or ""
        buckets.setdefault(value, []).append(row)
    return {value: _group_stats(items) for value, items in buckets.items()}


class MetricsService:
    """Records request/answer timings and aggregates windowed summaries."""

    def __init__(self, settings, store):
        self.settings = settings
        self.store = store

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "metrics_enabled", False))

    def record_request(
        self,
        path,
        *,
        user_id="",
        tier="",
        model="",
        inline=False,
        total_ms=0,
        jev_ms=0,
        ok=True,
        detail="",
    ) -> None:
        if not self.enabled or self.store is None:
            return
        try:
            self.store.record(
                "request",
                path=path,
                user_id=user_id,
                tier=tier,
                model=model,
                inline=inline,
                total_ms=total_ms,
                jev_ms=jev_ms,
                ok=ok,
                detail=detail,
            )
        except Exception as exc:
            log("metrics record_request failed", repr(exc))

    def record_answer(
        self,
        path,
        *,
        user_id="",
        tier="",
        model="",
        answer_ms=0,
        ok=True,
        detail="",
    ) -> None:
        if not self.enabled or self.store is None:
            return
        try:
            self.store.record(
                "answer",
                path=path,
                user_id=user_id,
                tier=tier,
                model=model,
                answer_ms=answer_ms,
                ok=ok,
                detail=detail,
            )
        except Exception as exc:
            log("metrics record_answer failed", repr(exc))

    def summary(self, days=7, now=None) -> dict:
        empty = {
            "total": 0,
            "errors": 0,
            "by_path": {},
            "by_tier": {},
            "by_model": {},
        }
        if self.store is None:
            return empty
        try:
            days = max(1, int(days))
        except (TypeError, ValueError):
            days = 7
        if now is None:
            now = time.time()
        try:
            now = float(now)
        except (TypeError, ValueError):
            now = time.time()
        since = now - days * 86400.0
        try:
            rows = list(self.store.rows_since(since))
        except Exception as exc:
            log("metrics summary failed", repr(exc))
            return empty
        rows = [row for row in rows if float(row.get("ts") or 0.0) <= now]
        return {
            "total": len(rows),
            "errors": sum(1 for row in rows if not row.get("ok")),
            "by_path": _group_by(rows, "path"),
            "by_tier": _group_by(rows, "tier"),
            "by_model": _group_by(rows, "model"),
        }

    def recent(self, limit=20) -> list[dict]:
        if self.store is None:
            return []
        try:
            return self.store.recent(limit)
        except Exception as exc:
            log("metrics recent failed", repr(exc))
            return []
