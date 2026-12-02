"""Model routing per pipeline step, and list prices.

Model IDs and prices were checked against the providers' docs on 2026-12-01:
  * Groq:   https://console.groq.com/docs/models  (prices are listed on the models page)
  * Gemini: https://ai.google.dev/gemini-api/docs/pricing  (now served from aistudio.google.com/docs)

Everything here runs on the providers' *free* tiers; the prices are the paid-tier list prices,
shown in the trace so a reader can see what the same report would cost at scale.
"""

from __future__ import annotations

# USD per 1M tokens: (input, output). None means the provider publishes no list price.
PRICES: dict[str, tuple[float, float] | None] = {
    "groq:openai/gpt-oss-20b": (0.17, 0.36),
    "groq:openai/gpt-oss-120b": (0.33, 0.71),
    "groq:llama-3.1-8b-instant": None,  # models page says "Contact sales" (no public list price)
    "gemini:gemini-3.5-flash-lite": (0.30, 2.50),
    "mock:mock-deterministic": (0.0, 0.0),
}

# Which model each step uses on each provider.
#   classify     - borderline prompt-injection cases only (small and fast is enough)
#   extract_*    - structured extraction (gpt-oss supports strict JSON-schema decoding on Groq)
#   bullets      - the only open-ended writing step, so it gets the largest model
#   naive_judge  - the deliberately *unprotected* single-prompt baseline shown for comparison
STEP_MODELS: dict[str, dict[str, str]] = {
    "groq": {
        "classify": "llama-3.1-8b-instant",
        "extract_job": "openai/gpt-oss-20b",
        "extract_resume": "openai/gpt-oss-20b",
        "bullets": "openai/gpt-oss-120b",
        "naive_judge": "llama-3.1-8b-instant",
    },
    "gemini": {step: "gemini-3.5-flash-lite" for step in ("classify", "extract_job", "extract_resume", "bullets", "naive_judge")},
    "mock": {step: "mock-deterministic" for step in ("classify", "extract_job", "extract_resume", "bullets", "naive_judge")},
}

# Models that accept response_format={"type": "json_schema", "json_schema": {..., "strict": true}}.
STRICT_SCHEMA_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}


def cost_usd(provider: str, model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICES.get(f"{provider}:{model}")
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000
