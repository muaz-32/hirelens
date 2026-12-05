"""Per-IP rate limiting (in memory, sliding windows)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int) -> None:
        self.windows = ((60.0, per_minute), (86_400.0, per_day))
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.lock = threading.Lock()

    def blocked(self, key: str) -> int:
        """Seconds until `key` may try again (0 if not limited), without recording a hit."""
        now = time.monotonic()
        with self.lock:
            q = self.hits.get(key) or deque()
            for window, limit in self.windows:
                recent = [t for t in q if now - t <= window]
                if len(recent) >= limit:
                    return int(window - (now - recent[0])) + 1
            return 0

    def check(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) and record the hit if allowed."""
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.windows[-1][0]:
                q.popleft()
            for window, limit in self.windows:
                recent = [t for t in q if now - t <= window]
                if len(recent) >= limit:
                    return False, int(window - (now - recent[0])) + 1
            q.append(now)
            if len(self.hits) > 50_000:  # bound memory under abuse
                for k in [k for k, v in self.hits.items() if not v][:10_000]:
                    del self.hits[k]
            return True, 0
