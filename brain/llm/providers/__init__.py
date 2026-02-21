from __future__ import annotations

from typing import Dict

from ...config import settings
from .base import LLMProvider
from .none_provider import NoneProvider


def _build_provider(
    *,
    provider_name: str,
    endpoint: str | None,
    model: str | None,
    api_key: str | None,
    api_version: str | None,
    extra: Dict[str, str],
) -> LLMProvider:
    name = (provider_name or "none").strip().lower()
    if name == "openai":
        from .openai_provider import OpenAIProvider

        return OpenAIProvider(endpoint=endpoint, model=model, api_key=api_key, api_version=api_version, extra=extra)
    if name == "azure":
        from .azure_provider import AzureOpenAIProvider

        return AzureOpenAIProvider(endpoint=endpoint, model=model, api_key=api_key, api_version=api_version, extra=extra)
    if name == "bedrock":
        from .bedrock_provider import BedrockProvider

        return BedrockProvider(endpoint=endpoint, model=model, api_key=api_key, api_version=api_version, extra=extra)
    if name == "gemini":
        from .gemini_provider import GeminiProvider

        return GeminiProvider(endpoint=endpoint, model=model, api_key=api_key, api_version=api_version, extra=extra)
    if name == "ollama":
        from .ollama_provider import OllamaProvider

        return OllamaProvider(endpoint=endpoint, model=model, api_key=api_key, api_version=api_version, extra=extra)
    return NoneProvider(endpoint=None, model=None)


def selector_provider() -> LLMProvider:
    return _build_provider(
        provider_name=settings.llm_selector_provider,
        endpoint=settings.llm_selector_endpoint,
        model=settings.llm_selector_model,
        api_key=settings.llm_selector_api_key,
        api_version=settings.llm_selector_api_version,
        extra={"region": settings.llm_selector_region, "api_key": settings.llm_selector_api_key},
    )


def rewrite_provider() -> LLMProvider:
    return _build_provider(
        provider_name=settings.llm_rewrite_provider,
        endpoint=settings.llm_rewrite_endpoint,
        model=settings.llm_rewrite_model,
        api_key=settings.llm_rewrite_api_key,
        api_version=settings.llm_rewrite_api_version,
        extra={"region": settings.llm_rewrite_region, "api_key": settings.llm_rewrite_api_key},
    )


__all__ = ["LLMProvider", "selector_provider", "rewrite_provider"]
