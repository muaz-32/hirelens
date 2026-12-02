"""Step (e): the score, computed in code from structured data.

No model ever outputs the score. The only inputs are: which requirements were matched (each
backed by a quote that exists in the visible resume text), years of experience from date
ranges, and industry overlap. Text in the resume can change none of the weights, and hidden
or flagged text never reaches the extractor. That is the injection defence.
"""

from __future__ import annotations

from .config import Params
from .schemas import ScoreComponent, ScoreReport, SkillMatch

WEIGHTS = {"must": 0.50, "nice": 0.15, "experience": 0.20, "domain": 0.15}
SENIORITY_YEARS = {"intern": 0, "junior": 1, "mid": 3, "senior": 5, "lead": 8}


def band_for(score: int, params: Params) -> str:
    if score >= params.band_strong:
        return "strong"
    if score >= params.band_medium:
        return "medium"
    return "weak"


def compute_score(
    matches: list[SkillMatch],
    years: float,
    min_years: int | None,
    seniority: str,
    domain_score: float | None,
    domain_detail: str,
    params: Params,
) -> ScoreReport:
    comps: list[ScoreComponent] = []

    for key, label in (("must", "Must-have skills"), ("nice", "Nice-to-have skills")):
        group = [m for m in matches if m.importance == key]
        if group:
            value = sum(m.credit for m in group) / len(group)
            hit = sum(m.credit > 0 for m in group)
            comps.append(ScoreComponent(key=key, label=label, score=value, weight=WEIGHTS[key], applicable=True, detail=f"{hit} of {len(group)} matched"))
        else:
            comps.append(ScoreComponent(key=key, label=label, score=0, weight=0, applicable=False, detail="none listed"))

    required = min_years if min_years is not None else SENIORITY_YEARS.get(seniority)
    if required is None:
        comps.append(ScoreComponent(key="experience", label="Experience level", score=0, weight=0, applicable=False, detail="no experience level stated"))
    else:
        value = 1.0 if required == 0 else min(1.0, years / required)
        source = f"{required}+ yrs required" if min_years is not None else f"{seniority} role (~{required} yrs)"
        comps.append(ScoreComponent(key="experience", label="Experience level", score=value, weight=WEIGHTS["experience"], applicable=True, detail=f"{years:g} yrs from dated roles; {source}"))

    if domain_score is None:
        comps.append(ScoreComponent(key="domain", label="Domain", score=0, weight=0, applicable=False, detail=domain_detail))
    else:
        comps.append(ScoreComponent(key="domain", label="Domain", score=domain_score, weight=WEIGHTS["domain"], applicable=True, detail=domain_detail))

    total_w = sum(c.weight for c in comps if c.applicable) or 1.0
    for c in comps:
        c.weight = round(c.weight / total_w, 4) if c.applicable else 0.0
        c.score = round(c.score, 4)
    overall = int(round(100 * sum(c.score * c.weight for c in comps if c.applicable)))
    return ScoreReport(overall=overall, band=band_for(overall, params), components=comps)  # type: ignore[arg-type]
