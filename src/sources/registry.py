"""Registry of available download sources."""

from __future__ import annotations

from .base import SourceError, SourceProvider

ALL_SOURCE_ID = "all"

_PROVIDERS: dict[str, SourceProvider] = {}


def register(provider: SourceProvider) -> None:
    _PROVIDERS[provider.source_id] = provider


def all_providers() -> list[SourceProvider]:
    return list(_PROVIDERS.values())


def enabled_providers() -> list[SourceProvider]:
    return [provider for provider in _PROVIDERS.values() if provider.enabled]


def get_provider(source_id: str) -> SourceProvider:
    try:
        return _PROVIDERS[source_id]
    except KeyError as exc:
        raise SourceError(f"Unknown source: {source_id}") from exc


def default_provider() -> SourceProvider:
    return next(iter(_PROVIDERS.values()))


def provider_for_url(url: str) -> SourceProvider | None:
    for provider in _PROVIDERS.values():
        if provider.matches_url(url):
            return provider
    return None
