"""Local sentence embeddings.

Default: fastembed + BAAI/bge-small-en-v1.5 (ONNX, CPU, ~67 MB, baked into the Docker image).
Fallback: a deterministic hashed character n-gram embedder, used only if the model cannot be
loaded (e.g. an offline machine that never downloaded it). The active embedder is reported in
/api/health and in every trace, so results are never silently produced by the fallback.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from typing import Protocol

import numpy as np

from .config import get_settings

log = logging.getLogger(__name__)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray: ...


class _LRU:
    def __init__(self, size: int) -> None:
        self.size, self.data, self.lock = size, OrderedDict(), threading.Lock()

    def get(self, key: str) -> np.ndarray | None:
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        return None

    def put(self, key: str, value: np.ndarray) -> None:
        with self.lock:
            self.data[key] = value
            if len(self.data) > self.size:
                self.data.popitem(last=False)


class FastEmbedder:
    def __init__(self, model_name: str, cache_dir: str | None, threads: int = 1) -> None:
        from fastembed import TextEmbedding

        self.name = f"fastembed:{model_name}"
        # One ONNX thread by default. ONNX Runtime otherwise starts a thread per *host* core, and
        # on a CPU-quota'd container (Render free: 0.1 CPU on a many-core host) those threads
        # burn the quota in a burst and sit throttled: ~10x slower than a single thread.
        self._model = TextEmbedding(model_name, cache_dir=cache_dir, threads=threads)
        self._lock = threading.Lock()
        # Caches short strings (skill names, exemplar sentences). Resume sentences pass through
        # this cache too; it stores vectors only, never text, and is bounded.
        self._cache = _LRU(20_000)

    def embed(self, texts: list[str]) -> np.ndarray:
        keys = [hashlib.sha1(t.encode()).hexdigest() for t in texts]
        out: list[np.ndarray | None] = [self._cache.get(k) for k in keys]
        todo = [i for i, v in enumerate(out) if v is None]
        if todo:
            with self._lock:
                vecs = list(self._model.embed([texts[i] for i in todo], batch_size=64))
            for i, v in zip(todo, vecs):
                v = np.asarray(v, dtype=np.float32)
                v /= np.linalg.norm(v) or 1.0
                self._cache.put(keys[i], v)
                out[i] = v
        if not out:
            return np.zeros((0, 384), dtype=np.float32)
        return np.vstack(out)  # type: ignore[arg-type]


class HashEmbedder:
    """Deterministic fallback: hashed word + char-trigram features. Lexical, not semantic."""

    name = "hash-ngram-fallback"
    dim = 512

    def embed(self, texts: list[str]) -> np.ndarray:
        mat = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            low = text.lower()
            feats = low.split() + [low[i : i + 3] for i in range(max(0, len(low) - 2))]
            for f in feats:
                h = int.from_bytes(hashlib.md5(f.encode()).digest()[:4], "little")
                mat[row, h % self.dim] += 1.0 if h & 1 << 31 else -1.0
            mat[row] /= np.linalg.norm(mat[row]) or 1.0
        return mat


_embedder: Embedder | None = None
_init_lock = threading.Lock()


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        with _init_lock:
            if _embedder is None:
                s = get_settings()
                if s.embedder == "hash":
                    _embedder = HashEmbedder()
                else:
                    try:
                        _embedder = FastEmbedder(s.embedding_model, s.model_cache_dir, s.embed_threads)
                    except Exception as exc:  # network/model problems
                        log.warning("fastembed unavailable (%s); using hash fallback embedder", exc)
                        _embedder = HashEmbedder()
    return _embedder


def skill_text(name: str, category: str | None) -> str:
    """The string we embed for a skill. The category is what makes bge-small work here."""
    cat = (category or "").strip()
    if cat and cat.lower() != name.lower():
        return f"skill: {name} ({cat})"
    return f"skill: {name}"
