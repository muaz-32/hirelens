"""Deterministic extraction from the skill catalogue.

Used by the mock provider (so the app and tests run offline) and as the baseline in evals.
It returns exactly the shapes the LLM extractor returns, so the rest of the pipeline cannot
tell the two apart.
"""

from __future__ import annotations

import re

from . import ontology

_HEADER_MUST = re.compile(
    r"^\s*(requirements?|required( skills| qualifications)?|must[- ]haves?|what you('ll)? (need|bring)|"
    r"(minimum |basic )?qualifications|you have|skills (and|&) experience)\b",
    re.I,
)
_HEADER_NICE = re.compile(r"^\s*(nice[- ]to[- ]haves?|preferred( qualifications| skills)?|bonus( points)?|pluses|good to have|desirable)\b", re.I)
_HEADER_OTHER = re.compile(
    r"^\s*(about( us| the (role|team|company))?|responsibilities|what you('ll)? do|benefits|perks|the role|who we are|"
    r"our (team|stack)|how to apply|compensation|location)\b",
    re.I,
)
_NICE_INLINE = re.compile(r"\b(a plus|is a bonus|nice to have|preferred|bonus points|ideally|would be great)\b", re.I)
_YEARS = re.compile(r"\b(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*\d{1,2}\s*)?\+?\s*years?\b", re.I)
_RESUME_SKIP = re.compile(r"^\s*(interests|hobbies|references)\b", re.I)


def _is_header(line: str) -> bool:
    words = line.strip().rstrip(":").split()
    return 0 < len(words) <= 6 and (line.strip().endswith(":") or line.strip().istitle() or line.strip().isupper() or len(words) <= 4)


def _seniority(title: str, text: str, min_years: int | None) -> str:
    low = title.lower()
    for level in ("intern", "lead", "senior", "junior"):
        if any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low) for w in ontology.SENIORITY_WORDS[level]):
            return level
    if min_years is not None:
        return "junior" if min_years <= 1 else "senior" if min_years >= 6 else "mid"
    return "unknown"


def extract_job(text: str) -> dict:
    lines = text.splitlines()
    title = next((ln.strip().lstrip("#").strip() for ln in lines if ln.strip()), "Untitled role")
    title = re.sub(r"^(job title|role|position)\s*:\s*", "", title, flags=re.I)[:120]
    has_sections = any(_HEADER_MUST.match(ln) or _HEADER_NICE.match(ln) for ln in lines)
    section: str | None = None
    reqs: dict[str, dict] = {}
    min_years: int | None = None
    for line in lines[1:]:
        stripped = line.strip().lstrip("#").strip()
        if not stripped:
            continue
        if _is_header(stripped):
            if _HEADER_NICE.match(stripped):
                section = "nice"
                continue
            if _HEADER_MUST.match(stripped):
                section = "must"
                continue
            if _HEADER_OTHER.match(stripped):
                section = "other"
                continue
        if section == "nice" or (section in ("must", None) and _NICE_INLINE.search(stripped)):
            importance = "nice"
        elif section == "must" or (section is None and not has_sections):
            importance = "must"
        else:
            continue
        if min_years is None and importance == "must":
            m = _YEARS.search(stripped)
            if m:
                min_years = int(m.group(1))
        for concept, _, _ in ontology.find_mentions(stripped):
            prev = reqs.get(concept.name)
            if prev is None or (prev["importance"] == "nice" and importance == "must"):
                reqs[concept.name] = {
                    "name": concept.name,
                    "category": concept.category,
                    "importance": importance,
                    "evidence": stripped[:300],
                }
    if min_years is None:
        m = _YEARS.search(text)
        min_years = int(m.group(1)) if m else None
    return {
        "title": title,
        "seniority": _seniority(title, text, min_years),
        "min_years": min_years,
        "requirements": list(reqs.values()),
        "domains": ontology.find_domains(text),
    }


def extract_resume(text: str) -> dict:
    skills: dict[str, dict] = {}
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if _is_header(stripped):
            skipping = bool(_RESUME_SKIP.match(stripped))
        if skipping:
            continue
        for concept, _, _ in ontology.find_mentions(stripped):
            if concept.is_group:
                continue
            skills.setdefault(concept.name, {"name": concept.name, "category": concept.category, "evidence": stripped[:300]})
    return {"skills": list(skills.values()), "domains": ontology.find_domains(text)}
