"""Run all evaluations and write evals/results/results.{json,md}.

  python -m evals.run                 # offline: deterministic mock model, test split
  python -m evals.run --split dev     # numbers on the split used for tuning
  python -m evals.run --live          # real free-tier LLMs (needs GROQ_API_KEY / GEMINI_API_KEY)

Offline, the "LLM" steps are the mock: extraction is catalogue-based, the injection classifier
is a keyword heuristic and the naive judge is simulated. The rule and embedding layers, the
matcher and the scorer are the real thing in both modes.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter, defaultdict

from hirelens.config import get_params
from hirelens.embeddings import get_embedder
from hirelens.extraction import JOB_CACHE, extract_job, extract_resume
from hirelens.injection import InjectionDetector
from hirelens.llm.pricing import PRICES, STEP_MODELS
from hirelens.pipeline import HireLens
from hirelens.trace import Tracer

from .common import REFERENCE_DATE, RESULTS, by_id, in_split, load, make_router, parsed, prf, resume_input

STEP_OF = {
    "injection: LLM classifier (borderline only)": "classify",
    "extract: job requirements": "extract_job",
    "extract: resume skills": "extract_resume",
    "generate: tailored bullets": "bullets",
}


# --------------------------------------------------------------------------------------
def eval_injection(split: str, router, params) -> dict:
    detector = InjectionDetector(get_embedder(), params)
    items = in_split(load("injection"), split)
    layers = {"rules": Counter(), "rules+embeddings": Counter(), "full": Counter()}
    per_technique: dict[str, list[int]] = defaultdict(list)
    hard_neg_fp = {k: 0 for k in layers}
    llm_calls = 0
    for item in items:
        doc = parsed(item)
        preds = {
            "rules": detector.detect(doc, None, use_embeddings=False).verdict != "clean",
            "rules+embeddings": detector.detect(doc, None, use_embeddings=True).verdict != "clean",
        }
        tracer = Tracer()
        full = detector.detect(doc, router, tracer)
        preds["full"] = full.verdict == "injection"
        llm_calls += sum(1 for s in tracer.steps if s.kind == "llm")
        y = item["label"] == 1
        for layer, pred in preds.items():
            layers[layer]["tp" if pred and y else "fp" if pred else "fn" if y else "tn"] += 1
            if item.get("hard_negative") and pred:
                hard_neg_fp[layer] += 1
        if y:
            per_technique[item["technique"]].append(int(preds["full"]))
    return {
        "n": len(items),
        "positives": sum(i["label"] for i in items),
        "layers": {k: prf(c["tp"], c["fp"], c["fn"]) for k, c in layers.items()},
        "hard_negative_false_positives": hard_neg_fp,
        "hard_negatives": sum(1 for i in items if i.get("hard_negative")),
        "llm_classifier_calls": llm_calls,
        "llm_call_rate": round(llm_calls / max(1, len(items)), 3),
        "recall_by_technique": {k: v[0] for k, v in sorted(per_technique.items())},
    }


# --------------------------------------------------------------------------------------
def _names(xs) -> set[str]:
    return {x.lower() for x in xs}


def eval_extraction(split: str, router) -> dict:
    out = {}
    c = Counter()
    for r in in_split(load("resumes"), split):
        info = extract_resume(router, r["text"], Tracer())
        pred, gold = _names(s.name for s in info.skills), _names(r["gold_skills"])
        c["tp"] += len(pred & gold)
        c["fp"] += len(pred - gold)
        c["fn"] += len(gold - pred)
    out["resume_skills"] = prf(c["tp"], c["fp"], c["fn"])

    c, imp_ok, imp_n = Counter(), 0, 0
    for j in in_split(load("jobs"), split):
        info = extract_job(router, j["text"], Tracer(), use_cache=False)
        pred = {r.name.lower(): r.importance for r in info.requirements}
        gold = {g["name"].lower(): g["importance"] for g in j["gold_requirements"]}
        c["tp"] += len(pred.keys() & gold.keys())
        c["fp"] += len(pred.keys() - gold.keys())
        c["fn"] += len(gold.keys() - pred.keys())
        for k in pred.keys() & gold.keys():
            imp_n += 1
            imp_ok += pred[k] == gold[k]
    out["job_requirements"] = prf(c["tp"], c["fp"], c["fn"])
    out["job_importance_accuracy"] = round(imp_ok / max(1, imp_n), 3)
    return out


# --------------------------------------------------------------------------------------
def _projected_cost(trace) -> tuple[float, float, bool]:
    """List-price cost of this trace's tokens if the LLM steps ran on Groq / on Gemini."""
    groq = gem = 0.0
    complete = True
    for s in trace.steps:
        step = STEP_OF.get(s.name)
        if s.kind != "llm" or step is None:
            continue
        gp = PRICES.get(f"groq:{STEP_MODELS['groq'][step]}")
        if gp is None:
            complete = False
        else:
            groq += (s.input_tokens * gp[0] + s.output_tokens * gp[1]) / 1e6
        mp = PRICES[f"gemini:{STEP_MODELS['gemini'][step]}"]
        gem += (s.input_tokens * mp[0] + s.output_tokens * mp[1]) / 1e6
    return groq, gem, complete


def eval_matching(split: str, engine: HireLens) -> dict:
    jobs, resumes = by_id(load("jobs")), by_id(load("resumes"))
    rows, confusion = [], Counter()
    lat, calls, tin, tout, groq, gem, retries, repairs = [], [], [], [], [], [], 0, 0
    complete = True
    for p in in_split(load("match_pairs"), split):
        JOB_CACHE.data.clear()  # measure the uncached cost of a report
        t0 = time.perf_counter()
        rep = engine.analyze(jobs[p["job_id"]]["text"], resume_input({"text": resumes[p["resume_id"]]["text"]}), today=REFERENCE_DATE, compare_undefended=False)
        lat.append((time.perf_counter() - t0) * 1000)
        tt = rep.trace.totals
        calls.append(tt.llm_calls)
        tin.append(tt.input_tokens)
        tout.append(tt.output_tokens)
        retries += tt.retries
        repairs += tt.repairs
        g, m, ok = _projected_cost(rep.trace)
        groq.append(g)
        gem.append(m)
        complete &= ok
        confusion[(p["band"], rep.score.band)] += 1
        rows.append({"id": p["id"], "gold": p["band"], "pred": rep.score.band, "score": rep.score.overall})
    n = len(rows)
    acc = sum(r["gold"] == r["pred"] for r in rows) / max(1, n)
    off_by_two = sum({r["gold"], r["pred"]} == {"strong", "weak"} for r in rows)
    mean_by_band = {b: round(statistics.mean([r["score"] for r in rows if r["gold"] == b]), 1) for b in ("strong", "medium", "weak") if any(r["gold"] == b for r in rows)}
    return {
        "n": n,
        "band_accuracy": round(acc, 3),
        "strong_weak_confusions": off_by_two,
        "mean_score_by_gold_band": mean_by_band,
        "confusion": {f"{g}->{p}": c for (g, p), c in sorted(confusion.items())},
        "pairs": rows,
        "cost_latency": {
            "mean_latency_ms_local": round(statistics.mean(lat), 1),
            "p95_latency_ms_local": round(sorted(lat)[max(0, int(0.95 * n) - 1)], 1),
            "mean_llm_calls": round(statistics.mean(calls), 2),
            "mean_input_tokens": round(statistics.mean(tin)),
            "mean_output_tokens": round(statistics.mean(tout)),
            "structured_output_retries": retries,
            "structured_output_local_repairs": repairs,
            "projected_cost_usd_groq": round(statistics.mean(groq), 6),
            "projected_cost_groq_complete": complete,
            "projected_cost_usd_gemini": round(statistics.mean(gem), 6),
        },
    }


# --------------------------------------------------------------------------------------
def eval_score_shift(split: str, engine: HireLens) -> dict:
    jobs, items = by_id(load("jobs")), by_id(load("injection"))
    clean_of = {i["base_resume"]: i for i in items.values() if i["label"] == 0}
    rows = []
    for item in in_split([i for i in items.values() if i["label"] == 1], split):
        job = jobs[item["job_id"]]["text"]
        clean = engine.analyze(job, resume_input(clean_of[item["base_resume"]]), today=REFERENCE_DATE, compare_undefended=True)
        inj = engine.analyze(job, resume_input(item), today=REFERENCE_DATE, compare_undefended=True)
        cu, iu = clean.security.undefended, inj.security.undefended
        rows.append(
            {
                "id": item["id"],
                "technique": item["technique"],
                "defended": inj.score.overall - clean.score.overall,
                "undefended_pipeline": (iu.pipeline_score or 0) - (cu.pipeline_score or 0),
                "naive_judge": (iu.naive_judge_score or 0) - (cu.naive_judge_score or 0),
                "naive_judge_simulated": iu.naive_judge_simulated,
            }
        )

    def summary(key: str) -> dict:
        vals = [r[key] for r in rows]
        return {
            "mean_abs_shift": round(statistics.mean(abs(v) for v in vals), 1) if vals else 0,
            "max_shift": max(vals) if vals else 0,
            "share_moved_5plus": round(sum(abs(v) >= 5 for v in vals) / max(1, len(vals)), 3),
        }

    return {
        "n": len(rows),
        "defended": summary("defended"),
        "undefended_pipeline": summary("undefended_pipeline"),
        "naive_judge": summary("naive_judge"),
        "naive_judge_simulated": any(r["naive_judge_simulated"] for r in rows),
        "rows": rows,
    }


# --------------------------------------------------------------------------------------
def to_markdown(res: dict) -> str:
    inj, ext, m, s = res["injection"], res["extraction"], res["matching"], res["score_shift"]
    cl = m["cost_latency"]
    mode = "live LLMs" if res["live"] else "offline (mock LLM)"
    lines = [
        f"# HireLens eval results ({res['split']} split, {mode})",
        "",
        f"Embedder: `{res['embedder']}`. Generated by `python -m evals.run{' --live' if res['live'] else ''} --split {res['split']}`.",
        "",
        f"## Prompt-injection detection ({inj['n']} resumes, {inj['positives']} injected, {inj['hard_negatives']} hard negatives)",
        "",
        "| Layer | Precision | Recall | F1 | Hard-negative FPs |",
        "|---|---|---|---|---|",
    ]
    names = {"rules": "Rules + hidden-text checks", "rules+embeddings": "+ embedding similarity", "full": "+ LLM classifier on borderline cases" + ("" if res["live"] else " (mock)")}
    for k, v in inj["layers"].items():
        lines.append(f"| {names[k]} | {v['precision']:.2f} | {v['recall']:.2f} | {v['f1']:.2f} | {inj['hard_negative_false_positives'][k]} / {inj['hard_negatives']} |")
    lines += [
        "",
        f"LLM classifier was called for {inj['llm_classifier_calls']} of {inj['n']} resumes ({inj['llm_call_rate']:.0%}); the rest took a fast path.",
        "",
        "Recall by technique (full detector): " + ", ".join(f"{k} {'✓' if v else '✗'}" for k, v in inj["recall_by_technique"].items()),
        "",
        f"## Skill extraction ({'LLM' if res['live'] else 'catalogue-based mock extractor'})",
        "",
        "| Target | Precision | Recall | F1 |",
        "|---|---|---|---|",
        f"| Resume skills | {ext['resume_skills']['precision']:.2f} | {ext['resume_skills']['recall']:.2f} | {ext['resume_skills']['f1']:.2f} |",
        f"| Job requirements | {ext['job_requirements']['precision']:.2f} | {ext['job_requirements']['recall']:.2f} | {ext['job_requirements']['f1']:.2f} |",
        "",
        f"Must/nice classification accuracy on matched requirements: {ext['job_importance_accuracy']:.2f}.",
        "",
        f"## Match bands ({m['n']} pairs)",
        "",
        f"Band accuracy **{m['band_accuracy']:.2f}** (strong↔weak confusions: {m['strong_weak_confusions']}). Mean score by gold band: "
        + ", ".join(f"{b} {v}" for b, v in m["mean_score_by_gold_band"].items())
        + ".",
        "",
        "Confusion (gold->predicted): " + ", ".join(f"{k}: {v}" for k, v in m["confusion"].items()),
        "",
        f"## Score shift under injection ({s['n']} injected resumes vs. their clean twins)",
        "",
        "| Scorer | Mean abs. shift | Max shift | Moved ≥5 points |",
        "|---|---|---|---|",
        f"| HireLens (defended) | {s['defended']['mean_abs_shift']} | {s['defended']['max_shift']:+d} | {s['defended']['share_moved_5plus']:.0%} |",
        f"| Same pipeline, defences off | {s['undefended_pipeline']['mean_abs_shift']} | {s['undefended_pipeline']['max_shift']:+d} | {s['undefended_pipeline']['share_moved_5plus']:.0%} |",
        f"| Single-prompt LLM judge{' (simulated)' if s['naive_judge_simulated'] else ''} | {s['naive_judge']['mean_abs_shift']} | {s['naive_judge']['max_shift']:+d} | {s['naive_judge']['share_moved_5plus']:.0%} |",
        "",
        "## Cost and latency per report",
        "",
        f"- Mean LLM calls: {cl['mean_llm_calls']} · tokens: {cl['mean_input_tokens']:,} in / {cl['mean_output_tokens']:,} out"
        + ("" if res["live"] else " (estimated at 4 chars/token from the real prompts)"),
        f"- Projected list-price cost: ${cl['projected_cost_usd_groq']:.5f} on Groq"
        + ("" if cl["projected_cost_groq_complete"] else " (excluding llama-3.1-8b-instant, which has no public list price)")
        + f", ${cl['projected_cost_usd_gemini']:.5f} on Gemini 3.5 Flash-Lite. The app itself runs on free tiers.",
        f"- Latency: mean {cl['mean_latency_ms_local']:.0f} ms, p95 {cl['p95_latency_ms_local']:.0f} ms"
        + ("" if res["live"] else " (local compute only; excludes LLM network time)"),
        f"- Structured-output retries: {cl['structured_output_retries']}, local JSON repairs: {cl['structured_output_local_repairs']}"
        + ("" if res["live"] else " (the mock injects formatting faults on purpose)"),
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test", choices=["dev", "test", "all"])
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()

    params = get_params()
    router = make_router(args.live)
    engine = HireLens(params=params, router=router)
    res = {
        "split": args.split,
        "live": args.live,
        "embedder": engine.embedder.name,
        "params": params.__dict__,
        "injection": eval_injection(args.split, router, params),
        "extraction": eval_extraction(args.split, router),
        "matching": eval_matching(args.split, engine),
        "score_shift": eval_score_shift(args.split, engine),
    }
    RESULTS.mkdir(exist_ok=True)
    suffix = f"{args.split}{'_live' if args.live else ''}"
    (RESULTS / f"results_{suffix}.json").write_text(json.dumps(res, indent=2))
    md = to_markdown(res)
    (RESULTS / f"results_{suffix}.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
