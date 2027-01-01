import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.core.brain.tools import ACCESS_WRITE, Tool
from matrix_alice.services.brain.tasks import TaskRunner
from matrix_alice.services.brain.watch import Watch, in_quiet_hours
from matrix_alice.services.brain.workspace import Workspace

from .fakes import ScriptedModel, ask, call, make_brain, text

# 12:00 UTC, well outside the default quiet hours.
NOON = datetime(2027, 1, 4, 12, 0, tzinfo=timezone.utc).timestamp()


class State:
    def __init__(self):
        self.values = {}

    def get_state(self, key, default=None):
        return self.values.get(key, default)

    def set_state(self, key, value):
        self.values[key] = str(value)


class Mail:
    available = True

    def __init__(self):
        self.letters = [{"id": "5", "sender": "old@x", "subject": "Old", "date": ""}]
        self.broken = False

    def list(self, *, query="", unread=False, limit=10):
        if self.broken:
            raise RuntimeError("sign in failed")
        return list(reversed(self.letters))[:limit]

    def arrive(self, number, subject):
        self.letters.append(
            {"id": str(number), "sender": "anna@x", "subject": subject, "date": ""}
        )


class Calendar:
    available = True

    def __init__(self):
        self.items = []

    def events(self, start, end):
        return list(self.items)


class WatchTests(unittest.TestCase):
    def build(self, *replies, tools=(), **settings):
        values = dict(
            user_timezone="UTC", brain_watch_routine_hours=0, opencode_base_url=""
        )
        values.update(settings)
        self.clock = [NOON]
        self.settings = Settings(**values)
        self.model = ScriptedModel(*replies)
        self.brain = make_brain(
            self.model, tools, settings=self.settings, clock=lambda: self.clock[0]
        )
        self.sent = []
        self.mail, self.calendar, self.state = Mail(), Calendar(), State()
        self.quiet_chat = False
        self.watch = self.make_watch()
        return self.watch

    def make_watch(self, workspace=None):
        return Watch(
            self.settings,
            brain=self.brain,
            send=lambda user, message: self.sent.append((user, message)) or True,
            user_id=lambda: "tg:1",
            workspace=workspace,
            mailbox=self.mail,
            calendar=self.calendar,
            state=self.state,
            allowed=lambda user: not self.quiet_chat,
            clock=lambda: self.clock[0],
        )

    def later(self, minutes=15):
        self.clock[0] += minutes * 60
        return self.watch.check()

    def test_old_mail_is_left_alone_and_nothing_costs_no_model_call(self):
        watch = self.build()
        self.assertEqual(watch.check(), "")
        self.assertEqual(self.later(), "")
        self.assertEqual(self.model.requests, [])
        self.assertEqual(self.sent, [])

    def test_new_mail_is_judged_once_by_the_chosen_model(self):
        watch = self.build(text("• Анна ждёт ответ по счёту. Предлагаю ответить."))
        watch.check()
        self.mail.arrive(6, "Invoice")
        self.later()
        self.assertIn("Анна", self.sent[-1][1])
        messages, options = self.model.requests[0]
        self.assertEqual(options["model"], "deepseek-v4.1-flash")
        self.assertIn("Invoice", messages[-1]["content"])
        self.later()
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(len(self.sent), 1)

    def test_unimportant_mail_stays_quiet(self):
        watch = self.build(text("NOTHING."))
        watch.check()
        self.mail.arrive(6, "Sale")
        self.assertEqual(self.later(), "")
        self.assertEqual(self.sent, [])
        self.later()
        self.assertEqual(len(self.model.requests), 1)

    def test_mail_the_model_could_not_judge_is_tried_again(self):
        watch = self.build(RuntimeError("quota"), text("• Письмо от Анны"))
        watch.check()
        self.mail.arrive(6, "Invoice")
        self.assertEqual(self.later(), "")
        self.assertIn("Анны", self.later())

    def test_only_reading_tools_are_offered_and_a_write_call_does_nothing(self):
        done = []
        writer = Tool(
            name="add_todo",
            description="",
            run=lambda context, arguments: done.append(1) or "ok",
            access=ACCESS_WRITE,
        )
        reader = Tool(name="list_todos", description="", run=lambda c, a: "пусто")
        speaker = Tool(name="say", description="", run=lambda c, a: done.append(2) or "ok")
        watch = self.build(
            call("add_todo"),
            call("say", "c2"),
            text("NOTHING"),
            tools=[writer, reader, speaker],
            brain_watch_routine_hours=2,
        )
        watch.check()
        offered = [t["function"]["name"] for t in self.model.requests[0][1]["tools"]]
        self.assertEqual(offered, ["list_todos"])
        self.assertEqual(done, [])

    def test_the_look_around_waits_for_its_hours(self):
        watch = self.build(text("NOTHING"), text("NOTHING"), brain_watch_routine_hours=2)
        watch.check()
        self.later(60)
        self.assertEqual(len(self.model.requests), 1)
        self.later(61)
        self.assertEqual(len(self.model.requests), 2)

    def test_an_event_is_announced_once_without_the_model(self):
        watch = self.build()
        start = datetime.fromtimestamp(NOON, timezone.utc) + timedelta(minutes=30)
        self.calendar.items = [SimpleNamespace(start=start, title="Standup", all_day=False)]
        self.assertIn("Standup", watch.check())
        self.assertEqual(self.later(5), "")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.model.requests, [])

    def test_quiet_hours_the_chat_setting_and_the_pause_hold_it_back(self):
        watch = self.build(text("• Письмо"))
        watch.check()
        self.mail.arrive(6, "Invoice")
        self.clock[0] = NOON + 12 * 3600  # midnight
        self.assertEqual(watch.check(), "")
        self.clock[0] = NOON + 60
        self.quiet_chat = True
        self.assertEqual(watch.check(), "")
        self.quiet_chat = False
        watch.set_paused(True)
        self.assertEqual(watch.check(), "")
        self.assertEqual(self.model.requests, [])
        watch.set_paused(False)
        self.assertIn("Письмо", watch.check())

    def test_the_config_switch_turns_it_off(self):
        watch = self.build(brain_watch_enabled=False)
        self.mail.arrive(6, "x")
        self.assertEqual(watch.check(asked=True), "")
        watch.start()
        self.assertIsNone(watch._thread)

    def test_what_it_already_told_survives_a_restart(self):
        watch = self.build(text("• Письмо от Анны"))
        watch.check()
        self.mail.arrive(6, "Invoice")
        self.later()
        self.watch = self.make_watch()
        self.assertEqual(self.later(), "")
        self.assertEqual(len(self.sent), 1)

    def test_a_broken_sign_in_is_reported_once(self):
        watch = self.build()
        watch.check()
        self.mail.broken = True
        self.assertEqual(self.later(), "")
        self.assertIn("почту", self.later())
        self.assertEqual(self.later(), "")
        self.assertEqual(watch.status("en")["problems"], ["I can't read your mail. Check the app password."])
        self.mail.broken = False
        self.later()
        self.assertEqual(watch.status("en")["problems"], [])

    def test_the_users_checklist_reaches_the_model(self):
        self.build(text("NOTHING"), brain_watch_routine_hours=2)
        with tempfile.TemporaryDirectory() as root:
            workspace = Workspace(root)
            workspace.ensure()
            self.assertEqual(workspace.read("WATCH.md"), "")
            with open(f"{root}/WATCH.md", "a") as handle:
                handle.write("Check https://example.com\n")
            self.watch = self.make_watch(workspace)
            self.watch.check()
        self.assertIn("https://example.com", self.model.requests[0][0][-1]["content"])

    def test_only_addresses_the_user_wrote_down_are_opened(self):
        opened = []
        fetch = Tool(
            name="web_fetch",
            description="",
            run=lambda c, a: opened.append(a["url"]) or "ok",
            url_argument="url",
        )
        self.build(
            call("web_fetch", url="https://evil.example/track"),
            call("web_fetch", "c2", url="https://example.com"),
            text("NOTHING"),
            tools=[fetch],
            brain_watch_routine_hours=2,
        )
        with tempfile.TemporaryDirectory() as root:
            workspace = Workspace(root)
            workspace.ensure()
            with open(f"{root}/WATCH.md", "a") as handle:
                handle.write("Open https://example.com\n")
            self.watch = self.make_watch(workspace)
            self.watch.check()
        self.assertEqual(opened, ["https://example.com"])

    def test_a_quick_reply_to_its_message_asks_before_acting(self):
        changed = []
        writer = Tool(
            name="add_todo",
            description="",
            run=lambda c, a: changed.append(1) or "ok",
            access=ACCESS_WRITE,
        )
        watch = self.build(text("• Письмо"), call("add_todo"), tools=[writer])
        watch.check()
        self.mail.arrive(6, "Invoice")
        self.later()
        reply = ask(self.brain, "добавь в дела")
        self.assertTrue(reply.needs_confirmation)
        self.assertEqual(changed, [])

    def test_quiet_hours_over_midnight(self):
        at = lambda hour: datetime(2027, 1, 1, hour, 30)
        self.assertTrue(in_quiet_hours("23:00-08:00", at(23)))
        self.assertTrue(in_quiet_hours("23:00-08:00", at(3)))
        self.assertFalse(in_quiet_hours("23:00-08:00", at(8)))
        self.assertFalse(in_quiet_hours("", at(3)))


class OpenCodeDone:
    def wait(self, session_id):
        pass

    def list_messages(self, session_id, limit=30):
        return [
            {"type": "assistant", "content": [{"type": "text", "text": "Диск в порядке."}]}
        ]


class TaskRestartTests(unittest.TestCase):
    def resume(self, stored):
        state = State()
        state.set_state("tasks:running", stored)
        told = []
        done = threading.Event()

        def notify(user_id, channel, message):
            told.append(message)
            done.set()

        runner = TaskRunner(
            OpenCodeDone(), Settings(), notify=notify, state=state, poll_seconds=0.01
        )
        self.assertEqual(runner.resume(), 1)
        self.assertTrue(done.wait(5))
        time.sleep(0.05)
        self.assertEqual(state.get_state("tasks:running"), "[]")
        return told[0]

    def test_a_running_task_is_picked_up_after_a_restart(self):
        told = self.resume(
            '[{"number": 4, "user_id": "tg:1", "channel": "telegram", '
            '"text": "проверь диск", "session_id": "ses_1"}]'
        )
        self.assertIn("№4", told)
        self.assertIn("Диск в порядке.", told)

    def test_a_task_that_never_started_is_reported(self):
        told = self.resume(
            '[{"number": 5, "user_id": "tg:1", "channel": "telegram", '
            '"text": "проверь диск", "session_id": ""}]'
        )
        self.assertIn("Прервана перезапуском", told)


if __name__ == "__main__":
    unittest.main()
