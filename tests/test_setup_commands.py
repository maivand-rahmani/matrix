import os
import tempfile
import unittest

from matrix_alice.config import Settings
from matrix_alice.setup_commands import MISSING, OFF, OK, check_settings, init_project


def states(rows):
    return {part: state for state, part, _ in rows}


class SetupTests(unittest.TestCase):
    def test_init_creates_private_env_and_workspace_once(self):
        with tempfile.TemporaryDirectory() as root:
            created = init_project(root)
            env = os.path.join(root, ".env")
            self.assertIn(env, created)
            if os.name == "posix":
                self.assertEqual(os.stat(env).st_mode & 0o777, 0o600)
            self.assertTrue(os.path.exists(f"{root}/data/workspace/SERVERS.md"))
            with open(env, "w") as handle:
                handle.write("MINE=1\n")
            self.assertEqual(init_project(root), [])
            with open(env) as handle:
                self.assertEqual(handle.read(), "MINE=1\n")

    def test_doctor_names_what_is_missing_without_printing_secrets(self):
        with tempfile.TemporaryDirectory() as root:
            settings = Settings(
                opencode_go_api_key="sk-secret",
                telegram_bot_token="123:secret",
                storage_path=f"{root}/db.sqlite3",
                opencode_base_url="",
                yandex_x_token_path=f"{root}/none",
            )
            rows = check_settings(settings, probe=lambda url, headers: "")
        found = states(rows)
        self.assertEqual(found["OpenCode Go key"], OK)
        self.assertEqual(found["Telegram owner"], MISSING)
        self.assertEqual(found["Alice skill"], OFF)
        self.assertEqual(found["OpenCode server tasks"], OFF)
        self.assertNotIn("secret", str(rows))
