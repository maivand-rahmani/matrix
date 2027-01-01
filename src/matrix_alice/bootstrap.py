"""Composition root: wire settings, integrations, services and HTTP server."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

from .autonomy_setup import build_autonomy
from .brain_setup import build_brain, build_calendar
from .control_setup import build_extensions, build_secrets, data_path, owner_user_id
from .config import Settings, load_settings
from .core.dialogue import answers
from .core.dialogue.models import IncomingYandexRequest
from .core.planning import parse_reminder
from .integrations.http import HttpConnectionPool
from .integrations.weather.open_meteo import OpenMeteo
from .services.dialogue.line import Line
from .integrations.llm import JevClient, OpenCodeClient, OpenCodeGoClient
from .integrations.storage import (
    AuditStore,
    ConfigStore,
    EventStore,
    GoalStore,
    IdentityStore,
    JobStore,
    MemoryStore,
    MetricsStore,
    NodeStore,
    OutboxStore,
    PersonalStore,
    PreferencesStore,
    SqliteDatabase,
    TelegramStore,
    UsageStore,
)
from .integrations.storage.miniapp_run_store import MiniAppRunStore
from .integrations.system import SystemHealthCollector
from .integrations.telegram import TelegramClient, read_telegram_token
from .integrations.yandex.quasar import YandexQuasar
from .observability import log, read_secret, read_secret_optional
from .services.ai import ModelHub
from .services.brain import BrainRequest
from .services.config import ConfigService
from .services.control import Console
from .services.goals import GoalService
from .services.brain.doctor import Doctor
from .services.agent import (
    AgentRunner,
    ContextBuilder,
    DirectRunner,
    ProgressReporter,
    SessionContextManager,
    WorkMonitor,
)
from .services.dialogue import (
    ConversationService,
    DeliveryService,
    ProcessedRequestTracker,
    UserRegistry,
)
from .services.identity import LinkService
from .services.jobs import JobService
from .services.maintenance import MaintenanceService
from .services.memory import MemoryService
from .services.nodes import NodeService
from .services.metrics import MetricsService
from .services.miniapp import MiniApp
from .services.miniapp.tasks import MiniAppTaskService
from .services.miniapp.terminal import TerminalControl
from .services.notifications import NotificationService
from .services.personal import DigestService, PersonalService, SchedulerService
from .services.preferences import PreferenceService
from .services.security import AuditService, RequestGuard
from .services.telegram import (
    TelegramActionService,
    TelegramAgentSettingsService,
    TelegramAlertService,
    TelegramBridge,
    TelegramChannel,
    TelegramCommandRouter,
    TelegramExportService,
    TelegramPolicy,
    TelegramReplyResponder,
    TelegramVoiceService,
    TemplateService,
)
from .services.telegram.failures import FailureReporter
from .services.telegram.panels import speaker_rejects
from .services.watchdog import HealthWatchdog
from .web.http import serve_forever


@dataclass
class Application:
    settings: Settings
    http_pool: HttpConnectionPool
    opencode: OpenCodeClient
    opencode_go: OpenCodeGoClient
    yandex: YandexQuasar
    jev: JevClient
    delivery: DeliveryService
    registry: UserRegistry
    processed: ProcessedRequestTracker
    progress: ProgressReporter
    agent: AgentRunner
    direct: DirectRunner
    conversation: ConversationService
    guard: RequestGuard | None = None
    metrics: MetricsService | None = None
    memory: MemoryService | None = None
    preferences: PreferenceService | None = None
    personal: PersonalService | None = None
    jobs: JobService | None = None
    digest: DigestService | None = None
    notifications: NotificationService | None = None
    telegram_channel: TelegramChannel | None = None
    telegram_bridge: TelegramBridge | None = None
    telegram_store: object | None = None
    telegram_router: TelegramCommandRouter | None = None
    telegram_responder: TelegramReplyResponder | None = None
    telegram_alerts: TelegramAlertService | None = None
    telegram_policy: TelegramPolicy | None = None
    telegram_actions: TelegramActionService | None = None
    telegram_voice: TelegramVoiceService | None = None
    telegram_templates: TemplateService | None = None
    telegram_export: TelegramExportService | None = None
    telegram_agent_settings: object | None = None
    brain: object | None = None
    autonomy: object | None = None
    goals: object | None = None
    nodes: object | None = None
    extensions: object | None = None
    miniapp: MiniApp | None = None
    terminal: TerminalControl | None = None
    work_monitor: WorkMonitor | None = None
    scheduler: SchedulerService | None = None
    watchdog: HealthWatchdog | None = None
    identity: object | None = None
    audit: object | None = None
    maintenance: object | None = None
    outbox: object | None = None
    session_context: object | None = None
    collector: SystemHealthCollector | None = None
    db: SqliteDatabase | None = None
    stores: dict | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)

    @property
    def yandex_available(self) -> bool:
        return bool(self.yandex.available)

    @property
    def direct_available(self) -> bool:
        return bool(self.direct.available)

    @property
    def telegram_available(self) -> bool:
        channel = self.telegram_channel
        return bool(channel is not None and getattr(channel, "available", False))

    @property
    def memory_enabled(self) -> bool:
        return bool(self.memory is not None and getattr(self.memory, "enabled", False))

    @property
    def metrics_enabled(self) -> bool:
        return bool(self.metrics is not None and getattr(self.metrics, "enabled", False))

    @property
    def scheduler_running(self) -> bool:
        return bool(
            self.scheduler is not None and getattr(self.scheduler, "running", False)
        )

    def _warm(self):
        settings = self.settings
        for url, count in (
            (settings.opencode_go_base_url + "/", 2),
            (settings.jev_url, 2),
            (settings.opencode_base_url + "/", 2),
        ):
            if url == "/":  # this integration is not configured
                continue
            try:
                self.http_pool.warm(url, count=count, timeout=5.0)
            except Exception as exc:
                log("warm failed", url, repr(exc))
        if self.yandex.available:
            try:
                self.yandex.warm()
            except Exception as exc:
                log("yandex warm failed", repr(exc))

    def start_background(self):
        threading.Thread(
            target=self.registry.cleanup_loop, daemon=True
        ).start()
        threading.Thread(target=self._warm, daemon=True).start()
        starters = (
            ("scheduler", self.scheduler, "start"),
            ("watchdog", self.watchdog, "start"),
            ("telegram bridge", self.telegram_bridge, "start"),
            ("delivery retry", self.delivery, "start_retry_worker"),
            ("maintenance", self.maintenance, "start"),
        )
        for label, service, method in starters:
            if service is None:
                continue
            starter = getattr(service, method, None)
            if not callable(starter):
                continue
            try:
                starter()
            except Exception as exc:
                log(f"{label} start failed", repr(exc))
        self._start_agent()
        if self.telegram_alerts is not None:
            threading.Thread(
                target=self._alert_loop,
                name="telegram-alerts",
                daemon=True,
            ).start()
        if self.telegram_channel is not None and getattr(
            self.telegram_channel, "bot_configured", False
        ):
            threading.Thread(
                target=self._sync_telegram_menu,
                name="telegram-menu",
                daemon=True,
            ).start()

    def _start_agent(self):
        """Pick up interrupted tasks and start the agent's own checks."""
        tasks = getattr(self.brain, "tasks", None)
        watch = getattr(self.brain, "watch", None)
        stored = getattr(tasks, "stored_numbers", list)()
        goals_start = None
        if self.autonomy is not None:
            def goals_start():
                self.autonomy.start(stored)
        for label, action in (
            ("task resume", getattr(tasks, "resume", None)),
            ("agent watch", getattr(watch, "start", None)),
            ("goal runtime", goals_start),
        ):
            if action is None:
                continue
            try:
                action()
            except Exception as exc:
                log(f"{label} failed", repr(exc))

    def _evaluate_alerts(self) -> list:
        alerts = self.telegram_alerts
        if alerts is None:
            return []
        components = {}
        if self.opencode is not None:
            try:
                circuit = str(getattr(self.opencode, "circuit_state", "") or "")
            except Exception:
                circuit = ""
            if circuit:
                components["opencode"] = {"state": circuit}
        components["telegram"] = {
            "status": "ok" if self.telegram_available else "degraded"
        }
        components["storage"] = {
            "status": "ok" if self.db is not None else "degraded"
        }
        if speaker_rejects(self.settings):
            components["alice"] = {"status": "error"}
        outbox_stats = None
        if self.outbox is not None:
            stats = getattr(self.outbox, "stats", None)
            if callable(stats):
                try:
                    outbox_stats = stats() or {}
                except Exception:
                    outbox_stats = None
        failures = getattr(self.telegram_router, "failures", None)
        if failures is not None:
            try:
                failures.report_new()
            except Exception as exc:
                log("failed job report failed", repr(exc)[:300])
        session_stats = None
        if self.session_context is not None:
            stats = getattr(self.session_context, "stats", None)
            if callable(stats):
                try:
                    session_stats = stats() or {}
                except Exception:
                    session_stats = None
        try:
            return alerts.evaluate_runtime(
                components=components,
                outbox_stats=outbox_stats,
                session_stats=session_stats,
            )
        except Exception as exc:
            log("telegram alert evaluation failed", repr(exc))
            return []

    def _alert_loop(self):
        try:
            interval = float(
                getattr(self.settings, "telegram_alert_check_interval", 60.0)
                or 60.0
            )
        except (TypeError, ValueError):
            interval = 60.0
        interval = max(5.0, interval)
        while not self.stop_event.wait(interval):
            self._evaluate_alerts()

    def _sync_telegram_menu(self):
        channel = self.telegram_channel
        client = getattr(channel, "client", None) if channel else None
        setter = getattr(client, "set_my_commands", None)
        if not callable(setter):
            return
        try:
            from .core.telegram.commands import bot_commands

            # Telegram picks the list by the language of the user's app.
            setter(bot_commands("en"))
            setter(bot_commands("ru"), language_code="ru")
        except Exception as exc:
            log("telegram setMyCommands failed", repr(exc))
        self._sync_app_button(client)

    def _sync_app_button(self, client):
        """The button beside the message field opens the Mini App for the owner."""
        setter = getattr(client, "set_chat_menu_button", None)
        app = self.miniapp
        if not callable(setter) or app is None:
            return
        button = (
            {"type": "web_app", "text": "Matrix", "web_app": {"url": app.url}}
            if app.url
            else {"type": "default"}
        )
        for owner in sorted(app.owners()):
            try:
                setter(chat_id=int(owner), menu_button=button)
            except Exception as exc:
                log("telegram menu button failed", type(exc).__name__)

    def stop_background(self):
        self.stop_event.set()
        if self.telegram_bridge is not None:
            try:
                self.telegram_bridge.stop()
            except Exception:
                pass
        watch = getattr(self.brain, "watch", None)
        if watch is not None:
            watch.stop()
        if self.autonomy is not None:
            self.autonomy.stop()
        if self.extensions is not None:
            self.extensions.stop()
        for service in (self.watchdog, self.scheduler):
            if service is not None:
                stop = getattr(service, "stop", None)
                if callable(stop):
                    try:
                        stop()
                    except Exception:
                        pass


def _build_storage(settings):
    db = None
    try:
        db = SqliteDatabase(settings.storage_path)
        stores = {
            "memory": MemoryStore(db),
            "personal": PersonalStore(db),
            "preferences": PreferencesStore(db),
            "metrics": MetricsStore(db),
            "jobs": JobStore(db),
            "identity": IdentityStore(db),
            "audit": AuditStore(db),
            "outbox": OutboxStore(db, settings),
            "telegram": TelegramStore(db, settings),
            "config": ConfigStore(db),
            "usage": UsageStore(db),
            "goals": GoalStore(db),
            "events": EventStore(db),
            "nodes": NodeStore(db),
        }
        return db, stores
    except Exception as exc:
        log("storage init failed", repr(exc))
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
        return None, {}


def _migrate_profile_data(db, old_user_id, new_user_id, telegram_store=None):
    """Move user-scoped rows when two channel identities are linked."""
    old = str(old_user_id or "").strip()
    new = str(new_user_id or "").strip()
    if db is None or not old or not new or old == new:
        return
    if telegram_store is not None:
        try:
            telegram_store.migrate_chat_canonical(old, new)
            telegram_store.migrate_user_settings(old, new)
            telegram_store.migrate_user_templates(old, new)
        except Exception as exc:
            log("telegram profile migration failed", repr(exc))
    try:
        with db.transaction() as conn:
            conn.execute(
                "UPDATE OR IGNORE memories SET user_id = ? WHERE user_id = ?",
                (new, old),
            )
            conn.execute("DELETE FROM memories WHERE user_id = ?", (old,))
            conn.execute(
                "UPDATE transcript SET user_id = ? WHERE user_id = ?",
                (new, old),
            )
            conn.execute(
                "UPDATE summaries SET user_id = ? WHERE user_id = ?",
                (new, old),
            )
            conn.execute(
                "INSERT OR IGNORE INTO preferences ("
                "user_id, response_style, avoid_tech, prefer_telegram, "
                "quiet, quiet_start, quiet_end, timezone, updated_at) "
                "SELECT ?, response_style, avoid_tech, prefer_telegram, "
                "quiet, quiet_start, quiet_end, timezone, updated_at "
                "FROM preferences WHERE user_id = ?",
                (new, old),
            )
            conn.execute(
                "DELETE FROM preferences WHERE user_id = ?", (old,)
            )
            for table in ("reminders", "todos", "notes", "events"):
                conn.execute(
                    f"UPDATE {table} SET user_id = ? WHERE user_id = ?",
                    (new, old),
                )
            conn.execute(
                "UPDATE OR IGNORE named_sessions SET user_id = ? "
                "WHERE user_id = ?",
                (new, old),
            )
            conn.execute(
                "DELETE FROM named_sessions WHERE user_id = ?", (old,)
            )
            conn.execute(
                "UPDATE jobs SET user_id = ? WHERE user_id = ?",
                (new, old),
            )
    except Exception as exc:
        log("profile data migration failed", repr(exc))


def telegram_on_message(conversation, registry, user_id, text):
    """Handle one incoming Telegram message as a dialogue request."""
    st = registry.get(user_id)
    st.transport = "telegram"
    request = IncomingYandexRequest(
        user_id=user_id,
        session_id=f"tg-{user_id}",
        message_id=time.time_ns(),
        command=text,
        utterance=text,
    )
    reply = conversation.handle_yandex(request)
    result = {"text": reply.text}
    if st.pending and reply.text == answers.RISKY_CONFIRM_REPLY:
        result["buttons"] = [
            [("Подтвердить", "confirm"), ("Отмена", "decline")]
        ]
    return result


def _scheduled_executor(
    reminder,
    *,
    digest=None,
    notifications=None,
    registry=None,
    conversation=None,
    brain=None,
    notify=None,
):
    """Execute one due reminder: digest, agent task or plain notification."""
    user_id = str(reminder.get("user_id") or "")
    text = str(reminder.get("text") or "")
    action_kind = str(reminder.get("action_kind") or "notify")

    if action_kind == "digest":
        message = ""
        if digest is not None:
            period = "evening" if "вечер" in text.lower() else "morning"
            try:
                message = str(digest.build(user_id, period) or "").strip()
            except Exception as exc:
                log("scheduled digest failed", repr(exc))
        if message and notifications is not None:
            notifications.send(user_id, message)
        elif notifications is not None:
            notifications.send(user_id, "Не удалось построить сводку.")
        return

    if action_kind == "agent":
        if brain is not None and brain.available:
            brain.submit(
                BrainRequest(
                    user_id=user_id,
                    channel="schedule",
                    text=text,
                    on_reply=lambda reply: reply.text
                    and notify(user_id, "schedule", reply.text),
                    say=lambda line: bool(notify(user_id, "schedule", line)) or True,
                )
            )
            return {"status": "done"}
        if registry is None or conversation is None:
            return
        st = registry.get(user_id)
        if user_id.startswith("tg:"):
            st.transport = "telegram"
        request = IncomingYandexRequest(
            user_id=user_id,
            session_id=f"scheduled-{reminder.get('id')}",
            message_id=time.time_ns(),
            command=text,
            utterance=text,
        )
        try:
            reply = conversation.handle_yandex(request)
        except Exception as exc:
            log("scheduled agent reminder failed", repr(exc))
            return {"status": "failed", "reason": repr(exc)}
        if reply.text == answers.BUSY_NEW_COMMAND_REPLY:
            return {"status": "busy", "reason": "assistant busy"}
        if reply.text in (
            answers.AGENT_FAILED_REPLY,
            answers.AGENT_NO_ANSWER_REPLY,
            answers.FAILED_INLINE_REPLY,
        ):
            return {"status": "failed", "reason": reply.text[:120]}
        return {"status": "done"}

    if notifications is not None:
        notifications.send(user_id, text)


def _ensure_morning_brief(settings, personal_store):
    if not (
        settings.morning_brief_time
        and settings.morning_brief_user
        and personal_store is not None
    ):
        return
    user_id = settings.morning_brief_user
    try:
        existing = personal_store.list_reminders(user_id, include_disabled=True)
        for reminder in existing:
            if (
                str(reminder.get("action_kind") or "") == "digest"
                and "утренн" in str(reminder.get("text") or "").lower()
            ):
                return
        parsed = parse_reminder(
            f"каждое утро в {settings.morning_brief_time} утренняя сводка",
            time.time(),
            settings.user_timezone,
        )
        if parsed is None:
            return
        personal_store.add_reminder(
            user_id,
            parsed.text,
            parsed.kind,
            parsed.run_at,
            time_of_day=parsed.time_of_day,
            weekdays=parsed.weekdays,
            action_kind="digest",
        )
    except Exception as exc:
        log("morning brief setup failed", repr(exc))


def build_application(settings: Settings | None = None) -> Application:
    settings = settings or load_settings()

    opencode_password = settings.opencode_password or read_secret(
        settings.opencode_password_path
    )
    jev_api_key = read_secret_optional(settings.jev_api_key_path)
    opencode_go_api_key = settings.opencode_go_api_key or read_secret_optional(
        settings.opencode_go_api_key_path
    )

    http_pool = HttpConnectionPool()
    opencode = OpenCodeClient(
        settings.opencode_base_url,
        settings.opencode_user,
        opencode_password,
        default_timeout=settings.agent_timeout,
        pool=http_pool,
        settings=settings,
    )
    opencode_go = OpenCodeGoClient(
        settings.opencode_go_base_url,
        opencode_go_api_key,
        settings.opencode_go_model,
        timeout=settings.opencode_go_timeout,
        max_tokens=settings.direct_max_tokens,
        pool=http_pool,
        settings=settings,
    )
    yandex = YandexQuasar(
        token=settings.yandex_x_token or None,
        station_id=settings.yandex_station_id,
        session_path=settings.yandex_session_path,
        token_path=settings.yandex_x_token_path,
        phrase_limit=settings.yandex_phrase_limit,
    )
    jev = JevClient(settings, api_key=jev_api_key, pool=http_pool)

    # Persistent storage and domain services (degraded mode without a DB).
    db, stores = _build_storage(settings)
    memory_store = stores.get("memory")
    personal_store = stores.get("personal")
    preferences_store = stores.get("preferences")
    metrics_store = stores.get("metrics")
    jobs_store = stores.get("jobs")
    identity_store = stores.get("identity")
    audit_store = stores.get("audit")
    outbox_store = stores.get("outbox")
    telegram_store = stores.get("telegram")

    identity_service = (
        LinkService(
            identity_store,
            settings,
            on_linked=(
                (
                    lambda old, new: _migrate_profile_data(
                        db, old, new, telegram_store=telegram_store
                    )
                )
                if db is not None
                else None
            ),
        )
        if identity_store is not None
        else None
    )
    preferences_service = (
        PreferenceService(settings, preferences_store, identity=identity_service)
        if preferences_store is not None
        else None
    )

    def _summarize_messages(messages):
        prompt = [
            {
                "role": "system",
                "content": (
                    "Сделай краткое резюме этого разговора на русском "
                    "языке, 2–4 предложения, без списков."
                ),
            }
        ]
        prompt.extend(messages or [])
        return hub.role("summary", background=True).chat(
            prompt, session_id="alice-summary"
        )

    memory_service = (
        MemoryService(
            settings,
            memory_store,
            summarizer=_summarize_messages,
            identity=identity_service,
        )
        if memory_store is not None
        else None
    )
    personal_service = (
        PersonalService(
            personal_store,
            settings,
            preferences=preferences_service,
            identity=identity_service,
        )
        if personal_store is not None
        else None
    )
    metrics_service = (
        MetricsService(settings, metrics_store)
        if metrics_store is not None
        else None
    )
    jobs_service = (
        JobService(settings, jobs_store, recover_on_start=True)
        if jobs_store is not None
        else None
    )
    audit_service = (
        AuditService(
            audit_store,
            redact=bool(getattr(settings, "log_redaction_enabled", True)),
        )
        if audit_store is not None
        and bool(getattr(settings, "audit_enabled", True))
        else None
    )
    session_context = SessionContextManager(opencode, settings)

    # Which model serves which process, and the keys for them.
    config_service = ConfigService(stores.get("config"), audit=audit_service)
    secrets = build_secrets(settings, opencode_go_api_key)
    goals_service = GoalService(stores["goals"]) if "goals" in stores else None
    if goals_service is not None and identity_service is not None:
        goals_service.canonical = lambda user_id: identity_service.resolve(user_id) or user_id
    nodes_service = (
        NodeService(
            stores["nodes"],
            artifacts_dir=data_path(settings, "", "artifacts"),
            job_minutes=lambda: config_service.limit("step_minutes"),
        )
        if "nodes" in stores and settings.nodes_enabled
        else None
    )
    extensions = build_extensions(settings, config_service, secrets)
    hub = ModelHub(
        settings,
        config_service,
        secrets,
        usage=stores.get("usage"),
        pool=http_pool,
        opencode=opencode,
        go_client=opencode_go,
        extension_providers=extensions.providers,
    )

    # Telegram channel shares the HTTP connection pool when a token exists.
    telegram_token = read_telegram_token(
        settings.telegram_bot_token_path, settings.telegram_bot_token
    )
    telegram_client = (
        TelegramClient(telegram_token, pool=http_pool)
        if telegram_token
        else None
    )
    telegram_channel = TelegramChannel(settings, client=telegram_client)

    delivery = DeliveryService(
        yandex,
        settings,
        telegram=telegram_channel,
        preferences=preferences_service,
        outbox=outbox_store,
    )
    notifications = NotificationService(
        telegram=telegram_channel, voice=delivery.tts
    )
    delivery.notifications = notifications

    registry = UserRegistry(
        opencode, settings, session_context=session_context
    )
    processed = ProcessedRequestTracker()
    progress = ProgressReporter(opencode, delivery, settings)
    context_builder = ContextBuilder(
        settings=settings,
        memory=memory_service,
        preferences=preferences_service,
        personal=personal_service,
    )
    agent = AgentRunner(
        opencode,
        delivery,
        progress,
        settings,
        memory=memory_service,
        preferences=preferences_service,
        metrics=metrics_service,
        jobs=jobs_service,
        context_builder=context_builder,
    )
    direct = DirectRunner(
        opencode_go,
        delivery,
        settings,
        fallback_agent=agent,
        memory=memory_service,
        preferences=preferences_service,
        metrics=metrics_service,
        jobs=jobs_service,
        context_builder=context_builder,
    )

    work_monitor = WorkMonitor(opencode, settings)

    telegram_policy = TelegramPolicy(settings, telegram_store)
    telegram_actions = TelegramActionService(telegram_store)
    telegram_templates = TemplateService(telegram_store)
    telegram_alerts = TelegramAlertService(
        settings,
        store=telegram_store,
        send_fn=telegram_channel.send,
        policy=telegram_policy,
        action_service=telegram_actions,
    )

    collector = SystemHealthCollector(settings)
    autonomy = None

    def _on_health_issues(issues):
        telegram_alerts.handle_issues(issues, source="health")
        if autonomy is not None:
            for key, message in issues:
                autonomy.publish(
                    "server.problem", message, {"name": key},
                    key=f"server:{key}:{time.strftime('%Y-%m-%d')}", source="watchdog",
                )

    watchdog = HealthWatchdog(
        settings,
        collector,
        notify=None,
        issue_callback=_on_health_issues,
    )
    digest = (
        DigestService(
            personal_store,
            settings,
            health_provider=watchdog.snapshot,
            preferences=preferences_service,
            identity=identity_service,
            work_monitor=work_monitor,
            jobs=jobs_service,
            alerts=telegram_alerts,
        )
        if personal_store is not None
        else None
    )

    agent_settings = TelegramAgentSettingsService(
        settings,
        opencode=opencode,
        store=telegram_store,
        registry=registry,
        opencode_go=opencode_go,
    )

    from .services.dialogue.always_on import AlwaysOnService

    conversation = ConversationService(
        settings,
        registry,
        processed,
        jev,
        agent,
        direct,
        preferences=preferences_service,
        personal=personal_service,
        memory=memory_service,
        metrics=metrics_service,
        digest=digest,
        jobs=jobs_service,
        notifications=notifications,
        work_monitor=work_monitor,
        identity=identity_service,
        audit=audit_service,
        agent_settings=agent_settings,
        always_on=AlwaysOnService(config_service),
    )

    def _executor(reminder):
        return _scheduled_executor(
            reminder,
            digest=digest,
            notifications=notifications,
            registry=registry,
            conversation=conversation,
            brain=brain,
            notify=notify,
        )

    scheduler = (
        SchedulerService(
            personal_store,
            settings,
            executor=_executor,
            timezone_resolver=preferences_service,
            preferences=preferences_service,
            max_workers=getattr(settings, "scheduler_max_workers", 4),
        )
        if personal_store is not None
        else None
    )
    _ensure_morning_brief(settings, personal_store)

    telegram_voice = TelegramVoiceService(
        settings,
        client=telegram_channel.client,
        pool=http_pool,
    )
    telegram_export = TelegramExportService(
        settings,
        memory=memory_service,
        personal=personal_service,
        memory_store=memory_store,
        personal_store=personal_store,
    )
    telegram_responder = TelegramReplyResponder(
        settings,
        client=telegram_channel.client,
        store=telegram_store,
        channel=telegram_channel,
    )
    weather = OpenMeteo(http_pool)
    line = Line(settings, delivery.command)
    line.available = bool(yandex.available)
    line.delivery = delivery
    brain, brain_telegram, voice_brain, notify = build_brain(
        settings,
        weather=weather,
        line=line,
        model_client=hub.role("dialogue"),
        opencode=opencode,
        yandex=yandex,
        delivery=delivery,
        telegram_channel=telegram_channel,
        responder=telegram_responder,
        telegram_voice=telegram_voice,
        memory=memory_service,
        personal=personal_service,
        jobs=jobs_service,
        monitor=work_monitor,
        state_store=outbox_store,
        policy=telegram_policy,
        goals=goals_service,
        nodes=nodes_service,
    )
    conversation.voice_brain = voice_brain
    conversation.line = line
    brain.extra_tools = extensions.tools
    telegram_voice.role_target = hub.endpoint
    if brain.tasks is not None:
        brain.tasks.default_model = hub.agent_override

    telegram_router = TelegramCommandRouter(
        settings,
        store=telegram_store,
        policy=telegram_policy,
        actions=telegram_actions,
        agent_settings=agent_settings,
        voice=telegram_voice,
        templates=telegram_templates,
        exporter=telegram_export,
        speaker=delivery,
        calendar=build_calendar(settings),
        alerts=telegram_alerts,
        conversation=conversation,
        registry=registry,
        preferences=preferences_service,
        personal=personal_service,
        personal_store=personal_store,
        memory=memory_service,
        memory_store=memory_store,
        jobs=jobs_service,
        digest=digest,
        monitor=work_monitor,
        session_context=session_context,
        identity=identity_service,
        audit=audit_service,
        opencode=opencode,
        opencode_go=opencode_go,
        collector=collector,
        notifications=notifications,
        watchdog=watchdog,
        outbox=outbox_store,
        metrics=metrics_service,
        client=telegram_channel.client,
        channel=telegram_channel,
        brain_channel=brain_telegram,
        weather=weather,
    )
    if brain_telegram is not None:
        brain_telegram.after_answer = telegram_router.widgets.after_answer

    telegram_router.describe_image = hub.describe_image

    if preferences_service is not None:
        brain.style_of = lambda user_id: preferences_service.get(user_id).response_style

    if jobs_service is not None:
        # A failed job is looked into, told once and can be handled from the chat.
        failures = FailureReporter(
            telegram_alerts,
            jobs_service,
            doctor=Doctor(
                settings,
                brain=brain,
                model_client=hub.role("watch", background=True),
                opencode=opencode,
                health=collector.collect,
            ),
            state=outbox_store,
            brain=brain,
            language_of=telegram_router.language_of,
        )
        telegram_router.failures = failures
        telegram_alerts.investigate = failures.investigate
        if brain.tasks is not None:
            brain.tasks.on_failure = failures.report_task

    if goals_service is not None:
        autonomy = build_autonomy(
            settings,
            stores=stores,
            hub=hub,
            config=config_service,
            secrets=secrets,
            goals=goals_service,
            brain=brain,
            memory=memory_service,
            personal=personal_service,
            telegram=brain_telegram,
            state=outbox_store,
            pool=http_pool,
            nodes=nodes_service,
            workers=extensions,
        )

    telegram_router.console = Console(
        config=config_service,
        hub=hub,
        secrets=secrets,
        goals=goals_service,
        memory=memory_service,
        nodes=nodes_service,
        extensions=extensions,
        usage=stores.get("usage"),
        audit=audit_service,
        events=stores.get("events"),
        owner=lambda: owner_user_id(settings),
    )

    miniapp = terminal = None
    if telegram_token or settings.cli_token:
        run_store = None
        if db is not None:
            try:
                run_store = MiniAppRunStore(db)
            except Exception as exc:
                # This optional feature must not take down existing storage.
                log("miniapp run store unavailable", type(exc).__name__)
        run_service = MiniAppTaskService(
            getattr(brain, "tasks", None),
            run_store,
            agent_settings,
            jobs_store,
            settings,
            nodes=nodes_service,
        )
        if nodes_service is not None:
            nodes_service.on_job_finished = run_service.on_node_job_finished
        if settings.cli_token:
            terminal = TerminalControl(
                telegram_router, settings, owner=lambda: owner_user_id(settings),
                tasks=run_service, watch=getattr(brain, "watch", None),
            )
        if telegram_token:
            miniapp = MiniApp(
                telegram_router, settings, telegram_token, tasks=run_service
            )
            telegram_router.miniapp = miniapp

    def _on_telegram_message(user_id, text):
        return telegram_on_message(conversation, registry, user_id, text)

    def _on_telegram_update(ctx):
        return telegram_router.handle(ctx)

    telegram_bridge = TelegramBridge(
        settings,
        telegram_channel,
        on_message=_on_telegram_message,
        client=telegram_channel.client,
        state_store=outbox_store,
        outbox=outbox_store,
        on_update=_on_telegram_update,
        responder=telegram_responder,
        dedupe_store=telegram_store,
    )
    maintenance = MaintenanceService(
        settings,
        metrics=metrics_service,
        metrics_store=metrics_store,
        memory=memory_service,
        memory_store=memory_store,
        jobs=jobs_service,
        jobs_store=jobs_store,
        audit=audit_service,
        audit_store=audit_store,
        outbox=outbox_store,
        telegram_store=telegram_store,
    )

    return Application(
        settings=settings,
        http_pool=http_pool,
        opencode=opencode,
        opencode_go=opencode_go,
        yandex=yandex,
        jev=jev,
        delivery=delivery,
        registry=registry,
        processed=processed,
        progress=progress,
        agent=agent,
        direct=direct,
        conversation=conversation,
        guard=RequestGuard(settings),
        metrics=metrics_service,
        memory=memory_service,
        preferences=preferences_service,
        personal=personal_service,
        jobs=jobs_service,
        digest=digest,
        notifications=notifications,
        telegram_channel=telegram_channel,
        telegram_bridge=telegram_bridge,
        telegram_store=telegram_store,
        telegram_router=telegram_router,
        telegram_responder=telegram_responder,
        telegram_alerts=telegram_alerts,
        telegram_policy=telegram_policy,
        telegram_actions=telegram_actions,
        telegram_voice=telegram_voice,
        telegram_templates=telegram_templates,
        telegram_export=telegram_export,
        telegram_agent_settings=agent_settings,
        work_monitor=work_monitor,
        scheduler=scheduler,
        watchdog=watchdog,
        identity=identity_service,
        audit=audit_service,
        maintenance=maintenance,
        outbox=outbox_store,
        session_context=session_context,
        collector=collector,
        db=db,
        stores=stores,
        brain=brain,
        autonomy=autonomy,
        goals=goals_service,
        nodes=nodes_service,
        extensions=extensions,
        miniapp=miniapp,
        terminal=terminal,
    )


def run_server(settings: Settings | None = None):
    settings = settings or load_settings()
    application = build_application(settings)
    application.start_background()
    log(f"matrix-alice starting on {settings.host}:{settings.port}")
    try:
        serve_forever(application, settings.host, settings.port)
    finally:
        application.stop_background()
