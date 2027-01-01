"""Yandex Dialogs request parsing and response serialization."""

from __future__ import annotations

from ...core.dialogue.models import IncomingYandexRequest

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, HEAD, OPTIONS",
    "Access-Control-Allow-Headers": "*",
    "Access-Control-Max-Age": "86400",
}


def parse_yandex_request(data: dict) -> IncomingYandexRequest:
    session = data.get("session") or {}
    req = data.get("request") or {}
    # The Yandex account is the same on every device. The application id (also
    # sent as the deprecated session.user_id) differs per phone and speaker.
    account_id = str((session.get("user") or {}).get("user_id") or "")
    app_id = str(
        (session.get("application") or {}).get("application_id")
        or session.get("user_id")
        or ""
    )
    meta = data.get("meta") or {}
    has_screen = "screen" in (meta.get("interfaces") or {})
    # Speakers with a display still call themselves "quasar".
    speaker = "quasar" in str(meta.get("client_id") or "").lower()
    command = (req.get("command") or "").strip()
    utterance = (req.get("original_utterance") or "").strip()
    return IncomingYandexRequest(
        user_id=account_id or app_id or "anonymous",
        app_id=app_id,
        has_screen=has_screen,
        on_phone=has_screen and not speaker,
        new_session=bool(session.get("new")),
        session_id=session.get("session_id"),
        message_id=session.get("message_id"),
        command=command,
        utterance=utterance,
    )


def yandex_response_payload(
    text: str, end_session: bool = False, *, tts: str = "", buttons=()
) -> dict:
    response = {"text": text, "end_session": end_session}
    if tts:
        response["tts"] = tts
    if buttons:
        # Without a URL or payload, pressing one sends its title as the reply.
        response["buttons"] = [{"title": title, "hide": True} for title in buttons]
    return {"response": response, "version": "1.0"}
