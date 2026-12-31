"""Página dedicada de Bibliotecas (Quadrinhos/YAC, Filmes e Séries)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PyQt6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.file_picker import open_folder


class LibraryListGroup(QGroupBox):
    """Grupo reutilizável para gerenciar múltiplas bibliotecas e uma padrão."""

    def __init__(
        self,
        title: str,
        db: UnifiedDatabase,
        list_key: str,
        default_key: str,
        marker_relpath: str = "",
        marker_label: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(title, parent)
        self.db = db
        self.list_key = list_key
        self.default_key = default_key
        self.marker_relpath = marker_relpath
        self.marker_label = marker_label
        self._items: List[Dict[str, str]] = []
        self._default_path = ""

        lay = QVBoxLayout(self)
        self.list_widget = QListWidget()
        self.list_widget.setMinimumHeight(90)
        self.list_widget.setMaximumHeight(140)
        lay.addWidget(self.list_widget)

        btns = QHBoxLayout()
        btn_add = QPushButton("+ Adicionar")
        btn_add.clicked.connect(self._add)
        btn_rm = QPushButton("- Remover")
        btn_rm.clicked.connect(self._remove)
        btn_def = QPushButton("Definir como padrão")
        btn_def.clicked.connect(self._set_default)
        btn_open = QPushButton("Abrir pasta")
        btn_open.clicked.connect(self._open)
        for b in (btn_add, btn_rm, btn_def, btn_open):
            btns.addWidget(b)
        btns.addStretch()
        lay.addLayout(btns)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("pageSubtitle")
        lay.addWidget(self.status_lbl)

    def load(self) -> None:
        raw = self.db.finder.get_setting(self.list_key, [])
        self._items = [
            {"name": str(it["name"]), "path": str(it["path"])}
            for it in (raw if isinstance(raw, list) else [])
            if isinstance(it, dict) and it.get("path")
        ]
        self._default_path = str(self.db.finder.get_setting(self.default_key, "") or "").strip()
        if not self._default_path and self._items:
            self._default_path = self._items[0]["path"]
        self._refresh()

    def _save(self) -> None:
        self.db.finder.set_setting(self.list_key, self._items)
        self.db.finder.set_setting(self.default_key, self._default_path)

    def _refresh(self) -> None:
        self.list_widget.clear()
        for it in self._items:
            name, path = it["name"], it["path"]
            is_def = bool(self._default_path and path.lower() == self._default_path.lower())
            if self.marker_relpath:
                marker_name = Path(self.marker_relpath).name
                ok = (Path(path) / self.marker_relpath).is_file() or (
                    Path(path) / marker_name
                ).is_file()
                suffix = f" ({self.marker_label} ok)" if ok else f" ({self.marker_label} ausente)"
            else:
                suffix = " (ok)" if Path(path).is_dir() else " (pasta ausente)"
            tag = " [Padrão]" if is_def else ""
            self.list_widget.addItem(f"{name}{tag} — {path}{suffix}")
        self.status_lbl.setText(
            f"{len(self._items)} biblioteca(s) cadastrada(s). Padrão: {self._default_path or 'nenhuma'}"
        )

    def _add(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, f"Selecionar pasta — {self.title()}")
        if not folder:
            return
        name, ok = QInputDialog.getText(
            self, "Nome da biblioteca", "Nome amigável:", text=Path(folder).name
        )
        if not ok or not name.strip():
            return
        if any(it["path"].lower() == folder.lower() for it in self._items):
            return
        self._items.append({"name": name.strip(), "path": folder})
        if not self._default_path:
            self._default_path = folder
        self._save()
        self._refresh()

    def _remove(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items):
            removed = self._items.pop(row)
            if removed["path"].lower() == self._default_path.lower():
                self._default_path = self._items[0]["path"] if self._items else ""
            self._save()
            self._refresh()

    def _set_default(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._items):
            self._default_path = self._items[row]["path"]
            self._save()
            self._refresh()

    def _open(self) -> None:
        row = self.list_widget.currentRow()
        target = self._items[row]["path"] if 0 <= row < len(self._items) else self._default_path
        if target:
            open_folder(target)


class LibrariesTab(QWidget):
    """Gerencia bibliotecas locais de Quadrinhos (YAC), Filmes e Séries."""

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self._build_ui()
        self.load_settings()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel("Bibliotecas")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Configure suas bibliotecas de Quadrinhos (YAC Library), Filmes, Séries e Desenhos Animados. "
            "Todas são consultadas automaticamente na Sugestão Telegram."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.yac_group = LibraryListGroup(
            title="Bibliotecas de Quadrinhos (YAC Library)",
            db=self.db,
            list_key="yac_libraries",
            default_key="yac_library_path",
            marker_relpath=".yacreaderlibrary/library.ydb",
            marker_label="library.ydb",
        )
        self.movie_group = LibraryListGroup(
            title="Bibliotecas de Filmes",
            db=self.db,
            list_key="movie_libraries",
            default_key="movie_library_path",
        )
        self.series_group = LibraryListGroup(
            title="Bibliotecas de Séries",
            db=self.db,
            list_key="series_libraries",
            default_key="series_library_path",
        )
        self.cartoon_group = LibraryListGroup(
            title="Bibliotecas de Desenhos Animados",
            db=self.db,
            list_key="cartoon_libraries",
            default_key="cartoon_library_path",
        )

        layout.addWidget(self.yac_group)
        layout.addWidget(self.movie_group)
        layout.addWidget(self.series_group)
        layout.addWidget(self.cartoon_group)
        layout.addStretch()

    def load_settings(self) -> None:
        self.yac_group.load()
        self.movie_group.load()
        self.series_group.load()
        self.cartoon_group.load()


__all__ = ["LibrariesTab", "LibraryListGroup"]
