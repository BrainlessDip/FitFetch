"""Help page listing registered game sources and their download-link providers."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..sources import enabled_providers
from .styles import ModernStyle


class SupportedSourcesPage(QWidget):
    """Displays enabled source providers and their supported link providers."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._build_ui()
        self._refresh()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        title = QLabel("Supported Sources")
        title.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                color: {ModernStyle.TEXT_PRIMARY};
                font-size: 20px;
                font-weight: 700;
            }}
        """)
        layout.addWidget(title)

        description = QLabel(
            "Find out which game sources and download-link providers are "
            "currently supported by FitFetch."
        )
        description.setWordWrap(True)
        description.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                color: {ModernStyle.TEXT_SECONDARY};
                font-size: 12px;
            }}
        """)
        layout.addWidget(description)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet(
            "QScrollArea { border: none; background-color: transparent; }"
        )

        self._container = QWidget()
        self._container.setStyleSheet(
            f"background-color: {ModernStyle.BG_PRIMARY};"
        )
        self._cards_layout = QVBoxLayout(self._container)
        self._cards_layout.setContentsMargins(0, 8, 0, 0)
        self._cards_layout.setSpacing(10)
        self._cards_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        self._scroll.setWidget(self._container)
        layout.addWidget(self._scroll)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh()

    def _clear_cards(self) -> None:
        while self._cards_layout.count():
            item = self._cards_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _refresh(self) -> None:
        self._clear_cards()
        providers = [p for p in enabled_providers() if p.enabled]

        if not providers:
            empty = QLabel("No supported sources are currently registered.")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"""
                QLabel {{
                    background: transparent;
                    color: {ModernStyle.TEXT_MUTED};
                    font-size: 12px;
                    padding: 24px 8px;
                }}
            """)
            self._cards_layout.addWidget(empty)
            self._cards_layout.addStretch()
            return

        for provider in providers:
            self._cards_layout.addWidget(self._create_source_card(provider))
        self._cards_layout.addStretch()

    def _create_source_card(self, provider) -> QWidget:
        card = QWidget()
        card.setObjectName("sourceCard")
        card.setStyleSheet(f"""
            QWidget#sourceCard {{
                background-color: {ModernStyle.BG_SECONDARY};
                border: 1px solid {ModernStyle.BORDER};
                border-left: 3px solid {ModernStyle.ACCENT};
                border-radius: {ModernStyle.RADIUS}px;
            }}
        """)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(10)

        name_label = QLabel(provider.name)
        name_label.setWordWrap(True)
        name_label.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                color: {ModernStyle.TEXT_PRIMARY};
                font-size: 15px;
                font-weight: 700;
            }}
        """)
        card_layout.addWidget(name_label)

        links_row = QHBoxLayout()
        links_row.setSpacing(8)

        links_label = QLabel("Download links:")
        links_label.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                color: {ModernStyle.TEXT_SECONDARY};
                font-size: 11px;
            }}
        """)
        links_row.addWidget(links_label)

        if provider.link_providers:
            for link_provider in provider.link_providers:
                badge = QLabel(link_provider)
                badge.setFixedHeight(22)
                badge.setStyleSheet(f"""
                    QLabel {{
                        background-color: rgba(59, 130, 246, 0.15);
                        color: {ModernStyle.ACCENT};
                        border: 1px solid rgba(59, 130, 246, 0.3);
                        border-radius: 4px;
                        padding: 2px 8px;
                        font-size: 11px;
                        font-weight: 600;
                    }}
                """)
                links_row.addWidget(badge)
        else:
            no_links = QLabel("None listed")
            no_links.setStyleSheet(f"""
                QLabel {{
                    background: transparent;
                    color: {ModernStyle.TEXT_MUTED};
                    font-size: 11px;
                }}
            """)
            links_row.addWidget(no_links)

        links_row.addStretch()
        card_layout.addLayout(links_row)
        return card
