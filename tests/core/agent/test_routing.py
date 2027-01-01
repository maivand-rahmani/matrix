import unittest

from matrix_alice.core.agent.routing import should_speculate_direct


class RoutingTests(unittest.TestCase):
    def test_simple_questions_are_speculated(self):
        for text in (
            "Почему небо голубое?",
            "Расскажи анекдот",
            "Как дела?",
            "Сколько будет семнадцать умножить на двадцать три?",
        ):
            with self.subTest(text=text):
                self.assertTrue(should_speculate_direct(text))

    def test_action_or_infra_requests_are_not_speculated(self):
        for text in (
            "Проверь контейнеры на втором сервере",
            "Выключи люстру",
            "Какая погода в Москве?",
            "Пришли отчёт в Telegram",
            "Удали всё",
            "Покажи логи",
            "Что такое Docker?",
            "",
        ):
            with self.subTest(text=text):
                self.assertFalse(should_speculate_direct(text))


if __name__ == "__main__":
    unittest.main()
