"""OpenCode work/session monitor and concise Russian status formatting."""

from __future__ import annotations

import os

from ...observability import log

_OUTCOME_LABELS = {
    "succeeded": "завершена",
    "failed": "ошибка",
    "interrupted": "прервана",
}


def _clip(text, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"


def _project_label(session) -> str:
    location = session.get("location") if isinstance(session, dict) else None
    directory = ""
    if isinstance(location, dict):
        directory = str(location.get("directory") or "").strip()
    if not directory:
        return "без проекта"
    normalized = directory.rstrip("/") or directory
    return os.path.basename(normalized) or normalized


def _updated_at(session) -> float:
    try:
        time_info = session.get("time") or {}
        return float(time_info.get("updated") or 0)
    except (TypeError, ValueError):
        return 0.0


class WorkMonitor:
    """Reads OpenCode sessions and reports where work is running."""

    def __init__(self, opencode, settings=None, recent_limit: int = 3):
        self.opencode = opencode
        self.settings = settings
        self.recent_limit = max(1, int(recent_limit or 3))

    def _is_internal(self, session) -> bool:
        if not isinstance(session, dict):
            return True
        title = str(session.get("title") or "")
        if title.startswith("alice:"):
            return True
        workspace = str(
            getattr(self.settings, "opencode_dir", "") or ""
        ).strip().rstrip("/")
        if workspace:
            location = session.get("location") or {}
            directory = ""
            if isinstance(location, dict):
                directory = str(location.get("directory") or "").strip().rstrip("/")
            if directory and directory == workspace:
                return True
        return False

    @staticmethod
    def _status(session, active_ids) -> str:
        if session.get("id") in active_ids:
            return "выполняется"
        return _OUTCOME_LABELS.get(
            str(session.get("outcome") or ""), "не завершена"
        )

    @staticmethod
    def _label(session, active_ids) -> str:
        title = _clip(session.get("title") or "без названия", 60)
        return (
            f"{_project_label(session)}: «{title}» — "
            f"{WorkMonitor._status(session, active_ids)}"
        )

    def snapshot(self):
        """Return (active_sessions, recent_sessions, active_ids)."""
        active_map = self.opencode.list_active_sessions() or {}
        active_ids = {str(key) for key in active_map}
        sessions = self.opencode.list_sessions(limit=100) or []
        by_id = {}
        for session in sessions:
            if isinstance(session, dict) and session.get("id"):
                by_id[str(session["id"])] = session
        # Active sessions can be missing from the newest root list; fetch them.
        for session_id in active_ids:
            if session_id in by_id:
                continue
            try:
                info = self.opencode.get_session(session_id)
            except Exception:
                info = None
            if (
                isinstance(info, dict)
                and info.get("id")
                and not info.get("parentID")
            ):
                by_id[str(info["id"])] = info
        visible = [
            session
            for session in by_id.values()
            if not self._is_internal(session)
        ]
        active = [s for s in visible if str(s.get("id")) in active_ids]
        recent = [s for s in visible if str(s.get("id")) not in active_ids]
        active.sort(key=_updated_at, reverse=True)
        recent.sort(key=_updated_at, reverse=True)
        return active, recent, active_ids

    def format_status(self) -> str:
        try:
            active, recent, active_ids = self.snapshot()
        except Exception as exc:
            log("work monitor failed", repr(exc))
            return "Не удалось проверить сессии OpenCode: сервис не отвечает."

        parts = []
        if active:
            shown = active[: self.recent_limit]
            label = "выполняется" if len(active) == 1 else "выполняются"
            items = "; ".join(
                f"{_project_label(s)} — «{_clip(s.get('title') or 'без названия', 60)}»"
                for s in shown
            )
            suffix = ""
            if len(active) > len(shown):
                suffix = f" и ещё {len(active) - len(shown)}"
            parts.append(f"Сейчас в OpenCode {label}: {items}{suffix}.")
        else:
            parts.append("Сейчас активных сессий OpenCode нет.")

        recent_limit = 1 if active else self.recent_limit
        shown_recent = recent[:recent_limit]
        if shown_recent:
            items = "; ".join(
                self._label(s, active_ids) for s in shown_recent
            )
            parts.append(f"Последние работы: {items}.")

        if not active and not shown_recent:
            parts.append("Недавних сессий тоже нет.")
        return " ".join(parts)
