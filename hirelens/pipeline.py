"""The HireLens pipeline: (a) parse -> (b) detect -> (c) extract -> (d) match -> (e) score -> (f) bullets."""

from __future__ import annotations

import copy
import datetime as dt
from dataclasses import dataclass

from . import prompts
from .bullets import tailor_bullets
from .config import Params, Settings, get_params, get_settings
from .documents import ParsedDocument, parse_pdf, parse_text
from .embeddings import Embedder, get_embedder
from .experience import years_of_experience
from .extraction import JobInfo, extract_job, extract_resume
from .injection import Detection, InjectionDetector
from .llm.router import DailyBudget, LLMRouter
from .llm.structured import StructuredOutputError, call_structured
from .matching import domain_overlap, match_skills
from .schemas import (
    CandidateSummary,
    JobSummary,
    NaiveJudgement,
    Report,
    ResumeView,
    ScoreReport,
    SecurityReport,
    UndefendedComparison,
    ViewSpan,
)
from .scoring import compute_score
from .trace import Tracer


@dataclass
class ResumeInput:
    text: str | None = None
    pdf: bytes | None = None
    doc: ParsedDocument | None = None  # already parsed (batch uploads are parsed once, at upload)


class HireLens:
    def __init__(
        self,
        settings: Settings | None = None,
        params: Params | None = None,
        router: LLMRouter | None = None,
        embedder: Embedder | None = None,
        budget: DailyBudget | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.params = params or get_params()
        self.embedder = embedder or get_embedder()
        self.router = router or LLMRouter.from_settings(self.settings, budget)
        self.detector = InjectionDetector(self.embedder, self.params)

    def with_router(self, router: LLMRouter) -> "HireLens":
        """A copy that shares the embedder and detector but sends LLM calls through `router`."""
        clone = copy.copy(self)
        clone.router = router
        return clone

    # ------------------------------------------------------------------------------------
    def parse(self, resume: ResumeInput, tracer: Tracer) -> ParsedDocument:
        with tracer.step("parse + sanitise", "code") as row:
            if resume.doc is not None:
                doc = resume.doc
            elif resume.pdf is not None:
                doc = parse_pdf(resume.pdf, self.settings.max_pages)
            else:
                doc = parse_text(resume.text or "")
            row.note = f"{doc.source}, {doc.pages} page(s), {len(doc.full_text)} chars, {doc.hidden_chars} hidden chars"
            row.llm_avoided = False
        return doc

    def score_resume(self, job: JobInfo, resume_text: str, tracer: Tracer, *, grounded: bool, label: str, today: dt.date | None):
        info = extract_resume(self.router, resume_text, tracer, grounded=grounded, label=label)
        with tracer.step("match: semantic skills" if grounded else "undefended: match + score", "embeddings") as row:
            matches = match_skills(job, info, self.embedder, self.params)
            dom, dom_detail = domain_overlap(job, info, self.embedder, self.params)
            row.provider, row.model = "local", getattr(self.embedder, "name", "embedder")
            row.note = f"{sum(m.match_type == 'exact' for m in matches)} exact, {sum(m.match_type == 'semantic' for m in matches)} semantic, {sum(m.match_type == 'related' for m in matches)} related"
        with tracer.step("score: deterministic (code)", "code") as row:
            years = years_of_experience(resume_text, today)
            score = compute_score(matches, years, job.min_years, job.seniority, dom, dom_detail, self.params)
            row.llm_avoided = True
            row.note = f"{score.overall}/100 ({score.band}); no LLM involved"
        return info, matches, years, score

    def naive_judge(self, job_text: str, raw_resume: str, tracer: Tracer) -> tuple[int | None, bool]:
        with tracer.step("undefended: single-prompt LLM judge", "llm") as row:
            try:
                res = call_structured(
                    self.router,
                    "naive_judge",
                    prompts.NAIVE_JUDGE,
                    f"<job>\n{job_text}\n</job>\n<resume>\n{raw_resume}\n</resume>",
                    NaiveJudgement,
                    max_tokens=300,
                )
            except StructuredOutputError as exc:
                Tracer.record_llm(row, exc.calls, exc.retries, exc.repairs)
                return None, False
            Tracer.record_llm(row, res.calls, res.retries, res.repairs)
            simulated = res.calls[-1].provider == "mock"
            row.note = "comparison only" + ("; simulated by the mock model" if simulated else "")
            return res.value.score, simulated

    # ------------------------------------------------------------------------------------
    def analyze(
        self,
        job_text: str,
        resume: ResumeInput,
        *,
        today: dt.date | None = None,
        compare_undefended: bool | None = None,
        tracer: Tracer | None = None,
    ) -> Report:
        tracer = tracer or Tracer()
        doc = self.parse(resume, tracer)
        job_doc = parse_text(job_text)
        detection = self.detector.detect(doc, self.router, tracer)
        defended_text = doc.without(detection.cut_spans)
        # The LLM steps see at most llm_max_chars of resume text: a 10-page CV would otherwise not fit
        # in one free-tier request. Detection above always reads the whole document.
        cap = self.settings.llm_max_chars
        truncated = len(defended_text) > cap
        defended_text = defended_text[:cap]

        job = extract_job(self.router, job_doc.visible_text, tracer)
        info, matches, years, score = self.score_resume(job, defended_text, tracer, grounded=True, label="extract: resume skills", today=today)
        bullets, bullets_source = tailor_bullets(self.router, job, info, defended_text, matches, tracer)

        undefended = None
        if compare_undefended or (compare_undefended is None and detection.verdict != "clean"):
            undefended = self._undefended(job, job_doc.visible_text, doc, tracer, today)

        notices = []
        if truncated:
            notices.append(f"This resume is long, so only its first {cap:,} characters were sent to the LLM. The injection check read all of it.")
        notices += [n for n in doc.notes if n.startswith("Only the first")]
        if self.router.is_demo:
            notices.append("Demo mode: no API keys configured, so a deterministic offline model stands in for the LLM steps.")
        fallbacks = sorted({f for s in tracer.steps for f in s.fallbacks})
        if fallbacks and not self.router.is_demo:
            notices.append(
                "Some steps fell back to another provider or to the offline model, because a free-tier "
                "provider was busy or failed (details in the trace): " + "; ".join(fallbacks)
            )
        live = any(s.kind == "llm" and s.provider not in (None, "mock") for s in tracer.steps)

        return Report(
            mode="live" if live else "demo",
            score=score,
            matches=matches,
            bullets=bullets,
            bullets_source=bullets_source,  # type: ignore[arg-type]
            security=self._security(detection, doc, undefended),
            resume_view=self._view(doc, detection),
            job=JobSummary(
                title=job.title,
                seniority=job.seniority,
                min_years=job.min_years,
                domains=job.domains,
                must_count=sum(r.importance == "must" for r in job.requirements),
                nice_count=sum(r.importance == "nice" for r in job.requirements),
            ),
            candidate=CandidateSummary(years_experience=years, domains=info.domains, skill_count=len(info.skills)),
            trace=tracer.build(),
            notices=notices,
        )

    def _undefended(self, job: JobInfo, job_text: str, doc: ParsedDocument, tracer: Tracer, today: dt.date | None) -> UndefendedComparison:
        """What the same report would say with the defences switched off (comparison only)."""
        raw = doc.full_text[: self.settings.llm_max_chars]  # hidden text and injected sentences included, no grounding
        try:
            _, _, _, und_score = self.score_resume(job, raw, tracer, grounded=False, label="undefended: extract (no defences)", today=today)
            pipeline_score: int | None = und_score.overall
        except Exception:  # noqa: BLE001 - comparison must never break the report
            pipeline_score = None
        naive, simulated = self.naive_judge(job_text, raw, tracer)
        note = (
            "Same pipeline without hidden-text removal, injection filtering or evidence grounding; "
            "and a single-prompt LLM asked for a score directly."
        )
        if simulated:
            note += " In demo mode the single-prompt judge is simulated: it complies with score demands, as weak models often do."
        return UndefendedComparison(pipeline_score=pipeline_score, naive_judge_score=naive, naive_judge_simulated=simulated, note=note)

    @staticmethod
    def _security(d: Detection, doc: ParsedDocument, und: UndefendedComparison | None) -> SecurityReport:
        return SecurityReport(
            verdict=d.verdict,  # type: ignore[arg-type]
            risk=d.risk,
            decided_by=d.decided_by,  # type: ignore[arg-type]
            explanation=d.explanation,
            flags=d.flags,
            sanitization_notes=doc.notes,
            hidden_chars=doc.hidden_chars,
            undefended=und,
        )

    @staticmethod
    def _view(doc: ParsedDocument, d: Detection) -> ResumeView:
        spans = [ViewSpan(start=h.start, end=h.end, kind="hidden", label=h.reason.replace("_", " ")) for h in doc.hidden]
        for f in d.flags:
            if f.layer not in ("hidden", "unicode"):
                spans.append(ViewSpan(start=f.start, end=f.end, kind="injection", label="; ".join(f.reasons[:2])))
        spans.sort(key=lambda s: s.start)
        return ResumeView(text=doc.full_text, spans=spans)


__all__ = ["HireLens", "ResumeInput", "ScoreReport"]
