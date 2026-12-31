"""Aba PyQt6 de Biblioteca (busca FTS5, favoritos, tags e estatísticas)."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.library_service import LibraryService


class FinderLibraryTab(QWidget):
    """Gerencia busca instantânea, favoritos e estatísticas de consumo."""

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.library = LibraryService(db.finder)
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # Busca instantânea
        search_layout = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Busca instantânea no catálogo local...")
        self.search_edit.returnPressed.connect(self._run_search)
        btn_search = QPushButton("Buscar")
        btn_search.clicked.connect(self._run_search)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh_all)
        search_layout.addWidget(self.search_edit)
        search_layout.addWidget(btn_search)
        search_layout.addWidget(btn_refresh)
        root.addLayout(search_layout)

        splitter = QSplitter()

        results_group = QGroupBox("Resultados da busca")
        r_layout = QVBoxLayout(results_group)
        self.results_list = QListWidget()
        r_layout.addWidget(self.results_list)
        splitter.addWidget(results_group)

        favs_group = QGroupBox("Favoritos")
        f_layout = QVBoxLayout(favs_group)
        self.favorites_list = QListWidget()
        f_layout.addWidget(self.favorites_list)
        splitter.addWidget(favs_group)

        stats_group = QGroupBox("Estatísticas")
        s_layout = QVBoxLayout(stats_group)
        self.stats_text = QTextEdit()
        self.stats_text.setReadOnly(True)
        s_layout.addWidget(self.stats_text)
        splitter.addWidget(stats_group)

        root.addWidget(splitter, stretch=1)

    def _run_search(self) -> None:
        query = self.search_edit.text().strip()
        self.results_list.clear()
        if not query:
            return
        for row in self.library.instant_search(query, limit=100):
            label = row.get("path") or row.get("name") or str(row)
            self.results_list.addItem(label)

    def refresh_all(self) -> None:
        self.favorites_list.clear()
        for fav in self.library.list_favorites():
            self.favorites_list.addItem(f"{fav.get('label', '')} — {fav.get('file_path', '')}")
        self.stats_text.setPlainText(self.library.format_stats_report())
