import tempfile
import time
import unittest

from matrix_alice.config import Settings
from matrix_alice.core.brain import ToolContext
from matrix_alice.integrations.storage import (
    JobStore,
    MemoryStore,
    PersonalStore,
    SqliteDatabase,
)
from matrix_alice.services.brain import Deps, TaskRunner, build_tools
from matrix_alice.services.brain.tasks import said_lines
from matrix_alice.services.jobs import JobService
from matrix_alice.services.memory import MemoryService
from matrix_alice.services.personal import PersonalService


class DataToolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = Settings(user_timezone="Europe/Moscow")
        db = SqliteDatabase(f"{folder.name}/db.sqlite3")
        self.addCleanup(db.close)
        self.store = PersonalStore(db)
        self.memory = MemoryService(settings, MemoryStore(db))
        deps = Deps(
            settings=settings,
            memory=self.memory,
            personal=PersonalService(self.store, settings),
        )
        self.tools = {tool.name: tool for tool in build_tools(deps)}
        self.context = ToolContext(user_id="tg:1")

    def run_tool(self, name, **arguments):
        return self.tools[name].run(self.context, arguments)

    def test_the_tool_set_stays_lean(self):
        self.assertEqual(
            sorted(self.tools),
            [
                "add_reminder", "add_todo", "cancel_reminder", "complete_todo",
                "forget", "list_reminders", "list_todos", "note", "offer_choices", "recall",
                "remember", "say", "search_history",
            ],
        )

    def test_reminder_is_stored_at_the_local_time(self):
        out = self.run_tool("add_reminder", at="2099-03-01 09:30", text="зубной")
        self.assertIn("2099-03-01 09:30", out)
        row = self.store.list_reminders("tg:1")[0]
        self.assertEqual((row["kind"], row["action_kind"]), ("once", "notify"))
        self.assertIn("зубной", self.run_tool("list_reminders"))
        self.assertEqual(self.run_tool("cancel_reminder", number=row["id"]), "Удалила.")

    def test_repeating_agent_job_with_a_past_start_moves_forward(self):
        self.run_tool(
            "add_reminder",
            at="2000-01-01 08:00",
            text="проверь сервер",
            repeat="daily",
            action="agent",
        )
        row = self.store.list_reminders("tg:1")[0]
        self.assertGreater(row["next_run_at"], time.time())
        self.assertEqual(row["action_kind"], "agent")

    def test_todos_and_memory(self):
        self.run_tool("add_todo", text="молоко")
        self.assertIn("молоко", self.run_tool("list_todos"))
        self.run_tool("remember", fact="люблю зелёный чай")
        self.assertIn("чай", self.run_tool("recall", query=""))


class FakeOpenCode:
    def __init__(self, messages):
        self.messages = messages
        self.prompts = []

    def create_session(self, title, directory, model=None):
        return "ses_1"

    def prompt(self, sid, prompt):
        self.prompts.append(prompt)

    def wait(self, sid):
        time.sleep(0.15)

    def list_messages(self, sid, limit=30):
        return self.messages

    def interrupt(self, sid):
        pass


class TaskRunnerTests(unittest.TestCase):
    def test_worker_updates_are_spoken_and_the_report_is_delivered(self):
        messages = [
            {
                "type": "assistant",
                "content": [
                    {"type": "text", "text": "СКАЗАТЬ: Диск проверен\nИтог: всё в порядке"}
                ],
            },
            {"type": "user", "content": []},
        ]
        delivered, spoken = [], []
        opencode = FakeOpenCode(messages)
        runner = TaskRunner(
            opencode,
            Settings(),
            notify=lambda user, channel, body: delivered.append((user, body)),
            poll_seconds=0.03,
        )
        number = runner.start("tg:1", "telegram", "проверь диск", say=spoken.append)
        deadline = time.time() + 5
        while not delivered and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(spoken, ["Диск проверен"])
        self.assertEqual(delivered[0][0], "tg:1")
        self.assertIn("Итог: всё в порядке", delivered[0][1])
        self.assertNotIn("СКАЗАТЬ", delivered[0][1])
        self.assertIn("готова", runner.status("tg:1", number))
        self.assertEqual(runner.status("tg:2", number), "Нет такой задачи.")

    def test_said_lines_are_oldest_first(self):
        def message(line):
            return {"type": "assistant", "content": [{"type": "text", "text": line}]}

        self.assertEqual(
            said_lines([message("СКАЗАТЬ: два"), message("СКАЗАТЬ: один")]),
            ["один", "два"],
        )

    def test_job_numbers_come_from_the_job_log(self):
        with tempfile.TemporaryDirectory() as root:
            db = SqliteDatabase(f"{root}/db.sqlite3")
            jobs = JobService(Settings(), JobStore(db))
            runner = TaskRunner(
                FakeOpenCode([]), Settings(), jobs=jobs, poll_seconds=0.02
            )
            number = runner.start("tg:1", "telegram", "x")
            time.sleep(0.4)
            self.assertIsNotNone(jobs.get(number, "tg:1"))
            db.close()
