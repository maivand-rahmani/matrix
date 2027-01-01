import unittest
from types import SimpleNamespace

from matrix_alice.core.dialogue.decisions import (
    ACK_OPTIONS,
    DEFAULT_ACKS,
    build_jev_state,
    decision_hint,
    pick_ack,
    should_answer_directly,
)


class DecisionTests(unittest.TestCase):
    def test_pick_ack_variants_and_fallback(self):
        self.assertEqual(
            pick_ack({"ack": "ack_server"}, now_ms=0),
            ACK_OPTIONS["ack_server"][0],
        )
        self.assertEqual(
            pick_ack({"ack": "ack_server"}, now_ms=1),
            ACK_OPTIONS["ack_server"][1],
        )
        self.assertEqual(
            pick_ack({}, now_ms=0),
            DEFAULT_ACKS[0] + " Отвечу голосом, когда закончу.",
        )
        self.assertEqual(pick_ack({"ack": "unknown"}, now_ms=0), DEFAULT_ACKS[0])

    def test_build_jev_state_with_and_without_context(self):
        st = SimpleNamespace(
            dialog_mode=True,
            busy=False,
            current_command="x" * 400,
            last_answer="ответ",
        )
        self.assertEqual(
            build_jev_state("привет", st, send_context=False),
            "Текущая реплика пользователя: привет",
        )
        state = build_jev_state("привет", st, send_context=True)
        self.assertIn("Режим: диалог.", state)
        self.assertIn("Агент занят: нет.", state)
        self.assertIn("Предыдущая задача: " + "x" * 300, state)
        self.assertIn("Последний ответ: ответ", state)
        self.assertTrue(state.endswith("Текущая реплика пользователя: привет"))

    def test_should_answer_directly(self):
        direct = {
            "execution": "direct",
            "route": "none",
            "intent": "task",
            "risky": 0.1,
            "telegram": 0.1,
        }
        self.assertTrue(should_answer_directly(direct))
        self.assertFalse(should_answer_directly({}))
        self.assertFalse(
            should_answer_directly({**direct, "execution": "agent"})
        )
        self.assertFalse(should_answer_directly({**direct, "route": "web"}))
        self.assertFalse(
            should_answer_directly({**direct, "intent": "control"})
        )
        self.assertFalse(should_answer_directly({**direct, "risky": 0.9}))
        self.assertTrue(
            should_answer_directly(
                {**direct, "risky": 0.9}, risky_threshold=0.95
            )
        )
        self.assertFalse(should_answer_directly({**direct, "telegram": 0.8}))

    def test_decision_hint(self):
        self.assertEqual(decision_hint({}), "")
        decision = {
            "route": "web",
            "session_action": "new",
            "telegram": 0.8,
        }
        hint = decision_hint(decision)
        self.assertIn("нужны свежие внешние данные", hint)
        self.assertIn("Это новая тема", hint)
        self.assertIn("подробный ответ лучше отправить в Telegram", hint)
        self.assertEqual(decision_hint({"route": "none"}), "Маршрутизация: серверы и интернет, скорее всего, не нужны; ответь из общих знаний.")


if __name__ == "__main__":
    unittest.main()
