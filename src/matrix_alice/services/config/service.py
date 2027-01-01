"""Validated settings that apply to the next use, with no restart.

Environment variables stay the defaults; what is set here, from the command
line or the chat, lives in the database and wins.
"""

from __future__ import annotations

from ...core.ai import KINDS, ROLES
from ...core.ai.models import BILLINGS
from ...core.autonomy import AUTONOMY_LEVELS, DEFAULT_AUTONOMY, LIMIT_DEFAULTS
from ...observability import log

EFFORTS = ("", "none", "minimal", "low", "medium", "high", "xhigh", "max")
_PROVIDER_FIELDS = (
    "kind", "base_url", "billing", "secret", "chat_path", "models_path",
    "opencode_provider", "enabled",
)


class ConfigError(ValueError):
    """The value was refused; the message says why, in the user's words."""


class _MemoryStore:
    """Used without a database (degraded mode and tests)."""

    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def delete(self, key):
        return self.data.pop(key, None) is not None

    def items(self, prefix):
        return {k[len(prefix):]: v for k, v in sorted(self.data.items()) if k.startswith(prefix)}


class ConfigService:
    def __init__(self, store=None, *, audit=None):
        self.store = store or _MemoryStore()
        self.audit = audit

    # -- plain access ---------------------------------------------------

    def get(self, key, default=None):
        try:
            value = self.store.get(key, None)
        except Exception as exc:
            log("config read failed", key, type(exc).__name__)
            return default
        return default if value is None else value

    def items(self, prefix) -> dict:
        try:
            return self.store.items(prefix)
        except Exception as exc:
            log("config read failed", prefix, type(exc).__name__)
            return {}

    def set(self, key, value, *, actor="cli") -> None:
        self.store.set(key, value)
        self._record("config_set", key, actor)

    def delete(self, key, *, actor="cli") -> bool:
        removed = self.store.delete(key)
        if removed:
            self._record("config_delete", key, actor)
        return removed

    def _record(self, action, key, actor) -> None:
        if self.audit is None:
            return
        try:
            self.audit.record(action, user_id=str(actor), channel="config", summary=key)
        except Exception as exc:
            log("config audit failed", type(exc).__name__)

    # -- models ---------------------------------------------------------

    def role_settings(self) -> dict:
        return self.items("models.role.")

    def set_role(self, role, *, model=None, effort=None, max_tokens=None, fallback=None, actor="cli") -> dict:
        if role not in ROLES:
            raise ConfigError(f"нет роли «{role}». Есть: {', '.join(ROLES)}")
        current = dict(self.get(f"models.role.{role}", {}))
        if effort is not None and effort not in EFFORTS:
            raise ConfigError("effort: " + ", ".join(e for e in EFFORTS if e))
        for name, value in (("model", model), ("effort", effort), ("max_tokens", max_tokens), ("fallback", fallback)):
            if value is None:
                continue
            if value:
                current[name] = int(value) if name == "max_tokens" else (
                    list(value) if name == "fallback" else str(value).strip()
                )
            else:
                current.pop(name, None)
        if current:
            self.set(f"models.role.{role}", current, actor=actor)
        else:
            self.delete(f"models.role.{role}", actor=actor)
        return current

    def reset_role(self, role, *, actor="cli") -> bool:
        return self.delete(f"models.role.{role}", actor=actor)

    @property
    def allow_paid_fallback(self) -> bool:
        return bool(self.get("models.allow_paid_fallback", False))

    # -- providers ------------------------------------------------------

    def provider_settings(self) -> dict:
        return self.items("providers.")

    def set_provider(self, provider_id, fields: dict, *, actor="cli") -> dict:
        if not provider_id or not provider_id.replace("-", "").replace("_", "").isalnum():
            raise ConfigError("имя провайдера: латиница, цифры, дефис")
        unknown = set(fields) - set(_PROVIDER_FIELDS)
        if unknown:
            raise ConfigError("неизвестные поля: " + ", ".join(sorted(unknown)))
        if "kind" in fields and fields["kind"] not in KINDS:
            raise ConfigError("kind: " + ", ".join(KINDS))
        if "billing" in fields and fields["billing"] not in BILLINGS:
            raise ConfigError("billing: " + ", ".join(BILLINGS))
        url = fields.get("base_url")
        if url and not str(url).startswith(("http://", "https://")):
            raise ConfigError("base_url должен начинаться с http:// или https://")
        current = dict(self.get(f"providers.{provider_id}", {}))
        current.update(fields)
        self.set(f"providers.{provider_id}", current, actor=actor)
        return current

    # -- autonomy and limits ---------------------------------------------

    @property
    def autonomy(self) -> str:
        level = self.get("autonomy", DEFAULT_AUTONOMY)
        return level if level in AUTONOMY_LEVELS else DEFAULT_AUTONOMY

    def set_autonomy(self, level, *, actor="cli") -> None:
        if level not in AUTONOMY_LEVELS:
            raise ConfigError("уровень: " + ", ".join(AUTONOMY_LEVELS))
        self.set("autonomy", level, actor=actor)

    def limit(self, name):
        value = (self.get("limits", {}) or {}).get(name)
        return LIMIT_DEFAULTS[name] if value is None else value

    def set_limit(self, name, value, *, actor="cli") -> None:
        if name not in LIMIT_DEFAULTS:
            raise ConfigError("лимиты: " + ", ".join(LIMIT_DEFAULTS))
        try:
            number = type(LIMIT_DEFAULTS[name])(value)
        except (TypeError, ValueError):
            raise ConfigError("нужно число") from None
        if number < 0:
            raise ConfigError("число не может быть отрицательным")
        limits = dict(self.get("limits", {}))
        limits[name] = number
        self.set("limits", limits, actor=actor)
