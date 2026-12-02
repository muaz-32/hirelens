"""Per-report trace: one row per pipeline step."""

from __future__ import annotations

import time
from contextlib import contextmanager
from collections.abc import Iterator

from .llm.base import LLMResponse
from .schemas import Trace, TraceStep, TraceTotals


class Tracer:
    def __init__(self) -> None:
        self.steps: list[TraceStep] = []

    @contextmanager
    def step(self, name: str, kind: str, note: str = "") -> Iterator[TraceStep]:
        row = TraceStep(name=name, kind=kind, note=note)  # type: ignore[arg-type]
        t0 = time.perf_counter()
        try:
            yield row
        finally:
            row.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
            self.steps.append(row)

    @staticmethod
    def record_llm(row: TraceStep, calls: list[LLMResponse], retries: int = 0, repairs: int = 0) -> None:
        row.kind = "llm"
        if not calls:
            return
        row.provider = calls[-1].provider
        row.model = calls[-1].model
        row.input_tokens = sum(c.input_tokens for c in calls)
        row.output_tokens = sum(c.output_tokens for c in calls)
        costs = [c.cost_usd for c in calls]
        row.cost_usd = None if any(c is None for c in costs) else round(sum(costs), 6)  # type: ignore[arg-type]
        row.retries, row.repairs = retries, repairs
        row.fallbacks = list(dict.fromkeys(f for c in calls for f in c.fallbacks))

    def build(self) -> Trace:
        llm = [s for s in self.steps if s.kind == "llm"]
        return Trace(
            steps=self.steps,
            totals=TraceTotals(
                latency_ms=round(sum(s.latency_ms for s in self.steps), 1),
                cost_usd=round(sum(s.cost_usd or 0 for s in llm), 6),
                cost_complete=all(s.cost_usd is not None for s in llm),
                llm_calls=sum(1 + s.retries for s in llm),
                llm_calls_avoided=sum(1 for s in self.steps if s.llm_avoided or s.cached),
                input_tokens=sum(s.input_tokens for s in llm),
                output_tokens=sum(s.output_tokens for s in llm),
                retries=sum(s.retries for s in llm),
                repairs=sum(s.repairs for s in llm),
            ),
        )
