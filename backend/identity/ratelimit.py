"""In-process failure limiter for POST /auth/token (per source IP + agent_id).

Per-process only: fine for the single-container demo; use a shared store (e.g. Redis) if the API is scaled out.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque

from config import settings


class FailureLimiter:
    MAX_KEYS = 10_000

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        window = settings.auth_fail_window_seconds
        q = self._failures.setdefault(key, deque())
        while q and now - q[0] > window:
            q.popleft()
        return q

    def retry_after(self, key: str) -> int | None:
        """Seconds to wait if the key is currently blocked, else None."""
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if len(q) >= settings.auth_fail_limit:
                return max(1, math.ceil(settings.auth_fail_window_seconds - (now - q[0])))
            return None

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._failures) > self.MAX_KEYS:  # bound memory against random agent_id spraying
                for k in [k for k, q in self._failures.items() if not q or now - q[-1] > settings.auth_fail_window_seconds]:
                    del self._failures[k]
            self._prune(key, now).append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._failures.clear()
            else:
                self._failures.pop(key, None)


auth_limiter = FailureLimiter()
