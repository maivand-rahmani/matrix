import unittest
from unittest import mock

from matrix_alice.config import load_settings
from matrix_alice.core.dialogue.commands import (
    ACTIVATION_PREFIXES,
    normalize_command,
    strip_activation,
)


class CommandTests(unittest.TestCase):
    def test_normalize_command(self):
        self.assertEqual(normalize_command("  Привет, Ёжик!  "), "привет ежик")
        self.assertEqual(
            normalize_command("Скажи «ответ» — пожалуйста."),
            "скажи ответ пожалуйста",
        )

    def test_strip_activation_preserves_command_case(self):
        self.assertEqual(
            strip_activation("Скажи ИИ агенту Проверь основной сервер"),
            "Проверь основной сервер",
        )
        self.assertEqual(
            strip_activation("попроси и агента что там с диском"),
            "что там с диском",
        )
        self.assertEqual(
            strip_activation("проверь сервер"), "проверь сервер"
        )

    def test_activation_prefixes_require_trailing_space(self):
        self.assertTrue(all(p.endswith(" ") for p in ACTIVATION_PREFIXES))


class SkillNameTests(unittest.TestCase):
    def test_your_own_skill_name_is_stripped(self):
        self.assertEqual(
            strip_activation("скажи матрикс проверь диск", "матрикс"), "проверь диск"
        )
        self.assertEqual(
            strip_activation("спроси мой сервер привет", "мой серверу, мой сервер"),
            "привет",
        )

    def test_the_answer_phrase_follows_the_name(self):
        with mock.patch.dict("os.environ", {"SKILL_NAME": "матрикс"}, clear=True):
            self.assertEqual(load_settings().answer_command, "скажи матрикс ответ")
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(load_settings().answer_command, "скажи ии агенту ответ")


if __name__ == "__main__":
    unittest.main()
