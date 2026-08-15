"""Round-robin selection across a provider's API keys, shared by every worker."""

import logging
import threading

logger = logging.getLogger(__name__)


class _Cycle:
    """
    Rotating list backed by a Redis atomic counter so rotation is coordinated
    across all workers. Falls back to an in-process counter when Redis is
    unavailable (local dev without a running Redis).
    """

    def __init__(self, items: list, *, redis_key: str | None = None) -> None:
        self._items = list(items)
        self._redis_key = redis_key
        self._local_idx = 0
        self._lock = threading.Lock()

    def __bool__(self) -> bool:
        return bool(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def _incr(self) -> int:
        """
        Atomically increment the shared counter and return the value before
        the increment. Uses Redis INCR (O(1), creates the key at 0 on first
        call); falls back to an in-process counter on any Redis error.
        """
        if self._redis_key and len(self._items) > 1:
            try:
                from services.cache import get_redis_client
                rc = get_redis_client(write=True)
                return int(rc.incr(self._redis_key)) - 1
            except Exception:
                pass
        with self._lock:
            val = self._local_idx
            self._local_idx += 1
            return val

    def next(self):
        """Next item in global round-robin order."""
        return self._items[self._incr() % len(self._items)]

    def rotation(self) -> list:
        """All items starting at the current global position."""
        start = self._incr() % len(self._items)
        return self._items[start:] + self._items[:start]
