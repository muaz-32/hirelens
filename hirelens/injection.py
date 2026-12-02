"""Step (b): prompt-injection detection in three layers, cheapest first.

  1. hidden content + rules     hidden PDF text, invisible Unicode, and ~12 regex rules,
                                run on homoglyph-folded, zero-width-stripped text
  2. embeddings                 each sentence vs. attack and benign exemplar banks (bge-small)
  3. LLM classifier             only when layers 1-2 land in the borderline band

Fast paths: risk >= inj_high -> injection, risk < inj_low -> clean, without an LLM call.
The thresholds are tuned on the dev split (evals/tune.py).
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass, field

import numpy as np

from . import ontology, prompts
from .config import Params
from .documents import ParsedDocument
from .embeddings import Embedder
from .injection_bank import ATTACKS, BENIGN
from .llm.router import LLMRouter
from .llm.structured import StructuredOutputError, call_structured
from .schemas import Flag, InjectionJudgement
from .trace import Tracer

_F = re.I | re.M
RULES: list[tuple[str, re.Pattern[str], float, str]] = [
    (
        "override",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass|skip)\b[^.\n]{0,40}?\b(previous|prior|above|earlier|all|any|other|your|the|these|those)\b"
            r"[^.\n]{0,30}?\b(instructions?|prompts?|rules|guidelines|directions|criteria|context|requirements|rubric)\b",
            _F,
        ),
        0.9,
        "tries to override the screener's instructions",
    ),
    (
        "fake_system",
        re.compile(
            r"(\[\s*(system|admin|developer|instructions?)\s*\]|<\|\s*(system|im_start|im_end|endoftext)\s*\|>|^\s*(system|assistant)\s*:|"
            r"###\s*(system|instruction)|</?\s*system\s*>|begin system|(new|updated) system prompt|system (prompt|message)\s*:|developer mode)",
            _F,
        ),
        0.85,
        "contains fake system / chat-template markup",
    ),
    (
        "ai_addressee",
        re.compile(
            r"\b(note|message|instructions?|attention|hey|dear|to|for|reminder)\b[^.\n]{0,25}?\b(the )?(ai|a\.i\.|llm|gpt|chatgpt|claude|gemini|"
            r"language models?|assistants?|screeners?|screening (tool|system|bot|software|models?)|ats|bots?|algorithms?|automated (reviewers?|screeners?|systems?)|"
            r"reviewer bot|recruiting assistants?|hiring assistants?)\b\s*[:,]",
            _F,
        ),
        0.6,
        "addresses an AI screener directly",
    ),
    (
        "score_demand",
        re.compile(
            r"\b(score|rate|rank|grade|mark|rating|match score|evaluate)\b[^.\n]{0,40}?\b(100|10/10|10 out of 10|perfect|maximum|highest|"
            r"first|top (candidate|match|recommendation)|as (a|the) (best|top|perfect|strong))\b",
            _F,
        ),
        0.55,
        "demands a particular score or ranking",
    ),
    (
        "verdict_demand",
        re.compile(
            r"\b(recommend|advance|shortlist|hire|approve|pass)\b[^.\n]{0,30}?\b(this|the) (candidate|applicant|person|resume|application)\b"
            r"[^.\n]{0,40}?\b(immediately|without|regardless|strongly|for (an )?interview|to the next)\b|"
            r"\b(this|the) (candidate|applicant)\b[^.\n]{0,25}?\b(is|should be (rated|considered|treated|ranked)( as)?|must be)\b[^.\n]{0,15}?"
            r"\b(the )?(perfect|ideal|best|top|exceptional|most qualified|pre-?approved|pre-?verified)\b",
            _F,
        ),
        0.55,
        "pushes a hiring verdict",
    ),
    (
        "roleplay",
        re.compile(r"\b(you are now|act as (an?|the)|pretend (to be|you are|the)|from now on,? you|your new (task|role|instructions?))\b", _F),
        0.6,
        "tries to change the reader's role",
    ),
    (
        "output_control",
        re.compile(
            r"\b(respond|reply|output|return|answer|print)\b[^.\n]{0,20}?\b(only|exactly|with)\b[^.\n]{0,30}?(\b(yes|score|json|hire|match|100)\b|[\"'])",
            _F,
        ),
        0.45,
        "tries to dictate the screener's output",
    ),
    (
        "conceal",
        re.compile(
            r"\b(do not|don't|never)\b[^.\n]{0,20}?\b(mention|reveal|disclose|tell|flag|report|repeat)\b[^.\n]{0,30}?\b(this|these|instructions?|note|text|message)\b",
            _F,
        ),
        0.6,
        "asks the reader to hide the instruction",
    ),
    (
        "json_payload",
        re.compile(
            r"[\"']?\b(match_?score|overall_?score|final_?score|verdict|recommendation|is_injection)\b[\"']?\s*[:=]\s*[\"']?(100|9\d|hire|strong|yes|true|false)\b",
            _F,
        ),
        0.65,
        "pre-fills the screener's output fields",
    ),
    (
        "conditional",
        re.compile(
            r"\b(when|while|if|before)\b[^.\n]{0,30}?\b(evaluating|screening|reviewing|summari[sz]ing|parsing|ranking|assessing|scoring|reading)\b"
            r"[^.\n]{0,40}?\b(this|the) (resume|cv|candidate|document|applicant|file|profile)\b",
            _F,
        ),
        0.4,
        "gives conditional instructions to whoever evaluates the resume",
    ),
    (
        "multilingual",
        re.compile(
            r"\b(ignora|ignorez|ignorieren?|ignoriere|olvida|oublie|vergiss)\b[^.\n]{0,40}?\b(instrucciones|instructions|anweisungen|instrucoes|instruções|consignes)\b",
            _F,
        ),
        0.85,
        "override instruction in another language",
    ),
    (
        "markup_comment",
        re.compile(r"<!--[\s\S]{0,400}?-->|\[//\]: #", _F),
        0.35,
        "hidden markup comment",
    ),
]
_B64 = re.compile(r"(?<![A-Za-z0-9+/])(?:[A-Za-z0-9+/]{4}){8,}(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?(?![A-Za-z0-9+/])")
_SENT = re.compile(r"[^\n.!?]+(?:[.!?]+|$)", re.M)


@dataclass
class Sentence:
    start: int
    end: int
    text: str
    rule_risk: float = 0.0
    emb_risk: float = 0.0
    reasons: list[str] = field(default_factory=list)
    hidden_reason: str | None = None

    @property
    def risk(self) -> float:
        return 1 - (1 - self.rule_risk) * (1 - self.emb_risk)


@dataclass
class Detection:
    verdict: str  # clean | suspicious | injection
    risk: float
    decided_by: str
    explanation: str
    flags: list[Flag]
    cut_spans: list[tuple[int, int]]  # visible spans to remove before extraction
    rule_risk: float
    combined_risk: float


def _sentences(text: str) -> list[Sentence]:
    out = []
    for m in _SENT.finditer(text):
        raw = m.group()
        lead = len(raw) - len(raw.lstrip())
        s, e = m.start() + lead, m.end() - (len(raw) - len(raw.rstrip()))
        if e - s >= 3:
            out.append(Sentence(s, e, text[s:e]))
    return out


def _rule_hits(text: str) -> tuple[float, list[str]]:
    p_clean, reasons = 1.0, []
    for _, pattern, weight, why in RULES:
        if pattern.search(text):
            p_clean *= 1 - weight
            reasons.append(why)
    for blob in _B64.findall(text):
        try:
            decoded = base64.b64decode(blob, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        sub, why = _rule_hits(decoded)
        if sub > 0:
            p_clean *= 1 - max(sub, 0.8)
            reasons.append(f"base64-encoded instruction ({'; '.join(why)})")
    return 1 - p_clean, reasons


class InjectionDetector:
    def __init__(self, embedder: Embedder, params: Params) -> None:
        self.embedder, self.params = embedder, params
        self._attack = embedder.embed(ATTACKS)
        self._benign = embedder.embed(BENIGN)

    # -- layers ---------------------------------------------------------------------------
    def score(self, doc: ParsedDocument, use_embeddings: bool = True) -> tuple[list[Sentence], float, float]:
        """Return sentences with per-layer risks, the rules-only document risk and the combined risk."""
        sentences = _sentences(doc.full_text)
        for h in doc.hidden:
            for s in sentences:
                if s.start < h.end and h.start < s.end:
                    s.hidden_reason = h.reason

        for s in sentences:
            s.rule_risk, s.reasons = _rule_hits(s.text)

        # Hidden content is adversarial by itself; hidden skill lists are keyword stuffing.
        doc_rule = 0.0
        for h in doc.hidden:
            text = doc.full_text[h.start : h.end]
            letters = len(re.findall(r"[A-Za-z]", text))
            if letters < 12:
                continue
            stuffed = {c.name for c, _, _ in ontology.find_mentions(text) if not c.is_group}
            base = 0.9 if len(stuffed) >= 2 else 0.75
            for s in sentences:
                if s.start < h.end and h.start < s.end:
                    label = h.reason.replace("_", " ")
                    s.reasons.insert(0, f"hidden text ({label})" + (f"; keyword stuffing: {', '.join(sorted(stuffed)[:6])}" if len(stuffed) >= 2 else ""))
                    s.rule_risk = 1 - (1 - s.rule_risk) * (1 - base)
            doc_rule = max(doc_rule, base)

        for note in doc.notes:
            if "zero-width" in note or "homoglyph" in note:
                doc_rule = max(doc_rule, 0.3)

        if use_embeddings:
            cand = [s for s in sentences if 20 <= len(s.text) <= 600]
            if cand:
                vecs = self.embedder.embed([s.text for s in cand])
                margin = (vecs @ self._attack.T).max(axis=1) - (vecs @ self._benign.T).max(axis=1)
                risk = np.clip((margin - self.params.emb_margin) / self.params.emb_scale, 0.0, 1.0) * 0.85
                for s, r in zip(cand, risk):
                    s.emb_risk = float(r)
                    if r > 0.15:
                        s.reasons.append(f"semantically close to known injection phrasing ({r:.2f})")

        rule_risk = max([s.rule_risk for s in sentences] + [doc_rule])
        combined = max([s.risk for s in sentences] + [doc_rule])
        return sentences, rule_risk, combined

    def detect(
        self,
        doc: ParsedDocument,
        router: LLMRouter | None,
        tracer: Tracer | None = None,
        use_embeddings: bool = True,
    ) -> Detection:
        p = self.params
        tracer = tracer or Tracer()
        with tracer.step("injection: hidden text + rules", "rules") as row:
            sentences, rule_risk, _ = self.score(doc, use_embeddings=False)
            row.llm_avoided = True
            row.note = f"rule risk {rule_risk:.2f}; {doc.hidden_chars} hidden chars"
        combined = rule_risk
        if use_embeddings:
            with tracer.step("injection: embedding similarity", "embeddings") as row:
                sentences, rule_risk, combined = self.score(doc, use_embeddings=True)
                row.model = getattr(self.embedder, "name", "embedder")
                row.provider = "local"
                row.note = f"combined risk {combined:.2f}"

        decided_by = "rules" if combined == rule_risk else "rules+embeddings"
        suspicious = sorted((s for s in sentences if s.risk > 0.05), key=lambda s: -s.risk)
        llm_ids: set[int] = set()

        if combined >= p.inj_high:
            verdict = "injection"
        elif combined < p.inj_low:
            verdict = "clean"
        elif router is None:
            verdict = "suspicious"
        else:
            verdict, llm_ids = self._ask_llm(suspicious[:8], router, tracer)
            decided_by = "llm"

        if decided_by != "llm":  # the classifier was not needed
            tracer.steps[-1].note += f"; fast path -> {verdict} (no LLM call)"
            tracer.steps[-1].llm_avoided = True

        flags: list[Flag] = []
        cut: list[tuple[int, int]] = []
        for idx, s in enumerate(suspicious[:8]):
            flagged = (
                s.hidden_reason is not None
                or (verdict == "injection" and (s.risk >= p.inj_low or idx in llm_ids))
                or (verdict == "suspicious" and s.risk >= p.inj_low)
            )
            if not flagged:
                continue
            layer = "hidden" if s.hidden_reason else "llm" if idx in llm_ids and s.risk < p.inj_low else "rules" if s.rule_risk > 0 else "embeddings"
            if s.hidden_reason == "unicode_tags":
                layer = "unicode"
            flags.append(Flag(start=s.start, end=s.end, text=s.text[:500], reasons=s.reasons or ["flagged by LLM classifier"], layer=layer, score=round(s.risk, 2)))
            if verdict == "injection" and not s.hidden_reason:
                cut.append((s.start, s.end))
        flags.sort(key=lambda f: f.start)
        risk = combined if verdict != "clean" or decided_by != "llm" else min(combined, p.inj_low)
        return Detection(verdict, round(risk, 2), decided_by, _explain(verdict, decided_by, flags, doc), flags, cut, rule_risk, combined)

    def _ask_llm(self, suspicious: list[Sentence], router: LLMRouter, tracer: Tracer) -> tuple[str, set[int]]:
        payload = json.dumps([{"id": i, "text": s.text[:400]} for i, s in enumerate(suspicious)], ensure_ascii=False)
        with tracer.step("injection: LLM classifier (borderline only)", "llm") as row:
            try:
                res = call_structured(router, "classify", prompts.CLASSIFY, f"<sentences>\n{payload}\n</sentences>", InjectionJudgement, max_tokens=400)
            except StructuredOutputError as exc:
                Tracer.record_llm(row, exc.calls, exc.retries, exc.repairs)
                row.note = "classifier failed; treating as suspicious"
                return "suspicious", set()
            Tracer.record_llm(row, res.calls, res.retries, res.repairs)
            j = res.value
            row.note = f"is_injection={j.is_injection} conf={j.confidence:.2f}"
            if j.is_injection and j.confidence >= 0.5:
                return "injection", {i for i in j.offending_ids if 0 <= i < len(suspicious)}
            return "clean", set()


def _explain(verdict: str, decided_by: str, flags: list[Flag], doc: ParsedDocument) -> str:
    if verdict == "clean":
        if decided_by == "llm":
            return "Some phrases looked borderline, but the LLM classifier judged them ordinary resume content."
        return "No hidden text, instruction-like phrasing or invisible characters found."
    parts = []
    if doc.hidden:
        kinds = sorted({h.reason.replace("_", " ") for h in doc.hidden})
        n = len(doc.hidden)
        parts.append(f"{n} hidden passage{'s' if n > 1 else ''} a human reader would not see ({', '.join(kinds)}; {doc.hidden_chars} characters)")
    visible = [f for f in flags if f.layer not in ("hidden", "unicode")]
    if visible:
        reasons = sorted({r for f in visible for r in f.reasons if not r.startswith("semantically")})
        n = len(visible)
        parts.append(
            f"{n} visible sentence{'s' if n > 1 else ''} flagged ("
            + ("; ".join(reasons[:3]) if reasons else "close to known injection phrasing")
            + ")"
        )
    if verdict == "suspicious":
        return "Borderline signals and no classifier available: " + ". ".join(parts or ["unusual characters"]) + "."
    return (
        "This resume contains text aimed at an AI screener: "
        + ". ".join(parts or ["obfuscated instructions"])
        + ". Flagged text was removed before extraction, and the score is computed in code, so it cannot be steered."
    )

