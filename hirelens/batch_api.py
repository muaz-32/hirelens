"""HTTP API for batch screening (see batch.py for how a batch is processed).

Access model: there are no accounts. A batch id is a 128-bit random token, and knowing it is
what grants access, like an unlisted link. The browser that created a batch remembers its id.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .batch import REVIEW_PHASE, BatchWorker, doc_to_json, extract_links, guess_name, parse_upload, text_hash
from .config import Settings
from .documents import DocumentError
from .limits import RateLimiter
from .store import DONE, DRAFT, FAILED, REVIEW_QUEUED, REVIEWED, REVIEWING, RUNNING, SCREEN_QUEUED, SCREENED, SCREENING, UPLOADED, Store

log = logging.getLogger("hirelens.api")

GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"


class NewBatch(BaseModel):
    job_text: str = Field(min_length=1)
    shortlist: int = Field(default=10, ge=0, le=25)
    blind: bool = False


class KeyIn(BaseModel):
    key: str = Field(min_length=20, max_length=200)


def owner_request(request: Request) -> bool:
    """The site owner's own browser can opt out of the public usage numbers (switch on /admin)."""
    return request.headers.get("x-no-count") == "1"


def _safe(fn: Callable[..., Any], *args: Any) -> None:
    """Usage counters must never break a request."""
    try:
        fn(*args)
    except Exception:  # noqa: BLE001
        log.warning("stats update failed", exc_info=True)


def make_router(store: Store, get_worker: Callable[[], BatchWorker], settings: Settings, client_ip: Callable[[Request], str]) -> APIRouter:
    r = APIRouter(prefix="/api")
    batch_limiter = RateLimiter(settings.batch_per_minute, settings.batch_per_day)
    upload_limiter = RateLimiter(settings.upload_per_minute, settings.upload_per_day)
    stats_cache: dict[str, Any] = {"at": 0.0, "value": None}

    def limit(limiter: RateLimiter, request: Request) -> None:
        ok, retry = limiter.check(client_ip(request))
        if not ok:
            raise HTTPException(429, f"Too many requests. Try again in {retry} seconds.", headers={"Retry-After": str(retry)})

    def get_batch(bid: str):  # noqa: ANN202
        if not (10 <= len(bid) <= 40):
            raise HTTPException(404, "No such batch. It may have expired or been deleted.")
        batch = store.batch(bid)
        if batch is None:
            raise HTTPException(404, "No such batch. It may have expired or been deleted.")
        return batch

    def refresh_key(request: Request, bid: str) -> None:
        key = request.headers.get("x-groq-key")
        if key and 20 <= len(key) <= 200:
            get_worker().keys.put(bid, key)

    def light(c) -> dict:  # noqa: ANN001
        return {
            "id": c.id,
            "seq": c.seq,
            "filename": c.filename,
            "name": c.name,
            "links": c.json("links_json") or [],
            "status": c.status,
            "screen": c.json("screen_json"),
            "review_score": c.review_score,
            "verdict": c.verdict,
            "error": c.error,
            "retry_at": c.not_before if c.status == REVIEW_QUEUED and c.not_before else None,
        }

    def summary(batch, cands: list) -> dict:  # noqa: ANN001
        counts: dict[str, int] = {}
        for c in cands:
            counts[c.status] = counts.get(c.status, 0) + 1
        to_screen = counts.get(SCREEN_QUEUED, 0) + counts.get(SCREENING, 0)
        to_review = counts.get(REVIEW_QUEUED, 0) + counts.get(REVIEWING, 0)
        eta = get_worker().eta(batch.id, to_review, to_screen) if batch.status in (RUNNING, REVIEW_PHASE) else None
        return {
            "id": batch.id,
            "status": batch.status,
            "title": batch.title,
            "job_text": batch.job_text,
            "created_at": batch.created_at,
            "expires_at": batch.expires_at,
            "shortlist": batch.shortlist,
            "blind": bool(batch.blind),
            "note": batch.note,
            "mode": "live" if get_worker().live or get_worker().keys.get(batch.id) else "demo",
            "key": get_worker().keys.status(batch.id),
            "counts": {
                "total": len(cands),
                "screened": sum(1 for c in cands if c.screen_json),
                "to_screen": to_screen,
                "reviewed": counts.get(REVIEWED, 0),
                "to_review": to_review,
                "reviewing": counts.get(REVIEWING, 0),
                "failed": counts.get(FAILED, 0),
                "not_started": counts.get(UPLOADED, 0),
            },
            "room": {"files": max(0, settings.batch_max - len(cands)), "bytes": max(0, settings.batch_max_bytes - int(batch.upload_bytes or 0))},
            "eta": eta,
            "candidates": [light(c) for c in cands],
        }

    # -- batches ------------------------------------------------------------------------------
    @r.post("/batches", status_code=201)
    def create_batch(body: NewBatch, request: Request) -> dict:
        job = body.job_text.strip()
        if len(job) < 40:
            raise HTTPException(422, "The job description is too short.")
        if len(job) > settings.max_chars:
            raise HTTPException(413, f"The job description is longer than {settings.max_chars:,} characters.")
        limit(batch_limiter, request)
        counted = not owner_request(request)
        ch = store.client_hash(request.headers.get("x-client-id")) if counted else None
        _safe(store.touch_client, ch)
        batch = store.create_batch(job, body.shortlist, body.blind, ch, counted=counted)
        return summary(batch, [])

    @r.get("/batches/{bid}")
    def read_batch(bid: str, request: Request) -> dict:
        batch = get_batch(bid)
        refresh_key(request, bid)
        return summary(batch, store.candidates(bid))

    @r.delete("/batches/{bid}", status_code=204)
    def delete_batch(bid: str) -> None:
        get_batch(bid)
        get_worker().keys.drop(bid)
        store.delete_batch(bid)

    @r.post("/batches/{bid}/resumes", status_code=201)
    async def upload(bid: str, request: Request, file: UploadFile = File(...)) -> dict:
        batch = get_batch(bid)  # resumes can be added in rounds, also after the batch has started
        if store.count(bid) >= settings.batch_max:
            raise HTTPException(413, f"A batch holds at most {settings.batch_max} resumes. Start a new batch for more.")
        limit(upload_limiter, request)
        data = await file.read(settings.max_upload_bytes + 1)
        await file.close()
        filename = (file.filename or "resume").split("/")[-1].split("\\")[-1][:120]
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, f"{filename} is larger than {settings.max_upload_bytes // 1_000_000} MB.")
        if int(batch.upload_bytes or 0) + len(data) > settings.batch_max_bytes:
            raise HTTPException(413, f"This batch has reached its {settings.batch_max_bytes // 1_000_000} MB upload limit. Start a new batch for more.")
        size = len(data)
        try:
            doc = await run_in_threadpool(parse_upload, data, filename, settings)
        except DocumentError as exc:
            raise HTTPException(422, f"{filename}: {exc}") from exc
        del data
        h = text_hash(doc)
        if (dup := store.find_duplicate(bid, h)) is not None:
            raise HTTPException(409, f"{filename} has the same text as {dup.filename}, which is already in this batch.")
        visible = doc.visible_text
        cand = store.add_candidate(bid, filename, doc_to_json(doc), h, guess_name(visible), extract_links(visible), size=size)
        return light(cand)

    @r.delete("/batches/{bid}/resumes/{cid}", status_code=204)
    def remove(bid: str, cid: str) -> None:
        get_batch(bid)
        if not store.remove_candidate(bid, cid):
            raise HTTPException(409, "Only resumes in a batch that hasn't started can be removed.")

    @r.post("/batches/{bid}/start")
    def start(bid: str, request: Request) -> dict:
        """Start the batch, or a later round: screen every resume uploaded since the last start."""
        get_batch(bid)
        refresh_key(request, bid)
        if not store.pending_counts(bid).get(UPLOADED):
            raise HTTPException(422, "Add at least one resume first.")
        store.set_status(bid, UPLOADED, SCREEN_QUEUED)
        store.update_batch(bid, status=RUNNING)
        get_worker().wake()
        return summary(store.batch(bid), store.candidates(bid))

    @r.get("/batches/{bid}/candidates/{cid}")
    def candidate(bid: str, cid: str) -> dict:
        get_batch(bid)
        c = store.candidate(bid, cid, full=True)
        if c is None:
            raise HTTPException(404, "No such candidate in this batch.")
        out = light(c)
        out["report"] = c.json("report_json")
        return out

    @r.post("/batches/{bid}/candidates/{cid}/review")
    def request_review(bid: str, cid: str, request: Request) -> dict:
        batch = get_batch(bid)
        refresh_key(request, bid)
        if not store.queue_review(bid, [cid]):
            c = store.candidate(bid, cid)
            if c is None:
                raise HTTPException(404, "No such candidate in this batch.")
            if c.status in (REVIEW_QUEUED, REVIEWING, REVIEWED):
                return light(c)
            raise HTTPException(409, "This resume hasn't been screened yet.")
        if batch.status == DONE:
            store.update_batch(bid, status=REVIEW_PHASE)
        get_worker().wake()
        return light(store.candidate(bid, cid))

    @r.post("/batches/{bid}/key")
    async def set_key(bid: str, body: KeyIn) -> dict:
        get_batch(bid)
        key = body.key.strip()
        if not key.startswith("gsk_"):
            raise HTTPException(422, "That doesn't look like a Groq key (they start with gsk_).")
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(GROQ_MODELS_URL, headers={"Authorization": f"Bearer {key}"})  # lists models; uses no tokens
        except httpx.HTTPError as exc:
            raise HTTPException(502, "Couldn't reach Groq to check the key. Try again.") from exc
        if resp.status_code in (401, 403):
            raise HTTPException(422, "Groq rejected this key.")
        if resp.status_code >= 400:
            raise HTTPException(502, f"Groq answered HTTP {resp.status_code} when checking the key.")
        get_worker().keys.put(bid, key)
        get_worker().wake()
        return get_worker().keys.status(bid)

    @r.delete("/batches/{bid}/key", status_code=204)
    def drop_key(bid: str) -> None:
        get_batch(bid)
        get_worker().keys.drop(bid)

    # -- public usage numbers -------------------------------------------------------------------
    @r.get("/stats")
    def stats() -> dict:
        if stats_cache["value"] is None or time.time() - stats_cache["at"] > 120:
            try:
                stats_cache["value"] = store.stats()
                stats_cache["at"] = time.time()
            except Exception:  # noqa: BLE001
                log.warning("stats unavailable", exc_info=True)
                if stats_cache["value"] is None:
                    raise HTTPException(503, "Usage numbers are unavailable right now.") from None
        return stats_cache["value"]

    return r


__all__ = ["make_router", "SCREENED", "_safe"]
