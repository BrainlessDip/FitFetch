"""Game source search explorer widget."""

from __future__ import annotations

import re

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..config import ConfigManager
from ..models.data_models import SourcePagination, SourceResult
from ..sources import ALL_SOURCE_ID, enabled_providers
from ..workers.search_worker import AllSourcesSearchWorker, SourceSearchWorker
from .styles import ModernStyle
from .widgets import ModernGroupBox


class ExplorerWidget(QWidget):
    """Multi-source search explorer."""

    send_to_extractor = pyqtSignal(str)

    def __init__(
        self, config: ConfigManager | None = None, parent=None
    ) -> None:
        super().__init__(parent)
        self._config = config or ConfigManager()
        self._search_worker = None
        self._providers = {p.source_id: p for p in enabled_providers()}
        self._current_query = ""
        self._current_page = 1
        self._pagination = SourcePagination()
        self._all_source_order: list[str] = []
        self._all_results: dict[str, list[SourceResult]] = {}
        self._all_pagination: dict[str, SourcePagination] = {}
        self._all_errors: dict[str, str] = {}
        self._all_known_totals: dict[str, int] = {}
        self._all_received = 0
        self._all_expected = 0
        self._search_workers: list = []
        self._init_ui()

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(10, 10, 10, 10)

        # Search bar
        search_group = ModernGroupBox("Search Game Sources")
        search_layout = QHBoxLayout(search_group)
        search_layout.setSpacing(8)
        search_layout.setContentsMargins(10, 8, 10, 10)

        self.source_combo = QComboBox()
        self.source_combo.setStyleSheet(ModernStyle.combobox_style())
        self.source_combo.setFixedHeight(32)
        self.source_combo.setMinimumWidth(150)
        self.source_combo.addItem("All", ALL_SOURCE_ID)
        for provider in enabled_providers():
            self.source_combo.addItem(provider.name, provider.source_id)
        saved_source = self._config.explorer_selected_source
        if saved_source != ALL_SOURCE_ID and saved_source not in self._providers:
            saved_source = ALL_SOURCE_ID
        self._config.explorer_selected_source = saved_source
        saved_index = self.source_combo.findData(saved_source)
        if saved_index < 0:
            saved_index = self.source_combo.findData(ALL_SOURCE_ID)
        if saved_index >= 0:
            self.source_combo.setCurrentIndex(saved_index)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        search_layout.addWidget(self.source_combo)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText(
            "Search for games... (e.g. GTA, Cyberpunk, Elden Ring)"
        )
        self.search_input.returnPressed.connect(self._on_search)
        search_layout.addWidget(self.search_input)

        self.search_btn = QPushButton("Search")
        self.search_btn.setFixedWidth(90)
        self.search_btn.setFixedHeight(32)
        self.search_btn.clicked.connect(self._on_search)
        search_layout.addWidget(self.search_btn)

        layout.addWidget(search_group)

        # Status
        self.status_label = QLabel("")
        self.status_label.setStyleSheet(
            f"color: {ModernStyle.TEXT_SECONDARY}; font-size: 11px; padding: 2px 4px;"
        )
        layout.addWidget(self.status_label)

        # Results scroll area
        self.results_scroll = QScrollArea()
        self.results_scroll.setWidgetResizable(True)
        self.results_scroll.setStyleSheet(
            "QScrollArea { border: none; background-color: transparent; }"
        )

        self.results_container = QWidget()
        self.results_container.setStyleSheet(
            f"background-color: {ModernStyle.BG_PRIMARY};"
        )
        self.results_layout = QVBoxLayout(self.results_container)
        self.results_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.results_layout.setSpacing(8)
        self.results_layout.setContentsMargins(4, 4, 4, 4)

        self.results_scroll.setWidget(self.results_container)
        layout.addWidget(self.results_scroll)

        # Pagination bar
        self._pagination_bar = QWidget()
        self._pagination_bar.setStyleSheet(f"""
            QWidget {{
                background-color: {ModernStyle.BG_SECONDARY};
                border: 1px solid {ModernStyle.BORDER};
                border-radius: {ModernStyle.RADIUS}px;
            }}
        """)
        pag_layout = QHBoxLayout(self._pagination_bar)
        pag_layout.setContentsMargins(12, 6, 12, 6)
        pag_layout.setSpacing(8)

        pag_btn_style = f"""
            QPushButton {{
                background-color: {ModernStyle.BG_TERTIARY};
                color: {ModernStyle.TEXT_PRIMARY};
                border: 1px solid {ModernStyle.BORDER};
                border-radius: 6px;
                padding: 4px 14px;
                font-size: 11px;
                font-weight: 500;
            }}
            QPushButton:hover {{
                background-color: {ModernStyle.BG_HOVER};
                border-color: {ModernStyle.BORDER_ACTIVE};
            }}
            QPushButton:pressed {{
                background-color: {ModernStyle.BG_ACTIVE};
                padding-top: 5px;
                padding-bottom: 3px;
            }}
            QPushButton:disabled {{
                color: {ModernStyle.TEXT_MUTED};
                background-color: {ModernStyle.BG_SECONDARY};
                border-color: {ModernStyle.BORDER};
            }}
        """

        self._prev_btn = QPushButton("\u2190 Prev")
        self._prev_btn.setStyleSheet(pag_btn_style)
        self._prev_btn.setFixedHeight(28)
        self._prev_btn.clicked.connect(self._on_prev_page)
        pag_layout.addWidget(self._prev_btn)

        self._page_input = QLineEdit()
        self._page_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._page_input.setFixedWidth(110)
        self._page_input.setFixedHeight(28)
        self._page_input.setStyleSheet(f"""
            QLineEdit {{
                background-color: {ModernStyle.BG_TERTIARY};
                color: {ModernStyle.TEXT_PRIMARY};
                border: 1px solid {ModernStyle.BORDER};
                border-radius: 6px;
                padding: 2px 6px;
                font-size: 11px;
                font-weight: 500;
            }}
            QLineEdit:focus {{
                border-color: {ModernStyle.ACCENT};
            }}
        """)
        self._page_input.returnPressed.connect(self._on_page_submit)
        self._page_input.installEventFilter(self)
        pag_layout.addWidget(self._page_input)

        self._next_btn = QPushButton("Next \u2192")
        self._next_btn.setStyleSheet(pag_btn_style)
        self._next_btn.setFixedHeight(28)
        self._next_btn.clicked.connect(self._on_next_page)
        pag_layout.addWidget(self._next_btn)

        self._pagination_bar.setVisible(False)
        layout.addWidget(self._pagination_bar)

    # ------------------------------------------------------------------
    # Source selection
    # ------------------------------------------------------------------

    def current_provider_id(self) -> str:
        return self.source_combo.currentData() or ALL_SOURCE_ID

    def current_provider_name(self) -> str:
        return self.source_combo.currentText() or "source"

    def _is_all_search(self) -> bool:
        return self.current_provider_id() == ALL_SOURCE_ID

    def _reset_all_search_state(self, reset_totals: bool = False) -> None:
        self._all_results = {}
        self._all_pagination = {}
        self._all_errors = {}
        self._all_received = 0
        self._all_expected = 0
        if reset_totals:
            self._all_known_totals = {}
            self._all_source_order = []

    def _supersede_worker(self) -> None:
        worker = self._search_worker
        if worker is None:
            return
        cancel = getattr(worker, "cancel", None)
        if callable(cancel):
            cancel()
        self._search_worker = None

    def _on_source_changed(self, index: int) -> None:
        source_id = self.current_provider_id()
        if source_id == ALL_SOURCE_ID or source_id in self._providers:
            self._config.explorer_selected_source = source_id
        self._supersede_worker()
        self._current_query = ""
        self._current_page = 1
        self._pagination = SourcePagination()
        self._reset_all_search_state(reset_totals=True)
        self._clear_results()
        self._pagination_bar.setVisible(False)
        self.status_label.setText("")
        if self.search_input.text().strip():
            self._on_search()
        else:
            self.search_btn.setEnabled(True)
            self.source_combo.setEnabled(True)

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def _on_search(self) -> None:
        query = self.search_input.text().strip()
        if not query:
            return
        if self._search_worker and self._search_worker.isRunning():
            return
        self._current_query = query
        self._current_page = 1
        self._reset_all_search_state(reset_totals=True)
        self._start_search(query, 1)

    def _on_prev_page(self) -> None:
        if self._current_page > 1 and self._current_query:
            self._current_page -= 1
            self._start_search(self._current_query, self._current_page)

    def _on_next_page(self) -> None:
        if self._current_page < self._pagination.total_pages and self._current_query:
            self._current_page += 1
            self._start_search(self._current_query, self._current_page)

    def _start_search(self, query: str, page: int) -> None:
        if self._search_worker and self._search_worker.isRunning():
            return
        self._reset_all_search_state()
        if self._is_all_search():
            self._start_all_search(query, page)
            return

        self.search_btn.setEnabled(False)
        self._prev_btn.setEnabled(False)
        self._next_btn.setEnabled(False)
        self.status_label.setText(
            f"Searching {self.current_provider_name()} page {page}..."
        )
        self._clear_results()

        self._search_worker = SourceSearchWorker(
            self.current_provider_id(), query, page
        )
        self._search_workers.append(self._search_worker)
        self._search_worker.results_ready.connect(self._on_results)
        self._search_worker.search_error.connect(self._on_error)
        self._search_worker.finished.connect(self._on_worker_finished)
        self._search_worker.start()

    def _start_all_search(self, query: str, page: int) -> None:
        self.search_btn.setEnabled(False)
        self._prev_btn.setEnabled(False)
        self._next_btn.setEnabled(False)
        self._clear_results()
        self.status_label.setText(
            "Searching all sources..." if page == 1
            else f"Searching all sources page {page}..."
        )

        if not self._all_source_order:
            self._all_source_order = [
                provider.source_id for provider in enabled_providers()
            ]
        if not self._all_source_order:
            self.status_label.setText("No enabled sources available.")
            self._pagination = SourcePagination()
            self._on_worker_finished()
            return

        source_ids = [
            source_id
            for source_id in self._all_source_order
            if page <= self._all_known_totals.get(source_id, page)
        ]
        if not source_ids:
            self.status_label.setText("No results found.")
            self._pagination = SourcePagination()
            self._on_worker_finished()
            return

        self._all_expected = len(source_ids)
        worker = AllSourcesSearchWorker(query, page, source_ids)
        worker.provider_results.connect(self._on_all_results)
        worker.provider_error.connect(self._on_all_error)
        worker.finished.connect(self._on_worker_finished)
        self._search_workers.append(worker)
        self._search_worker = worker
        worker.start()

    def _on_worker_finished(self) -> None:
        sender = self.sender()
        if sender is not None:
            if sender in self._search_workers:
                self._search_workers.remove(sender)
            if sender is not self._search_worker:
                return
        self.search_btn.setEnabled(True)
        self.source_combo.setEnabled(True)
        self._update_pagination_ui()
        self._search_worker = None

    def _sender_is_stale(self) -> bool:
        sender = self.sender()
        return sender is not None and sender is not self._search_worker

    def _on_results(
        self, results: list[SourceResult], pagination: SourcePagination
    ) -> None:
        if self._sender_is_stale():
            return
        self._pagination = pagination
        if not results:
            self.status_label.setText("No results found.")
            return

        page_info = (
            f" (page {pagination.current_page}/{pagination.total_pages})"
            if pagination.total_pages > 1
            else ""
        )
        self.status_label.setText(f"Found {len(results)} result(s){page_info}")
        self._render_results(results)

    def _render_results(self, results: list[SourceResult]) -> None:
        self._clear_results()
        for result in results:
            self.results_layout.addWidget(self._create_result_card(result))

    def _combined_all_results(self) -> list[SourceResult]:
        combined: list[SourceResult] = []
        seen_urls: set[str] = set()
        seen_titles: set[str] = set()
        for source_id in self._all_source_order:
            for result in self._all_results.get(source_id, []):
                url_key = result.page_url.strip().rstrip("/").lower()
                title_key = re.sub(
                    r"\W+", " ", result.title.casefold(), flags=re.UNICODE
                ).strip()
                if (url_key and url_key in seen_urls) or (
                    title_key and title_key in seen_titles
                ):
                    continue
                if url_key:
                    seen_urls.add(url_key)
                if title_key:
                    seen_titles.add(title_key)
                combined.append(result)
        return combined

    def _on_all_results(
        self,
        source_id: str,
        results: list[SourceResult],
        pagination: SourcePagination,
    ) -> None:
        if self._sender_is_stale():
            return
        self._all_received += 1
        self._all_results[source_id] = list(results)
        self._all_pagination[source_id] = pagination
        self._all_known_totals[source_id] = max(
            self._all_known_totals.get(source_id, 1),
            max(1, pagination.total_pages),
        )
        self._update_all_results_ui()

    def _on_all_error(self, source_id: str, message: str) -> None:
        if self._sender_is_stale():
            return
        self._all_received += 1
        self._all_errors[source_id] = message
        self._update_all_results_ui()

    def _update_all_results_ui(self) -> None:
        results = self._combined_all_results()
        self._render_results(results)
        total_pages = max(
            (pag.total_pages for pag in self._all_pagination.values()),
            default=1,
        )
        self._pagination = SourcePagination(
            current_page=self._current_page,
            total_pages=max(1, total_pages),
        )
        if self._all_received < self._all_expected:
            self.status_label.setText(
                f"Searching all sources... "
                f"({self._all_received}/{self._all_expected} responded, "
                f"{len(results)} result(s))"
            )
            return

        if results:
            page_info = (
                f" (page {self._current_page}/{self._pagination.total_pages})"
                if self._pagination.total_pages > 1
                else ""
            )
            status = f"Found {len(results)} result(s){page_info}"
        else:
            status = "No results found."
        if self._all_errors:
            names = [
                self._providers[source_id].name
                if source_id in self._providers
                else source_id
                for source_id in self._all_errors
            ]
            status += f" \u00b7 Failed: {', '.join(names)}"
        self.status_label.setText(status)
        self._update_pagination_ui()

    def _on_error(self, message: str) -> None:
        if self._sender_is_stale():
            return
        self.status_label.setText(f"Error: {message}")

    def eventFilter(self, obj, event) -> bool:
        if obj is self._page_input:
            if event.type() == event.Type.FocusIn:
                self._page_input.clear()
            elif event.type() == event.Type.FocusOut:
                self._on_page_submit()
        return super().eventFilter(obj, event)

    def _update_pagination_ui(self) -> None:
        pag = self._pagination
        if pag.total_pages <= 1:
            self._pagination_bar.setVisible(False)
            return
        self._pagination_bar.setVisible(True)
        self._page_input.setText(f"Page {pag.current_page} of {pag.total_pages}")
        self._prev_btn.setEnabled(pag.current_page > 1)
        self._next_btn.setEnabled(pag.current_page < pag.total_pages)

    def _on_page_submit(self) -> None:
        text = self._page_input.text().strip()
        match = re.search(r"(\d+)", text)
        if not match:
            self._page_input.setText(
                f"Page {self._pagination.current_page} of {self._pagination.total_pages}"
            )
            return

        page = int(match.group(1))
        if page < 1 or page > self._pagination.total_pages:
            self._page_input.setText(
                f"Page {self._pagination.current_page} of {self._pagination.total_pages}"
            )
            return

        if page != self._pagination.current_page:
            self._current_page = page
            self._start_search(self._current_query, page)

    def _clear_results(self) -> None:
        while self.results_layout.count():
            item = self.results_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    # ------------------------------------------------------------------
    # Result card
    # ------------------------------------------------------------------

    def _create_result_card(self, result: SourceResult) -> QWidget:
        card = QWidget()
        card.setObjectName("resultCard")
        card.setStyleSheet(f"""
            QWidget#resultCard {{
                background-color: {ModernStyle.BG_SECONDARY};
                border: 1px solid {ModernStyle.BORDER};
                border-left: 3px solid {ModernStyle.ACCENT};
                border-radius: {ModernStyle.RADIUS}px;
            }}
            QWidget#resultCard:hover {{
                border-color: {ModernStyle.BORDER_ACTIVE};
                border-left-color: {ModernStyle.ACCENT_HOVER};
                background-color: #1a2233;
            }}
        """)

        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(8)
        card_layout.setContentsMargins(14, 12, 14, 12)

        # Top row
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)

        title_label = QLabel(result.title)
        title_label.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                font-size: 14px;
                font-weight: 700;
                color: {ModernStyle.TEXT_PRIMARY};
            }}
        """)
        title_label.setWordWrap(True)
        title_col.addWidget(title_label)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)

        if result.source_name:
            source_label = QLabel(f"Source: {result.source_name}")
            source_label.setStyleSheet(f"""
                QLabel {{
                    background-color: rgba(59, 130, 246, 0.12);
                    color: {ModernStyle.ACCENT};
                    border: 1px solid rgba(59, 130, 246, 0.25);
                    border-radius: 4px;
                    padding: 2px 8px;
                    font-size: 10px;
                    font-weight: 600;
                }}
            """)
            source_label.setFixedHeight(20)
            meta_row.addWidget(source_label)

        if result.category:
            for cat in [c.strip() for c in result.category.split(",") if c.strip()]:
                badge = QLabel(cat)
                badge.setStyleSheet(f"""
                    QLabel {{
                        background-color: rgba(59, 130, 246, 0.15);
                        color: {ModernStyle.ACCENT};
                        border: 1px solid rgba(59, 130, 246, 0.3);
                        border-radius: 4px;
                        padding: 2px 8px;
                        font-size: 10px;
                        font-weight: 600;
                    }}
                """)
                badge.setFixedHeight(20)
                meta_row.addWidget(badge)

        if result.date:
            date_label = QLabel(result.date)
            date_label.setStyleSheet(f"""
                QLabel {{
                    background: transparent;
                    color: {ModernStyle.TEXT_MUTED};
                    font-size: 11px;
                }}
            """)
            meta_row.addWidget(date_label)

        if result.comments:
            comment_label = QLabel(result.comments)
            comment_label.setStyleSheet(f"""
                QLabel {{
                    background: transparent;
                    color: {ModernStyle.TEXT_MUTED};
                    font-size: 10px;
                }}
            """)
            meta_row.addWidget(comment_label)

        meta_row.addStretch()
        title_col.addLayout(meta_row)

        metadata = result.additional_metadata or {}
        details: list[str] = []
        if result.version:
            details.append(f"Version: {result.version}")
        if result.file_size:
            details.append(f"Size: {result.file_size}")
        developer = metadata.get("developer")
        if developer:
            details.append(f"Developer: {developer}")
        mirror_count = metadata.get("mirror_count")
        if mirror_count is not None and mirror_count != "":
            details.append(f"Mirrors: {mirror_count}")
        if details:
            details_label = QLabel(" · ".join(details))
            details_label.setWordWrap(True)
            details_label.setStyleSheet(f"""
                QLabel {{
                    background: transparent;
                    color: {ModernStyle.TEXT_SECONDARY};
                    font-size: 11px;
                }}
            """)
            title_col.addWidget(details_label)

        top_row.addLayout(title_col, 1)
        card_layout.addLayout(top_row)

        # Buttons row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        card_btn_style = ModernStyle.card_button_style()

        extract_btn = QPushButton("Extract")
        extract_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {ModernStyle.ACCENT_PRESSED};
                color: white;
                border: none;
                border-radius: 6px;
                padding: 5px 18px;
                font-size: 11px;
                font-weight: 600;
                min-width: 60px;
            }}
            QPushButton:hover {{
                background-color: {ModernStyle.ACCENT};
            }}
            QPushButton:pressed {{
                background-color: #153DAB;
                padding-top: 6px;
                padding-bottom: 4px;
            }}
        """)
        extract_btn.setFixedHeight(28)
        extract_btn.clicked.connect(lambda _, r=result: self._on_extract(r))
        btn_row.addWidget(extract_btn)

        browser_btn = QPushButton("Open Website")
        browser_btn.setStyleSheet(card_btn_style)
        browser_btn.setFixedHeight(28)
        browser_btn.clicked.connect(lambda _, r=result: self._on_open_website(r))
        btn_row.addWidget(browser_btn)

        btn_row.addStretch()
        card_layout.addLayout(btn_row)

        return card

    def _on_extract(self, result: SourceResult) -> None:
        self.send_to_extractor.emit(result.page_url)

    def _on_open_website(self, result: SourceResult) -> None:
        QDesktopServices.openUrl(QUrl(result.page_url))


FitGirlExplorerWidget = ExplorerWidget
