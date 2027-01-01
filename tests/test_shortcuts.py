"""Short forms expand to the full command, and common mistakes get a plain answer."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from matrix_alice import cli, shortcuts
from matrix_alice.node.agent import Agent


def full(*words):
    return shortcuts.expand(list(words), cli._commands(cli.build_parser()))


def run(*words):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(words))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class ShortcutTests(unittest.TestCase):
    def test_words_need_no_quotes_or_field_names(self):
        self.assertEqual(full("task", "add", "Buy", "milk"),
                         ["control", "task", "add", "text=Buy milk"])
        self.assertEqual(full("task", "done", "3"), ["control", "task", "done", "id=3"])
        self.assertEqual(full("control", "task", "add", "Buy", "milk", "--json"),
                         ["control", "task", "add", "text=Buy milk", "--json"])
        self.assertEqual(full("note", "edit", "3", "new", "words"),
                         ["control", "note", "edit", "id=3", "text=new words"])
        self.assertEqual(full("control", "nodes", "allow", "laptop", "shell"),
                         ["control", "nodes", "allow", "name=laptop", "capability=shell"])
        self.assertEqual(full("weather", "city", "New", "York"),
                         ["control", "weather", "city", "text=New York"])
        self.assertEqual(full("remind", "завтра", "в", "9", "позвонить"),
                         ["control", "reminder", "add", "text=завтра в 9 позвонить"])

    def test_the_full_form_is_left_alone(self):
        for words in (
            ["control", "task", "add", "text=Buy milk"],
            ["control", "goal", "add", "text=A", "priority=1"],
            ["control", "run", "prepare", "--input-json", "{}"],
            ["goals", "add", "Learn", "Spanish"],
        ):
            self.assertEqual(full(*words), words)

    def test_a_word_alone_shows_the_list(self):
        self.assertEqual(full("tasks"), ["command", "tasks"])
        self.assertEqual(full("task", "--json"), ["command", "--json", "tasks"])
        self.assertEqual(full("today"), ["screen", "today"])
        self.assertEqual(full("start"), ["runtime", "start"])

    def test_help_and_global_options_work_wherever_they_are_typed(self):
        self.assertEqual(full("help", "update"), ["update", "--help"])
        self.assertEqual(full("task", "--help"), ["control", "task", "--help"])
        self.assertEqual(full("doctor", "--local"), ["--local", "doctor"])
        self.assertEqual(full("help"), ["help"])

    def test_commands_have_a_default_action(self):
        parser = cli.build_parser()
        self.assertEqual(parser.parse_args(["node"]).node_action, "status")
        self.assertEqual(parser.parse_args(["runtime"]).runtime_action, "status")
        self.assertEqual(parser.parse_args(["runtime", "stop"]).runtime_action, "stop")
        self.assertEqual(parser.parse_args(["config"]).config_action, "list")
        self.assertEqual(parser.parse_args(["yandex"]).yandex_action, "devices")
        self.assertEqual(parser.parse_args(["screen"]).name, "today")

    def test_chat_joins_the_words(self):
        with patch("matrix_alice.terminal_commands._call", return_value=0) as call:
            self.assertEqual(run("chat", "what", "is", "on")[0], 0)
        self.assertEqual(call.call_args.args[1:], ("chat", {"text": "what is on"}))


class FriendlyFailureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        environment = patch.dict(os.environ, {
            "MATRIX_NODE_DIR": directory.name, "MATRIX_CLI_LOCAL": "", "MATRIX_DEBUG": "",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_installations_settings_are_found_without_env_file(self):
        env = self.directory / ".env"
        env.write_text("MATRIX_CLI_TOKEN=from-file\n", encoding="utf-8")
        seen = {}

        def request(_port, token, *_):
            seen["token"] = token
            return 200, {"text": "ok", "files": []}

        os.environ.pop("MATRIX_CLI_TOKEN", None)
        with patch.dict(os.environ, {"MATRIX_ENV_FILE": str(env)}), \
                patch("matrix_alice.config_commands.read",
                      return_value={"MATRIX_CLI_TOKEN": "from-file"}), \
                patch("matrix_alice.terminal_commands.request", side_effect=request):
            self.assertEqual(run("tasks")[0], 0)
            self.assertEqual(seen["token"], "from-file")
            self.assertNotIn("MATRIX_CLI_TOKEN", os.environ)

    def test_an_unexpected_failure_is_one_line(self):
        with patch("matrix_alice.cli._dispatch", side_effect=RuntimeError("boom")):
            code, _, err = run("doctor")
        self.assertEqual(code, 1)
        self.assertIn("error: boom", err)
        self.assertNotIn("Traceback", err)

    def test_ctrl_c_is_quiet(self):
        with patch("matrix_alice.cli._dispatch", side_effect=KeyboardInterrupt):
            self.assertEqual(run("doctor")[0], 130)

    def test_a_negative_window_is_refused(self):
        code, _, err = run("stats", "0")
        self.assertEqual(code, 2)
        self.assertIn("at least one day", err)

    def test_a_node_keeps_update_and_help_on_this_computer(self):
        (self.directory / "config.json").write_text(
            json.dumps({"server": "https://matrix.example.test"}), encoding="utf-8",
        )
        Agent().set_main_ssh("owner@main")
        with patch("matrix_alice.node.control.forward", return_value=7) as forward, \
                patch("matrix_alice.update_commands._local", return_value=0) as local:
            self.assertEqual(run("update")[0], 0)
            self.assertEqual(run("goals", "--help")[0], 0)
            forward.assert_not_called()
            local.assert_called_once()
            self.assertEqual(run("task", "add", "Buy", "milk")[0], 7)
        self.assertEqual(forward.call_args.args[1], ["control", "task", "add", "text=Buy milk"])


if __name__ == "__main__":
    unittest.main()
