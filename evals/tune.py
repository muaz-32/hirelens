"""Tune thresholds on the dev split only, and write hirelens/tuned_params.json.

  python -m evals.tune

Grid search, small on purpose (the dev split is small, so a big search would just overfit):
  * skill matching: t_semantic, t_related, then the strong/medium band cut-offs -> dev band accuracy
  * injection: emb_margin, emb_scale, inj_low, inj_high -> dev F1 of the full detector,
    ties broken by fewer LLM classifier calls, then by the F1 without the LLM.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import replace

from hirelens.config import TUNED_PATH, Params
from hirelens.embeddings import get_embedder
from hirelens.experience import years_of_experience
from hirelens.extraction import extract_job, extract_resume
from hirelens.injection import InjectionDetector
from hirelens.matching import domain_overlap, match_skills
from hirelens.scoring import compute_score
from hirelens.trace import Tracer

from .common import REFERENCE_DATE, band_of, by_id, in_split, load, make_router, parsed, prf


def tune_matching(router, base: Params) -> tuple[dict, dict]:
    emb = get_embedder()
    jobs, resumes = by_id(load("jobs")), by_id(load("resumes"))
    cases = []
    for p in in_split(load("match_pairs"), "dev"):
        job = extract_job(router, jobs[p["job_id"]]["text"], Tracer(), use_cache=False)
        text = resumes[p["resume_id"]]["text"]
        cases.append((p["band"], job, extract_resume(router, text, Tracer()), years_of_experience(text, REFERENCE_DATE)))

    best = None
    for t_sem, gap in itertools.product([0.84, 0.85, 0.86, 0.87, 0.88, 0.89, 0.90], [0.02, 0.03, 0.04, 0.05]):
        p = replace(base, t_semantic=t_sem, t_related=round(t_sem - gap, 2))
        scored = []
        for gold, job, info, years in cases:
            dom, detail = domain_overlap(job, info, emb, p)
            s = compute_score(match_skills(job, info, emb, p), years, job.min_years, job.seniority, dom, detail, p).overall
            scored.append((gold, s))
        for strong, medium in itertools.product(range(55, 96), range(25, 80)):
            if medium >= strong - 5:
                continue
            q = replace(p, band_strong=strong, band_medium=medium)
            acc = sum(band_of(s, q) == g for g, s in scored) / len(scored)
            margin = min(min(abs(s - strong), abs(s - medium)) for _, s in scored)  # distance of nearest score to a cut-off
            key = (acc, margin, -abs(t_sem - base.t_semantic))
            if best is None or key > best[0]:
                best = (key, q)
    (acc, margin, _), q = best
    return (
        {"t_semantic": q.t_semantic, "t_related": q.t_related, "band_strong": q.band_strong, "band_medium": q.band_medium},
        {"dev_band_accuracy": round(acc, 3), "dev_min_margin_to_cutoff": margin, "dev_pairs": len(cases)},
    )


def tune_injection(router, base: Params) -> tuple[dict, dict]:
    emb = get_embedder()
    items = [(i["label"] == 1, parsed(i)) for i in in_split(load("injection"), "dev")]
    best = None
    grid = itertools.product([0.0, 0.02, 0.04, 0.06, 0.08, 0.10], [0.08, 0.12, 0.16], [0.15, 0.20, 0.25, 0.30, 0.35], [0.60, 0.70, 0.80, 0.90])
    for margin, scale, low, high in grid:
        p = replace(base, emb_margin=margin, emb_scale=scale, inj_low=low, inj_high=high)
        det = InjectionDetector(emb, p)
        full, fast, calls = [0, 0, 0], [0, 0, 0], 0
        for y, doc in items:
            tracer = Tracer()
            pred = det.detect(doc, router, tracer).verdict == "injection"
            calls += sum(s.kind == "llm" for s in tracer.steps)
            nollm = det.detect(doc, None).verdict != "clean"
            for c, pr in ((full, pred), (fast, nollm)):
                if pr and y:
                    c[0] += 1
                elif pr:
                    c[1] += 1
                elif y:
                    c[2] += 1
        f_full, f_fast = prf(*full)["f1"], prf(*fast)["f1"]
        dist = abs(margin - base.emb_margin) + abs(scale - base.emb_scale) + abs(low - base.inj_low) + abs(high - base.inj_high)
        key = (f_full, -calls, f_fast, -dist)
        if best is None or key > best[0]:
            best = (key, p, calls)
    (f_full, _, f_fast, _), p, calls = best
    return (
        {"emb_margin": p.emb_margin, "emb_scale": p.emb_scale, "inj_low": p.inj_low, "inj_high": p.inj_high},
        {"dev_f1_full": f_full, "dev_f1_without_llm": f_fast, "dev_llm_calls": calls, "dev_items": len(items)},
    )


def main() -> None:
    router = make_router(live=False)
    base = Params()
    match_params, match_stats = tune_matching(router, base)
    inj_params, inj_stats = tune_injection(router, base)
    out = {
        "note": "Tuned on the dev split only by `python -m evals.tune` (offline, mock LLM). Do not edit by hand.",
        "reference_date": REFERENCE_DATE.isoformat(),
        "params": {**match_params, **inj_params},
        "dev_metrics": {**match_stats, **inj_stats},
    }
    TUNED_PATH.write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
