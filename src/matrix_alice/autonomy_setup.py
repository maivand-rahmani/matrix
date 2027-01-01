"""Build the parts that act between messages (part of the composition root)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from .core.autonomy import OFF
from .core.preferences.model import timezone_from_name
from .integrations.github import GitHubClient
from .observability import log
from .services.events import DeadlineSource, EventBus, GitHubSource, UpdateNoticeSource
from .services.goals import EventTriage, Executors, GoalEngine, Planner
from .services.goals.working import working_memory
from .services.memory.intelligence import MemoryIntelligence
from .services.runtime import Notifier, Runtime

KEEP_EVENTS_SEC = 30 * 86400
TRIAGED = ("mail", "github", "calendar", "ext", "api", "server", "integration", "deadline")


@dataclass
class Autonomy:
    bus: EventBus
    engine: GoalEngine
    executors: Executors
    notifier: Notifier
    runtime: Runtime
    memory: object = None
    github: object = None
    enabled: bool = True

    def publish(self, type, subject="", payload=None, **options) -> int:
        return self.bus.publish(type, subject, payload, **options)

    def start(self, running_tasks=()) -> None:
        if not self.enabled:
            return
        try:
            self.engine.recover(running_tasks)
        except Exception as exc:
            log("goal recovery failed", type(exc).__name__, str(exc)[:200])
        self.runtime.start()

    def stop(self) -> None:
        self.runtime.stop()


def build_autonomy(
    settings,
    *,
    stores,
    hub,
    config,
    secrets,
    goals,
    brain=None,
    memory=None,
    personal=None,
    telegram=None,
    state=None,
    pool=None,
    nodes=None,
    workers=None,
    periodic=(),
) -> Autonomy:
    zone = personal.tz_name_for if personal is not None else lambda _user: ""

    def local_now(user_id):
        name = zone(user_id) or settings.user_timezone
        return datetime.fromtimestamp(time.time(), timezone_from_name(name))

    def owner() -> str:
        chat = getattr(brain, "owner_chat", lambda: "")()
        if chat:
            return f"tg:{chat.removeprefix('tg:')}"
        return "cli" if settings.cli_token else ""

    def send(user_id, text, buttons=None) -> bool:
        if telegram is None:
            return False
        user = str(user_id or "")
        chat = user[3:] if user.startswith("tg:") else owner()[3:]
        return bool(chat) and telegram.send(chat, text, buttons=buttons)

    notifier = Notifier(send, state=state, quiet=settings.brain_watch_quiet, now=local_now)
    if brain is not None:
        notifier.on_sent = brain.note

    bus = EventBus(stores["events"])

    def can_do() -> str:
        return executors.describe()

    executors = Executors(
        brain=brain,
        model=hub.role("reasoning", background=True),
        tasks=getattr(brain, "tasks", None),
        nodes=nodes,
        workers=workers,
        config=config,
        language_of=lambda user_id: "ru",
    )
    planner = Planner(
        hub.role("planning", background=True),
        hub.role("autonomy", background=True),
        memory=memory,
        capabilities=can_do,
    )
    engine = GoalEngine(
        goals, planner, executors, config,
        notify=notifier.notify, timezone_name=settings.user_timezone,
    )
    triage = EventTriage(
        goals, hub.role("triage", background=True),
        notify=notifier.notify, memory=memory, owner=owner,
    )

    def triaged(events):
        # News about updates already goes straight to the owner.
        events = [event for event in events if not event.type.startswith("api.update.")]
        if events and config.autonomy != OFF:
            triage.handle(events)

    def told_update(event):
        notifier.notify(owner(), f"🔄 {event.subject[:300]}")

    bus.subscribe("waiting", ("*",), engine.on_event)
    bus.subscribe("tasks", ("task.finished",), engine.on_task)
    bus.subscribe("jobs", ("node.job.finished",), engine.on_job)
    bus.subscribe("deadlines", ("deadline",), engine.on_deadline)
    bus.subscribe("triage", TRIAGED, triaged, batch=True)
    # From the server's updater, or published by a node's.
    bus.subscribe("updates", ("update", "api.update"), told_update)

    if nodes is not None:
        nodes.publish = bus.publish

        def told_job(event):
            # A goal tells about its own jobs, and a waiting chat gets the
            # answer itself; the rest is told here.
            job = nodes.store.job(event.payload.get("job"))
            if job is not None and not job.expected and job.announce:
                file = event.payload.get("artifact")
                text = f"{event.subject}\n{str(event.payload.get('result') or '')[:2500]}"
                if file:
                    text += f"\nФайл на сервере: {file}"
                notifier.notify(event.user_id or owner(), text.strip())

        def pairing(event):
            name, number = event.payload.get("node"), event.payload.get("id")
            offers = ", ".join(event.payload.get("offers") or []) or "только сведения"
            notifier.notify(
                owner(),
                f"📟 {event.subject}.\nНа нём разрешено: {offers}.\n"
                f"Если это ваш компьютер, подтвердите кнопкой или /nodes approve {name}",
                [[("✅ Подтвердить", f"mx:nodes:approve:#{number}"),
                  ("✖️ Удалить", f"mx:nodes:remove:#{number}")]],
                urgent=True,
            )

        def offer(event):
            number, capability = event.payload.get("id"), event.payload.get("capability")
            notifier.notify(
                owner(),
                f"📟 {event.subject}. Разрешить мне им пользоваться?",
                [[("✅ Разрешить", f"mx:nodes:allow:#{number}:{capability}")]],
            )

        bus.subscribe("told jobs", ("node.job.finished",), told_job)
        bus.subscribe("pairing", ("node.pairing",), pairing)
        bus.subscribe("offers", ("node.offer",), offer)

    if brain is not None:
        brain.working_memory = lambda user_id: working_memory(goals, user_id)
        tasks = getattr(brain, "tasks", None)
        if tasks is not None:
            tasks.on_finished = lambda record, status: publish_task(bus, record, status)
        watch = getattr(brain, "watch", None)
        if watch is not None:
            watch.publish = bus.publish
            watch.autonomy = lambda: config.autonomy

    intelligence = None
    if memory is not None:
        intelligence = MemoryIntelligence(memory, hub.role("memory", background=True), state=state)
    github = GitHubSource(
        GitHubClient(lambda: secrets.get("github"), pool=pool), config, bus, state
    )
    deadlines = DeadlineSource(goals.store, bus)
    updates = UpdateNoticeSource(settings.update_notice_path, bus)

    def unless_off(work):
        return lambda: work() if config.autonomy != OFF else None

    jobs = [
        # A change from the command line takes effect within seconds.
        ("stop unwanted work", 10.0, engine.halt),
        ("github", 600.0, unless_off(github.poll)),
        ("deadlines", 3600.0, unless_off(deadlines.poll)),
        ("update news", 60.0, updates.poll),
        ("old events", 86400.0, lambda: bus.store.prune(time.time() - KEEP_EVENTS_SEC)),
        *periodic,
    ]
    if nodes is not None:
        jobs.append(("devices", 30.0, nodes.sweep))
    if workers is not None:
        workers.publish = bus.publish
        jobs += [
            ("extension triggers", 60.0, unless_off(workers.poll_triggers)),
            ("extension channels", 30.0, workers.supervise),
        ]
    if intelligence is not None:
        jobs += [
            ("memory", 900.0, unless_off(intelligence.run)),
            ("memory tidy", 86400.0, unless_off(intelligence.tidy)),
        ]
    runtime = Runtime(bus, engine, notifier, periodic=jobs)
    return Autonomy(
        bus, engine, executors, notifier, runtime,
        memory=intelligence, github=github, enabled=settings.runtime_enabled,
    )


def publish_task(bus, record, status: str) -> None:
    """A background task ended; what it found may quote other people's text."""
    bus.publish(
        "task.finished",
        f"Задача №{record.number}: {status}",
        {
            "number": record.number,
            "status": status,
            "ok": status == "готова",
            "result": str(record.result or "")[:6000],
            "channel": record.channel,
            "expected": record.channel == "goal",
        },
        key=f"task:{record.number}:{status}",
        source="tasks",
        user_id=record.user_id,
        untrusted=True,
    )
