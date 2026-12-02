from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float | None
    fallbacks: list[str] = field(default_factory=list)  # e.g. ["groq: HTTP 429"]


class ProviderError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class Provider(Protocol):
    name: str

    def complete(
        self,
        *,
        step: str,
        model: str,
        messages: list[dict],
        json_schema: dict | None,
        schema_name: str,
        max_tokens: int,
    ) -> LLMResponse: ...


def estimate_tokens(text: str) -> int:
    """~4 characters per token for English; used only by the mock provider."""
    return max(1, (len(text) + 3) // 4)
