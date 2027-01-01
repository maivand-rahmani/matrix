"""The one look of the terminal: colour, status marks, tables and safe text."""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
import unicodedata

_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "cyan": "36"}
_MARKS = {
    "ok": ("✓", "+", "green"),
    "bad": ("✗", "x", "red"),
    "warn": ("!", "!", "yellow"),
    "off": ("·", "-", "dim"),
    "on": ("●", "*", "green"),
}
# Escape sequences and other control characters. Names, subjects and results come
# from other people and programs; none of them may drive the terminal.
_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|.)?")
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def clean(value) -> str:
    """Untrusted text made safe to print; newlines and tabs stay."""
    return _CONTROLS.sub("", _ESCAPES.sub("", "" if value is None else str(value)))


def line(value) -> str:
    """Untrusted text on a single line."""
    return " ".join(clean(value).split())


def width(text: str) -> int:
    """Columns a piece of plain text takes on screen."""
    total = 0
    for char in _ESCAPES.sub("", text):
        if unicodedata.combining(char) or unicodedata.category(char) == "Cf":
            continue
        total += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return total


def _fold(text: str, columns: int) -> list[str]:
    """Break a line between words; a word longer than the line is split."""
    if width(text) <= columns:
        return [text]
    lines, current = [], ""
    for word in text.split(" "):
        joined = f"{current} {word}" if current else word
        if width(joined) <= columns:
            current = joined
            continue
        if current:
            lines.append(current)
        while width(word) > columns:
            head = word
            while len(head) > 1 and width(head) > columns:
                head = head[:-1]
            lines.append(head)
            word = word[len(head):]
        current = word
    return lines + [current] if current else lines


class Style:
    """How to write to one stream. Colour and fitting only apply to a terminal."""

    def __init__(self, stream=None):
        stream = stream or sys.stdout
        try:
            self.tty = bool(stream.isatty())
        except (AttributeError, ValueError):
            self.tty = False
        self.color = (
            self.tty and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb"
        )
        encoding = (getattr(stream, "encoding", None) or "utf-8").lower()
        self.unicode = "utf" in encoding
        # Piped output is never cut, so scripts and grep see whole values.
        self.columns = shutil.get_terminal_size((100, 24)).columns if self.tty else 0

    def paint(self, text: str, *styles: str) -> str:
        if not self.color or not styles or not text:
            return text
        codes = ";".join(_CODES[style] for style in styles)
        return f"\x1b[{codes}m{text}\x1b[0m"

    def bold(self, text: str) -> str:
        return self.paint(text, "bold")

    def dim(self, text: str) -> str:
        return self.paint(text, "dim")

    def mark(self, state: str) -> str:
        symbol, plain, color = _MARKS[state]
        return self.paint(symbol if self.unicode else plain, color)

    def heading(self, text: str, note: str = "") -> str:
        return self.bold(text) + (f"  {self.dim(note)}" if note else "")

    def table(self, rows, headers=(), indent: int = 2) -> list[str]:
        """One aligned entry per row. On a narrow terminal the last column folds.

        Cells are plain strings, or (text, style) pairs to colour one cell.
        Nothing is cut off: a folded row holds several lines.
        """
        split = [[c if isinstance(c, tuple) else (c, "") for c in row] for row in rows]
        cells = [[(line(text), style) for text, style in row] for row in split]
        if headers:
            cells.insert(0, [(head.upper(), "dim") for head in headers])
        if not cells:
            return []
        count = max(len(row) for row in cells)
        cells = [row + [("", "")] * (count - len(row)) for row in cells]
        sizes = [max(width(row[i][0]) for row in cells) for i in range(count)]
        if self.columns:
            spare = self.columns - indent - sum(sizes[:-1]) - 2 * (count - 1)
            sizes[-1] = min(sizes[-1], max(spare, 16))
        result = []
        below = indent + sum(sizes[:-1]) + 2 * (count - 1)
        for row in cells:
            *head, (last, style) = row
            folded = _fold(last, sizes[-1]) if self.columns else [last]
            parts = []
            for i, (text, cell_style) in enumerate([*head, (folded[0], style)]):
                padding = " " * (sizes[i] - width(text)) if i < count - 1 else ""
                parts.append(self._styled(text, cell_style) + padding)
            lines = [" " * indent + "  ".join(parts).rstrip()]
            lines += [" " * below + self._styled(more, style) for more in folded[1:]]
            result.append("\n".join(lines))
        return result

    def _styled(self, text: str, style: str) -> str:
        return self.paint(text, style) if style else text

    def wrap(self, text: str, indent: int = 2) -> list[str]:
        """A paragraph, folded to the terminal; piped output keeps its lines."""
        lines = []
        for paragraph in clean(text).splitlines() or [""]:
            if self.columns and width(paragraph) > self.columns - indent:
                lines.extend(textwrap.wrap(paragraph, max(self.columns - indent, 20)))
            else:
                lines.append(paragraph)
        return [(" " * indent + item).rstrip() for item in lines]


def problem(message: str, hint: str = "", stream=None) -> None:
    """One error and, when there is one, the next thing to do."""
    stream = stream or sys.stderr
    style = Style(stream)
    print(f"{style.paint('error:', 'red', 'bold')} {clean(message)}", file=stream)
    if hint:
        print(f"{style.dim('  try:')} {hint}", file=stream)
