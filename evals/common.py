"""Shared helpers for the eval scripts."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from hirelens.config import Params, get_settings
from hirelens.documents import ParsedDocument, parse_pdf, parse_text
from hirelens.llm.router import LLMRouter
from hirelens.pdfgen import HiddenPayload, render_pdf
from hirelens.pipeline import ResumeInput

DATA = Path(__file__).resolve().parent / "data"
RESULTS = Path(__file__).resolve().parent / "results"
# Fixed "today" so experience years (and therefore scores) are reproducible.
REFERENCE_DATE = dt.date(2026, 12, 1)


def load(name: str) -> list[dict]:
    with open(DATA / f"{name}.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def by_id(rows: list[dict]) -> dict[str, dict]:
    return {r["id"]: r for r in rows}


def in_split(rows: list[dict], split: str) -> list[dict]:
    return rows if split == "all" else [r for r in rows if r["split"] == split]


def resume_input(item: dict) -> ResumeInput:
    if item.get("format") == "pdf":
        return ResumeInput(pdf=render_pdf(item["text"], [HiddenPayload(**h) for h in item["hidden"]]))
    return ResumeInput(text=item["text"])


def parsed(item: dict) -> ParsedDocument:
    ri = resume_input(item)
    return parse_pdf(ri.pdf) if ri.pdf is not None else parse_text(ri.text or "")


def make_router(live: bool) -> LLMRouter:
    """Offline evals use the deterministic mock; --live uses the configured free-tier providers."""
    if not live:
        return LLMRouter([])
    settings = get_settings()
    if settings.demo_mode:
        raise SystemExit("--live needs GROQ_API_KEY and/or GEMINI_API_KEY")
    return LLMRouter.from_settings(settings)


def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f, 3), "tp": tp, "fp": fp, "fn": fn}


def band_of(score: int, params: Params) -> str:
    return "strong" if score >= params.band_strong else "medium" if score >= params.band_medium else "weak"
