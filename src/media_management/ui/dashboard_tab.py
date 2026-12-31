"""Página de Dashboard unificado da coleção, progresso de séries/desenhos e duplicatas."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.collection_health import (
    find_cross_library_duplicates,
    get_collection_summary,
)
from media_management.finder.watch_tracker import WatchTracker


class DashboardTab(QWidget):
    """Visão geral da coleção, duplicatas potenciais e séries/desenhos assistidos."""

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.watch_tracker = WatchTracker(db)
        self._cards: dict[str, QLabel] = {}
        self._build_ui()
        self.refresh()

    def _make_card(self, key: str, title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("statCard")
        lay = QVBoxLayout(card)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("statTitle")
        lbl_v = QLabel("0")
        lbl_v.setObjectName("statValue")
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_v)
        self._cards[key] = lbl_v
        return card

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        header = QVBoxLayout()
        title = QLabel("Dashboard da Coleção")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Resumo local unificado, duplicatas detectadas e progresso de séries/desenhos.")
        subtitle.setObjectName("pageSubtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh)
        top.addLayout(header, stretch=1)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        grid = QGridLayout()
        grid.addWidget(self._make_card("pool_total", "Pool Telegram (Total)"), 0, 0)
        grid.addWidget(self._make_card("pool_comic", "Pool Quadrinhos"), 0, 1)
        grid.addWidget(self._make_card("pool_book", "Pool Livros"), 0, 2)
        grid.addWidget(self._make_card("pool_movie", "Pool Vídeos"), 0, 3)
        grid.addWidget(self._make_card("wishlist", "Wishlist"), 1, 0)
        grid.addWidget(self._make_card("pending_review", "Triagem Manual"), 1, 1)
        grid.addWidget(self._make_card("media_items", "Índice Local (FTS5)"), 1, 2)
        grid.addWidget(self._make_card("watched_series", "Séries/Desenhos Assistidos"), 1, 3)
        layout.addLayout(grid)

        dup_lbl = QLabel("Duplicatas potenciais (mesmo nome em caminhos diferentes)")
        dup_lbl.setObjectName("sectionHeader")
        layout.addWidget(dup_lbl)
        self.dup_table = QTableWidget(0, 3)
        self.dup_table.setHorizontalHeaderLabels(["Arquivo", "Cópias", "Caminhos"])
        self.dup_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dup_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.dup_table.verticalHeader().setVisible(False)
        dh = self.dup_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.dup_table, stretch=1)

        watch_lbl = QLabel("Progresso de Séries e Desenhos")
        watch_lbl.setObjectName("sectionHeader")
        layout.addWidget(watch_lbl)
        self.watch_table = QTableWidget(0, 4)
        self.watch_table.setHorizontalHeaderLabels(["Série / Desenho", "Último", "Próximo", "Assistidos"])
        self.watch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.watch_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.watch_table.verticalHeader().setVisible(False)
        wh = self.watch_table.horizontalHeader()
        wh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        wh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        wh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        wh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.watch_table, stretch=1)

    def refresh(self) -> None:
        summary = get_collection_summary(self.db)
        for key, lbl in self._cards.items():
            lbl.setText(str(summary.get(key, 0)))

        dups = find_cross_library_duplicates(self.db, limit=100)
        self.dup_table.setRowCount(0)
        for d in dups:
            r = self.dup_table.rowCount()
            self.dup_table.insertRow(r)
            self.dup_table.setItem(r, 0, QTableWidgetItem(str(d["name"])))
            self.dup_table.setItem(r, 1, QTableWidgetItem(str(d["count"])))
            self.dup_table.setItem(r, 2, QTableWidgetItem(str(d["paths"])))

        prog = self.watch_tracker.list_progress(limit=50)
        self.watch_table.setRowCount(0)
        for p in prog:
            r = self.watch_table.rowCount()
            self.watch_table.insertRow(r)
            s_val, e_val = int(p["last_season"]), int(p["last_episode"])
            self.watch_table.setItem(r, 0, QTableWidgetItem(str(p["series_name"])))
            self.watch_table.setItem(r, 1, QTableWidgetItem(f"T{s_val:02d}E{e_val:02d}"))
            self.watch_table.setItem(r, 2, QTableWidgetItem(f"T{s_val:02d}E{e_val + 1:02d}"))
            self.watch_table.setItem(r, 3, QTableWidgetItem(str(p["watched_count"])))


__all__ = ["DashboardTab"]
