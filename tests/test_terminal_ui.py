"""How the terminal shows answers: safe text, aligned tables, readable views."""

import io
import os
import unittest
from unittest.mock import patch

from matrix_alice import terminal_ui, terminal_views
from matrix_alice.terminal_ui import Style, clean, line, problem, width


class Terminal(io.StringIO):
    """A stream that says it is a UTF-8 terminal."""

    encoding = "utf-8"

    def isatty(self):
        return True


def piped() -> Style:
    return Style(io.StringIO())


def narrow(columns: int):
    return patch.object(terminal_ui.shutil, "get_terminal_size",
                        return_value=os.terminal_size((columns, 24)))


class CleanTextTests(unittest.TestCase):
    def test_escape_sequences_and_controls_are_removed(self):
        dirty = "a\x1b[31mred\x1b[0m \x1b]0;title\x07b\x00c\u202ed"
        self.assertEqual(clean(dirty), "ared bcd")

    def test_newlines_stay_unless_one_line_is_asked_for(self):
        self.assertEqual(clean("one\ntwo"), "one\ntwo")
        self.assertNotIn("\n", line("one\ntwo"))
        self.assertEqual(clean(None), "")

    def test_wide_characters_take_two_columns(self):
        self.assertEqual(width("漢字"), 4)
        self.assertEqual(width("\x1b[1mab\x1b[0m"), 2)


class StyleTests(unittest.TestCase):
    def test_no_colour_when_piped_or_when_no_color_is_set(self):
        self.assertEqual(piped().paint("x", "red"), "x")
        with patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertEqual(Style(Terminal()).paint("x", "red"), "x")

    def test_narrow_terminal_folds_the_last_column_without_losing_words(self):
        text = "this hint is much too long to fit on one line of a narrow window"
        with narrow(40), patch.dict(os.environ, {"NO_COLOR": "1"}):
            rows = Style(Terminal()).table([("name", text)])
        lines = "\n".join(rows).split("\n")
        self.assertGreater(len(lines), 1)
        self.assertTrue(all(width(item) <= 40 for item in lines), lines)
        self.assertEqual(" ".join(" ".join(lines).split()), f"name {text}")

    def test_piped_output_is_never_folded(self):
        text = "word " * 60
        self.assertEqual(len(piped().table([("name", text.strip())])), 1)
        self.assertNotIn("\n", piped().table([("name", text.strip())])[0])

    def test_problem_prints_the_message_and_the_next_step(self):
        stream = io.StringIO()
        problem("it broke\x1b[2J", "matrix doctor", stream=stream)
        self.assertEqual(stream.getvalue(), "error: it broke\n  try: matrix doctor\n")


class ViewTests(unittest.TestCase):
    def text(self, verb, result, payload=None):
        return "\n".join(terminal_views.render(verb, payload or {}, result, piped()))

    def test_unknown_answers_are_listed_as_fields_not_as_json(self):
        shown = self.text("some.verb", {
            "ok": True, "name": "box", "limits": {"day": 3},
            "items": [{"id": 1, "title": "first"}],
        })
        for part in ("box", "first"):
            self.assertIn(part, shown)
        self.assertNotIn("{", shown)
        self.assertNotIn('"', shown)

    def test_a_short_confirmation_names_the_new_id(self):
        self.assertIn("Added (#7)", self.text("task.add", {"ok": True, "say": "added", "id": 7}))
        self.assertIn("Done", self.text("some.verb", {"ok": True}))

    def test_empty_device_list_says_how_to_add_one(self):
        self.assertIn("matrix node pair", self.text("nodes.list", {"ok": True, "nodes": []}))

    def test_an_approval_shows_the_whole_instruction_and_the_warning(self):
        result = {"ok": True, "goals": {"items": [], "questions": [], "approvals": [
            {"id": 4, "goal": "Tidy up", "title": "Clean the cache",
             "what": "Delete /var/cache/app and restart the service", "destructive": True},
        ]}}
        for screen in ("plan", "work"):
            shown = self.text("screen", result, {"name": screen})
            self.assertIn("Delete /var/cache/app and restart the service", shown)
            self.assertIn("DESTRUCTIVE", shown)
            self.assertIn("Tidy up", shown)
        result["goals"]["approvals"][0]["destructive"] = False
        self.assertNotIn("DESTRUCTIVE", self.text("screen", result, {"name": "plan"}))

    def test_a_waiting_device_shows_what_approval_would_grant(self):
        shown = self.text("nodes.list", {"ok": True, "nodes": [
            {"name": "laptop", "status": "pending", "online": True, "platform": "linux",
             "offered": ["system.info", "shell.run"], "allowed": []},
        ]})
        self.assertIn("shell.run", shown)

    def test_refusal_codes_become_a_message_and_a_hint(self):
        message, hint = terminal_views.refusal({"error": "gone"})
        self.assertNotEqual(message, "gone")
        self.assertTrue(hint)
        self.assertEqual(terminal_views.refusal({"error": "no room"}), ("no room", ""))
        self.assertTrue(terminal_views.refusal({})[1])

    def test_doctor_groups_what_to_fix_first_and_counts_it(self):
        shown = "\n".join(terminal_views.doctor([
            ("ok", "storage", "fine"),
            ("off", "telegram", "not set up"),
            ("missing", "model key", "matrix providers key NAME"),
        ], piped()))
        self.assertLess(shown.index("To fix"), shown.index("Ready"))
        self.assertLess(shown.index("Ready"), shown.index("Off (optional)"))
        self.assertIn("1 to fix · 1 ready · 1 off", shown)


if __name__ == "__main__":
    unittest.main()
