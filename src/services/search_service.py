"""FitGirl search service."""

from __future__ import annotations

from urllib.parse import urlencode

from ..constants import FITGIRL_SEARCH_URL
from ..extraction.cloudflare import CloudflareBypass
from ..extraction.parser import FitGirlParser
from ..models.data_models import FitGirlPagination, FitGirlSearchResult


class SearchService(CloudflareBypass):
    """Performs FitGirl site searches and returns structured results."""

    @classmethod
    def search(
        cls, query: str, page: int = 1
    ) -> tuple[list[FitGirlSearchResult], FitGirlPagination]:
        """Search FitGirl and return ``(results, pagination)``.

        Raises:
            RuntimeError: On network, timeout, or HTTP error status.
        """
        base = f"{FITGIRL_SEARCH_URL}page/{page}/" if page > 1 else FITGIRL_SEARCH_URL
        url = f"{base}?{urlencode({'s': query})}"

        _, html, status, _ = cls().fetch(url)
        if not html or status != 200:
            raise RuntimeError(f"Search failed for {url} (status {status})")

        return FitGirlParser.parse_search_results(html)
