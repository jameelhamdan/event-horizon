"""Cross-worker concurrency cap for the self-hosted Ollama box.

The box serves one generation at a time (OLLAMA_NUM_PARALLEL=1). Without this,
every prefork worker that falls back to Ollama at once blocks on its internal
queue and burns a full read timeout before getting a slot. This bounds
concurrent requests and *fast-rejects* once no slot frees in time, so a blocked
worker fails out quickly instead of sitting idle.
"""

import logging
import threading
import time as _time

from django.conf import settings

logger = logging.getLogger(__name__)


class _OllamaSlots:
    """Cross-worker cap on concurrent Ollama requests.

    Ollama here is CPU-only (OLLAMA_NUM_PARALLEL=1) and serves one generation at
    a time, but the heavy-* queues' prefork processes can each fall back to it
    at once. This bounds concurrency to ``size`` slots shared across all workers via
    Redis (one key per slot, ``SET NX EX`` — self-healing: a crashed holder's
    slot frees when its TTL lapses). ``acquire()`` waits up to ``acquire_timeout``
    for a free slot, then returns None so the caller can *fast-reject* rather than
    queue behind Ollama's own internal queue and burn the full read timeout.

    Falls back to a per-process ``threading.Semaphore`` when Redis is unavailable
    (local dev) — imperfect across processes, but the prod path always has Redis.
    """

    def __init__(self, size: int) -> None:
        self._size = max(1, size)
        self._sem = threading.Semaphore(self._size)

    @staticmethod
    def _slot_key(i: int) -> str:
        return f'llm:ollama:slot:{i}'

    def _redis(self):
        try:
            from services.cache import get_redis_client
            return get_redis_client(write=True)
        except Exception:
            return None

    def acquire(self, acquire_timeout: float, slot_ttl: int) -> object | None:
        """Return a release token (slot index or the local semaphore), or None if
        no slot became free within ``acquire_timeout``."""
        rc = self._redis()
        deadline = _time.monotonic() + max(0.0, acquire_timeout)
        if rc is not None:
            token = f'{_time.time()}'
            while True:
                for i in range(self._size):
                    try:
                        if rc.set(self._slot_key(i), token, nx=True, ex=slot_ttl):
                            return i
                    except Exception:
                        return self._acquire_local(acquire_timeout)
                if _time.monotonic() >= deadline:
                    return None
                _time.sleep(0.1)
        return self._acquire_local(acquire_timeout)

    def _acquire_local(self, acquire_timeout: float):
        return self._sem if self._sem.acquire(timeout=max(0.0, acquire_timeout)) else None

    def release(self, token: object) -> None:
        if token is None:
            return
        if token is self._sem:
            self._sem.release()
            return
        rc = self._redis()
        if rc is not None:
            try:
                rc.delete(self._slot_key(int(token)))
            except Exception:
                pass


_ollama_slots: '_OllamaSlots | None' = None
# Its own lock: this singleton is unrelated to the provider-backend cache, and
# sharing that lock made throttling depend on the registry for no reason.
_slots_lock = threading.Lock()


def _get_ollama_slots() -> '_OllamaSlots':
    global _ollama_slots
    if _ollama_slots is None:
        with _slots_lock:
            if _ollama_slots is None:
                _ollama_slots = _OllamaSlots(int(getattr(settings, 'OLLAMA_MAX_CONCURRENCY', 1)))
    return _ollama_slots
