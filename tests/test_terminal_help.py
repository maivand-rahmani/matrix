"""Finding your way around: grouped help, typos, field help and clear failures."""

import argparse
import errno
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from matrix_alice import cli, terminal_commands, terminal_help
from matrix_alice.config import Settings
from matrix_alice.services.control.catalog import OPERATIONS


def top_level_commands(parser):
    action = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    return {item.dest for item in action._choices_actions}


def run(*words):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(list(words))
        except SystemExit as exit_:
            code = exit_.code
    return code, out.getvalue(), err.getvalue()


class CoverageTests(unittest.TestCase):
    def test_every_command_is_listed_in_a_group(self):
        grouped = [name for _, names in terminal_help.GROUPS for name in names]
        self.assertEqual(len(grouped), len(set(grouped)))
        self.assertEqual(top_level_commands(cli.build_parser()) - set(grouped), set())

    def test_every_control_operation_documents_its_fields(self):
        verbs = {f"{area}.{action}" for area, actions in OPERATIONS.items() for action in actions}
        self.assertEqual(verbs - set(terminal_help.FIELDS), set())
        self.assertEqual(set(terminal_help.FIELDS) - verbs, set())

    def test_every_management_command_has_its_forms(self):
        self.assertEqual(set(cli.MANAGEMENT) - set(terminal_help.AREAS), set())


class HelpTests(unittest.TestCase):
    def test_first_screen_groups_the_commands(self):
        code, out, _ = run("--help")
        self.assertEqual(code, 0)
        for title, _names in terminal_help.GROUPS:
            self.assertIn(title, out)
        self.assertIn("matrix <command> --help", out)

    def test_management_help_does_not_open_storage(self):
        with patch("matrix_alice.control_setup.open_console",
                   side_effect=AssertionError("opened storage")):
            code, out, _ = run("--local", "goals", "--help")
        self.assertEqual(code, 0)
        self.assertIn("matrix goals", out)

    def test_control_help_names_the_fields(self):
        code, out, _ = run("control", "task", "add", "--help")
        self.assertEqual(code, 0)
        self.assertIn("text=", out)

    def test_a_typo_suggests_the_closest_command(self):
        code, _, err = run("docter")
        self.assertEqual(code, 2)
        self.assertIn("did you mean doctor?", err)

    def test_a_missing_argument_shows_what_the_command_takes(self):
        code, _, err = run("publish")
        self.assertEqual(code, 2)
        self.assertIn("error: missing", err)
        self.assertIn("--subject", err)

    def test_bare_command_shows_help_on_a_terminal(self):
        with patch.object(cli, "_at_a_terminal", return_value=True):
            code, out, _ = run()
        self.assertEqual(code, 0)
        self.assertIn("Start here", out)


class ServeTests(unittest.TestCase):
    def serve(self, error):
        err = io.StringIO()
        with patch("matrix_alice.bootstrap.run_server", side_effect=error), redirect_stderr(err):
            code = terminal_commands.serve(Settings(host="127.0.0.1", port=8080))
        return code, err.getvalue()

    def test_a_busy_port_is_one_clear_error(self):
        code, err = self.serve(OSError(errno.EADDRINUSE, "Address already in use"))
        self.assertEqual(code, 1)
        self.assertIn("cannot listen on 127.0.0.1:8080", err)
        self.assertNotIn("Traceback", err)

    def test_other_failures_are_not_swallowed(self):
        with self.assertRaises(PermissionError):
            self.serve(PermissionError(errno.EACCES, "Permission denied"))


if __name__ == "__main__":
    unittest.main()
