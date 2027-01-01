"""The user's own folder: who the assistant is, who they are, and skills.

Everything personal lives here as plain Markdown, so the code stays the same
for every installation.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from ...observability import log

TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "workspace"
SOUL = "SOUL.md"
USER = "USER.md"
SERVERS = "SERVERS.md"
VOICE = "VOICE.md"  # how Alice should pronounce words
MAX_FILE_CHARS = 8000
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


class Workspace:
    def __init__(self, root: str):
        self.root = Path(root)

    def ensure(self) -> list[str]:
        """Copy missing template files; never overwrite the user's own."""
        created: list[str] = []
        try:
            for source in sorted(TEMPLATES.rglob("*.md")):
                target = self.root / source.relative_to(TEMPLATES)
                if target.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                created.append(str(source.relative_to(TEMPLATES)))
        except OSError as exc:
            log("workspace setup failed", repr(exc))
        return created

    def read(self, name: str) -> str:
        """Return a workspace file without its HTML comments (the hints)."""
        try:
            text = (self.root / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""
        return _COMMENT_RE.sub("", text).strip()[:MAX_FILE_CHARS]

    def skills(self) -> list[tuple[str, str]]:
        found = []
        for path in sorted((self.root / "skills").glob("*/SKILL.md")):
            text = self.read(os.path.join("skills", path.parent.name, "SKILL.md"))
            first = next((line for line in text.splitlines() if line.strip()), "")
            found.append((path.parent.name, first.lstrip("# ").strip()[:160]))
        return found

    def read_skill(self, name: str) -> str:
        if not _SKILL_NAME_RE.match(name or ""):
            return ""
        return self.read(os.path.join("skills", name, "SKILL.md"))

    def save_skill(self, name: str, content: str) -> None:
        if not _SKILL_NAME_RE.match(name or ""):
            raise ValueError("имя навыка: латиница, цифры, дефис")
        folder = self.root / "skills" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(
            content.strip()[:MAX_FILE_CHARS] + "\n", encoding="utf-8"
        )


def workspace_path(settings) -> str:
    configured = str(getattr(settings, "workspace_dir", "") or "").strip()
    if configured:
        return configured
    return os.path.join(os.path.dirname(settings.storage_path) or ".", "workspace")
