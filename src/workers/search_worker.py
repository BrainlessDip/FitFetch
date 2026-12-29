"""Background workers for source searches."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from PyQt6.QtCore import QThread, pyqtSignal

from ..logger import logger
from ..sources import enabled_providers, get_provider


class SourceSearchWorker(QThread):
    """Search any registered source in a background thread."""

    results_ready = pyqtSignal(list, object)
    search_error = pyqtSignal(str)

    def __init__(
        self, source_id: str, query: str, page: int = 1, parent=None
    ) -> None:
        super().__init__(parent)
        self.source_id = source_id
        self.query = query
        self.page = page
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        try:
            provider = get_provider(self.source_id)
            results, pagination = provider.search(self.query, self.page)
            if not self._cancelled:
                self.results_ready.emit(results, pagination)
        except Exception as exc:
            logger.exception("SourceSearchWorker error")
            if not self._cancelled:
                self.search_error.emit(f"Search failed: {exc}")


class FitGirlSearchWorker(SourceSearchWorker):
    """Perform a FitGirl search in a background thread."""

    def __init__(self, query: str, page: int = 1, parent=None) -> None:
        super().__init__("fitgirl", query, page, parent)


class AllSourcesSearchWorker(QThread):
    """Search every enabled source concurrently and emit results as they arrive."""

    provider_results = pyqtSignal(str, list, object)
    provider_error = pyqtSignal(str, str)

    def __init__(
        self,
        query: str,
        page: int = 1,
        source_ids: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.query = query
        self.page = page
        self.source_ids = source_ids
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        if self.source_ids is None:
            source_ids = [provider.source_id for provider in enabled_providers()]
        else:
            source_ids = list(self.source_ids)

        providers = []
        for source_id in source_ids:
            try:
                providers.append(get_provider(source_id))
            except Exception as exc:
                logger.exception("AllSourcesSearchWorker provider lookup error")
                if not self._cancelled:
                    self.provider_error.emit(source_id, f"Search failed: {exc}")

        if not providers:
            return

        def search(provider):
            results, pagination = provider.search(self.query, self.page)
            return provider.source_id, results, pagination

        with ThreadPoolExecutor(max_workers=len(providers)) as executor:
            futures = {
                executor.submit(search, provider): provider
                for provider in providers
            }
            for future in as_completed(futures):
                if self._cancelled:
                    continue
                provider = futures[future]
                try:
                    source_id, results, pagination = future.result()
                except Exception as exc:
                    logger.exception("AllSourcesSearchWorker search error")
                    if not self._cancelled:
                        self.provider_error.emit(
                            provider.source_id, f"Search failed: {exc}"
                        )
                    continue
                if not self._cancelled:
                    self.provider_results.emit(source_id, results, pagination)
