"""Build the management layer, in the server or alone for the command line."""

from __future__ import annotations

import os

from .brain_setup import workspace_path
from .integrations.telegram import read_telegram_chat_id
from .services.config import ConfigService, SecretStore
from .services.control import Console
from .services.extensions import ExtensionService


def data_path(settings, configured: str, name: str) -> str:
    """A path the user set, or ``name`` next to the database."""
    return configured or os.path.join(os.path.dirname(settings.storage_path) or ".", name)


def owner_user_id(settings) -> str:
    """The owner's id as the Telegram chat and the agent know it."""
    chat = (
        str(settings.telegram_alert_chat_id or "").strip()
        or str(read_telegram_chat_id(settings.telegram_chat_id_path, settings.telegram_chat_id) or "").strip()
        or str(settings.telegram_owner_user_ids or "").split(",")[0].strip()
    )
    if not chat:
        return "cli"
    return chat if chat.startswith("tg:") else f"tg:{chat}"


def build_secrets(settings, opencode_go_api_key: str = "") -> SecretStore:
    return SecretStore(
        data_path(settings, settings.secrets_file, "secrets.json"),
        fallbacks={"opencode-go": opencode_go_api_key},
    )


def build_extensions(settings, config, secrets) -> ExtensionService:
    def api_env() -> dict:
        if not settings.api_token:
            return {}
        return {
            "MATRIX_API_URL": f"http://127.0.0.1:{settings.port}",
            "MATRIX_API_TOKEN": settings.api_token,
        }

    return ExtensionService(
        data_path(settings, settings.extensions_dir, "extensions"),
        config,
        secrets,
        skills_dir=os.path.join(workspace_path(settings), "skills"),
        api_env=api_env,
    )


def open_console(settings):
    """``(console, db)`` for the command line; nothing is started or resumed."""
    from .integrations.http import HttpConnectionPool
    from .integrations.llm import OpenCodeClient
    from .integrations.storage import (
        AuditStore,
        ConfigStore,
        EventStore,
        GoalStore,
        MemoryStore,
        NodeStore,
        SqliteDatabase,
        UsageStore,
    )
    from .observability import read_secret_optional
    from .services.ai import ModelHub
    from .services.goals import GoalService
    from .services.memory import MemoryService
    from .services.nodes import NodeService
    from .services.security import AuditService

    db = SqliteDatabase(settings.storage_path)
    pool = HttpConnectionPool()
    usage = UsageStore(db)
    audit = AuditService(AuditStore(db), redact=True)
    config = ConfigService(ConfigStore(db), audit=audit)
    secrets = build_secrets(
        settings,
        settings.opencode_go_api_key or read_secret_optional(settings.opencode_go_api_key_path),
    )
    extensions = build_extensions(settings, config, secrets)
    opencode = OpenCodeClient(
        settings.opencode_base_url,
        settings.opencode_user,
        settings.opencode_password or read_secret_optional(settings.opencode_password_path),
        default_timeout=settings.agent_timeout,
        pool=pool,
        settings=settings,
    )
    hub = ModelHub(
        settings, config, secrets, usage=usage, pool=pool, opencode=opencode,
        extension_providers=extensions.providers,
    )
    console = Console(
        config=config,
        hub=hub,
        secrets=secrets,
        goals=GoalService(GoalStore(db)),
        memory=MemoryService(settings, MemoryStore(db)),
        nodes=NodeService(NodeStore(db), artifacts_dir=data_path(settings, "", "artifacts"))
        if settings.nodes_enabled else None,
        extensions=extensions,
        usage=usage,
        audit=audit,
        events=EventStore(db),
        owner=lambda: owner_user_id(settings),
    )
    return console, db
