"""A scripted model and a small brain for tests."""

import json
import threading

from matrix_alice.config import Settings
from matrix_alice.services.brain import Brain, BrainRequest


def call(name, call_id="c1", **arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
        ],
    }


def text(content):
    return {"role": "assistant", "content": content}


class ScriptedModel:
    available = True

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def complete(self, messages, **kwargs):
        self.requests.append(([dict(m) for m in messages], kwargs))
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_brain(model, tools=(), **kwargs):
    settings = kwargs.pop("settings", Settings())
    return Brain(model, settings, tools=tools, **kwargs)


def ask(brain, message, *, user="tg:1", channel="telegram", **kwargs):
    """Send one message and wait for its reply."""
    replies = []
    done = threading.Event()

    def on_reply(reply):
        replies.append(reply)
        done.set()

    brain.submit(
        BrainRequest(
            user_id=user, channel=channel, text=message, on_reply=on_reply, **kwargs
        )
    )
    assert done.wait(5), "no reply"
    return replies[0]
