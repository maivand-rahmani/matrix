"""Screens sent as Telegram message widgets (Bot API 10.4).

One page, ``widget_app.html``, draws every screen from its chat state. A tap
inside it asks the bot (``widget_query``), which answers with the next state and
saves it on the message. When a widget cannot be sent, the ordinary text screen
goes out instead.
"""

from __future__ import annotations

import time
from pathlib import Path

from ...core.telegram.callbacks import inline_keyboard
from ...core.telegram.models import TelegramContext, TelegramReply
from ...core.safety.redaction import redact_text
from ...observability import log
from .panels import SPEAKER_COMMANDS, STYLES, VOICE_MODES
from .texts import tr
from .widget_views import SCREENS, Views, fit, short

# "off" once the chat asked for plain text.
SETTING = "widgets"
# Command whose rights a screen or a button needs.
_SCREEN_COMMANDS = {
    "home": "menu",
    "speaker": "music",
    "todos": "tasks",
    "reminders": "remind",
    "work": "sessions",
    "server": "status",
}
_VERBS = {
    "td": "tasks",
    "tx": "tasks",
    "rs": "remind",
    "rd": "remind",
    "sp": "music",
    "jr": "jobs",
    "jd": "jobs",
    "js": "jobs",
    "stop": "sessions",
    "wn": "watch",
    "wp": "watch",
    "vo": "voice",
    "st": "style",
    "new": "new",
}
# Which screen to draw again after a button.
_AFTER = {
    "td": "todos",
    "tx": "todos",
    "rs": "reminders",
    "rd": "reminders",
    "sp": "speaker",
    "jr": "work",
    "jd": "work",
    "js": "work",
    "stop": "work",
    "wn": "watch",
    "wp": "watch",
}


def page() -> str:
    """The widget's source with the indentation taken out."""
    text = Path(__file__).with_name("widget_app.html").read_text(encoding="utf-8")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


class Widgets:
    def __init__(self, router, *, clock=time.time):
        self.router = router
        self.views = Views(router)
        self.clock = clock
        self.html = page()
        # Why the last send to a chat failed, until it has been told.
        self._failures: dict[str, str] = {}

    def failure(self, ctx: TelegramContext) -> str:
        """What Telegram said about the widget it just refused, once."""
        return self._failures.pop(str(ctx.chat_id), "")

    # -- sending -----------------------------------------------------------

    def available(self, ctx: TelegramContext) -> bool:
        """Private chats of people who may use the assistant, when switched on.

        Off unless ``TELEGRAM_WIDGETS`` is set: Telegram answers an ordinary
        bot with INPUT_MEDIA_WIDGET_NOT_ALLOWED.
        """
        router = self.router
        return bool(
            getattr(router.settings, "telegram_widgets_enabled", False)
            and ctx.is_private
            and router.store is not None
            and callable(getattr(router.client, "send_widget", None))
            and router._may_use_assistant(ctx)
        )

    def enabled(self, ctx: TelegramContext) -> bool:
        """Available, and the chat did not ask for plain text."""
        if not self.available(ctx):
            return False
        try:
            value = self.router.store.get_setting("chat", str(ctx.chat_id), "", SETTING)
        except Exception as exc:
            log("telegram widget setting failed", type(exc).__name__)
            return False
        return value != "off"

    def after_answer(self, ctx: TelegramContext, used_tools, extra) -> None:
        """The agent looked up the weather at home: show its card too."""
        if "weather" in used_tools and (extra or {}).get("weather_widget"):
            self.send(ctx, "weather")

    def set_enabled(self, ctx: TelegramContext, on: bool) -> None:
        try:
            self.router.store.set_setting(
                "chat", str(ctx.chat_id), "", SETTING, "on" if on else "off"
            )
        except Exception as exc:
            log("telegram widget setting failed", type(exc).__name__)

    def allowed(self, ctx: TelegramContext, screen: str) -> bool:
        """The same rights as the text screen."""
        router = self.router
        if not router._can_run(ctx, _SCREEN_COMMANDS.get(screen, screen)):
            return False
        if screen == "speaker":
            return router._may_use_assistant(ctx)
        if screen == "watch":
            return router._owns_watch(ctx)
        return router._may_use_assistant(ctx)

    def state(self, ctx: TelegramContext, screen: str, note: str = "") -> str:
        language = self.router._lang(ctx)
        data = self.views.build(screen, ctx, language)
        data["v"] = int(self.clock() * 1000)
        if note:
            data["m"] = short(note, 80)
        return fit(data)

    def send(self, ctx: TelegramContext, screen: str, note: str = "") -> bool:
        """False when the chat should get the text screen instead."""
        if screen == "style":
            screen = "settings"
        if screen not in SCREENS or not self.enabled(ctx) or not self.allowed(ctx, screen):
            return False
        language = self.router._lang(ctx)
        title = tr(language, f"w_title_{screen}")
        try:
            self.router.client.send_widget(
                ctx.chat_id,
                self.html,
                chat_data=self.state(ctx, screen, note),
                # Shown by apps too old for widgets, and in notifications.
                caption=f"{title}. {short(note, 200)}".strip() if note else title,
                allow_queries=True,
                reply_markup=inline_keyboard(
                    [[(tr(language, "w_not_open"), f"wtext:{screen}")]]
                ),
                message_thread_id=ctx.thread_id,
            )
        except Exception as exc:
            reason = redact_text(str(getattr(exc, "description", "") or exc))
            log("telegram widget send failed", screen, type(exc).__name__, reason[:200])
            self._failures[str(ctx.chat_id)] = short(reason, 160)
            return False
        return True

    # -- taps inside a widget ---------------------------------------------

    def _answer(self, ctx: TelegramContext, data: str | None) -> None:
        try:
            self.router.client.answer_widget_query(ctx.widget_query_id, data)
        except Exception as exc:
            log("telegram widget answer failed", type(exc).__name__, str(exc)[:160])

    def handle(self, ctx: TelegramContext) -> TelegramReply:
        """``p:<screen>`` opens, ``f:<screen>`` refreshes, ``a:<verb>:…`` acts."""
        done = TelegramReply(suppress_reply=True)
        kind, _, rest = str(ctx.widget_data or "").lstrip("!").partition(":")
        if not ctx.is_private or not self.router._may_use_assistant(ctx):
            self._answer(ctx, None)
            done._result = "denied"
            return done
        try:
            note = ""
            if kind == "a":
                verb, _, argument = rest.partition(":")
                screen, note = self._act(ctx, verb, argument)
            else:
                screen = rest
            if screen not in SCREENS or not self.allowed(ctx, screen):
                screen = "home"
            data = self.state(ctx, screen, note)
        except Exception as exc:
            log("telegram widget query failed", type(exc).__name__, str(exc)[:200])
            # An unanswered query shows in the widget as a timeout.
            self._answer(ctx, None)
            done._result = "error"
            return done
        self._answer(ctx, data)
        # A refresh the widget made by itself does not rewrite the message.
        if kind != "f" and ctx.message_id is not None:
            try:
                self.router.client.edit_message_widget_data(
                    ctx.chat_id, ctx.message_id, chat_data=data
                )
            except Exception as exc:
                if "not modified" not in str(exc).lower():
                    log("telegram widget save failed", str(exc)[:160])
        return done

    def _told(self, ctx: TelegramContext, reply: TelegramReply | None) -> str:
        """What a button handler said, as the widget's short message."""
        if reply is None:
            return ""
        if reply.toast:
            return reply.toast
        if reply.text and not reply.suppress_reply and reply.parse_mode is None:
            # A full answer (an old assistant path) belongs in the chat.
            try:
                self.router.client.send_message(ctx.chat_id, reply.text[:4000])
            except Exception as exc:
                log("telegram widget reply failed", type(exc).__name__)
        return ""

    def _act(self, ctx: TelegramContext, verb: str, argument: str) -> tuple[str, str]:
        """Run one button; returns the screen to draw and a short message."""
        router = self.router
        language = router._lang(ctx)
        screen = _AFTER.get(verb, "settings")
        command = _VERBS.get(verb)
        if command and not router._can_run(ctx, command):
            return screen, tr(language, "no_access")
        ok = tr(language, "done")
        if verb == "mx":
            # Goals and management are text screens of their own.
            reply = router._console(ctx, [argument])
            markup = inline_keyboard(reply.buttons) if reply.buttons else None
            router.client.send_message(ctx.chat_id, redact_text(reply.text)[:4000], reply_markup=markup)
            return "home", tr(language, "w_in_chat")
        if verb in ("td", "tx", "rs", "rd"):
            action = {
                "td": "task_done",
                "tx": "task_delete",
                "rs": "reminder_snooze",
                "rd": "reminder_delete",
            }[verb]
            reply = router._run_action(
                ctx,
                {"action": action, "payload": {"id": int(argument), "minutes": 60}},
            )
            return screen, reply.toast or ok
        if verb == "sp" and argument in SPEAKER_COMMANDS:
            return screen, self._told(ctx, router._speaker_button(ctx, argument))
        if verb in ("jr", "jd"):
            name = "retry" if verb == "jr" else "drop"
            # "w": the answer is the work screen, not a message about the job.
            reply = router._job_button(ctx, [name, str(int(argument)), "w"])
            sent = tr(language, "w_sent") if verb == "jr" else ok
            return screen, self._told(ctx, reply) or sent
        if verb == "js":
            if router.jobs is None:
                return screen, tr(language, "job_gone")
            text = router.jobs.format_result(int(argument), router._job_scope(ctx))
            router.client.send_message(ctx.chat_id, redact_text(str(text or ""))[:4000])
            return screen, tr(language, "w_in_chat")
        if verb == "stop":
            return screen, self._told(ctx, router._stop_all_sessions(ctx)) or ok
        if verb == "wn" or (verb == "wp" and argument in ("on", "off")):
            part = "now" if verb == "wn" else argument
            return screen, self._told(ctx, router._settings_button(ctx, ["watch", part]))
        if (verb == "vo" and argument in VOICE_MODES) or (
            verb == "st" and argument in STYLES
        ):
            part = "voice" if verb == "vo" else "style"
            reply = router._settings_button(ctx, [part, argument])
            return screen, reply.toast or ok
        if verb == "kb" and argument in ("on", "off"):
            router._set_keyboard(ctx, argument == "on")
            return screen, ok
        if verb == "wo":
            self.set_enabled(ctx, False)
            return screen, tr(language, "w_plain_on")
        if verb == "new":
            reply = router._settings_button(ctx, ["new"])
            return screen, reply.toast or tr(language, "new_chat_done")
        return "home", tr(language, "button_stale")
