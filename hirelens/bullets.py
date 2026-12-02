"""Step (f): rewrite three existing resume bullets for the target job.

The model only sees bullets from the defended text (no hidden or flagged lines). A
fabrication guard rejects any rewrite that adds a catalogue skill the candidate does not have
or a number that is not in the original bullet; a rejection is sent back to the model as a
validation error and counts as a retry. If the model still fails, we fall back to templates.
"""

from __future__ import annotations

import json
import re

from . import ontology, prompts
from .extraction import JobInfo, ResumeInfo, is_grounded, _norm
from .llm.mock import template_bullets
from .llm.router import LLMRouter
from .llm.structured import StructuredOutputError, call_structured
from .schemas import Bullet, BulletSet, SkillMatch
from .trace import Tracer

_BULLET = re.compile(r"^\s*(?:[-*•·▪◦]|\d+\.)\s+(.{25,})$")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")


def candidate_bullets(text: str, matches: list[SkillMatch]) -> list[dict]:
    lines = [m.group(1).strip() for ln in text.splitlines() if (m := _BULLET.match(ln))]
    if not lines:  # resumes without bullet glyphs: fall back to long sentences
        lines = [ln.strip() for ln in text.splitlines() if len(ln.split()) >= 8][:30]
    scored = []
    for line in lines:
        low = line.lower()
        hits = []
        weight = 0
        for m in matches:
            if m.credit <= 0 or not m.resume_skill:
                continue
            ev = (m.evidence or "").lower()
            if (ev and (ev[:60] in low or low[:60] in ev)) or _mentions(line, m.resume_skill):
                hits.append(m.requirement)
                weight += 2 if m.importance == "must" else 1
        scored.append((weight, len(scored), {"text": line, "matches": hits}))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [b for w, _, b in scored[:3] if w > 0] or [b for _, _, b in scored[:3]]


def _mentions(text: str, skill: str) -> bool:
    return any(c.name == skill for c, _, _ in ontology.find_mentions(text)) or skill.lower() in text.lower()


def _guard(resume: ResumeInfo, originals: list[str]):  # noqa: ANN202
    have = {s.name for s in resume.skills}
    norm_originals = _norm(" \n ".join(originals))

    def check(value: BulletSet) -> None:
        problems = []
        for b in value.bullets:
            if not is_grounded(b.original, norm_originals):
                problems.append(f"'original' must be copied from the given bullets: {b.original[:60]!r}")
                continue
            orig_skills = {c.name for c, _, _ in ontology.find_mentions(b.original)}
            for concept, _, _ in ontology.find_mentions(b.rewritten):
                if not concept.is_group and concept.name not in have and concept.name not in orig_skills:
                    problems.append(f"rewrite adds '{concept.name}', which the candidate's resume does not show")
            new_numbers = set(_NUM.findall(b.rewritten)) - set(_NUM.findall(b.original))
            if new_numbers:
                problems.append(f"rewrite introduces numbers not in the original: {sorted(new_numbers)}")
        if problems:
            raise ValueError("; ".join(problems[:4]))

    return check


def tailor_bullets(router: LLMRouter, job: JobInfo, resume: ResumeInfo, defended_text: str, matches: list[SkillMatch], tracer: Tracer) -> tuple[list[Bullet], str]:
    bullets = candidate_bullets(defended_text, matches)
    ctx = {
        "job_title": job.title,
        "requirements": [r.name for r in job.requirements if r.importance == "must"] + [r.name for r in job.requirements if r.importance == "nice"],
        "bullets": bullets,
    }
    with tracer.step("generate: tailored bullets", "llm") as row:
        if not bullets:
            row.kind, row.note = "code", "no bullets found in resume"
            return [], "template"
        try:
            res = call_structured(
                router,
                "bullets",
                prompts.BULLETS,
                f"<context>\n{json.dumps(ctx, ensure_ascii=False)}\n</context>",
                BulletSet,
                max_tokens=1200,
                validate=_guard(resume, [b["text"] for b in bullets]),
            )
        except StructuredOutputError as exc:
            Tracer.record_llm(row, exc.calls, exc.retries, exc.repairs)
            row.note = "model output failed the fabrication guard; used templates"
            fallback = template_bullets(ctx)["bullets"]
            return [Bullet(**b) for b in fallback], "template"
        Tracer.record_llm(row, res.calls, res.retries, res.repairs)
        row.note = f"{len(res.value.bullets)} bullets; fabrication guard passed"
        source = "template" if res.calls[-1].provider == "mock" else "llm"
        return [Bullet(**b.model_dump()) for b in res.value.bullets], source
