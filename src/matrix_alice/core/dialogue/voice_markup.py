"""Alice's speech markup for a skill reply: pauses, word stress and sounds.

Only the ``tts`` field gets markup; the shown ``text`` stays clean. See
https://yandex.ru/dev/dialogs/alice/doc/ru/speech-tuning
"""

from __future__ import annotations

import re

TTS_LIMIT = 1024  # the protocol's limit for response.tts
SENTENCE_PAUSE = " sil <[200]>"
# A short click before «working on it», from Alice's own sound library.
WORKING_SOUND = '<speaker audio="alice-sounds-things-switch-1.opus"> '

_SOUND_RE = re.compile(r'<speaker audio="[\w.-]+">\s*')
_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+")


def punctuate_lines(text: str) -> str:
    """End every line with a stop, so list items are not read in one breath."""
    lines = []
    for line in str(text or "").splitlines():
        line = line.rstrip()
        if line and line[-1] not in ".!?…:;,—-`":
            line += "."
        lines.append(line)
    return "\n".join(lines)


def parse_pronunciations(text: str) -> list[tuple[str, str]]:
    """Lines of ``word = how to say it`` from the user's VOICE.md."""
    pairs = []
    for line in str(text or "").splitlines():
        line = line.strip().lstrip("-* ")
        if line.startswith("#") or "=" not in line:
            continue
        word, spoken = (part.strip() for part in line.split("=", 1))
        if word and spoken:
            pairs.append((word, spoken))
    return pairs


def build_tts(text: str, pronunciations=()) -> str:
    """Return the speech for ``text``, or "" when Alice should just read it.

    A leading sound tag is kept. Angle brackets anywhere else are removed, so
    text from outside cannot add sounds or markup of its own.
    """
    text = str(text or "")
    sound = _SOUND_RE.match(text)
    prefix = sound.group(0) if sound else ""
    body = text[len(prefix):].replace("<", " ").replace(">", " ")
    body = " ".join(body.split())
    for word, spoken in pronunciations:
        safe = spoken.replace("<", " ").replace(">", " ")
        body = re.sub(
            rf"(?<!\w){re.escape(word)}(?!\w)",
            lambda _: safe,
            body,
            flags=re.IGNORECASE,
        )
    body = _SENTENCE_END_RE.sub(SENTENCE_PAUSE + " ", body)
    speech = prefix + body
    unchanged = not prefix and speech == text
    if prefix and not body:
        return prefix.strip()  # a sound with no words
    if not body or unchanged or len(speech) > TTS_LIMIT:
        return ""
    return speech
