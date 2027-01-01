"""Owner-scoped Mini App task launcher adapter.

Preparation validates the task and freezes the effective agent/model choices
in a persistent one-shot run request. Confirmation accepts only the bearer
token, never an edited payload, and launches through ``TaskRunner`` with
strict options and a required persisted job. Failures are reported as safe
code-only :class:`RunError` values; task text and tokens are never logged.
"""

from __future__ import annotations

import re

from ...core.agent.model_policy import AgentModel, choose_agent_model
from ...core.brain.policy import confirmation_reason
from ...core.brain.tools import ACCESS_HOST, Tool, ToolContext
from ...core.safety.redaction import REDACTED, redact_text
from ...core.telegram.settings import parse_agent_model_ref
from ..brain.tasks import TaskStartError

_ALLOWED_PREPARE_KEYS = frozenset({"task", "effort", "agent", "model"})
_STORED_PAYLOAD_KEYS = frozenset(
    {
        "task",
        "effort",
        "agent",
        "model",
        "explicit_agent",
        "explicit_model",
        "working_dir",
    }
)
_TASK_MAX = 4000
_OUTPUT_MAX = 6000
_TERMINAL_JOB_STATUSES = frozenset(
    {
        "done",
        "success",
        "ok",
        "failed",
        "error",
        "cancelled",
        "canceled",
        "cancel",
        "empty",
    }
)
_SESSION_ID_RE = re.compile(r"\bses_[A-Za-z0-9_-]+")


def _noop_tool_run(context, arguments) -> str:
    return ""


_HOST_TASK_TOOL = Tool(
    name="miniapp_task",
    description="Run a task on the host.",
    run=_noop_tool_run,
    access=ACCESS_HOST,
)


class RunError(Exception):
    """A safe failure carrying only a machine-readable ``code``."""

    def __init__(self, code: str):
        self.code = str(code)
        super().__init__(self.code)


def _require_owner(owner_id) -> str:
    if not isinstance(owner_id, str) or not owner_id.strip():
        raise RunError("invalid_owner")
    return owner_id


def _positive_id(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise RunError("invalid_id")
    return value


def _has_unsupported_control(text: str) -> bool:
    for char in text:
        if char in ("\n", "\t"):
            continue
        code = ord(char)
        if code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F:
            return True
    return False


def _variant_names(model: dict) -> list[str]:
    raw = model.get("variants")
    if isinstance(raw, dict):
        items = list(raw.keys())
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        items = []
    names: list[str] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            item = item.get("name") or item.get("id") or item.get("value")
        if not isinstance(item, str) or not item:
            continue
        folded = item.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        names.append(item)
    return names


def _is_chat_model(model: dict) -> bool:
    model_type = str(model.get("type") or "chat").strip().lower()
    return model_type in ("", "chat", "all")


def _strict_model_ref(raw: str):
    """Parse an exact ``provider/model[/variant]`` without forgiving slashes."""
    if (
        not raw
        or raw.startswith("/")
        or raw.endswith("/")
    ):
        raise RunError("invalid_model")
    parts = raw.split("/")
    if len(parts) not in (2, 3):
        raise RunError("invalid_model")
    if any(not part or part != part.strip() for part in parts):
        raise RunError("invalid_model")
    try:
        return parse_agent_model_ref(raw)
    except Exception:
        raise RunError("invalid_model") from None


def _strip_traceback(text: str) -> str:
    """Remove raw Python traceback frames while keeping the final error line."""
    if "Traceback (most recent call last):" not in text:
        return text
    lines = text.split("\n")
    kept: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.strip() != "Traceback (most recent call last):":
            kept.append(line)
            index += 1
            continue
        index += 1
        while index < len(lines):
            nxt = lines[index]
            stripped = nxt.strip()
            if (
                nxt.startswith((" ", "\t"))
                or "Traceback (most recent call last):" in nxt
                or stripped.startswith("During handling of the above exception")
                or stripped.startswith("The above exception")
            ):
                index += 1
                continue
            break
    return "\n".join(kept)


def _sanitize_output(
    value, session_id="", *, strip_traceback=False
) -> tuple[str, bool]:
    text = "" if value is None else str(value)
    sid = str(session_id or "")
    if sid:
        text = text.replace(sid, REDACTED)
    text = redact_text(text)
    if strip_traceback:
        text = _strip_traceback(text)
    text = _SESSION_ID_RE.sub(REDACTED, text)
    return text[:_OUTPUT_MAX], len(text) > _OUTPUT_MAX


class MiniAppTaskService:
    """Adapter between the Mini App and owner-scoped task storage/runner."""

    def __init__(self, runner, run_store, catalog, jobs, settings):
        self.runner = runner
        self.run_store = run_store
        self.catalog = catalog
        self.jobs = jobs
        self.settings = settings

    # -- dependency/catalog helpers --------------------------------------

    def _ready(self) -> bool:
        for dependency in (
            self.runner,
            self.run_store,
            self.catalog,
            self.jobs,
            self.settings,
        ):
            if dependency is None:
                return False
        return True

    def _require_ready(self) -> None:
        if not self._ready():
            raise RunError("unavailable")

    def _list_visible_agents(self, *, force: bool = False) -> list[dict]:
        try:
            raw = (
                self.catalog.list_agents(force=True)
                if force
                else self.catalog.list_agents()
            )
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(raw, (list, tuple)):
            raise RunError("unavailable")
        agents: list[dict] = []
        for agent in raw:
            if not isinstance(agent, dict):
                continue
            try:
                service = bool(self.catalog.is_service_agent(agent))
            except Exception:
                raise RunError("unavailable") from None
            if service:
                continue
            if not str(agent.get("id") or "").strip():
                continue
            agents.append(agent)
        return agents

    def _list_chat_models(self, *, force: bool = False) -> list[dict]:
        try:
            raw = (
                self.catalog.list_models(force=True)
                if force
                else self.catalog.list_models()
            )
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(raw, (list, tuple)):
            raise RunError("unavailable")
        models: list[dict] = []
        for model in raw:
            if not isinstance(model, dict) or not _is_chat_model(model):
                continue
            provider = str(model.get("provider") or "").strip()
            model_id = str(model.get("id") or "").strip()
            if (not provider or not model_id) and isinstance(
                model.get("key"), str
            ):
                provider_part, _, model_part = model["key"].partition("/")
                provider = provider or provider_part.strip()
                model_id = model_id or model_part.strip()
            if not provider or not model_id:
                continue
            key = str(model.get("key") or f"{provider}/{model_id}")
            enriched = dict(model)
            enriched["provider"] = provider
            enriched["id"] = model_id
            enriched["key"] = key
            models.append(enriched)
        return models

    def _validate_agent(self, raw, *, force: bool = False) -> str:
        if not isinstance(raw, str):
            raise RunError("invalid_agent")
        wanted = raw.strip()
        if not wanted:
            raise RunError("invalid_agent")
        agents = self._list_visible_agents(force=force)
        matches = [
            agent
            for agent in agents
            if str(agent.get("id") or "").strip().casefold()
            == wanted.casefold()
        ]
        if len(matches) != 1:
            raise RunError("invalid_agent")
        canonical = str(matches[0].get("id") or "").strip()
        if not canonical:
            raise RunError("invalid_agent")
        return canonical

    def _validate_model(self, raw, *, force: bool = False) -> AgentModel:
        if not isinstance(raw, str):
            raise RunError("invalid_model")
        ref = _strict_model_ref(raw)
        models = self._list_chat_models(force=force)
        matches = [
            model
            for model in models
            if str(model.get("provider") or "").casefold()
            == ref.provider.casefold()
            and str(model.get("id") or "").casefold() == ref.model.casefold()
        ]
        if len(matches) != 1:
            raise RunError("invalid_model")
        model = matches[0]
        variants = _variant_names(model)
        variant = ""
        if ref.variant:
            matched = next(
                (
                    item
                    for item in variants
                    if item.casefold() == ref.variant.casefold()
                ),
                None,
            )
            if matched is None:
                raise RunError("invalid_model")
            variant = matched
        return AgentModel(
            provider=str(model.get("provider") or ""),
            model=str(model.get("id") or ""),
            variant=variant,
        )

    def _auto_agent(self) -> str:
        value = getattr(self.settings, "opencode_agent", "") or ""
        return str(value)

    def _working_dir(self) -> str:
        value = getattr(self.settings, "opencode_dir", "") or ""
        return str(value).strip()

    def _auto_model(self, effort: str) -> AgentModel | None:
        tier = "deep" if effort == "deep" else "standard"
        override = None
        default_model = getattr(self.runner, "default_model", None)
        if callable(default_model):
            try:
                override = default_model()
            except Exception:
                raise RunError("unavailable") from None
        try:
            resolved = choose_agent_model(
                {"tier": tier}, self.settings, override=override
            )
        except Exception:
            raise RunError("unavailable") from None
        if resolved is None:
            return None
        if not isinstance(resolved, AgentModel):
            raise RunError("unavailable")
        return resolved

    def _reason(self, owner_id: str, task: str) -> str:
        context = ToolContext(
            user_id=owner_id,
            channel="miniapp",
            user_text=task,
        )
        return str(
            confirmation_reason(_HOST_TASK_TOOL, {"task": task}, context) or ""
        )

    # -- public API ------------------------------------------------------

    def options(self, owner_id) -> dict:
        _require_owner(owner_id)
        if not self._ready():
            return {
                "available": False,
                "working_dir": "",
                "agents": [],
                "models": [],
            }
        try:
            agents = self._list_visible_agents()
            models = self._list_chat_models()
        except Exception:
            return {
                "available": False,
                "working_dir": "",
                "agents": [],
                "models": [],
            }
        agent_items: list[dict] = []
        seen_agents: set[str] = set()
        for agent in agents:
            agent_id = str(agent.get("id") or "").strip()
            if not agent_id:
                continue
            folded = agent_id.casefold()
            if folded in seen_agents:
                continue
            seen_agents.add(folded)
            agent_items.append(
                {"id": agent_id, "name": str(agent.get("name") or agent_id)}
            )
        model_items: list[dict] = []
        seen_models: set[str] = set()
        for model in models:
            key = str(model.get("key") or "")
            if not key or key in seen_models:
                continue
            seen_models.add(key)
            model_items.append(
                {
                    "key": key,
                    "name": str(model.get("name") or key),
                    "variants": _variant_names(model),
                }
            )
        return {
            "available": True,
            "working_dir": self._working_dir(),
            "agents": agent_items,
            "models": model_items,
        }

    def _prepare_payload(self, payload, *, force_catalog=False) -> dict:
        if not isinstance(payload, dict):
            raise RunError("invalid_request")
        for key in payload:
            if not isinstance(key, str) or key not in _ALLOWED_PREPARE_KEYS:
                raise RunError("invalid_request")
        raw_task = payload.get("task")
        if not isinstance(raw_task, str):
            raise RunError("invalid_task")
        if _has_unsupported_control(raw_task):
            raise RunError("invalid_task")
        task = raw_task.strip()
        if not task or len(task) > _TASK_MAX:
            raise RunError("invalid_task")

        if "effort" in payload:
            effort = payload["effort"]
            if not isinstance(effort, str) or effort not in ("normal", "deep"):
                raise RunError("invalid_effort")
        else:
            effort = "normal"

        raw_agent = payload.get("agent", "")
        if not isinstance(raw_agent, str):
            raise RunError("invalid_agent")
        if raw_agent == "":
            explicit_agent = False
            agent = self._auto_agent()
        else:
            explicit_agent = True
            agent = self._validate_agent(raw_agent, force=force_catalog)

        raw_model = payload.get("model", "")
        if not isinstance(raw_model, str):
            raise RunError("invalid_model")
        if raw_model == "":
            explicit_model = False
            model = self._auto_model(effort)
        else:
            explicit_model = True
            model = self._validate_model(raw_model, force=force_catalog)
        working_dir = self._working_dir()
        if not working_dir:
            raise RunError("unavailable")
        model_key = model.key if model is not None else ""
        return {
            "payload": {
                "task": task,
                "effort": effort,
                "agent": agent,
                "model": model_key,
                "explicit_agent": explicit_agent,
                "explicit_model": explicit_model,
                "working_dir": working_dir,
            },
            "agent": agent,
            "model": model_key,
            "working_dir": working_dir,
        }

    def _create_preview(self, owner: str, parsed: dict) -> dict:
        stored = parsed["payload"]
        reason = self._reason(owner, stored["task"])
        try:
            token = self.run_store.create(owner, stored, reason=reason)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(token, str) or not token:
            raise RunError("unavailable")
        try:
            record = self.run_store.inspect(token, owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(record, dict):
            raise RunError("unavailable")
        try:
            expires_at = float(record["expires_at"])
        except Exception:
            raise RunError("unavailable") from None
        return {
            "token": token,
            "expires_at": expires_at,
            "task": stored["task"],
            "effort": stored["effort"],
            "agent": parsed["agent"],
            "model": parsed["model"],
            "working_dir": stored["working_dir"],
            "reason": str(record.get("reason") or ""),
        }

    def prepare(self, owner_id, payload) -> dict:
        owner = _require_owner(owner_id)
        self._require_ready()
        return self._create_preview(owner, self._prepare_payload(payload))

    def retry_preview(self, owner_id, task_id) -> dict:
        """Build a fresh preview for an owner's past Mini App run.

        The stored request intent is reused, but explicit agent/model choices
        are validated against the live catalogs and auto choices are resolved
        again.  The result is a new pending request, never a direct launch.
        """
        owner = _require_owner(owner_id)
        self._require_ready()
        job_id = _positive_id(task_id)
        try:
            job = self.jobs.find_by_id(job_id, user_id=owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(job, dict) or str(job.get("user_id") or "") != owner:
            raise RunError("not_found")
        status = str(job.get("status") or "").strip()
        live = self._live_status(owner, job_id)
        if (
            isinstance(live, dict) and live.get("running") is True
        ) or status not in _TERMINAL_JOB_STATUSES:
            raise RunError("not_retryable")
        try:
            record = self.run_store.find_by_job(owner, job_id)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(record, dict):
            raise RunError("not_retryable")
        try:
            (
                task,
                effort,
                agent,
                model_key,
                _model,
                explicit_agent,
                explicit_model,
                _working_dir,
            ) = self._parse_stored_payload(record)
        except RunError:
            raise RunError("not_retryable") from None
        intent = {
            "task": task,
            "effort": effort,
            "agent": agent if explicit_agent else "",
            "model": model_key if explicit_model else "",
        }
        return self._create_preview(
            owner, self._prepare_payload(intent, force_catalog=True)
        )

    def _parse_stored_payload(self, record) -> tuple:
        payload = record.get("payload")
        if not isinstance(payload, dict):
            raise RunError("confirmation_unknown")
        if set(payload.keys()) != _STORED_PAYLOAD_KEYS:
            raise RunError("confirmation_unknown")
        task = payload.get("task")
        if (
            not isinstance(task, str)
            or not task
            or len(task) > _TASK_MAX
            or _has_unsupported_control(task)
            or task != task.strip()
        ):
            raise RunError("confirmation_unknown")
        effort = payload.get("effort")
        if not isinstance(effort, str) or effort not in ("normal", "deep"):
            raise RunError("confirmation_unknown")
        agent = payload.get("agent")
        if not isinstance(agent, str):
            raise RunError("confirmation_unknown")
        model_key = payload.get("model")
        if not isinstance(model_key, str):
            raise RunError("confirmation_unknown")
        explicit_agent = payload.get("explicit_agent")
        explicit_model = payload.get("explicit_model")
        if not isinstance(explicit_agent, bool) or not isinstance(
            explicit_model, bool
        ):
            raise RunError("confirmation_unknown")
        if explicit_agent and not agent:
            raise RunError("confirmation_unknown")
        if explicit_model and not model_key:
            raise RunError("confirmation_unknown")
        working_dir = payload.get("working_dir")
        if not isinstance(working_dir, str) or not working_dir.strip():
            raise RunError("confirmation_unknown")
        model = None
        if model_key:
            try:
                model = parse_agent_model_ref(model_key)
            except Exception:
                raise RunError("confirmation_unknown") from None
        return (
            task,
            effort,
            agent,
            model_key,
            model,
            explicit_agent,
            explicit_model,
            working_dir,
        )

    def _revalidate_choices(
        self,
        agent: str,
        explicit_agent: bool,
        model_key: str,
        explicit_model: bool,
        working_dir: str = "",
    ) -> None:
        if working_dir and working_dir != self._working_dir():
            raise RunError("confirmation_changed")
        if explicit_agent:
            try:
                current_agent = self._validate_agent(agent, force=True)
            except RunError as exc:
                if exc.code == "unavailable":
                    raise
                raise RunError("confirmation_changed") from None
            if current_agent != agent:
                raise RunError("confirmation_changed")
        if explicit_model:
            try:
                current_model = self._validate_model(model_key, force=True)
            except RunError as exc:
                if exc.code == "unavailable":
                    raise
                raise RunError("confirmation_changed") from None
            if current_model.key != model_key:
                raise RunError("confirmation_changed")

    def _reject_changed(self, token, owner) -> dict:
        """Invalidate pending confirmation before reporting it changed.

        Only an atomic transition to ``failed`` proves no concurrent request
        can still launch this token, so only then is ``confirmation_changed``
        safe for the UI to send the owner back to editing.
        """
        try:
            outcome, record = self.run_store.invalidate_pending(token, owner)
        except Exception:
            raise RunError("unavailable") from None
        if outcome == "invalidated":
            raise RunError("confirmation_changed")
        if outcome == "started":
            if not isinstance(record, dict):
                raise RunError("confirmation_unknown")
            return {"run_id": self._started_job_id(record), "reused": True}
        if outcome == "in_progress":
            raise RunError("confirmation_unknown")
        if outcome == "expired":
            raise RunError("confirmation_expired")
        if outcome == "failed":
            raise RunError("confirmation_failed")
        raise RunError("confirmation_unknown")

    def _started_job_id(self, record) -> int:
        job_id = record.get("job_id")
        if isinstance(job_id, bool) or not isinstance(job_id, int) or job_id <= 0:
            raise RunError("confirmation_unknown")
        return job_id

    def confirm(self, owner_id, token) -> dict:
        owner = _require_owner(owner_id)
        self._require_ready()
        if not isinstance(token, str) or not token.strip():
            raise RunError("confirmation_unknown")
        try:
            record = self.run_store.inspect(token, owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(record, dict):
            raise RunError("confirmation_unknown")
        state = str(record.get("state") or "")
        if state == "started":
            return {"run_id": self._started_job_id(record), "reused": True}
        if state == "starting":
            raise RunError("confirmation_unknown")
        if state == "failed":
            raise RunError("confirmation_failed")
        if state != "pending":
            raise RunError("confirmation_unknown")

        (
            task,
            effort,
            agent,
            model_key,
            model,
            explicit_agent,
            explicit_model,
            working_dir,
        ) = self._parse_stored_payload(record)
        stored_reason = record.get("reason")
        if not isinstance(stored_reason, str):
            raise RunError("confirmation_unknown")
        if self._reason(owner, task) != stored_reason:
            return self._reject_changed(token, owner)
        try:
            self._revalidate_choices(
                agent,
                explicit_agent,
                model_key,
                explicit_model,
                working_dir,
            )
        except RunError as exc:
            if exc.code == "confirmation_changed":
                return self._reject_changed(token, owner)
            raise

        try:
            outcome, claimed = self.run_store.claim(token, owner)
        except Exception:
            raise RunError("unavailable") from None
        if outcome == "started":
            if not isinstance(claimed, dict):
                raise RunError("confirmation_unknown")
            return {"run_id": self._started_job_id(claimed), "reused": True}
        if outcome == "in_progress":
            raise RunError("confirmation_unknown")
        if outcome == "expired":
            raise RunError("confirmation_expired")
        if outcome == "failed":
            raise RunError("confirmation_failed")
        if outcome == "missing":
            raise RunError("confirmation_unknown")
        if outcome != "claimed" or not isinstance(claimed, dict):
            raise RunError("confirmation_unknown")

        try:
            run_id = self.runner.start(
                owner,
                "miniapp",
                task,
                effort=effort,
                model=model,
                agent=agent,
                require_job=True,
                strict_options=True,
                directory=working_dir,
            )
        except TaskStartError:
            try:
                marked = self.run_store.mark_failed(token, owner)
            except Exception:
                marked = False
            if marked:
                raise RunError("start_failed") from None
            raise RunError("confirmation_unknown") from None
        except Exception:
            raise RunError("confirmation_unknown") from None
        try:
            marked = self.run_store.mark_started(token, owner, run_id)
        except Exception:
            raise RunError("confirmation_unknown") from None
        if not marked:
            raise RunError("confirmation_unknown")
        return {"run_id": int(run_id), "reused": False}

    def get(self, owner_id, task_id) -> dict:
        owner = _require_owner(owner_id)
        self._require_ready()
        job_id = _positive_id(task_id)
        try:
            job = self.jobs.find_by_id(job_id, user_id=owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(job, dict):
            raise RunError("not_found")
        live = self._live_status(owner, job_id)
        if isinstance(live, dict) and live.get("running") is True:
            status = "running"
            result_src = live.get("result")
            error_src = ""
            can_cancel = bool(live.get("can_cancel"))
            cancel_requested = bool(live.get("cancel_requested"))
        else:
            raw_status = str(job.get("status") or "").strip()
            if raw_status in ("running", "retry"):
                status = "unknown"
            else:
                status = raw_status or "unknown"
            result_src = job.get("result")
            error_src = job.get("error")
            can_cancel = False
            cancel_requested = status == "cancel_requested"
        session_id = str(job.get("session_id") or "")
        result_text, result_truncated = _sanitize_output(result_src, session_id)
        error_text, error_truncated = _sanitize_output(
            error_src, session_id, strip_traceback=True
        )
        retryable = False
        if status in _TERMINAL_JOB_STATUSES:
            try:
                record = self.run_store.find_by_job(owner, job_id)
            except Exception:
                record = None
            retryable = isinstance(record, dict)
        return {
            "id": job_id,
            "status": status,
            "result": result_text,
            "error": error_text,
            "result_truncated": result_truncated,
            "error_truncated": error_truncated,
            "retryable": retryable,
            "can_cancel": can_cancel,
            "cancel_requested": cancel_requested,
        }

    def _live_status(self, owner_id: str, job_id: int):
        method = getattr(self.runner, "live_status", None)
        if not callable(method):
            return None
        try:
            live = method(owner_id, job_id)
        except Exception:
            return None
        return live if isinstance(live, dict) else None

    def cancel(self, owner_id, task_id) -> dict:
        owner = _require_owner(owner_id)
        self._require_ready()
        job_id = _positive_id(task_id)
        try:
            job = self.jobs.find_by_id(job_id, user_id=owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(job, dict):
            return {"outcome": "not_found"}
        if str(job.get("status") or "").strip() in _TERMINAL_JOB_STATUSES:
            live = self._live_status(owner, job_id)
            if not (
                isinstance(live, dict) and live.get("running") is True
            ):
                return {"outcome": "not_running"}
        method = getattr(self.runner, "request_cancel", None)
        if not callable(method):
            return {"outcome": "not_running"}
        try:
            result = method(owner, job_id)
        except Exception:
            raise RunError("unavailable") from None
        if isinstance(result, dict):
            outcome = result.get("outcome")
        else:
            outcome = getattr(result, "outcome", None)
        if outcome == "requested":
            return {"outcome": "requested"}
        if outcome == "interrupt_failed":
            return {"outcome": "interrupt_failed"}
        return {"outcome": "not_running"}


__all__ = ["MiniAppTaskService", "RunError"]
