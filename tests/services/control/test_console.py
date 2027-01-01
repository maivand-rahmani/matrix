"""The same actions from the command line and from Telegram."""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from matrix_alice.cli import main
from matrix_alice.config import load_settings
from matrix_alice.control_setup import open_console


class ConsoleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {
            "MATRIX_DB_PATH": str(root / "m.db"),
            "TELEGRAM_CHAT_ID": "77",
            "TELEGRAM_CHAT_ID_PATH": str(root / "none"),
            "OPENCODE_GO_API_KEY": "",
            "OPENCODE_GO_API_KEY_PATH": str(root / "none"),
            "OPENCODE_BASE_URL": "",
            "EXTENSIONS_DIR": str(root / "extensions"),
            "MATRIX_SECRETS_PATH": str(root / "secrets.json"),
            "WORKSPACE_DIR": str(root / "workspace"),
        })
        self.env.start()
        self.console, self.db = open_console(load_settings())

    def tearDown(self):
        self.db.close()
        self.env.stop()
        self.tmp.cleanup()

    def run_words(self, line):
        return self.console.run(line.split())

    def test_goals_belong_to_the_owner_and_are_seen_by_both(self):
        self.assertTrue(self.run_words("goals add Выучить аккордеон | по вечерам").ok)
        self.assertEqual(self.console.goals.get(1).user_id, "tg:77")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["goals"]), 0)
        self.assertIn("Выучить аккордеон", out.getvalue())
        self.assertIn("на паузе", self.run_words("goals pause 1").text)
        self.assertFalse(self.run_words("goals show 9").ok)

    def test_model_choice_and_autonomy_are_stored(self):
        self.assertTrue(self.run_words("models set memory ollama/llama3 low").ok)
        self.assertIn("ollama/llama3, low", self.run_words("models").text)
        self.assertFalse(self.run_words("models set memory nope/x").ok is None)
        self.run_words("autonomy stop")
        self.assertEqual(self.console.config.autonomy, "off")
        self.assertFalse(self.run_words("autonomy everything").ok)
        self.assertIn("2000000", self.run_words("limits").text)

    def test_a_key_is_never_taken_from_the_chat_nor_shown(self):
        reply = self.run_words("providers key openai sk-should-not-be-kept")
        self.assertFalse(reply.ok)
        self.assertNotIn("sk-should", reply.text)
        with mock.patch("getpass.getpass", return_value="sk-typed-on-the-server"):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["providers", "key", "openai"]), 0)
        self.assertNotIn("sk-typed", out.getvalue())
        self.assertIn("openai (paid, ключ есть)", self.run_words("providers").text)
        self.assertNotIn("sk-typed", self.run_words("providers").text + self.run_words("history").text)

    def test_every_area_answers(self):
        for line in ("help", "status", "nodes", "nodes pair", "ext", "memory", "events",
                     "events repos add me/project", "usage", "history", "executor", "goals list all"):
            reply = self.run_words(line)
            self.assertTrue(reply.ok, f"{line}: {reply.text}")
        for _label, data in [b for row in self.run_words("status").buttons for b in row]:
            self.assertLessEqual(len(data.encode()), 64)


if __name__ == "__main__":
    unittest.main()
