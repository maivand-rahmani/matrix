import unittest

from matrix_alice.core.text import (
    chunk_text,
    clean_for_tts,
    clip_for_dialog,
    extract_answer,
)
from matrix_alice.core.text.processing import shorten_for_voice


class TextTests(unittest.TestCase):
    def test_extract_answer_newest_first_and_stops_at_user(self):
        messages = [
            {"type": "assistant", "content": [{"type": "tool", "name": "shell"}]},
            {
                "type": "assistant",
                "content": [
                    {"type": "text", "text": "  Привет "},
                    {"type": "text", "text": "мир  "},
                ],
            },
            {"type": "user", "content": [{"type": "text", "text": "старый"}]},
            {"type": "assistant", "content": [{"type": "text", "text": "старый ответ"}]},
        ]
        self.assertEqual(extract_answer(messages), "Привет мир")

    def test_extract_answer_stops_at_current_user_prompt(self):
        messages = [
            {"type": "user", "content": [{"type": "text", "text": "новый вопрос"}]},
            {"type": "assistant", "content": [{"type": "text", "text": "старый ответ"}]},
        ]
        self.assertEqual(extract_answer(messages), "")

    def test_clean_for_tts(self):
        raw = "# Заголовок\n\n```python\nprint(1)\n```\n- пункт один\n> **цитата**"
        self.assertEqual(
            clean_for_tts(raw), "Заголовок print(1) пункт один цитата"
        )

    def test_clip_for_dialog(self):
        self.assertEqual(clip_for_dialog("короткий текст", 100), "короткий текст")
        self.assertEqual(clip_for_dialog("один два три", 7), "один…")
        self.assertEqual(clip_for_dialog("", 10), "")

    def test_chunk_text(self):
        self.assertEqual(chunk_text(""), [])
        self.assertEqual(chunk_text("привет   мир"), ["привет мир"])
        text = "Первое предложение. Второе предложение! Третье?"
        parts = chunk_text(text, limit=25)
        self.assertEqual(parts, ["Первое предложение.", "Второе предложение!", "Третье?"])
        self.assertTrue(all(len(p) <= 10 for p in chunk_text("a" * 25, limit=10)))
        long_word_parts = chunk_text("a" * 25, limit=10)
        self.assertEqual("".join(long_word_parts), "a" * 25)

    def test_shorten_for_voice_first_two_sentences_and_clip(self):
        self.assertEqual(shorten_for_voice(""), "")
        self.assertEqual(shorten_for_voice("   "), "")
        text = (
            "Первое предложение. Второе предложение! "
            "Третье предложение? Четвёртое."
        )
        self.assertEqual(
            shorten_for_voice(text),
            "Первое предложение. Второе предложение!",
        )
        structured = "Заголовок\n\nсписок   и пробелы. Второе."
        self.assertEqual(
            shorten_for_voice(structured), "Заголовок список и пробелы. Второе."
        )
        long_text = "Очень длинное первое предложение " * 5 + ". Второе."
        summary = shorten_for_voice(long_text, max_chars=30)
        self.assertLessEqual(len(summary), 31)
        self.assertTrue(summary.endswith("…"))
        self.assertTrue(summary.startswith("Очень длинное"))
        tight = shorten_for_voice("abcdefghij", max_chars=4)
        self.assertEqual(tight, "abcd…")
        self.assertEqual(shorten_for_voice("одно. два.", max_chars=0), "о…")


if __name__ == "__main__":
    unittest.main()
