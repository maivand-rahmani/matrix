"""Learn from conversations in the background and keep the memory tidy."""

from __future__ import annotations

import time

from ...core.memory.knowledge import (
    CONFIRMED,
    DISPUTED,
    EXTERNAL,
    INFERRED,
    can_replace,
    near_duplicates,
    own_words,
    parse_extraction,
)
from ...observability import log

EXTRACT_AFTER = 6  # new messages of the user's own
BATCH = 40
STALE_DAYS = 120

_SYSTEM = (
    "Ты ведёшь память личного агента. Из новых реплик пользователя выпиши только "
    "то, что пригодится позже: факты о нём (fact), события (episode), как он "
    "любит работать (procedure), состояние проектов и решения (project), свои "
    "осторожные выводы (observation). Не выписывай одноразовые просьбы, пароли, "
    "ключи, номера карт и документов. trust: observed, если он сам это сказал; "
    "inferred, если это твой вывод. Если новое заменяет старую запись, укажи её "
    'номер в replaces. Ответь только JSON: {"items": [{"kind": "...", "content": '
    '"одно предложение", "trust": "observed", "subject": "проект или тема", '
    '"importance": 1.0, "replaces": 0}]}'
)


class MemoryIntelligence:
    def __init__(self, memory, model, *, state=None, clock=time.time):
        self.memory = memory
        self.model = model  # the memory role
        self.state = state
        self.clock = clock

    def _mark(self, user_id) -> int:
        raw = None
        if self.state is not None:
            raw = self.state.get_state(f"memory:seen:{user_id}")
        try:
            return int(raw or 0)
        except ValueError:
            return 0

    def extract(self, user_id: str) -> int:
        """Learn from the messages not looked at yet. Returns how many were kept."""
        if not self.memory.available or not self.model.available:
            return 0
        store = self.memory.store
        rows = store.transcript_after(user_id, self._mark(user_id), limit=BATCH)
        said = [own_words(r["content"]) for r in rows if r.get("role") == "user"]
        said = [s[:600] for s in said if s]
        if len(said) < EXTRACT_AFTER:
            return 0
        known = self.memory.knowledge(user_id, limit=60)
        listing = "\n".join(f"{k['id']}. [{k['kind']}] {k['content'][:200]}" for k in known)
        answer = self.model.chat(
            [
                {"role": "system", "content": _SYSTEM},
                {"role": "user", "content": f"Уже известно:\n{listing or '-'}\n\nНовые реплики:\n"
                 + "\n".join(f"- {s}" for s in said)},
            ],
            session_id="matrix-memory",
        )
        kept = self.apply(user_id, parse_extraction(answer), known)
        if self.state is not None:
            self.state.set_state(f"memory:seen:{user_id}", str(rows[-1]["id"]))
        return kept

    def apply(self, user_id: str, proposed: list, known: list) -> int:
        by_id = {int(k["id"]): k for k in known}
        kept = 0
        for item in proposed:
            old = by_id.get(item.replaces)
            status = "active"
            if old is not None and not can_replace(item.trust, old.get("trust") or CONFIRMED):
                status = DISPUTED  # both stay until the user says which holds
            number = self.memory.observe(
                user_id, item.content, kind=item.kind, trust=item.trust,
                subject=item.subject, importance=item.importance, status=status,
            )
            if not number:
                continue
            kept += 1
            if old is not None and status == "active":
                self.memory.supersede(user_id, old["id"], number)
        return kept

    def consolidate(self, user_id: str) -> dict:
        """Merge near copies and drop weak guesses nobody ever used."""
        entries = self.memory.knowledge(user_id, limit=500)
        merged = 0
        by_kind: dict[str, list] = {}
        for entry in entries:
            by_kind.setdefault(entry["kind"], []).append(entry)
        gone = set()
        for group in by_kind.values():
            for keep, drop in near_duplicates(group):
                self.memory.supersede(user_id, drop["id"], keep["id"])
                gone.add(drop["id"])
                merged += 1
        cutoff = self.clock() - STALE_DAYS * 86400
        dropped = 0
        for entry in entries:
            if (
                entry["id"] not in gone
                and entry.get("trust") in (INFERRED, EXTERNAL)
                and not entry.get("use_count")
                and float(entry.get("updated_at") or 0) < cutoff
            ):
                dropped += bool(self.memory.delete(user_id, entry["id"]))
        return {"merged": merged, "dropped": dropped}

    def run(self) -> None:
        for user_id in self.memory.store.transcript_users():
            try:
                self.extract(user_id)
            except Exception as exc:
                log("memory extraction failed", type(exc).__name__, str(exc)[:120])

    def tidy(self) -> None:
        for user_id in self.memory.store.transcript_users():
            self.consolidate(user_id)
