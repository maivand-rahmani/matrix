import unittest

from matrix_alice.core.memory import (
    is_expired,
    lexical_overlap,
    recency_factor,
    score_entries,
    select_relevant,
    tokenize,
    usage_bonus,
)


class RetrievalTokenizationTests(unittest.TestCase):
    def test_tokenize_mixed_cyrillic_latin_lowercase_and_stopwords(self):
        tokens = tokenize("Привет, Ёжик! Hello the WORLD, и в на")
        self.assertEqual(tokens, ["привет", "ежик", "hello", "world"])

    def test_tokenize_handles_empty_and_non_string(self):
        self.assertEqual(tokenize(None), [])
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize("и в на the of"), [])

    def test_lexical_overlap_exact_prefix_and_empty(self):
        self.assertEqual(
            lexical_overlap("Москва столица", "Москва — столица России"),
            1.0,
        )
        # Simple Russian inflection prefix matching.
        self.assertGreater(
            lexical_overlap("Москва", "Я живу в Москве"), 0.0
        )
        self.assertGreater(lexical_overlap("Hello", "hello world"), 0.0)
        self.assertEqual(lexical_overlap("", "Москва"), 0.0)
        self.assertEqual(lexical_overlap("Москва", ""), 0.0)
        self.assertEqual(lexical_overlap("Питер", "Москва"), 0.0)
        self.assertEqual(
            lexical_overlap("Москва Питер", "Москва"), 0.5
        )


class RetrievalScoringTests(unittest.TestCase):
    NOW = 1_700_000_000.0

    def test_recency_decay(self):
        now = self.NOW
        fresh = recency_factor(now, now, half_life_days=30.0)
        old = recency_factor(now - 30 * 86400, now, half_life_days=30.0)
        older = recency_factor(now - 60 * 86400, now, half_life_days=30.0)
        self.assertAlmostEqual(fresh, 1.0)
        self.assertAlmostEqual(old, 0.5, places=6)
        self.assertAlmostEqual(older, 0.25, places=6)
        self.assertGreater(fresh, old)
        self.assertEqual(recency_factor(0, now), 0.0)

    def test_expiry_helpers(self):
        self.assertFalse(is_expired({"expires_at": None}, self.NOW))
        self.assertTrue(
            is_expired({"expires_at": "2023-01-01T00:00:00Z"}, self.NOW)
        )
        self.assertFalse(
            is_expired({"expires_at": "2030-01-01T00:00:00Z"}, self.NOW)
        )
        self.assertTrue(
            is_expired({"expires_at": self.NOW - 1}, self.NOW)
        )

    def test_usage_bonus_increases_with_count_and_recent_use(self):
        base = usage_bonus({"use_count": 0, "last_used_at": 0}, self.NOW)
        used = usage_bonus(
            {"use_count": 3, "last_used_at": self.NOW}, self.NOW
        )
        self.assertAlmostEqual(base, 0.0)
        self.assertGreater(used, 0.0)

    def test_score_entries_orders_by_lexical_recency_importance_and_usage(self):
        entries = [
            {
                "id": 1,
                "content": "Любит чай в Москве",
                "created_at": self.NOW - 1000,
            },
            {
                "id": 2,
                "content": "Живёт в Москве",
                "created_at": self.NOW - 1000,
            },
            {
                "id": 3,
                "content": "Любит кофе",
                "created_at": self.NOW - 50 * 86400,
                "importance": 3.0,
            },
            {
                "id": 4,
                "content": "Чай с молоком",
                "created_at": self.NOW - 10,
                "use_count": 5,
                "last_used_at": self.NOW,
                "importance": 2.0,
            },
        ]
        scored = score_entries("чай Москва", entries, now=self.NOW)
        ids = [entry["id"] for _score, entry in scored]
        # Entry 1 matches both query tokens and beats unrelated/weaker entries.
        self.assertEqual(ids[0], 1)
        # Entry 2 matches Москва and should beat unrelated entry 3.
        self.assertLess(ids.index(2), ids.index(3))
        # Deterministic across calls.
        again = score_entries("чай Москва", entries, now=self.NOW)
        self.assertEqual(ids, [entry["id"] for _score, entry in again])

    def test_recency_and_usage_break_ties(self):
        entries = [
            {
                "id": 1,
                "content": "Факт",
                "created_at": self.NOW - 40 * 86400,
            },
            {
                "id": 2,
                "content": "Факт",
                "created_at": self.NOW - 2 * 86400,
            },
            {
                "id": 3,
                "content": "Факт",
                "created_at": self.NOW - 2 * 86400,
                "use_count": 4,
                "last_used_at": self.NOW,
            },
        ]
        scored = score_entries("", entries, now=self.NOW)
        ids = [entry["id"] for _score, entry in scored]
        self.assertEqual(ids[0], 3)
        self.assertEqual(ids[1], 2)
        self.assertEqual(ids[2], 1)

    def test_importance_and_expiry_filtering(self):
        entries = [
            {
                "id": 1,
                "content": "Факт",
                "created_at": self.NOW,
                "importance": 5.0,
            },
            {
                "id": 2,
                "content": "Факт",
                "created_at": self.NOW,
                "importance": 1.0,
            },
            {
                "id": 3,
                "content": "Старый факт",
                "created_at": self.NOW,
                "importance": 9.0,
                "expires_at": "2023-01-01T00:00:00Z",
            },
        ]
        scored = score_entries("Факт", entries, now=self.NOW)
        ids = [entry["id"] for _score, entry in scored]
        self.assertNotIn(3, ids)
        self.assertEqual(ids[:2], [1, 2])
        with_expired = score_entries(
            "Факт", entries, now=self.NOW, include_expired=True
        )
        self.assertIn(3, [entry["id"] for _score, entry in with_expired])

    def test_select_relevant_limit_and_query_match(self):
        entries = [
            {"id": 1, "content": "Любит чай", "created_at": self.NOW},
            {"id": 2, "content": "Живёт в Москве", "created_at": self.NOW},
            {"id": 3, "content": "Любит кофе", "created_at": self.NOW},
        ]
        picked = select_relevant("Москва", entries, limit=2, now=self.NOW)
        self.assertEqual(len(picked), 2)
        self.assertEqual(picked[0]["id"], 2)
        strict = select_relevant(
            "Москва",
            entries,
            limit=3,
            now=self.NOW,
            require_query_match=True,
        )
        self.assertEqual([entry["id"] for entry in strict], [2])
        self.assertEqual(select_relevant("Москва", entries, limit=0), [])
        self.assertEqual(select_relevant("Москва", [], limit=2), [])

    def test_select_relevant_filters_expired_and_is_deterministic(self):
        entries = [
            {
                "id": 1,
                "content": "Чай",
                "created_at": self.NOW,
                "expires_at": "2023-01-01T00:00:00Z",
            },
            {"id": 2, "content": "Чай", "created_at": self.NOW},
            {"id": 1, "content": "Чай", "created_at": self.NOW},
        ]
        picked = select_relevant("Чай", entries, limit=2, now=self.NOW)
        self.assertEqual([entry["id"] for entry in picked], [2, 1])
        again = select_relevant("Чай", entries, limit=2, now=self.NOW)
        self.assertEqual(picked, again)


if __name__ == "__main__":
    unittest.main()
