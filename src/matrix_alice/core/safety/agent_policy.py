"""Deterministic OpenCode session permission profile builder.

OpenCode session payloads accept an ordered ruleset of permission rules::

    {"action": "read", "resource": "*.env", "effect": "deny"}

Later matching rules override earlier ones.  The default profile allows normal
project files and commands, adds an optional allow hook for the project root,
and finishes with deny rules for secret paths (environment files, keys,
credential/token files, ``/root/.secrets`` and OpenCode auth/service files).

Pure logic only: no I/O, no network, no environment reads.
"""

from __future__ import annotations

import fnmatch
import posixpath

REDACTED_RESOURCE = "<secret>"

_SECRET_DATA_EXTS = ("txt", "json", "yaml", "yml", "env")


def _file_patterns(*bases: str) -> tuple[str, ...]:
    patterns: list[str] = []
    for base in bases:
        patterns.append(base)
        for ext in _SECRET_DATA_EXTS:
            patterns.append(f"{base}.{ext}")
    return tuple(patterns)


# Patterns are deliberately basename-friendly as well as path-aware; both
# "*.env" and "**/.env" are present so they work with either matcher style.
SECRET_PATH_PATTERNS: tuple[str, ...] = (
    # Environment files
    ".env",
    ".env.*",
    "*.env",
    "*.env.*",
    "**/.env",
    "**/.env.*",
    # Secret directories
    "/root/.secrets",
    "/root/.secrets/**",
    "**/root/.secrets",
    "**/root/.secrets/**",
    "**/.secrets",
    "**/.secrets/**",
    # Keys and certificates
    "*.pem",
    "**/*.pem",
    "*.key",
    "**/*.key",
    "*.p12",
    "**/*.p12",
    "*.pfx",
    "**/*.pfx",
    "id_rsa",
    "id_rsa*",
    "**/id_rsa",
    "**/id_rsa*",
    "id_ed25519",
    "id_ed25519*",
    "**/id_ed25519",
    "**/id_ed25519*",
    "id_ecdsa*",
    "**/id_ecdsa*",
    "id_dsa*",
    "**/id_dsa*",
    # Credential files
    "credentials",
    "credentials*",
    "**/credentials",
    "**/credentials*",
    # Token files (extensionless or common data formats; not source files)
    *_file_patterns("*token", "*tokens"),
    "*.token",
    "*.tokens",
    # API key files
    *_file_patterns("*api-key", "*api_key"),
    "*.api-key",
    "*.api_key",
    "*api-keys.json",
    "*api_keys.json",
    # Password files (extensionless or data formats; not source files)
    *_file_patterns("*password", "*passwd"),
    "*.password",
    "*passphrase",
    # Generic secret files (never source files: only data extensions)
    *_file_patterns("*secret", "*secrets"),
    "*.secret",
    "*.secrets",
    # Known application secret paths
    "**/opencode-deploy-password",
    "**/opencode-go-api-key",
    "**/jev-api-key",
    "**/telegram-bot-token",
    "**/telegram-chat-id",
    "**/yandex-x-token",
    # OpenCode auth / service files
    "**/opencode/auth.json",
    "**/opencode/auth.json.*",
    "**/opencode/service.json",
    "**/opencode/service-*.json",
    "**/.local/share/opencode/**",
    "**/.local/state/opencode/**",
    "**/.config/opencode/service*.json",
    # Other well-known secret files
    ".netrc",
    "**/.netrc",
    ".git-credentials",
    "**/.git-credentials",
    "/etc/shadow",
    "/etc/gshadow",
)

DEFAULT_DENY_READ_PATTERNS = SECRET_PATH_PATTERNS

# Actions that should never touch secret paths.  Bash/commands stay allowed.
SECRET_DENY_ACTIONS: tuple[str, ...] = ("read", "edit")

_ALLOW_ALL_RULE = {"action": "*", "resource": "*", "effect": "allow"}


def _normalize_project_root(project_root) -> str:
    if not project_root:
        return ""
    text = str(project_root).strip().replace("\\", "/")
    if not text:
        return ""
    normalized = posixpath.normpath(text)
    if normalized == ".":
        return ""
    return normalized


def _normalize_path(value) -> str:
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        return ""
    return posixpath.normpath(text)


def _path_candidates(path, project_root=None) -> tuple[str, ...]:
    raw = _normalize_path(path)
    if not raw:
        return ()
    candidates: list[str] = []

    def add(value: str) -> None:
        if value and value not in candidates:
            candidates.append(value)

    add(raw)
    if raw.startswith("~/"):
        add(raw[2:])
    if project_root:
        root = _normalize_project_root(project_root)
        if root:
            if raw.startswith("~/"):
                add(posixpath.join(root, raw[2:]))
            elif not raw.startswith("/"):
                add(posixpath.join(root, raw))
    return tuple(candidates)


def _pattern_matches_path(value: str, pattern: str) -> bool:
    candidate = value.replace("\\", "/").lower()
    pat = pattern.replace("\\", "/").lower()
    if not candidate or not pat:
        return False

    def matches(text: str, glob: str) -> bool:
        try:
            return fnmatch.fnmatchcase(text, glob)
        except Exception:
            return False

    if "/" not in pat:
        if matches(posixpath.basename(candidate), pat):
            return True
    if matches(candidate, pat):
        return True
    if pat.startswith("**/"):
        stripped = pat[3:]
        if matches(candidate, stripped):
            return True
        if "/" not in stripped and matches(posixpath.basename(candidate), stripped):
            return True
    if pat.startswith("/") and not candidate.startswith("/"):
        if matches("/" + candidate.lstrip("/"), pat):
            return True
    if not pat.startswith("/") and candidate.startswith("/"):
        if matches(candidate.lstrip("/"), pat):
            return True
    return False


def is_path_denied(path, project_root=None) -> bool:
    """True when ``path`` (or its project-root-resolved form) is secret.

    Lexical normalization handles ``..`` traversal and absolute paths without
    touching the filesystem.
    """
    if not str(path or "").strip():
        return False
    for candidate in _path_candidates(path, project_root=project_root):
        for pattern in SECRET_PATH_PATTERNS:
            if _pattern_matches_path(candidate, pattern):
                return True
    return False


def build_permission_rules(
    project_root=None,
    *,
    allow_project_root: bool = True,
    deny_actions: tuple[str, ...] = SECRET_DENY_ACTIONS,
) -> list[dict[str, str]]:
    """Build the ordered OpenCode permission ruleset.

    The ruleset starts with a broad allow for normal project files and
    commands, optionally allows the project root explicitly, and ends with
    deny rules for secret paths so that deny wins over the broad allow.
    Rule dicts are plain JSON-serializable ``{action, resource, effect}``.
    """
    rules: list[dict[str, str]] = [dict(_ALLOW_ALL_RULE)]

    root = _normalize_project_root(project_root)
    if root and allow_project_root:
        rules.append({"action": "*", "resource": root, "effect": "allow"})
        prefix = root.rstrip("/")
        rules.append(
            {"action": "*", "resource": f"{prefix}/**", "effect": "allow"}
        )

    actions = tuple(str(a) for a in (deny_actions or ()) if str(a))
    if not actions:
        actions = SECRET_DENY_ACTIONS
    for action in actions:
        for pattern in SECRET_PATH_PATTERNS:
            rules.append(
                {"action": action, "resource": pattern, "effect": "deny"}
            )
    return rules


def build_permission_profile(
    project_root=None,
    *,
    allow_project_root: bool = True,
    deny_actions: tuple[str, ...] = SECRET_DENY_ACTIONS,
) -> dict[str, list[dict[str, str]]]:
    """Return a session-payload fragment: ``{"permissions": ruleset}``."""
    return {
        "permissions": build_permission_rules(
            project_root,
            allow_project_root=allow_project_root,
            deny_actions=deny_actions,
        )
    }


def _rule_matches(rule: dict, action: str, resources: tuple[str, ...]) -> bool:
    if not isinstance(rule, dict):
        return False
    rule_action = str(rule.get("action", "")).lower()
    if rule_action not in ("*", action.lower()):
        return False
    pattern = str(rule.get("resource", ""))
    if pattern == "*":
        return True
    for resource in resources:
        if _pattern_matches_path(resource, pattern):
            return True
    return False


def evaluate_permission(action: str, resource: str, rules) -> str:
    """Evaluate ordered rules (last match wins), defaulting to ``deny``.

    This mirrors OpenCode's ordered permission evaluation for deterministic
    unit tests and dry-run checks.  It is not a filesystem access check.
    """
    action_name = str(action or "").strip().lower()
    raw_resource = str(resource or "")
    resources: list[str] = []
    normalized = _normalize_path(raw_resource)
    if normalized:
        resources.append(normalized)
    if raw_resource and raw_resource not in resources:
        resources.append(raw_resource)
    resource_tuple = tuple(resources)
    result = "deny"
    for rule in rules or ():
        if _rule_matches(rule, action_name, resource_tuple):
            effect = str(rule.get("effect", "")).lower()
            if effect in ("allow", "deny", "ask"):
                result = effect
    return result


__all__ = [
    "DEFAULT_DENY_READ_PATTERNS",
    "SECRET_DENY_ACTIONS",
    "SECRET_PATH_PATTERNS",
    "build_permission_profile",
    "build_permission_rules",
    "evaluate_permission",
    "is_path_denied",
]
