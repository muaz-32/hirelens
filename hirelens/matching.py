"""Step (d): semantic skill matching with local embeddings.

For each job requirement:
  exact     same canonical name                                   credit 1.0
  semantic  cosine >= t_semantic                                  credit 1.0 for group requirements
                                                                  ("deep learning frameworks" <- PyTorch), else 0.85
  related   t_related <= cosine < t_semantic                      credit 0.5
  missing   otherwise                                             credit 0
Each skill is embedded together with its category ("PyTorch (deep learning framework)").
Thresholds are tuned on the dev split.
"""

from __future__ import annotations

import numpy as np

from . import ontology
from .config import Params
from .embeddings import Embedder, skill_text
from .extraction import JobInfo, ResumeInfo
from .schemas import SkillMatch


def match_skills(job: JobInfo, resume: ResumeInfo, embedder: Embedder, params: Params) -> list[SkillMatch]:
    if not job.requirements:
        return []
    by_name = {s.name.lower(): s for s in resume.skills}
    req_vecs = embedder.embed([skill_text(r.name, r.category) for r in job.requirements])
    res_vecs = embedder.embed([skill_text(s.name, s.category) for s in resume.skills]) if resume.skills else None
    out: list[SkillMatch] = []
    for i, req in enumerate(job.requirements):
        exact = by_name.get(req.name.lower())
        if exact:
            out.append(SkillMatch(requirement=req.name, importance=req.importance, resume_skill=exact.name, match_type="exact", similarity=1.0, credit=1.0, evidence=exact.evidence))  # type: ignore[arg-type]
            continue
        if res_vecs is None:
            out.append(SkillMatch(requirement=req.name, importance=req.importance, resume_skill=None, match_type="missing", similarity=0.0, credit=0.0, evidence=None))  # type: ignore[arg-type]
            continue
        sims = res_vecs @ req_vecs[i]
        j = int(np.argmax(sims))
        sim = float(sims[j])
        best = resume.skills[j]
        concept = ontology.lookup(req.name)
        if sim >= params.t_semantic:
            kind, credit = "semantic", 1.0 if (concept and concept.is_group) else 0.85
        elif sim >= params.t_related:
            kind, credit = "related", 0.5
        else:
            kind, credit = "missing", 0.0
        out.append(
            SkillMatch(
                requirement=req.name,
                importance=req.importance,  # type: ignore[arg-type]
                resume_skill=best.name,  # closest skill, shown as a hint even when missing
                match_type=kind,  # type: ignore[arg-type]
                similarity=round(sim, 3),
                credit=credit,
                evidence=best.evidence if credit > 0 else None,
            )
        )
    return out


def domain_overlap(job: JobInfo, resume: ResumeInfo, embedder: Embedder, params: Params) -> tuple[float | None, str]:
    if not job.domains:
        return None, "job description names no industry"
    if not resume.domains:
        return 0.0, f"job is in {', '.join(job.domains)}; no industry found on the resume"
    have = {d.lower() for d in resume.domains}
    jv = embedder.embed([f"industry: {d}" for d in job.domains])
    rv = embedder.embed([f"industry: {d}" for d in resume.domains])
    credits, notes = [], []
    for k, d in enumerate(job.domains):
        if d.lower() in have:
            credits.append(1.0)
            notes.append(f"{d} ✓")
            continue
        sims = rv @ jv[k]
        j = int(np.argmax(sims))
        if sims[j] >= params.t_semantic:
            credits.append(0.5)
            notes.append(f"{d} ≈ {resume.domains[j]}")
        else:
            credits.append(0.0)
            notes.append(f"{d} ✗")
    return float(np.mean(credits)), "; ".join(notes)
