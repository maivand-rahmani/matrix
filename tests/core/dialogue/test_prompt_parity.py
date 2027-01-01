import json
import unittest
from pathlib import Path

from matrix_alice.core.dialogue import answers, commands, decisions, prompts

FIXTURE = Path(__file__).parents[2] / "fixtures" / "prompt_snapshot.json"


class PromptParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_prompts_match_snapshot(self):
        self.assertEqual(prompts.RULES, self.snapshot["rules"])
        self.assertEqual(
            prompts.NEW_SESSION_PROMPT, self.snapshot["new_session_prompt"]
        )
        self.assertEqual(
            prompts.FOLLOWUP_PROMPT, self.snapshot["followup_prompt"]
        )
        self.assertEqual(
            prompts.DIRECT_SYSTEM_PROMPT,
            self.snapshot["direct_system_prompt"],
        )

    def test_prompts_do_not_mention_home_pc_or_home_server(self):
        text = "\n".join(
            (
                prompts.RULES,
                prompts.NEW_SESSION_PROMPT,
                prompts.FOLLOWUP_PROMPT,
                prompts.DIRECT_SYSTEM_PROMPT,
                answers.HELP_TEXT,
            )
        ).lower()
        for forbidden in (
            "компьютер",
            "пк пользователя",
            "домашн",
            "хом ",
            "home server",
            "home_server",
            "home_ssh",
            "сервер дома",
            "100.64.0.10",
            "wake-pc",
            "sleep-pc",
            "shutdown-pc",
            "restart-pc",
            "100.64.0.10",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)

    def test_prompts_describe_channels_and_two_servers(self):
        self.assertIn("Матрикс", prompts.RULES)
        self.assertIn("Яндекс Станция", prompts.RULES)
        self.assertIn("Telegram", prompts.RULES)
        self.assertIn("основной сервер", prompts.RULES.lower())
        self.assertIn("второй сервер", prompts.RULES.lower())
        self.assertIn(prompts.DEFAULT_SECOND_SSH, prompts.RULES)
        self.assertIn("OpenCode", prompts.RULES)
        self.assertIn("какие идут работы", prompts.RULES.lower())

    def test_help_and_acknowledgements_match_snapshot(self):
        self.assertEqual(answers.HELP_TEXT, self.snapshot["help_text"])
        self.assertEqual(decisions.ACK_OPTIONS, self.snapshot["ack_options"])
        self.assertEqual(decisions.DEFAULT_ACKS, self.snapshot["default_acks"])
        self.assertEqual(decisions.ROUTE_HINTS, self.snapshot["route_hints"])
        self.assertEqual(decisions.JEV_QUESTIONS, self.snapshot["jev_questions"])

    def test_control_sets_and_activation_prefixes_match_snapshot(self):
        for name, values in self.snapshot["control_sets"].items():
            with self.subTest(name=name):
                self.assertEqual(sorted(getattr(commands, name)), values)
        self.assertEqual(
            list(commands.ACTIVATION_PREFIXES),
            self.snapshot["activation_prefixes"],
        )

    def test_build_direct_messages_includes_history_and_time(self):
        messages = prompts.build_direct_messages(
            "вопрос",
            history=[
                {"role": "user", "content": "раньше"},
                {"role": "assistant", "content": "ответ"},
                {"role": "bad", "content": "skip"},
            ],
            now="2026-12-29 00:00 UTC",
        )
        self.assertEqual(
            messages,
            [
                {
                    "role": "system",
                    "content": prompts.DIRECT_SYSTEM_PROMPT
                    + "\nСейчас: 2026-12-29 00:00 UTC.",
                },
                {"role": "user", "content": "раньше"},
                {"role": "assistant", "content": "ответ"},
                {"role": "user", "content": "вопрос"},
            ],
        )

    def test_build_agent_prompt_matches_template_and_appends_hint(self):
        fresh = prompts.build_agent_prompt(
            "проверь сервер", fresh_session=True, hint="подсказка"
        )
        self.assertEqual(
            fresh,
            prompts.NEW_SESSION_PROMPT.format(command="проверь сервер")
            + "\nподсказка",
        )
        followup = prompts.build_agent_prompt(
            "а что дальше?", fresh_session=False
        )
        self.assertEqual(
            followup,
            prompts.FOLLOWUP_PROMPT.format(command="а что дальше?"),
        )


if __name__ == "__main__":
    unittest.main()
