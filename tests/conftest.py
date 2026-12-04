import os
import tempfile

# Tests are offline: no API keys, deterministic mock model. Set before hirelens is imported.
os.environ["HIRELENS_DEMO"] = "1"
os.environ.setdefault("HIRELENS_RATE_PER_MINUTE", "1000")
os.environ.setdefault("HIRELENS_RATE_PER_DAY", "100000")
os.environ["HIRELENS_TRUST_PROXY"] = "1"
# A throwaway SQLite database; tests drive the batch worker by hand instead of its threads.
os.environ["HIRELENS_DB_URL"] = os.environ.get("HIRELENS_TEST_DB_URL") or f"sqlite:///{tempfile.mkdtemp(prefix='hirelens-test-')}/test.db"
os.environ["HIRELENS_WORKER"] = "0"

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
