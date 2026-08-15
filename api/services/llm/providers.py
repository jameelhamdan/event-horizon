"""LLM provider adapters: the OpenAI-compatible cloud providers and Ollama.

Each implements BaseLLMService.chat(). Key rotation lives in rotation.py, the
Ollama concurrency cap in throttle.py, and call stats in telemetry.py.
"""

import logging
import time as _time
from typing import Callable

import requests
from openai import OpenAI
from django.conf import settings

from services.llm.rotation import _Cycle
from services.llm.telemetry import _debounce, _record_llm_call
from services.llm.text import _THINK_RE, _parse_csv, _retry_after_seconds
from services.llm.throttle import _get_ollama_slots

logger = logging.getLogger(__name__)

_NO_KEY = 'none'
_LLM_TIMEOUT = float(getattr(settings, 'LLM_TIMEOUT_SECONDS', 300))
_OLLAMA_TIMEOUT = float(getattr(settings, 'OLLAMA_TIMEOUT_SECONDS', 60))


class LLMError(Exception):
    pass


class BaseLLMService:
    """Shared interface — every backend exposes chat() and complete()."""

    def chat(self, messages: list[dict], **kwargs) -> str:
        content, _ = self.chat_with_usage(messages, **kwargs)
        return content

    def chat_with_usage(self, messages: list[dict], **kwargs) -> tuple[str, dict]:
        """Like chat() but also returns a usage dict: {provider, model, prompt_tokens,
        completion_tokens, total_tokens}. Empty dict when unavailable."""
        raise NotImplementedError

    def complete(self, prompt: str, system: str | None = None, **kwargs) -> str:
        messages = []
        if system:
            messages.append({'role': 'system', 'content': system})
        messages.append({'role': 'user', 'content': prompt})
        return self.chat(messages, **kwargs)


class OpenAICompatLLMService(BaseLLMService):
    """
    Generic OpenAI-compatible chat client with cross-worker round-robin key
    and model rotation (both via Redis) and per-(key, model) 429 debouncing.

    Debounce granularity is (provider, key, model): a 429 on one model does
    not block other models on the same key. A key is skipped only when every
    model on it is debounced. When all (key, model) pairs are exhausted,
    LLMError is raised so FallbackLLMService falls through to the next provider.
    TTLs: OpenRouter 24 h (daily quota), Groq/Cerebras 60 s (per-minute limit);
    Retry-After header overrides when present.
    """

    # Hard cap on models tried per call, regardless of how many are available
    # for the picked key (OpenRouter can surface up to OPENROUTER_MODELS_COUNT).
    # Without this, a single call's worst case is len(models) × LLM_TIMEOUT_SECONDS
    # — a provider that hangs (rather than fails fast) on every model can burn
    # minutes on one FallbackLLMService leg before ever reaching the next provider.
    MAX_MODELS_PER_CALL = 2

    def __init__(
        self,
        base_url: str,
        api_keys: str | list[str],
        model: str | list[str] | Callable[[], list[str]],
        provider_name: str = 'unknown',
    ) -> None:
        if not base_url:
            raise LLMError('OpenAICompatLLMService requires a base_url')

        from services.cache import key_llm_cycle

        self._base_url = base_url
        self._provider = provider_name

        # ``model`` may be a callable (OpenRouter passes ``discovery.get_models``)
        # so the daily-discovered free-model list is read live on each call rather
        # than snapshotted at construction — a backend cached in _backend_cache
        # would otherwise serve a frozen list until the worker process recycled,
        # nullifying the daily refresh. Static providers pass a str/list and the
        # callable path is a no-op.
        self._model_fn = model if callable(model) else None
        initial = list(model()) if self._model_fn else ([model] if isinstance(model, str) else list(model))
        self._models = _Cycle(initial, redis_key=key_llm_cycle(provider_name, 'models'))
        if not self._models and self._model_fn is None:
            raise LLMError('OpenAICompatLLMService requires at least one model')

        keys = _parse_csv(api_keys) if isinstance(api_keys, str) else list(api_keys)
        if not keys:
            keys = [_NO_KEY]
        self._keys = _Cycle(keys, redis_key=key_llm_cycle(provider_name, 'keys'))

    def _refresh_models(self) -> None:
        """Re-read a dynamically-sourced model list (OpenRouter's daily-discovered
        picks in Redis). No-op for static providers. The _Cycle's Redis rotation
        counter is keyed by provider, so swapping ``_items`` preserves cross-worker
        round-robin position (the modulo tolerates a length change)."""
        if self._model_fn is None:
            return
        try:
            latest = list(self._model_fn() or [])
        except Exception:
            return
        if latest and latest != self._models._items:
            self._models._items = latest

    @property
    def _model(self) -> str:
        return ', '.join(self._models._items)

    def _pick_key_and_models(self) -> tuple[str, list[str]] | None:
        """
        Return (api_key, available_models) where available_models is the
        rotation-ordered list of models not yet debounced for that key.
        Keys are tried in global round-robin order; the first key with at
        least one live model wins. Returns None when all (key, model) pairs
        are currently debounced.
        """
        models = self._models.rotation()  # global round-robin order, advance once
        n = len(self._keys._items)
        start = self._keys._incr() % n
        for i in range(n):
            key = self._keys._items[(start + i) % n]
            available = [m for m in models if not _debounce.is_active(self._provider, f'{key}:{m}')]
            if available:
                return key, available
        return None

    def chat_with_usage(self, messages: list[dict], **kwargs) -> tuple[str, dict]:
        from openai import RateLimitError

        kwargs.pop('think', None)

        self._refresh_models()
        if not self._models:
            raise LLMError(f'No models available for provider {self._provider!r}')
        result = self._pick_key_and_models()
        if result is None:
            raise LLMError(
                f'All (key, model) combinations for {self._provider!r} are rate-limited (debounced)'
            )
        api_key, models = result
        models = models[: self.MAX_MODELS_PER_CALL]
        client = OpenAI(base_url=self._base_url, api_key=api_key)

        last_error: Exception | None = None
        for model in models:
            t0 = _time.monotonic()
            try:
                completion = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    timeout=_LLM_TIMEOUT,
                    **kwargs,
                )
                content = completion.choices[0].message.content
                if not content:
                    raise LLMError('No content returned in completion response.')
                latency = int((_time.monotonic() - t0) * 1000)
                _record_llm_call(self._provider, True, latency)
                usage: dict = {}
                if completion.usage:
                    usage = {
                        'provider': self._provider,
                        'model': completion.model or model,
                        'prompt_tokens': completion.usage.prompt_tokens or 0,
                        'completion_tokens': completion.usage.completion_tokens or 0,
                        'total_tokens': completion.usage.total_tokens or 0,
                    }
                return content, usage
            except RateLimitError as e:
                _debounce.mark(self._provider, f'{api_key}:{model}', _retry_after_seconds(e))
                _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
                last_error = LLMError(f'429 rate-limited ({self._provider}/{model})')
                # continue — only this (key, model) pair is exhausted
            except (KeyError, IndexError, AttributeError, TypeError) as e:
                _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
                logger.warning('Malformed response from LLM model %s: %s', model, str(e)[:160])
                last_error = LLMError('Malformed response from LLM provider')
            except Exception as e:
                _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
                logger.warning('LLM model %s failed: %s', model, str(e)[:160])
                last_error = e

        raise LLMError(f'OpenAICompatLLMService error: {last_error}') from last_error


class OllamaLLMService(BaseLLMService):
    """Ollama-backed LLM client. Strips <think>...</think> reasoning blocks."""

    def __init__(
        self, base_url: str, model: str, timeout: float | None = None,
        provider_name: str = 'ollama',
    ) -> None:
        if not base_url:
            raise LLMError('OllamaLLMService requires a base_url (OLLAMA_BASE_URL)')
        self._base_url = base_url.rstrip('/')
        self._model = model
        self._timeout = float(timeout) if timeout else _OLLAMA_TIMEOUT
        # Route/tier name (ollama_medium|large), NOT a bare 'ollama' — so
        # per-tier call stats + token usage land under the same provider key the
        # admin dashboard reads (it enumerates providers from LLM_ROUTES, which
        # only ever names the tiers). Recording under 'ollama' orphaned the stats.
        self._provider = provider_name

    def chat_with_usage(self, messages: list[dict], **kwargs) -> tuple[str, dict]:
        options = {}
        if 'temperature' in kwargs:
            options['temperature'] = kwargs['temperature']
        if kwargs.get('max_tokens') is not None:
            options['num_predict'] = kwargs['max_tokens']
        t0 = _time.monotonic()
        # Bound concurrent Ollama requests across all workers. Wait briefly for a
        # free slot; if none frees, fail fast (LLMError) instead of blocking on
        # Ollama's internal queue for the full read timeout — Ollama is the last
        # tier in every route, so a fast reject just skips it for this call.
        slots = _get_ollama_slots()
        token = slots.acquire(float(getattr(settings, 'OLLAMA_ACQUIRE_SECONDS', 2.0)), slot_ttl=int(self._timeout) + 10)
        if token is None:
            _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
            raise LLMError(f'Ollama busy ({self._provider}): no free slot')
        try:
            response = requests.post(
                f'{self._base_url}/api/chat',
                json={
                    'model': self._model,
                    'messages': messages,
                    'stream': False,
                    'think': kwargs.get('think', False),
                    # Without this Ollama defaults to keeping the model resident
                    # for 5 minutes after the last call. LLM_ROUTES has three
                    # tiers (ollama_medium/large); if a cloud-provider
                    # outage pushes several roles onto Ollama at once, all three
                    # multi-GB models can end up loaded simultaneously within
                    # that window. A short keep_alive bounds how long an idle
                    # tier stays resident — it does NOT bound concurrent peak
                    # (that needs OLLAMA_MAX_LOADED_MODELS set on the Ollama
                    # server itself; this app has no server-side control over it).
                    'keep_alive': '30s',
                    # Constrained decoding: pass format='json' or a JSON schema
                    # dict and Ollama guarantees the output parses/validates —
                    # used by the refine stage's classification calls.
                    **({'format': kwargs['format']} if kwargs.get('format') is not None else {}),
                    **(({'options': options}) if options else {}),
                },
                timeout=self._timeout,
            )
            response.raise_for_status()
            body = response.json()
            content = body['message']['content']
            result = _THINK_RE.sub('', content).strip()
            if not result:
                raise LLMError(f'Ollama model {self._model} returned empty content')
            latency = int((_time.monotonic() - t0) * 1000)
            _record_llm_call(self._provider, True, latency)
            prompt_tokens = body.get('prompt_eval_count') or 0
            completion_tokens = body.get('eval_count') or 0
            usage = {
                'provider': self._provider,
                'model': body.get('model') or self._model,
                'prompt_tokens': prompt_tokens,
                'completion_tokens': completion_tokens,
                'total_tokens': prompt_tokens + completion_tokens,
            }
            return result, usage
        except LLMError:
            _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
            raise
        except requests.HTTPError as e:
            _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
            logger.error('Ollama %s: %s', e.response.status_code, e.response.text[:200])
            raise LLMError(f'Ollama request failed ({e.response.status_code})') from e
        except Exception as e:
            _record_llm_call(self._provider, False, int((_time.monotonic() - t0) * 1000))
            logger.error('OllamaLLMService error: %s', e)
            raise LLMError(str(e)) from e
        finally:
            slots.release(token)
