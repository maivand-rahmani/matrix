import os
import tempfile
import unittest
from unittest.mock import patch

from matrix_alice.config import Settings
from matrix_alice.core.memory import (
    CONTEXT_HEADER,
    ConversationSummary,
    MemoryFact,
    TranscriptEntry,
    auto_profile_facts,
    extractive_summary,
    format_context,
)
from matrix_alice.integrations.storage.memory_store import MemoryStore
from matrix_alice.integrations.storage.sqlite import SqliteDatabase
from matrix_alice.services.memory import MemoryService


def make_settings(**overrides):
    defaults = dict(
        memory_enabled=True,
        memory_context_limit=4,
        memory_history_limit=8,
        memory_summary_enabled=True,
        memory_summary_every=4,
        memory_auto_profile=True,
    )
    defaults.update(overrides)
    return Settings(**defaults)


class MemoryCoreTests(unittest.TestCase):
    def test_dataclass_defaults(self):
        fact = MemoryFact()
        self.assertEqual(fact.kind, "fact")
        self.assertEqual(fact.importance, 1.0)
        self.assertIsNone(fact.expires_at)
        self.assertEqual(fact.last_used_at, 0.0)
        self.assertEqual(fact.use_count, 0)
        self.assertEqual(fact.source, "")
        entry = TranscriptEntry()
        self.assertEqual(entry.transport, "yandex")
        summary = ConversationSummary()
        self.assertEqual(summary.content, "")
        self.assertEqual(summary.from_transcript_id, 0)
        self.assertEqual(summary.to_transcript_id, 0)
        self.assertEqual(summary.message_count, 0)

    def test_auto_profile_extracts_russian_statements(self):
        facts = auto_profile_facts(
            "Привет! Меня зовут Иван. Я живу в Москве и работаю над проектом Альфа."
        )
        self.assertIn("Пользователь: имя Иван", facts)
        self.assertIn("Город пользователя: Москве", facts)
        self.assertIn("Проект пользователя: Альфа", facts)

        self.assertEqual(
            auto_profile_facts("Зови меня Алекс, я живу в Санкт-Петербурге"),
            ["Пользователь: имя Алекс", "Город пользователя: Санкт-Петербурге"],
        )
        self.assertEqual(
            auto_profile_facts("Называй меня Мастер"),
            ["Пользователь: имя Мастер"],
        )
        self.assertEqual(
            auto_profile_facts("Мой проект Гамма"), ["Проект пользователя: Гамма"]
        )
        self.assertEqual(
            auto_profile_facts("Я работаю над новым сайтом"),
            ["Проект пользователя: новым сайтом"],
        )
        self.assertEqual(
            auto_profile_facts("Мой город Казань"),
            ["Город пользователя: Казань"],
        )

    def test_auto_profile_handles_run_on_speech_and_deduplicates(self):
        facts = auto_profile_facts("Зови меня Иван и я живу в Москве")
        self.assertEqual(
            facts, ["Пользователь: имя Иван", "Город пользователя: Москве"]
        )
        duplicated = auto_profile_facts("Меня зовут Иван. Меня зовут Иван.")
        self.assertEqual(duplicated, ["Пользователь: имя Иван"])

    def test_auto_profile_is_conservative(self):
        self.assertEqual(auto_profile_facts(""), [])
        self.assertEqual(auto_profile_facts("Привет, как дела?"), [])
        self.assertEqual(auto_profile_facts("Как меня зовут?"), [])
        self.assertEqual(auto_profile_facts("Меня зовут "), [])
        long_text = "Меня зовут " + " ".join(["оченьдлинное"] * 20)
        facts = auto_profile_facts(long_text)
        self.assertEqual(len(facts), 1)
        self.assertIn("Пользователь: имя", facts[0])
        self.assertLessEqual(len(facts[0]), len("Пользователь: имя ") + 60)

    def test_format_context_empty_and_disabled(self):
        self.assertEqual(format_context([], [], [], 6), "")
        fact = {"content": "Любит чай"}
        self.assertEqual(format_context([fact], [], [], 0), "")
        self.assertEqual(format_context([fact], [], [], -1), "")

    def test_format_context_builds_russian_block(self):
        facts = [{"content": "Любит чай"}, {"content": "Живёт в Москве"}]
        summaries = [{"content": "Говорили о погоде."}]
        matched = [{"role": "user", "content": "Москва — это где?"}]
        context = format_context(facts, summaries, matched, 6)
        self.assertIn(CONTEXT_HEADER, context)
        self.assertIn("- Любит чай", context)
        self.assertIn("- Живёт в Москве", context)
        self.assertIn("Краткое содержание прошлых разговоров: Говорили о погоде.", context)
        self.assertIn("Похожие фразы из прошлых разговоров:", context)
        self.assertIn("- Пользователь: Москва — это где?", context)

    def test_format_context_respects_limit(self):
        facts = [{"content": "Первый факт"}, {"content": "Второй факт"}]
        summaries = [{"content": "Старое резюме."}]
        context = format_context(facts, summaries, [], 1)
        self.assertIn("Первый факт", context)
        self.assertNotIn("Второй факт", context)
        self.assertNotIn("Старое резюме", context)
        context2 = format_context(facts, summaries, [], 2)
        self.assertIn("Первый факт", context2)
        self.assertIn("Второй факт", context2)
        self.assertNotIn("Старое резюме", context2)

    def test_format_context_trims_long_fact(self):
        context = format_context([{"content": "x" * 500}], [], [], 6)
        self.assertIn("x" * 200 + "…", context)
        self.assertNotIn("x" * 201, context)

    def test_extractive_summary_uses_recent_user_turns(self):
        entries = [
            {"role": "user", "content": "Привет"},
            {"role": "assistant", "content": "Здравствуйте"},
            {"role": "user", "content": "Расскажи про Москву"},
            {"role": "user", "content": "И про Питер тоже"},
        ]
        summary = extractive_summary(entries, max_sentences=2)
        self.assertIn("Расскажи про Москву", summary)
        self.assertIn("И про Питер тоже", summary)
        self.assertNotIn("Привет", summary)
        self.assertNotIn("Здравствуйте", summary)
        self.assertEqual(extractive_summary([]), "")
        self.assertEqual(
            extractive_summary([{"role": "assistant", "content": "ответ"}]), ""
        )


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")
        self.db = SqliteDatabase(self.db_path)
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_facts_add_duplicate_list_order_and_kinds(self):
        first = self.store.add_fact("u1", "Любит чай")
        self.assertGreater(first, 0)
        self.assertEqual(self.store.add_fact("u1", "Любит чай"), 0)
        self.assertGreater(
            self.store.add_fact("u1", "Любит чай", kind="profile"), 0
        )
        self.assertGreater(self.store.add_fact("u2", "Любит чай"), 0)
        self.assertGreater(self.store.add_fact("u1", "Живёт в Москве"), 0)

        facts = self.store.list_facts("u1")
        self.assertEqual(
            [fact["content"] for fact in facts],
            ["Живёт в Москве", "Любит чай", "Любит чай"],
        )
        self.assertEqual(
            set(facts[0]),
            {
                "id",
                "user_id",
                "kind",
                "content",
                "created_at",
                "updated_at",
                "importance",
                "expires_at",
                "last_used_at",
                "use_count",
                "source",
                "trust",
                "subject",
                "status",
                "superseded_by",
            },
        )
        self.assertEqual(facts[0]["trust"], "confirmed")
        self.assertEqual(facts[0]["status"], "active")
        self.assertEqual(facts[0]["importance"], 1.0)
        self.assertIsNone(facts[0]["expires_at"])
        self.assertEqual(facts[0]["last_used_at"], 0.0)
        self.assertEqual(facts[0]["use_count"], 0)
        self.assertEqual(facts[0]["source"], "")
        self.assertEqual(facts[0]["user_id"], "u1")
        self.assertEqual(len(self.store.list_facts("u1", limit=1)), 1)
        self.assertEqual(
            self.store.list_facts("u1", limit=1)[0]["content"],
            "Живёт в Москве",
        )
        self.assertEqual(len(self.store.list_facts("u2")), 1)
        self.assertEqual(self.store.list_facts("nobody"), [])

    def test_delete_facts_matching_and_wildcard_escaping(self):
        self.store.add_fact("u1", "Любит чай")
        self.store.add_fact("u1", "Любит кофе")
        self.store.add_fact("u1", "Живёт в Москве")
        self.store.add_fact("u2", "Любит чай")

        self.assertEqual(self.store.delete_facts_matching("u1", "Любит"), 2)
        self.assertEqual(
            [f["content"] for f in self.store.list_facts("u1")],
            ["Живёт в Москве"],
        )
        # Like wildcards are treated literally.
        self.assertEqual(self.store.delete_facts_matching("u1", "%"), 0)
        self.assertEqual(self.store.delete_facts_matching("u1", "_"), 0)
        self.assertEqual(self.store.delete_facts_matching("u1", "   "), 0)
        self.assertEqual(len(self.store.list_facts("u2")), 1)
        self.assertEqual(self.store.delete_facts_matching("u1", "Москв"), 1)

    def test_clear_facts(self):
        self.store.add_fact("u1", "Факт один")
        self.store.add_fact("u1", "Факт два")
        self.store.add_fact("u2", "Чужой факт")
        self.assertIsNone(self.store.clear_facts("u1"))
        self.assertEqual(self.store.list_facts("u1"), [])
        self.assertEqual(len(self.store.list_facts("u2")), 1)

    def test_transcript_recent_order_limit_and_count(self):
        for index in range(5):
            role = "user" if index % 2 == 0 else "assistant"
            self.store.add_transcript("u1", role, f"сообщение номер {index}")
        self.store.add_transcript("u2", "user", "чужое сообщение")

        self.assertEqual(self.store.count_transcript("u1"), 5)
        self.assertEqual(self.store.count_transcript("u2"), 1)
        self.assertEqual(self.store.count_transcript("nobody"), 0)
        recent = self.store.recent_transcript("u1", limit=3)
        self.assertEqual(
            [entry["content"] for entry in recent],
            ["сообщение номер 2", "сообщение номер 3", "сообщение номер 4"],
        )
        self.assertEqual(
            [entry["role"] for entry in recent],
            ["user", "assistant", "user"],
        )
        self.assertEqual(
            set(recent[0]), {"id", "user_id", "role", "content", "ts"}
        )
        self.assertEqual(self.store.recent_transcript("u1", limit=0), [])

    def test_search_transcript_fts_or_and_user_isolation(self):
        self.store.add_transcript("u1", "user", "Москва — это где?")
        self.store.add_transcript("u1", "assistant", "Москва — столица России")
        self.store.add_transcript("u1", "user", "Люблю Питер")
        self.store.add_transcript("u2", "user", "Москва чужого пользователя")

        results = self.store.search_transcript("u1", "Москва")
        self.assertEqual(
            [entry["content"] for entry in results],
            ["Москва — столица России", "Москва — это где?"],
        )
        self.assertTrue(all(entry["user_id"] == "u1" for entry in results))
        self.assertEqual(
            [entry["content"] for entry in self.store.search_transcript("u1", "Москва")],
            [entry["content"] for entry in results],
        )
        self.assertEqual(
            set(results[0]), {"id", "user_id", "role", "content", "ts"}
        )

        results_or = self.store.search_transcript("u1", "Москва Питер")
        self.assertEqual(
            [entry["content"] for entry in results_or],
            ["Люблю Питер", "Москва — столица России", "Москва — это где?"],
        )
        self.assertEqual(
            [entry["content"] for entry in self.store.search_transcript("u1", "Питер")],
            ["Люблю Питер"],
        )
        self.assertEqual(
            [entry["content"] for entry in self.store.search_transcript("u1", "Москва", limit=1)],
            ["Москва — столица России"],
        )
        self.assertEqual(
            [entry["content"] for entry in self.store.search_transcript("u2", "Москва")],
            ["Москва чужого пользователя"],
        )
        # Unsafe FTS syntax and empty queries never raise.
        self.assertEqual(len(self.store.search_transcript("u1", '"Москва*')), 2)
        self.assertEqual(self.store.search_transcript("u1", "   "), [])
        self.assertEqual(self.store.search_transcript("u1", "нет такого"), [])
        self.assertEqual(self.store.search_transcript("u1", "Москва", limit=0), [])

    def test_search_transcript_like_fallback(self):
        self.store.add_transcript("u1", "user", "Люблю Питер")
        self.store.add_transcript("u2", "user", "Питер чужой")
        self.store._fts_enabled = False
        results = self.store.search_transcript("u1", "Пите")
        self.assertEqual([entry["content"] for entry in results], ["Люблю Питер"])
        self.assertEqual(
            self.store.search_transcript("u1", "%"), []
        )

    def test_summaries_add_and_list(self):
        self.assertGreater(self.store.add_summary("u1", "Первый итог"), 0)
        self.assertGreater(self.store.add_summary("u1", "Второй итог"), 0)
        self.store.add_summary("u2", "Чужой итог")

        items = self.store.list_summaries("u1")
        self.assertEqual(
            [item["content"] for item in items], ["Второй итог", "Первый итог"]
        )
        self.assertEqual(
            set(items[0]),
            {
                "id",
                "user_id",
                "content",
                "created_at",
                "from_transcript_id",
                "to_transcript_id",
                "message_count",
            },
        )
        self.assertEqual(items[0]["from_transcript_id"], 0)
        self.assertEqual(items[0]["to_transcript_id"], 0)
        self.assertEqual(items[0]["message_count"], 0)
        self.assertEqual(
            [item["content"] for item in self.store.list_summaries("u1", limit=1)],
            ["Второй итог"],
        )
        self.assertEqual(self.store.list_summaries("nobody"), [])

    def test_clear_user(self):
        self.store.add_fact("u1", "Факт")
        self.store.add_transcript("u1", "user", "Москва")
        self.store.add_summary("u1", "Итог")
        self.store.add_fact("u2", "Чужой факт")
        self.store.add_transcript("u2", "user", "Чужая Москва")
        self.store.add_summary("u2", "Чужой итог")

        self.assertIsNone(self.store.clear_user("u1"))
        self.assertEqual(self.store.list_facts("u1"), [])
        self.assertEqual(self.store.count_transcript("u1"), 0)
        self.assertEqual(self.store.recent_transcript("u1"), [])
        self.assertEqual(self.store.list_summaries("u1"), [])
        self.assertEqual(self.store.search_transcript("u1", "Москва"), [])
        self.assertEqual(len(self.store.list_facts("u2")), 1)
        self.assertEqual(self.store.count_transcript("u2"), 1)
        self.assertEqual(len(self.store.list_summaries("u2")), 1)

    def test_in_memory_database(self):
        db = SqliteDatabase(":memory:")
        try:
            store = MemoryStore(db)
            self.assertGreater(store.add_fact("u", "Факт"), 0)
            self.assertEqual(store.list_facts("u")[0]["content"], "Факт")
        finally:
            db.close()

    def test_persistence_across_reopen(self):
        self.store.add_fact("u1", "Любит чай")
        self.store.add_transcript("u1", "user", "Привет, Москва")
        self.db.close()
        reopened = SqliteDatabase(self.db_path)
        self.db = reopened
        store2 = MemoryStore(reopened)
        self.assertEqual(store2.list_facts("u1")[0]["content"], "Любит чай")
        self.assertEqual(
            store2.search_transcript("u1", "Москва")[0]["content"],
            "Привет, Москва",
        )


class MemoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memory.sqlite3")
        self.db = SqliteDatabase(self.db_path)
        self.store = MemoryStore(self.db)
        self.settings = make_settings()
        self.service = MemoryService(self.settings, self.store)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_available_and_enabled_properties(self):
        self.assertTrue(self.service.available)
        self.assertTrue(self.service.enabled)
        disabled = MemoryService(
            make_settings(memory_enabled=False), self.store
        )
        self.assertFalse(disabled.available)
        self.assertFalse(disabled.enabled)

    def test_remember_and_forget(self):
        self.assertGreater(self.service.remember("u1", "  Любит чай  "), 0)
        self.assertEqual(self.service.remember("u1", "   "), 0)
        facts = self.store.list_facts("u1")
        self.assertEqual(facts[0]["content"], "Любит чай")
        self.assertEqual(facts[0]["kind"], "fact")
        self.assertEqual(self.service.remember("u1", "Любит чай"), 0)

        self.assertGreater(self.service.remember("u1", "Живёт в Москве"), 0)
        self.assertEqual(self.service.forget("u1", "чай"), 1)
        self.assertEqual(
            [fact["content"] for fact in self.store.list_facts("u1")],
            ["Живёт в Москве"],
        )
        self.assertEqual(self.service.forget("u1"), 1)
        self.assertEqual(self.store.list_facts("u1"), [])
        self.assertEqual(self.service.forget("u1"), 0)

        self.service.remember("u2", "Факт один")
        self.service.remember("u2", "Факт два")
        self.assertEqual(self.service.forget("u2", ""), 2)
        self.assertEqual(self.store.list_facts("u2"), [])

    def test_disabled_service_does_not_store_or_return_context(self):
        disabled = MemoryService(
            make_settings(memory_enabled=False), self.store
        )
        self.assertEqual(disabled.remember("u", "Факт"), 0)
        self.assertEqual(disabled.record_turn("u", "user", "Привет"), 0)
        disabled.record_exchange("u", "Меня зовут Иван", "Привет")
        self.assertEqual(self.store.list_facts("u"), [])
        self.assertEqual(self.store.count_transcript("u"), 0)
        self.assertEqual(disabled.context_text("u"), "")
        self.assertEqual(disabled.find_history("u", "Иван"), [])
        self.assertIsNone(disabled.summarize_if_needed("u"))

    def test_facts_text(self):
        self.assertEqual(self.service.facts_text("u1"), "")
        self.service.remember("u1", "Любит чай")
        self.service.remember("u1", "Живёт в Москве")
        text = self.service.facts_text("u1")
        self.assertEqual(len(text.splitlines()), 2)
        self.assertIn("Любит чай", text)
        self.assertIn("Живёт в Москве", text)
        self.assertEqual(self.service.facts_text("nobody"), "")

    def test_observe_user_text_auto_profile(self):
        added = self.service.observe_user_text(
            "u1", "Меня зовут Иван, я живу в Москве"
        )
        self.assertEqual(
            added,
            ["Пользователь: имя Иван", "Город пользователя: Москве"],
        )
        facts = self.store.list_facts("u1")
        self.assertTrue(all(fact["kind"] == "profile" for fact in facts))
        self.assertEqual(
            self.service.observe_user_text("u1", "Меня зовут Иван"), []
        )
        self.assertEqual(self.service.observe_user_text("u1", "Привет"), [])

        no_auto = MemoryService(
            make_settings(memory_auto_profile=False), self.store
        )
        self.assertEqual(no_auto.observe_user_text("u2", "Меня зовут Пётр"), [])
        self.assertEqual(self.store.list_facts("u2"), [])

    def test_record_turn_and_record_exchange(self):
        self.assertEqual(self.service.record_turn("u1", "user", "   "), 0)
        self.assertGreater(
            self.service.record_turn("u1", "user", "Привет"), 0
        )
        self.service.record_exchange(
            "u1",
            "Меня зовут Иван",
            "Здравствуй, Иван!",
            transport="telegram",
        )
        entries = self.store.recent_transcript("u1", limit=10)
        self.assertEqual(
            [(entry["role"], entry["content"]) for entry in entries],
            [
                ("user", "Привет"),
                ("user", "Меня зовут Иван"),
                ("assistant", "Здравствуй, Иван!"),
            ],
        )
        self.assertEqual(
            [fact["content"] for fact in self.store.list_facts("u1")],
            ["Пользователь: имя Иван"],
        )
        row = self.db.query_one(
            "SELECT transport FROM transcript WHERE content = ?",
            ("Меня зовут Иван",),
        )
        self.assertEqual(row["transport"], "telegram")

    def test_context_text_includes_facts_summaries_and_matches(self):
        self.service.remember("u1", "Любит чай")
        self.store.add_summary("u1", "Ранее говорили о погоде.")
        context = self.service.context_text("u1")
        self.assertIn("Долгосрочная память", context)
        self.assertIn("Любит чай", context)
        self.assertIn(
            "Краткое содержание прошлых разговоров: Ранее говорили о погоде.",
            context,
        )
        self.assertNotIn("Похожие фразы", context)
        self.assertEqual(self.service.context_text("other"), "")

        self.store.add_transcript("u1", "user", "Где находится Москва?")
        context2 = self.service.context_text("u1", query="Москва")
        self.assertIn("Похожие фразы из прошлых разговоров:", context2)
        self.assertIn("Где находится Москва?", context2)

        limited = MemoryService(
            make_settings(memory_context_limit=1), self.store
        ).context_text("u1")
        self.assertIn("Любит чай", limited)
        self.assertNotIn("Ранее говорили", limited)

    def test_context_text_is_isolated_per_user(self):
        self.service.remember("u1", "Секрет первого")
        self.service.remember("u2", "Секрет второго")
        ctx1 = self.service.context_text("u1")
        self.assertIn("Секрет первого", ctx1)
        self.assertNotIn("Секрет второго", ctx1)

    def test_find_history(self):
        self.store.add_transcript("u1", "user", "Москва — это город?")
        self.store.add_transcript("u1", "assistant", "Москва — столица")
        self.store.add_transcript("u1", "user", "Другое сообщение")
        found = self.service.find_history("u1", "Москва")
        self.assertEqual(
            [entry["content"] for entry in found],
            ["Москва — столица", "Москва — это город?"],
        )
        self.assertTrue(all(entry["user_id"] == "u1" for entry in found))
        self.assertEqual(self.service.find_history("u1", "  "), [])
        limited = MemoryService(
            make_settings(memory_history_limit=1), self.store
        )
        self.assertEqual(len(limited.find_history("u1", "Москва")), 1)

    def test_summarize_if_needed_with_fake_summarizer(self):
        calls = []

        def fake_summarizer(messages):
            calls.append(messages)
            return "Краткое резюме разговора."

        service = MemoryService(
            make_settings(memory_summary_every=4),
            self.store,
            summarizer=fake_summarizer,
        )
        self.assertIsNone(service.summarize_if_needed("u1"))
        for index in range(4):
            role = "user" if index % 2 == 0 else "assistant"
            self.store.add_transcript("u1", role, f"реплика {index}")

        text = service.summarize_if_needed("u1")
        self.assertEqual(text, "Краткое резюме разговора.")
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(calls[0]), 4)
        self.assertEqual(
            calls[0][0], {"role": "user", "content": "реплика 0"}
        )
        self.assertEqual(
            [item["content"] for item in self.store.list_summaries("u1")],
            ["Краткое резюме разговора."],
        )

        # Same transcript count: do not summarize again.
        self.assertIsNone(service.summarize_if_needed("u1"))
        self.assertEqual(len(calls), 1)

        for index in range(4, 8):
            role = "assistant" if index % 2 == 0 else "user"
            self.store.add_transcript("u1", role, f"реплика {index}")
        self.assertEqual(
            service.summarize_if_needed("u1"), "Краткое резюме разговора."
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.store.list_summaries("u1")), 2)

    def test_summarize_if_needed_extractive_fallback(self):
        service = MemoryService(
            make_settings(memory_summary_every=2), self.store
        )
        self.store.add_transcript("u1", "user", "Расскажи про Москву")
        self.store.add_transcript(
            "u1", "assistant", "Москва — столица России"
        )
        text = service.summarize_if_needed("u1")
        self.assertIsNotNone(text)
        self.assertIn("Расскажи про Москву", text)
        self.assertNotIn("столица России", text)
        summaries = self.store.list_summaries("u1")
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]["content"], text)

    def test_summarize_if_needed_handles_summarizer_exception(self):
        def broken_summarizer(messages):
            raise RuntimeError("model unavailable")

        service = MemoryService(
            make_settings(memory_summary_every=2),
            self.store,
            summarizer=broken_summarizer,
        )
        self.store.add_transcript("u1", "user", "Привет, расскажи анекдот")
        self.store.add_transcript("u1", "assistant", "Конечно")
        with patch("matrix_alice.services.memory.service.log") as mocked_log:
            text = service.summarize_if_needed("u1")
        self.assertIsNotNone(text)
        self.assertIn("расскажи анекдот", text)
        self.assertTrue(mocked_log.called)
        self.assertEqual(len(self.store.list_summaries("u1")), 1)

    def test_summarize_if_needed_disabled_paths(self):
        self.store.add_transcript("u1", "user", "Привет")
        no_summary = MemoryService(
            make_settings(
                memory_summary_enabled=False, memory_summary_every=1
            ),
            self.store,
        )
        self.assertIsNone(no_summary.summarize_if_needed("u1"))
        zero_every = MemoryService(
            make_settings(memory_summary_every=0), self.store
        )
        self.assertIsNone(zero_every.summarize_if_needed("u1"))
        every_one = MemoryService(
            make_settings(memory_summary_every=1), self.store
        )
        self.assertIsNone(every_one.summarize_if_needed("nobody"))


if __name__ == "__main__":
    unittest.main()
