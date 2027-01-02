"""The command line of automatic updates."""

import contextlib
import io
import json
import os
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from matrix_alice.cli import build_parser
from matrix_alice.integrations.system import schedule
from matrix_alice.update_commands import parse, run


class CommandTests(unittest.TestCase):
    def test_words_say_where_and_what(self):
        self.assertEqual(parse([]), ("here", None))
        self.assertEqual(parse(["main"]), ("main", None))
        self.assertEqual(parse(["auto"]), ("here", "status"))
        self.assertEqual(parse(["remote", "auto", "on"]), ("remote", "on"))
        self.assertEqual(parse(["auto", "disable"]), ("here", "off"))
        for words in (["mian"], ["auto", "maybe"], ["main", "auto", "on", "now"]):
            with self.assertRaisesRegex(ValueError, "auto on"):
                parse(words)

    def test_main_auto_is_sent_to_the_main_server(self):
        args = build_parser().parse_args(["update", "main", "auto", "on"])
        with patch("matrix_alice.update_commands._main_server", return_value="owner@main"), \
                patch("matrix_alice.node.control.run_script", return_value=0) as send:
            self.assertEqual(run(args), 0)
        destination, script, arguments, _env = send.call_args.args
        self.assertEqual((destination, arguments), ("owner@main", ["on"]))
        self.assertIn("update auto", script)

    def test_status_says_how_to_turn_it_on(self):
        with TemporaryDirectory() as home:
            output = io.StringIO()
            with patch.dict(os.environ, {"MATRIX_AUTO_HOME": home}), \
                    patch.object(schedule, "installed", return_value=None), \
                    patch("matrix_alice.installation.server_here", return_value=False), \
                    patch("matrix_alice.installation.compose_checkout", return_value=False), \
                    contextlib.redirect_stdout(output):
                args = build_parser().parse_args(["update", "auto", "--json"])
                self.assertEqual(run(args), 0)
        self.assertEqual(json.loads(output.getvalue())["enabled"], False)


if __name__ == "__main__":
    unittest.main()
