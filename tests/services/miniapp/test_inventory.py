"""The Mini App inventory documents every command and the reduced menu."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from matrix_alice.core.telegram.commands import COMMAND_CATALOG, MENU_COMMANDS

INVENTORY = Path(__file__).resolve().parents[3] / "docs" / "miniapp-inventory.md"
_PARITY = {"Full", "Partial", "Chat only"}


def _table_rows() -> list[list[str]]:
    text = INVENTORY.read_text(encoding="utf-8")
    start = text.index("## Command parity matrix")
    end = text.index("## Mini App screens and legacy routes")
    rows = []
    for line in text[start:end].splitlines():
        match = re.match(r"^\|\s*`/([a-z0-9_]+)`\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|\s*([^|]+)\|$", line)
        if match:
            rows.append([part.strip() for part in match.groups()])
    return rows


class InventoryTests(unittest.TestCase):
    def test_every_catalog_command_has_exactly_one_matrix_row(self):
        rows = _table_rows()
        documented = [row[0] for row in rows]
        self.assertEqual(len(documented), len(set(documented)), "duplicate command rows")
        self.assertEqual(set(documented), {spec.name for spec in COMMAND_CATALOG})

        for name, category, feature, parity, fallback in rows:
            spec = next(spec for spec in COMMAND_CATALOG if spec.name == name)
            with self.subTest(command=name):
                self.assertEqual(category, spec.category)
                self.assertIn(parity, _PARITY)
                self.assertTrue(feature)
                self.assertTrue(fallback)
                if parity == "Chat only":
                    self.assertTrue(feature.startswith("—"), feature)
                else:
                    self.assertFalse(feature.startswith("—"), feature)

    def test_visible_menu_is_short_and_documented(self):
        names = [name for name, _ru, _en in MENU_COMMANDS]
        self.assertEqual(names, ["start", "help", "new", "cancel"])
        documented = {row[0]: row for row in _table_rows()}
        for name in names:
            self.assertIn(name, documented)
        # Every catalog command remains callable even when it leaves the menu.
        self.assertEqual(
            {spec.name for spec in COMMAND_CATALOG} - set(names),
            {spec.name for spec in COMMAND_CATALOG if spec.name not in names},
        )

    def test_legacy_screens_and_safety_rules_are_documented(self):
        text = INVENTORY.read_text(encoding="utf-8")
        for screen in ("today", "work", "agents", "system", "settings"):
            self.assertIn(f"`{screen}`", text)
        for legacy in ("plan", "weather", "speaker", "more", "server", "memory"):
            self.assertIn(f"`{legacy}`", text)
        for phrase in (
            "run.prepare",
            "run.confirm",
            "run.retry",
            "ext_changed",
            "/start",
            "/help",
            "/new",
            "/cancel",
        ):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
