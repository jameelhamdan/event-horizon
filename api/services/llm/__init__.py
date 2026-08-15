"""LLM client package.

Public surface: ``get_llm_service(role)`` / ``get_provider(name)`` to obtain a
service, ``strip_code_fences`` for response cleanup, ``LLMError``, and
``resolved_provider_names`` for diagnostics.

Internals are split by concern: providers.py (adapters), fallback.py
(multi-provider orchestration), registry.py (factories), rotation.py (API-key
round-robin), throttle.py (Ollama concurrency cap), telemetry.py (call stats),
text.py (response/config parsing).
"""

from services.llm.providers import (
    BaseLLMService, LLMError, OllamaLLMService, OpenAICompatLLMService,
)
from services.llm.fallback import BalancedLLMService, FallbackLLMService
from services.llm.registry import (
    get_llm_service, get_provider, resolved_provider_names,
)
from services.llm.text import strip_code_fences

__all__ = [
    'get_llm_service', 'get_provider', 'resolved_provider_names',
    'strip_code_fences', 'LLMError',
    'BaseLLMService', 'OpenAICompatLLMService', 'OllamaLLMService',
    'FallbackLLMService', 'BalancedLLMService',
]
