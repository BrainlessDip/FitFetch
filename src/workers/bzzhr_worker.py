"""Worker for resolving pasted BZZHR links from the Custom tab."""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from ..extraction.cloudflare import CloudflareBypass
from ..logger import logger
from ..services.bzzhr_service import resolve_bzzhr_link


class BzzhrCustomWorker(QThread):
    """Resolve pasted BZZHR landing pages to direct links off the UI thread."""

    log_message = pyqtSignal(str)
    link_resolved = pyqtSignal(str, str)
    link_failed = pyqtSignal(str, str)

    def __init__(self, links: list[str], parent=None) -> None:
        super().__init__(parent)
        self.links = links
        self._shutdown_requested = False

    def run(self) -> None:
        try:
            cf_bypass = CloudflareBypass(threads=1)
            for link in self.links:
                if self._shutdown_requested:
                    break
                self.log_message.emit("[INFO] Resolving custom BZZHR URL...")
                result = resolve_bzzhr_link(
                    cf_bypass,
                    link,
                    log=self.log_message.emit,
                )
                if result.direct_url:
                    self.log_message.emit(
                        f"[INFO] Direct URL: {result.direct_url}"
                    )
                    self.link_resolved.emit(link, result.direct_url)
                else:
                    error = result.error or "Unknown error"
                    self.log_message.emit(f"[ERROR] {error}")
                    self.link_failed.emit(link, error)
        except Exception as exc:
            logger.exception("BzzhrCustomWorker error")
            self.log_message.emit(f"[ERROR] {exc}")
