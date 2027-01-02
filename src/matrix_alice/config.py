"""Runtime configuration for Matrix Alice.

All environment-dependent values live here.  The defaults reproduce the
original single-file application; every setting can be overridden explicitly
when constructing services in tests or alternative deployments.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.lower() not in ("0", "false", "no", "off")


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return int(raw)


def _answer_command(skill_name: str) -> str:
    """The phrase that makes the station open the skill and read the answer."""
    first = str(skill_name or "").split(",")[0].strip()
    return f"скажи {first or 'ии агенту'} ответ"


def _beside_database(name: str) -> str:
    """A data folder next to the database, the one place that is writable."""
    database = os.environ.get(
        "MATRIX_DB_PATH", "/root/.cache/matrix-alice/matrix.sqlite3"
    )
    return os.path.join(os.path.dirname(database) or ".", name)


@dataclass(frozen=True)
class Settings:
    """All runtime knobs and infrastructure endpoints."""

    # OpenCode HTTP API (agent backend)
    opencode_base_url: str = "http://127.0.0.1:4096"
    opencode_user: str = "opencode"
    opencode_dir: str = "/srv/alice-workspace"
    opencode_password_path: str = "/root/.secrets/opencode-deploy-password"
    opencode_password: str = ""
    agent_timeout: int = 900
    opencode_agent: str = ""

    # OpenCode Go direct model path for simple questions (fast, no agent tools)
    opencode_go_base_url: str = "https://opencode.ai/inference/go"
    opencode_go_model: str = "deepseek-v4.1-flash-fast"
    opencode_go_api_key_path: str = "/root/.secrets/opencode-go-api-key"
    opencode_go_api_key: str = ""
    opencode_go_timeout: float = 30.0
    direct_enabled: bool = True
    direct_max_tokens: int = 600
    direct_history_messages: int = 12
    # Deep direct questions use a stronger model with more thinking; simple
    # questions keep the fastest model/effort pair.
    direct_deep_model: str = "deepseek-v4.1-flash"
    direct_reasoning_effort: str = "low"
    direct_deep_reasoning_effort: str = "high"
    # Inline wait in the webhook for simple questions (Yandex budget is 4.5s).
    direct_inline_wait_sec: float = 3.5
    direct_fallback_model: str = ""

    # Shared prompt context assembly and OpenCode session compaction
    agent_context_budget_chars: int = 8000
    agent_context_compact_tokens: int = 150000
    agent_context_compact_delivery: str = "steer"
    agent_context_compact_max_retries: int = 2
    agent_context_compact_retry_delay_sec: float = 0.2
    agent_context_max_compactions: int = 2

    # LLM resilience (retries and circuit breakers)
    llm_retry_attempts: int = 3
    llm_retry_backoff_seconds: float = 0.5
    llm_retry_max_backoff_seconds: float = 2.0
    llm_retry_jitter: float = 0.0
    llm_circuit_failure_threshold: int = 5
    llm_circuit_recovery_seconds: float = 30.0

    # OpenCode agent model policy per Jev tier (quick / standard / deep).
    agent_model_provider: str = "opencode-go"
    agent_model_quick: str = "deepseek-v4.1-flash-fast"
    agent_model_standard: str = "deepseek-v4.1-flash-fast"
    agent_model_deep: str = "deepseek-v4.1-flash-fast"
    agent_variant_quick: str = "low"
    agent_variant_standard: str = "high"
    agent_variant_deep: str = "max"

    # Second server (second VPS) used by the agent over SSH
    second_ssh: str = ""

    # Direct Yandex Quasar cloud path
    yandex_station_id: str = ""
    yandex_x_token_path: str = "/root/.secrets/yandex-x-token"
    yandex_session_path: str = "/root/.cache/matrix-alice/yandex-session.json"
    yandex_x_token: str = ""

    # Jev (TypeSafe System One) structured decision model
    jev_url: str = "https://opencode.ai/zen/v1/systemone"
    jev_model: str = "jev-1.13-free"
    jev_timeout: float = 1.5
    jev_enabled: bool = True
    jev_confirm_risky: bool = True
    jev_risky_threshold: float = 0.85
    jev_cooldown_sec: int = 60
    jev_send_context: bool = True
    jev_api_key_path: str = "/root/.secrets/jev-api-key"

    # Limits and timing
    max_tts: int = 1200
    max_dialog_text: int = 1000
    session_ttl: int = 60 * 60
    cleanup_interval: int = 120
    progress_interval: int = 60
    progress_poll: int = 15
    dialog_mode_default: bool = True
    answer_command: str = "скажи ии агенту ответ"
    # The direct line: see services/dialogue/line.py.
    alice_line: bool = False  # open without saying «прямая линия»
    line_listen_rounds: int = 3  # times to listen again when nothing is said
    line_listen_sec: float = 9.0
    line_wait_rounds: int = 9  # «still working» calls during a long task
    line_progress_sec: float = 20.0
    # Your skill's spoken name(s), comma separated; see ``answer_command``.
    skill_name: str = ""
    yandex_phrase_limit: int = 100
    # Optional short inline wait: >0 lets a very fast agent answer inside the webhook.
    inline_wait_sec: float = 0.0
    progress_start_delay: float = 5.0
    answer_trigger_delay: float = 1.0

    # Persistent state (SQLite: memory, reminders, preferences, metrics)
    storage_path: str = "/root/.cache/matrix-alice/matrix.sqlite3"

    # Long-term memory and conversation summaries
    memory_enabled: bool = True
    memory_context_limit: int = 6
    memory_history_limit: int = 8
    memory_summary_enabled: bool = True
    memory_summary_every: int = 8
    memory_auto_profile: bool = True
    memory_retrieval_enabled: bool = True
    memory_transcript_max_messages: int = 1000
    memory_transcript_max_age_days: int = 180
    memory_relevance_decay_days: float = 30.0
    memory_context_chars: int = 1200

    # Telegram bridge and proactive notifications
    telegram_bot_token_path: str = "/root/.secrets/telegram-bot-token"
    telegram_bot_token: str = ""
    telegram_chat_id_path: str = "/root/.secrets/telegram-chat-id"
    telegram_chat_id: str = ""
    telegram_bridge_enabled: bool = False
    telegram_poll_timeout: int = 25
    telegram_allowed_chat_ids: str = ""
    telegram_send_command: str = ""
    telegram_long_answer_threshold: int = 900

    # Telegram access roles, command layer and limits
    telegram_owner_user_ids: str = ""
    telegram_allowed_user_ids: str = ""
    telegram_access_mode: str = "allowlist"
    telegram_blocked_reply: bool = True
    telegram_bot_username: str = ""
    telegram_rate_limit_per_min: int = 60
    telegram_rate_limit_burst: int = 20
    telegram_command_log_enabled: bool = True
    telegram_log_lines_default: int = 60
    telegram_log_lines_max: int = 300
    telegram_max_upload_mb: int = 20
    telegram_max_voice_seconds: int = 300
    telegram_alert_chat_id: str = ""
    telegram_alert_mute_minutes: int = 60
    telegram_alert_check_interval: float = 60.0
    telegram_digest_sections: str = "server,work,jobs,personal"
    telegram_voice_replies_default: str = "off"
    telegram_stt_provider: str = ""
    telegram_stt_base_url: str = ""
    telegram_stt_model: str = ""
    telegram_stt_api_key_path: str = ""
    telegram_stt_api_key: str = ""
    telegram_tts_provider: str = ""
    telegram_tts_base_url: str = ""
    telegram_tts_model: str = ""
    telegram_tts_voice: str = ""
    telegram_tts_folder_id: str = ""
    telegram_tts_api_key_path: str = ""
    telegram_tts_api_key: str = ""
    telegram_media_dir: str = "/root/.cache/matrix-alice/telegram-media"
    telegram_export_dir: str = "/root/.cache/matrix-alice/exports"
    update_notice_path: str = "/root/.cache/matrix-alice/update-notice.json"
    # Where the server's automatic updater takes new versions from.
    update_repository: str = "https://github.com/maivand-rahmani/matrix.git"
    update_ref: str = "main"
    telegram_export_ttl_seconds: int = 3600
    telegram_export_max_messages: int = 5000
    telegram_webapp_url: str = ""
    # The Mini App's public HTTPS address; empty keeps to chat buttons.
    telegram_miniapp_url: str = ""
    # Telegram refuses message widgets from ordinary bots since November 2026.
    telegram_widgets_enabled: bool = False
    matrix_log_path: str = "/var/log/matrix-alice.log"
    opencode_log_path: str = ""
    caddy_log_path: str = ""
    second_health_timeout: float = 2.0
    second_health_cache_seconds: int = 60

    # Reminders, scheduler and local personal data
    scheduler_enabled: bool = True
    scheduler_poll: float = 5.0
    user_timezone: str = "Europe/Moscow"
    weather_city: str = ""  # empty: the city named by the timezone
    identity_enabled: bool = True
    identity_link_ttl_seconds: int = 600
    morning_brief_time: str = ""
    morning_brief_user: str = ""

    # Dialogue preferences and quiet hours
    preferences_enabled: bool = True

    # Health watchdog
    watchdog_enabled: bool = True
    watchdog_interval: int = 300
    disk_warn_percent: int = 85
    mem_warn_percent: int = 90
    cert_warn_days: int = 14
    watchdog_domain: str = ""

    # Request metrics and statistics
    metrics_enabled: bool = True

    # Durable delivery outbox and Telegram offset persistence
    delivery_outbox_enabled: bool = True
    delivery_outbox_max_attempts: int = 5
    delivery_outbox_backoff_seconds: float = 2.0
    delivery_outbox_max_backoff_seconds: float = 300.0
    delivery_retry_interval: float = 30.0
    telegram_offset_persist: bool = True

    # Durable jobs and scheduler retry policy
    jobs_retention_days: int = 30
    job_max_attempts: int = 3
    job_stale_seconds: int = 3600
    scheduler_retry_attempts: int = 3
    scheduler_retry_backoff_seconds: float = 60.0
    scheduler_retry_max_backoff_seconds: float = 3600.0
    scheduler_max_workers: int = 4
    scheduler_async_dispatch: bool = False

    # Security policy, audit trail and log redaction
    agent_permission_profile_enabled: bool = True
    audit_enabled: bool = True
    audit_retention_days: int = 90
    log_redaction_enabled: bool = True

    # Background maintenance and observability
    maintenance_enabled: bool = True
    maintenance_interval: int = 3600
    metrics_retention_days: int = 30
    trace_id_enabled: bool = True

    # Webhook security
    webhook_skill_id: str = ""
    webhook_verify_skill_id: bool = True
    webhook_user_allowlist: str = ""
    webhook_rate_limit_per_min: int = 60
    webhook_rate_limit_burst: int = 20
    debug_endpoints_allow_remote: bool = False

    # Deterministic dangerous-command policy
    risk_policy_enabled: bool = True

    # The agent: one tool-calling loop for chat and voice.
    assistant_name: str = "Матрикс"
    brain_enabled: bool = True
    brain_model: str = ""  # empty: use opencode_go_model
    brain_reasoning_effort: str = "low"
    brain_max_tokens: int = 4000
    brain_max_steps: int = 8
    brain_timeout: float = 90.0
    brain_history_messages: int = 12
    brain_web_enabled: bool = True
    brain_stream: bool = False  # opt-in drafts; Telegram clients can leave blank space
    # The agent's own background checks (read only).
    brain_watch_enabled: bool = True
    brain_watch_model: str = "deepseek-v4.1-flash"
    brain_watch_interval_min: int = 15
    brain_watch_routine_hours: float = 2.0  # 0: only when something is new
    brain_watch_lead_min: int = 60  # how early to mention an event
    brain_watch_quiet: str = "23:00-08:00"  # empty: never quiet
    # Mail (read only) and calendar, each with an app password; empty: off.
    mail_imap_host: str = ""
    mail_imap_port: int = 993
    mail_user: str = ""
    mail_password: str = ""
    caldav_url: str = ""
    caldav_user: str = ""
    caldav_password: str = ""
    workspace_dir: str = ""  # empty: "workspace" next to the database
    plugins_dir: str = ""  # empty: no extra tools
    # Matrix 0.2: secrets, extensions and devices.
    secrets_file: str = ""  # empty: "secrets.json" next to the database
    extensions_dir: str = ""  # empty: "extensions" next to the database
    nodes_enabled: bool = True
    nodes_allow_public: bool = False  # device API reachable through a proxy
    api_token: str = ""  # for the channel and event API; empty: API off
    cli_token: str = ""  # separate loopback-only owner access
    runtime_enabled: bool = True

    # Webhook listener
    host: str = "127.0.0.1"
    port: int = 8080

    def with_overrides(self, **changes) -> "Settings":
        return replace(self, **changes)


def load_settings() -> Settings:
    """Build Settings from the process environment (defaults reproduce app.py)."""
    return Settings(
        opencode_base_url=os.environ.get(
            "OPENCODE_BASE_URL", "http://127.0.0.1:4096"
        ),
        opencode_user=os.environ.get("OPENCODE_USER", "opencode").strip(),
        opencode_dir=os.environ.get("OPENCODE_DIR", "/srv/alice-workspace"),
        opencode_password_path=os.environ.get(
            "OPENCODE_PASSWORD_PATH", "/root/.secrets/opencode-deploy-password"
        ),
        opencode_password=os.environ.get("OPENCODE_PASSWORD", "").strip(),
        agent_timeout=_env_int("AGENT_TIMEOUT", 900),
        opencode_agent=os.environ.get("OPENCODE_AGENT", "").strip(),
        second_ssh=os.environ.get("SECOND_SERVER_SSH", "").strip(),
        opencode_go_base_url=os.environ.get(
            "OPENCODE_GO_BASE_URL", "https://opencode.ai/inference/go"
        ),
        opencode_go_model=os.environ.get(
            "OPENCODE_GO_MODEL", "deepseek-v4.1-flash-fast"
        ),
        opencode_go_api_key_path=os.environ.get(
            "OPENCODE_GO_API_KEY_PATH", "/root/.secrets/opencode-go-api-key"
        ),
        opencode_go_api_key=os.environ.get("OPENCODE_GO_API_KEY", "").strip(),
        opencode_go_timeout=_env_float("OPENCODE_GO_TIMEOUT", 30.0),
        direct_enabled=_env_bool("DIRECT_ENABLED", True),
        direct_max_tokens=_env_int("DIRECT_MAX_TOKENS", 600),
        direct_history_messages=_env_int("DIRECT_HISTORY_MESSAGES", 12),
        direct_deep_model=os.environ.get(
            "DIRECT_DEEP_MODEL", "deepseek-v4.1-flash"
        ),
        direct_reasoning_effort=os.environ.get(
            "DIRECT_REASONING_EFFORT", "low"
        ).strip(),
        direct_deep_reasoning_effort=os.environ.get(
            "DIRECT_DEEP_REASONING_EFFORT", "high"
        ).strip(),
        direct_inline_wait_sec=_env_float("DIRECT_INLINE_WAIT_SEC", 3.5),
        direct_fallback_model=os.environ.get("DIRECT_FALLBACK_MODEL", "").strip(),
        agent_context_budget_chars=_env_int("AGENT_CONTEXT_BUDGET_CHARS", 8000),
        agent_context_compact_tokens=_env_int(
            "AGENT_CONTEXT_COMPACT_TOKENS", 150000
        ),
        agent_context_compact_delivery=os.environ.get(
            "AGENT_CONTEXT_COMPACT_DELIVERY", "steer"
        ).strip(),
        agent_context_compact_max_retries=_env_int(
            "AGENT_CONTEXT_COMPACT_MAX_RETRIES", 2
        ),
        agent_context_compact_retry_delay_sec=_env_float(
            "AGENT_CONTEXT_COMPACT_RETRY_DELAY_SEC", 0.2
        ),
        agent_context_max_compactions=_env_int(
            "AGENT_CONTEXT_MAX_COMPACTIONS", 2
        ),
        llm_retry_attempts=_env_int("LLM_RETRY_ATTEMPTS", 3),
        llm_retry_backoff_seconds=_env_float("LLM_RETRY_BACKOFF_SECONDS", 0.5),
        llm_retry_max_backoff_seconds=_env_float(
            "LLM_RETRY_MAX_BACKOFF_SECONDS", 2.0
        ),
        llm_retry_jitter=_env_float("LLM_RETRY_JITTER", 0.0),
        llm_circuit_failure_threshold=_env_int(
            "LLM_CIRCUIT_FAILURE_THRESHOLD", 5
        ),
        llm_circuit_recovery_seconds=_env_float(
            "LLM_CIRCUIT_RECOVERY_SECONDS", 30.0
        ),
        agent_model_provider=os.environ.get(
            "OPENCODE_AGENT_PROVIDER", "opencode-go"
        ).strip(),
        agent_model_quick=os.environ.get(
            "OPENCODE_AGENT_MODEL_QUICK", "deepseek-v4.1-flash-fast"
        ),
        agent_model_standard=os.environ.get(
            "OPENCODE_AGENT_MODEL_STANDARD", "deepseek-v4.1-flash-fast"
        ),
        agent_model_deep=os.environ.get(
            "OPENCODE_AGENT_MODEL_DEEP", "deepseek-v4.1-flash-fast"
        ),
        agent_variant_quick=os.environ.get(
            "OPENCODE_AGENT_VARIANT_QUICK", "low"
        ).strip(),
        agent_variant_standard=os.environ.get(
            "OPENCODE_AGENT_VARIANT_STANDARD", "high"
        ).strip(),
        agent_variant_deep=os.environ.get(
            "OPENCODE_AGENT_VARIANT_DEEP", "max"
        ).strip(),
        yandex_station_id=os.environ.get(
            "YANDEX_STATION_DEVICE_ID", ""
        ),
        yandex_x_token_path=os.environ.get(
            "YANDEX_X_TOKEN_PATH", "/root/.secrets/yandex-x-token"
        ),
        yandex_session_path=os.environ.get(
            "YANDEX_SESSION_PATH",
            "/root/.cache/matrix-alice/yandex-session.json",
        ),
        yandex_x_token=os.environ.get("YANDEX_X_TOKEN", "").strip(),
        jev_url=os.environ.get(
            "JEV_URL", "https://opencode.ai/zen/v1/systemone"
        ),
        jev_model=os.environ.get("JEV_MODEL", "jev-1.13-free"),
        jev_timeout=_env_float("JEV_TIMEOUT", 1.5),
        jev_enabled=_env_bool("JEV_ENABLED", True),
        jev_confirm_risky=_env_bool("JEV_CONFIRM_RISKY", True),
        jev_risky_threshold=_env_float("JEV_RISKY_THRESHOLD", 0.85),
        jev_send_context=_env_bool("JEV_SEND_CONTEXT", True),
        jev_api_key_path=os.environ.get(
            "JEV_API_KEY_PATH", "/root/.secrets/jev-api-key"
        ),
        answer_command=os.environ.get("ANSWER_COMMAND", "").strip()
        or _answer_command(os.environ.get("SKILL_NAME", "")),
        skill_name=os.environ.get("SKILL_NAME", "").strip(),
        alice_line=_env_bool("ALICE_LINE", False),
        line_listen_rounds=_env_int("LINE_LISTEN_ROUNDS", 3),
        line_listen_sec=_env_float("LINE_LISTEN_SEC", 9.0),
        line_wait_rounds=_env_int("LINE_WAIT_ROUNDS", 9),
        line_progress_sec=_env_float("LINE_PROGRESS_SEC", 20.0),
        yandex_phrase_limit=_env_int("YANDEX_PHRASE_LIMIT", 100),
        storage_path=os.environ.get(
            "MATRIX_DB_PATH", "/root/.cache/matrix-alice/matrix.sqlite3"
        ),
        memory_enabled=_env_bool("MEMORY_ENABLED", True),
        memory_context_limit=_env_int("MEMORY_CONTEXT_LIMIT", 6),
        memory_history_limit=_env_int("MEMORY_HISTORY_LIMIT", 8),
        memory_summary_enabled=_env_bool("MEMORY_SUMMARY_ENABLED", True),
        memory_summary_every=_env_int("MEMORY_SUMMARY_EVERY", 8),
        memory_auto_profile=_env_bool("MEMORY_AUTO_PROFILE", True),
        memory_retrieval_enabled=_env_bool("MEMORY_RETRIEVAL_ENABLED", True),
        memory_transcript_max_messages=_env_int(
            "MEMORY_TRANSCRIPT_MAX_MESSAGES", 1000
        ),
        memory_transcript_max_age_days=_env_int(
            "MEMORY_TRANSCRIPT_MAX_AGE_DAYS", 180
        ),
        memory_relevance_decay_days=_env_float(
            "MEMORY_RELEVANCE_DECAY_DAYS", 30.0
        ),
        memory_context_chars=_env_int("MEMORY_CONTEXT_CHARS", 1200),
        telegram_bot_token_path=os.environ.get(
            "TELEGRAM_BOT_TOKEN_PATH", "/root/.secrets/telegram-bot-token"
        ),
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id_path=os.environ.get(
            "TELEGRAM_CHAT_ID_PATH", "/root/.secrets/telegram-chat-id"
        ),
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        telegram_bridge_enabled=_env_bool("TELEGRAM_BRIDGE_ENABLED", False),
        telegram_poll_timeout=_env_int("TELEGRAM_POLL_TIMEOUT", 25),
        telegram_allowed_chat_ids=os.environ.get(
            "TELEGRAM_ALLOWED_CHAT_IDS", ""
        ).strip(),
        telegram_send_command=os.environ.get("TELEGRAM_SEND_COMMAND", "").strip(),
        telegram_long_answer_threshold=_env_int(
            "TELEGRAM_LONG_ANSWER_THRESHOLD", 900
        ),
        telegram_owner_user_ids=os.environ.get(
            "TELEGRAM_OWNER_USER_IDS", ""
        ).strip(),
        telegram_allowed_user_ids=os.environ.get(
            "TELEGRAM_ALLOWED_USER_IDS", ""
        ).strip(),
        telegram_access_mode=os.environ.get(
            "TELEGRAM_ACCESS_MODE", "allowlist"
        ).strip() or "allowlist",
        telegram_blocked_reply=_env_bool("TELEGRAM_BLOCKED_REPLY", True),
        telegram_bot_username=os.environ.get(
            "TELEGRAM_BOT_USERNAME", ""
        ).strip().lstrip("@"),
        telegram_rate_limit_per_min=_env_int(
            "TELEGRAM_RATE_LIMIT_PER_MIN", 60
        ),
        telegram_rate_limit_burst=_env_int("TELEGRAM_RATE_LIMIT_BURST", 20),
        telegram_command_log_enabled=_env_bool(
            "TELEGRAM_COMMAND_LOG_ENABLED", True
        ),
        telegram_log_lines_default=_env_int(
            "TELEGRAM_LOG_LINES_DEFAULT", 60
        ),
        telegram_log_lines_max=_env_int("TELEGRAM_LOG_LINES_MAX", 300),
        telegram_max_upload_mb=_env_int("TELEGRAM_MAX_UPLOAD_MB", 20),
        telegram_max_voice_seconds=_env_int(
            "TELEGRAM_MAX_VOICE_SECONDS", 300
        ),
        telegram_alert_chat_id=os.environ.get(
            "TELEGRAM_ALERT_CHAT_ID", ""
        ).strip(),
        telegram_alert_mute_minutes=_env_int(
            "TELEGRAM_ALERT_MUTE_MINUTES", 60
        ),
        telegram_alert_check_interval=_env_float(
            "TELEGRAM_ALERT_CHECK_INTERVAL", 60.0
        ),
        telegram_digest_sections=os.environ.get(
            "TELEGRAM_DIGEST_SECTIONS", "server,work,jobs,personal"
        ).strip(),
        telegram_voice_replies_default=os.environ.get(
            "TELEGRAM_VOICE_REPLIES_DEFAULT", "off"
        ).strip() or "off",
        telegram_stt_provider=os.environ.get(
            "TELEGRAM_STT_PROVIDER", ""
        ).strip(),
        telegram_stt_base_url=os.environ.get(
            "TELEGRAM_STT_BASE_URL", ""
        ).strip(),
        telegram_stt_model=os.environ.get(
            "TELEGRAM_STT_MODEL", ""
        ).strip(),
        telegram_stt_api_key_path=os.environ.get(
            "TELEGRAM_STT_API_KEY_PATH", ""
        ).strip(),
        telegram_stt_api_key=os.environ.get(
            "TELEGRAM_STT_API_KEY", ""
        ).strip(),
        telegram_tts_provider=os.environ.get(
            "TELEGRAM_TTS_PROVIDER", ""
        ).strip(),
        telegram_tts_base_url=os.environ.get(
            "TELEGRAM_TTS_BASE_URL", ""
        ).strip(),
        telegram_tts_model=os.environ.get(
            "TELEGRAM_TTS_MODEL", ""
        ).strip(),
        telegram_tts_voice=os.environ.get(
            "TELEGRAM_TTS_VOICE", ""
        ).strip(),
        telegram_tts_folder_id=os.environ.get(
            "TELEGRAM_TTS_FOLDER_ID", ""
        ).strip(),
        telegram_tts_api_key_path=os.environ.get(
            "TELEGRAM_TTS_API_KEY_PATH", ""
        ).strip(),
        telegram_tts_api_key=os.environ.get(
            "TELEGRAM_TTS_API_KEY", ""
        ).strip(),
        telegram_media_dir=os.environ.get(
            "TELEGRAM_MEDIA_DIR", _beside_database("telegram-media")
        ).strip(),
        # Written by the server's automatic updater, outside the program.
        update_notice_path=_beside_database("update-notice.json"),
        update_repository=os.environ.get("MATRIX_REPO", "").strip()
        or Settings.update_repository,
        update_ref=os.environ.get("MATRIX_REF", "").strip() or Settings.update_ref,
        telegram_export_dir=os.environ.get(
            "TELEGRAM_EXPORT_DIR", _beside_database("exports")
        ).strip(),
        telegram_export_ttl_seconds=_env_int(
            "TELEGRAM_EXPORT_TTL_SECONDS", 3600
        ),
        telegram_export_max_messages=_env_int(
            "TELEGRAM_EXPORT_MAX_MESSAGES", 5000
        ),
        telegram_webapp_url=os.environ.get(
            "TELEGRAM_WEBAPP_URL", ""
        ).strip(),
        telegram_miniapp_url=os.environ.get(
            "TELEGRAM_MINIAPP_URL", ""
        ).strip(),
        telegram_widgets_enabled=_env_bool("TELEGRAM_WIDGETS", False),
        matrix_log_path=os.environ.get(
            "MATRIX_LOG_PATH", "/var/log/matrix-alice.log"
        ).strip(),
        opencode_log_path=os.environ.get(
            "OPENCODE_LOG_PATH", ""
        ).strip(),
        caddy_log_path=os.environ.get("CADDY_LOG_PATH", "").strip(),
        second_health_timeout=_env_float("SECOND_HEALTH_TIMEOUT", 2.0),
        second_health_cache_seconds=_env_int(
            "SECOND_HEALTH_CACHE_SECONDS", 60
        ),
        scheduler_enabled=_env_bool("SCHEDULER_ENABLED", True),
        scheduler_poll=_env_float("SCHEDULER_POLL", 5.0),
        weather_city=os.environ.get("WEATHER_CITY", "").strip(),
        user_timezone=os.environ.get("USER_TIMEZONE", "Europe/Moscow").strip(),
        identity_enabled=_env_bool("IDENTITY_ENABLED", True),
        identity_link_ttl_seconds=_env_int("IDENTITY_LINK_TTL_SECONDS", 600),
        morning_brief_time=os.environ.get("MORNING_BRIEF_TIME", "").strip(),
        morning_brief_user=os.environ.get("MORNING_BRIEF_USER", "").strip(),
        preferences_enabled=_env_bool("PREFERENCES_ENABLED", True),
        watchdog_enabled=_env_bool("WATCHDOG_ENABLED", True),
        watchdog_interval=_env_int("WATCHDOG_INTERVAL", 300),
        disk_warn_percent=_env_int("DISK_WARN_PERCENT", 85),
        mem_warn_percent=_env_int("MEM_WARN_PERCENT", 90),
        cert_warn_days=_env_int("CERT_WARN_DAYS", 14),
        watchdog_domain=os.environ.get(
            "WATCHDOG_DOMAIN", ""
        ).strip(),
        metrics_enabled=_env_bool("METRICS_ENABLED", True),
        delivery_outbox_enabled=_env_bool("DELIVERY_OUTBOX_ENABLED", True),
        delivery_outbox_max_attempts=_env_int(
            "DELIVERY_OUTBOX_MAX_ATTEMPTS", 5
        ),
        delivery_outbox_backoff_seconds=_env_float(
            "DELIVERY_OUTBOX_BACKOFF_SECONDS", 2.0
        ),
        delivery_outbox_max_backoff_seconds=_env_float(
            "DELIVERY_OUTBOX_MAX_BACKOFF_SECONDS", 300.0
        ),
        delivery_retry_interval=_env_float("DELIVERY_RETRY_INTERVAL", 30.0),
        telegram_offset_persist=_env_bool("TELEGRAM_OFFSET_PERSIST", True),
        jobs_retention_days=_env_int("JOBS_RETENTION_DAYS", 30),
        job_max_attempts=_env_int("JOB_MAX_ATTEMPTS", 3),
        job_stale_seconds=_env_int("JOB_STALE_SECONDS", 3600),
        scheduler_retry_attempts=_env_int("SCHEDULER_RETRY_ATTEMPTS", 3),
        scheduler_retry_backoff_seconds=_env_float(
            "SCHEDULER_RETRY_BACKOFF_SECONDS", 60.0
        ),
        scheduler_retry_max_backoff_seconds=_env_float(
            "SCHEDULER_RETRY_MAX_BACKOFF_SECONDS", 3600.0
        ),
        scheduler_max_workers=_env_int("SCHEDULER_MAX_WORKERS", 4),
        scheduler_async_dispatch=_env_bool("SCHEDULER_ASYNC_DISPATCH", False),
        agent_permission_profile_enabled=_env_bool(
            "AGENT_PERMISSION_PROFILE_ENABLED", True
        ),
        audit_enabled=_env_bool("AUDIT_ENABLED", True),
        audit_retention_days=_env_int("AUDIT_RETENTION_DAYS", 90),
        log_redaction_enabled=_env_bool("LOG_REDACTION_ENABLED", True),
        maintenance_enabled=_env_bool("MAINTENANCE_ENABLED", True),
        maintenance_interval=_env_int("MAINTENANCE_INTERVAL", 3600),
        metrics_retention_days=_env_int("METRICS_RETENTION_DAYS", 30),
        trace_id_enabled=_env_bool("TRACE_ID_ENABLED", True),
        webhook_skill_id=os.environ.get(
            "WEBHOOK_SKILL_ID", ""
        ).strip(),
        webhook_verify_skill_id=_env_bool("WEBHOOK_VERIFY_SKILL_ID", True),
        webhook_user_allowlist=os.environ.get(
            "WEBHOOK_USER_ALLOWLIST", ""
        ).strip(),
        webhook_rate_limit_per_min=_env_int(
            "WEBHOOK_RATE_LIMIT_PER_MIN", 60
        ),
        webhook_rate_limit_burst=_env_int("WEBHOOK_RATE_LIMIT_BURST", 20),
        debug_endpoints_allow_remote=_env_bool(
            "DEBUG_ENDPOINTS_ALLOW_REMOTE", False
        ),
        risk_policy_enabled=_env_bool("RISK_POLICY_ENABLED", True),
        assistant_name=os.environ.get("ASSISTANT_NAME", "").strip() or "Матрикс",
        brain_enabled=_env_bool("BRAIN_ENABLED", True),
        brain_model=os.environ.get("BRAIN_MODEL", "").strip(),
        brain_reasoning_effort=os.environ.get(
            "BRAIN_REASONING_EFFORT", "low"
        ).strip(),
        brain_max_tokens=_env_int("BRAIN_MAX_TOKENS", 4000),
        brain_max_steps=_env_int("BRAIN_MAX_STEPS", 8),
        brain_timeout=_env_float("BRAIN_TIMEOUT", 90.0),
        brain_history_messages=_env_int("BRAIN_HISTORY_MESSAGES", 12),
        brain_web_enabled=_env_bool("BRAIN_WEB_ENABLED", True),
        brain_stream=_env_bool("BRAIN_STREAM", False),
        brain_watch_enabled=_env_bool("BRAIN_WATCH_ENABLED", True),
        brain_watch_model=os.environ.get("BRAIN_WATCH_MODEL", "").strip()
        or "deepseek-v4.1-flash",
        brain_watch_interval_min=_env_int("BRAIN_WATCH_INTERVAL_MIN", 15),
        brain_watch_routine_hours=_env_float("BRAIN_WATCH_ROUTINE_HOURS", 2.0),
        brain_watch_lead_min=_env_int("BRAIN_WATCH_LEAD_MIN", 60),
        brain_watch_quiet=os.environ.get("BRAIN_WATCH_QUIET", "23:00-08:00").strip(),
        mail_imap_host=os.environ.get("MAIL_IMAP_HOST", "").strip(),
        mail_imap_port=_env_int("MAIL_IMAP_PORT", 993),
        mail_user=os.environ.get("MAIL_USER", "").strip(),
        mail_password=os.environ.get("MAIL_PASSWORD", "").strip(),
        caldav_url=os.environ.get("CALDAV_URL", "").strip(),
        caldav_user=os.environ.get("CALDAV_USER", "").strip(),
        caldav_password=os.environ.get("CALDAV_PASSWORD", "").strip(),
        workspace_dir=os.environ.get("WORKSPACE_DIR", "").strip(),
        plugins_dir=os.environ.get("PLUGINS_DIR", "").strip(),
        secrets_file=os.environ.get("MATRIX_SECRETS_PATH", "").strip(),
        extensions_dir=os.environ.get("EXTENSIONS_DIR", "").strip(),
        nodes_enabled=_env_bool("NODES_ENABLED", True),
        nodes_allow_public=_env_bool("NODES_ALLOW_PUBLIC", False),
        api_token=os.environ.get("MATRIX_API_TOKEN", "").strip(),
        cli_token=os.environ.get("MATRIX_CLI_TOKEN", "").strip(),
        runtime_enabled=_env_bool("RUNTIME_ENABLED", True),
        host=os.environ.get("BIND_ADDRESS", "127.0.0.1").strip() or "127.0.0.1",
        port=_env_int("PORT", 8080),
    )
