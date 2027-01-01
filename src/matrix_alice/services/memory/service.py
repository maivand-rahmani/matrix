"""Long-term memory orchestration: facts, transcript, context and summaries."""

from __future__ import annotations

import time

from ...core.memory.knowledge import CONFIRMED, KINDS, TRUST_LEVELS, labelled
from ...core.memory import (
    auto_profile_facts,
    extractive_summary,
    format_context,
    is_expired,
    score_entries,
)
from ...observability import log


class MemoryService:
    """High-level memory API used by the conversation service and web layer."""

    def __init__(self, settings, store, summarizer=None, identity=None):
        self.settings = settings
        self.store = store
        # Optional callable(messages: list[dict]) -> str injected by bootstrap.
        self.summarizer = summarizer
        self.identity = identity

    def _uid(self, user_id):
        if not user_id or self.identity is None:
            return user_id
        for name in ("resolve", "resolve_canonical_id", "canonical_user_id"):
            resolver = getattr(self.identity, name, None)
            if callable(resolver):
                try:
                    resolved = resolver(user_id)
                except Exception:
                    return user_id
                return str(resolved or user_id)
        return user_id

    @property
    def available(self) -> bool:
        return bool(getattr(self.settings, "memory_enabled", False))

    @property
    def enabled(self) -> bool:
        return self.available

    def _int_setting(self, name: str, default: int) -> int:
        try:
            return int(getattr(self.settings, name, default))
        except (TypeError, ValueError):
            return default

    def _half_life_days(self) -> float:
        try:
            value = float(
                getattr(self.settings, "memory_relevance_decay_days", 30.0)
            )
        except (TypeError, ValueError):
            value = 30.0
        return value if value > 0 else 30.0

    def _retrieval_enabled(self) -> bool:
        return bool(getattr(self.settings, "memory_retrieval_enabled", True))

    # -- facts ---------------------------------------------------------

    def remember(
        self,
        user_id,
        text,
        importance=1.0,
        expires_at=None,
        source="",
    ) -> int:
        if not self.available:
            return 0
        user_id = self._uid(user_id)
        content = " ".join(str(text or "").split())
        if not content:
            return 0
        if len(content) > 500:
            content = content[:500].rstrip()
        return self.store.add_fact(
            user_id,
            content,
            kind="fact",
            importance=importance,
            expires_at=expires_at,
            source=source,
        )

    def forget(self, user_id, query=None) -> int:
        user_id = self._uid(user_id)
        needle = (query or "").strip()
        if not needle:
            try:
                deleted = len(
                    self.store.list_facts(
                        user_id, limit=1_000_000, include_expired=True
                    )
                )
            except TypeError:
                deleted = len(self.store.list_facts(user_id, limit=1_000_000))
            self.store.clear_facts(user_id)
            return deleted
        return self.store.delete_facts_matching(user_id, needle)

    def facts_text(self, user_id) -> str:
        user_id = self._uid(user_id)
        facts = self.store.list_facts(user_id, limit=50)
        lines = [
            f"{index}. {labelled(fact)}"
            for index, fact in enumerate(
                (f for f in facts if f.get("kind") != "note"), start=1
            )
            if fact.get("content")
        ]
        return "\n".join(lines)

    # -- knowledge --------------------------------------------------------

    def observe(self, user_id, content, *, kind="observation", trust="inferred",
                subject="", importance=1.0, status="active") -> int:
        """Keep something learned; only the user's own "remember" is confirmed."""
        if not self.available or kind not in KINDS or trust not in TRUST_LEVELS:
            return 0
        content = " ".join(str(content or "").split())[:500]
        if not content or not user_id:
            return 0
        return self.store.add_fact(
            self._uid(user_id), content, kind=kind, trust=trust, subject=subject,
            importance=importance, status=status,
        )

    def knowledge(self, user_id, kinds=(), limit=30) -> list[dict]:
        if not self.available:
            return []
        rows = self.store.list_facts(self._uid(user_id), limit=500)
        return [r for r in rows if not kinds or r.get("kind") in kinds][:limit]

    def confirm(self, user_id, fact_id) -> bool:
        return self.store.mark_fact(self._uid(user_id), fact_id, trust=CONFIRMED, status="active")

    def supersede(self, user_id, old_id, new_id) -> bool:
        return self.store.mark_fact(self._uid(user_id), old_id, status="superseded", superseded_by=new_id)

    def delete(self, user_id, fact_id) -> bool:
        return self.store.delete_fact(self._uid(user_id), fact_id)

    def search_facts(self, user_id, query, limit=5) -> list[dict]:
        if not self.available:
            return []
        user_id = self._uid(user_id)
        search = getattr(self.store, "search_facts", None)
        if not callable(search):
            return []
        return search(user_id, query, limit=limit)

    def observe_user_text(self, user_id, text) -> list[str]:
        if not self.available:
            return []
        if not getattr(self.settings, "memory_auto_profile", False):
            return []
        user_id = self._uid(user_id)
        added: list[str] = []
        for fact in auto_profile_facts(text):
            if self.store.add_fact(user_id, fact, kind="profile"):
                added.append(fact)
        return added

    # -- transcript ----------------------------------------------------

    def record_turn(self, user_id, role, content, transport="yandex") -> int:
        if not self.available:
            return 0
        user_id = self._uid(user_id)
        text = str(content or "").strip()
        if not text:
            return 0
        row_id = self.store.add_transcript(
            user_id, role, text, transport=transport
        )
        self._prune_transcript(user_id)
        return row_id

    def _prune_transcript(self, user_id) -> int:
        max_messages = self._int_setting(
            "memory_transcript_max_messages", 1000
        )
        max_age_days = self._int_setting(
            "memory_transcript_max_age_days", 180
        )
        if max_messages <= 0 and max_age_days <= 0:
            return 0
        prune = getattr(self.store, "prune_transcript", None)
        if not callable(prune):
            return 0
        try:
            return int(
                prune(
                    user_id,
                    max_messages=max_messages if max_messages > 0 else None,
                    max_age_days=max_age_days if max_age_days > 0 else None,
                )
                or 0
            )
        except Exception as exc:
            log("memory transcript prune failed", exc)
            return 0

    def record_exchange(
        self, user_id, user_text, assistant_text, transport="yandex"
    ):
        user_id = self._uid(user_id)
        self.record_turn(user_id, "user", user_text, transport=transport)
        self.observe_user_text(user_id, user_text)
        self.record_turn(
            user_id, "assistant", assistant_text, transport=transport
        )

    # -- context and history -------------------------------------------

    def recent_messages(self, user_id, limit=12, since=0.0) -> list[dict]:
        """Latest transcript turns as chat messages, oldest first."""
        if not self.available:
            return []
        rows = self.store.recent_transcript(self._uid(user_id), limit=limit)
        return [
            {"role": row["role"], "content": row["content"]}
            for row in rows
            if row.get("role") in ("user", "assistant")
            and row.get("content")
            and float(row.get("ts") or 0.0) > float(since or 0.0)
        ]

    def _rank_facts(self, user_id, query, limit, now):
        candidates = self.store.list_facts(
            user_id, limit=max(limit * 8, 200)
        )
        active = [
            fact
            for fact in candidates
            if fact.get("content") and not is_expired(fact, now)
        ]
        if not self._retrieval_enabled():
            ranked_entries = active
        else:
            scored = score_entries(
                query or "",
                active,
                now=now,
                half_life_days=self._half_life_days(),
            )
            adjusted = []
            for score, entry in scored:
                if entry.get("kind") == "profile":
                    score += 0.35
                adjusted.append((score, entry))
            adjusted.sort(
                key=lambda item: (
                    -item[0],
                    -float(item[1].get("created_at") or 0.0),
                    -int(item[1].get("id") or 0),
                    str(item[1].get("content") or ""),
                )
            )
            ranked_entries = [entry for _score, entry in adjusted]

        deduped = []
        seen: set[str] = set()
        for entry in ranked_entries:
            normalized = " ".join(
                str(entry.get("content") or "").lower().split()
            )
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            deduped.append(entry)
            if len(deduped) >= limit:
                break
        return deduped

    def _rank_summaries(self, user_id, query, limit, now):
        summaries = self.store.list_summaries(user_id, limit=max(limit * 5, 20))
        summaries = [item for item in summaries if item.get("content")]
        if not summaries or not self._retrieval_enabled():
            return summaries[:limit]
        scored = score_entries(
            query or "",
            summaries,
            now=now,
            half_life_days=self._half_life_days(),
        )
        return [entry for _score, entry in scored[:limit]]

    def _matched_transcript(self, user_id, query, now):
        needle = str(query or "").strip()
        if not needle:
            return []
        if not self._retrieval_enabled():
            return self.store.search_transcript(user_id, needle, limit=2)
        candidates = self.store.search_transcript(user_id, needle, limit=10)
        if not candidates:
            return []
        scored = score_entries(
            needle,
            candidates,
            now=now,
            half_life_days=self._half_life_days(),
        )
        return [entry for _score, entry in scored[:2]]

    def _context_char_budget(self):
        raw = getattr(self.settings, "memory_context_chars", None)
        if raw is None:
            raw = getattr(self.settings, "memory_context_budget_chars", None)
        if raw is None:
            return 1200
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 1200

    def context_text(self, user_id, query="") -> str:
        if not self.available:
            return ""
        user_id = self._uid(user_id)
        limit = self._int_setting("memory_context_limit", 0)
        if limit <= 0:
            return ""
        budget = self._context_char_budget()
        if budget <= 0:
            return ""
        now = time.time()
        needle = str(query or "").strip()
        # The agent's own notes are listed apart, so they never pose as facts.
        facts = self._rank_facts(user_id, needle, limit, now)
        facts = [dict(fact, content=labelled(fact)) for fact in facts]
        summaries = self._rank_summaries(user_id, needle, min(limit, 3), now)
        matched = self._matched_transcript(user_id, needle, now)
        context = format_context(
            facts, summaries, matched, limit, max_chars=budget
        )
        if context and facts:
            use = getattr(self.store, "use_facts", None)
            if callable(use):
                ids = [
                    int(fact.get("id") or 0)
                    for fact in facts
                    if int(fact.get("id") or 0) > 0
                ]
                if ids:
                    try:
                        use(ids, used_at=now)
                    except Exception as exc:
                        log("memory use_facts failed", exc)
        return context

    def find_history(self, user_id, query) -> list[dict]:
        if not self.available:
            return []
        user_id = self._uid(user_id)
        needle = (query or "").strip()
        if not needle:
            return []
        limit = self._int_setting("memory_history_limit", 8)
        if limit <= 0:
            return []
        return self.store.search_transcript(user_id, needle, limit=limit)

    # -- summaries -----------------------------------------------------

    def _summary_coverage_id(self, user_id) -> int:
        getter = getattr(self.store, "get_summary_coverage", None)
        if callable(getter):
            coverage = getter(user_id) or {}
            return int(coverage.get("last_transcript_id") or 0)
        summaries = self.store.list_summaries(user_id, limit=1000)
        return max(
            (int(item.get("to_transcript_id") or 0) for item in summaries),
            default=0,
        )

    def _count_unsummarized(self, user_id, after_id) -> int:
        counter = getattr(self.store, "count_transcript_after", None)
        if callable(counter):
            return int(counter(user_id, after_id) or 0)
        return max(0, self.store.count_transcript(user_id) - int(after_id or 0))

    def _fetch_unsummarized(self, user_id, after_id, limit):
        fetch = getattr(self.store, "transcript_after", None)
        if callable(fetch):
            return fetch(user_id, after_id, limit=limit)
        entries = self.store.recent_transcript(user_id, limit=limit)
        return [
            entry for entry in entries if int(entry.get("id") or 0) > after_id
        ]

    def summarize_if_needed(self, user_id):
        if not self.available:
            return None
        user_id = self._uid(user_id)
        if not getattr(self.settings, "memory_summary_enabled", False):
            return None
        every = self._int_setting("memory_summary_every", 0)
        if every <= 0:
            return None
        try:
            coverage_id = self._summary_coverage_id(user_id)
            pending = self._count_unsummarized(user_id, coverage_id)
            if pending < every:
                return None
            fetch_limit = max(every, min(max(every * 4, 40), 200))
            entries = self._fetch_unsummarized(
                user_id, coverage_id, fetch_limit
            )
            if not entries:
                return None

            if self.summarizer is not None:
                messages = [
                    {
                        "role": entry.get("role", "user"),
                        "content": entry.get("content", ""),
                    }
                    for entry in entries
                    if entry.get("content")
                ]
                try:
                    text = self.summarizer(messages)
                except Exception as exc:
                    log("memory summarizer failed", exc)
                    text = extractive_summary(entries)
            else:
                text = extractive_summary(entries)

            text = " ".join(str(text or "").split())
            if not text:
                return None
            if len(text) > 1000:
                text = text[:1000].rstrip()
            from_id = int(entries[0].get("id") or 0)
            to_id = int(entries[-1].get("id") or 0)
            self.store.add_summary(
                user_id,
                text,
                from_transcript_id=from_id,
                to_transcript_id=to_id,
                message_count=len(entries),
            )
            return text
        except Exception as exc:
            log("memory summarize failed", exc)
            return None

    # -- lifecycle / diagnostics ---------------------------------------

    def prune(self, user_id=None, now=None) -> dict:
        """Enforce transcript retention and drop expired facts."""
        now_ts = time.time() if now is None else float(now)
        if user_id is not None:
            user_id = self._uid(user_id)
        max_messages = self._int_setting(
            "memory_transcript_max_messages", 1000
        )
        max_age_days = self._int_setting(
            "memory_transcript_max_age_days", 180
        )
        transcript_pruned = 0
        prune = getattr(self.store, "prune_transcript", None)
        if callable(prune) and (max_messages > 0 or max_age_days > 0):
            transcript_pruned = int(
                prune(
                    user_id,
                    max_messages=max_messages if max_messages > 0 else None,
                    max_age_days=max_age_days if max_age_days > 0 else None,
                    now=now_ts,
                )
                or 0
            )
        facts_expired = 0
        expire = getattr(self.store, "expire_facts", None)
        if callable(expire):
            try:
                facts_expired = int(
                    expire(user_id=user_id, now=now_ts) or 0
                )
            except TypeError:
                facts_expired = int(expire(now=now_ts) or 0)
        return {
            "transcript_pruned": transcript_pruned,
            "pruned": transcript_pruned,
            "facts_expired": facts_expired,
        }

    def run_maintenance(self, user_id=None, now=None) -> dict:
        return self.prune(user_id=user_id, now=now)

    def stats(self, user_id=None) -> dict:
        if user_id is not None:
            user_id = self._uid(user_id)
        getter = getattr(self.store, "stats", None)
        result = {}
        if callable(getter):
            try:
                result = dict(getter(user_id) or {})
            except TypeError:
                result = dict(getter() or {})
        result.setdefault("enabled", self.available)
        result.setdefault(
            "context_limit", self._int_setting("memory_context_limit", 0)
        )
        result.setdefault(
            "history_limit", self._int_setting("memory_history_limit", 8)
        )
        result.setdefault(
            "transcript_max_messages",
            self._int_setting("memory_transcript_max_messages", 1000),
        )
        result.setdefault(
            "summary_every", self._int_setting("memory_summary_every", 0)
        )
        return result
