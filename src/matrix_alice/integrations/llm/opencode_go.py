"""Direct OpenCode Go chat-completions client for simple questions."""

from __future__ import annotations

import json
import time

from ...observability import log
from ..http import HttpConnectionPool
from .resilience import (
    CircuitOpenError,
    HttpStatusError,
    circuit_breaker_from_settings,
    error_status,
    is_transient_error,
    retry_call,
    retry_policy_from_settings,
)
from .stream import CompletionStream


def chat_usage(usage: dict) -> dict:
    """The token counts of a Chat Completions answer."""
    details = usage.get("prompt_tokens_details") or {}
    return {
        "input": int(usage.get("prompt_tokens") or 0),
        "output": int(usage.get("completion_tokens") or 0),
        "cached": int(details.get("cached_tokens") or 0),
    }


class OpenCodeGoClient:
    """Minimal OpenAI-compatible client for the OpenCode Go subscription."""

    def __init__(
        self,
        base_url,
        api_key,
        model,
        timeout=30.0,
        max_tokens=600,
        pool=None,
        retry_attempts=None,
        retry_backoff_seconds=None,
        circuit_failure_threshold=None,
        circuit_recovery_seconds=None,
        fallback_model=None,
        settings=None,
        sleep=None,
        clock=None,
        chat_path="/openai/v1/chat/completions",
        name="opencode-go",
        key_required=True,
    ):
        self.base_url = base_url.rstrip("/")
        self.chat_path = chat_path
        self.name = name
        self.key_required = key_required
        self.api_key = (api_key or "").strip()
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.pool = pool or HttpConnectionPool(default_timeout=timeout)
        self.settings = settings
        if fallback_model is None and settings is not None:
            fallback_model = getattr(settings, "direct_fallback_model", "")
        self.fallback_model = str(fallback_model or "").strip()
        self.retry_policy = retry_policy_from_settings(
            settings,
            max_attempts=retry_attempts,
            base_delay=retry_backoff_seconds,
        )
        self.breaker = circuit_breaker_from_settings(
            settings,
            failure_threshold=circuit_failure_threshold,
            recovery_timeout=circuit_recovery_seconds,
            clock=clock,
            name=name,
        )
        self.circuit_breaker = self.breaker
        self.retry_attempts = self.retry_policy.max_attempts
        self.retry_backoff_seconds = self.retry_policy.base_delay
        self.circuit_failure_threshold = self.breaker.failure_threshold
        self.circuit_recovery_seconds = self.breaker.recovery_timeout
        self._sleep = sleep or time.sleep

    @property
    def available(self):
        return bool(self.api_key) or not self.key_required

    @property
    def circuit_state(self):
        return self.breaker.state

    def model_candidates(self, model=None):
        """Return the primary model followed by the configured fallback."""
        primary = model or self.model
        candidates = [primary]
        if self.fallback_model and self.fallback_model != primary:
            candidates.append(self.fallback_model)
        return candidates

    def provider_state(self):
        """Return provider health/circuit/retry/fallback information."""
        circuit = self.breaker.snapshot()
        return {
            "provider": self.name,
            "base_url": self.base_url,
            "state": circuit["state"],
            "healthy": bool(self.available) and circuit["state"] != "open",
            "available": bool(self.available),
            "model": self.model,
            "fallback_model": self.fallback_model,
            "circuit": circuit,
            "retry": self.retry_policy.snapshot(),
        }

    def health(self):
        return self.provider_state()

    @staticmethod
    def _can_fallback(exc) -> bool:
        if isinstance(exc, CircuitOpenError):
            return False
        # Bad credentials/forbidden won't be fixed by another model.
        if error_status(exc) in (401, 403):
            return False
        return True

    def _chat_with_model(
        self,
        target_model,
        messages,
        session_id=None,
        timeout=None,
        reasoning_effort=None,
    ):
        message = self._request_message(
            target_model,
            messages,
            session_id=session_id,
            timeout=timeout,
            reasoning_effort=reasoning_effort,
        )
        return self._content_text(message.get("content"))

    @staticmethod
    def _content_text(content) -> str:
        if isinstance(content, list):
            parts = [
                part.get("text", "") for part in content if isinstance(part, dict)
            ]
            content = " ".join(p for p in parts if p)
        return (content or "").strip()

    def complete(
        self,
        messages,
        *,
        tools=None,
        model=None,
        reasoning_effort=None,
        max_tokens=None,
        session_id=None,
        timeout=None,
        on_text=None,
    ) -> dict:
        """Return one assistant message, which may ask for tool calls.

        ``on_text`` gets the answer so far while the model is writing it.
        """
        if not self.available:
            raise RuntimeError("OpenCode Go API key is not configured")
        request = {
            "session_id": session_id,
            "timeout": timeout,
            "reasoning_effort": reasoning_effort,
            "tools": tools,
            "max_tokens": max_tokens,
        }
        try:
            message = self._request_message(
                model or self.model, messages, on_text=on_text, **request
            )
        except Exception as exc:
            if on_text is None or error_status(exc) != 400:
                raise
            log("model refused streaming, asking again without it")
            message = self._request_message(model or self.model, messages, **request)
        reply = {
            "role": "assistant",
            "content": self._content_text(message.get("content")),
        }
        # Some reasoning models need their reasoning sent back with tool results.
        for key in ("tool_calls", "reasoning_content", "_usage"):
            if message.get(key):
                reply[key] = message[key]
        return reply

    def _request_message(
        self,
        target_model,
        messages,
        session_id=None,
        timeout=None,
        reasoning_effort=None,
        tools=None,
        max_tokens=None,
        on_text=None,
    ) -> dict:
        body = {
            "model": target_model,
            "messages": messages,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if tools:
            body["tools"] = tools
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        if on_text is not None:
            body["stream"] = True
        headers = {
            "Content-Type": "application/json",
            # OpenCode asks non-OpenCode clients to identify themselves clearly.
            "User-Agent": "matrix-alice/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if session_id:
            headers["x-opencode-session"] = session_id
        payload = json.dumps(body, ensure_ascii=False).encode()

        def attempt():
            if not self.breaker.allow():
                raise CircuitOpenError(
                    f"{self.name} circuit breaker is open",
                    provider=self.name,
                )
            try:
                url = self.base_url + self.chat_path
                options = {
                    "headers": headers,
                    "body": payload,
                    "timeout": timeout or self.timeout,
                }
                if on_text is None:
                    stream = None
                    resp = self.pool.request("POST", url, **options)
                else:
                    stream = CompletionStream(on_text)
                    resp = self.pool.stream("POST", url, stream.feed, **options)
                if resp.status != 200:
                    raise HttpStatusError(
                        f"{self.name} HTTP {resp.status}: {resp.text[:200]}",
                        status=resp.status,
                        retry_after=(resp.headers or {}).get("retry-after"),
                    )
                try:
                    if stream is None:
                        payload_out = resp.json()
                        message = payload_out["choices"][0]["message"]
                        usage = payload_out.get("usage")
                    else:
                        message = stream.message()
                        usage = stream.usage
                    if not isinstance(message, dict) or not (
                        "content" in message or message.get("tool_calls")
                    ):
                        raise ValueError("no content")
                    if isinstance(usage, dict):
                        message = dict(message, _usage=chat_usage(usage))
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise RuntimeError(
                        "unexpected OpenCode Go response"
                    ) from exc
            except Exception as exc:
                if is_transient_error(exc):
                    self.breaker.record_failure(exc)
                else:
                    # A non-transient response still proves the provider is up.
                    self.breaker.record_success()
                raise
            self.breaker.record_success()
            return message

        return retry_call(
            attempt,
            policy=self.retry_policy,
            sleep=self._sleep,
        )

    def chat(
        self,
        messages,
        session_id=None,
        timeout=None,
        model=None,
        reasoning_effort=None,
    ):
        """Return the assistant text for one chat-completions request."""
        if not self.api_key:
            raise RuntimeError("OpenCode Go API key is not configured")
        primary = model or self.model
        try:
            return self._chat_with_model(
                primary,
                messages,
                session_id=session_id,
                timeout=timeout,
                reasoning_effort=reasoning_effort,
            )
        except Exception as exc:
            fallback = self.fallback_model
            if (
                not fallback
                or fallback == primary
                or not self._can_fallback(exc)
                or self.breaker.state == "open"
            ):
                raise
            log("direct model fallback", primary, "->", fallback, repr(exc))
            try:
                return self._chat_with_model(
                    fallback,
                    messages,
                    session_id=session_id,
                    timeout=timeout,
                    reasoning_effort=reasoning_effort,
                )
            except Exception as fallback_exc:
                log("direct model fallback failed", fallback, repr(fallback_exc))
                raise
