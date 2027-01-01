"""What the provider clients share: JSON over the pool, retries, a breaker."""

from __future__ import annotations

import json
import time

from ...core.safety.redaction import redact_text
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

USER_AGENT = "matrix-alice/2.0"


class JsonApi:
    def __init__(
        self,
        base_url,
        *,
        name,
        pool=None,
        timeout=90.0,
        settings=None,
        sleep=None,
        clock=None,
    ):
        self.base_url = str(base_url or "").rstrip("/")
        self.name = name
        self.timeout = timeout
        self.pool = pool or HttpConnectionPool(default_timeout=timeout)
        self.retry_policy = retry_policy_from_settings(settings)
        self.breaker = circuit_breaker_from_settings(settings, clock=clock, name=name)
        self._sleep = sleep or time.sleep

    def headers(self) -> dict:
        return {}

    @property
    def circuit_state(self):
        return self.breaker.state

    def _call(self, method, path, payload, headers, timeout, stream=None):
        all_headers = {"User-Agent": USER_AGENT, **self.headers(), **(headers or {})}
        if payload is not None:
            all_headers["Content-Type"] = "application/json"

        def attempt():
            if not self.breaker.allow():
                raise CircuitOpenError(
                    f"{self.name} circuit breaker is open", provider=self.name
                )
            try:
                options = {"headers": all_headers, "body": payload, "timeout": timeout or self.timeout}
                url = self.base_url + path
                if stream is None:
                    response = self.pool.request(method, url, **options)
                else:
                    response = self.pool.stream(method, url, stream.feed, **options)
                if response.status != 200:
                    raise HttpStatusError(
                        f"{self.name} HTTP {response.status}: "
                        f"{redact_text(response.text[:300])}",
                        status=response.status,
                        retry_after=(response.headers or {}).get("retry-after"),
                    )
                data = stream.result() if stream is not None else response.json()
            except Exception as exc:
                if is_transient_error(exc):
                    self.breaker.record_failure(exc)
                else:
                    self.breaker.record_success()
                raise
            self.breaker.record_success()
            return data

        # A stream that already showed text is not replayed by the retry.
        if stream is not None:
            return attempt()
        return retry_call(attempt, policy=self.retry_policy, sleep=self._sleep)

    def get(self, path, *, timeout=20.0, headers=None):
        return self._call("GET", path, None, headers, timeout)

    def post(self, path, body, *, timeout=None, headers=None, stream=None):
        payload = json.dumps(body, ensure_ascii=False).encode()
        return self._call("POST", path, payload, headers, timeout, stream)

    def post_optional(self, path, body, *, optional=(), headers=None, timeout=None, stream=None):
        """Post; a model that rejects an optional field is asked without it."""
        if stream is not None:
            body = dict(body, stream=True)
        try:
            return self.post(path, body, headers=headers, timeout=timeout, stream=stream)
        except Exception as exc:
            present = [key for key in optional if key in body]
            if error_status(exc) != 400 or not present:
                raise
            log(self.name, "rejected a request, retrying without", ",".join(present))
            slim = {k: v for k, v in body.items() if k not in present}
            slim_headers = {k: v for k, v in (headers or {}).items() if k != "anthropic-beta"}
            return self.post(path, slim, headers=slim_headers, timeout=timeout, stream=stream)
