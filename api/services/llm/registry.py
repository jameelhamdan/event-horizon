"""Provider registry and service factories — the public entry points.

Turns settings.LLM_ROUTES plus per-provider credentials into ready service
objects, caching one backend per provider name.
"""

import logging
import threading

from django.conf import settings

from services.llm.fallback import BalancedLLMService, FallbackLLMService
from services.llm.providers import BaseLLMService, LLMError, OllamaLLMService, OpenAICompatLLMService
from services.llm.text import _parse_csv

logger = logging.getLogger(__name__)


_specs_cache: dict[str, dict] | None = None


def _provider_specs() -> dict[str, dict]:
    """Provider definitions, memoized per process. Available providers: openrouter,
    ollama, groq, cerebras.

    Derived entirely from ``settings`` (static within a process — the same
    assumption ``_backend_cache`` already bakes in), so it is built once and
    reused: callers previously rebuilt this whole dict, re-parsing every API-key
    CSV, on every ``get_llm_service()`` call. The one dynamic value —
    OpenRouter's discovered model list — is passed as the ``discovery.get_models``
    callable (read live per LLM call), so caching the dict doesn't freeze it.
    """
    global _specs_cache
    if _specs_cache is not None:
        return _specs_cache
    with _backend_lock:
        if _specs_cache is None:
            _specs_cache = _build_provider_specs()
        return _specs_cache


def _build_provider_specs() -> dict[str, dict]:
    from services.llm import discovery

    # Per-tier Ollama timeouts. Tunable via settings.OLLAMA_TIMEOUTS.
    ot = getattr(settings, 'OLLAMA_TIMEOUTS', {}) or {}
    ollama = settings.OLLAMA_BASE_URL
    return {
        'openrouter': {
            'base_url': 'https://openrouter.ai/api/v1',
            'api_keys': _parse_csv(getattr(settings, 'OPENROUTER_API_KEYS', '')),
            # Pass the accessor (not its result) so the cached backend re-reads the
            # daily-discovered list live per call; falls back to OPENROUTER_MODELS.
            # This also drops a per-get_llm_service() Redis GET for every other role,
            # whose backend never consumed this value anyway.
            'model': discovery.get_models,
        },
        'ollama':        {'base_url': ollama, 'model': settings.OLLAMA_MODEL_LARGE,  'timeout': ot.get('large')},
        'ollama_medium': {'base_url': ollama, 'model': settings.OLLAMA_MODEL_MEDIUM, 'timeout': ot.get('medium')},
        'ollama_large':  {'base_url': ollama, 'model': settings.OLLAMA_MODEL_LARGE,  'timeout': ot.get('large')},
        'groq': {
            'base_url': 'https://api.groq.com/openai/v1',
            'api_keys': _parse_csv(getattr(settings, 'GROQ_API_KEYS', '')),
            'model': settings.GROQ_MODEL,
        },
        'cerebras': {
            'base_url': 'https://api.cerebras.ai/v1',
            'api_keys': _parse_csv(getattr(settings, 'CEREBRAS_API_KEYS', '')),
            'model': settings.CEREBRAS_MODEL,
        },
        'mistral': {
            'base_url': 'https://api.mistral.ai/v1',
            'api_keys': _parse_csv(getattr(settings, 'MISTRAL_API_KEYS', '')),
            'model': settings.MISTRAL_MODEL,
        },
    }


_backend_cache: dict[str, BaseLLMService] = {}
_backend_lock = threading.Lock()


def _build_backend(name: str, spec: dict) -> BaseLLMService:
    if name.startswith('ollama'):
        return OllamaLLMService(spec['base_url'], spec['model'], timeout=spec.get('timeout'), provider_name=name)
    return OpenAICompatLLMService(
        spec['base_url'],
        spec['api_keys'],
        spec['model'],
        provider_name=name,
    )


def _get_backend(name: str, specs: dict[str, dict]) -> BaseLLMService | None:
    spec = specs.get(name)
    if spec is None:
        logger.warning('Unknown LLM provider %r — skipping', name)
        return None
    if not spec.get('base_url'):
        logger.debug('LLM provider %r is not configured (no base_url) — skipping', name)
        return None
    if not name.startswith('ollama') and not spec.get('api_keys'):
        logger.debug('LLM provider %r is not configured (no API key) — skipping', name)
        return None
    with _backend_lock:
        if name not in _backend_cache:
            _backend_cache[name] = _build_backend(name, spec)
        return _backend_cache[name]


def get_provider(name: str) -> BaseLLMService | None:
    """A single named provider backend (e.g. 'ollama_medium'), bypassing role
    routing — None if that provider isn't configured. Used by callers that need
    one specific provider's capabilities (the refine stage's Ollama JSON-schema
    calls) rather than a failover chain."""
    return _get_backend(name, _provider_specs())


def get_llm_service(role: str = 'default') -> BaseLLMService:
    """
    Return the LLM backend for the given role, per settings.LLM_ROUTES.

    A route is a provider name or an ordered fallback list. Providers that are
    not configured are skipped; if the chain is empty, raises LLMError.
    """
    routes = settings.LLM_ROUTES
    route = routes.get(role) or routes.get('default')
    if route is None:
        raise LLMError(f'No LLM route for role {role!r} and no default route configured')
    # A route is a provider name, or a list whose elements are either a provider
    # name (strict-priority leg) or a set of names (a balanced group — spread
    # across concurrently, in-group failover). e.g.
    #   [{'groq', 'cerebras', 'mistral'}, 'openrouter', 'ollama_medium']
    elements = [route] if isinstance(route, str) else list(route)

    specs = _provider_specs()
    legs: list[BaseLLMService] = []      # one per route element (may itself be balanced)
    leg_names: list[str] = []            # aligned with legs, for FallbackLLMService
    tried: list[str] = []
    for element in elements:
        if isinstance(element, (set, frozenset)):
            # Balanced group: sort for stable identity; skip unconfigured members.
            group_backends, group_names = [], []
            for name in sorted(element):
                tried.append(name)
                backend = _get_backend(name, specs)
                if backend is not None:
                    group_backends.append(backend)
                    group_names.append(name)
            if not group_backends:
                continue
            if len(group_backends) == 1:
                legs.append(group_backends[0])
                leg_names.append(group_names[0])
            else:
                legs.append(BalancedLLMService(group_backends, group_names))
                leg_names.append('{' + '|'.join(group_names) + '}')
        else:
            tried.append(element)
            backend = _get_backend(element, specs)
            if backend is not None:
                legs.append(backend)
                leg_names.append(element)

    if not legs:
        raise LLMError(
            f'No configured LLM provider for role {role!r} (tried: {", ".join(tried)})'
        )
    if len(legs) == 1:
        return legs[0]
    return FallbackLLMService(legs, leg_names)


def resolved_provider_names(service: BaseLLMService) -> list[str]:
    """Ordered provider names a resolved service will actually try, in order.

    Callers that need to know which provider is *actually* primary for a route
    (e.g. to size batch requests) should use names[0] — LLM_ROUTES lists a
    static fallback order, but get_llm_service() skips unconfigured providers,
    so the effective primary can differ from route[0] (e.g. a deployment with
    only OLLAMA_BASE_URL set resolves straight to Ollama).
    """
    if isinstance(service, BalancedLLMService):
        return list(service._names)
    if isinstance(service, FallbackLLMService):
        # Flatten each leg — a leg may itself be a balanced group — so callers
        # sizing off names[0] see a real provider, not the '{a|b}' group label.
        flat: list[str] = []
        for backend in service._backends:
            flat.extend(resolved_provider_names(backend))
        return flat
    return [getattr(service, '_provider', 'unknown')]
