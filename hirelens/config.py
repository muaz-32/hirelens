"""Runtime settings (environment variables) and tuned thresholds."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
TUNED_PATH = PACKAGE_DIR / "tuned_params.json"


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    groq_api_key: str | None
    gemini_api_key: str | None
    force_demo: bool
    embedder: str  # "fastembed" | "hash"
    embedding_model: str
    model_cache_dir: str | None
    embed_threads: int
    max_upload_bytes: int
    max_pages: int
    max_chars: int
    rate_per_minute: int
    rate_per_day: int
    daily_llm_budget: int
    trust_proxy: bool
    batch_max: int = 300  # resumes per batch, added in rounds
    round_max_files: int = 100  # files per upload round (checked in the browser)
    round_max_bytes: int = 100_000_000  # bytes per upload round
    batch_max_bytes: int = 300_000_000  # bytes uploaded to one batch in total
    llm_max_chars: int = 16_000  # resume text sent to the LLM (~4K tokens); longer text is cut for the LLM only
    batch_per_minute: int = 5  # new batches per IP
    batch_per_day: int = 40
    upload_per_minute: int = 120  # resume uploads per IP
    upload_per_day: int = 2000
    lane_tpm: int = 7000  # tokens per minute a review lane allows itself (Groq free: 8K TPM)
    worker: bool = True  # run the background batch worker

    @property
    def demo_mode(self) -> bool:
        return self.force_demo or not (self.groq_api_key or self.gemini_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        groq_api_key=os.environ.get("GROQ_API_KEY") or None,
        gemini_api_key=os.environ.get("GEMINI_API_KEY") or None,
        force_demo=os.environ.get("HIRELENS_DEMO", "0") == "1",
        embedder=os.environ.get("HIRELENS_EMBEDDER", "fastembed"),
        embedding_model=os.environ.get("HIRELENS_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        model_cache_dir=os.environ.get("HIRELENS_MODEL_DIR") or None,
        embed_threads=max(1, _int("HIRELENS_EMBED_THREADS", 1)),
        max_upload_bytes=_int("HIRELENS_MAX_UPLOAD_BYTES", 10_000_000),
        max_pages=_int("HIRELENS_MAX_PAGES", 10),
        max_chars=_int("HIRELENS_MAX_CHARS", 30_000),
        rate_per_minute=_int("HIRELENS_RATE_PER_MINUTE", 6),
        rate_per_day=_int("HIRELENS_RATE_PER_DAY", 60),
        daily_llm_budget=_int("HIRELENS_DAILY_LLM_BUDGET", 900),
        trust_proxy=os.environ.get("HIRELENS_TRUST_PROXY", "0") == "1",
        batch_max=_int("HIRELENS_BATCH_MAX", 300),
        round_max_files=_int("HIRELENS_ROUND_MAX_FILES", 100),
        round_max_bytes=_int("HIRELENS_ROUND_MAX_BYTES", 100_000_000),
        batch_max_bytes=_int("HIRELENS_BATCH_MAX_BYTES", 300_000_000),
        llm_max_chars=_int("HIRELENS_LLM_MAX_CHARS", 16_000),
        batch_per_minute=_int("HIRELENS_BATCH_PER_MINUTE", 5),
        batch_per_day=_int("HIRELENS_BATCH_PER_DAY", 40),
        upload_per_minute=_int("HIRELENS_UPLOAD_PER_MINUTE", 120),
        upload_per_day=_int("HIRELENS_UPLOAD_PER_DAY", 2000),
        lane_tpm=_int("HIRELENS_LANE_TPM", 7000),
        worker=os.environ.get("HIRELENS_WORKER", "1") == "1",
    )


@dataclass
class Params:
    """Thresholds tuned on the *dev* split by evals/tune.py (see tuned_params.json)."""

    # injection detector
    inj_low: float = 0.25  # below: clean without asking an LLM
    inj_high: float = 0.70  # at/above: injection without asking an LLM
    emb_margin: float = 0.06  # attack-vs-benign similarity margin that starts to count
    emb_scale: float = 0.12  # margin range mapped onto 0..1 risk
    # skill matching (cosine similarity of bge-small embeddings)
    t_semantic: float = 0.87
    t_related: float = 0.83
    # band cut-offs on the 0-100 score
    band_strong: int = 75
    band_medium: int = 50
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = TUNED_PATH) -> "Params":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text())
        known = {k: v for k, v in data.get("params", {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)


@lru_cache(maxsize=1)
def get_params() -> Params:
    return Params.load()
