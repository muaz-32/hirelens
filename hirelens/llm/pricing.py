"""Model routing per pipeline step, and list prices.

Model IDs and prices were checked against the providers' docs on 2026-12-03:
  * Groq:   https://console.groq.com/docs/models  (prices are listed on the models page)
            https://console.groq.com/docs/deprecations  (llama-3.1-8b-instant was shut down for
            free/developer accounts on 2026-08-16, although the models page still lists it for
            enterprise; its replacement is openai/gpt-oss-20b)
  * Gemini: https://ai.google.dev/gemini-api/docs/pricing  (now served from aistudio.google.com/docs)

Everything here runs on the providers' *free* tiers; the prices are the paid-tier list prices,
shown in the trace so a reader can see what the same report would cost at scale.
"""

from __future__ import annotations

# USD per 1M tokens: (input, output). None means the provider publishes no list price.
PRICES: dict[str, tuple[float, float] | None] = {
    "groq:openai/gpt-oss-20b": (0.17, 0.36),
    "groq:openai/gpt-oss-120b": (0.33, 0.71),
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
        "classify": "openai/gpt-oss-20b",
        "extract_job": "openai/gpt-oss-20b",
        "extract_resume": "openai/gpt-oss-20b",
        "bullets": "openai/gpt-oss-120b",
        "naive_judge": "openai/gpt-oss-20b",
    },
    "gemini": {step: "gemini-3.5-flash-lite" for step in ("classify", "extract_job", "extract_resume", "bullets", "naive_judge")},
    "mock": {step: "mock-deterministic" for step in ("classify", "extract_job", "extract_resume", "bullets", "naive_judge")},
}

# Models that accept response_format={"type": "json_schema", "json_schema": {..., "strict": true}}.
STRICT_SCHEMA_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}

# Reasoning models: ask for little reasoning and don't return it. Reasoning tokens use up
# max_tokens and the free tier's tokens-per-minute limit, and these steps don't need much.
REASONING_PARAMS: dict[str, dict] = {
    "groq:openai/gpt-oss-20b": {"reasoning_effort": "low", "include_reasoning": False},
    "groq:openai/gpt-oss-120b": {"reasoning_effort": "low", "include_reasoning": False},
}


def cost_usd(provider: str, model: str, input_tokens: int, output_tokens: int) -> float | None:
    price = PRICES.get(f"{provider}:{model}")
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000
