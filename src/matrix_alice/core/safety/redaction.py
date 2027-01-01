"""Pure secret redaction helpers for logs, errors and audit details.

All helpers are deterministic string transformations with no I/O.  Replacements
use ``[REDACTED]`` and every rule is idempotent: running :func:`redact_text`
twice produces the same result as running it once.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

REDACTED = "[REDACTED]"

# -- URL credentials --------------------------------------------------------

_URL_CREDS_RE = re.compile(
    r"(?i)(\b[a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)(@)"
)


def _replace_url_creds(match: re.Match) -> str:
    return match.group(1) + REDACTED + match.group(3)


# -- Headers: Authorization / Proxy-Authorization / Cookie ------------------

_AUTH_QUOTED_RE = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:proxy-)?authorization"
    r"[\"']?\s*[:=]\s*)(?P<q>[\"'])(?P<value>.*?)(?P=q)"
)
_AUTH_UNQUOTED_RE = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:proxy-)?authorization"
    r"\s*[:=]\s*)(?P<scheme>Basic|Bearer|Token)?\s*"
    r"(?P<value>[^\s,;}]+)"
)

_COOKIE_QUOTED_RE = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:set-)?cookie"
    r"[\"']?\s*[:=]\s*)(?P<q>[\"'])(?P<value>.*?)(?P=q)"
)
_COOKIE_UNQUOTED_RE = re.compile(
    r"(?i)(?P<prefix>(?<![A-Za-z0-9_-])(?:set-)?cookie"
    r"\s*[:=]\s*)(?P<value>[^\r\n]+)"
)


def _replace_quoted_header(match: re.Match) -> str:
    return f"{match.group('prefix')}{match.group('q')}{REDACTED}{match.group('q')}"


def _replace_unquoted_header(match: re.Match) -> str:
    return match.group("prefix") + REDACTED


def _replace_unquoted_auth(match: re.Match) -> str:
    scheme = match.group("scheme")
    prefix = match.group("prefix")
    if scheme:
        return f"{prefix}{scheme} {REDACTED}"
    return prefix + REDACTED


# -- Basic / Bearer auth tokens --------------------------------------------

_BASIC_RE = re.compile(
    r"(?i)\b(Basic)\s+([A-Za-z0-9+/]{4,}={0,2})(?![A-Za-z0-9+/=])"
)
_BEARER_RE = re.compile(
    r"(?i)\b(Bearer)\s+([A-Za-z0-9._~+/=-]{3,})(?![A-Za-z0-9._~+/=-])"
)

_NON_SECRET_AUTH_WORDS = frozenset(
    {"auth", "authentication", "authorization", "token", "tokens"}
)


def _replace_basic(match: re.Match) -> str:
    token = match.group(2)
    if token == REDACTED or token.lower() in _NON_SECRET_AUTH_WORDS:
        return match.group(0)
    # Avoid redacting ordinary prose such as "Basic authentication".
    if token.isalpha() and token.islower() and len(token) < 16:
        return match.group(0)
    return f"{match.group(1)} {REDACTED}"


def _replace_bearer(match: re.Match) -> str:
    token = match.group(2)
    if token == REDACTED or token.lower() in _NON_SECRET_AUTH_WORDS:
        return match.group(0)
    return f"{match.group(1)} {REDACTED}"


# -- Well-known token formats ----------------------------------------------

_TOKEN_PATTERNS: tuple[re.Pattern, ...] = (
    # OpenAI / OpenCode style "sk-..." keys
    re.compile(r"(?i)(?<![A-Za-z0-9_-])sk-[A-Za-z0-9_-]{6,}(?![A-Za-z0-9_-])"),
    # JWT
    re.compile(
        r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{6,}\."
        r"[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{4,}(?![A-Za-z0-9_-])"
    ),
    # GitHub tokens
    re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"
    ),
    # Slack tokens
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    # AWS access key ids
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    # Google API keys
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    # Telegram bot tokens
    re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b"),
)

_PEM_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?"
    r"-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)

# -- Environment / key=value assignments -----------------------------------

_ENV_KEYWORD = (
    r"(?:PASSWORD|PASSWD|PASSPHRASE|TOKENS?|API[_-]?KEYS?|"
    r"SECRETS?|ACCESS[_-]?KEYS?|PRIVATE[_-]?KEYS?|CREDENTIALS?)"
)
_ENV_PREFIX = (
    r"(?<![A-Za-z0-9_])"
    r"(?:export\s+)?"
    r"[\"']?"
    r"(?:[A-Za-z0-9_.-]*[_.-])?"
    + _ENV_KEYWORD
    + r"(?:[_.-][A-Za-z0-9_.-]*)?"
    r"[\"']?\s*[:=]\s*"
)

_ENV_QUOTED_RE = re.compile(
    r"(?P<prefix>" + _ENV_PREFIX + r")(?P<q>[\"'])(?P<value>.*?)(?P=q)",
    re.IGNORECASE,
)
_ENV_UNQUOTED_RE = re.compile(
    r"(?P<prefix>" + _ENV_PREFIX + r")"
    r"(?P<value>(?!\[REDACTED\])[^\s\"',;}\]\)&\[\]]+)",
    re.IGNORECASE,
)


def _replace_env_quoted(match: re.Match) -> str:
    return f"{match.group('prefix')}{match.group('q')}{REDACTED}{match.group('q')}"


def _replace_env_unquoted(match: re.Match) -> str:
    return match.group("prefix") + REDACTED


# -- Long secret-like values -----------------------------------------------

_LONG_SECRET_RE = re.compile(
    r"(?<![A-Za-z0-9_+=-])([A-Za-z0-9_+=-]{24,})(?![A-Za-z0-9_+=-])"
)
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_LOWER_SNAKE_RE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+){2,}$")
_UPPER_SNAKE_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+){2,}$")
_LOWER_KEBAB_RE = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+){3,}$")
_ISO_TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T_-]?\d{2}[:_-]?\d{2}"
)
_OPAQUE_ID_RE = re.compile(
    r"^(?:ses|msg|prt|part|tool|call|evt|req|job|aia)_[A-Za-z0-9]+$"
)


def _replace_long_secret(match: re.Match) -> str:
    token = match.group(1)
    if token == REDACTED:
        return token
    if (
        _UUID_RE.match(token)
        or _LOWER_SNAKE_RE.match(token)
        or _UPPER_SNAKE_RE.match(token)
        or _LOWER_KEBAB_RE.match(token)
        or _ISO_TIME_RE.match(token)
        or _OPAQUE_ID_RE.match(token)
    ):
        return token
    has_alpha = any(ch.isalpha() for ch in token)
    has_digit = any(ch.isdigit() for ch in token)
    if not (has_alpha and has_digit):
        return token
    if len(set(token)) < 8:
        return token
    return REDACTED


def redact_text(text) -> str:
    """Return ``text`` with secrets replaced by ``[REDACTED]``."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return text

    value = _URL_CREDS_RE.sub(_replace_url_creds, text)
    value = _AUTH_QUOTED_RE.sub(_replace_quoted_header, value)
    value = _AUTH_UNQUOTED_RE.sub(_replace_unquoted_auth, value)
    value = _COOKIE_QUOTED_RE.sub(_replace_quoted_header, value)
    value = _COOKIE_UNQUOTED_RE.sub(_replace_unquoted_header, value)
    value = _BASIC_RE.sub(_replace_basic, value)
    value = _BEARER_RE.sub(_replace_bearer, value)
    for pattern in _TOKEN_PATTERNS:
        value = pattern.sub(REDACTED, value)
    value = _PEM_PRIVATE_KEY_RE.sub(REDACTED, value)
    value = _ENV_QUOTED_RE.sub(_replace_env_quoted, value)
    value = _ENV_UNQUOTED_RE.sub(_replace_env_unquoted, value)
    value = _LONG_SECRET_RE.sub(_replace_long_secret, value)
    return value


# Common aliases for callers that prefer a shorter/descriptive name.
redact = redact_text
redact_secrets = redact_text


def _is_sensitive_key(key) -> bool:
    name = str(key).strip().lower().replace("-", "_")
    if name in {
        "auth",
        "authorization",
        "proxy_authorization",
        "cookie",
        "set_cookie",
    }:
        return True
    parts = (
        "password",
        "passwd",
        "passphrase",
        "secret",
        "token",
        "api_key",
        "apikey",
        "credential",
        "private_key",
        "access_key",
        "cookie",
    )
    return any(part in name for part in parts)


def _redact_value(value, seen=None):
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        if seen is None:
            seen = set()
        marker = id(value)
        if marker in seen:
            return dict(value)
        seen.add(marker)
        result = {}
        for key, item in value.items():
            if _is_sensitive_key(key):
                if item is None:
                    result[key] = None
                elif isinstance(item, str) and item == REDACTED:
                    result[key] = item
                else:
                    result[key] = REDACTED
            else:
                result[key] = _redact_value(item, seen)
        seen.discard(marker)
        return result
    if isinstance(value, list):
        return [_redact_value(item, seen) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, seen) for item in value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return redact_text(value.decode("utf-8", "replace"))
        except Exception:
            return value
    return value


def redact_mapping(mapping):
    """Return a redacted copy of a mapping (or nested value).

    Sensitive keys such as ``password``, ``token``, ``Authorization`` and
    ``Cookie`` are replaced entirely; other string values are redacted with
    :func:`redact_text`.  The input is never mutated.
    """
    if isinstance(mapping, Mapping):
        return _redact_value(mapping)
    return _redact_value(mapping)


__all__ = [
    "REDACTED",
    "redact",
    "redact_mapping",
    "redact_secrets",
    "redact_text",
]
