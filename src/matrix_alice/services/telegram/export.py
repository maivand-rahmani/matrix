"""Data export for Telegram commands (Markdown, JSON, CSV) with redaction."""

from __future__ import annotations

import csv
import io
import json
import os
import time
from datetime import datetime, timezone

from ...core.safety.redaction import redact_text
from ...observability import log

_MAX_EXPORT_MESSAGES = 5000


def _iso(ts) -> str:
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def _safe(value) -> str:
    return redact_text(str(value if value is not None else ""))


class TelegramExportService:
    """Builds redacted export documents from existing stores."""

    def __init__(
        self,
        settings,
        memory=None,
        personal=None,
        memory_store=None,
        personal_store=None,
        now_fn=time.time,
    ):
        self.settings = settings
        self.memory = memory
        self.personal = personal
        self.memory_store = memory_store or getattr(memory, "store", None)
        self.personal_store = personal_store or getattr(personal, "store", None)
        self._now = now_fn or time.time

    def _max_messages(self) -> int:
        try:
            value = int(
                getattr(
                    self.settings,
                    "telegram_export_max_messages",
                    _MAX_EXPORT_MESSAGES,
                )
            )
        except (TypeError, ValueError):
            value = _MAX_EXPORT_MESSAGES
        return max(1, value)

    def _collect(self, user_id, kind, days=None, now=None):
        now_ts = float(self._now() if now is None else now)
        cutoff = None
        if days is not None:
            try:
                cutoff = now_ts - max(1, int(days)) * 86400.0
            except (TypeError, ValueError):
                cutoff = None
        data = {
            "user_id": _safe(user_id),
            "exported_at": _iso(now_ts),
            "kind": kind,
        }
        memory_store = self.memory_store
        personal_store = self.personal_store
        include_dialogue = kind in ("dialogue", "all")
        include_personal = kind in ("notes", "all", "personal")
        include_memory = kind in ("memory", "all", "notes")

        if include_dialogue and memory_store is not None:
            try:
                rows = memory_store.recent_transcript(
                    user_id, limit=self._max_messages()
                )
            except Exception as exc:
                log("export transcript failed", repr(exc))
                rows = []
            entries = []
            for row in rows:
                ts = row.get("ts")
                if cutoff is not None:
                    try:
                        if float(ts) < cutoff:
                            continue
                    except (TypeError, ValueError):
                        pass
                entries.append(
                    {
                        "ts": _iso(ts),
                        "role": str(row.get("role") or ""),
                        "content": _safe(row.get("content") or ""),
                        "transport": str(row.get("transport") or ""),
                    }
                )
            data["dialogue"] = entries

        if include_memory and memory_store is not None:
            try:
                facts = memory_store.list_facts(user_id, limit=500)
            except Exception:
                facts = []
            try:
                summaries = memory_store.list_summaries(user_id, limit=50)
            except Exception:
                summaries = []
            data["facts"] = [
                {
                    "text": _safe(
                        item.get("content") or item.get("text") or ""
                    ),
                    "key": _safe(item.get("key") or ""),
                    "kind": str(item.get("kind") or "fact"),
                    "created_at": _iso(item.get("created_at")),
                }
                for item in facts
            ]
            data["summaries"] = [
                {
                    "text": _safe(
                        item.get("content") or item.get("text") or ""
                    ),
                    "created_at": _iso(item.get("created_at")),
                }
                for item in summaries
            ]

        if include_personal and personal_store is not None:
            try:
                notes = personal_store.list_notes(user_id, limit=500)
            except Exception:
                notes = []
            try:
                todos = personal_store.list_todos(
                    user_id, include_done=True
                )
            except Exception:
                todos = []
            try:
                reminders = personal_store.list_reminders(
                    user_id, include_disabled=False
                )
            except Exception:
                reminders = []
            data["notes"] = [
                {
                    "id": item.get("id"),
                    "text": _safe(item.get("text") or ""),
                    "created_at": _iso(item.get("created_at")),
                }
                for item in notes
            ]
            data["todos"] = [
                {
                    "id": item.get("id"),
                    "text": _safe(item.get("text") or ""),
                    "done": bool(item.get("done")),
                    "created_at": _iso(item.get("created_at")),
                }
                for item in todos
            ]
            data["reminders"] = [
                {
                    "id": item.get("id"),
                    "text": _safe(item.get("text") or ""),
                    "kind": str(item.get("kind") or ""),
                    "next_run_at": _iso(item.get("next_run_at")),
                }
                for item in reminders
            ]
        return data

    def render(self, data, fmt) -> tuple[str, str]:
        fmt = str(fmt or "md").lower()
        safe_data = json.loads(
            json.dumps(data, ensure_ascii=False, default=str)
        )
        # Ensure every string field is redacted, including nested values.
        safe_data = self._redact_obj(safe_data)
        if fmt == "json":
            return (
                json.dumps(safe_data, ensure_ascii=False, indent=2),
                "application/json",
            )
        if fmt == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["section", "id", "time", "role", "text"])
            for section in ("dialogue", "notes", "todos", "reminders", "facts", "summaries"):
                for index, item in enumerate(safe_data.get(section) or []):
                    if section == "dialogue":
                        writer.writerow(
                            [
                                section,
                                index + 1,
                                item.get("ts", ""),
                                item.get("role", ""),
                                item.get("content", ""),
                            ]
                        )
                    else:
                        writer.writerow(
                            [
                                section,
                                item.get("id", index + 1),
                                item.get("created_at")
                                or item.get("next_run_at", ""),
                                item.get("kind", ""),
                                item.get("text", ""),
                            ]
                        )
            return buffer.getvalue(), "text/csv"
        lines = [
            f"# Экспорт Matrix Alice — {safe_data.get('kind', 'all')}",
            "",
            f"Пользователь: {safe_data.get('user_id', '')}",
            f"Дата: {safe_data.get('exported_at', '')}",
            "",
        ]
        dialogue = safe_data.get("dialogue") or []
        if dialogue:
            lines.append("## Диалог")
            for item in dialogue:
                lines.append(
                    f"- **{item.get('ts', '')} · {item.get('role', '')}**: "
                    f"{item.get('content', '')}"
                )
            lines.append("")
        for section, title in (
            ("notes", "Заметки"),
            ("todos", "Дела"),
            ("reminders", "Напоминания"),
            ("facts", "Факты памяти"),
            ("summaries", "Сводки"),
        ):
            items = safe_data.get(section) or []
            if not items:
                continue
            lines.append(f"## {title}")
            for item in items:
                suffix = ""
                if section == "todos":
                    suffix = " [x]" if item.get("done") else " [ ]"
                lines.append(f"- {item.get('text', '')}{suffix}")
            lines.append("")
        return "\n".join(lines).strip() + "\n", "text/markdown"

    def _redact_obj(self, value):
        if isinstance(value, str):
            return redact_text(value)
        if isinstance(value, list):
            return [self._redact_obj(item) for item in value]
        if isinstance(value, dict):
            return {key: self._redact_obj(item) for key, item in value.items()}
        return value

    def export(self, user_id, kind="all", fmt="md", days=None) -> dict:
        kind = str(kind or "all").strip().lower()
        if kind not in ("dialogue", "notes", "all", "memory", "personal"):
            kind = "all"
        fmt = str(fmt or "md").strip().lower()
        if fmt not in ("md", "markdown", "json", "csv"):
            fmt = "md"
        if fmt == "markdown":
            fmt = "md"
        data = self._collect(user_id, kind, days=days)
        content_text, mime = self.render(data, fmt)
        now_ts = float(self._now())
        stamp = datetime.fromtimestamp(now_ts, timezone.utc).strftime(
            "%Y%m%d-%H%M%S"
        )
        ext = "md" if fmt == "md" else fmt
        filename = f"matrix-alice-{kind}-{stamp}.{ext}"
        content = content_text.encode("utf-8")
        # Keep a short caption with counts; never include content previews
        # that may carry sensitive data.
        counts = []
        for section, label in (
            ("dialogue", "реплик"),
            ("notes", "заметок"),
            ("todos", "дел"),
            ("reminders", "напоминаний"),
            ("facts", "фактов"),
        ):
            if section in data:
                counts.append(f"{label}: {len(data.get(section) or [])}")
        caption = f"Экспорт {kind} ({fmt})"
        if counts:
            caption += " · " + ", ".join(counts)
        caption = caption[:900]
        self._cleanup_dir()
        return {
            "filename": filename,
            "content": content,
            "mime_type": mime,
            "caption": caption,
            "kind": kind,
            "format": fmt,
            "bytes": len(content),
        }

    def _cleanup_dir(self):
        directory = str(getattr(self.settings, "telegram_export_dir", "") or "")
        if not directory:
            return
        try:
            ttl = float(
                getattr(self.settings, "telegram_export_ttl_seconds", 3600)
            )
        except (TypeError, ValueError):
            ttl = 3600.0
        now = float(self._now())
        try:
            if not os.path.isdir(directory):
                return
            for name in os.listdir(directory):
                path = os.path.join(directory, name)
                try:
                    if now - os.path.getmtime(path) > max(60.0, ttl):
                        os.remove(path)
                except OSError:
                    continue
        except OSError:
            return


__all__ = ["TelegramExportService"]
