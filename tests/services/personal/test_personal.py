import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from matrix_alice.config import Settings
from matrix_alice.integrations.storage.personal_store import PersonalStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.personal.personal import PersonalService

TZ = "Europe/Moscow"
NOW_DT = datetime(2026, 12, 29, 10, 0, tzinfo=ZoneInfo(TZ))
NOW = NOW_DT.timestamp()
USER = "u1"


def ts(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(TZ)).timestamp()


class PersonalServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.db = SqliteDatabase(os.path.join(self.tmpdir.name, "personal.sqlite3"))
        self.addCleanup(self.db.close)
        self.store = PersonalStore(self.db)
        self.settings = Settings(user_timezone=TZ)
        self.svc = PersonalService(self.store, self.settings, now_fn=lambda: NOW)

    # -- reminders ------------------------------------------------------

    def test_reminder_add_relative(self):
        reply = self.svc.handle("Напомни через 5 минут позвонить маме", USER)
        self.assertIsNotNone(reply)
        self.assertIn("напомню", reply.text.lower())
        self.assertIn("через 5 минут", reply.text)

        reminders = self.store.list_reminders(USER)
        self.assertEqual(len(reminders), 1)
        reminder = reminders[0]
        self.assertEqual(reminder["text"], "позвонить маме")
        self.assertEqual(reminder["kind"], "once")
        self.assertEqual(reminder["action_kind"], "notify")
        self.assertAlmostEqual(reminder["next_run_at"], NOW + 300)

    def test_reminder_add_recurring_digest(self):
        reply = self.svc.handle("каждое утро в 8 утренняя сводка", USER)
        self.assertIsNotNone(reply)
        self.assertIn("буду присылать сводку", reply.text)

        reminder = self.store.list_reminders(USER)[0]
        self.assertEqual(reminder["kind"], "daily")
        self.assertEqual(reminder["action_kind"], "digest")
        self.assertEqual(reminder["time_of_day"], "08:00")
        self.assertAlmostEqual(reminder["next_run_at"], ts(2026, 12, 30, 8, 0))

    def test_reminder_add_weekly_agent(self):
        reply = self.svc.handle(
            "каждую пятницу в 18 проверить сервер", USER
        )
        self.assertIsNotNone(reply)
        self.assertIn("буду напоминать", reply.text)
        self.assertIn("пятницу", reply.text)

        reminder = self.store.list_reminders(USER)[0]
        self.assertEqual(reminder["kind"], "weekly")
        self.assertEqual(reminder["weekdays"], [4])
        self.assertEqual(reminder["action_kind"], "agent")

    def test_reminder_list_and_clear(self):
        self.svc.handle("напомни в 20:00 выключить свет", USER)
        self.svc.handle("напомни завтра в 9 позвонить врачу", USER)

        reply = self.svc.handle("что у меня в напоминаниях", USER)
        self.assertIsNotNone(reply)
        self.assertIn("2 напоминания", reply.text)
        self.assertIn("выключить свет", reply.text)
        self.assertIn("позвонить врачу", reply.text)

        reply = self.svc.handle("удали все напоминания", USER)
        self.assertIsNotNone(reply)
        self.assertEqual(self.store.list_reminders(USER), [])

        reply = self.svc.handle("мои напоминания", USER)
        self.assertIn("Напоминаний нет", reply.text)

    def test_reminder_cancel_by_text_and_id(self):
        self.svc.handle("напомни через 5 минут позвонить маме", USER)
        self.svc.handle("напомни через 10 минут выключить свет", USER)

        reply = self.svc.handle("отмени напоминание позвонить", USER)
        self.assertIsNotNone(reply)
        self.assertIn("удалил", reply.text.lower())
        remaining = self.store.list_reminders(USER)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["text"], "выключить свет")

        reminder_id = remaining[0]["id"]
        reply = self.svc.handle(f"удали напоминание {reminder_id}", USER)
        self.assertIsNotNone(reply)
        self.assertEqual(self.store.list_reminders(USER), [])

    def test_reminder_cancel_not_found(self):
        self.svc.handle("напомни через 5 минут позвонить маме", USER)
        reply = self.svc.handle("удали напоминание сходить в кино", USER)
        self.assertIsNotNone(reply)
        self.assertIn("не нашёл", reply.text.lower())
        self.assertIn("позвонить маме", reply.text)
        self.assertEqual(len(self.store.list_reminders(USER)), 1)

    # -- todos ----------------------------------------------------------

    def test_todo_add_list_complete_remove(self):
        reply = self.svc.handle("добавь в список купить хлеб", USER)
        self.assertIsNotNone(reply)
        self.assertIn("Добавил", reply.text)
        reply = self.svc.handle("добавь задачу позвонить маме", USER)
        self.assertIsNotNone(reply)

        todos = self.store.list_todos(USER)
        self.assertEqual(
            [todo["text"] for todo in todos], ["купить хлеб", "позвонить маме"]
        )

        reply = self.svc.handle("что в списке", USER)
        self.assertIsNotNone(reply)
        self.assertIn("2 задачи", reply.text)
        self.assertIn("купить хлеб", reply.text)

        reply = self.svc.handle("сделано купить хлеб", USER)
        self.assertIsNotNone(reply)
        self.assertIn("выполнено", reply.text.lower())
        self.assertEqual(
            [todo["text"] for todo in self.store.list_todos(USER)],
            ["позвонить маме"],
        )
        self.assertEqual(len(self.store.list_todos(USER, include_done=True)), 2)

        reply = self.svc.handle("убери из списка позвонить маме", USER)
        self.assertIsNotNone(reply)
        self.assertIn("Убрал", reply.text)
        self.assertEqual(self.store.list_todos(USER), [])

        self.svc.handle("добавь в список помыть посуду", USER)
        reply = self.svc.handle("очисти список", USER)
        self.assertIsNotNone(reply)
        self.assertEqual(self.store.list_todos(USER, include_done=True), [])

    def test_todo_list_phrases(self):
        self.svc.handle("добавь в список купить хлеб", USER)
        for phrase in ("мои задачи", "покажи список", "список дел"):
            reply = self.svc.handle(phrase, USER)
            self.assertIsNotNone(reply, phrase)
            self.assertIn("купить хлеб", reply.text)
        self.svc.handle("удали из списка купить хлеб", USER)
        reply = self.svc.handle("мои задачи", USER)
        self.assertIn("Список дел пуст", reply.text)

    def test_reopen_todo_by_id_is_owner_scoped(self):
        todo_id = self.store.add_todo(USER, "купить хлеб")
        self.assertTrue(self.store.complete_todo_by_id(USER, todo_id))
        self.assertFalse(self.store.reopen_todo_by_id("other-user", todo_id))
        self.assertTrue(self.store.get_todo(USER, todo_id)["done"])
        self.assertTrue(self.store.reopen_todo_by_id(USER, todo_id))
        todo = self.store.get_todo(USER, todo_id)
        self.assertFalse(todo["done"])
        self.assertIsNone(todo["done_at"])
        self.assertFalse(self.store.reopen_todo_by_id(USER, todo_id))
        self.assertFalse(self.store.reopen_todo_by_id(USER, "not-an-id"))

    # -- notes ----------------------------------------------------------

    def test_notes(self):
        reply = self.svc.handle("запиши заметку идея для проекта", USER)
        self.assertIsNotNone(reply)
        self.assertIn("Записал заметку", reply.text)

        reply = self.svc.handle("новая заметка купить молоко", USER)
        self.assertIsNotNone(reply)

        notes = self.store.list_notes(USER)
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["text"], "купить молоко")

        reply = self.svc.handle("покажи заметки", USER)
        self.assertIsNotNone(reply)
        self.assertIn("идея для проекта", reply.text)
        self.assertIn("купить молоко", reply.text)

        self.assertEqual(self.store.remove_note(USER, "молоко"), 1)
        self.assertEqual(len(self.store.list_notes(USER)), 1)

    # -- calendar -------------------------------------------------------

    def test_calendar_event_and_list(self):
        reply = self.svc.handle("добавь встречу завтра в 15:00 с врачом", USER)
        self.assertIsNotNone(reply)
        self.assertIn("добавил в календарь", reply.text.lower())
        self.assertIn("с врачом", reply.text)

        events = self.store.list_events(
            USER, ts(2026, 12, 29), ts(2027, 1, 1)
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["title"], "с врачом")
        self.assertAlmostEqual(events[0]["start_at"], ts(2026, 12, 30, 15, 0))

        reply = self.svc.handle("что у меня завтра", USER)
        self.assertIsNotNone(reply)
        self.assertIn("завтра", reply.text.lower())
        self.assertIn("с врачом", reply.text)
        self.assertIn("15:00", reply.text)

        reply = self.svc.handle("планы на сегодня", USER)
        self.assertIsNotNone(reply)
        self.assertIn("событий нет", reply.text)

        reply = self.svc.handle("что у меня на неделю", USER)
        self.assertIsNotNone(reply)
        self.assertIn("с врачом", reply.text)

        reply = self.svc.handle("что в календаре", USER)
        self.assertIsNotNone(reply)
        self.assertIn("сегодня", reply.text)

    def test_event_without_time_or_date_is_not_handled(self):
        self.assertIsNone(self.svc.handle("добавь встречу с врачом", USER))
        self.assertEqual(
            self.store.list_events(USER, ts(2026, 12, 29), ts(2027, 1, 10)),
            [],
        )

    # -- collisions -----------------------------------------------------

    def test_non_personal_commands_return_none(self):
        self.assertIsNone(self.svc.handle("запомни что я люблю чай", USER))
        self.assertIsNone(self.svc.handle("добавь в фоне проверь логи", USER))
        self.assertIsNone(self.svc.handle("добавь задачу в фоне проверь логи", USER))
        self.assertIsNone(self.svc.handle("что в работе", USER))
        self.assertIsNone(self.svc.handle("какие задачи в работе", USER))
        self.assertIsNone(self.svc.handle("просто поговорим", USER))
        self.assertIsNone(self.svc.handle("", USER))
        self.assertEqual(self.store.list_todos(USER), [])

    # -- named sessions -------------------------------------------------

    def test_named_session_wrappers(self):
        self.svc.save_named_session(USER, "Работа", "sess-1")
        found = self.svc.find_named_session(USER, "работа")
        self.assertIsNotNone(found)
        self.assertEqual(found["session_id"], "sess-1")

        self.svc.save_named_session(USER, "работа", "sess-2")
        sessions = self.svc.list_named_sessions(USER)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(
            self.svc.find_named_session(USER, "РАБОТА")["session_id"], "sess-2"
        )
        self.assertIsNone(self.svc.find_named_session(USER, "нет такого"))


if __name__ == "__main__":
    unittest.main()
