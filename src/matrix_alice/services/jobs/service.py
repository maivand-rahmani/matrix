"""Background job tracking service for status reporting."""

from __future__ import annotations

from ...observability import log

_STATUS_LABELS = {
    "running": "выполняется",
    "done": "готово",
    "success": "готово",
    "ok": "готово",
    "failed": "ошибка",
    "error": "ошибка",
    "cancelled": "отменено",
    "canceled": "отменено",
    "cancel": "отменено",
    "empty": "нет ответа",
    "retry": "ожидает повтора",
    "pending": "в очереди",
}

_DONE_STATUSES = ("done", "success", "ok")
_FAILED_STATUSES = ("failed", "error")


def _clip(text, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: max(1, limit - 1)].rstrip() + "…"


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class JobService:
    """High-level job lifecycle and concise Russian status formatting."""

    def __init__(
        self,
        settings,
        store,
        *,
        recover_on_start: bool = False,
    ):
        self.settings = settings
        self.store = store
        if recover_on_start and self.store is not None:
            self.recover_stale()

    # -- lifecycle -------------------------------------------------------

    def start(
        self,
        user_id,
        command,
        background: bool = False,
        *,
        kind: str = "",
        session_id: str = "",
        payload="",
        max_attempts: int | None = None,
    ) -> str:
        if self.store is None:
            return ""
        try:
            kwargs: dict = {}
            if kind:
                kwargs["kind"] = str(kind)
            if session_id:
                kwargs["session_id"] = str(session_id)
            if payload:
                kwargs["payload"] = payload
            configured_attempts = getattr(
                self.settings, "job_max_attempts", None
            )
            if max_attempts is not None:
                kwargs["max_attempts"] = max_attempts
            elif configured_attempts is not None:
                kwargs["max_attempts"] = configured_attempts
            try:
                job_id = self.store.create(
                    str(user_id or ""),
                    str(command or ""),
                    background=bool(background),
                    **kwargs,
                )
            except TypeError as exc:
                # Legacy/fake stores may only accept the original signature.
                if not kwargs or "keyword" not in str(exc).lower():
                    raise
                job_id = self.store.create(
                    str(user_id or ""),
                    str(command or ""),
                    background=bool(background),
                )
            return str(job_id) if job_id else ""
        except Exception as exc:
            log("job start failed", repr(exc))
            return ""

    def finish(self, job_id, status, result: str = "", error: str = "") -> None:
        if not job_id or self.store is None:
            return
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            log("job finish invalid id", repr(job_id))
            return
        try:
            self.store.finish(
                numeric_id,
                str(status or ""),
                result=str(result or ""),
                error=str(error or ""),
            )
        except Exception as exc:
            log("job finish failed", repr(exc))

    def mark_status(
        self,
        job_id,
        status,
        *,
        result: str | None = None,
        error: str | None = None,
        attempts: int | None = None,
    ) -> bool:
        if not job_id or self.store is None:
            return False
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return False
        method = getattr(self.store, "mark_status", None)
        if method is None:
            return False
        try:
            method(
                numeric_id,
                str(status or ""),
                result=result,
                error=error,
                attempts=attempts,
            )
            return True
        except Exception as exc:
            log("job mark status failed", repr(exc))
            return False

    def mark_result(self, job_id, result: str) -> bool:
        if not job_id or self.store is None:
            return False
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return False
        method = getattr(self.store, "mark_result", None)
        if method is None:
            return False
        try:
            method(numeric_id, str(result or ""))
            return True
        except Exception as exc:
            log("job mark result failed", repr(exc))
            return False

    # -- startup recovery / maintenance ---------------------------------

    def recover_stale(
        self,
        now: float | None = None,
        stale_after: float | None = None,
        reason: str | None = None,
    ) -> list[dict]:
        if self.store is None:
            return []
        method = (
            getattr(self.store, "recover_stale", None)
            or getattr(self.store, "recover_stale_running", None)
            or getattr(self.store, "recover_orphans", None)
        )
        if method is None:
            return []
        try:
            recovered = method(
                now=now, stale_after=stale_after, reason=reason
            )
            return list(recovered or [])
        except TypeError:
            try:
                return list(method(now=now, reason=reason) or [])
            except Exception as exc:
                log("job recover stale failed", repr(exc))
                return []
        except Exception as exc:
            log("job recover stale failed", repr(exc))
            return []

    def startup(self, now: float | None = None) -> dict:
        """Run startup recovery + retention purge; returns summary counts."""
        recovered = self.recover_stale(now=now, stale_after=None)
        purged = self.purge_old(now=now)
        return {"recovered": len(recovered), "purged": purged}

    def _retention_seconds(self) -> float:
        seconds = getattr(self.settings, "jobs_retention_seconds", None)
        if seconds is None:
            seconds = getattr(
                self.settings, "job_retention_seconds", None
            )
        if seconds is not None:
            try:
                return float(seconds)
            except (TypeError, ValueError):
                pass
        days = getattr(self.settings, "jobs_retention_days", None)
        if days is None:
            days = getattr(self.settings, "job_retention_days", 30)
        try:
            return float(days) * 86400.0
        except (TypeError, ValueError):
            return 30 * 86400.0

    def purge_old(
        self,
        older_than_seconds: float | None = None,
        now: float | None = None,
    ) -> int:
        if self.store is None:
            return 0
        method = getattr(self.store, "purge_old", None) or getattr(
            self.store, "purge", None
        )
        if method is None:
            return 0
        seconds = (
            self._retention_seconds()
            if older_than_seconds is None
            else older_than_seconds
        )
        try:
            return int(method(seconds, now=now) or 0)
        except Exception as exc:
            log("job purge failed", repr(exc))
            return 0

    purge_retention = purge_old

    def stats(self) -> dict:
        if self.store is None:
            return {}
        method = getattr(self.store, "stats", None)
        if method is None:
            return {}
        try:
            return dict(method() or {})
        except Exception as exc:
            log("job stats failed", repr(exc))
            return {}

    def count(self, status: str | None = None, user_id=None) -> int:
        if self.store is None:
            return 0
        method = getattr(self.store, "count", None)
        if method is None:
            return 0
        try:
            return int(method(status=status, user_id=user_id) or 0)
        except Exception as exc:
            log("job count failed", repr(exc))
            return 0

    # -- lookups / result helpers ---------------------------------------

    def get(self, job_id, user_id=None) -> dict | None:
        if self.store is None:
            return None
        try:
            numeric_id = int(job_id)
        except (TypeError, ValueError):
            return None
        finder = getattr(self.store, "find_by_id", None)
        try:
            if finder is not None:
                return finder(numeric_id, user_id=user_id)
            getter = getattr(self.store, "get", None)
            if getter is None:
                return None
            job = getter(numeric_id)
        except Exception as exc:
            log("job get failed", repr(exc))
            return None
        if job is None:
            return None
        if user_id is not None and str(job.get("user_id") or "") != str(
            user_id
        ):
            return None
        return job

    lookup_result = get

    def format_result(self, job_id, user_id=None) -> str:
        """Format a stored job outcome for «результат задачи N»."""
        raw = str(job_id).strip() if job_id is not None else ""
        if not raw:
            return "Не указан номер задачи."
        job = self.get(job_id, user_id=user_id)
        if job is None:
            return f"Задача {raw} не найдена."
        ident = job.get("id", raw)
        command = _clip(job.get("command") or "задача", 60)
        status = str(job.get("status") or "")
        result = str(job.get("result") or "").strip()
        error = str(job.get("error") or "").strip()
        attempts = _safe_int(job.get("attempts"), 0)
        max_attempts = _safe_int(job.get("max_attempts"), 0)
        attempt_note = ""
        if attempts > 1 and max_attempts:
            attempt_note = f" (попытка {attempts}/{max_attempts})"
        session_id = str(job.get("session_id") or "").strip()
        session_note = (
            f" [сессия {_clip(session_id, 20)}]" if session_id else ""
        )

        if status == "running":
            return (
                f"Задача {ident} «{command}» ещё выполняется"
                f"{attempt_note}{session_note}."
            )
        if status == "retry":
            reason = f": {_clip(error, 120)}" if error else ""
            return (
                f"Задача {ident} «{command}» ожидает повтора"
                f"{attempt_note}{session_note}{reason}."
            )
        if status in _DONE_STATUSES:
            if result:
                return (
                    f"Задача {ident} «{command}» готова"
                    f"{attempt_note}{session_note}: {_clip(result, 500)}"
                )
            return (
                f"Задача {ident} «{command}» готова"
                f"{attempt_note}{session_note}, но результата нет."
            )
        if status in _FAILED_STATUSES:
            reason = error or result or "причина неизвестна"
            return (
                f"Задача {ident} «{command}» завершилась с ошибкой"
                f"{attempt_note}{session_note}: {_clip(reason, 300)}"
            )
        if status in ("cancelled", "canceled", "cancel"):
            return (
                f"Задача {ident} «{command}» отменена"
                f"{attempt_note}{session_note}."
            )
        if status == "dismissed":
            reason = f": {_clip(error, 300)}" if error else ""
            return f"Задача {ident} «{command}» убрана из списка{reason}."
        if status == "empty":
            return (
                f"Задача {ident} «{command}» завершилась без ответа"
                f"{attempt_note}{session_note}."
            )
        detail = result or error or status or "неизвестно"
        return (
            f"Задача {ident} «{command}»: {_clip(detail, 300)}"
            f"{attempt_note}{session_note}."
        )

    def active(self, user_id) -> list[dict]:
        if self.store is None:
            return []
        try:
            return list(self.store.list_active(str(user_id)))
        except Exception as exc:
            log("job list active failed", repr(exc))
            return []

    def failed(self, user_id=None, limit: int = 20) -> list[dict]:
        if self.store is None:
            return []
        try:
            return list(self.store.list_failed(user_id, limit=limit))
        except Exception as exc:
            log("job failed list failed", repr(exc))
            return []

    def recent(self, user_id, limit: int = 5) -> list[dict]:
        if self.store is None:
            return []
        try:
            return list(self.store.list_recent(str(user_id), limit=limit))
        except Exception as exc:
            log("job list recent failed", repr(exc))
            return []

    # -- status formatting ----------------------------------------------

    @staticmethod
    def _label(job: dict, active: bool) -> str:
        command = _clip(job.get("command") or "задача", 60)
        status = str(job.get("status") or "")
        if active:
            # "в фоне" describes a still-running background job; a finished
            # job must show its final status instead of staying "in background".
            suffix = "в фоне" if job.get("background") else "выполняется"
        else:
            suffix = _STATUS_LABELS.get(status, status or "готово")
        details: list[str] = []
        attempts = _safe_int(job.get("attempts"), 0)
        max_attempts = _safe_int(job.get("max_attempts"), 0)
        if status == "retry":
            if max_attempts:
                details.append(
                    f"попытка {attempts or 1}/{max_attempts}"
                )
            else:
                details.append(f"попытка {attempts or 1}")
        elif attempts > 1 and max_attempts:
            details.append(f"попытка {attempts}/{max_attempts}")
        if status in _FAILED_STATUSES and job.get("error"):
            details.append("ошибка: " + _clip(job.get("error"), 60))
        elif status == "retry" and job.get("error"):
            details.append(_clip(job.get("error"), 60))
        session_id = str(job.get("session_id") or "").strip()
        if session_id:
            details.append("сессия " + _clip(session_id, 20))
        label = f"{command} — {suffix}"
        if details:
            label += " (" + ", ".join(details) + ")"
        return label

    def format_status(
        self,
        user_id,
        busy: bool = False,
        progress: str = "",
        command: str = "",
    ) -> str:
        parts: list[str] = []
        if busy:
            current = str(progress or "").strip()
            if not current:
                cmd = str(command or "").strip()
                current = f"Выполняю: {cmd}" if cmd else "Выполняю задачу."
            if current and current[-1] not in ".!?":
                current += "."
            if current:
                parts.append(current)

        active = self.active(user_id)
        if active:
            labels = [self._label(job, True) for job in active[:3]]
            parts.append("В работе: " + "; ".join(labels) + ".")
        else:
            recent = [
                job
                for job in self.recent(user_id, limit=5)
                if str(job.get("status") or "") != "running"
            ]
            if recent:
                labels = [self._label(job, False) for job in recent[:3]]
                parts.append("Последние задачи: " + "; ".join(labels) + ".")

        if not parts:
            return "Сейчас ничего не выполняется."
        return " ".join(parts)
