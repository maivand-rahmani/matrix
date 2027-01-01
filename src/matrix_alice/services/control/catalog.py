"""Public terminal names for Matrix's shared owner operations."""

OPERATIONS = {
    "agents": ("set", "reset"),
    "autonomy": ("level", "limit", "executor"),
    "calendar": ("add", "delete"),
    "ext": ("enable", "disable", "check"),
    "goal": ("add", "update", "pause", "resume", "done", "cancel"),
    "job": ("show", "retry", "drop"),
    "matrix": ("role.set", "role.reset", "paid", "provider.toggle", "provider.billing"),
    "memory": ("add", "delete"),
    "nodes": ("list", "jobs", "pair", "approve", "remove", "allow", "deny", "cancel"),
    "note": ("add", "edit", "delete"),
    "notify": ("set", "quiet"),
    "pref": ("set",),
    "profile": ("link", "unlink"),
    "reminder": ("add", "snooze", "delete"),
    "run": ("options", "prepare", "browse", "confirm", "get", "retry", "cancel"),
    "sessions": ("stop",),
    "settings": ("voice", "style", "keyboard", "new"),
    "speaker": ("key", "command", "say"),
    "step": ("ok", "no", "answer", "skip"),
    "task": ("add", "done", "reopen", "delete"),
    "watch": ("now", "pause", "resume"),
    "weather": ("city",),
}


# Existing text workflows whose results can be printed in a terminal.
TEXT_COMMANDS = (
    "agent", "alerts", "audit", "calendar", "compact", "context", "digest",
    "disk", "export", "jobs", "model", "notes", "remind", "reset", "result",
    "search", "servers", "session", "sessions", "tasks", "templates", "uptime",
    "whoami",
)


# The pages of the Mini App, which the terminal can also read.
SCREENS = (
    "today",
    "work",
    "agents",
    "system",
    "settings",
    "plan",
    "weather",
    "speaker",
    "more",
    "server",
    "memory",
)
