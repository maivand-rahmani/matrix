"""Pure text helpers shared by the agent, delivery and Yandex integrations."""

from __future__ import annotations

import re


def extract_answer(messages):
    """Extract the latest assistant text, stopping at the current user prompt."""
    # messages come newest-first; stop at the current user prompt so an
    # earlier successful answer is never returned for a failed turn.
    for msg in messages:
        if msg.get("type") == "user":
            break
        if msg.get("type") != "assistant":
            continue
        parts = [
            c.get("text", "")
            for c in msg.get("content", [])
            if c.get("type") == "text"
        ]
        text = " ".join(p.strip() for p in parts if p and p.strip())
        if text:
            return text
    return ""


def clean_for_tts(text):
    """Strip markdown-ish formatting that sounds bad when spoken."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("```"):
            continue
        line = line.replace("**", "").replace("__", "")
        line = line.lstrip("#>-*• ").strip()
        out.append(line)
    return " ".join(" ".join(out).split())


def clip_for_dialog(text, limit):
    """Yandex Dialogs rejects/truncates very long response.text values."""
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "…"


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def shorten_for_voice(text, max_chars=400):
    """Build a short spoken summary: first two sentences, clipped."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    sentences = [part for part in _SENTENCE_SPLIT_RE.split(clean) if part]
    summary = " ".join(sentences[:2]).strip() if sentences else clean
    if not summary:
        summary = clean
    try:
        limit = max(1, int(max_chars))
    except (TypeError, ValueError):
        limit = 400
    if len(summary) <= limit:
        return summary
    cut = summary[:limit].rsplit(" ", 1)[0]
    if not cut:
        cut = summary[:limit]
    return cut.rstrip() + "…"


def chunk_text(text, limit=500):
    """Split text into speaking chunks at sentence/word boundaries."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return [text] if text else []

    sentences = re.split(r"(?<=[.!?…])\s+", text)
    chunks = []
    cur = ""
    for sentence in sentences:
        if not cur:
            cur = sentence
        elif len(cur) + 1 + len(sentence) <= limit:
            cur += " " + sentence
        else:
            chunks.append(cur)
            cur = sentence
    if cur:
        chunks.append(cur)

    out = []
    for chunk in chunks:
        if len(chunk) <= limit:
            out.append(chunk)
            continue
        cur = ""
        for word in chunk.split():
            if not cur:
                cur = word
            elif len(cur) + 1 + len(word) <= limit:
                cur += " " + word
            else:
                out.append(cur)
                cur = word
        if cur:
            out.append(cur)

    final = []
    for chunk in out:
        while len(chunk) > limit:
            final.append(chunk[:limit])
            chunk = chunk[limit:]
        if chunk:
            final.append(chunk)
    return final
