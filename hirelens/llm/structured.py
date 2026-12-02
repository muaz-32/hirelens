"""Structured output: ask for JSON, validate with Pydantic, repair locally, else retry.

1. Parse the reply as JSON and validate it against the step's Pydantic model, plus an optional
   semantic validator (e.g. "rewritten bullets must not invent skills").
2. If that fails, try a cheap local repair (strip markdown fences, cut to the outermost
   object, drop trailing commas, fix Python literals). No extra LLM call.
3. If that fails too, send the validation error back to the model and ask again, up to
   `max_retries` times.

Repairs and retries are counted and shown in the trace.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from .base import LLMResponse
from .router import LLMRouter

T = TypeVar("T", bound=BaseModel)

_DROP_KEYS = {"title", "default", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "exclusiveMinimum", "exclusiveMaximum"}


def strict_schema(model: type[BaseModel]) -> dict:
    """Pydantic JSON schema -> the subset accepted by strict JSON-schema decoding:
    refs inlined, every property required, no additional properties, no numeric/length bounds
    (those are still enforced locally by Pydantic)."""
    raw = model.model_json_schema()
    defs = raw.pop("$defs", {})

    def walk(node):  # noqa: ANN001, ANN202
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            # Drop schema *keywords* such as "title", but never a property that happens to share
            # the name (JobExtraction has a real "title" field).
            out = {k: ({pk: walk(pv) for pk, pv in v.items()} if k == "properties" else walk(v)) for k, v in node.items() if k not in _DROP_KEYS}
            if out.get("type") == "object" and "properties" in out:
                out["required"] = list(out["properties"])
                out["additionalProperties"] = False
            return out
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(raw)


def repair_json(text: str) -> str | None:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.IGNORECASE)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end <= start:
        return None
    t = t[start : end + 1]
    t = re.sub(r",\s*([}\]])", r"\1", t)
    t = re.sub(r"\bTrue\b", "true", re.sub(r"\bFalse\b", "false", re.sub(r"\bNone\b", "null", t)))
    return t


class StructuredOutputError(Exception):
    def __init__(self, message: str, calls: list[LLMResponse], retries: int, repairs: int) -> None:
        super().__init__(message)
        self.calls, self.retries, self.repairs = calls, retries, repairs


@dataclass
class StructuredResult(Generic[T]):
    value: T
    calls: list[LLMResponse] = field(default_factory=list)
    retries: int = 0
    repairs: int = 0


def call_structured(
    router: LLMRouter,
    step: str,
    system: str,
    user: str,
    model: type[T],
    *,
    max_tokens: int = 1500,
    validate: Callable[[T], None] | None = None,
    max_retries: int = 2,
) -> StructuredResult[T]:
    schema = strict_schema(model)
    messages = [
        {"role": "system", "content": f"{system}\n\nReply with a single JSON object matching this JSON schema:\n{json.dumps(schema)}"},
        {"role": "user", "content": user},
    ]
    calls: list[LLMResponse] = []
    retries = repairs = 0
    last_error = ""

    def attempt_all(msgs: list[dict], mock_only: bool, fallbacks: list[str] | None = None) -> T | None:
        nonlocal retries, repairs, last_error
        for attempt in range(max_retries + 1):
            resp = router.call(step, msgs, schema, model.__name__, max_tokens, mock_only=mock_only, fallbacks=fallbacks)
            calls.append(resp)
            candidates = [(resp.text, False)]
            fixed = repair_json(resp.text)
            if fixed is not None and fixed != resp.text:
                candidates.append((fixed, True))
            for text, is_repair in candidates:
                try:
                    value = model.model_validate_json(text)
                    if validate:
                        validate(value)
                except (ValidationError, ValueError) as exc:
                    last_error = _short_error(exc)
                    continue
                repairs += int(is_repair)
                return value
            if attempt < max_retries:
                retries += 1
                msgs = msgs + [
                    {"role": "assistant", "content": resp.text[:4000]},
                    {"role": "user", "content": f"Your previous output was invalid: {last_error}\nReply with only the corrected JSON object."},
                ]
        return None

    if (value := attempt_all(messages, mock_only=False)) is not None:
        return StructuredResult(value, calls, retries, repairs)
    if not router.is_demo and any(c.provider != "mock" for c in calls):
        # A real model kept producing invalid output. Degrade to the offline model (as for a
        # 429) rather than fail the whole report; the trace records why.
        note = [f"{calls[-1].provider}: invalid output after {max_retries} retries ({last_error[:80]})"]
        if (value := attempt_all(messages, mock_only=True, fallbacks=note)) is not None:
            return StructuredResult(value, calls, retries, repairs)
    raise StructuredOutputError(f"{step}: no valid output after {max_retries} retries ({last_error})", calls, retries, repairs)


def _short_error(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        parts = [f"{'.'.join(map(str, e['loc'])) or 'root'}: {e['msg']}" for e in exc.errors()[:5]]
        return "; ".join(parts)
    return str(exc)[:300]
