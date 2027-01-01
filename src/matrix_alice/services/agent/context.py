"""Shared layered prompt context assembly for agent and direct answers.

``ContextBuilder`` collects optional context layers from injected providers,
deduplicates repeated lines/sentences and enforces a deterministic character
budget.  It performs no I/O of its own; the only calls go to the injected
preferences, memory and optional task/reminder/profile/transcript providers.
"""

from __future__ import annotations

import inspect
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass

from ...observability import log

DEFAULT_CONTEXT_BUDGET_CHARS = 8000

STYLE_HEADER = ""
MEMORY_HEADER = ""
PROFILE_HEADER = "Профиль пользователя:"
TASKS_HEADER = "Открытые задачи:"
REMINDERS_HEADER = "Активные напоминания:"
EXCHANGE_NOTES_HEADER = "Заметки из прошлых разговоров:"

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class _Layer:
    key: str
    text: str
    header: str = ""


def _norm_fragment(text) -> str:
    value = " ".join(str(text or "").split())
    value = value.strip().strip("-•*").strip()
    return value.casefold()


def _split_provider_arguments(fn, user_id, query=None, allow_query=False):
    """Return positional args for a provider callable based on its signature."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return (user_id, query) if allow_query else (user_id,)
    params = list(sig.parameters.values())
    positional = [
        p
        for p in params
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(
        p.kind == inspect.Parameter.VAR_POSITIONAL for p in params
    )
    if allow_query:
        if len(positional) >= 2 or has_varargs:
            return (user_id, query)
        if len(positional) == 1:
            return (user_id,)
        return ()
    if len(positional) >= 1 or has_varargs:
        return (user_id,)
    return ()


def _provider_item_text(item) -> str:
    if item is None:
        return ""
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, Mapping):
        for key in ("text", "title", "content", "name", "value"):
            value = item.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return ""
    for name in ("text", "title", "content", "name"):
        value = getattr(item, name, None)
        if value is not None and str(value).strip():
            return str(value).strip()
    return str(item).strip()


def _provider_value_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, Mapping):
        return _provider_item_text(value)
    if isinstance(value, (list, tuple)):
        lines = [_provider_item_text(item) for item in value]
        return "\n".join(line for line in lines if line)
    return _provider_item_text(value)


def _format_history_entries(entries) -> str:
    lines: list[str] = []
    for entry in entries or []:
        if isinstance(entry, Mapping):
            content = " ".join(str(entry.get("content") or "").split())
            if not content:
                continue
            role = entry.get("role")
            if role == "user":
                line = f"- Пользователь: {content}"
            elif role == "assistant":
                line = f"- Ассистент: {content}"
            else:
                line = content
            lines.append(line)
        else:
            text = _provider_item_text(entry)
            if text:
                lines.append(text)
    return "\n".join(lines)


def _call_provider(
    provider, user_id, method_names, query=None, allow_query=False
):
    if provider is None:
        return None
    sources = [provider]
    store = getattr(provider, "store", None)
    if store is not None and store is not provider:
        sources.append(store)
    for source in sources:
        for name in method_names:
            method = getattr(source, name, None)
            if callable(method):
                args = _split_provider_arguments(
                    method, user_id, query=query, allow_query=allow_query
                )
                return method(*args)
    if callable(provider):
        args = _split_provider_arguments(
            provider, user_id, query=query, allow_query=allow_query
        )
        return provider(*args)
    return None


def _call_context_text(method, user_id, query):
    """Call ``context_text`` query-aware, with legacy-signature fallbacks."""
    try:
        sig = inspect.signature(method)
    except (TypeError, ValueError):
        try:
            return method(user_id, query=query)
        except TypeError:
            return method(user_id)
    params = sig.parameters
    query_param = params.get("query")
    if query_param is not None:
        if query_param.kind == inspect.Parameter.POSITIONAL_ONLY:
            return method(user_id, query)
        return method(user_id, query=query)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return method(user_id, query=query)
    positional = [
        p
        for p in params.values()
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    has_varargs = any(
        p.kind == inspect.Parameter.VAR_POSITIONAL for p in params.values()
    )
    if len(positional) >= 2 or has_varargs:
        return method(user_id, query)
    return method(user_id)


def _dedupe_text(text, seen_lines, seen_sentences) -> str:
    kept_lines: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        key = _norm_fragment(line)
        if not key or key in seen_lines:
            continue
        sentences = _SENTENCE_SPLIT_RE.split(line.strip())
        line_out = line
        if len(sentences) > 1:
            kept_sentences: list[str] = []
            changed = False
            for sentence in sentences:
                sentence_key = _norm_fragment(sentence)
                if not sentence_key:
                    continue
                if sentence_key in seen_sentences:
                    changed = True
                    continue
                kept_sentences.append(sentence)
                seen_sentences.add(sentence_key)
            if not kept_sentences:
                continue
            if changed:
                line_out = " ".join(kept_sentences)
        else:
            sentence_key = _norm_fragment(line)
            if sentence_key in seen_sentences:
                continue
            seen_sentences.add(sentence_key)
        line_key = _norm_fragment(line_out)
        if not line_key or line_key in seen_lines:
            continue
        seen_lines.add(line_key)
        kept_lines.append(line_out)
    return "\n".join(kept_lines).strip()


def _clip_chars(line: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(line) <= limit:
        return line
    if limit == 1:
        return "…"
    return line[: limit - 1].rstrip() + "…"


def _truncate_text(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    value = str(text or "").rstrip()
    if not value:
        return ""
    if len(value) <= limit:
        return value
    lines = value.splitlines()
    if len(lines) <= 1:
        return _clip_chars(value, limit)
    kept: list[str] = []
    used = 0
    for line in lines:
        extra = len(line) + (1 if kept else 0)
        if used + extra > limit:
            break
        kept.append(line)
        used += extra
    if kept:
        return "\n".join(kept)
    return _clip_chars(lines[0], limit)


def _assemble_layers(layers: list[_Layer], budget: int) -> str:
    parts: list[str] = []
    used = 0
    for layer in layers:
        body = str(layer.text or "").strip()
        if not body:
            continue
        separator = 2 if parts else 0
        remaining = budget - used - separator
        if remaining <= 0:
            break
        prefix = ""
        if layer.header:
            header_key = (
                layer.header.strip().rstrip(":").strip().casefold()
            )
            first_line = body.splitlines()[0].strip().casefold()
            if not (header_key and first_line.startswith(header_key)):
                prefix = layer.header + "\n"
                if remaining <= len(prefix):
                    continue
        rendered_body = _truncate_text(body, remaining - len(prefix))
        if not rendered_body:
            continue
        rendered = prefix + rendered_body
        if not rendered.strip():
            continue
        parts.append(rendered)
        used += separator + len(rendered)
    return "\n\n".join(parts)


class ContextBuilder:
    """Assemble bounded, deduplicated layered context for one user turn."""

    def __init__(
        self,
        settings=None,
        memory=None,
        preferences=None,
        profile_provider=None,
        tasks_provider=None,
        reminders_provider=None,
        exchange_notes_provider=None,
        personal=None,
        transcript_provider=None,
    ):
        self.settings = settings
        self.memory = memory
        self.preferences = preferences
        self.profile_provider = profile_provider
        self.tasks_provider = tasks_provider
        self.reminders_provider = reminders_provider
        self.exchange_notes_provider = (
            exchange_notes_provider or transcript_provider
        )
        self.personal = personal

    # -- budget and provider layers -------------------------------------

    def budget_chars(self) -> int:
        settings = self.settings
        if settings is None:
            return DEFAULT_CONTEXT_BUDGET_CHARS
        raw = getattr(
            settings,
            "agent_context_budget_chars",
            DEFAULT_CONTEXT_BUDGET_CHARS,
        )
        try:
            budget = int(raw)
        except (TypeError, ValueError):
            budget = DEFAULT_CONTEXT_BUDGET_CHARS
        return max(0, budget)

    def _style_text(self, user_id, override="") -> str:
        override = str(override or "").strip()
        if self.preferences is None:
            if override:
                from ...core.preferences import UserPreferences, style_instruction

                return style_instruction(
                    UserPreferences(response_style=override)
                )
            return ""
        try:
            if override:
                base = None
                getter = getattr(self.preferences, "get", None)
                if callable(getter):
                    base = getter(user_id)
                from dataclasses import replace

                from ...core.preferences import style_instruction

                if base is not None and hasattr(base, "response_style"):
                    prefs = replace(base, response_style=override)
                else:
                    from ...core.preferences import UserPreferences

                    prefs = UserPreferences(response_style=override)
                style = style_instruction(prefs)
            else:
                style = self.preferences.style_instruction(user_id)
        except Exception as exc:
            log("preferences style failed", repr(exc))
            return ""
        return str(style or "").strip()

    def _memory_context(self, user_id, query) -> str:
        if self.memory is None:
            return ""
        method = getattr(self.memory, "context_text", None)
        if not callable(method):
            return ""
        try:
            context = _call_context_text(method, user_id, query)
        except Exception as exc:
            log("memory context failed", repr(exc))
            return ""
        return str(context or "").strip()

    def _profile_text(self, user_id) -> str:
        try:
            if self.profile_provider is not None:
                value = _call_provider(
                    self.profile_provider,
                    user_id,
                    (
                        "profile_text",
                        "auto_profile_text",
                        "profile_context",
                    ),
                )
                return _provider_value_text(value)
            if self.memory is not None:
                value = _call_provider(
                    self.memory,
                    user_id,
                    (
                        "profile_text",
                        "auto_profile_text",
                        "profile_context",
                    ),
                )
                return _provider_value_text(value)
        except Exception as exc:
            log("profile context failed", repr(exc))
            return ""
        return ""

    def _tasks_text(self, user_id) -> str:
        provider = (
            self.tasks_provider
            if self.tasks_provider is not None
            else self.personal
        )
        if provider is None:
            return ""
        try:
            value = _call_provider(
                provider,
                user_id,
                ("open_tasks_text", "tasks_text", "list_todos"),
            )
            return _provider_value_text(value)
        except Exception as exc:
            log("tasks context failed", repr(exc))
            return ""

    def _reminders_text(self, user_id) -> str:
        provider = (
            self.reminders_provider
            if self.reminders_provider is not None
            else self.personal
        )
        if provider is None:
            return ""
        try:
            value = _call_provider(
                provider,
                user_id,
                (
                    "reminders_text",
                    "active_reminders_text",
                    "list_reminders",
                ),
            )
            return _provider_value_text(value)
        except Exception as exc:
            log("reminders context failed", repr(exc))
            return ""

    def _exchange_notes_text(self, user_id, query) -> str:
        provider = self.exchange_notes_provider
        if provider is None and self.memory is not None:
            provider = self.memory
        if provider is None:
            return ""
        try:
            value = _call_provider(
                provider,
                user_id,
                (
                    "exchange_notes_text",
                    "transcript_notes_text",
                    "recent_exchange_notes",
                ),
                query=query,
                allow_query=True,
            )
            if value is None and provider is self.memory:
                find_history = getattr(provider, "find_history", None)
                if callable(find_history):
                    value = _format_history_entries(
                        find_history(user_id, query)
                    )
            return _provider_value_text(value)
        except Exception as exc:
            log("exchange notes context failed", repr(exc))
            return ""

    def _collect_layers(
        self, user_id, query, style_override=""
    ) -> list[_Layer]:
        raw_layers = [
            _Layer(
                "style",
                self._style_text(user_id, style_override),
                STYLE_HEADER,
            ),
            _Layer(
                "memory",
                self._memory_context(user_id, query),
                MEMORY_HEADER,
            ),
            _Layer("profile", self._profile_text(user_id), PROFILE_HEADER),
            _Layer("tasks", self._tasks_text(user_id), TASKS_HEADER),
            _Layer(
                "reminders",
                self._reminders_text(user_id),
                REMINDERS_HEADER,
            ),
            _Layer(
                "exchange_notes",
                self._exchange_notes_text(user_id, query),
                EXCHANGE_NOTES_HEADER,
            ),
        ]
        seen_lines: set[str] = set()
        seen_sentences: set[str] = set()
        deduped: list[_Layer] = []
        for layer in raw_layers:
            text = _dedupe_text(layer.text, seen_lines, seen_sentences)
            if not text:
                continue
            deduped.append(_Layer(layer.key, text, layer.header))
        return deduped

    # -- public API ------------------------------------------------------

    def build(self, user_id, query="", style_override="") -> str:
        budget = self.budget_chars()
        if budget <= 0:
            return ""
        layers = self._collect_layers(user_id, query, style_override)
        return _assemble_layers(layers, budget)

    def build_for_state(self, st, command="") -> str:
        return self.build(
            getattr(st, "user_id", ""),
            command,
            style_override=getattr(st, "response_style_override", ""),
        )

    def extra_context(self, st, command="") -> str:
        return self.build_for_state(st, command)

    def record_exchange(self, st, command, answer) -> None:
        record_exchange(self.memory, st, command, answer)


def build_context(builder, st, command) -> str:
    """Call an injected builder through its supported public entry point."""
    if builder is None:
        return ""
    method = getattr(builder, "extra_context", None)
    if callable(method):
        return str(method(st, command) or "")
    method = getattr(builder, "build_for_state", None)
    if callable(method):
        return str(method(st, command) or "")
    method = getattr(builder, "build", None)
    if callable(method):
        return str(method(getattr(st, "user_id", ""), command) or "")
    return ""


def record_exchange_via(builder, memory, st, command, answer) -> None:
    """Record exchange via a custom builder when it supports it."""
    method = getattr(builder, "record_exchange", None)
    if callable(method):
        method(st, command, answer)
        return
    record_exchange(memory, st, command, answer)


def record_exchange(memory, st, command, answer) -> None:
    """Record a user/assistant exchange and trigger background summarization."""
    if memory is None:
        return
    user_id = getattr(st, "user_id", "")
    transport = getattr(st, "transport", "yandex") or "yandex"
    try:
        memory.record_exchange(
            user_id, command, answer, transport=transport
        )
    except Exception as exc:
        log("memory record failed", repr(exc))
        return
    summarize = getattr(memory, "summarize_if_needed", None)
    if summarize is None:
        return

    def _run():
        try:
            summarize(user_id)
        except Exception as exc:
            log("memory summarize failed", repr(exc))

    threading.Thread(target=_run, daemon=True).start()
