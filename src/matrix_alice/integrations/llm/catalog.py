"""Ask a provider which models it has and what they can do."""

from __future__ import annotations

from ...core.ai import KIND_ANTHROPIC, ModelInfo
from .http_json import JsonApi

MAX_MODELS = 1000


class _Bearer(JsonApi):
    def __init__(self, base_url, api_key, **options):
        super().__init__(base_url, **options)
        self.api_key = api_key

    def headers(self):
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}


def _price(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number * 1e6 if number >= 0 else None


def parse_models(provider, payload) -> list[ModelInfo]:
    """Read the list in any of the shapes the providers use."""
    items = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(items, list) and isinstance(payload, dict):
        items = payload.get("models")
    found = []
    for item in items or []:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        supported = item.get("supported_parameters")
        inputs = (item.get("architecture") or {}).get("input_modalities")
        capabilities = item.get("capabilities") or {}
        image = capabilities.get("image_input")
        pricing = item.get("pricing") or {}
        found.append(
            ModelInfo(
                id=str(item["id"]),
                provider=provider.id,
                context_window=int(
                    item.get("context_length") or item.get("max_input_tokens") or 0
                ),
                tools=("tools" in supported) if supported else None,
                vision=("image" in inputs) if inputs else (
                    bool(image.get("supported")) if isinstance(image, dict) else None
                ),
                reasoning=("reasoning" in supported) if supported else None,
                input_price=_price(pricing.get("prompt")),
                output_price=_price(pricing.get("completion")),
            )
        )
        if len(found) >= MAX_MODELS:
            break
    return found


def fetch_models(provider, api_key: str, *, pool=None, opencode=None) -> list[ModelInfo]:
    if provider.kind == "opencode":
        if opencode is None:
            return []
        return [
            ModelInfo(id=str(item.get("id")), provider=provider.id)
            for item in opencode.list_models()
            if item.get("providerID") == provider.opencode_provider and item.get("id")
        ]
    if provider.kind == KIND_ANTHROPIC:
        api = JsonApi(provider.base_url, name=provider.id, pool=pool)
        payload = api.get(
            "/v1/models?limit=1000",
            headers={"x-api-key": api_key, "anthropic-version": "2026-10-21"},
        )
    else:
        api = _Bearer(provider.base_url, api_key, name=provider.id, pool=pool)
        payload = api.get(provider.models_path)
    return parse_models(provider, payload)
