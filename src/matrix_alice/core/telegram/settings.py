"""Surface-aware settings model and model reference parsing."""

from __future__ import annotations

import re

from ..agent.model_policy import AgentModel, DirectModel
from ..preferences import RESPONSE_STYLES

SURFACES = ("yandex_voice", "telegram_text", "telegram_voice")
SETTING_KEYS = (
    "agent",
    "agent_model",
    "direct_model",
    "response_style",
    "notify",
    "voice_replies",
)
VOICE_REPLY_MODES = ("off", "on", "auto", "text", "voice")

_SURFACE_ALIASES = {
    "yandex": "yandex_voice",
    "yandex_voice": "yandex_voice",
    "voice_yandex": "yandex_voice",
    "telegram": "telegram_text",
    "telegram_text": "telegram_text",
    "text": "telegram_text",
    "telegram_voice": "telegram_voice",
    "voice": "telegram_voice",
}
_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_MODEL_PART_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def normalize_surface(surface) -> str:
    raw = str(surface or "").strip().lower()
    if raw in _SURFACE_ALIASES:
        return _SURFACE_ALIASES[raw]
    raise ValueError(f"Неизвестная поверхность: {surface!r}")


def surface_for_transport(transport, is_voice: bool = False) -> str:
    if str(transport or "").lower() in ("telegram", "tg"):
        return "telegram_voice" if is_voice else "telegram_text"
    return "yandex_voice"


def parse_agent_model_ref(value) -> AgentModel:
    """Parse ``provider/model[/variant]`` into an :class:`AgentModel`."""
    raw = str(value or "").strip().strip("/")
    if not raw:
        raise ValueError("Укажите модель в формате provider/model[/variant].")
    parts = [part.strip() for part in raw.split("/")]
    if len(parts) < 2 or any(not part for part in parts[:2]):
        raise ValueError("Укажите модель в формате provider/model[/variant].")
    if len(parts) > 3:
        raise ValueError("Слишком много частей в ссылке на модель.")
    provider, model = parts[0], parts[1]
    variant = parts[2] if len(parts) == 3 else ""
    for part in (provider, model):
        if not _MODEL_PART_RE.match(part):
            raise ValueError(f"Недопустимая часть модели: {part!r}")
    if variant and not _MODEL_PART_RE.match(variant):
        raise ValueError(f"Недопустимый вариант модели: {variant!r}")
    return AgentModel(provider=provider, model=model, variant=variant)


def parse_direct_model_ref(value) -> DirectModel:
    """Parse ``model[/effort]`` into a :class:`DirectModel`."""
    raw = str(value or "").strip().strip("/")
    if not raw:
        raise ValueError("Укажите модель в формате model[/effort].")
    parts = [part.strip() for part in raw.split("/")]
    if len(parts) > 2 or not parts[0]:
        raise ValueError("Укажите модель в формате model[/effort].")
    model = parts[0]
    effort = parts[1] if len(parts) == 2 else ""
    if not _MODEL_PART_RE.match(model):
        raise ValueError(f"Недопустимая модель: {model!r}")
    if effort and not _MODEL_PART_RE.match(effort):
        raise ValueError(f"Недопустимый effort: {effort!r}")
    return DirectModel(model=model, reasoning_effort=effort)


def format_agent_model(model) -> str:
    if model is None:
        return ""
    if isinstance(model, str):
        return model
    return getattr(model, "key", "") or ""


def format_direct_model(model) -> str:
    if model is None:
        return ""
    if isinstance(model, str):
        return model
    return getattr(model, "key", "") or ""


def validate_setting_value(key: str, value) -> str:
    """Validate and normalize a channel setting value; raises ValueError."""
    key = str(key or "").strip().lower()
    raw = str(value if value is not None else "").strip()
    if key == "agent":
        if not _AGENT_ID_RE.match(raw):
            raise ValueError("Недопустимый id агента.")
        return raw
    if key == "agent_model":
        return parse_agent_model_ref(raw).key
    if key == "direct_model":
        return parse_direct_model_ref(raw).key
    if key == "response_style":
        low = raw.lower()
        if low not in RESPONSE_STYLES:
            raise ValueError(
                "Стиль должен быть short, normal или detailed."
            )
        return low
    if key == "notify":
        low = raw.lower()
        if low in ("1", "true", "on", "yes", "да", "вкл"):
            return "1"
        if low in ("0", "false", "off", "no", "нет", "выкл"):
            return "0"
        raise ValueError("notify должен быть on или off.")
    if key == "voice_replies":
        low = raw.lower()
        if low not in VOICE_REPLY_MODES:
            raise ValueError("voice_replies: off, on, auto, text или voice.")
        return low
    raise ValueError(f"Неизвестный ключ настройки: {key!r}")


def resolution_chain(
    surface: str, chat_id="", user_id=""
) -> list[tuple[str, str, str]]:
    """Return (scope_type, scope_id, surface) lookup order, most specific first."""
    surf = normalize_surface(surface)
    chain: list[tuple[str, str, str]] = []
    chat = str(chat_id or "").strip()
    if chat:
        chain.append(("chat", chat, surf))
    chain.append(("channel", surf, surf))
    if surf == "telegram_voice":
        chain.append(("channel", "telegram_text", "telegram_text"))
    user = str(user_id or "").strip()
    if user:
        chain.append(("user", user, surf))
        if surf == "telegram_voice":
            chain.append(("user", user, "telegram_text"))
    return chain
