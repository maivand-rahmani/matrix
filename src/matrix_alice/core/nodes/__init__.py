"""Devices of the user, what they can do and which jobs they hold."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

# What a device can be asked to do. ``command:<name>`` adds the device's own
# named commands.
SYSTEM_INFO = "system.info"
FILES_READ = "files.read"
FILES_WRITE = "files.write"
SHELL = "shell"
OPENCODE = "opencode"
CAPABILITIES = (SYSTEM_INFO, FILES_READ, FILES_WRITE, SHELL, OPENCODE)
READ_ONLY = (SYSTEM_INFO, FILES_READ)  # safe to hand out again after a crash
# Devices announce this in poll info. Version 2 understands OpenCode browse
# (``action: "list"``) and working directory/agent/model/variant options.
NODE_PROTOCOL = 2
COMMAND_PREFIX = "command:"

PENDING = "pending"
APPROVED = "approved"
REVOKED = "revoked"

JOB_QUEUED = "queued"
JOB_SENT = "sent"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_CANCELLED = "cancelled"
JOB_LOST = "lost"
OPEN_JOBS = (JOB_QUEUED, JOB_SENT)

ONLINE_SEC = 90.0
MAX_ARTIFACT_BYTES = 5 * 1024 * 1024
MAX_RESULT_CHARS = 20000
_NAME_RE = re.compile(r"^[\w.-]{1,40}$")
_COMMAND_RE = re.compile(r"^command:[\w.-]{1,30}$")
# Tailscale and other carrier-grade NAT addresses.
_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def valid_name(name: str) -> bool:
    return bool(_NAME_RE.match(str(name or "")))


def valid_capability(name: str) -> bool:
    return name in CAPABILITIES or bool(_COMMAND_RE.match(str(name or "")))


def private_address(host: str) -> bool:
    """Loopback, home network or Tailscale; anything else is the public net."""
    try:
        address = ipaddress.ip_address(str(host or "").split("%")[0].strip("[]"))
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return address.is_private or address.is_loopback or (address.version == 4 and address in _CGNAT)


@dataclass
class Node:
    id: int
    name: str
    platform: str = ""
    status: str = PENDING
    capabilities: list = field(default_factory=list)  # offered by the device
    allowed: list = field(default_factory=list)  # granted by the user
    info: dict = field(default_factory=dict)
    created_at: float = 0.0
    last_seen: float = 0.0
    online: bool = False  # as last announced

    def usable(self) -> list:
        return [c for c in self.capabilities if c in self.allowed]


@dataclass
class Job:
    id: int
    node_id: int
    capability: str
    args: dict = field(default_factory=dict)
    user_id: str = ""
    status: str = JOB_QUEUED
    result: str = ""
    artifact: str = ""
    expected: bool = False  # a goal step waits for it
    announce: bool = True  # tell the user the result in the chat
    cancel: bool = False
    created_at: float = 0.0
    sent_at: float = 0.0
    finished_at: float = 0.0
