"""One small client for both Groq and Gemini, via their OpenAI-compatible endpoints.

  Groq:   https://api.groq.com/openai/v1/chat/completions
  Gemini: https://generativelanguage.googleapis.com/v1beta/openai/chat/completions

No SDKs: a plain httpx call keeps dependencies small and makes the retry / fallback logic
explicit. JSON output is requested in the strongest form a model supports (strict JSON schema,
then JSON-object mode, then plain text). If a provider rejects a response_format with a 400,
the client remembers that and steps down, instead of failing the request.
"""

from __future__ import annotations

import threading
import time

import httpx

from .base import LLMResponse, ProviderError
from .pricing import STRICT_SCHEMA_MODELS, cost_usd

ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}

# 0 = strict json_schema, 1 = json_object, 2 = no response_format
_format_level: dict[str, int] = {}
_format_lock = threading.Lock()


class OpenAICompatProvider:
    def __init__(self, name: str, api_key: str, timeout: float = 45.0, client: httpx.Client | None = None) -> None:
        self.name = name
        self._base = ENDPOINTS[name]
        self._client = client or httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})

    def _response_format(self, model: str, json_schema: dict | None, schema_name: str) -> dict | None:
        if json_schema is None:
            return None
        key = f"{self.name}:{model}"
        level = _format_level.get(key, 0 if model in STRICT_SCHEMA_MODELS else 1)
        if level == 0:
            return {"type": "json_schema", "json_schema": {"name": schema_name, "strict": True, "schema": json_schema}}
        if level == 1:
            return {"type": "json_object"}
        return None

    def _step_down(self, model: str, json_schema: dict | None) -> bool:
        key = f"{self.name}:{model}"
        with _format_lock:
            level = _format_level.get(key, 0 if model in STRICT_SCHEMA_MODELS else 1)
            if json_schema is None or level >= 2:
                return False
            _format_level[key] = level + 1
            return True

    def complete(
        self,
        *,
        step: str,
        model: str,
        messages: list[dict],
        json_schema: dict | None,
        schema_name: str,
        max_tokens: int,
    ) -> LLMResponse:
        for _ in range(3):  # at most two response_format step-downs
            body: dict = {"model": model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
            fmt = self._response_format(model, json_schema, schema_name)
            if fmt:
                body["response_format"] = fmt
            t0 = time.perf_counter()
            try:
                r = self._client.post(f"{self._base}/chat/completions", json=body)
            except httpx.HTTPError as exc:
                raise ProviderError(f"{self.name}: {type(exc).__name__}") from exc
            latency = (time.perf_counter() - t0) * 1000
            if r.status_code == 400 and fmt and self._step_down(model, json_schema):
                continue
            if r.status_code >= 400:
                raise ProviderError(f"{self.name}: HTTP {r.status_code}", status=r.status_code)
            try:
                data = r.json()
                text = data["choices"][0]["message"].get("content") or ""
                usage = data.get("usage") or {}
            except (ValueError, KeyError, IndexError) as exc:
                raise ProviderError(f"{self.name}: malformed response") from exc
            tin, tout = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
            return LLMResponse(text, self.name, model, tin, tout, latency, cost_usd(self.name, model, tin, tout))
        raise ProviderError(f"{self.name}: response_format rejected")
