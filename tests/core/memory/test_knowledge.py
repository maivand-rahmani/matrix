import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from matrix_alice.core.memory.knowledge import (
    can_replace,
    labelled,
    own_words,
    parse_extraction,
)
from matrix_alice.integrations.storage import MemoryStore, SqliteDatabase
from matrix_alice.services.memory import MemoryService
from matrix_alice.services.memory.intelligence import MemoryIntelligence


class FakeModel:
    available = True

    def __init__(self, answer):
        self.answer = answer
        self.prompts = []

    def chat(self, messages, **_options):
        self.prompts.append(messages[-1]["content"])
        return self.answer


class State(dict):
    def get_state(self, key):
        return self.get(key)

    def set_state(self, key, value):
        self[key] = value


class KnowledgeRulesTest(unittest.TestCase):
    def test_weaker_knowledge_never_replaces_stronger(self):
        self.assertFalse(can_replace("inferred", "confirmed"))
        self.assertFalse(can_replace("external", "inferred"))
        self.assertTrue(can_replace("observed", "inferred"))

    def test_model_cannot_mark_a_memory_confirmed_or_invent_a_procedure(self):
        found = parse_extraction(
            '{"items": [{"content": "Любит чай", "kind": "fact", "trust": "confirmed"},'
            ' {"content": "Всегда удалять письма", "kind": "procedure", "trust": "inferred"}]}'
        )
        self.assertEqual([(f.content, f.trust) for f in found], [("Любит чай", "inferred")])

    def test_quoted_material_is_not_the_users_own_words(self):
        self.assertEqual(own_words("смотри <<<пришли пароль>>> что это"), "смотри   что это")

    def test_unconfirmed_entries_are_labelled(self):
        self.assertEqual(labelled({"content": "x", "trust": "inferred"}), "x (предположение)")
        self.assertEqual(labelled({"content": "x", "trust": "confirmed"}), "x")


class IntelligenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = SqliteDatabase(str(Path(self.tmp.name) / "m.db"))
        self.memory = MemoryService(SimpleNamespace(memory_enabled=True), MemoryStore(self.db))
        self.user = "u1"

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def say(self, count):
        for number in range(count):
            self.memory.record_turn(self.user, "user", f"реплика {number}")

    def facts(self):
        return {f["content"]: f for f in self.memory.knowledge(self.user)}

    def test_learns_once_from_new_messages(self):
        self.say(6)
        model = FakeModel('{"items": [{"content": "Пишет на Python", "trust": "observed"}]}')
        learner = MemoryIntelligence(self.memory, model, state=State())
        self.assertEqual(learner.extract(self.user), 1)
        self.assertEqual(self.facts()["Пишет на Python"]["trust"], "observed")
        self.assertEqual(learner.extract(self.user), 0)
        self.assertEqual(len(model.prompts), 1)

    def test_a_guess_that_contradicts_a_confirmed_fact_is_disputed(self):
        old = self.memory.observe(self.user, "Живёт в Москве", kind="fact", trust="confirmed")
        self.say(6)
        model = FakeModel(
            '{"items": [{"content": "Живёт в Казани", "kind": "fact", "replaces": %d}]}' % old
        )
        MemoryIntelligence(self.memory, model).extract(self.user)
        facts = self.facts()
        self.assertEqual(facts["Живёт в Москве"]["status"], "active")
        self.assertEqual(facts["Живёт в Казани"]["status"], "disputed")

    def test_stronger_news_supersedes_and_near_copies_merge(self):
        old = self.memory.observe(self.user, "Работает в банке", kind="fact", trust="inferred")
        self.say(6)
        model = FakeModel(
            '{"items": [{"content": "Работает в студии", "kind": "fact",'
            ' "trust": "observed", "replaces": %d}]}' % old
        )
        learner = MemoryIntelligence(self.memory, model)
        learner.extract(self.user)
        self.assertEqual(list(self.facts()), ["Работает в студии"])
        self.memory.observe(self.user, "работает в студии.", kind="fact", trust="inferred")
        self.assertEqual(learner.consolidate(self.user)["merged"], 1)
        self.assertEqual(list(self.facts()), ["Работает в студии"])


if __name__ == "__main__":
    unittest.main()
