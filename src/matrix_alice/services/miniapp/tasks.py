"""Owner-scoped Mini App task launcher adapter.

Preparation validates the task and freezes the effective agent/model choices
in a persistent one-shot run request. Confirmation accepts only the bearer
token, never an edited payload, and launches through ``TaskRunner`` with
strict options and a required persisted job. Failures are reported as safe
code-only :class:`RunError` values; task text and tokens are never logged.
"""

from __future__ import annotations

import json
import posixpath
import re
import threading
import time

from ...core.agent.model_policy import AgentModel, choose_agent_model
from ...core.brain.policy import confirmation_reason
from ...core.brain.tools import ACCESS_HOST, Tool, ToolContext
from ...core.nodes import (
    APPROVED,
    JOB_DONE,
    JOB_FAILED,
    JOB_LOST,
    JOB_CANCELLED,
    NODE_PROTOCOL,
    OPEN_JOBS,
    OPENCODE,
    valid_name,
)
from ...core.safety.redaction import REDACTED, redact_text
from ...core.telegram.settings import parse_agent_model_ref
from ...observability import log
from ..brain.tasks import TaskStartError
from ..nodes import NodeError

_ALLOWED_PREPARE_KEYS = frozenset(
    {"task", "effort", "agent", "model", "target", "working_dir"}
)
_ALLOWED_BROWSE_KEYS = frozenset({"target", "path"})
_STORED_PAYLOAD_KEYS = frozenset(
    {
        "task",
        "effort",
        "agent",
        "model",
        "explicit_agent",
        "explicit_model",
        "explicit_effort",
        "working_dir",
        "target",
    }
)
_TASK_MAX = 4000
_OUTPUT_MAX = 6000
_PATH_MAX = 1024
_VARIANT_MAX = 128
_TARGET_SERVER = "server"
_NODE_PREFIX = "node:"
_BROWSE_LIMIT = 200
_NODE_BROWSE_TIMEOUT_SEC = 5.0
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


def _strict_model_base(raw: str) -> AgentModel:
    """Parse an exact ``provider/model`` without forgiving slashes.

    Effort/variant is a separate request field now, so a third path part is
    rejected rather than folded into the model key.
    """
    if not raw or raw.startswith("/") or raw.endswith("/"):
        raise RunError("invalid_model")
    parts = raw.split("/")
    if len(parts) != 2:
        raise RunError("invalid_model")
    if any(not part or part != part.strip() for part in parts):
        raise RunError("invalid_model")
    try:
        return parse_agent_model_ref(raw)
    except Exception:
        raise RunError("invalid_model") from None


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _clean_effort_name(raw) -> str:
    if not isinstance(raw, str):
        raise RunError("invalid_effort")
    if raw == "":
        return ""
    if (
        raw != raw.strip()
        or len(raw) > _VARIANT_MAX
        or raw.startswith("-")
        or _has_control(raw)
    ):
        raise RunError("invalid_effort")
    return raw


def _canonical_variant(raw: str, variants: list[str]) -> str:
    if not raw:
        return ""
    matched = next(
        (item for item in variants if item.casefold() == raw.casefold()), None
    )
    if matched is None:
        raise RunError("invalid_effort")
    return matched


def _normalize_path(raw, default: str) -> str:
    if raw is None:
        raw = ""
    if not isinstance(raw, str):
        raise RunError("invalid_working_dir")
    text = raw.strip()
    if not text:
        text = str(default or "").strip()
    if not text:
        raise RunError("unavailable")
    if len(text) > _PATH_MAX or _has_control(text) or not text.startswith("/"):
        raise RunError("invalid_working_dir")
    text = "/" + text.lstrip("/")
    normalized = posixpath.normpath(text)
    if normalized.startswith("//"):
        normalized = "/" + normalized.lstrip("/")
    if not normalized.startswith("/"):
        raise RunError("invalid_working_dir")
    return normalized


def _preview_entry(item) -> dict | None:
    if isinstance(item, dict):
        name = item.get("name")
        path = item.get("path")
    else:
        name = None
        path = item
    if not isinstance(path, str):
        return None
    path = path.strip()
    if (
        not path
        or len(path) > _PATH_MAX
        or _has_control(path)
        or not path.startswith("/")
    ):
        return None
    if not isinstance(name, str) or not name.strip():
        name = posixpath.basename(path.rstrip("/")) or "/"
    name = name.strip()
    if not name or len(name) > 255 or _has_control(name):
        return None
    return {"name": name, "path": path}


def _clean_preview(raw, target_id: str) -> dict:
    if not isinstance(raw, dict):
        raise RunError("browse_failed")
    path = raw.get("path")
    directory = raw.get("directory")
    if (
        not isinstance(path, str)
        or not path.strip()
        or len(path) > _PATH_MAX
        or not path.strip().startswith("/")
    ):
        raise RunError("browse_failed")
    if (
        not isinstance(directory, str)
        or not directory.strip()
        or len(directory) > _PATH_MAX
        or not directory.strip().startswith("/")
    ):
        raise RunError("browse_failed")
    path, directory = path.strip(), directory.strip()
    if _has_control(path) or _has_control(directory):
        raise RunError("browse_failed")

    def rows(key):
        raw_rows = raw.get(key)
        if not isinstance(raw_rows, list):
            return []
        found, seen = [], set()
        for item in raw_rows:
            entry = _preview_entry(item)
            if entry is None or entry["path"] in seen:
                continue
            seen.add(entry["path"])
            found.append(entry)
            if len(found) >= _BROWSE_LIMIT:
                break
        found.sort(key=lambda item: (item["name"].casefold(), item["path"]))
        return found

    return {
        "target": target_id,
        "path": path,
        "exists": raw.get("exists") is True,
        "directory": directory,
        "entries": rows("entries"),
        "suggestions": rows("suggestions"),
    }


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

    def __init__(self, runner, run_store, catalog, jobs, settings, *, nodes=None):
        self.runner = runner
        self.run_store = run_store
        self.catalog = catalog
        self.jobs = jobs
        self.settings = settings
        self.nodes = nodes
        self._node_links: dict[int, tuple[str, int]] = {}
        self._node_links_lock = threading.Lock()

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

    @staticmethod
    def _find_model(models: list[dict], provider: str, model_id: str):
        matches = [
            model
            for model in models
            if str(model.get("provider") or "").casefold()
            == provider.casefold()
            and str(model.get("id") or "").casefold() == model_id.casefold()
        ]
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _model_base(model: dict) -> str:
        return (
            f"{str(model.get('provider') or '').strip()}/"
            f"{str(model.get('id') or '').strip()}"
        )

    def _validate_model_base(
        self, raw, *, models: list[dict] | None = None, force: bool = False
    ) -> tuple[str, list[str]]:
        if not isinstance(raw, str):
            raise RunError("invalid_model")
        ref = _strict_model_base(raw)
        listed = models if models is not None else self._list_chat_models(force=force)
        model = self._find_model(listed, ref.provider, ref.model)
        if model is None:
            raise RunError("invalid_model")
        base = self._model_base(model)
        if not base or "/" not in base:
            raise RunError("invalid_model")
        return base, _variant_names(model)

    def _auto_agent(self) -> str:
        value = getattr(self.settings, "opencode_agent", "") or ""
        return str(value)

    def _working_dir(self) -> str:
        value = getattr(self.settings, "opencode_dir", "") or ""
        return str(value).strip()

    def _auto_model_base(self) -> AgentModel | None:
        override = None
        default_model = getattr(self.runner, "default_model", None)
        if callable(default_model):
            try:
                override = default_model()
            except Exception:
                raise RunError("unavailable") from None
        try:
            resolved = choose_agent_model(
                {"tier": "standard"}, self.settings, override=override
            )
        except Exception:
            raise RunError("unavailable") from None
        if resolved is None:
            return None
        if not isinstance(resolved, AgentModel):
            raise RunError("unavailable")
        return resolved

    # -- target and directory helpers ------------------------------------

    def _target_spec(self, raw) -> dict:
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise RunError("invalid_target")
        wanted = raw.strip()
        if not wanted or wanted == _TARGET_SERVER:
            return {
                "id": _TARGET_SERVER,
                "name": _TARGET_SERVER,
                "online": True,
                "default_dir": self._working_dir(),
                "node": None,
            }
        if not wanted.startswith(_NODE_PREFIX):
            raise RunError("invalid_target")
        name = wanted[len(_NODE_PREFIX):].strip()
        if not name or not valid_name(name) or self.nodes is None:
            raise RunError("invalid_target")
        try:
            node = self.nodes.get(name)
        except (NodeError, Exception):
            raise RunError("invalid_target") from None
        if (
            node.status != APPROVED
            or OPENCODE not in node.usable()
            or not getattr(self.nodes, "supports_protocol", lambda n: False)(node)
        ):
            raise RunError("invalid_target")
        info = node.info if isinstance(node.info, dict) else {}
        default_dir = str(info.get("opencode_dir") or "").strip()
        online = bool(getattr(self.nodes, "online", lambda n: False)(node))
        return {
            "id": f"{_NODE_PREFIX}{node.name}",
            "name": node.name,
            "online": online,
            "default_dir": default_dir,
            "node": node,
        }

    def _target_items(self) -> list[dict]:
        items = [
            {
                "id": _TARGET_SERVER,
                "name": _TARGET_SERVER,
                "online": True,
                "working_dir": self._working_dir(),
            }
        ]
        if self.nodes is None:
            return items
        try:
            nodes = self.nodes.opencode_nodes()
        except Exception:
            return items
        for node in nodes:
            info = node.info if isinstance(node.info, dict) else {}
            items.append(
                {
                    "id": f"{_NODE_PREFIX}{node.name}",
                    "name": node.name,
                    "online": bool(self.nodes.online(node)),
                    "working_dir": str(info.get("opencode_dir") or "").strip(),
                }
            )
        return items

    def _auto_model_info(self, models: list[dict]) -> dict | None:
        resolved = self._auto_model_base()
        if resolved is None:
            return None
        base = f"{resolved.provider}/{resolved.model}"
        model = self._find_model(models, resolved.provider, resolved.model)
        variants = _variant_names(model) if model is not None else []
        if variants:
            default = ""
            if resolved.variant:
                matched = next(
                    (
                        item
                        for item in variants
                        if item.casefold() == resolved.variant.casefold()
                    ),
                    None,
                )
                default = matched or ""
        elif model is None:
            default = resolved.variant
        else:
            default = ""
        return {
            "key": base,
            "name": str(model.get("name") or base) if model is not None else base,
            "variants": variants,
            "default_variant": default,
        }

    # -- node job tracking helpers ---------------------------------------

    @staticmethod
    def _job_payload(job) -> dict | None:
        raw = job.get("payload") if isinstance(job, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _node_job_id(payload) -> int | None:
        if not isinstance(payload, dict):
            return None
        raw = payload.get("node_job")
        if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
            return None
        return raw

    def _register_node_link(self, node_job_id: int, owner: str, job_id: int) -> None:
        with self._node_links_lock:
            self._node_links[int(node_job_id)] = (str(owner), int(job_id))

    def _apply_node_job(self, owner: str, job_id: int, node_job) -> None:
        if node_job is None:
            return
        status_raw = str(getattr(node_job, "status", "") or "")
        if status_raw in OPEN_JOBS:
            return
        if status_raw == JOB_DONE:
            status, result, error = "done", str(node_job.result or ""), ""
        elif status_raw == JOB_CANCELLED:
            status, result, error = "cancelled", "", str(node_job.result or "")
        elif status_raw == JOB_LOST:
            status, result = "failed", ""
            error = str(node_job.result or "") or "node job lost"
        else:
            status, result, error = "failed", "", str(node_job.result or "")
        try:
            row = self.jobs.find_by_id(job_id, user_id=owner)
        except Exception:
            raise RunError("unavailable") from None
        if not isinstance(row, dict):
            return
        if (
            str(row.get("status") or "") == status
            and str(row.get("result") or "") == result
            and str(row.get("error") or "") == error
        ):
            return
        finished = getattr(node_job, "finished_at", 0) or time.time()
        try:
            self.jobs.mark_status(
                job_id,
                status,
                result=result,
                error=error,
                finished_at=finished,
            )
        except Exception:
            raise RunError("unavailable") from None

    def _sync_node_job(self, node_job_id: int) -> None:
        if self.nodes is None or self.jobs is None:
            return
        with self._node_links_lock:
            link = self._node_links.get(int(node_job_id))
        if link is None:
            return
        owner, job_id = link
        node_job = self.nodes.job(node_job_id)
        if node_job is not None:
            self._apply_node_job(owner, job_id, node_job)

    def on_node_job_finished(self, node_job_id) -> None:
        """Callback from :class:`NodeService` when a linked job ends."""
        if isinstance(node_job_id, bool):
            return
        try:
            wanted = int(node_job_id)
        except (TypeError, ValueError):
            return
        try:
            self._sync_node_job(wanted)
        except Exception as exc:
            log("miniapp node sync failed", type(exc).__name__)

    def _sync_linked_job(self, owner: str, job_id: int, job: dict) -> dict:
        payload = self._job_payload(job)
        node_job_id = self._node_job_id(payload)
        if node_job_id is None or self.nodes is None:
            return job
        self._register_node_link(node_job_id, owner, job_id)
        node_job = self.nodes.job(node_job_id)
        if node_job is None:
            return job
        self._apply_node_job(owner, job_id, node_job)
        try:
            updated = self.jobs.find_by_id(job_id, user_id=owner)
        except Exception:
            raise RunError("unavailable") from None
        return updated if isinstance(updated, dict) else job

    # -- directory browsing ----------------------------------------------

    def _browse_path(self, raw, default_dir: str) -> str:
        if raw is None:
            raw = ""
        if not isinstance(raw, str):
            raise RunError("invalid_path")
        text = raw.strip()
        if not text:
            text = str(default_dir or "").strip()
        if (
            not text
            or len(text) > _PATH_MAX
            or _has_control(text)
            or not text.startswith("/")
        ):
            raise RunError("invalid_path")
        text = "/" + text.lstrip("/")
        normalized = posixpath.normpath(text)
        if normalized.startswith("//"):
            normalized = "/" + normalized.lstrip("/")
        if not normalized.startswith("/"):
            raise RunError("invalid_path")
        return normalized

    @staticmethod
    def _lister_entries(raw) -> tuple[str, list[dict]]:
        if not isinstance(raw, dict):
            raise RunError("browse_failed")
        directory = raw.get("directory")
        entries_raw = raw.get("entries")
        if not isinstance(directory, str) or not directory.strip() or not isinstance(entries_raw, list):
            raise RunError("browse_failed")
        directory = directory.strip()
        if len(directory) > _PATH_MAX or _has_control(directory):
            raise RunError("browse_failed")
        entries: list[dict] = []
        seen = set()
        for path in entries_raw:
            if not isinstance(path, str):
                continue
            entry = _preview_entry(
                {"name": posixpath.basename(path.rstrip("/")) or "/", "path": path}
            )
            if entry is None or entry["path"] in seen:
                continue
            seen.add(entry["path"])
            entries.append(entry)
            if len(entries) >= _BROWSE_LIMIT:
                break
        entries.sort(key=lambda item: (item["name"].casefold(), item["path"]))
        return directory, entries

    def _server_browse(self, path: str) -> dict:
        opencode = getattr(self.runner, "opencode", None)
        lister = getattr(opencode, "list_directory", None)
        if not callable(lister):
            raise RunError("browse_failed")

        def list_one(target: str):
            try:
                raw = lister(target)
            except FileNotFoundError:
                return None
            except RunError:
                raise
            except Exception:
                raise RunError("browse_failed") from None
            return self._lister_entries(raw)

        exists = True
        found = list_one(path)
        if found is not None:
            directory, entries = found
            suggestions = []
        else:
            exists = False
            missing = []
            candidate = path
            found = None
            while True:
                parent = posixpath.dirname(candidate)
                if parent == candidate:
                    break
                missing.insert(0, posixpath.basename(candidate))
                candidate = parent
                found = list_one(candidate)
                if found is not None:
                    break
            if found is None:
                raise RunError("browse_failed")
            directory, entries = found
            prefix = missing[0] if missing else ""
            suggestions = [
                item
                for item in entries
                if item["name"].casefold().startswith(prefix.casefold())
            ]
        return _clean_preview(
            {
                "path": path,
                "exists": exists,
                "directory": directory,
                "entries": entries,
                "suggestions": suggestions,
            },
            _TARGET_SERVER,
        )

    def _node_browse(self, owner: str, target: dict, path: str) -> dict:
        if self.nodes is None:
            raise RunError("unavailable")
        if not target["online"]:
            raise RunError("node_offline")
        node = target["node"]
        try:
            node_job_id = self.nodes.submit(
                OPENCODE,
                {"action": "list", "path": path},
                node=node.name,
                user_id=owner,
                expected=False,
                announce=False,
            )
        except NodeError:
            raise RunError("browse_failed") from None
        except Exception:
            raise RunError("unavailable") from None
        try:
            job = self.nodes.wait_for_job(
                node_job_id, timeout=_NODE_BROWSE_TIMEOUT_SEC
            )
        except Exception:
            raise RunError("unavailable") from None
        if job is None:
            raise RunError("browse_failed")
        if job.status in OPEN_JOBS:
            try:
                self.nodes.cancel(node_job_id)
            except Exception:
                pass
            raise RunError("browse_timeout")
        if job.status != JOB_DONE:
            raise RunError("browse_failed")
        try:
            parsed = json.loads(str(job.result or ""))
        except (TypeError, ValueError):
            raise RunError("browse_failed") from None
        return _clean_preview(parsed, target["id"])

    def browse(self, owner_id, payload) -> dict:
        owner = _require_owner(owner_id)
        self._require_ready()
        if not isinstance(payload, dict):
            raise RunError("invalid_request")
        for key in payload:
            if not isinstance(key, str) or key not in _ALLOWED_BROWSE_KEYS:
                raise RunError("invalid_request")
        target = self._target_spec(payload.get("target", ""))
        path = self._browse_path(payload.get("path", ""), target["default_dir"])
        if target["id"] == _TARGET_SERVER:
            return self._server_browse(path)
        return self._node_browse(owner, target, path)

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

    def _unavailable_options(self) -> dict:
        return {
            "available": False,
            "working_dir": "",
            "agents": [],
            "models": [],
            "targets": [],
            "auto_model": None,
            "outdated_nodes": [],
        }

    def _outdated_node_names(self) -> list[str]:
        if self.nodes is None:
            return []
        finder = getattr(self.nodes, "outdated_opencode_nodes", None)
        if not callable(finder):
            return []
        try:
            nodes = finder()
        except Exception:
            return []
        names: set[str] = set()
        for node in nodes or []:
            name = str(getattr(node, "name", "") or "").strip()
            if name:
                names.add(name)
        return sorted(names)

    def options(self, owner_id) -> dict:
        _require_owner(owner_id)
        if not self._ready():
            return self._unavailable_options()
        try:
            agents = self._list_visible_agents()
            models = self._list_chat_models()
            auto_model = self._auto_model_info(models)
            targets = self._target_items()
        except RunError:
            return self._unavailable_options()
        except Exception:
            return self._unavailable_options()
        outdated_nodes = self._outdated_node_names()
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
            "targets": targets,
            "auto_model": auto_model,
            "outdated_nodes": outdated_nodes,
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

        raw_effort = payload.get("effort", "")
        effort_name = _clean_effort_name(raw_effort)

        raw_agent = payload.get("agent", "")
        if not isinstance(raw_agent, str):
            raise RunError("invalid_agent")
        if raw_agent == "":
            explicit_agent = False
            agent = self._auto_agent()
        else:
            explicit_agent = True
            agent = self._validate_agent(raw_agent, force=force_catalog)

        models = self._list_chat_models(force=force_catalog)
        raw_model = payload.get("model", "")
        if not isinstance(raw_model, str):
            raise RunError("invalid_model")
        if raw_model == "":
            explicit_model = False
            resolved = self._auto_model_base()
            if resolved is None:
                if effort_name:
                    raise RunError("invalid_effort")
                model_key = ""
                model_obj = None
                effort = ""
                explicit_effort = False
            else:
                model_key = f"{resolved.provider}/{resolved.model}"
                matched = self._find_model(models, resolved.provider, resolved.model)
                variants = _variant_names(matched) if matched is not None else []
                if effort_name:
                    effort = _canonical_variant(effort_name, variants)
                    explicit_effort = True
                else:
                    explicit_effort = False
                    if variants:
                        if resolved.variant:
                            effort = (
                                next(
                                    (
                                        item
                                        for item in variants
                                        if item.casefold()
                                        == resolved.variant.casefold()
                                    ),
                                    "",
                                )
                            )
                        else:
                            effort = ""
                    elif matched is None:
                        effort = resolved.variant
                    else:
                        effort = ""
                model_obj = AgentModel(
                    resolved.provider, resolved.model, effort
                )
        else:
            explicit_model = True
            base, variants = self._validate_model_base(
                raw_model, models=models
            )
            if effort_name:
                effort = _canonical_variant(effort_name, variants)
                explicit_effort = True
            else:
                effort = ""
                explicit_effort = False
            provider, model_id = base.split("/", 1)
            model_key = base
            model_obj = AgentModel(provider, model_id, effort)
        if not model_key and effort:
            raise RunError("invalid_effort")

        raw_target = payload.get("target", "")
        if not isinstance(raw_target, str):
            raise RunError("invalid_target")
        target = self._target_spec(raw_target)
        working_dir = _normalize_path(
            payload.get("working_dir", ""), target["default_dir"]
        )
        return {
            "payload": {
                "task": task,
                "effort": effort,
                "agent": agent,
                "model": model_key,
                "explicit_agent": explicit_agent,
                "explicit_model": explicit_model,
                "explicit_effort": explicit_effort,
                "working_dir": working_dir,
                "target": target["id"],
            },
            "agent": agent,
            "model": model_key,
            "model_obj": model_obj,
            "effort": effort,
            "working_dir": working_dir,
            "target": target["id"],
            "target_name": target["name"],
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
        target = stored["target"]
        target_name = parsed.get("target_name")
        if not isinstance(target_name, str) or not target_name:
            target_name = target[len(_NODE_PREFIX):] if target.startswith(_NODE_PREFIX) else _TARGET_SERVER
        return {
            "token": token,
            "expires_at": expires_at,
            "task": stored["task"],
            "effort": stored["effort"],
            "agent": parsed["agent"],
            "model": parsed["model"],
            "working_dir": stored["working_dir"],
            "target": target,
            "target_name": target_name,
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
        job = self._sync_linked_job(owner, job_id, job)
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
            stored = self._parse_stored_payload(record)
        except RunError:
            raise RunError("not_retryable") from None
        intent = {
            "task": stored["task"],
            "effort": stored["effort"] if stored["explicit_effort"] else "",
            "agent": stored["agent"] if stored["explicit_agent"] else "",
            "model": stored["model_key"] if stored["explicit_model"] else "",
            "target": stored["target"],
            "working_dir": stored["working_dir"],
        }
        return self._create_preview(
            owner, self._prepare_payload(intent, force_catalog=True)
        )

    def _parse_stored_payload(self, record) -> dict:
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
        if (
            not isinstance(effort, str)
            or len(effort) > _VARIANT_MAX
            or (effort and (effort != effort.strip() or effort.startswith("-") or _has_control(effort)))
        ):
            raise RunError("confirmation_unknown")
        agent = payload.get("agent")
        if not isinstance(agent, str):
            raise RunError("confirmation_unknown")
        model_key = payload.get("model")
        if not isinstance(model_key, str):
            raise RunError("confirmation_unknown")
        explicit_agent = payload.get("explicit_agent")
        explicit_model = payload.get("explicit_model")
        explicit_effort = payload.get("explicit_effort")
        if (
            not isinstance(explicit_agent, bool)
            or not isinstance(explicit_model, bool)
            or not isinstance(explicit_effort, bool)
        ):
            raise RunError("confirmation_unknown")
        if explicit_agent and not agent:
            raise RunError("confirmation_unknown")
        if explicit_model and not model_key:
            raise RunError("confirmation_unknown")
        if explicit_effort and (not effort or not model_key):
            raise RunError("confirmation_unknown")
        if not model_key and effort:
            raise RunError("confirmation_unknown")
        working_dir = payload.get("working_dir")
        if (
            not isinstance(working_dir, str)
            or not working_dir.strip()
            or working_dir != working_dir.strip()
            or len(working_dir) > _PATH_MAX
            or _has_control(working_dir)
            or not working_dir.startswith("/")
        ):
            raise RunError("confirmation_unknown")
        target = payload.get("target")
        if not isinstance(target, str):
            raise RunError("confirmation_unknown")
        if target != _TARGET_SERVER:
            if not target.startswith(_NODE_PREFIX):
                raise RunError("confirmation_unknown")
            name = target[len(_NODE_PREFIX):]
            if not name or not valid_name(name):
                raise RunError("confirmation_unknown")
        model_obj = None
        if model_key:
            try:
                ref = _strict_model_base(model_key)
            except RunError:
                raise RunError("confirmation_unknown") from None
            model_obj = AgentModel(ref.provider, ref.model, effort)
        return {
            "task": task,
            "effort": effort,
            "agent": agent,
            "model_key": model_key,
            "model_obj": model_obj,
            "explicit_agent": explicit_agent,
            "explicit_model": explicit_model,
            "explicit_effort": explicit_effort,
            "working_dir": working_dir,
            "target": target,
        }

    def _revalidate_choices(
        self,
        agent: str,
        explicit_agent: bool,
        model_key: str,
        explicit_model: bool,
        effort: str,
        explicit_effort: bool,
        target: str,
    ) -> None:
        if target != _TARGET_SERVER:
            try:
                self._target_spec(target)
            except RunError as exc:
                if exc.code == "unavailable":
                    raise
                raise RunError("confirmation_changed") from None
        if explicit_agent:
            try:
                current_agent = self._validate_agent(agent, force=True)
            except RunError as exc:
                if exc.code == "unavailable":
                    raise
                raise RunError("confirmation_changed") from None
            if current_agent != agent:
                raise RunError("confirmation_changed")
        if explicit_model or explicit_effort:
            try:
                current_base, variants = self._validate_model_base(
                    model_key, force=True
                )
                if current_base != model_key:
                    raise RunError("confirmation_changed")
                if explicit_effort:
                    canonical = _canonical_variant(effort, variants)
                    if canonical != effort:
                        raise RunError("confirmation_changed")
            except RunError as exc:
                if exc.code == "unavailable":
                    raise
                raise RunError("confirmation_changed") from None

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

    def _start_node_task(self, owner: str, parsed: dict) -> int:
        if self.nodes is None:
            raise TaskStartError("nodes are unavailable")
        target = parsed["target"]
        node_name = target[len(_NODE_PREFIX):]
        args = {
            "action": "run",
            "task": parsed["task"],
            "directory": parsed["working_dir"],
            "agent": parsed["agent"],
            "model": parsed["model_key"],
            "variant": parsed["effort"],
        }
        try:
            node_job_id = self.nodes.submit(
                OPENCODE,
                args,
                node=node_name,
                user_id=owner,
                expected=False,
                announce=False,
            )
        except NodeError:
            raise TaskStartError("node job could not be queued") from None
        except Exception:
            raise TaskStartError("node job could not be queued") from None
        payload = {
            "node": node_name,
            "node_job": node_job_id,
            "target": target,
            "working_dir": parsed["working_dir"],
        }
        try:
            job_id = self.jobs.create(
                owner,
                parsed["task"],
                background=True,
                kind="agent",
                payload=payload,
            )
        except Exception:
            try:
                self.nodes.cancel(node_job_id)
            except Exception:
                pass
            raise TaskStartError("the task job could not be persisted") from None
        if isinstance(job_id, bool) or not isinstance(job_id, int) or job_id <= 0:
            try:
                self.nodes.cancel(node_job_id)
            except Exception:
                pass
            raise TaskStartError("the task job store did not return a positive numeric id")
        self._register_node_link(node_job_id, owner, job_id)
        self.on_node_job_finished(node_job_id)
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

        stored = self._parse_stored_payload(record)
        stored_reason = record.get("reason")
        if not isinstance(stored_reason, str):
            raise RunError("confirmation_unknown")
        if self._reason(owner, stored["task"]) != stored_reason:
            return self._reject_changed(token, owner)
        try:
            self._revalidate_choices(
                stored["agent"],
                stored["explicit_agent"],
                stored["model_key"],
                stored["explicit_model"],
                stored["effort"],
                stored["explicit_effort"],
                stored["target"],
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
            if stored["target"] == _TARGET_SERVER:
                run_id = self.runner.start(
                    owner,
                    "miniapp",
                    stored["task"],
                    effort=stored["effort"],
                    model=stored["model_obj"],
                    agent=stored["agent"],
                    require_job=True,
                    strict_options=True,
                    directory=stored["working_dir"],
                )
            else:
                run_id = self._start_node_task(owner, stored)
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
        payload = self._job_payload(job)
        node_job_id = self._node_job_id(payload)
        node_job = None
        if node_job_id is not None and self.nodes is not None:
            self._register_node_link(node_job_id, owner, job_id)
            node_job = self.nodes.job(node_job_id)
            if node_job is not None:
                self._apply_node_job(owner, job_id, node_job)
                try:
                    updated = self.jobs.find_by_id(job_id, user_id=owner)
                except Exception:
                    raise RunError("unavailable") from None
                if isinstance(updated, dict):
                    job = updated
        live = self._live_status(owner, job_id)
        if node_job is not None and str(getattr(node_job, "status", "") or "") in OPEN_JOBS:
            status = "running"
            result_src = job.get("result")
            error_src = ""
            cancel_requested = bool(getattr(node_job, "cancel", False))
            can_cancel = not cancel_requested
        elif isinstance(live, dict) and live.get("running") is True:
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
        payload = self._job_payload(job)
        node_job_id = self._node_job_id(payload)
        if node_job_id is not None:
            if self.nodes is None:
                return {"outcome": "not_running"}
            self._register_node_link(node_job_id, owner, job_id)
            node_job = self.nodes.job(node_job_id)
            if node_job is None:
                try:
                    self._sync_linked_job(owner, job_id, job)
                except RunError:
                    raise
                return {"outcome": "not_running"}
            if str(node_job.status or "") not in OPEN_JOBS:
                self._apply_node_job(owner, job_id, node_job)
                return {"outcome": "not_running"}
            if getattr(node_job, "cancel", False):
                return {"outcome": "requested"}
            try:
                accepted = self.nodes.cancel(node_job_id)
            except Exception:
                raise RunError("unavailable") from None
            if not accepted:
                latest = self.nodes.job(node_job_id)
                if latest is not None:
                    self._apply_node_job(owner, job_id, latest)
                return {"outcome": "not_running"}
            return {"outcome": "requested"}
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
