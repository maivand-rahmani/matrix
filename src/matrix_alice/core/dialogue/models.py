"""Small data structures shared between services and the web layer."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class PendingConfirmation:
    command: str
    decision: dict[str, Any]


@dataclass
class AgentOutcome:
    """Result container filled by a background agent run."""

    ready: threading.Event = field(default_factory=threading.Event)
    answer: Optional[str] = None
    error: Optional[str] = None


@dataclass(frozen=True)
class SpokenReply:
    """Immediate Yandex Dialogs response returned by the conversation service."""

    text: str
    end_session: bool = False
    # Speech with pauses and sounds; empty: built from ``text``.
    tts: str = ""
    # Button titles, shown only on devices with a screen.
    buttons: tuple = ()


@dataclass(frozen=True)
class IncomingYandexRequest:
    """Normalized Yandex Dialogs webhook payload."""

    user_id: str
    session_id: Any
    message_id: Any
    command: str
    utterance: str
    app_id: str = ""
    has_screen: bool = False
    on_phone: bool = False
    new_session: bool = False  # the skill was just opened
