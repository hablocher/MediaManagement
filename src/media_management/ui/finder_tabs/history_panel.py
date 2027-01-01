"""Painel de histórico categorizado (Quadrinhos, Filmes, Livros, Outros) do Media Finder."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from media_management.finder.file_picker import open_folder
from media_management.plugins.base import detect_media_type

_CATEGORIES = (
    ("comic", "Quadrinhos"),
    ("movie", "Filmes"),
    ("book", "Livros"),
    ("other", "Outros"),
)


class HistoryPanel(QGroupBox):
    """Exibe histórico agrupado por categoria com limite independente por tipo."""

    def __init__(
        self,
        get_history: Callable[[int], List[str]],
        get_limit: Callable[[], int],
        on_open: Callable[[str], None],
        on_mark_read: Callable[[str], None],
        on_toggle_fav: Callable[[str], None],
        on_track_folder: Optional[Callable[[str], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__("Histórico", parent)
        self._get_history = get_history
        self._get_limit = get_limit
        self._on_open = on_open
        self._on_mark_read = on_mark_read
        self._on_toggle_fav = on_toggle_fav
        self._on_track_folder = on_track_folder
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Categoria:"))
        self.cat_combo = QComboBox()
        self.cat_combo.addItem("Todos", "all")
        for key, label in _CATEGORIES:
            self.cat_combo.addItem(label, key)
        self.cat_combo.currentIndexChanged.connect(self.refresh)
        filter_row.addWidget(self.cat_combo, stretch=1)
        layout.addLayout(filter_row)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.container = QWidget()
        self.items_layout = QVBoxLayout(self.container)
        self.items_layout.setContentsMargins(4, 4, 4, 4)
        self.items_layout.setSpacing(4)
        self.items_layout.addStretch()
        self.scroll.setWidget(self.container)
        layout.addWidget(self.scroll, stretch=1)

    def refresh(self) -> None:
        while self.items_layout.count():
            item = self.items_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        limit = max(1, min(50, int(self._get_limit())))
        history = self._get_history(limit * len(_CATEGORIES))

        grouped: Dict[str, List[str]] = {k: [] for k, _ in _CATEGORIES}
        for file_path in history:
            cat_key = detect_media_type(Path(file_path))
            if len(grouped[cat_key]) < limit:
                grouped[cat_key].append(file_path)

        total_shown = sum(len(v) for v in grouped.values())
        selected_key = str(self.cat_combo.currentData() or "all")
        self.cat_combo.blockSignals(True)
        self.cat_combo.setItemText(0, f"Todos ({total_shown})")
        for idx_cat, (key, label) in enumerate(_CATEGORIES, start=1):
            self.cat_combo.setItemText(idx_cat, f"{label} ({len(grouped[key])})")
        self.cat_combo.blockSignals(False)

        to_render = (
            [(k, lbl) for k, lbl in _CATEGORIES if grouped[k]]
            if selected_key == "all"
            else [(k, lbl) for k, lbl in _CATEGORIES if k == selected_key]
        )
        if not any(grouped[k] for k, _ in to_render):
            empty_lbl = QLabel("Nenhum item nesta categoria.")
            empty_lbl.setObjectName("pageSubtitle")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.items_layout.addWidget(empty_lbl)
            self.items_layout.addStretch()
            return

        for key, label in to_render:
            items_in_cat = grouped[key]
            if not items_in_cat:
                continue
            header = QLabel(f"{label} ({len(items_in_cat)})")
            header.setObjectName("sectionHeader")
            self.items_layout.addWidget(header)

            for idx, file_path in enumerate(items_in_cat, start=1):
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(4)

                name = Path(file_path).name
                display = name if len(name) <= 44 else name[:41] + "..."
                btn_item = QPushButton(f"{idx}. {display.replace('&', '&&')}")
                btn_item.setToolTip(file_path)
                btn_item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                btn_item.clicked.connect(lambda _chk=False, p=file_path: self._on_open(p))
                row_layout.addWidget(btn_item, stretch=1)

                btn_menu = QToolButton()
                btn_menu.setText("...")
                btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                menu = QMenu(btn_menu)

                act_open = QAction("Abrir arquivo", menu)
                act_open.triggered.connect(lambda _chk=False, p=file_path: self._on_open(p))
                menu.addAction(act_open)

                act_folder = QAction("Abrir pasta", menu)
                act_folder.triggered.connect(lambda _chk=False, p=file_path: open_folder(p))
                menu.addAction(act_folder)

                read_label = "Marcar como assistido" if key == "movie" else "Marcar como lido"
                act_read = QAction(read_label, menu)
                act_read.triggered.connect(lambda _chk=False, p=file_path: self._on_mark_read(p))
                menu.addAction(act_read)

                act_fav = QAction("Favoritar / Desfavoritar", menu)
                act_fav.triggered.connect(lambda _chk=False, p=file_path: self._on_toggle_fav(p))
                menu.addAction(act_fav)

                if self._on_track_folder is not None:
                    act_track = QAction("Acompanhar pasta", menu)
                    act_track.triggered.connect(
                        lambda _chk=False, p=file_path: self._on_track_folder(p)
                    )
                    menu.addAction(act_track)

                act_copy = QAction("Copiar caminho", menu)
                act_copy.triggered.connect(
                    lambda _chk=False, p=file_path: QApplication.clipboard().setText(p)
                )
                menu.addAction(act_copy)

                btn_menu.setMenu(menu)
                row_layout.addWidget(btn_menu)
                self.items_layout.addWidget(row)

        self.items_layout.addStretch()


__all__ = ["HistoryPanel"]
