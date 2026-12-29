"""Provider abstraction for game download sources."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models.data_models import SourcePagination, SourceResult


class SourceError(RuntimeError):
    """Raised when a source request or parse fails."""


class SourceProvider(ABC):
    """A site that can be searched and fetched into a :class:`SourceResult`."""

    source_id: str
    name: str
    base_url: str
    enabled: bool = True
    link_providers: tuple[str, ...] = ()

    @abstractmethod
    def matches_url(self, url: str) -> bool:
        """Return ``True`` when *url* belongs to this source."""

    @abstractmethod
    def search(
        self, query: str, page: int = 1
    ) -> tuple[list[SourceResult], SourcePagination]:
        """Search the source and return ``(results, pagination)``."""

    @abstractmethod
    def fetch(self, url: str) -> SourceResult:
        """Fetch a source page and return its downloadable links."""
