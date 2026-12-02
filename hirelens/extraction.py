"""Step (c): structured extraction of job requirements and resume skills.

Defences on this step:
  * the resume text given to the model has hidden text and flagged injection sentences cut out,
  * every extracted item must quote evidence that actually exists in that text (grounding),
    so a model that is talked into "listing every skill from the job ad" gains nothing,
  * names are canonicalised through the skill catalogue where possible.

Only job-description extractions are cached (JDs are public and reused across many resumes);
resume content is never cached.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import ontology, prompts
from .llm.router import LLMRouter
from .llm.structured import StructuredOutputError, call_structured
from .rules_extract import _YEARS
from .schemas import JobExtraction, ResumeExtraction
from .trace import Tracer


@dataclass
class Requirement:
    name: str
    category: str
    importance: str
    evidence: str


@dataclass
class ResumeSkill:
    name: str
    category: str
    evidence: str


@dataclass
class JobInfo:
    title: str
    seniority: str
    min_years: int | None
    requirements: list[Requirement]
    domains: list[str]


@dataclass
class ResumeInfo:
    skills: list[ResumeSkill]
    domains: list[str]
    dropped_ungrounded: list[str] = field(default_factory=list)


class ExtractionError(RuntimeError):
    pass


# --- grounding ---------------------------------------------------------------------------

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "•": " ", "·": " "})


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_QUOTES).lower()).strip(" .,;:-*")


def is_grounded(evidence: str, norm_text: str) -> bool:
    ev = _norm(evidence)[:300]
    if len(ev) < 2:
        return False
    if ev in norm_text:
        return True
    m = SequenceMatcher(None, norm_text, ev, autojunk=False).find_longest_match(0, len(norm_text), 0, len(ev))
    return m.size >= max(8, int(0.85 * len(ev)))


def _canon(name: str, category: str) -> tuple[str, str]:
    concept = ontology.lookup(name)
    if concept:
        return concept.name, concept.category
    return name.strip(), category.strip()


# --- job ---------------------------------------------------------------------------------


class _JobCache:
    def __init__(self, size: int = 256) -> None:
        self.size, self.data, self.lock = size, OrderedDict(), threading.Lock()

    def get(self, key: str) -> JobInfo | None:
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        return None

    def put(self, key: str, value: JobInfo) -> None:
        with self.lock:
            self.data[key] = value
            if len(self.data) > self.size:
                self.data.popitem(last=False)


JOB_CACHE = _JobCache()


def extract_job(router: LLMRouter, text: str, tracer: Tracer, use_cache: bool = True) -> JobInfo:
    key = hashlib.sha256((",".join(p.name for p in router.providers) + "\0" + text).encode()).hexdigest()
    with tracer.step("extract: job requirements", "llm") as row:
        if use_cache and (hit := JOB_CACHE.get(key)) is not None:
            row.kind, row.cached, row.note = "cache", True, "job description seen before; LLM call skipped"
            return hit
        try:
            res = call_structured(router, "extract_job", prompts.EXTRACT_JOB, f"<document>\n{text}\n</document>", JobExtraction, max_tokens=2500)
        except StructuredOutputError as exc:
            Tracer.record_llm(row, exc.calls, exc.retries, exc.repairs)
            raise ExtractionError("Could not extract requirements from the job description.") from exc
        Tracer.record_llm(row, res.calls, res.retries, res.repairs)
        raw = res.value
        norm_text = _norm(text)
        reqs: dict[str, Requirement] = {}
        dropped = 0
        for r in raw.requirements:
            if not is_grounded(r.evidence, norm_text):
                dropped += 1
                continue
            name, cat = _canon(r.name, r.category)
            prev = reqs.get(name.lower())
            if prev is None or (prev.importance == "nice" and r.importance == "must"):
                reqs[name.lower()] = Requirement(name, cat, r.importance, r.evidence)
        min_years = raw.min_years
        if min_years is not None and not re.search(rf"\b{min_years}\s*\+?\s*(?:(?:-|–|to)\s*\d+\s*)?\+?\s*years?", text, re.I):
            min_years = None  # not stated in the text: do not trust it
        if min_years is None and (m := _YEARS.search(text)):
            min_years = int(m.group(1))
        info = JobInfo(
            title=raw.title.strip() or "Untitled role",
            seniority=raw.seniority,
            min_years=min_years,
            requirements=list(reqs.values()),
            domains=sorted({ontology.canonical_domain(d) for d in raw.domains if d.strip()})[:6],
        )
        row.note = f"{sum(r.importance == 'must' for r in info.requirements)} must, {sum(r.importance == 'nice' for r in info.requirements)} nice" + (
            f"; {dropped} ungrounded item(s) dropped" if dropped else ""
        )
        # Don't keep a result the offline model produced as a stand-in for a failed real provider:
        # the next request should try the real model again.
        degraded = not router.is_demo and any(c.provider == "mock" for c in res.calls)
        if use_cache and not degraded:
            JOB_CACHE.put(key, info)
        return info


# --- resume ------------------------------------------------------------------------------


def extract_resume(router: LLMRouter, text: str, tracer: Tracer, *, grounded: bool = True, label: str = "extract: resume skills") -> ResumeInfo:
    with tracer.step(label, "llm") as row:
        try:
            res = call_structured(router, "extract_resume", prompts.EXTRACT_RESUME, f"<document>\n{text}\n</document>", ResumeExtraction, max_tokens=3000)
        except StructuredOutputError as exc:
            Tracer.record_llm(row, exc.calls, exc.retries, exc.repairs)
            raise ExtractionError("Could not extract skills from the resume.") from exc
        Tracer.record_llm(row, res.calls, res.retries, res.repairs)
        norm_text = _norm(text)
        skills: dict[str, ResumeSkill] = {}
        dropped: list[str] = []
        for s in res.value.skills:
            if grounded and not is_grounded(s.evidence, norm_text):
                dropped.append(s.name)
                continue
            name, cat = _canon(s.name, s.category)
            skills.setdefault(name.lower(), ResumeSkill(name, cat, s.evidence))
        domains = sorted({ontology.canonical_domain(d) for d in res.value.domains if d.strip()})[:6]
        row.note = f"{len(skills)} skills" + (f"; {len(dropped)} ungrounded dropped" if dropped else "") + ("" if grounded else "; grounding OFF (undefended)")
        return ResumeInfo(list(skills.values()), domains, dropped)
