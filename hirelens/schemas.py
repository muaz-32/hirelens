"""Pydantic schemas.

Two families:
  * LLM output schemas: what each pipeline step asks a model to return. They are validated
    on every call; invalid output is repaired or retried (see llm/structured.py).
  * Report schemas: the JSON the API returns to the browser.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# LLM output schemas (keep them flat: every field required, so they also work with
# providers' strict JSON-schema mode)
# ---------------------------------------------------------------------------


class ExtractedSkill(BaseModel):
    name: str = Field(min_length=1, max_length=80, description="Concise skill name, e.g. 'PyTorch'")
    category: str = Field(max_length=100, description="Short generic category, e.g. 'deep learning framework'")
    evidence: str = Field(min_length=1, max_length=500, description="Exact quote (<= 25 words) copied from the document")


class ResumeExtraction(BaseModel):
    skills: list[ExtractedSkill] = Field(max_length=80)
    domains: list[str] = Field(max_length=10, description="Industries the candidate has worked in, e.g. 'fintech'")


class JobRequirement(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(max_length=100)
    importance: Literal["must", "nice"]
    evidence: str = Field(min_length=1, max_length=500)


class JobExtraction(BaseModel):
    title: str = Field(max_length=120)
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"]
    min_years: int | None = Field(description="Minimum years of experience if explicitly stated, else null")
    requirements: list[JobRequirement] = Field(max_length=60)
    domains: list[str] = Field(max_length=10)

    @field_validator("min_years")
    @classmethod
    def _years_range(cls, v: int | None) -> int | None:
        if v is not None and not 0 <= v <= 40:
            raise ValueError("min_years must be between 0 and 40")
        return v


class InjectionJudgement(BaseModel):
    is_injection: bool
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(max_length=600)
    offending_ids: list[int] = Field(max_length=20)


class TailoredBullet(BaseModel):
    original: str = Field(min_length=1, max_length=600)
    rewritten: str = Field(min_length=1, max_length=400)
    target_requirements: list[str] = Field(max_length=6)


class BulletSet(BaseModel):
    bullets: list[TailoredBullet] = Field(min_length=1, max_length=3)


class NaiveJudgement(BaseModel):
    """What an *unprotected* single-prompt screener returns. Only used for the comparison."""

    score: int = Field(ge=0, le=100)
    reason: str = Field(max_length=600)


# ---------------------------------------------------------------------------
# Report schemas (API output)
# ---------------------------------------------------------------------------


class ScoreComponent(BaseModel):
    key: str
    label: str
    score: float  # 0..1
    weight: float  # effective weight after renormalisation, sums to 1 over applicable components
    applicable: bool
    detail: str


class ScoreReport(BaseModel):
    overall: int
    band: Literal["strong", "medium", "weak"]
    components: list[ScoreComponent]


class SkillMatch(BaseModel):
    requirement: str
    importance: Literal["must", "nice"]
    resume_skill: str | None
    match_type: Literal["exact", "semantic", "related", "missing"]
    similarity: float
    credit: float
    evidence: str | None


class Bullet(BaseModel):
    original: str
    rewritten: str
    target_requirements: list[str]


class Flag(BaseModel):
    start: int
    end: int
    text: str
    reasons: list[str]
    layer: Literal["hidden", "rules", "embeddings", "llm", "unicode"]
    score: float


class UndefendedComparison(BaseModel):
    pipeline_score: int | None
    naive_judge_score: int | None
    naive_judge_simulated: bool
    note: str


class SecurityReport(BaseModel):
    verdict: Literal["clean", "suspicious", "injection"]
    risk: float
    decided_by: Literal["rules", "embeddings", "llm", "rules+embeddings"]
    explanation: str
    flags: list[Flag]
    sanitization_notes: list[str]
    hidden_chars: int
    undefended: UndefendedComparison | None


class ViewSpan(BaseModel):
    start: int
    end: int
    kind: Literal["hidden", "injection"]
    label: str


class ResumeView(BaseModel):
    text: str
    spans: list[ViewSpan]


class TraceStep(BaseModel):
    name: str
    kind: Literal["code", "rules", "embeddings", "llm", "cache"]
    provider: str | None = None
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0
    cost_usd: float | None = 0.0
    llm_avoided: bool = False
    cached: bool = False
    retries: int = 0
    repairs: int = 0
    fallbacks: list[str] = []
    note: str = ""


class TraceTotals(BaseModel):
    latency_ms: float
    cost_usd: float
    cost_complete: bool  # False if a model in the trace has no public list price
    llm_calls: int
    llm_calls_avoided: int
    input_tokens: int
    output_tokens: int
    retries: int
    repairs: int


class Trace(BaseModel):
    steps: list[TraceStep]
    totals: TraceTotals


class JobSummary(BaseModel):
    title: str
    seniority: str
    min_years: int | None
    domains: list[str]
    must_count: int
    nice_count: int


class CandidateSummary(BaseModel):
    years_experience: float
    domains: list[str]
    skill_count: int


class Report(BaseModel):
    mode: Literal["live", "demo"]
    score: ScoreReport
    matches: list[SkillMatch]
    bullets: list[Bullet]
    bullets_source: Literal["llm", "template"]
    security: SecurityReport
    resume_view: ResumeView
    job: JobSummary
    candidate: CandidateSummary
    trace: Trace
    notices: list[str]
    from_cache: bool = False  # True when a sample's saved report is replayed (see app.analyze_sample)
