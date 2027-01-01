"""Background maintenance: retention, stale state recovery and housekeeping."""

from __future__ import annotations

import inspect
import threading
import time

from ...observability import log


def _call_first(obj, names, *args, **kwargs):
    """Call the first available method on obj; return (called, result).

    Keyword arguments are filtered against the target signature so callers can
    offer alias names (for example ``before``/``older_than_seconds``) across
    stores and services without tripping over incompatible signatures.
    """
    if obj is None:
        return False, None
    for name in names:
        fn = getattr(obj, name, None)
        if not callable(fn):
            continue
        call_kwargs = dict(kwargs)
        try:
            params = inspect.signature(fn).parameters
            has_var_kw = any(
                param.kind == inspect.Parameter.VAR_KEYWORD
                for param in params.values()
            )
            if not has_var_kw:
                call_kwargs = {
                    key: value
                    for key, value in kwargs.items()
                    if key in params
                }
        except (TypeError, ValueError):
            pass
        return True, fn(*args, **call_kwargs)
    return False, None


class MaintenanceService:
    """Periodically prunes old state and recovers orphaned jobs."""

    def __init__(
        self,
        settings,
        *,
        metrics=None,
        metrics_store=None,
        memory=None,
        memory_store=None,
        jobs=None,
        jobs_store=None,
        audit=None,
        audit_store=None,
        outbox=None,
        telegram_store=None,
        now_fn=time.time,
    ):
        self.settings = settings
        self.metrics = metrics
        self.metrics_store = metrics_store
        self.memory = memory
        self.memory_store = memory_store
        self.jobs = jobs
        self.jobs_store = jobs_store
        self.audit = audit
        self.audit_store = audit_store
        self.outbox = outbox
        self.telegram_store = telegram_store
        self._now_fn = now_fn
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._run_lock = threading.Lock()
        self.last_run: float | None = None
        self.last_summary: dict = {}
        self.run_count = 0

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "maintenance_enabled", True))

    @property
    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def _int_setting(self, name: str, default: int) -> int:
        try:
            return max(1, int(getattr(self.settings, name, default)))
        except (TypeError, ValueError):
            return default

    def run_once(self, now=None) -> dict:
        """Run one maintenance pass; safe to call repeatedly or concurrently."""
        with self._run_lock:
            if now is None:
                now = self._now_fn()
            try:
                now = float(now)
            except (TypeError, ValueError):
                now = time.time()
            summary: dict = {
                "ts": now,
                "metrics_purged": 0,
                "jobs_purged": 0,
                "stale_jobs_recovered": 0,
                "transcript_pruned": 0,
                "facts_expired": 0,
                "audit_purged": 0,
                "outbox_purged": 0,
                "telegram_actions_purged": 0,
                "telegram_widgets_purged": 0,
                "telegram_commands_purged": 0,
                "errors": [],
            }

            metrics_cutoff = now - self._int_setting(
                "metrics_retention_days", 30
            ) * 86400.0
            target = self.metrics_store or getattr(self.metrics, "store", None)
            try:
                called, result = _call_first(
                    target, ("purge_before",), metrics_cutoff
                )
                if called:
                    summary["metrics_purged"] = int(result or 0)
            except Exception as exc:
                summary["errors"].append(f"metrics: {exc!r}")
                log("maintenance metrics purge failed", repr(exc))

            # Memory lifecycle: expire stale facts, prune transcript history.
            mem_service = self.memory
            mem_store = self.memory_store or getattr(mem_service, "store", None)
            try:
                called, result = _call_first(
                    mem_service,
                    ("prune", "run_maintenance"),
                    now=now,
                    max_messages=self._int_setting(
                        "memory_transcript_max_messages", 1000
                    ),
                    max_age_days=self._int_setting(
                        "memory_transcript_max_age_days", 180
                    ),
                )
                if called and isinstance(result, dict):
                    summary["transcript_pruned"] = int(
                        result.get("transcript_pruned")
                        or result.get("pruned")
                        or 0
                    )
                    summary["facts_expired"] = int(
                        result.get("facts_expired") or 0
                    )
                else:
                    called, result = _call_first(
                        mem_store,
                        (
                            "prune_transcript",
                            "prune_history",
                            "prune_transcripts",
                        ),
                        max_messages=self._int_setting(
                            "memory_transcript_max_messages", 1000
                        ),
                        max_age_days=self._int_setting(
                            "memory_transcript_max_age_days", 180
                        ),
                        older_than_seconds=self._int_setting(
                            "memory_transcript_max_age_days", 180
                        )
                        * 86400.0,
                        now=now,
                    )
                    if called:
                        summary["transcript_pruned"] = int(result or 0)
                    called, result = _call_first(
                        mem_store, ("expire_facts",), now=now
                    )
                    if called:
                        summary["facts_expired"] = int(result or 0)
            except Exception as exc:
                summary["errors"].append(f"memory: {exc!r}")
                log("maintenance memory prune failed", repr(exc))

            # Jobs: recover stale/orphan running rows and enforce retention.
            job_service = self.jobs
            job_store = self.jobs_store or getattr(job_service, "store", None)
            stale_seconds = self._int_setting("job_stale_seconds", 3600)
            try:
                called, result = _call_first(
                    job_service,
                    ("recover_stale", "recover_orphans", "startup_recovery"),
                    stale_seconds=stale_seconds,
                    stale_after=stale_seconds,
                    now=now,
                )
                if not called:
                    called, result = _call_first(
                        job_store,
                        ("recover_stale", "recover_orphans"),
                        stale_seconds=stale_seconds,
                        stale_after=stale_seconds,
                        now=now,
                    )
                if called:
                    if isinstance(result, (list, tuple, set)):
                        summary["stale_jobs_recovered"] = len(result)
                    elif isinstance(result, int):
                        summary["stale_jobs_recovered"] = result
            except Exception as exc:
                summary["errors"].append(f"jobs_recover: {exc!r}")
                log("maintenance job recovery failed", repr(exc))

            jobs_days = self._int_setting("jobs_retention_days", 30)
            jobs_cutoff = now - jobs_days * 86400.0
            try:
                called, result = _call_first(
                    job_service,
                    ("purge_old", "purge_retention", "prune"),
                    before=jobs_cutoff,
                    cutoff=jobs_cutoff,
                    older_than_seconds=jobs_days * 86400.0,
                    days=jobs_days,
                    now=now,
                )
                if not called:
                    called, result = _call_first(
                        job_store,
                        ("purge_before", "purge_old", "purge_older_than"),
                        before=jobs_cutoff,
                        cutoff=jobs_cutoff,
                        older_than_seconds=jobs_days * 86400.0,
                        days=jobs_days,
                        now=now,
                    )
                if called:
                    summary["jobs_purged"] = int(result or 0)
            except Exception as exc:
                summary["errors"].append(f"jobs_purge: {exc!r}")
                log("maintenance jobs purge failed", repr(exc))

            audit_cutoff = now - self._int_setting(
                "audit_retention_days", 90
            ) * 86400.0
            try:
                target = self.audit_store or getattr(self.audit, "store", None)
                called, result = _call_first(
                    self.audit,
                    ("purge_before", "purge_old", "prune"),
                    before=audit_cutoff,
                    cutoff=audit_cutoff,
                    ts=audit_cutoff,
                    now=now,
                )
                if not called:
                    called, result = _call_first(
                        target,
                        ("purge_before", "purge_old"),
                        audit_cutoff,
                    )
                if called:
                    summary["audit_purged"] = int(result or 0)
            except Exception as exc:
                summary["errors"].append(f"audit: {exc!r}")
                log("maintenance audit purge failed", repr(exc))

            try:
                target = self.outbox
                called, result = _call_first(
                    target,
                    ("purge_delivered", "purge_old", "purge"),
                    before=now - 7 * 86400.0,
                )
                if called:
                    summary["outbox_purged"] = int(result or 0)
            except Exception as exc:
                summary["errors"].append(f"outbox: {exc!r}")
                log("maintenance outbox purge failed", repr(exc))

            if self.telegram_store is not None:
                try:
                    called, result = _call_first(
                        self.telegram_store,
                        ("purge_expired",),
                        now=now,
                    )
                    if called and isinstance(result, dict):
                        summary["telegram_actions_purged"] = int(
                            result.get("actions") or 0
                        )
                        summary["telegram_widgets_purged"] = int(
                            result.get("widgets") or 0
                        )
                    called, result = _call_first(
                        self.telegram_store,
                        ("purge_before", "purge_commands"),
                        audit_cutoff,
                    )
                    if called:
                        summary["telegram_commands_purged"] = int(
                            result or 0
                        )
                except Exception as exc:
                    summary["errors"].append(f"telegram: {exc!r}")
                    log("maintenance telegram purge failed", repr(exc))

            self.last_run = now
            self.last_summary = summary
            self.run_count += 1
            if any(
                summary[key]
                for key in (
                    "metrics_purged",
                    "jobs_purged",
                    "stale_jobs_recovered",
                    "transcript_pruned",
                    "facts_expired",
                    "audit_purged",
                    "outbox_purged",
                    "telegram_actions_purged",
                    "telegram_widgets_purged",
                    "telegram_commands_purged",
                )
            ):
                log(
                    "maintenance done",
                    f"metrics={summary['metrics_purged']}",
                    f"jobs={summary['jobs_purged']}",
                    f"stale_jobs={summary['stale_jobs_recovered']}",
                    f"transcript={summary['transcript_pruned']}",
                    f"facts={summary['facts_expired']}",
                    f"audit={summary['audit_purged']}",
                    f"outbox={summary['outbox_purged']}",
                    f"tg_actions={summary['telegram_actions_purged']}",
                    f"tg_widgets={summary['telegram_widgets_purged']}",
                    f"tg_commands={summary['telegram_commands_purged']}",
                    f"errors={len(summary['errors'])}",
                )
            return summary

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "running": self.running,
            "run_count": self.run_count,
            "last_run": self.last_run,
            "last_summary": dict(self.last_summary),
        }

    def start(self):
        if not self.enabled:
            return None
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._stop.clear()
        thread = threading.Thread(
            target=self._loop, name="maintenance", daemon=True
        )
        self._thread = thread
        thread.start()
        return thread

    def _interval(self) -> float:
        try:
            interval = float(getattr(self.settings, "maintenance_interval", 3600))
        except (TypeError, ValueError):
            interval = 3600.0
        return max(0.1, interval)

    def _loop(self):
        try:
            self.run_once()
        except Exception as exc:
            log("maintenance initial run failed", repr(exc))
        while not self._stop.is_set():
            if self._stop.wait(self._interval()):
                break
            try:
                self.run_once()
            except Exception as exc:
                log("maintenance run failed", repr(exc))

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(timeout=timeout)
        self._thread = None
