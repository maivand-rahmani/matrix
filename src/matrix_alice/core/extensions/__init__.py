"""What an extension says about itself in ``extension.json``."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from ..ai.models import BILLINGS, BILLING_PAID, KIND_ANTHROPIC, KIND_OPENAI, KIND_RESPONSES

API_VERSION = 1
MANIFEST = "extension.json"
ACCESS = ("read", "write", "host")
MAX_TOOLS = 20
MAX_TIMEOUT = 600
_ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
_TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
_SECRET_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,15}$")
_PARAM_TYPES = ("string", "integer", "number", "boolean")


class ManifestError(ValueError):
    pass


@dataclass
class Manifest:
    id: str
    name: str
    version: str = "0.0.0"
    description: str = ""
    command: list = field(default_factory=list)  # runs tools, trigger, worker, channel
    timeout: int = 60
    secrets: list = field(default_factory=list)  # names the process may receive
    network: bool = False  # declared, shown to the user
    tools: list = field(default_factory=list)
    trigger_minutes: int = 0
    worker: bool = False
    channel: bool = False
    mcp_command: list = field(default_factory=list)
    mcp_access: str = "host"
    provider: dict = field(default_factory=dict)
    skill: str = ""

    @property
    def provides(self) -> list[str]:
        found = []
        if self.tools:
            found.append("tools")
        if self.mcp_command:
            found.append("mcp")
        if self.trigger_minutes:
            found.append("trigger")
        if self.worker:
            found.append("worker")
        if self.channel:
            found.append("channel")
        if self.provider:
            found.append("provider")
        if self.skill:
            found.append("skill")
        return found

    def fingerprint(self) -> str:
        """Changes when what the user agreed to changes."""
        agreed = [self.command, self.mcp_command, self.mcp_access, sorted(self.secrets),
                  self.network, self.tools, self.trigger_minutes, self.worker, self.channel,
                  self.provider, self.skill]
        return hashlib.sha256(json.dumps(agreed, sort_keys=True).encode()).hexdigest()[:16]

    def permissions(self) -> str:
        """The plain list shown before enabling."""
        lines = [f"Что добавляет: {', '.join(self.provides) or 'ничего'}"]
        if self.command:
            lines.append("Запускает программу: " + " ".join(self.command))
        if self.mcp_command:
            lines.append("Запускает MCP-сервер: " + " ".join(self.mcp_command))
        for tool in self.tools:
            lines.append(f"Инструмент {tool['name']} ({tool['access']}): {tool['description']}")
        if self.secrets:
            lines.append("Получит ключи: " + ", ".join(self.secrets))
        if self.network:
            lines.append("Ходит в сеть")
        if self.provider:
            lines.append(f"Провайдер моделей: {self.provider['base_url']} ({self.provider['billing']})")
        if self.command or self.mcp_command:
            lines.append("Программа работает с правами Matrix: включайте только то, чему доверяете.")
        return "\n".join(lines)


def _command(value, what: str) -> list:
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise ManifestError(f"{what}: a list of strings")
    return list(value)


def _tool(data) -> dict:
    if not isinstance(data, dict) or not _TOOL_RE.match(str(data.get("name") or "")):
        raise ManifestError("tool name: lowercase letters, digits and _")
    parameters = {}
    for name, spec in (data.get("parameters") or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        kind = spec.get("type", "string")
        if kind not in _PARAM_TYPES:
            raise ManifestError(f"parameter type: one of {_PARAM_TYPES}")
        parameters[str(name)] = {"type": kind, "description": str(spec.get("description") or "")[:300]}
    access = data.get("access", "host")
    if access not in ACCESS:
        raise ManifestError(f"access: one of {ACCESS}")
    return {
        "name": data["name"],
        "description": str(data.get("description") or data["name"])[:600],
        "parameters": parameters,
        "required": [str(r) for r in data.get("required") or [] if str(r) in parameters],
        "access": access,
    }


def _provider(data) -> dict:
    if not data:
        return {}
    kind = data.get("kind", KIND_OPENAI)
    url = str(data.get("base_url") or "")
    billing = data.get("billing", BILLING_PAID)
    if kind not in (KIND_OPENAI, KIND_RESPONSES, KIND_ANTHROPIC):
        raise ManifestError("provider kind: openai, responses or anthropic")
    if not url.startswith(("http://", "https://")) or billing not in BILLINGS:
        raise ManifestError("provider needs base_url and a known billing")
    secret = str(data.get("secret") or "")
    if secret and not _SECRET_RE.match(secret):
        raise ManifestError("provider secret: an UPPER_CASE name")
    return {"kind": kind, "base_url": url, "billing": billing, "secret": secret}


def parse_manifest(data) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("the manifest must be a JSON object")
    if data.get("api") != API_VERSION:
        raise ManifestError(f"api must be {API_VERSION}")
    ident = str(data.get("id") or "")
    if not _ID_RE.match(ident):
        raise ManifestError("id: up to 20 lowercase letters, digits and dashes")
    permissions = data.get("permissions") or {}
    secrets = [str(s) for s in permissions.get("secrets") or []]
    if not all(_SECRET_RE.match(s) for s in secrets):
        raise ManifestError("secret names are UPPER_CASE, up to 16 characters")
    mcp = data.get("mcp") or {}
    tools = data.get("tools") or []
    if len(tools) > MAX_TOOLS:
        raise ManifestError(f"no more than {MAX_TOOLS} tools")
    try:
        timeout = max(1, min(MAX_TIMEOUT, int(data.get("timeout") or 60)))
        minutes = int((data.get("trigger") or {}).get("every_minutes") or 0)
    except (TypeError, ValueError):
        raise ManifestError("timeout and every_minutes are numbers") from None
    skill = str(data.get("skill") or "")
    if skill and ("/" in skill or "\\" in skill or skill.startswith(".")):
        raise ManifestError("skill: a file name inside the extension folder")
    manifest = Manifest(
        id=ident,
        name=str(data.get("name") or ident)[:80],
        version=str(data.get("version") or "0.0.0")[:20],
        description=str(data.get("description") or "")[:600],
        command=_command(data.get("command"), "command"),
        timeout=timeout,
        secrets=secrets,
        network=permissions.get("network") is True,
        tools=[_tool(t) for t in tools],
        trigger_minutes=max(5, minutes) if minutes else 0,
        worker=data.get("worker") is True,
        channel=data.get("channel") is True,
        mcp_command=_command(mcp.get("command"), "mcp.command"),
        mcp_access=mcp.get("access", "host"),
        provider=_provider(data.get("provider")),
        skill=skill,
    )
    if manifest.mcp_access not in ACCESS:
        raise ManifestError(f"mcp.access: one of {ACCESS}")
    if (manifest.tools or manifest.trigger_minutes or manifest.worker or manifest.channel) and not manifest.command:
        raise ManifestError("tools, trigger, worker and channel need a command")
    return manifest
