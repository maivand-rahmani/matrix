"""What a provider and a model are, independently of how they are called."""

from __future__ import annotations

from dataclasses import asdict, dataclass

# How the provider is spoken to.
KIND_OPENAI = "openai"  # OpenAI-compatible Chat Completions
KIND_RESPONSES = "responses"  # OpenAI Responses API
KIND_ANTHROPIC = "anthropic"  # Anthropic Messages API
KIND_OPENCODE = "opencode"  # an OpenCode server, which holds the login itself
KINDS = (KIND_OPENAI, KIND_RESPONSES, KIND_ANTHROPIC, KIND_OPENCODE)

# How its use is paid for.
BILLING_SUBSCRIPTION = "subscription"
BILLING_PAID = "paid"
BILLING_LOCAL = "local"
BILLING_FREE = "free"
BILLINGS = (BILLING_SUBSCRIPTION, BILLING_PAID, BILLING_LOCAL, BILLING_FREE)


@dataclass(frozen=True)
class Provider:
    id: str
    kind: str
    base_url: str = ""
    billing: str = BILLING_PAID
    secret: str = ""  # name of the stored key; "" when none is needed
    chat_path: str = "/chat/completions"
    models_path: str = "/models"
    opencode_provider: str = ""  # providerID inside OpenCode
    enabled: bool = True
    origin: str = "builtin"  # builtin | user | extension

    @property
    def supports_tools(self) -> bool:
        """An OpenCode session runs its own tools; ours cannot be passed in."""
        return self.kind != KIND_OPENCODE

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str

    @property
    def key(self) -> str:
        return f"{self.provider}/{self.model}" if self.model else self.provider


def parse_ref(text: str, known_providers, default_provider: str) -> ModelRef | None:
    """``"provider/model"``; a bare model id belongs to the default provider.

    Model ids may contain slashes themselves (``openrouter/meta/llama``), so
    only the first part is a provider, and only when it is one we know.
    """
    value = str(text or "").strip()
    if not value:
        return None
    head, slash, tail = value.partition("/")
    if slash and head in known_providers and tail:
        return ModelRef(head, tail)
    return ModelRef(default_provider, value)


@dataclass(frozen=True)
class ModelInfo:
    """What is known about one model; ``None`` means nobody said."""

    id: str
    provider: str = ""
    context_window: int = 0
    tools: bool | None = None
    vision: bool | None = None
    reasoning: bool | None = None
    input_price: float | None = None  # USD per million tokens
    output_price: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ModelInfo":
        known = {name: data[name] for name in cls.__dataclass_fields__ if name in data}
        return cls(**known)
