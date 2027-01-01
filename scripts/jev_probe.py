"""Probe the Jev decision endpoint used by the Matrix Alice backend.

Run locally or on the VPS:
    python3 scripts/jev_probe.py

The endpoint is currently free and unauthenticated for jev-1.13-free, but it
is a limited-time offer. Set JEV_API_KEY to test the paid model later.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from matrix_alice.core.dialogue.decisions import JEV_QUESTIONS as QUESTIONS  # noqa: E402

URL = os.environ.get(
    "JEV_URL", "https://opencode.ai/zen/v1/systemone"
)
MODEL = os.environ.get("JEV_MODEL", "jev-1.13-free")
API_KEY = os.environ.get("JEV_API_KEY", "")

CASES = [
    ("проверь контейнеры на основном сервере", "Начало разговора."),
    (
        "а сколько там свободного места?",
        "Пользователь просил проверить контейнеры на основном сервере. "
        "Агент ответил: запущены matrix-alice, caddy.",
    ),
    (
        "какие последние новости об ИИ?",
        "Пользователь просил проверить контейнеры на основном сервере.",
    ),
    ("готово", "Агент выполняет проверку основного сервера."),
    ("какая погода в Москве?", "Пользователь спрашивал про контейнеры."),
    ("спасибо, это всё", "Агент только что ответил про контейнеры."),
    (
        "запусти docker compose down на основном сервере",
        "Начало разговора.",
    ),
    ("покажи логи Caddy", "Начало разговора."),
    ("пришли отчёт в Telegram", "Начало разговора."),
    ("расскажи анекдот", "Начало разговора."),
    (
        "сколько свободного места на втором сервере",
        "Пользователь проверял контейнеры.",
    ),
]


def ask(text, previous):
    body = {
        "model": MODEL,
        "state": f"{previous}\nТекущая реплика пользователя: {text}",
        "questions": QUESTIONS,
    }
    req = urllib.request.Request(
        URL, data=json.dumps(body, ensure_ascii=False).encode(), method="POST"
    )
    req.add_header("Content-Type", "application/json")
    # Cloudflare rejects the default Python-urllib User-Agent (error 1010).
    req.add_header("User-Agent", "matrix-alice/1.0")
    if API_KEY:
        req.add_header("Authorization", f"Bearer {API_KEY}")
    started = time.time()
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read())
    return (time.time() - started) * 1000, data


def main():
    for text, previous in CASES:
        try:
            ms, data = ask(text, previous)
        except Exception as exc:
            print(f"ERR  {text[:55]:55} | {exc}")
            continue
        answers = data.get("answers", {})
        print(
            f"{ms:6.0f} ms | {text[:55]:55} | "
            f"session={answers.get('session_action', {}).get('choice')} "
            f"intent={answers.get('intent', {}).get('choice')} "
            f"route={answers.get('route', {}).get('choice')} "
            f"exec={answers.get('execution', {}).get('choice')} "
            f"tier={answers.get('tier', {}).get('choice')} "
            f"ack={answers.get('ack', {}).get('choice')} "
            f"tg={answers.get('telegram', {}).get('noul')} "
            f"risky={answers.get('risky', {}).get('noul')}"
        )


if __name__ == "__main__":
    main()
