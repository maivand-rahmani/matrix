"""Pick the model for a process, call it, fall back, count what it cost."""

from __future__ import annotations

import base64
import hashlib
import threading
import time

from ...core.ai import (
    BILLING_LOCAL,
    BILLING_PAID,
    BILLING_SUBSCRIPTION,
    KIND_ANTHROPIC,
    KIND_OPENAI,
    KIND_OPENCODE,
    KIND_RESPONSES,
    ROLES,
    Budget,
    ModelInfo,
    Provider,
    UsageTotals,
    check_budget,
    cost_of,
    plan_candidates,
    resolve_choice,
)
from ...core.ai.messages import plain_messages
from ...core.safety.redaction import redact_text
from ...integrations.llm.anthropic import AnthropicClient
from ...integrations.llm.catalog import fetch_models
from ...integrations.llm.opencode_go import OpenCodeGoClient
from ...integrations.llm.opencode_text import OpenCodeTextClient
from ...integrations.llm.resilience import CircuitOpenError, error_status
from ...integrations.llm.responses import ResponsesClient
from ...observability import log

DEFAULT_PROVIDER = "opencode-go"
COOLDOWN_SEC = 60.0
CHARS_PER_TOKEN = 4


class NoModel(RuntimeError):
    """No configured model can serve this role."""


class BudgetExceeded(RuntimeError):
    """A daily limit was reached."""


def builtin_providers(settings) -> dict[str, Provider]:
    return {
        p.id: p
        for p in (
            Provider(
                DEFAULT_PROVIDER, KIND_OPENAI, settings.opencode_go_base_url,
                BILLING_SUBSCRIPTION, "opencode-go",
                chat_path="/openai/v1/chat/completions", models_path="/v1/models",
            ),
            Provider("openai", KIND_RESPONSES, "https://api.openai.com/v1", BILLING_PAID, "openai"),
            Provider("anthropic", KIND_ANTHROPIC, "https://api.anthropic.com", BILLING_PAID, "anthropic"),
            Provider("openrouter", KIND_OPENAI, "https://openrouter.ai/api/v1", BILLING_PAID, "openrouter"),
            Provider("ollama", KIND_OPENAI, "http://localhost:11434/v1", BILLING_LOCAL),
            Provider("lmstudio", KIND_OPENAI, "http://127.0.0.1:1234/v1", BILLING_LOCAL),
            Provider(
                "chatgpt", KIND_OPENCODE, "", BILLING_SUBSCRIPTION,
                opencode_provider="openai",
            ),
        )
    }


def role_defaults(settings) -> dict:
    """What each role uses until the user says otherwise (from the env)."""
    main = settings.brain_model or settings.opencode_go_model
    if "/" not in main:
        main = f"{DEFAULT_PROVIDER}/{main}"
    watch = settings.brain_watch_model
    if watch and "/" not in watch:
        watch = f"{DEFAULT_PROVIDER}/{watch}"
    fallback = []
    if settings.direct_fallback_model:
        fallback = [f"{DEFAULT_PROVIDER}/{settings.direct_fallback_model}"]
    return {
        "dialogue": {
            "model": main,
            "effort": settings.brain_reasoning_effort,
            "max_tokens": settings.brain_max_tokens,
            "fallback": fallback,
        },
        "watch": {"model": watch},
        "reasoning": {"effort": "high"},
        "summary": {"effort": "low"},
    }


def _text_size(messages) -> int:
    return sum(len(str(m.get("content") or "")) + len(str(m.get("tool_calls") or "")) for m in messages)


class RoleClient:
    """The model of one process, with the interface the agent already uses."""

    def __init__(self, hub, role: str, *, background: bool = False):
        self.hub = hub
        self.role = role
        self.background = background

    # Callers leave model, effort and length to the role's settings.
    picks_models = True

    @property
    def available(self) -> bool:
        return self.hub.available(self.role)

    def complete(self, messages, **kwargs) -> dict:
        kwargs.setdefault("background", self.background)
        role = kwargs.pop("role", "") or self.role
        return self.hub.complete(role, messages, **kwargs)

    def chat(self, messages, **kwargs) -> str:
        return str(self.complete(messages, **kwargs).get("content") or "").strip()


class ModelHub:
    def __init__(
        self,
        settings,
        config,
        secrets,
        *,
        usage=None,
        pool=None,
        opencode=None,
        go_client=None,
        extension_providers=lambda: [],
        clock=time.time,
    ):
        self.settings = settings
        self.config = config
        self.secrets = secrets
        self.usage = usage
        self.pool = pool
        self.opencode = opencode
        self.go_client = go_client
        self.extension_providers = extension_providers
        self.clock = clock
        self._clients: dict = {}
        self._cooldown: dict[str, float] = {}
        self._lock = threading.Lock()

    def role(self, name: str, *, background: bool = False) -> RoleClient:
        return RoleClient(self, name, background=background)

    # -- providers ------------------------------------------------------

    def providers(self) -> dict[str, Provider]:
        found = builtin_providers(self.settings)
        for item in self.extension_providers():
            found.setdefault(item.id, item)
        for provider_id, fields in self.config.provider_settings().items():
            base = found.get(provider_id)
            data = base.as_dict() if base else {"id": provider_id, "kind": KIND_OPENAI, "origin": "user"}
            data.update(fields)
            data["id"] = provider_id
            found[provider_id] = Provider(**data)
        return found

    def usable(self, provider: Provider) -> bool:
        if not provider.enabled:
            return False
        if provider.kind == KIND_OPENCODE:
            return self.opencode is not None and bool(self.settings.opencode_base_url)
        if provider.id == DEFAULT_PROVIDER and self.go_client is not None:
            return bool(self.go_client.available or self.secrets.get(provider.secret))
        return not provider.secret or self.secrets.has(provider.secret)

    def _client(self, provider: Provider):
        key = self.secrets.get(provider.secret) if provider.secret else ""
        if provider.id == DEFAULT_PROVIDER and self.go_client is not None:
            if not key or key == self.go_client.api_key:
                return self.go_client
        stamp = hashlib.sha256(f"{provider}{key}".encode()).hexdigest()
        with self._lock:
            cached = self._clients.get(provider.id)
            if cached and cached[0] == stamp:
                return cached[1]
            client = self._build_client(provider, key)
            self._clients[provider.id] = (stamp, client)
            return client

    def _build_client(self, provider: Provider, key: str):
        if provider.kind == KIND_ANTHROPIC:
            return AnthropicClient(
                provider.base_url, key, pool=self.pool, name=provider.id,
                settings=self.settings, timeout=self.settings.brain_timeout,
            )
        if provider.kind == KIND_RESPONSES:
            return ResponsesClient(
                provider.base_url, key, pool=self.pool, name=provider.id,
                settings=self.settings, timeout=self.settings.brain_timeout,
            )
        if provider.kind == KIND_OPENCODE:
            return OpenCodeTextClient(
                self.opencode, provider.opencode_provider, self.settings.opencode_dir
            )
        return OpenCodeGoClient(
            provider.base_url, key, "", timeout=self.settings.brain_timeout,
            pool=self.pool, settings=self.settings, fallback_model="",
            chat_path=provider.chat_path, name=provider.id, key_required=bool(provider.secret),
        )

    # -- roles ------------------------------------------------------------

    def choice(self, role: str):
        return resolve_choice(role, self.config.role_settings(), role_defaults(self.settings))

    def candidates(self, role: str, *, model: str = "", needs_tools: bool | None = None) -> list:
        choice = self.choice(role)
        if model:
            # A model picked for one chat wins; the role's fallbacks still hold.
            choice = type(choice)(model, choice.effort, choice.max_tokens, choice.fallback)
        if needs_tools is None:
            needs_tools = ROLES[role].needs_tools if role in ROLES else False
        return plan_candidates(
            choice,
            self.providers(),
            default_provider=DEFAULT_PROVIDER,
            usable=self.usable,
            needs_tools=needs_tools,
            allow_paid_fallback=self.config.allow_paid_fallback,
        )

    def available(self, role: str = "dialogue") -> bool:
        return bool(self.candidates(role))

    def configured(self, role: str) -> bool:
        """Whether the user picked a model for this role itself."""
        return bool((self.config.role_settings().get(role) or {}).get("model"))

    def endpoint(self, role: str):
        """``(base_url, key, model)`` for speech roles the user set up."""
        if not self.configured(role):
            return None
        for candidate in self.candidates(role, needs_tools=False):
            provider = candidate.provider
            if provider.kind not in (KIND_OPENAI, KIND_RESPONSES):
                continue
            key = self.secrets.get(provider.secret) if provider.secret else ""
            return provider.base_url, key, candidate.ref.model
        return None

    def describe_image(self, content: bytes, mime: str) -> str:
        """What is on a picture, when a vision model was chosen; else ``""``."""
        if not self.configured("vision"):
            return ""
        url = f"data:{mime or 'image/jpeg'};base64,{base64.b64encode(content).decode()}"
        parts = [
            {"type": "text", "text": "Опиши, что на изображении, и перепиши видимый текст."},
            {"type": "image_url", "image_url": {"url": url}},
        ]
        return self.role("vision").chat([{"role": "user", "content": parts}])[:4000]

    def agent_override(self):
        """The model for OpenCode tasks, as OpenCode names it, or ``None``."""
        if not self.configured("agent"):
            return None
        settled = self.config.role_settings()["agent"]
        parts = str(settled["model"]).split("/")
        if len(parts) < 2:
            parts = [DEFAULT_PROVIDER, *parts]
        provider = self.providers().get(parts[0])
        if provider is not None and provider.kind == KIND_OPENCODE:
            parts[0] = provider.opencode_provider
        effort = settled.get("effort") or ""
        return "/".join([*parts[:2], effort] if effort else parts[:2])

    # -- money ------------------------------------------------------------

    def price(self, provider_id: str, model: str):
        manual = (self.config.get("models.prices", {}) or {}).get(f"{provider_id}/{model}")
        if manual:
            return tuple(manual)
        for info in self.catalog(provider_id):
            if info.id == model and info.input_price is not None:
                return (info.input_price, info.output_price)
        return None

    def day_start(self) -> float:
        now = self.clock()
        return now - now % 86400

    def totals_today(self) -> UsageTotals:
        if self.usage is None:
            return UsageTotals()
        return UsageTotals(**self.usage.totals_since(self.day_start()))

    def budget_reason(self, *, background: bool, paid: bool = False) -> str:
        budget = Budget(
            background_tokens_day=int(self.config.limit("background_tokens_day")),
            cost_usd_day=float(self.config.limit("cost_usd_day")),
        )
        return check_budget(budget, self.totals_today(), background=background, paid=paid)

    def _record(self, role, candidate, *, started, background, usage=None, error="", estimate=(0, 0)):
        if self.usage is None:
            return
        estimated = not usage
        usage = usage or {"input": estimate[0], "output": estimate[1], "cached": 0}
        cost = None
        if candidate.provider.billing == BILLING_PAID and not error:
            try:
                cost = cost_of(usage["input"], usage["output"], self.price(candidate.provider.id, candidate.ref.model))
            except Exception as exc:
                log("price lookup failed", type(exc).__name__)
        try:
            self.usage.add(
                role=role,
                provider=candidate.provider.id,
                model=candidate.ref.model,
                input_tokens=usage["input"],
                output_tokens=usage["output"],
                cached_tokens=usage.get("cached", 0),
                cost_usd=cost,
                ok=0 if error else 1,
                ms=int((self.clock() - started) * 1000),
                background=int(background),
                estimated=int(estimated),
                error=redact_text(error)[:200],
            )
        except Exception as exc:
            log("usage not recorded", type(exc).__name__)

    # -- the call -----------------------------------------------------------

    def complete(
        self,
        role: str,
        messages: list,
        *,
        tools=None,
        model: str = "",
        reasoning_effort=None,
        max_tokens=None,
        session_id=None,
        timeout=None,
        on_text=None,
        background: bool = False,
    ) -> dict:
        # Turns that follow a tool's result may use a cheaper model.
        if (
            role == "dialogue"
            and not model
            and messages
            and messages[-1].get("role") == "tool"
            and self.configured("tools")
        ):
            role = "tools"
        choice = self.choice(role)
        candidates = self.candidates(role, model=model, needs_tools=bool(tools) or None)
        if any(isinstance(m.get("content"), list) for m in messages):
            # An OpenCode session takes text only.
            candidates = [c for c in candidates if c.provider.kind != KIND_OPENCODE]
        if not candidates:
            raise NoModel(f"для роли «{role}» не настроена доступная модель")
        now = self.clock()
        fresh = [c for c in candidates if self._cooldown.get(c.ref.key, 0) <= now]
        candidates = fresh or candidates
        effort = reasoning_effort or choice.effort or None
        last_error: Exception | None = None
        for candidate in candidates:
            provider = candidate.provider
            reason = self.budget_reason(background=background, paid=provider.billing == BILLING_PAID)
            if reason:
                last_error = BudgetExceeded(reason)
                continue
            sent = messages
            if provider.kind in (KIND_OPENAI, KIND_OPENCODE):
                sent = plain_messages(messages, provider.id)
            started = self.clock()
            options = {
                "tools": tools,
                "model": candidate.ref.model,
                "reasoning_effort": None if effort == "none" else effort,
                "max_tokens": max_tokens or choice.max_tokens or self.settings.brain_max_tokens,
                "session_id": session_id,
                "timeout": timeout,
            }
            if on_text is not None:
                options["on_text"] = on_text
            try:
                reply = dict(self._client(provider).complete(sent, **options))
            except Exception as exc:
                last_error = exc
                self._record(
                    role, candidate, started=started, background=background,
                    error=f"{type(exc).__name__}: {exc}",
                )
                if error_status(exc) == 429 or isinstance(exc, CircuitOpenError):
                    wait = getattr(exc, "retry_after", None)
                    self._cooldown[candidate.ref.key] = self.clock() + (wait or COOLDOWN_SEC)
                log("model call failed", role, candidate.ref.key, type(exc).__name__)
                continue
            usage = reply.pop("_usage", None)
            self._record(
                role, candidate, started=started, background=background, usage=usage,
                estimate=(
                    _text_size(messages) // CHARS_PER_TOKEN,
                    _text_size([reply]) // CHARS_PER_TOKEN,
                ),
            )
            reply["_by"] = provider.id
            return reply
        assert last_error is not None
        raise last_error

    # -- catalog ------------------------------------------------------------

    def catalog(self, provider_id: str) -> list[ModelInfo]:
        cached = self.config.get(f"catalog.{provider_id}", []) or []
        return [ModelInfo.from_dict(item) for item in cached]

    def refresh_catalog(self, provider_id: str) -> list[ModelInfo]:
        provider = self.providers().get(provider_id)
        if provider is None:
            raise NoModel(f"нет провайдера «{provider_id}»")
        key = self.secrets.get(provider.secret) if provider.secret else ""
        if provider.secret and not key:
            raise NoModel(f"для «{provider_id}» не задан ключ")
        found = fetch_models(provider, key, pool=self.pool, opencode=self.opencode)
        self.config.set(
            f"catalog.{provider_id}", [info.as_dict() for info in found], actor="catalog"
        )
        return found

    def describe_providers(self) -> list[dict]:
        """For the management screens; never includes a key."""
        rows = []
        for provider in self.providers().values():
            rows.append(
                {
                    "id": provider.id,
                    "kind": provider.kind,
                    "billing": provider.billing,
                    "base_url": provider.base_url,
                    "enabled": provider.enabled,
                    "ready": self.usable(provider),
                    "secret": provider.secret,
                    "has_key": bool(provider.secret and self.secrets.has(provider.secret)),
                    "models": len(self.catalog(provider.id)),
                }
            )
        return rows

    def describe_roles(self) -> list[dict]:
        rows = []
        settings = self.config.role_settings()
        for name, role in ROLES.items():
            candidates = self.candidates(name, needs_tools=False)
            choice = self.choice(name)
            rows.append(
                {
                    "role": name,
                    "title_ru": role.title_ru,
                    "title_en": role.title_en,
                    "own": settings.get(name, {}),
                    "model": choice.model,
                    "effort": choice.effort,
                    "fallback": list(choice.fallback),
                    "ready": bool(candidates),
                }
            )
        return rows
