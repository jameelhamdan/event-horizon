"""Per-provider call statistics for the admin dashboard, plus the debouncer
that keeps a failing provider from flooding the log."""

import hashlib
import logging
import time as _time

logger = logging.getLogger(__name__)


class _Debounce:
    """Per-credential 429 cooldown tracker, keyed by (provider, credential)."""

    TTLS: dict[str, int] = {
        'openrouter': 86400,   # daily free-tier quota per key
        'groq':           60,  # per-minute rate limit
        'cerebras':       60,  # 5 req/min quota
        'mistral':        60,  # 2 req/min per key
    }
    DEFAULT_TTL = 60

    def __init__(self) -> None:
        from services.cache import Blocklist
        self._store = Blocklist()

    @staticmethod
    def _rkey(provider: str, credential: str) -> str:
        from services.cache import key_llm_debounce
        h = hashlib.md5(credential.encode(), usedforsecurity=False).hexdigest()[:12]
        return key_llm_debounce(provider, h)

    def is_active(self, provider: str, credential: str) -> bool:
        return self._store.is_blocked(self._rkey(provider, credential))

    def mark(self, provider: str, credential: str, ttl: int | None = None) -> None:
        ttl = ttl or self.TTLS.get(provider, self.DEFAULT_TTL)
        tail = credential[-8:] if len(credential) > 8 else '***'
        logger.info('LLM 429 debounce: provider=%r ...%s cooling for %ds', provider, tail, ttl)
        self._store.block(self._rkey(provider, credential), ttl)


_debounce = _Debounce()


# ── Per-provider call stats (Redis counters) ──────────────────────────────────

# All req-stat keys expire this long after the provider's last call, so the ok/err
# counters (and the last_ok/last_err timestamps) reflect only *recent* activity — a
# provider that erupted in errors days ago but has been quiet since shows nothing,
# and any non-zero err count on the dashboard is therefore known to be recent.
_STAT_TTL = 24 * 3600  # 24h


def _record_llm_call(provider: str, success: bool, latency_ms: int) -> None:
    """Increment lightweight Redis counters for the admin dashboard.

    Every touched key gets its TTL refreshed to _STAT_TTL, so the whole per-provider
    stats block is a rolling 24h window rather than an all-time tally.
    """
    try:
        from services.cache import get_redis_client, key_llm_req_stat
        rc = get_redis_client(write=True)
        pipe = rc.pipeline(transaction=False)
        key = 'ok' if success else 'err'
        count_key = key_llm_req_stat(provider, key)
        ms_key = key_llm_req_stat(provider, 'ms')
        # incr/incrbyfloat create the key without a TTL, so re-arm expiry each call.
        pipe.incr(count_key)
        pipe.expire(count_key, _STAT_TTL)
        pipe.incrbyfloat(ms_key, latency_ms)
        pipe.expire(ms_key, _STAT_TTL)
        pipe.set(key_llm_req_stat(provider, f'last_{key}'), int(_time.time()), ex=_STAT_TTL)
        pipe.execute()
    except Exception:
        pass
