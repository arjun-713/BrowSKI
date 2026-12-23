"""Bounded OpenAI transport for General: accounting, budget and outage recovery."""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

import httpx

_FATAL_MESSAGES = {
    401: "OpenAI rejected the API key (HTTP 401). Check the key in Settings.",
    403: "OpenAI refused this key or model (HTTP 403). Check the project's permissions.",
    404: "OpenAI does not offer this model to the key (HTTP 404). Check the model in Settings.",
}
_NO_CREDIT = (
    "The OpenAI account has no remaining quota (HTTP 429). Add credit, then run the task again."
)


@dataclass(frozen=True)
class ProviderFailure:
    summary: str
    # Rate limits, server errors and lost connections usually clear by themselves.
    transient: bool


def classify_failure(status: int, body: bytes) -> ProviderFailure:
    if status in _FATAL_MESSAGES:
        return ProviderFailure(_FATAL_MESSAGES[status], transient=False)
    if status == 429 and _error_code(body) == "insufficient_quota":
        return ProviderFailure(_NO_CREDIT, transient=False)
    return ProviderFailure(
        f"OpenAI HTTP {status}", transient=status in {408, 409, 429} or status >= 500
    )


def _error_code(body: bytes) -> str | None:
    payload = _json_object(body)
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    details = cast(dict[str, object], error)
    code = details.get("code") or details.get("type")
    return code if isinstance(code, str) else None


def _json_object(body: bytes) -> dict[str, Any]:
    try:
        value = json.loads(body)
    except ValueError:
        return {}
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


class InferenceMeter:
    """Counts every HTTP attempt, including judge, extraction and compaction."""

    def __init__(self, max_calls: int, emit: Callable[..., Awaitable[None]]) -> None:
        self.max_calls = max_calls
        self.calls = 0
        self.errors = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.latencies: list[float] = []
        self.failure: ProviderFailure | None = None
        self.budget_exhausted = False
        self._emit = emit

    @property
    def remaining_calls(self) -> int:
        return self.max_calls - self.calls

    async def before_request(self, request: httpx.Request) -> None:
        if request.url.host != "api.openai.com" or request.url.scheme != "https":
            raise RuntimeError("Blocked unexpected inference destination.")
        if self.calls >= self.max_calls:
            self.budget_exhausted = True
            raise RuntimeError("Explicit hosted inference call budget exhausted.")
        self.calls += 1
        await self._emit("inference_started", label="Thinking…")

    async def finished(self, latency_ms: float, response: httpx.Response | Exception) -> None:
        self.latencies.append(latency_ms)
        if isinstance(response, Exception):
            self.failure = ProviderFailure(f"OpenAI {type(response).__name__}", transient=True)
        elif response.status_code >= 300:
            self.failure = classify_failure(response.status_code, response.content)
        else:
            self.failure = None
            self._count_tokens(response.content)
        if self.failure is not None:
            self.errors += 1
        await self._emit(
            "provider_failed" if self.failure else "inference_finished",
            latency_ms=latency_ms,
            label="Inference failed" if self.failure else "Finished thinking",
        )

    def _count_tokens(self, body: bytes) -> None:
        usage = _json_object(body).get("usage")
        if not isinstance(usage, dict):
            return
        counts = cast(dict[str, object], usage)
        prompt, completion = counts.get("prompt_tokens"), counts.get("completion_tokens")
        self.input_tokens += prompt if isinstance(prompt, int) else 0
        self.output_tokens += completion if isinstance(completion, int) else 0


class MeteredTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, meter: InferenceMeter) -> None:
        self._inner = inner
        self._meter = meter

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        started = time.perf_counter()
        try:
            response = await self._inner.handle_async_request(request)
            await response.aread()
        except Exception as error:
            await self._meter.finished((time.perf_counter() - started) * 1000, error)
            raise
        await self._meter.finished((time.perf_counter() - started) * 1000, response)
        return response

    async def aclose(self) -> None:
        await self._inner.aclose()
