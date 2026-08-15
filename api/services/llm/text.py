"""Text helpers shared by every LLM provider — response cleanup and
config/header parsing. No network, no Django models."""

import re

_THINK_RE = re.compile(r'<think>.*?</think>', re.DOTALL)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _parse_csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(',') if v.strip()]


def strip_code_fences(text: str) -> str:
    """Strip markdown code fences that LLMs sometimes wrap around JSON responses."""
    text = re.sub(r'^```(?:json)?\s*', '', (text or '').strip())
    return re.sub(r'\s*```$', '', text)


def _retry_after_seconds(exc: Exception) -> int | None:
    """Extract Retry-After seconds from a 429 response if the provider sent one."""
    try:
        headers = exc.response.headers  # type: ignore[attr-defined]
        for header in ('retry-after', 'x-ratelimit-reset-requests', 'x-ratelimit-reset'):
            val = headers.get(header)
            if val:
                return max(1, int(float(val)))
    except Exception:
        pass
    return None
