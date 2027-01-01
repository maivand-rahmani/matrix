"""Extensions: off until the user enables them, off again if they change.

An extension is a folder with ``extension.json``. Nothing in it runs while it
is disabled, and enabling records exactly what the user saw.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ...core.ai.models import Provider
from ...core.brain.tools import ACCESS_HOST, ACCESS_READ, ACCESS_WRITE, Tool
from ...core.extensions import MANIFEST, Manifest, ManifestError, parse_manifest
from ...integrations.mcp import McpClient, McpError
from ...observability import log
from .runner import RunError, clean_env, run_process

_ACCESS = {"read": ACCESS_READ, "write": ACCESS_WRITE, "host": ACCESS_HOST}
MAX_EVENTS = 50
RESTART_WAIT_SEC = 300.0


class ExtensionError(ValueError):
    """Said to the user as it is."""


class ExtensionService:
    def __init__(self, folder: str, config, secrets, *, publish=None, skills_dir: str = "",
                 api_env=lambda: {}, clock=time.time):
        self.folder = Path(folder)
        self.config = config
        self.secrets = secrets
        self.publish = publish or (lambda *args, **options: 0)
        self.skills_dir = Path(skills_dir) if skills_dir else None
        self.api_env = api_env  # where a channel reaches Matrix, and its token
        self.clock = clock
        self._channels: dict = {}
        self._restart_after: dict = {}
        self._lock = threading.Lock()

    # -- finding ------------------------------------------------------------

    def scan(self) -> dict:
        """``{id: (manifest or None, folder, problem)}``."""
        found: dict = {}
        if not self.folder.is_dir():
            return found
        for path in sorted(self.folder.glob(f"*/{MANIFEST}")):
            try:
                manifest = parse_manifest(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, ManifestError) as exc:
                found[path.parent.name] = (None, path.parent, str(exc)[:200])
                continue
            if manifest.id != path.parent.name:
                found[path.parent.name] = (None, path.parent, "the folder must be named like the id")
                continue
            found[manifest.id] = (manifest, path.parent, "")
        return found

    def _state(self, ident: str) -> dict:
        return dict(self.config.get(f"extensions.{ident}", {}) or {})

    def enabled(self) -> list[tuple[Manifest, Path]]:
        found = []
        for ident, (manifest, folder, _problem) in self.scan().items():
            if manifest is None:
                continue
            state = self._state(ident)
            if state.get("enabled") and state.get("fingerprint") == manifest.fingerprint():
                found.append((manifest, folder))
        return found

    def describe(self) -> list[dict]:
        rows = []
        for ident, (manifest, _folder, problem) in self.scan().items():
            state = self._state(ident)
            status = "broken"
            if manifest is not None:
                status = "off"
                if state.get("enabled"):
                    status = "on" if state.get("fingerprint") == manifest.fingerprint() else "changed"
            rows.append({
                "id": ident, "status": status, "problem": problem,
                "name": manifest.name if manifest else ident,
                "version": manifest.version if manifest else "",
                "provides": manifest.provides if manifest else [],
            })
        return rows

    def get(self, ident: str) -> tuple[Manifest, Path]:
        manifest, folder, problem = self.scan().get(str(ident), (None, None, ""))
        if manifest is None:
            raise ExtensionError(problem or f"нет расширения «{ident}» в {self.folder}")
        return manifest, folder

    # -- the user's switches ---------------------------------------------

    def enable(self, ident: str, *, actor: str = "cli", expected_fingerprint: str = "") -> str:
        """Enable what the manifest says now; a later change turns it off."""
        manifest, folder = self.get(ident)
        fingerprint = manifest.fingerprint()
        if expected_fingerprint and expected_fingerprint != fingerprint:
            raise ExtensionError(
                "Расширение изменилось после просмотра разрешений. Покажите их заново."
            )
        state = {**self._state(ident), "enabled": True, "fingerprint": fingerprint}
        if manifest.mcp_command:
            # The tools are remembered so that listing them starts nothing later.
            try:
                state["mcp_tools"] = self._mcp(manifest, folder).list_tools()[:40]
            except McpError as exc:
                raise ExtensionError(f"MCP-сервер не отвечает: {exc}") from exc
        if manifest.skill and self.skills_dir is not None:
            source = folder / manifest.skill
            if not source.is_file():
                raise ExtensionError(f"нет файла навыка {manifest.skill}")
            target = self.skills_dir / manifest.id
            if target.exists() and not (target / ".extension").exists():
                raise ExtensionError(f"навык «{manifest.id}» уже есть, он не из расширения")
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target / "SKILL.md")
            (target / ".extension").write_text(manifest.id, encoding="utf-8")
        self.config.set(f"extensions.{ident}", state, actor=actor)
        return manifest.permissions()

    def disable(self, ident: str, *, actor: str = "cli") -> None:
        state = self._state(ident)
        state["enabled"] = False
        self.config.set(f"extensions.{ident}", state, actor=actor)
        if self.skills_dir is not None and (self.skills_dir / ident / ".extension").exists():
            shutil.rmtree(self.skills_dir / ident, ignore_errors=True)
        self._stop_channel(ident)

    def set_secret(self, ident: str, name: str, value: str) -> None:
        manifest, _ = self.get(ident)
        declared = [*manifest.secrets, manifest.provider.get("secret")]
        if name not in declared:
            raise ExtensionError(f"расширение не просило ключ {name}")
        self.secrets.set(self._secret_name(ident, name), value)

    @staticmethod
    def _secret_name(ident: str, name: str) -> str:
        return f"ext-{ident}-{name.lower()}"

    def set_setting(self, ident: str, key: str, value: str, *, actor: str = "cli") -> None:
        self.get(ident)
        state = self._state(ident)
        settings = dict(state.get("settings") or {})
        if value:
            settings[key] = value
        else:
            settings.pop(key, None)
        state["settings"] = settings
        self.config.set(f"extensions.{ident}", state, actor=actor)

    def check(self, ident: str) -> str:
        manifest, folder = self.get(ident)
        if not any(m.id == ident for m, _ in self.enabled()):
            raise ExtensionError("сначала включите расширение")
        missing = [s for s in manifest.secrets if not self.secrets.has(self._secret_name(ident, s))]
        if missing:
            return "не заданы ключи: " + ", ".join(missing)
        try:
            if manifest.mcp_command:
                return f"MCP отвечает, инструментов: {len(self._mcp(manifest, folder).list_tools())}"
            if manifest.command and not manifest.channel:
                answer = self._run(manifest, folder, {"action": "check"}, timeout=30)
                return str(answer.get("result") or "отвечает")[:500]
        except (RunError, McpError) as exc:
            return f"ошибка: {exc}"
        return "настроено"

    # -- running -------------------------------------------------------------

    def _env(self, manifest: Manifest, extra: dict | None = None) -> dict:
        values = {
            name: self.secrets.get(self._secret_name(manifest.id, name)) for name in manifest.secrets
        }
        return clean_env({**{k: v for k, v in values.items() if v}, **(extra or {})})

    def _run(self, manifest, folder, request: dict, *, timeout: float = 0) -> dict:
        request["settings"] = self._state(manifest.id).get("settings") or {}
        return run_process(
            manifest.command, request, cwd=str(folder), env=self._env(manifest),
            timeout=timeout or manifest.timeout,
        )

    def _mcp(self, manifest, folder) -> McpClient:
        return McpClient(
            manifest.mcp_command, cwd=str(folder), env=self._env(manifest), timeout=manifest.timeout
        )

    def tools(self) -> list[Tool]:
        found: list[Tool] = []
        for manifest, folder in self.enabled():
            for spec in manifest.tools:
                found.append(self._tool(manifest, folder, spec))
            if manifest.mcp_command:
                for spec in self._state(manifest.id).get("mcp_tools") or []:
                    found.append(self._mcp_tool(manifest, folder, spec))
        return found

    def _tool(self, manifest, folder, spec) -> Tool:
        def run(context, arguments):
            try:
                answer = self._run(
                    manifest, folder, {"action": "call", "tool": spec["name"], "arguments": arguments}
                )
            except RunError as exc:
                return f"Расширение {manifest.id}: {exc}"
            return str(answer.get("result") or "")[:20000]

        return Tool(
            name=f"ext_{manifest.id.replace('-', '_')}_{spec['name']}"[:64],
            description=f"[расширение {manifest.name}] {spec['description']}",
            parameters=spec["parameters"],
            required=tuple(spec["required"]),
            run=run,
            access=_ACCESS[spec["access"]],
            untrusted=True,
            status=f"Использую {manifest.name}",
            status_en=f"Using {manifest.name}",
        )

    def _mcp_tool(self, manifest, folder, spec) -> Tool:
        remote = str(spec.get("name") or "")
        schema = spec.get("inputSchema") or {}
        safe = "".join(c if c.isalnum() or c == "_" else "_" for c in remote)

        def run(context, arguments):
            try:
                return self._mcp(manifest, folder).call_tool(remote, arguments)[:20000]
            except McpError as exc:
                return f"MCP {manifest.id}: {exc}"

        return Tool(
            name=f"ext_{manifest.id.replace('-', '_')}_{safe}"[:64],
            description=f"[MCP {manifest.name}] {str(spec.get('description') or remote)[:600]}",
            parameters=dict(schema.get("properties") or {}),
            required=tuple(schema.get("required") or ()),
            run=run,
            access=_ACCESS[manifest.mcp_access],
            untrusted=True,
            status=f"Использую {manifest.name}",
            status_en=f"Using {manifest.name}",
        )

    def providers(self) -> list[Provider]:
        found = []
        for manifest, _ in self.enabled():
            data = manifest.provider
            if data:
                found.append(Provider(
                    manifest.id, data["kind"], data["base_url"], data["billing"],
                    self._secret_name(manifest.id, data["secret"]) if data["secret"] else "",
                    origin="extension",
                ))
        return found

    # workers: executors for long goal steps

    def has_worker(self, name: str) -> bool:
        return any(m.id == name and m.worker for m, _ in self.enabled())

    def run_worker(self, name: str, task: str) -> tuple[bool, str, bool]:
        for manifest, folder in self.enabled():
            if manifest.id == name and manifest.worker:
                try:
                    answer = self._run(manifest, folder, {"action": "run", "task": task})
                except RunError as exc:
                    return False, str(exc), True
                return True, str(answer.get("result") or "")[:20000], True
        return False, f"нет исполнителя «{name}»", False

    # triggers and channels

    def poll_triggers(self) -> int:
        """Run the event sources that are due and publish what they saw."""
        published = 0
        now = self.clock()
        for manifest, folder in self.enabled():
            if not manifest.trigger_minutes:
                continue
            state = self._state(manifest.id)
            if now - float(state.get("polled_at") or 0) < manifest.trigger_minutes * 60:
                continue
            state["polled_at"] = now
            try:
                answer = self._run(manifest, folder, {"action": "poll", "state": state.get("state") or {}})
            except RunError as exc:
                log("trigger failed", manifest.id, str(exc)[:160])
                self.publish(
                    "integration.failed", f"Расширение {manifest.name}: {exc}", source=manifest.id,
                    key=f"ext-failed:{manifest.id}:{int(now // 86400)}",
                )
                answer = {}
            for item in (answer.get("events") or [])[:MAX_EVENTS]:
                if not isinstance(item, dict) or not item.get("subject"):
                    continue
                key = str(item.get("key") or "")
                published += bool(self.publish(
                    f"ext.{manifest.id}.{str(item.get('type') or 'event')[:40]}",
                    str(item["subject"])[:500], item.get("payload") or {},
                    key=f"ext:{manifest.id}:{key}" if key else "", source=manifest.id, untrusted=True,
                ))
            if isinstance(answer.get("state"), dict):
                state["state"] = answer["state"]
            self.config.set(f"extensions.{manifest.id}", state, actor="trigger")
        return published

    def supervise(self) -> None:
        """Keep the enabled channel programs running and stop the others."""
        wanted = {m.id: (m, f) for m, f in self.enabled() if m.channel}
        with self._lock:
            running = list(self._channels)
        for ident in running:
            if ident not in wanted:
                self._stop_channel(ident)
        env = self.api_env()
        for ident, (manifest, folder) in wanted.items():
            process = self._channels.get(ident)
            if process is not None and process.poll() is None:
                continue
            if not env or self.clock() < self._restart_after.get(ident, 0):
                continue
            self._restart_after[ident] = self.clock() + RESTART_WAIT_SEC
            try:
                self._channels[ident] = subprocess.Popen(
                    manifest.command, cwd=str(folder), env=self._env(manifest, env),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError as exc:
                log("channel did not start", ident, type(exc).__name__)

    def _stop_channel(self, ident: str) -> None:
        with self._lock:
            process = self._channels.pop(ident, None)
        self._restart_after.pop(ident, None)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

    def stop(self) -> None:
        for ident in list(self._channels):
            self._stop_channel(ident)
