"""Diálogos PyQt6 modulares do Media Finder (wrappers finos sobre ``panels.py``)."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from media_management.finder.library_service import LibraryService

from .panels import (
    AdvancedSettingsPanel,
    FavoritesPanel,
    InstantSearchPanel,
    PresetsPanel,
    ProgressPanel,
    StatsPanel,
)


def _wrap_panel_in_dialog(
    title: str,
    width: int,
    height: int,
    panel: QWidget,
    parent: Optional[QWidget] = None,
) -> QDialog:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.resize(width, height)
    layout = QVBoxLayout(dlg)
    layout.addWidget(panel, stretch=1)
    btns = QHBoxLayout()
    btns.addStretch()
    btn_close = QPushButton("Fechar")
    btn_close.clicked.connect(dlg.accept)
    btns.addWidget(btn_close)
    layout.addLayout(btns)
    return dlg


class AdvancedSettingsDialog(QDialog):
    """Janela de opções avançadas do Media Finder."""

    def __init__(
        self,
        config: Dict[str, Any],
        on_save: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Opções Avançadas — Media Finder")
        self.resize(620, 560)
        layout = QVBoxLayout(self)

        def _save_and_close(updated: Dict[str, Any]) -> None:
            on_save(updated)
            self.accept()

        self.panel = AdvancedSettingsPanel(
            get_config=lambda: dict(config),
            on_save=_save_and_close,
            parent=self,
        )
        layout.addWidget(self.panel, stretch=1)

        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        layout.addWidget(btn_cancel, alignment=Qt.AlignmentFlag.AlignRight)


class StatsDialog(QDialog):
    """Exibe estatísticas de consumo da biblioteca."""

    def __init__(self, service: LibraryService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Estatísticas de Consumo")
        self.resize(480, 380)
        layout = QVBoxLayout(self)
        self.panel = StatsPanel(service, parent=self)
        layout.addWidget(self.panel, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)


class FavoritesDialog(QDialog):
    """Gerencia favoritos salvos no SQLite."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Meus Favoritos")
        self.resize(640, 400)
        layout = QVBoxLayout(self)
        self.panel = FavoritesPanel(service, on_open=on_open, parent=self)
        layout.addWidget(self.panel, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)


class InstantSearchDialog(QDialog):
    """Diálogo de busca instantânea (SQLite FTS5)."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Busca Rápida (FTS5)")
        self.resize(700, 440)
        layout = QVBoxLayout(self)
        self.panel = InstantSearchPanel(service, on_open=on_open, parent=self)
        layout.addWidget(self.panel, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)
        self.panel.query_edit.setFocus()


class PresetsDialog(QDialog):
    """Gerencia presets de filtros salvos no SQLite."""

    def __init__(
        self,
        service: LibraryService,
        get_current_config: Callable[[], Dict[str, Any]],
        apply_config: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Presets de Filtros")
        self.resize(480, 360)
        layout = QVBoxLayout(self)
        self.panel = PresetsPanel(
            service,
            get_current_config=get_current_config,
            apply_config=apply_config,
            parent=self,
        )
        layout.addWidget(self.panel, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)


class ProgressDialog(QDialog):
    """Exibe progresso de leitura (X/Y lidos e %) por pasta com reset seletivo."""

    def __init__(
        self,
        service: LibraryService,
        folders: List[str],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Progresso por Coleção")
        self.resize(640, 380)
        layout = QVBoxLayout(self)
        self.panel = ProgressPanel(service, get_folders=lambda: list(folders), parent=self)
        self.panel.refresh()
        layout.addWidget(self.panel, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)


__all__ = [
    "AdvancedSettingsDialog",
    "FavoritesDialog",
    "InstantSearchDialog",
    "PresetsDialog",
    "ProgressDialog",
    "StatsDialog",
]
