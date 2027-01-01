"""``init`` (create your settings) and ``doctor`` (check them)."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

from .brain_setup import build_calendar, build_mailbox
from .config import Settings
from .control_setup import build_secrets
from .core.preferences import timezone_from_name
from .integrations.http import HttpConnectionPool
from .observability import read_secret_optional
from .services.brain.workspace import SERVERS, Workspace, workspace_path

ENV_TEMPLATE = Path(__file__).resolve().parent / "templates" / "env.example"

OK = "ok"
MISSING = "missing"  # the assistant will not work without it
OFF = "off"  # an optional part is not set up


def init_project(folder: str, *, native=False) -> list[str]:
    """Create ``.env`` and ``data/workspace``; existing files are left alone."""
    root = Path(folder)
    done: list[str] = []
    env = root / ".env"
    if not env.exists():
        text = ENV_TEMPLATE.read_text(encoding="utf-8")
        if hasattr(os, "getuid"):
            text = text.replace("PUID=1000", f"PUID={os.getuid()}")
            text = text.replace("PGID=1000", f"PGID={os.getgid()}")
        if native:
            data = (root / "data").resolve().as_posix().replace("'", "\\'")
            text = text.replace("/data/matrix.sqlite3", f"'{data}/matrix.sqlite3'")
            text = text.replace("/data/yandex-session.json", f"'{data}/yandex-session.json'")
            text = text.replace("http://host.docker.internal:4096", "http://127.0.0.1:4096")
            text = text.replace("TELEGRAM_BRIDGE_ENABLED=1", "TELEGRAM_BRIDGE_ENABLED=0")
            text += f"\nYANDEX_X_TOKEN_PATH='{data}/yandex-x-token'\n"
            text += f"MATRIX_CLI_TOKEN={secrets.token_urlsafe(32)}\n"
        root.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        done.append(str(env))
    workspace = root / "data" / "workspace"
    done += [str(workspace / name) for name in Workspace(str(workspace)).ensure()]
    return done


def _status(url: str, headers: dict) -> str:
    try:
        response = HttpConnectionPool(default_timeout=8).request(
            "GET", url, headers=headers, timeout=8
        )
    except Exception as exc:
        return f"not answering ({type(exc).__name__})"
    return "" if response.status == 200 else f"answered {response.status}"


def check_settings(settings: Settings, probe=_status) -> list[tuple[str, str, str]]:
    """Return ``(state, part, hint)`` rows. Secret values are never included."""
    rows: list[tuple[str, str, str]] = []

    def row(good: bool, part: str, hint: str, otherwise: str = MISSING) -> None:
        rows.append((OK if good else otherwise, part, "" if good else hint))

    go_key = settings.opencode_go_api_key or read_secret_optional(
        settings.opencode_go_api_key_path
    )
    secrets = build_secrets(settings)
    others = any(secrets.has(name) for name in ("openai", "anthropic", "openrouter"))
    row(
        bool(go_key),
        "OpenCode Go key",
        "set OPENCODE_GO_API_KEY, or use another provider (`matrix providers`)",
        OFF if others else MISSING,
    )
    if go_key:
        problem = probe(
            settings.opencode_go_base_url.rstrip("/") + "/v1/models",
            {"Authorization": f"Bearer {go_key}", "User-Agent": "matrix-alice/2.0"},
        )
        row(not problem, "OpenCode Go reachable", problem)

    token = settings.telegram_bot_token or read_secret_optional(
        settings.telegram_bot_token_path
    )
    row(bool(token), "Telegram bot", "set TELEGRAM_BOT_TOKEN", OFF)
    if token:
        row(
            settings.telegram_bridge_enabled,
            "Telegram chat",
            "set TELEGRAM_BRIDGE_ENABLED=1",
        )
        row(
            bool(
                settings.telegram_owner_user_ids
                or settings.telegram_chat_id
                or settings.telegram_allowed_user_ids
                or settings.telegram_allowed_chat_ids
            ),
            "Telegram owner",
            "set TELEGRAM_OWNER_USER_IDS, otherwise nobody is let in",
        )

    row(
        bool(settings.webhook_skill_id or settings.webhook_user_allowlist)
        or not settings.webhook_verify_skill_id,
        "Alice skill",
        "set WEBHOOK_SKILL_ID to use the skill",
        OFF,
    )
    station = settings.yandex_x_token or read_secret_optional(
        settings.yandex_x_token_path
    )
    row(bool(station), "Yandex speaker", "set YANDEX_X_TOKEN", OFF)

    for part, source, hint in (
        ("Mail", build_mailbox(settings), "set MAIL_IMAP_HOST, MAIL_USER, MAIL_PASSWORD"),
        (
            "Calendar",
            build_calendar(settings),
            "set CALDAV_URL, CALDAV_USER, CALDAV_PASSWORD",
        ),
    ):
        if not source.available:
            rows.append((OFF, part, hint))
            continue
        try:
            source.check()
        except Exception as exc:
            row(False, part, f"not answering ({type(exc).__name__})")
        else:
            row(True, part, "")

    if not settings.opencode_base_url:
        rows.append((OFF, "OpenCode server tasks", "set OPENCODE_BASE_URL"))
    else:
        password = settings.opencode_password or read_secret_optional(
            settings.opencode_password_path
        )
        from base64 import b64encode

        auth = b64encode(f"{settings.opencode_user}:{password}".encode()).decode()
        problem = probe(
            settings.opencode_base_url.rstrip("/") + "/api/agent",
            {"Authorization": f"Basic {auth}"},
        )
        row(not problem, "OpenCode server tasks", problem)

    row(
        timezone_from_name(settings.user_timezone) is not None,
        "Time zone",
        "USER_TIMEZONE is not a known zone",
    )
    servers = Workspace(workspace_path(settings)).read(SERVERS)
    row(
        bool(servers),
        "About your servers",
        f"describe them in {workspace_path(settings)}/{SERVERS}",
        OFF,
    )
    return rows
