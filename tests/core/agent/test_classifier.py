import unittest

from matrix_alice.core.agent.classifier import heuristic_decision
from matrix_alice.core.dialogue.decisions import should_answer_directly

REQUIRED_KEYS = {
    "session_action",
    "intent",
    "route",
    "execution",
    "tier",
    "ack",
    "telegram",
    "risky",
    "_heuristic",
    "ms",
}


class ClassifierTests(unittest.TestCase):
    def assert_decision(
        self, command, *, intent, route, execution, tier, ack
    ):
        decision = heuristic_decision(command)
        self.assertEqual(set(decision), REQUIRED_KEYS)
        self.assertEqual(decision["session_action"], "continue")
        self.assertIs(decision["intent"], intent)
        self.assertIs(decision["route"], route)
        self.assertIs(decision["execution"], execution)
        self.assertIs(decision["tier"], tier)
        self.assertIs(decision["ack"], ack)
        self.assertEqual(decision["telegram"], 0.0)
        self.assertEqual(decision["risky"], 0.0)
        self.assertIs(decision["_heuristic"], True)
        self.assertEqual(decision["ms"], 0)
        return decision

    def test_greetings_and_smalltalk(self):
        for command in [
            "Привет!",
            "Здравствуйте",
            "Добрый день",
            "Доброе утро",
            "Добрый вечер",
            "Как дела?",
            "Спасибо",
            "Пока",
            "Ок",
            "Хорошо",
            "Кто ты?",
            "Что ты умеешь?",
        ]:
            with self.subTest(command=command):
                decision = self.assert_decision(
                    command,
                    intent="smalltalk",
                    route="none",
                    execution="direct",
                    tier="quick",
                    ack="ack_chat",
                )
                self.assertTrue(should_answer_directly(decision))

    def test_default_server_requests(self):
        for command in [
            "проверь сервер",
            "какой аптайм у сервера",
            "посмотри контейнеры docker",
            "сколько места на диске",
            "покажи логи",
            "проверь ssh",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="main_server",
                    execution="agent",
                    tier="standard",
                    ack="ack_server",
                )

    def test_main_server_requests(self):
        for command in [
            "проверь основной сервер",
            "что с главным сервером",
            "покажи vps",
            "что происходит на этом сервере",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="main_server",
                    execution="agent",
                    tier="standard",
                    ack="ack_server",
                )

    def test_second_server_requests(self):
        for command in [
            "проверь второй сервер",
            "что с другим сервером",
            "проверь сервер в нидерландах",
            "посмотри старый vps",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="second_server",
                    execution="agent",
                    tier="standard",
                    ack="ack_server",
                )

    def test_server_deep_tier(self):
        for command in [
            "проверь сложную отладку на сервере",
            "проведи исследование архитектуры второго сервера",
        ]:
            with self.subTest(command=command):
                decision = heuristic_decision(command)
                self.assertEqual(decision["tier"], "deep")
                self.assertEqual(decision["execution"], "agent")
                self.assertEqual(decision["ack"], "ack_server")

    def test_web_fresh_requests(self):
        for command in [
            "Какая погода завтра?",
            "Посмотри свежие новости",
            "Какой курс доллара",
            "Какие цены на бензин",
            "Покажи пробки",
            "Что происходит в мире",
            "Найди в интернете расписание",
            "Погугли рецепт",
            "Поищи в интернете отзывы",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="web",
                    execution="agent",
                    tier="standard",
                    ack="ack_research",
                )

    def test_action_requests(self):
        for command in [
            "Сделай резервную копию файла",
            "Отправь отчёт в Telegram",
            "Напиши скрипт на Python",
            "Проверь, пожалуйста, почту",
            "Обнови конфиг",
            "Установи пакет",
            "Сконвертируй файл в pdf",
            "Удали старый архив",
            "Посчитай файл",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="none",
                    execution="agent",
                    tier="standard",
                    ack="ack_work",
                )

    def test_action_deep_tier(self):
        for command in [
            "Напиши сложный скрипт для обработки данных",
            "Сделай подробный анализ рынка",
            "Напиши многошаговый план миграции",
            "Разбери сложный проект",
        ]:
            with self.subTest(command=command):
                self.assert_decision(
                    command,
                    intent="task",
                    route="none",
                    execution="agent",
                    tier="deep",
                    ack="ack_work",
                )

    def test_general_questions_are_direct(self):
        for command in [
            "Почему небо голубое?",
            "Как работает интернет?",
            "Что такое фотосинтез",
            "Кто такой Пушкин",
            "Объясни, как работает нейросеть",
            "Расскажи о космосе",
            "Сколько будет 2+2?",
            "Чем отличается вирус от бактерии",
            "Какая столица Франции?",
        ]:
            with self.subTest(command=command):
                decision = self.assert_decision(
                    command,
                    intent="task",
                    route="none",
                    execution="direct",
                    tier="standard",
                    ack="ack_chat",
                )
                self.assertTrue(should_answer_directly(decision))

    def test_complex_questions_use_deep_tier(self):
        for command in [
            "Объясни, почему это сложно",
            "Почему это сложно?",
            "Докажи теорему Пифагора",
            "Выведи формулу площади круга",
        ]:
            with self.subTest(command=command):
                decision = self.assert_decision(
                    command,
                    intent="task",
                    route="none",
                    execution="direct",
                    tier="deep",
                    ack="ack_chat",
                )
                self.assertTrue(should_answer_directly(decision))

    def test_default_falls_back_to_agent(self):
        for command in [
            "Забронируй столик в ресторане",
            "Позвони маме",
        ]:
            with self.subTest(command=command):
                decision = self.assert_decision(
                    command,
                    intent="task",
                    route="none",
                    execution="agent",
                    tier="standard",
                    ack="ack_work",
                )
                self.assertFalse(should_answer_directly(decision))

    def test_greeting_does_not_swallow_a_task(self):
        self.assert_decision(
            "Привет, проверь логи",
            intent="task",
            route="main_server",
            execution="agent",
            tier="standard",
            ack="ack_server",
        )
        self.assert_decision(
            "Привет, сделай кофе",
            intent="task",
            route="none",
            execution="agent",
            tier="standard",
            ack="ack_work",
        )

    def test_empty_input_defaults_to_agent(self):
        self.assert_decision(
            "",
            intent="task",
            route="none",
            execution="agent",
            tier="standard",
            ack="ack_work",
        )


if __name__ == "__main__":
    unittest.main()
