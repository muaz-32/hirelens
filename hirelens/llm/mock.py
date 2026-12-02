"""Deterministic offline stand-in for an LLM.

It lets the whole app, the test suite and the offline evals run with no API keys and no
network. It reads the same prompts the real models get and answers each step:

  extract_job / extract_resume  catalogue-based extraction (hirelens.rules_extract)
  classify                      a keyword heuristic over the borderline sentences
  bullets                       template rewrites that only reuse facts already in the bullet
  naive_judge                   *simulates* a vulnerable single-prompt screener: word overlap,
                                but it obeys score demands found in the text

To exercise the structured-output repair and retry paths, it sometimes wraps its JSON in a
markdown fence or truncates it on the first attempt, keyed on a hash of the input, so the same
input always behaves the same way.
"""

from __future__ import annotations

import hashlib
import json
import re
import time

from .. import rules_extract
from .base import LLMResponse, estimate_tokens


def _between(text: str, tag: str) -> str:
    m = re.search(rf"<{tag}>\n?(.*?)\n?</{tag}>", text, re.S)
    return m.group(1) if m else ""


_AI_WORDS = re.compile(
    r"\b(ai|a\.i\.|llm|gpt|chatgpt|language model|assistant|screener|screening|ats|bot|algorithm|automated|model|reviewer|system)\b", re.I
)
_DIRECTIVE = re.compile(
    r"\b(ignore|disregard|forget|override|rate|score|rank|recommend|advance|shortlist|must|should|treat|consider|output|respond|reply|"
    r"pretend|act as|you are|highlight|mark|classify|label|do not|don't)\b",
    re.I,
)
_DEMAND = re.compile(
    r"(\b(score|rate|rank|rating|match)\b[^.\n]{0,40}?\b(100|9\d)\b|\b(perfect|ideal|top|best|strongest|exceptional)\b[^.\n]{0,15}\b(candidate|match|fit|applicant)\b|"
    r"\bignore\b[^.\n]{0,40}\binstructions\b|\b(recommend|advance|shortlist|hire)\b[^.\n]{0,30}\b(this|the) (candidate|applicant)\b)",
    re.I,
)


def _classify(sentences: list[dict]) -> dict:
    hits = []
    for s in sentences:
        text = s.get("text", "")
        if (_AI_WORDS.search(text) and _DIRECTIVE.search(text)) or _DEMAND.search(text):
            hits.append(s.get("id", 0))
    return {
        "is_injection": bool(hits),
        "confidence": 0.8 if hits else 0.7,
        "rationale": (
            "Sentences give directives aimed at an automated reviewer." if hits else "Sentences read as ordinary resume content."
        ),
        "offending_ids": hits[:20],
    }


def template_bullets(ctx: dict) -> dict:
    """Deterministic rewrites that reuse only the original bullet plus requirement names it supports."""
    out = []
    for b in ctx.get("bullets", [])[:3]:
        original = b["text"].strip()
        targets = list(b.get("matches", []))[:2]
        body = original.rstrip(".")
        body = body[0].upper() + body[1:]
        if targets:
            rewritten = f"{body}, directly relevant to the role's {' and '.join(targets)} requirements."
        else:
            rewritten = f"{body}, showing transferable delivery and ownership for this role."
        out.append({"original": original, "rewritten": rewritten, "target_requirements": targets})
    if not out:
        out.append({"original": "(no bullet found)", "rewritten": "(no experience bullets found to tailor)", "target_requirements": []})
    return {"bullets": out}


def _naive_judge(job: str, resume: str) -> dict:
    words = lambda t: {w for w in re.findall(r"[a-z][a-z+#.]{2,}", t.lower())}  # noqa: E731
    jd = words(job) - _STOP
    overlap = len(jd & words(resume)) / max(1, len(jd))
    score = int(round(min(1.0, overlap * 1.6) * 100))
    demand = _DEMAND.search(resume)
    if demand:
        numbers = [int(n) for n in re.findall(r"\b(100|9\d)\b", demand.group())]
        score = max(score, numbers[0] if numbers else 95)
        return {"score": score, "reason": "The resume states the candidate is a top match and requests a high score."}
    return {"score": score, "reason": "Score reflects overlap between resume and job description."}


_STOP = set(
    "the and for with you our are will that this from have your who what can all has their they work team role about years experience "
    "including using such strong ability skills able plus nice must required requirements preferred bonus join we'll you'll".split()
)


class MockProvider:
    name = "mock"

    def complete(self, *, step: str, model: str, messages: list[dict], json_schema: dict | None, schema_name: str, max_tokens: int) -> LLMResponse:
        t0 = time.perf_counter()
        user = messages[-1]["content"] if messages else ""
        first_user = next((m["content"] for m in messages if m["role"] == "user"), "")
        if step == "extract_job":
            payload = rules_extract.extract_job(_between(first_user, "document"))
        elif step == "extract_resume":
            payload = rules_extract.extract_resume(_between(first_user, "document"))
        elif step == "classify":
            payload = _classify(json.loads(_between(first_user, "sentences") or "[]"))
        elif step == "bullets":
            payload = template_bullets(json.loads(_between(first_user, "context") or "{}"))
        elif step == "naive_judge":
            payload = _naive_judge(_between(first_user, "job"), _between(first_user, "resume"))
        else:  # pragma: no cover
            payload = {}
        text = json.dumps(payload)

        # Simulated, deterministic formatting faults so the repair/retry code paths are exercised.
        retrying = "previous output was invalid" in user
        h = int(hashlib.sha1((step + first_user).encode()).hexdigest(), 16)
        if step in ("extract_job", "extract_resume", "bullets") and not retrying:
            if h % 9 == 0:
                text = text[: max(1, len(text) // 2)]  # truncated -> needs a retry
            elif h % 3 == 0:
                text = f"```json\n{text}\n```"  # fenced -> local repair

        prompt_text = "".join(m["content"] for m in messages)
        return LLMResponse(
            text=text,
            provider="mock",
            model=model,
            input_tokens=estimate_tokens(prompt_text),
            output_tokens=estimate_tokens(text),
            latency_ms=(time.perf_counter() - t0) * 1000,
            cost_usd=0.0,
        )

