"""FastAPI app: JSON API plus the static single-page UI.

Privacy: uploaded files are read into memory, analysed and dropped with the request. Nothing
is written to disk, and resume text is never logged or cached.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .config import get_settings
from .documents import DocumentError
from .extraction import ExtractionError
from .limits import RateLimiter
from .llm.router import DailyBudget
from .pipeline import HireLens, ResumeInput
from .samples import SAMPLES
from .schemas import Report

log = logging.getLogger("hirelens")
STATIC = Path(__file__).resolve().parent.parent / "static"

settings = get_settings()
budget = DailyBudget(settings.daily_llm_budget)
limiter = RateLimiter(settings.rate_per_minute, settings.rate_per_day)
_engine: HireLens | None = None


def engine() -> HireLens:
    global _engine
    if _engine is None:
        _engine = HireLens(settings=settings, budget=budget)
    return _engine


@asynccontextmanager
async def lifespan(_: FastAPI):  # noqa: ANN201
    await run_in_threadpool(engine)  # load the embedding model before the first visitor arrives
    yield


app = FastAPI(title="HireLens", version="1.0.0", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)


@app.middleware("http")
async def security_headers(request: Request, call_next):  # noqa: ANN001, ANN201
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; script-src 'self'; frame-ancestors *"
    )
    return response


def _client_ip(request: Request) -> str:
    if settings.trust_proxy:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _rate_limit(request: Request) -> None:
    ok, retry = limiter.check(_client_ip(request))
    if not ok:
        raise HTTPException(429, f"Rate limit reached. Try again in {retry} seconds.", headers={"Retry-After": str(retry)})


def _check_text(name: str, text: str, minimum: int = 40) -> str:
    text = (text or "").strip()
    if len(text) < minimum:
        raise HTTPException(422, f"The {name} is too short.")
    if len(text) > settings.max_chars:
        raise HTTPException(413, f"The {name} is longer than {settings.max_chars:,} characters.")
    return text


def _run(job: str, resume: ResumeInput) -> Report:
    try:
        return engine().analyze(job, resume)
    except DocumentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ExtractionError as exc:
        raise HTTPException(502, str(exc)) from exc


@app.get("/api/health")
def health() -> dict:
    eng = engine()
    return {
        "status": "ok",
        "mode": "demo" if eng.router.is_demo else "live",
        "providers": [p.name for p in eng.router.providers] or ["mock"],
        "embedder": getattr(eng.embedder, "name", "unknown"),
        "llm_budget_remaining_today": budget.remaining,
        "limits": {
            "max_upload_bytes": settings.max_upload_bytes,
            "max_pages": settings.max_pages,
            "max_chars": settings.max_chars,
            "per_minute": settings.rate_per_minute,
            "per_day": settings.rate_per_day,
        },
    }


@app.get("/api/samples")
def list_samples() -> list[dict]:
    return [
        {"id": s.id, "label": s.label, "description": s.description, "job": s.job, "resume": s.resume_text, "is_pdf": s.is_pdf}
        for s in SAMPLES.values()
    ]


@app.get("/api/samples/{sample_id}/resume.pdf")
def sample_pdf(sample_id: str) -> Response:
    sample = SAMPLES.get(sample_id)
    if not sample:
        raise HTTPException(404, "Unknown sample.")
    return Response(sample.pdf(), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{sample_id}-resume.pdf"'})


@app.post("/api/analyze/sample/{sample_id}", response_model=Report)
def analyze_sample(sample_id: str, request: Request) -> Report:
    sample = SAMPLES.get(sample_id)
    if not sample:
        raise HTTPException(404, "Unknown sample.")
    _rate_limit(request)
    resume = ResumeInput(pdf=sample.pdf()) if sample.is_pdf else ResumeInput(text=sample.resume_text)
    return _run(sample.job, resume)


@app.post("/api/analyze", response_model=Report)
async def analyze(
    request: Request,
    job_text: str = Form(...),
    resume_text: str | None = Form(None),
    resume_file: UploadFile | None = File(None),
) -> Report:
    job = _check_text("job description", job_text)
    resume: ResumeInput
    if resume_file is not None and resume_file.filename:
        data = await resume_file.read(settings.max_upload_bytes + 1)
        await resume_file.close()
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(413, f"File is larger than {settings.max_upload_bytes // 1_000_000} MB.")
        name = (resume_file.filename or "").lower()
        if data[:5] == b"%PDF-":
            resume = ResumeInput(pdf=data)
        elif name.endswith((".txt", ".md")):
            resume = ResumeInput(text=_check_text("resume", data.decode("utf-8", errors="replace")))
        else:
            raise HTTPException(415, "Upload a PDF or a .txt file.")
        del data
    elif resume_text:
        resume = ResumeInput(text=_check_text("resume", resume_text))
    else:
        raise HTTPException(422, "Provide a resume as text or as a file.")
    _rate_limit(request)
    return await run_in_threadpool(_run, job, resume)


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
