import time
import unittest
from types import SimpleNamespace

from matrix_alice.core.memory import CONTEXT_HEADER, auto_profile_facts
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
        memory_retrieval_enabled=True,
        memory_transcript_max_messages=1000,
        memory_transcript_max_age_days=180,
        memory_relevance_decay_days=30.0,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class MemoryServiceRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = MemoryStore(self.db)
        self.settings = make_settings()
        self.service = MemoryService(self.settings, self.store)

    def tearDown(self):
        self.db.close()

    def test_query_aware_context_ranks_relevant_fact_and_tracks_usage(self):
        old_id = self.store.add_fact("u1", "Живёт в Москве")
        self.store.add_fact("u1", "Любит чай")
        service = MemoryService(make_settings(memory_context_limit=1), self.store)
        context = service.context_text("u1", query="Москва")
        self.assertIn(CONTEXT_HEADER, context)
        self.assertIn("Живёт в Москве", context)
        self.assertNotIn("Любит чай", context)

        self.assertEqual(self.store.get_fact(old_id)["use_count"], 1)
        self.assertGreater(self.store.get_fact(old_id)["last_used_at"], 0.0)
        # Unselected facts are not marked as used.
        other = [
            fact
            for fact in self.store.list_facts("u1")
            if fact["content"] == "Любит чай"
        ][0]
        self.assertEqual(other["use_count"], 0)

    def test_context_includes_profile_dedupes_and_skips_expired_facts(self):
        self.store.add_fact(
            "u1", "Любит чай", kind="profile", importance=1.0
        )
        self.store.add_fact("u1", "Любит чай", kind="fact")
        self.store.add_fact(
            "u1",
            "Секрет с истёкшим сроком",
            expires_at="2000-01-01T00:00:00+00:00",
        )
        self.store.add_fact(
            "u1", "Пользователь: имя Иван", kind="profile", importance=1.5
        )
        context = self.service.context_text("u1", query="Иван")
        self.assertIn("Пользователь: имя Иван", context)
        self.assertEqual(context.count("Любит чай"), 1)
        self.assertNotIn("Секрет с истёкшим сроком", context)

    def test_context_char_budget_and_disabled_retrieval(self):
        self.store.add_fact("u1", "Короткий факт")
        self.store.add_fact("u1", "Длинный " * 80)
        settings = make_settings(memory_context_chars=120)
        context = MemoryService(settings, self.store).context_text("u1")
        self.assertLessEqual(len(context), 120)
        self.assertIn(CONTEXT_HEADER, context)
        self.assertIn("Короткий факт", context)

        disabled = MemoryService(
            make_settings(memory_retrieval_enabled=False), self.store
        )
        self.assertIn("Короткий факт", disabled.context_text("u1"))

    def test_context_disabled_paths_and_isolated_users(self):
        disabled = MemoryService(
            make_settings(memory_enabled=False), self.store
        )
        self.assertEqual(disabled.context_text("u1", "Москва"), "")
        self.assertEqual(disabled.search_facts("u1", "Москва"), [])
        self.service.remember("u1", "Секрет первого")
        self.service.remember("u2", "Секрет второго")
        self.assertNotIn("второго", self.service.context_text("u1"))
        self.assertEqual(
            self.service.context_text("u1", query="Секрет первого").count(
                "Секрет первого"
            ),
            1,
        )

    def test_remember_extended_fields_and_expired_fact_forget(self):
        self.assertGreater(
            self.service.remember(
                "u1",
                "Важный факт",
                importance=3.0,
                expires_at="2099-01-01T00:00:00+00:00",
                source="manual",
            ),
            0,
        )
        self.assertGreater(
            self.service.remember(
                "u1",
                "Протухший факт",
                expires_at="2000-01-01T00:00:00+00:00",
            ),
            0,
        )
        facts = self.store.list_facts("u1")
        self.assertEqual([fact["content"] for fact in facts], ["Важный факт"])
        self.assertEqual(facts[0]["importance"], 3.0)
        self.assertEqual(facts[0]["source"], "manual")
        self.assertEqual(len(self.service.search_facts("u1", "факт")), 1)
        # forget without query removes active and expired facts.
        self.assertEqual(self.service.forget("u1"), 2)
        self.assertEqual(
            self.store.list_facts("u1", include_expired=True), []
        )


class MemoryServiceConsolidationTests(unittest.TestCase):
    def setUp(self):
        self.db = SqliteDatabase(":memory:")
        self.store = MemoryStore(self.db)

    def tearDown(self):
        self.db.close()

    def test_incremental_summaries_do_not_overlap(self):
        calls = []

        def fake_summarizer(messages):
            calls.append(messages)
            return f"Итог {len(calls)}"

        service = MemoryService(
            make_settings(memory_summary_every=2),
            self.store,
            summarizer=fake_summarizer,
        )
        service.record_turn("u1", "user", "раз")
        service.record_turn("u1", "assistant", "два")
        service.record_turn("u1", "user", "три")
        self.assertEqual(service.summarize_if_needed("u1"), "Итог 1")
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            [message["content"] for message in calls[0]], ["раз", "два", "три"]
        )
        first = self.store.list_summaries("u1")[0]
        self.assertEqual(first["from_transcript_id"], 1)
        self.assertEqual(first["to_transcript_id"], 3)
        self.assertEqual(first["message_count"], 3)

        service.record_turn("u1", "user", "четыре")
        service.record_turn("u1", "assistant", "пять")
        self.assertEqual(service.summarize_if_needed("u1"), "Итог 2")
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            [message["content"] for message in calls[1]], ["четыре", "пять"]
        )
        summaries = self.store.list_summaries("u1")
        self.assertEqual(len(summaries), 2)
        second = summaries[0]
        self.assertEqual(second["from_transcript_id"], 4)
        self.assertEqual(second["to_transcript_id"], 5)
        self.assertEqual(second["message_count"], 2)

        # Only one new turn: below threshold, no overlapping summary.
        service.record_turn("u1", "user", "шесть")
        self.assertIsNone(service.summarize_if_needed("u1"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.store.list_summaries("u1")), 2)
        coverage = self.store.get_summary_coverage("u1")
        self.assertEqual(coverage["last_transcript_id"], 5)
        self.assertEqual(coverage["message_count"], 5)

    def test_transcript_retention_prune_stats_and_prune_dict(self):
        settings = make_settings(
            memory_transcript_max_messages=3,
            memory_transcript_max_age_days=0,
        )
        service = MemoryService(settings, self.store)
        for index in range(5):
            service.record_turn("u1", "user", f"реплика {index}")
        self.assertEqual(self.store.count_transcript("u1"), 3)
        self.assertEqual(
            [entry["content"] for entry in self.store.recent_transcript("u1")],
            ["реплика 2", "реплика 3", "реплика 4"],
        )

        # Expired facts and age-based transcript pruning via lifecycle hook.
        self.store.add_fact(
            "u1", "Истёкший факт", expires_at="2000-01-01T00:00:00+00:00"
        )
        self.store.add_fact("u1", "Живой факт")
        self.store.add_transcript("u1", "user", "старое сообщение")
        old_row = self.db.query_one(
            "SELECT id FROM transcript WHERE content = ?", ("старое сообщение",)
        )
        self.db.execute(
            "UPDATE transcript SET ts = ? WHERE id = ?",
            (time.time() - 10 * 86400.0, old_row["id"]),
        )
        prune_settings = make_settings(
            memory_transcript_max_messages=10,
            memory_transcript_max_age_days=1,
        )
        prune_service = MemoryService(prune_settings, self.store)
        result = prune_service.prune("u1", now=time.time())
        self.assertEqual(result["transcript_pruned"], 1)
        self.assertEqual(result["pruned"], 1)
        self.assertEqual(result["facts_expired"], 1)
        self.assertEqual(prune_service.run_maintenance("u1")["facts_expired"], 0)

        stats = service.stats("u1")
        self.assertEqual(stats["facts"], 1)
        self.assertEqual(stats["expired_facts"], 0)
        self.assertEqual(stats["transcript"], 3)
        self.assertTrue(stats["enabled"])
        self.assertEqual(stats["transcript_max_messages"], 3)

    def test_auto_profile_extended_patterns_are_conservative(self):
        facts = auto_profile_facts(
            "Я работаю программистом, учусь в МГУ, мне 25 лет"
        )
        self.assertIn("Работа пользователя: программистом", facts)
        self.assertIn("Учёба пользователя: МГУ", facts)
        self.assertIn("Возраст пользователя: 25 лет", facts)
        self.assertEqual(auto_profile_facts("Я работаю над проектом Альфа"), [
            "Проект пользователя: Альфа"
        ])
        self.assertEqual(auto_profile_facts("Мне нравится музыка"), [])


if __name__ == "__main__":
    unittest.main()
