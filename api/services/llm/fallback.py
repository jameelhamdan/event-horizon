"""Multi-provider orchestration: strict-priority failover and balanced groups."""

import itertools
import logging
import random

from services.llm.providers import BaseLLMService, LLMError

logger = logging.getLogger(__name__)


class FallbackLLMService(BaseLLMService):
    """Tries each backend in order, raising LLMError only if all fail."""

    def __init__(self, backends: list[BaseLLMService], names: list[str]) -> None:
        if not backends:
            raise LLMError('FallbackLLMService requires at least one backend')
        self._backends = backends
        self._names = names

    @property
    def _model(self) -> str:
        return ' -> '.join(self._names)

    def chat_with_usage(self, messages: list[dict], **kwargs) -> tuple[str, dict]:
        last_error: Exception | None = None
        for i, (name, backend) in enumerate(zip(self._names, self._backends)):
            try:
                result = backend.chat_with_usage(messages, **kwargs)
            except LLMError as e:
                last_error = e
                logger.warning('LLM provider %r failed, trying next: %s', name, e)
                continue
            if i > 0:
                # Only log when a fallback actually kicked in — the common
                # case (first provider succeeds) doesn't need a log line.
                logger.info('LLM provider %r succeeded after %d fallback(s)', name, i)
            return result
        raise LLMError(f'All LLM providers failed ({", ".join(self._names)})') from last_error


class BalancedLLMService(BaseLLMService):
    """Spreads calls across a group of interchangeable providers so they run
    concurrently, instead of hammering one and only failing over on error.

    Each call starts at a rotating offset (round-robin) and, on failure, walks
    the rest of the group — so concurrent workers land on *different* providers
    while any single call still has in-group failover. Raises LLMError only if
    every provider in the group fails (the outer FallbackLLMService then moves
    on to the next leg, e.g. openrouter → ollama).

    Unlike FallbackLLMService (strict priority order), this exists to multiply
    throughput: with groq+mistral+cerebras balanced, N concurrent analyzer
    chunks fan out across all three rather than serializing on groq's rate limit.
    The per-process counter is seeded randomly so prefork workers don't all
    start on the same provider.
    """

    def __init__(self, backends: list[BaseLLMService], names: list[str]) -> None:
        if not backends:
            raise LLMError('BalancedLLMService requires at least one backend')
        self._backends = backends
        self._names = names
        self._counter = itertools.count(random.randrange(len(backends)))

    @property
    def _model(self) -> str:
        return ' | '.join(self._names)

    def chat_with_usage(self, messages: list[dict], **kwargs) -> tuple[str, dict]:
        n = len(self._backends)
        start = next(self._counter) % n  # next() is atomic under the GIL
        last_error: Exception | None = None
        for k in range(n):
            i = (start + k) % n
            try:
                result = self._backends[i].chat_with_usage(messages, **kwargs)
            except LLMError as e:
                last_error = e
                logger.warning('LLM provider %r failed, trying next: %s', self._names[i], e)
                continue
            if k > 0:
                logger.info('LLM provider %r succeeded after %d in-group fallback(s)', self._names[i], k)
            return result
        raise LLMError(f'All balanced providers failed ({", ".join(self._names)})') from last_error
