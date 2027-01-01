"""Keys and tokens, in a file only the owner can read.

Values go in through the command line on the server and come out only to the
integration that needs them. Nothing here is ever shown, logged or exported.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from ...observability import log

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")

# Environment variables that are understood without being stored here.
ENV_NAMES = {
    "opencode-go": "OPENCODE_GO_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "github": "GITHUB_TOKEN",
}


def env_name(name: str) -> str:
    return ENV_NAMES.get(name, "MATRIX_SECRET_" + name.upper().replace("-", "_"))


class SecretStore:
    def __init__(self, path: str, *, fallbacks: dict | None = None, environ=os.environ):
        self.path = Path(path) if path else None
        self.fallbacks = dict(fallbacks or {})  # name -> value read elsewhere
        self.environ = environ
        self._lock = threading.Lock()

    def _load(self) -> dict:
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log("secrets file not read", type(exc).__name__)
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, name: str) -> str:
        if not name:
            return ""
        value = self._load().get(name) or self.environ.get(env_name(name), "")
        return str(value or self.fallbacks.get(name, "") or "").strip()

    def has(self, name: str) -> bool:
        return bool(self.get(name))

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)

    def set(self, name: str, value: str) -> None:
        if not _NAME_RE.match(name or ""):
            raise ValueError("имя секрета: латиница, цифры, дефис")
        if self.path is None:
            raise ValueError("secrets file is not configured")
        with self._lock:
            data = self._load()
            data[name] = str(value).strip()
            self._save(data)

    def delete(self, name: str) -> bool:
        with self._lock:
            data = self._load()
            if name not in data:
                return False
            del data[name]
            self._save(data)
            return True
