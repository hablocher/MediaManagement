"""Aba PyQt6 de Biblioteca unificada (Finder, Telegram, Favoritos, Lidos e Estatísticas)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.file_picker import open_folder
from media_management.finder.library_service import LibraryService
from media_management.integrations.pipeline import list_unified_library

from .helpers import open_path_default


class FinderLibraryTab(QWidget):
    """Gerencia biblioteca unificada (Finder + Telegram), favoritos e estatísticas."""

    open_in_finder_requested = pyqtSignal(str)

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.library = LibraryService(db.finder)
        self._result_paths: List[str] = []
        self._fav_paths: List[str] = []
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        title_lbl = QLabel("Biblioteca Unificada")
        title_lbl.setObjectName("pageTitle")
        root.addWidget(title_lbl)

        # Busca e filtro por origem
        search_layout = QHBoxLayout()
        search_layout.addWidget(QLabel("Origem:"))
        self.source_combo = QComboBox()
        self.source_combo.addItem("Todos", "all")
        self.source_combo.addItem("Finder / Local", "finder")
        self.source_combo.addItem("Telegram", "telegram")
        self.source_combo.addItem("Calibre", "calibre")
        self.source_combo.addItem("Favoritos", "favorites")
        self.source_combo.addItem("Lidos", "read")
        self.source_combo.currentIndexChanged.connect(self._run_search)
        search_layout.addWidget(self.source_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Busca instantânea na biblioteca unificada...")
        self.search_edit.returnPressed.connect(self._run_search)
        btn_search = QPushButton("Buscar")
        btn_search.clicked.connect(self._run_search)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh_all)
        search_layout.addWidget(self.search_edit, stretch=1)
        search_layout.addWidget(btn_search)
        search_layout.addWidget(btn_refresh)
        root.addLayout(search_layout)

        splitter = QSplitter()

        # Resultados unificados
        results_group = QGroupBox("Biblioteca Unificada")
        r_layout = QVBoxLayout(results_group)
        self.results_list = QListWidget()
        self.results_list.itemDoubleClicked.connect(lambda _item: self._open_result())
        r_layout.addWidget(self.results_list, stretch=1)
        r_btns = QHBoxLayout()
        btn_r_open = QPushButton("Abrir")
        btn_r_open.clicked.connect(self._open_result)
        btn_r_finder = QPushButton("Abrir no Media Finder")
        btn_r_finder.clicked.connect(self._send_result_to_finder)
        btn_r_folder = QPushButton("Abrir pasta")
        btn_r_folder.clicked.connect(self._open_result_folder)
        btn_r_fav = QPushButton("Favoritar")
        btn_r_fav.clicked.connect(self._fav_result)
        r_btns.addWidget(btn_r_open)
        r_btns.addWidget(btn_r_finder)
        r_btns.addWidget(btn_r_folder)
        r_btns.addWidget(btn_r_fav)
        r_btns.addStretch()
        r_layout.addLayout(r_btns)
        splitter.addWidget(results_group)

        # Favoritos
        favs_group = QGroupBox("Favoritos")
        f_layout = QVBoxLayout(favs_group)
        self.favorites_list = QListWidget()
        self.favorites_list.itemDoubleClicked.connect(lambda _item: self._open_fav())
        f_layout.addWidget(self.favorites_list, stretch=1)
        f_btns = QHBoxLayout()
        btn_f_open = QPushButton("Abrir")
        btn_f_open.clicked.connect(self._open_fav)
        btn_f_folder = QPushButton("Abrir pasta")
        btn_f_folder.clicked.connect(self._open_fav_folder)
        btn_f_remove = QPushButton("Remover")
        btn_f_remove.clicked.connect(self._remove_fav)
        f_btns.addWidget(btn_f_open)
        f_btns.addWidget(btn_f_folder)
        f_btns.addWidget(btn_f_remove)
        f_btns.addStretch()
        f_layout.addLayout(f_btns)
        splitter.addWidget(favs_group)

        # Estatísticas
        stats_group = QGroupBox("Estatísticas")
        s_layout = QVBoxLayout(stats_group)
        self.stats_text = QTextEdit()
        self.stats_text.setReadOnly(True)
        s_layout.addWidget(self.stats_text)
        splitter.addWidget(stats_group)

        root.addWidget(splitter, stretch=1)

    def _run_search(self) -> None:
        query = self.search_edit.text().strip()
        source = str(self.source_combo.currentData() or "all")
        self.results_list.clear()
        self._result_paths = []
        rows = list_unified_library(self.db, source_filter=source, query=query, limit=200)
        for row in rows:
            path = str(row.get("path") or "")
            name = str(row.get("name") or Path(path).name)
            origin = str(row.get("source") or "")
            flags = []
            if row.get("is_favorite"):
                flags.append("★")
            if row.get("is_read"):
                flags.append("Lido")
            badge = f"[{' | '.join([origin] + flags)}]" if origin or flags else ""
            label = f"{badge} {name}".strip()
            if path:
                label = f"{label} — {path}"
            self._result_paths.append(path)
            self.results_list.addItem(label)

    def _selected_result(self) -> Optional[str]:
        row = self.results_list.currentRow()
        if 0 <= row < len(self._result_paths) and self._result_paths[row]:
            return self._result_paths[row]
        return None

    def _selected_fav(self) -> Optional[str]:
        row = self.favorites_list.currentRow()
        if 0 <= row < len(self._fav_paths) and self._fav_paths[row]:
            return self._fav_paths[row]
        return None

    def _open_result(self) -> None:
        path = self._selected_result()
        if path and Path(path).exists():
            open_path_default(path)
            self.library.record_file_opened(path)

    def _send_result_to_finder(self) -> None:
        path = self._selected_result()
        if path:
            self.open_in_finder_requested.emit(path)

    def _open_result_folder(self) -> None:
        path = self._selected_result()
        if path:
            open_folder(path)

    def _fav_result(self) -> None:
        path = self._selected_result()
        if path:
            added = self.library.toggle_favorite(path)
            self.refresh_all()
            msg = "adicionado aos favoritos." if added else "removido dos favoritos."
            QMessageBox.information(self, "Favoritos", f"{Path(path).name} {msg}")

    def _open_fav(self) -> None:
        path = self._selected_fav()
        if path and Path(path).exists():
            open_path_default(path)
            self.library.record_file_opened(path)

    def _open_fav_folder(self) -> None:
        path = self._selected_fav()
        if path:
            open_folder(path)

    def _remove_fav(self) -> None:
        path = self._selected_fav()
        if path:
            self.library.toggle_favorite(path)
            self.refresh_all()

    def refresh_all(self) -> None:
        self.favorites_list.clear()
        favs = self.library.list_favorites()
        self._fav_paths = [str(fav.get("file_path", "")) for fav in favs]
        for fav in favs:
            self.favorites_list.addItem(f"{fav.get('label', '')} — {fav.get('file_path', '')}")
        self.stats_text.setPlainText(self.library.format_stats_report())
        self._run_search()
