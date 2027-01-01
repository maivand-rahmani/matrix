"""Build the agent and connect it to the channels (part of the composition root)."""

from __future__ import annotations

from .core.telegram.formatting import markdown_to_plain
from .core.text import clean_for_tts
from .core.text.processing import shorten_for_voice
from .integrations.calendar import CalDavCalendar
from .integrations.mail import Mailbox
from .integrations.web import fetch_page
from .observability import log
from .services.brain import (
    Brain,
    Deps,
    TaskRunner,
    Workspace,
    build_tools,
    workspace_path,
)
from .services.brain.telegram import TelegramBrainChannel
from .services.brain.voice import VoiceBrain
from .services.brain.watch import Watch


def build_mailbox(settings) -> Mailbox:
    return Mailbox(
        settings.mail_imap_host,
        settings.mail_user,
        settings.mail_password,
        port=settings.mail_imap_port,
    )


def build_calendar(settings) -> CalDavCalendar:
    return CalDavCalendar(
        settings.caldav_url, settings.caldav_user, settings.caldav_password
    )


def build_brain(
    settings,
    *,
    model_client,
    opencode,
    yandex,
    delivery,
    telegram_channel,
    responder,
    telegram_voice=None,
    memory=None,
    personal=None,
    jobs=None,
    monitor=None,
    state_store=None,
    policy=None,
    goals=None,
    nodes=None,
    weather=None,
    line=None,
):
    """Return ``(brain, telegram_brain_channel, voice_brain, notify)``."""
    workspace = Workspace(workspace_path(settings))
    if settings.brain_enabled and model_client.available:
        created = workspace.ensure()
        if created:
            log("workspace created", str(workspace.root), ", ".join(created))

    def send_markdown(user_id: str, text: str) -> bool:
        """Deliver to the user's Telegram chat, or the default one."""
        if telegram is None or getattr(telegram_channel, "client", None) is None:
            return False
        user = str(user_id or "")
        chat_id = user[3:] if user.startswith("tg:") else telegram_channel.chat_id
        return bool(chat_id) and telegram.send(chat_id, text)

    def notify(user_id: str, channel: str, text: str) -> None:
        """Bring a finished background result back to where it was asked."""
        sent = send_markdown(user_id, text)
        if channel == "yandex" or not sent:
            spoken = clean_for_tts(markdown_to_plain(text))
            delivery.tts(shorten_for_voice(spoken, max_chars=400))

    # An empty OPENCODE_BASE_URL means there is no server agent.
    tasks = (
        TaskRunner(
            opencode,
            settings,
            jobs=jobs,
            workspace=workspace,
            notify=notify,
            state=state_store,
        )
        if settings.opencode_base_url
        else None
    )
    calendar = build_calendar(settings)
    mailbox = build_mailbox(settings)
    tools = build_tools(
        Deps(
            settings=settings,
            memory=memory,
            personal=personal,
            workspace=workspace,
            tasks=tasks,
            monitor=monitor,
            yandex=yandex,
            delivery=delivery,
            telegram=telegram_channel,
            fetch_page=fetch_page if settings.brain_web_enabled else None,
            calendar=calendar,
            mailbox=mailbox,
            goals=goals,
            nodes=nodes,
            weather=weather,
        )
    )
    brain = Brain(
        model_client,
        settings,
        tools=tools,
        workspace=workspace,
        memory=memory,
        timezone_name=personal.tz_name_for if personal is not None else lambda _: "",
        state_store=state_store,
    )
    telegram = (
        TelegramBrainChannel(
            brain,
            responder,
            telegram_channel.client,
            voice=telegram_voice,
        )
        if getattr(telegram_channel, "client", None) is not None
        else None
    )
    voice = VoiceBrain(
        brain,
        delivery,
        settings,
        telegram=telegram_channel,
        send_markdown=send_markdown,
        line=line,
    )
    def owner_chat() -> str:
        """Where the agent writes when nobody asked: the owner's own chat."""
        owners = str(settings.telegram_owner_user_ids or "").split(",")
        return (
            str(settings.telegram_alert_chat_id or "").strip()
            or str(getattr(telegram_channel, "chat_id", "") or "").strip()
            or owners[0].strip()
        )

    def watch_owner() -> str:
        chat = owner_chat()
        if chat and (telegram or settings.cli_token):
            return f"tg:{chat.removeprefix('tg:')}"
        return "cli" if settings.cli_token else ""

    def allowed(user_id: str) -> bool:
        # The chat's own /notify settings hold for the agent's messages too.
        if policy is None:
            return True
        return policy.notifications_allowed(user_id[3:], critical=False)

    brain.owner_chat = owner_chat
    # Both are started by the application once the server is running.
    brain.tasks = tasks
    brain.watch = Watch(
        settings,
        brain=brain,
        send=send_markdown,
        user_id=watch_owner,
        workspace=workspace,
        mailbox=mailbox,
        calendar=calendar,
        opencode=opencode,
        state=state_store,
        allowed=allowed,
        timezone_name=personal.tz_name_for if personal is not None else lambda _: "",
    )
    return brain, telegram, voice, notify
