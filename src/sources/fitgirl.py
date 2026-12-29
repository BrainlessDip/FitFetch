"""FitGirl Repacks source provider."""

from __future__ import annotations

from ..constants import FITGIRL_SEARCH_URL, RE_FITGIRL_URL
from ..models.data_models import SourcePagination, SourceResult
from ..services.fitgirl_service import FitGirlService
from ..services.search_service import SearchService
from .base import SourceProvider


class FitGirlProvider(SourceProvider):
    source_id = "fitgirl"
    name = "FitGirl Repacks"
    base_url = FITGIRL_SEARCH_URL
    link_providers = ("FuckingFast",)

    def matches_url(self, url: str) -> bool:
        return bool(RE_FITGIRL_URL.match(url or ""))

    def search(
        self, query: str, page: int = 1
    ) -> tuple[list[SourceResult], SourcePagination]:
        results, pagination = SearchService.search(query, page)
        return (
            [
                SourceResult(
                    source_id=self.source_id,
                    source_name=self.name,
                    title=r.title,
                    page_url=r.url,
                    date=r.date,
                    category=r.category,
                    summary=r.summary,
                    comments=r.comments,
                    tags=list(r.tags),
                )
                for r in results
            ],
            pagination,
        )

    def fetch(self, url: str) -> SourceResult:
        links, size_info = FitGirlService.fetch_links(url)
        return SourceResult(
            source_id=self.source_id,
            source_name=self.name,
            title="",
            page_url=url,
            download_links=links,
            file_size=size_info,
        )
