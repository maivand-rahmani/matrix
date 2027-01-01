"""Explicit asset manifest for the Mini App's browser modules and styles.

Requests are resolved by exact manifest lookup only.  No request path is ever
joined to the static directory, so unknown, encoded, directory and traversal
paths all fail closed with the same result.
"""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from types import MappingProxyType

from ... import __version__

_STATIC = Path(__file__).with_name("static")
ASSET_PREFIX = "/app/assets/"

_JS = "text/javascript; charset=utf-8"
_CSS = "text/css; charset=utf-8"
_FONT = "font/woff2"

ASSET_MANIFEST = MappingProxyType({
    "app/create-app.js": _JS,
    "app/main.js": _JS,
    "app/session.js": _JS,
    "app/state.js": _JS,
    "app/styles.css": _CSS,
    "app/theme.js": _JS,
    "shared/api/client.js": _JS,
    "shared/fonts/bodoni-moda-italic-var.woff2": _FONT,
    "shared/fonts/bodoni-moda-var.woff2": _FONT,
    "shared/fonts/ibm-plex-mono-500.woff2": _FONT,
    "shared/fonts/ibm-plex-mono-600.woff2": _FONT,
    "shared/fonts/instrument-sans-italic-var.woff2": _FONT,
    "shared/fonts/instrument-sans-var.woff2": _FONT,
    "shared/i18n/index.js": _JS,
    "shared/i18n/messages.js": _JS,
    "shared/styles/base.css": _CSS,
    "shared/styles/management.css": _CSS,
    "shared/styles/hero.css": _CSS,
    "shared/styles/overlay.css": _CSS,
    "shared/styles/tokens.css": _CSS,
    "shared/telegram/bridge.js": _JS,
    "shared/ui/confirm.js": _JS,
    "shared/ui/dom.js": _JS,
    "shared/ui/icons.js": _JS,
    "shared/ui/kit.js": _JS,
    "shared/ui/picker.js": _JS,
    "shared/ui/sheet.js": _JS,
    "shared/ui/svg.js": _JS,
    "shared/ui/toast.js": _JS,
    "shared/ui/weather-art.js": _JS,
    "features/add-entry/index.js": _JS,
    "features/agent-run/agent-run.css": _CSS,
    "features/agent-run/composer.js": _JS,
    "features/agent-run/confirm.js": _JS,
    "features/agent-run/index.js": _JS,
    "features/agent-run/model.js": _JS,
    "features/agent-run/run-panel.js": _JS,
    "features/agent-run/status.js": _JS,
    "features/task-actions/index.js": _JS,
    "features/work-tabs/goals-tab.js": _JS,
    "features/work-tabs/index.js": _JS,
    "features/work-tabs/reminders-tab.js": _JS,
    "features/work-tabs/tasks-tab.js": _JS,
    "features/work-tabs/work-tab.js": _JS,
    "widgets/tab-bar/index.js": _JS,
    "pages/agents/index.js": _JS,
    "pages/memory/index.js": _JS,
    "pages/more/index.js": _JS,
    "pages/plan/index.js": _JS,
    "pages/server/index.js": _JS,
    "pages/server/server.css": _CSS,
    "pages/settings/index.js": _JS,
    "pages/speaker/index.js": _JS,
    "pages/speaker/speaker.css": _CSS,
    "pages/work/index.js": _JS,
    "pages/system/index.js": _JS,
    "pages/today/index.js": _JS,
    "pages/today/today.css": _CSS,
    "pages/weather/index.js": _JS,
    "pages/weather/weather.css": _CSS,
})


def _content_digest() -> str:
    digest = sha256()
    for name in sorted(ASSET_MANIFEST):
        digest.update(name.encode("utf-8"))
        digest.update((_STATIC / name).read_bytes())
    return digest.hexdigest()[:10]


# Versioned URLs are cached as immutable, so they must change with the content,
# not only with the release number.
ASSET_VERSION = f"v{__version__}-{_content_digest()}"
VERSIONED_ASSET_PREFIX = ASSET_PREFIX + ASSET_VERSION + "/"
_ASSET_PREFIXES = (VERSIONED_ASSET_PREFIX, ASSET_PREFIX)


def get_asset(request_path: str) -> tuple[bytes, str] | None:
    """Return ``(body, content_type)`` for an exact manifest path, or None."""
    if not isinstance(request_path, str):
        return None
    prefix = next(
        (item for item in _ASSET_PREFIXES if request_path.startswith(item)),
        None,
    )
    if prefix is None:
        return None
    name = request_path[len(prefix):]
    if not name or any(ch in name for ch in ("\\", "%", "\x00", "?", "#")):
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name):
        return None
    parts = name.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    content_type = ASSET_MANIFEST.get(name)
    if content_type is None:
        return None
    try:
        body = _STATIC.joinpath(*parts).read_bytes()
    except OSError:
        return None
    return body, content_type
