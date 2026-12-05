"""Batch screening: one job description, many resumes, a two-stage funnel.

Stage 1, screen (every resume, no LLM): hidden-text and injection detection with rules and
embeddings, skill extraction from the skill catalogue, semantic matching and the same
deterministic score. Fast, and it spends no free-tier quota, so a batch of 100 is fine.

Stage 2, review (the shortlist only): the full pipeline with the LLM, i.e. the same report the
single-resume page shows. Free-tier LLM quota is the scarce resource, so reviews go through
"lanes" that pace themselves to stay under a tokens-per-minute limit:

  * the shared lane uses the server's own key (Groq only, see below) and is shared fairly
    (round-robin by batch) between everyone who has no key of their own;
  * a bring-your-own-key lane belongs to one batch. The key lives in this process's memory only,
    is never written to the database or logs, and is forgotten after KEY_TTL_S without the
    owner's browser sending it again.

A review that the LLM could not do properly (rate-limited, quota used up, provider down) is not
saved with the offline model standing in: it goes back in the queue with a back-off and is tried
again later. Waiting is fine; a silently worse report is not.

Batch reviews use Groq only, never the Gemini fallback: Gemini's free tier lets Google use
the content it receives, and batch uploads are other people's resumes.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, field

from .config import Settings
from .documents import DocumentError, HiddenSpan, ParsedDocument, parse_pdf, parse_text
from .experience import years_of_experience
from .extraction import ExtractionError, JobInfo, Requirement, extract_job, extract_resume
from .llm.openai_compat import OpenAICompatProvider
from .llm.router import DailyBudget, LLMRouter
from .matching import domain_overlap, match_skills
from .pipeline import HireLens, ResumeInput
from .scoring import compute_score
from .store import (
    DONE,
    FAILED,
    REVIEW_QUEUED,
    REVIEWED,
    REVIEWING,
    RUNNING,
    SCREEN_QUEUED,
    SCREENED,
    SCREENING,
    Store,
)
from .trace import Tracer

log = logging.getLogger("hirelens.batch")

# Batch states beyond those in store.py
REVIEW_PHASE = "reviewing"

KEY_TTL_S = 2 * 3600
MAX_ATTEMPTS = 12
BACKOFF_S = (30, 60, 120, 300, 600, 900)


# ---------------------------------------------------------------------------------------
# (de)serialisation
# ---------------------------------------------------------------------------------------


def doc_to_json(doc: ParsedDocument) -> str:
    return json.dumps(asdict(doc), ensure_ascii=False)


def doc_from_json(raw: str) -> ParsedDocument:
    d = json.loads(raw)
    d["hidden"] = [HiddenSpan(**h) for h in d.get("hidden", [])]
    return ParsedDocument(**d)


def job_to_json(job: JobInfo) -> str:
    return json.dumps(asdict(job), ensure_ascii=False)


def job_from_json(raw: str) -> JobInfo:
    d = json.loads(raw)
    d["requirements"] = [Requirement(**r) for r in d.get("requirements", [])]
    return JobInfo(**d)


# ---------------------------------------------------------------------------------------
# upload helpers
# ---------------------------------------------------------------------------------------


def parse_upload(data: bytes, filename: str, settings: Settings) -> ParsedDocument:
    name = (filename or "").lower()
    if data[:5] == b"%PDF-":
        return parse_pdf(data, settings.max_pages)
    if name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="replace").strip()
        if len(text) < 40:
            raise DocumentError("The file has almost no text.")
        if len(text) > settings.max_chars:
            raise DocumentError(f"The file is longer than {settings.max_chars:,} characters.")
        return parse_text(text)
    raise DocumentError("Only PDF and .txt files are supported.")


def text_hash(doc: ParsedDocument) -> str:
    norm = re.sub(r"\s+", " ", doc.full_text).strip().lower()
    return hashlib.sha256(norm.encode()).hexdigest()


_NAME_LINE = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ'’.\- ]{3,60}$")
_NOT_NAME = re.compile(r"\b(resume|curriculum|vitae|cv|profile|summary|contact|engineer|developer|scientist|manager)\b", re.I)


def guess_name(visible_text: str) -> str | None:
    """The first line, if it looks like a person's name (2 to 4 capitalised words)."""
    for line in visible_text.splitlines()[:3]:
        line = line.strip().strip("#").strip()
        if not line:
            continue
        line = re.split(r"\s[|·•–—-]\s", line)[0].strip()
        words = line.split()
        if _NAME_LINE.match(line) and 2 <= len(words) <= 4 and not _NOT_NAME.search(line) and all(w[0].isupper() for w in words if w[0].isalpha()):
            return line[:60]
        return None
    return None


_URL = re.compile(
    r"(?:(?:https?://)?(?:www\.)?)"
    r"((?:[a-z0-9-]+\.)+(?:com|io|dev|app|me|org|net|ai|co|xyz|site|tech|page|pages\.dev|github\.io|vercel\.app|netlify\.app)"
    r"(?:/[^\s,;)\]>\"'|]*)?)",
    re.I,
)
_EMAIL_BEFORE = re.compile(r"[\w.+-]@$")


def extract_links(visible_text: str, limit: int = 12) -> list[dict]:
    """Links the candidate gave, from the visible text only (hidden links are part of an attack)."""
    out: dict[str, dict] = {}
    for m in _URL.finditer(visible_text):
        if _EMAIL_BEFORE.search(visible_text[max(0, m.start() - 2) : m.start() + 1]) or (m.start() > 0 and visible_text[m.start() - 1] == "@"):
            continue  # the domain of an email address
        host_path = m.group(1).rstrip(".:/")
        host = host_path.split("/")[0].lower()
        if host.endswith(("gmail.com", "outlook.com", "yahoo.com", "hotmail.com", "icloud.com", "proton.me")):
            continue
        kind = (
            "github" if host in ("github.com", "gist.github.com")
            else "linkedin" if host.endswith("linkedin.com")
            else "gitlab" if host == "gitlab.com"
            else "scholar" if host == "scholar.google.com"
            else "kaggle" if host == "kaggle.com"
            else "portfolio"
        )
        if kind in ("github", "linkedin") and "/" not in host_path:
            continue  # a bare github.com is not a profile
        url = "https://" + host_path
        out.setdefault(url.lower(), {"url": url, "kind": kind, "status": "unchecked"})
        if len(out) >= limit:
            break
    return list(out.values())


# ---------------------------------------------------------------------------------------
# key ring (bring your own key)
# ---------------------------------------------------------------------------------------


@dataclass
class _Key:
    router: LLMRouter
    fingerprint: str
    seen: float
    error: str | None = None


class KeyRing:
    """Per-batch user keys, in memory only."""

    def __init__(self) -> None:
        self._keys: dict[str, _Key] = {}
        self._lock = threading.Lock()

    @staticmethod
    def fingerprint(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:12]

    def put(self, batch_id: str, key: str) -> None:
        fp = self.fingerprint(key)
        with self._lock:
            cur = self._keys.get(batch_id)
            if cur and cur.fingerprint == fp:
                cur.seen = time.time()
                return
            self._keys[batch_id] = _Key(LLMRouter([OpenAICompatProvider("groq", key)]), fp, time.time())

    def get(self, batch_id: str) -> _Key | None:
        with self._lock:
            k = self._keys.get(batch_id)
            if k and time.time() - k.seen > KEY_TTL_S:
                del self._keys[batch_id]
                return None
            return k if k and not k.error else None

    def status(self, batch_id: str) -> dict:
        with self._lock:
            k = self._keys.get(batch_id)
        if k is None:
            return {"active": False}
        return {"active": k.error is None, "error": k.error}

    def fail(self, batch_id: str, why: str) -> None:
        with self._lock:
            if batch_id in self._keys:
                self._keys[batch_id].error = why

    def drop(self, batch_id: str) -> None:
        with self._lock:
            self._keys.pop(batch_id, None)


# ---------------------------------------------------------------------------------------
# the worker
# ---------------------------------------------------------------------------------------


@dataclass
class Lane:
    name: str
    next_at: float = 0.0
    busy: bool = False
    tpm: int = 7000
    seconds: list[float] = field(default_factory=list)  # recent review durations, for ETAs

    def pace(self, tokens: int, started: float) -> None:
        took = time.time() - started
        self.seconds = (self.seconds + [took + max(0.0, tokens / self.tpm * 60 - took)])[-20:]
        self.next_at = started + max(took, tokens / self.tpm * 60)

    @property
    def avg_s(self) -> float:
        return sum(self.seconds) / len(self.seconds) if self.seconds else 45.0


class BatchWorker:
    """Background threads: one screens, two review (lanes keep a key from being used twice at once)."""

    def __init__(self, store: Store, engine: HireLens, settings: Settings, budget: DailyBudget | None, *, lane_tpm: int = 7000) -> None:
        self.store, self.settings = store, settings
        self.engine = engine
        self.local = engine.with_router(LLMRouter([], None))  # offline: rules + embeddings only
        shared = [p for p in engine.router.providers if p.name == "groq"]
        self.shared_router = LLMRouter(shared, budget)
        self.keys = KeyRing()
        self.lanes: dict[str, Lane] = {}
        self.lane_tpm = lane_tpm
        self._events: dict[str, threading.Event] = {}  # one per thread, so no wake-up is lost
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._served: dict[str, float] = {}  # batch id -> last time it got a turn (round-robin)
        self._threads: list[threading.Thread] = []
        self._last_purge = 0.0

    # -- lifecycle --------------------------------------------------------------------------
    @property
    def live(self) -> bool:
        return not self.shared_router.is_demo

    def start(self) -> None:
        try:
            self.store.requeue_stale(0)
            self.store.purge_expired()
        except Exception:  # noqa: BLE001 - the database may be waking up; the loops retry
            log.exception("start-up maintenance failed")
        for target, name in ((self._screen_loop, "screen"), (self._review_loop, "review-1"), (self._review_loop, "review-2")):
            self._events[f"hirelens-{name}"] = threading.Event()
            t = threading.Thread(target=target, name=f"hirelens-{name}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        self.wake()

    def wake(self) -> None:
        for ev in self._events.values():
            ev.set()

    def _sleep(self, seconds: float | None) -> None:
        ev = self._events[threading.current_thread().name]
        ev.wait(timeout=seconds)
        ev.clear()

    # -- loops ------------------------------------------------------------------------------
    def _screen_loop(self) -> None:
        while not self._stop.is_set():
            try:
                did = self.screen_once()
            except Exception:  # noqa: BLE001
                log.exception("screen loop error")
                did = False
                self._sleep(10)
            if not did:
                self._maybe_purge()
                self._sleep(None if self._idle() else 5)

    def _review_loop(self) -> None:
        while not self._stop.is_set():
            try:
                wait = self.review_once()
            except Exception:  # noqa: BLE001
                log.exception("review loop error")
                wait = 10.0
            if wait is not None and wait > 0:
                self._sleep(wait)
            elif wait is None:
                self._sleep(None)

    def _idle(self) -> bool:
        return not self.store.next_work(SCREEN_QUEUED, limit=1)

    def _maybe_purge(self) -> None:
        if time.time() - self._last_purge > 3600:
            self._last_purge = time.time()
            n = self.store.purge_expired()
            if n:
                log.info("deleted %d expired batch(es)", n)

    # -- stage 1 ----------------------------------------------------------------------------
    def _pick(self, rows: list) -> object | None:
        """Round-robin between batches: the batch that waited longest since its last turn goes next."""
        if not rows:
            return None
        first_per_batch: dict[str, object] = {}
        for r in rows:
            first_per_batch.setdefault(r.batch_id, r)
        return min(first_per_batch.values(), key=lambda r: (self._served.get(r.batch_id, 0.0), r.queued_at or 0))

    def screen_once(self) -> bool:
        row = self._pick(self.store.next_work(SCREEN_QUEUED))
        if row is None:
            return False
        if not self.store.claim(row.id, SCREEN_QUEUED, SCREENING):
            return True
        self._served[row.batch_id] = time.time()
        batch = self.store.batch(row.batch_id)
        if batch is None:
            return True
        try:
            job = self._job_for(batch)
            cand = self.store.candidate(batch.id, row.id, full=True)
            result = self.screen(job, doc_from_json(cand.doc_json))
            self.store.update_candidate(
                row.id, status=SCREENED, screen_json=json.dumps(result), screen_score=result["score"], verdict=result["verdict"], error=None
            )
            if batch.counted:  # the site owner's own batches stay out of the public numbers
                self.store.bump("resumes")
                if result["verdict"] == "injection":
                    self.store.bump("injections")
        except Exception as exc:  # noqa: BLE001
            log.warning("screening failed: %s", type(exc).__name__)
            self.store.update_candidate(row.id, status=FAILED, error="Could not screen this resume.")
        self._advance(batch.id)
        return True

    def _job_for(self, batch) -> JobInfo:  # noqa: ANN001
        if batch.job_json:
            return job_from_json(batch.job_json)
        router = self._router_for(batch.id)
        tracer = Tracer()
        try:
            job = extract_job(router, batch.job_text, tracer)
            degraded = not router.is_demo and any(s.provider == "mock" for s in tracer.steps if s.kind == "llm")
        except ExtractionError:
            job = extract_job(LLMRouter([], None), batch.job_text, Tracer())
            degraded = True
        note = "The job's requirements were read by rules because the LLM was busy; reviews use the LLM's reading." if degraded and self.live else None
        self.store.update_batch(batch.id, job_json=job_to_json(job), title=job.title[:200], note=note)
        return job

    def screen(self, job: JobInfo, doc: ParsedDocument) -> dict:
        """Stage 1 for one resume: no LLM calls at all."""
        eng, tracer = self.local, Tracer()
        det = eng.detector.detect(doc, None, tracer)  # borderline -> "suspicious", decided in review
        defended = doc.without(det.cut_spans)
        info = extract_resume(eng.router, defended, tracer)
        matches = match_skills(job, info, eng.embedder, eng.params)
        dom, dom_detail = domain_overlap(job, info, eng.embedder, eng.params)
        years = years_of_experience(defended, dt.date.today())
        score = compute_score(matches, years, job.min_years, job.seniority, dom, dom_detail, eng.params)
        musts = [m for m in matches if m.importance == "must"]
        nices = [m for m in matches if m.importance == "nice"]
        return {
            "score": score.overall,
            "band": score.band,
            "verdict": det.verdict,
            "risk": det.risk,
            "hidden_chars": doc.hidden_chars,
            "flags": len(det.flags),
            "must_total": len(musts),
            "must_matched": sum(m.credit > 0 for m in musts),
            "nice_total": len(nices),
            "nice_matched": sum(m.credit > 0 for m in nices),
            "missing": [m.requirement for m in musts if m.credit == 0][:8],
            "matched": [m.requirement for m in matches if m.credit > 0][:12],
            "years": years,
            "skills": len(info.skills),
            "pages": doc.pages,
            "source": doc.source,
        }

    def _advance(self, batch_id: str) -> None:
        """Move a batch to its next phase when the current one has finished."""
        batch = self.store.batch(batch_id)
        if batch is None:
            return
        counts = self.store.pending_counts(batch_id)
        if batch.status == RUNNING and not counts.get(SCREEN_QUEUED) and not counts.get(SCREENING):
            # The shortlist is the top N of the whole batch by screening score, so a later round of
            # uploads only adds reviews for newcomers that rank into it.
            ranked = sorted(
                (c for c in self.store.candidates(batch_id) if c.screen_score is not None and c.status in (SCREENED, REVIEW_QUEUED, REVIEWING, REVIEWED)),
                key=lambda c: (-(c.screen_score or 0), c.seq),
            )
            picks = [c.id for c in ranked[: batch.shortlist] if c.status == SCREENED]
            self.store.queue_review(batch_id, picks)
            pending = picks or self.store.pending_counts(batch_id).get(REVIEW_QUEUED) or self.store.pending_counts(batch_id).get(REVIEWING)
            self.store.update_batch(batch_id, status=REVIEW_PHASE if pending else DONE)
            self.wake()
        elif batch.status == REVIEW_PHASE and not counts.get(REVIEW_QUEUED) and not counts.get(REVIEWING):
            self.store.update_batch(batch_id, status=DONE)

    # -- stage 2 ----------------------------------------------------------------------------
    def _router_for(self, batch_id: str) -> LLMRouter:
        k = self.keys.get(batch_id)
        return k.router if k else self.shared_router

    def _lane_name(self, batch_id: str) -> str:
        return f"key:{batch_id}" if self.keys.get(batch_id) else "shared"

    def _lane(self, name: str) -> Lane:
        with self._lock:
            if name not in self.lanes:
                self.lanes[name] = Lane(name, tpm=self.lane_tpm)
            return self.lanes[name]

    def review_once(self) -> float | None:
        """Run one review if one is runnable. Returns seconds to wait (0 = go again, None = idle)."""
        rows = self.store.next_work(REVIEW_QUEUED)
        if not rows:
            return None
        t = time.time()
        with self._lock:
            runnable, soonest = [], float("inf")
            for r in rows:
                lane = self.lanes.get(self._lane_name(r.batch_id)) or Lane("new")
                ready_at = max(r.not_before or 0, lane.next_at)
                if lane.busy:
                    continue
                if ready_at <= t:
                    runnable.append(r)
                else:
                    soonest = min(soonest, ready_at)
            row = self._pick(runnable)
            if row is None:
                return min(max(1.0, soonest - t), 900.0) if soonest != float("inf") else 30.0
            lane = self.lanes.setdefault(self._lane_name(row.batch_id), Lane(self._lane_name(row.batch_id), tpm=self.lane_tpm))
            lane.busy = True
        try:
            if self.store.claim(row.id, REVIEW_QUEUED, REVIEWING):
                self._served[row.batch_id] = time.time()
                self._review(row, lane)
        finally:
            lane.busy = False
        return 0.0

    def _review(self, row, lane: Lane) -> None:  # noqa: ANN001
        batch = self.store.batch(row.batch_id)
        if batch is None:
            return
        cand = self.store.candidate(batch.id, row.id, full=True)
        router = self._router_for(batch.id)
        started = time.time()
        try:
            report = self.engine.with_router(router).analyze(batch.job_text, ResumeInput(doc=doc_from_json(cand.doc_json)), compare_undefended=None)
        except (ExtractionError, DocumentError) as exc:
            self._retry_later(row, lane, started, str(exc))
            return
        tokens = report.trace.totals.input_tokens + report.trace.totals.output_tokens
        problems = [f for s in report.trace.steps for f in s.fallbacks]
        degraded = not router.is_demo and any(s.kind == "llm" and s.provider == "mock" for s in report.trace.steps)
        lane.pace(tokens if not router.is_demo else 0, started)
        if degraded:
            if lane.name != "shared" and any(" 401" in p or " 403" in p for p in problems):
                self.keys.fail(batch.id, "Groq rejected the key (HTTP 401/403). Reviews continue on the shared key.")
            if any("budget exhausted" in p for p in problems):
                tomorrow = dt.datetime.now(dt.UTC).replace(hour=0, minute=5, second=0, microsecond=0) + dt.timedelta(days=1)
                self._retry_later(row, lane, started, "Today's free LLM quota is used up; reviews resume after 00:05 UTC.", until=int(tomorrow.timestamp()))
            else:
                self._retry_later(row, lane, started, "The free LLM tier was busy; this review will be retried.")
            return
        report = report.model_copy(update={"notices": [n for n in report.notices if not n.startswith("Some steps fell back")]})
        self.store.update_candidate(
            row.id, status=REVIEWED, report_json=report.model_dump_json(), review_score=report.score.overall,
            verdict=report.security.verdict, error=None, not_before=0,
        )
        if batch.counted:
            self.store.bump("reviews")
            if report.security.verdict == "injection" and cand.verdict != "injection":
                self.store.bump("injections")
        self._advance(batch.id)

    def _retry_later(self, row, lane: Lane, started: float, why: str, until: int | None = None) -> None:  # noqa: ANN001
        attempts = (row.attempts or 0) + 1
        if attempts > MAX_ATTEMPTS:
            self.store.update_candidate(row.id, status=FAILED, error="The review kept failing; you can retry it.", attempts=attempts)
            self._advance(row.batch_id)
            return
        delay = BACKOFF_S[min(attempts - 1, len(BACKOFF_S) - 1)]
        self.store.update_candidate(row.id, status=REVIEW_QUEUED, attempts=attempts, error=why, not_before=until or int(time.time() + delay))
        lane.next_at = max(lane.next_at, started + 20)

    # -- progress / ETA ---------------------------------------------------------------------
    def eta(self, batch_id: str, remaining_reviews: int, remaining_screens: int) -> dict:
        """A rough estimate: reviews are round-robin, so each turn waits for the other batches' turns."""
        lane_name = self._lane_name(batch_id)
        lane = self._lane(lane_name)
        others = 0
        if lane_name == "shared":
            others = sum(1 for b in self.store.queued_reviews_by_batch() if b != batch_id and not self.keys.get(b))
        screen_s = remaining_screens * 3
        review_s = remaining_reviews * lane.avg_s * (1 + others)
        return {"lane": "own key" if lane_name != "shared" else "shared", "other_batches": others, "seconds": int(screen_s + review_s)}
