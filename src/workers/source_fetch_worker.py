"""Background worker for fetching source pages."""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from ..logger import logger
from ..sources import get_provider


class SourceFetchWorker(QThread):
    """Fetch download links from any registered source page."""

    status_update = pyqtSignal(str)
    fetch_complete = pyqtSignal(list, dict)
    error_occurred = pyqtSignal(str)
    size_info = pyqtSignal(str)

    def __init__(self, source_id: str, url: str, parent=None) -> None:
        super().__init__(parent)
        self.source_id = source_id
        self.url = url

    def run(self) -> None:
        try:
            provider = get_provider(self.source_id)
            self.status_update.emit(f"Fetching links from {provider.name}...")
            result = provider.fetch(self.url)
            if result.file_size:
                self.size_info.emit(result.file_size)
            metadata_by_url: dict = {}
            for payload in result.additional_metadata.get("payloads", []):
                decoded = payload.get("decoded_url")
                if not decoded:
                    continue
                metadata_by_url[decoded.split("#", 1)[0]] = {
                    "filename": payload.get("filename"),
                    "size_label": payload.get("size_label"),
                    "size_bytes": payload.get("size_bytes"),
                    "section": payload.get("section"),
                    "platform": payload.get("platform"),
                    "host": payload.get("host"),
                }
            self.fetch_complete.emit(result.download_links, metadata_by_url)
        except Exception as exc:
            logger.exception("SourceFetchWorker error")
            self.error_occurred.emit(f"Fetch error: {exc}")
