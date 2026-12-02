import os

# Tests are offline: no API keys, deterministic mock model. Set before hirelens is imported.
os.environ["HIRELENS_DEMO"] = "1"
os.environ.setdefault("HIRELENS_RATE_PER_MINUTE", "1000")
os.environ.setdefault("HIRELENS_RATE_PER_DAY", "100000")
os.environ["HIRELENS_TRUST_PROXY"] = "1"

import datetime as dt  # noqa: E402

import pytest  # noqa: E402

from hirelens.embeddings import HashEmbedder, get_embedder  # noqa: E402
from hirelens.pipeline import HireLens  # noqa: E402

TODAY = dt.date(2026, 12, 1)


@pytest.fixture(scope="session")
def engine() -> HireLens:
    return HireLens()


@pytest.fixture(scope="session")
def semantic_embedder():
    emb = get_embedder()
    if isinstance(emb, HashEmbedder):
        pytest.skip("fastembed model not available; semantic assertions need it")
    return emb
