import threading
import unittest
from types import SimpleNamespace

from matrix_alice.config import Settings
from matrix_alice.services.agent.context import (
    DEFAULT_CONTEXT_BUDGET_CHARS,
    ContextBuilder,
    record_exchange,
)


class FakePreferences:
    def __init__(self, style="", error=None):
        self.style = style
        self.error = error
        self.calls = []

    def style_instruction(self, user_id):
        self.calls.append(user_id)
        if self.error is not None:
            raise self.error
        return self.style


class FakeMemory:
    def __init__(self, context="", profile="", error=None, record_error=None):
        self.context = context
        self.profile = profile
        self.error = error
        self.record_error = record_error
        self.context_calls = []
        self.recorded = []
        self.summarized = []
        self.summary_calls = []
        self.summary_event = threading.Event()

    def context_text(self, user_id, query=""):
        self.context_calls.append((user_id, query))
        if self.error is not None:
            raise self.error
        return self.context

    def profile_text(self, user_id):
        self.profile_calls = getattr(self, "profile_calls", []) + [user_id]
        return self.profile

    def record_exchange(
        self, user_id, user_text, assistant_text, transport="yandex"
    ):
        if self.record_error is not None:
            raise self.record_error
        self.recorded.append(
            {
                "user_id": user_id,
                "user_text": user_text,
                "assistant_text": assistant_text,
                "transport": transport,
            }
        )

    def summarize_if_needed(self, user_id):
        self.summarized.append(user_id)
        self.summary_event.set()


class LegacyMemory:
    def __init__(self, context=""):
        self.context = context
        self.calls = []

    def context_text(self, user_id):
        self.calls.append(user_id)
        return self.context


class TopicMemory:
    def __init__(self, context=""):
        self.context = context
        self.calls = []

    def context_text(self, user_id, topic):
        self.calls.append((user_id, topic))
        return self.context


class FakeProfileProvider:
    def __init__(self, text="", error=None):
        self.text = text
        self.error = error
        self.calls = []

    def profile_text(self, user_id):
        self.calls.append(user_id)
        if self.error is not None:
            raise self.error
        return self.text


class FakeTasksProvider:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error
        self.calls = []

    def list_todos(self, user_id):
        self.calls.append(user_id)
        if self.error is not None:
            raise self.error
        return self.value


class FakeRemindersProvider:
    def __init__(self, text="", error=None):
        self.text = text
        self.error = error
        self.calls = []

    def reminders_text(self, user_id):
        self.calls.append(user_id)
        if self.error is not None:
            raise self.error
        return self.text


class FakeExchangeProvider:
    def __init__(self, text="", error=None):
        self.text = text
        self.error = error
        self.calls = []

    def exchange_notes_text(self, user_id, query):
        self.calls.append((user_id, query))
        if self.error is not None:
            raise self.error
        return self.text


class FakeStore:
    def __init__(self, todos=None, reminders=None):
        self.todos = todos or []
        self.reminders = reminders or []

    def list_todos(self, user_id):
        return self.todos

    def list_reminders(self, user_id):
        return self.reminders


class FakePersonal:
    def __init__(self, store):
        self.store = store


class ContextLayerTests(unittest.TestCase):
    def test_layers_are_ordered_with_headers_and_query(self):
        prefs = FakePreferences("Стиль ответа: коротко.")
        memory = FakeMemory("Долгосрочная память:\n- любит чай")
        profile = FakeProfileProvider("Профиль: имя Иван")
        tasks = FakeTasksProvider(
            [{"text": "купить хлеб"}, {"text": "позвонить"}]
        )
        reminders = FakeRemindersProvider("1. позвонить маме")
        exchange = FakeExchangeProvider(
            "Пользователь: спрашивал о чае"
        )
        builder = ContextBuilder(
            Settings(),
            memory=memory,
            preferences=prefs,
            profile_provider=profile,
            tasks_provider=tasks,
            reminders_provider=reminders,
            exchange_notes_provider=exchange,
        )

        context = builder.build("user-1", "что я люблю?")

        self.assertEqual(
            context,
            "Стиль ответа: коротко."
            "\n\nДолгосрочная память:\n- любит чай"
            "\n\nПрофиль пользователя:\nПрофиль: имя Иван"
            "\n\nОткрытые задачи:\nкупить хлеб\nпозвонить"
            "\n\nАктивные напоминания:\n1. позвонить маме"
            "\n\nЗаметки из прошлых разговоров:"
            "\nПользователь: спрашивал о чае",
        )
        self.assertEqual(prefs.calls, ["user-1"])
        self.assertEqual(memory.context_calls, [("user-1", "что я люблю?")])
        self.assertEqual(profile.calls, ["user-1"])
        self.assertEqual(tasks.calls, ["user-1"])
        self.assertEqual(reminders.calls, ["user-1"])
        self.assertEqual(exchange.calls, [("user-1", "что я люблю?")])

    def test_memory_query_fallback_to_legacy_signatures(self):
        legacy = LegacyMemory("Старая память")
        builder = ContextBuilder(Settings(), memory=legacy)
        self.assertEqual(builder.build("user-1", "вопрос"), "Старая память")
        self.assertEqual(legacy.calls, ["user-1"])

        positional = TopicMemory("Позиционная память")
        builder = ContextBuilder(Settings(), memory=positional)
        self.assertEqual(
            builder.build("user-1", "тема"), "Позиционная память"
        )
        self.assertEqual(positional.calls, [("user-1", "тема")])

    def test_auto_profile_from_memory_method_and_provider(self):
        memory = FakeMemory(
            "Долгосрочная память:\n- любит чай",
            profile="Пользователь: имя Иван",
        )
        builder = ContextBuilder(Settings(), memory=memory)
        context = builder.build("user-1", "привет")
        self.assertIn("Долгосрочная память:", context)
        self.assertIn("Профиль пользователя:\nПользователь: имя Иван", context)
        self.assertEqual(memory.profile_calls, ["user-1"])

        # A profile provider takes precedence over memory.profile_text.
        memory2 = FakeMemory("Память", profile="Из памяти")
        profile = FakeProfileProvider("Из провайдера")
        builder2 = ContextBuilder(
            Settings(),
            memory=memory2,
            profile_provider=profile,
        )
        context2 = builder2.build("user-1", "привет")
        self.assertIn("Из провайдера", context2)
        self.assertNotIn("Из памяти", context2)
        self.assertEqual(profile.calls, ["user-1"])

    def test_dedupe_repeated_lines_and_sentences_across_layers(self):
        prefs = FakePreferences("Ответь коротко. Ответь коротко.")
        memory = FakeMemory(
            "Долгосрочная память:\n- Любит чай\n- Любит чай"
        )
        profile = FakeProfileProvider("Любит чай")
        tasks = FakeTasksProvider(["Задача А", "Задача А", "Задача Б"])
        reminders = FakeRemindersProvider("Задача Б")
        builder = ContextBuilder(
            Settings(),
            memory=memory,
            preferences=prefs,
            profile_provider=profile,
            tasks_provider=tasks,
            reminders_provider=reminders,
        )

        context = builder.build("user-1", "вопрос")

        self.assertEqual(context.count("Любит чай"), 1)
        self.assertEqual(context.count("Задача А"), 1)
        self.assertEqual(context.count("Задача Б"), 1)
        self.assertEqual(context.count("Ответь коротко."), 1)
        self.assertNotIn("Профиль пользователя:", context)
        self.assertNotIn("Активные напоминания:", context)
        self.assertIn("Открытые задачи:\nЗадача А\nЗадача Б", context)

    def test_same_fact_in_memory_and_profile_is_not_duplicated(self):
        memory = FakeMemory(
            "Долгосрочная память:\n- Пользователь: имя Иван",
            profile="Пользователь: имя Иван",
        )
        builder = ContextBuilder(Settings(), memory=memory)
        context = builder.build("user-1", "вопрос")
        self.assertEqual(context.count("Пользователь: имя Иван"), 1)
        self.assertNotIn("Профиль пользователя:", context)

    def test_memory_find_history_fills_exchange_notes_layer(self):
        class HistoryMemory(FakeMemory):
            def __init__(self, context, history):
                super().__init__(context)
                self.history = history
                self.history_calls = []

            def find_history(self, user_id, query):
                self.history_calls.append((user_id, query))
                return self.history

        memory = HistoryMemory(
            "Долгосрочная память:\n- любит чай",
            [
                {"role": "user", "content": "Где находится Москва?"},
                {"role": "assistant", "content": "Москва — столица."},
            ],
        )
        builder = ContextBuilder(Settings(), memory=memory)
        context = builder.build("user-1", "Москва")
        self.assertIn(
            "Заметки из прошлых разговоров:\n"
            "- Пользователь: Где находится Москва?\n"
            "- Ассистент: Москва — столица.",
            context,
        )
        self.assertEqual(
            memory.history_calls, [("user-1", "Москва")]
        )

        # Transcript lines already present in memory context are deduped.
        memory2 = HistoryMemory(
            "Долгосрочная память:\n- Пользователь: Где Москва?",
            [{"role": "user", "content": "Где Москва?"}],
        )
        builder2 = ContextBuilder(Settings(), memory=memory2)
        context2 = builder2.build("user-1", "Москва")
        self.assertEqual(context2.count("Где Москва?"), 1)
        self.assertNotIn("Заметки из прошлых разговоров:", context2)


class ContextBudgetTests(unittest.TestCase):
    def test_budget_defaults_and_invalid_values(self):
        self.assertEqual(
            ContextBuilder(Settings()).budget_chars(),
            DEFAULT_CONTEXT_BUDGET_CHARS,
        )
        self.assertEqual(
            ContextBuilder(None).budget_chars(),
            DEFAULT_CONTEXT_BUDGET_CHARS,
        )
        self.assertEqual(
            ContextBuilder(
                SimpleNamespace(agent_context_budget_chars="bad")
            ).budget_chars(),
            DEFAULT_CONTEXT_BUDGET_CHARS,
        )
        self.assertEqual(
            ContextBuilder(
                SimpleNamespace(agent_context_budget_chars=-5)
            ).budget_chars(),
            0,
        )

    def test_default_budget_enforced_for_long_memory(self):
        long_context = "\n".join(
            f"Факт {index}: " + "x" * 100 for index in range(200)
        )
        memory = FakeMemory(long_context)
        builder = ContextBuilder(Settings(), memory=memory)
        context = builder.build("user-1", "вопрос")
        self.assertGreater(len(context), 0)
        self.assertLessEqual(len(context), DEFAULT_CONTEXT_BUDGET_CHARS)

    def test_priority_truncates_at_line_boundary(self):
        memory_text = "M1\nM2\nM3\nM4"
        budget = len("S\n\nM1\nM2")
        settings = SimpleNamespace(agent_context_budget_chars=budget)
        prefs = FakePreferences("S")
        memory = FakeMemory(memory_text)
        profile = FakeProfileProvider("P")
        tasks = FakeTasksProvider(["T"])
        builder = ContextBuilder(
            settings,
            memory=memory,
            preferences=prefs,
            profile_provider=profile,
            tasks_provider=tasks,
        )

        context = builder.build("user-1", "q")

        self.assertEqual(context, "S\n\nM1\nM2")
        self.assertLessEqual(len(context), budget)
        self.assertEqual(profile.calls, ["user-1"])
        # Lower-priority providers may be queried, but dropped by the budget.
        self.assertEqual(tasks.calls, ["user-1"])

    def test_priority_keeps_higher_layers_and_drops_lower_ones(self):
        style = "Стиль."
        memory_text = "Память:\n- один\n- два\n- три"
        profile_text = "Иван\nМосква"
        budget = len(style) + 2 + len("Память:\n- один\n- два")
        settings = SimpleNamespace(agent_context_budget_chars=budget)
        builder = ContextBuilder(
            settings,
            memory=FakeMemory(memory_text),
            preferences=FakePreferences(style),
            profile_provider=FakeProfileProvider(profile_text),
            tasks_provider=FakeTasksProvider(["задача"]),
        )

        context = builder.build("user-1", "q")

        self.assertEqual(
            context, "Стиль.\n\nПамять:\n- один\n- два"
        )
        self.assertLessEqual(len(context), budget)
        self.assertNotIn("Профиль пользователя:", context)
        self.assertNotIn("Открытые задачи:", context)

    def test_char_boundary_truncation_is_deterministic(self):
        budget = 10
        settings = SimpleNamespace(agent_context_budget_chars=budget)
        prefs = FakePreferences("abcdefghijklmnop")
        builder = ContextBuilder(settings, preferences=prefs)

        first = builder.build("user-1", "q")
        second = builder.build("user-1", "q")

        self.assertEqual(first, second)
        self.assertEqual(first, "abcdefghi…")
        self.assertEqual(len(first), budget)

    def test_zero_budget_disables_context_and_provider_calls(self):
        settings = SimpleNamespace(agent_context_budget_chars=0)
        prefs = FakePreferences("Стиль")
        memory = FakeMemory("Память")
        builder = ContextBuilder(settings, memory=memory, preferences=prefs)
        self.assertEqual(builder.build("user-1", "q"), "")
        self.assertEqual(prefs.calls, [])
        self.assertEqual(memory.context_calls, [])

    def test_provider_errors_are_nonfatal(self):
        prefs = FakePreferences(error=RuntimeError("prefs down"))
        memory = FakeMemory(error=RuntimeError("memory down"))
        profile = FakeProfileProvider(error=RuntimeError("profile down"))
        reminders = FakeRemindersProvider(error=RuntimeError("rem down"))
        exchange = FakeExchangeProvider(error=RuntimeError("notes down"))
        healthy = FakeTasksProvider(["рабочая задача"])
        builder = ContextBuilder(
            Settings(),
            memory=memory,
            preferences=prefs,
            profile_provider=profile,
            tasks_provider=healthy,
            reminders_provider=reminders,
            exchange_notes_provider=exchange,
        )
        context = builder.build("user-1", "q")
        self.assertEqual(context, "Открытые задачи:\nрабочая задача")


class ContextIntegrationTests(unittest.TestCase):
    def test_personal_store_provides_tasks_and_reminders(self):
        personal = FakePersonal(
            FakeStore(
                todos=[{"text": "сделать отчёт"}],
                reminders=[{"text": "позвонить маме"}],
            )
        )
        builder = ContextBuilder(Settings(), personal=personal)
        context = builder.build("user-1", "q")
        self.assertEqual(
            context,
            "Открытые задачи:\nсделать отчёт"
            "\n\nАктивные напоминания:\nпозвонить маме",
        )

    def test_build_for_state_and_extra_context(self):
        builder = ContextBuilder(
            Settings(),
            preferences=FakePreferences("Коротко."),
        )
        st = SimpleNamespace(user_id="user-1")
        self.assertEqual(
            builder.build_for_state(st, "привет"), "Коротко."
        )
        self.assertEqual(
            builder.extra_context(st, "привет"), "Коротко."
        )

    def test_record_exchange_helper_records_transport_and_summarizes(self):
        memory = FakeMemory()
        st = SimpleNamespace(user_id="user-1", transport="telegram")
        record_exchange(memory, st, "вопрос", "ответ")
        self.assertEqual(
            memory.recorded,
            [
                {
                    "user_id": "user-1",
                    "user_text": "вопрос",
                    "assistant_text": "ответ",
                    "transport": "telegram",
                }
            ],
        )
        self.assertTrue(memory.summary_event.wait(1))
        self.assertEqual(memory.summarized, ["user-1"])

    def test_record_exchange_helper_handles_none_and_errors(self):
        record_exchange(None, SimpleNamespace(user_id="u"), "q", "a")
        memory = FakeMemory(record_error=RuntimeError("memory down"))
        st = SimpleNamespace(user_id="user-1")
        record_exchange(memory, st, "вопрос", "ответ")
        self.assertEqual(memory.recorded, [])
        self.assertEqual(memory.summarized, [])

    def test_builder_record_exchange_delegates_to_memory(self):
        memory = FakeMemory()
        builder = ContextBuilder(Settings(), memory=memory)
        st = SimpleNamespace(user_id="user-1", transport="yandex")
        builder.record_exchange(st, "вопрос", "ответ")
        self.assertEqual(len(memory.recorded), 1)
        self.assertEqual(memory.recorded[0]["transport"], "yandex")


if __name__ == "__main__":
    unittest.main()
