"""Provider chain with fallback and a global daily call budget.

Order: Groq -> Gemini -> deterministic mock. Any provider error (429, 5xx, timeout, auth)
moves on to the next provider and is recorded, so the trace shows exactly what happened.
The mock is always last, so the public demo degrades to demo mode instead of erroring.
"""

from __future__ import annotations

import datetime as dt
import threading

from ..config import Settings
from .base import LLMResponse, Provider, ProviderError
from .mock import MockProvider
from .openai_compat import OpenAICompatProvider
from .pricing import STEP_MODELS


class DailyBudget:
    """Global cap on real LLM calls per UTC day, to stay inside free-tier quotas."""

    def __init__(self, limit: int) -> None:
        self.limit, self.used, self.day = limit, 0, dt.datetime.now(dt.UTC).date()
        self._lock = threading.Lock()

    def try_consume(self) -> bool:
        with self._lock:
            today = dt.datetime.now(dt.UTC).date()
            if today != self.day:
                self.day, self.used = today, 0
            if self.used >= self.limit:
                return False
            self.used += 1
            return True

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self.limit - self.used)


class LLMRouter:
    def __init__(self, providers: list[Provider], budget: DailyBudget | None = None) -> None:
        self.providers = providers
        self.budget = budget
        self.mock = MockProvider()

    @classmethod
    def from_settings(cls, settings: Settings, budget: DailyBudget | None = None) -> "LLMRouter":
        providers: list[Provider] = []
        if not settings.demo_mode:
            if settings.groq_api_key:
                providers.append(OpenAICompatProvider("groq", settings.groq_api_key))
            if settings.gemini_api_key:
                providers.append(OpenAICompatProvider("gemini", settings.gemini_api_key))
        return cls(providers, budget)

    @property
    def is_demo(self) -> bool:
        return not self.providers

    def call(
        self,
        step: str,
        messages: list[dict],
        json_schema: dict | None,
        schema_name: str,
        max_tokens: int,
        *,
        mock_only: bool = False,
        fallbacks: list[str] | None = None,
    ) -> LLMResponse:
        fallbacks = list(fallbacks or [])
        for provider in [] if mock_only else self.providers:
            if self.budget is not None and not self.budget.try_consume():
                fallbacks.append("daily LLM budget exhausted")
                break
            model = STEP_MODELS[provider.name][step]
            try:
                resp = provider.complete(
                    step=step, model=model, messages=messages, json_schema=json_schema, schema_name=schema_name, max_tokens=max_tokens
                )
                resp.fallbacks = fallbacks
                return resp
            except ProviderError as exc:
                fallbacks.append(str(exc))
        resp = self.mock.complete(
            step=step, model=STEP_MODELS["mock"][step], messages=messages, json_schema=json_schema, schema_name=schema_name, max_tokens=max_tokens
        )
        resp.fallbacks = fallbacks
        return resp
