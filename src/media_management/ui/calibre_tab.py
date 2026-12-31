"""Aba dedicada do Calibre (múltiplas bibliotecas, executáveis CLI e sorteio de livros)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.file_picker import open_folder
from media_management.telegram.config import ConfigRepository as TelegramConfigRepository


class CalibreTab(QWidget):
    """Gerencia múltiplas bibliotecas Calibre, executáveis CLI e ações rápidas."""

    libraries_changed = pyqtSignal(list)  # list[dict[str, str]]

    def __init__(
        self,
        db: UnifiedDatabase,
        telegram_config_repo: TelegramConfigRepository,
        on_pick_random_book: Callable[[], None],
        on_open_calibre_plugin: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.telegram_config_repo = telegram_config_repo
        self._on_pick_random_book = on_pick_random_book
        self._on_open_calibre_plugin = on_open_calibre_plugin
        self._libraries: List[Dict[str, str]] = []
        self._default_path: str = ""
        self._build_ui()
        self.load_settings()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel("Calibre")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Configure suas bibliotecas Calibre (disponíveis para seleção nos canais do Telegram) "
            "e os executáveis CLI."
        )
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Lista de bibliotecas locais
        lib_group = QGroupBox("Bibliotecas Calibre")
        lib_layout = QVBoxLayout(lib_group)
        self.libraries_list = QListWidget()
        self.libraries_list.setMinimumHeight(130)
        lib_layout.addWidget(self.libraries_list)

        lib_btns = QHBoxLayout()
        btn_add = QPushButton("+ Adicionar")
        btn_add.clicked.connect(self._add_library)
        btn_remove = QPushButton("- Remover")
        btn_remove.clicked.connect(self._remove_library)
        btn_default = QPushButton("Definir como padrão")
        btn_default.clicked.connect(self._set_default_library)
        btn_open_dir = QPushButton("Abrir pasta")
        btn_open_dir.clicked.connect(self._open_library_folder)
        lib_btns.addWidget(btn_add)
        lib_btns.addWidget(btn_remove)
        lib_btns.addWidget(btn_default)
        lib_btns.addWidget(btn_open_dir)
        lib_btns.addStretch()
        lib_layout.addLayout(lib_btns)

        self.lib_status_lbl = QLabel("")
        self.lib_status_lbl.setObjectName("pageSubtitle")
        lib_layout.addWidget(self.lib_status_lbl)
        layout.addWidget(lib_group)

        # Executáveis CLI
        cli_group = QGroupBox("Executáveis do Calibre (CLI)")
        cli_layout = QVBoxLayout(cli_group)

        db_row = QHBoxLayout()
        db_row.addWidget(QLabel("calibredb:"))
        self.calibredb_edit = QLineEdit()
        self.calibredb_edit.setPlaceholderText("calibredb")
        btn_calibredb = QPushButton("Procurar...")
        btn_calibredb.clicked.connect(
            lambda: self._browse_file(self.calibredb_edit, "Selecionar executável calibredb")
        )
        db_row.addWidget(self.calibredb_edit, stretch=1)
        db_row.addWidget(btn_calibredb)
        cli_layout.addLayout(db_row)

        meta_row = QHBoxLayout()
        meta_row.addWidget(QLabel("ebook-meta:"))
        self.ebook_meta_edit = QLineEdit()
        self.ebook_meta_edit.setPlaceholderText("ebook-meta")
        btn_meta = QPushButton("Procurar...")
        btn_meta.clicked.connect(
            lambda: self._browse_file(self.ebook_meta_edit, "Selecionar executável ebook-meta")
        )
        meta_row.addWidget(self.ebook_meta_edit, stretch=1)
        meta_row.addWidget(btn_meta)
        cli_layout.addLayout(meta_row)
        layout.addWidget(cli_group)

        # Ações
        actions = QHBoxLayout()
        btn_save = QPushButton("Salvar Configurações")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self.save_settings)
        btn_pick = QPushButton("Sortear Livro Aleatório")
        btn_pick.clicked.connect(self._on_pick_random_book)
        actions.addWidget(btn_save)
        actions.addWidget(btn_pick)
        if self._on_open_calibre_plugin is not None:
            btn_plugin = QPushButton("Configurar Plugin Importador")
            btn_plugin.clicked.connect(self._on_open_calibre_plugin)
            actions.addWidget(btn_plugin)
        actions.addStretch()
        layout.addLayout(actions)

        layout.addStretch()

    def get_libraries(self) -> List[Dict[str, str]]:
        return list(self._libraries)

    def _browse_file(self, target: QLineEdit, title: str) -> None:
        selected, _ = QFileDialog.getOpenFileName(self, title)
        if selected:
            target.setText(selected)

    def _add_library(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar biblioteca do Calibre")
        if not folder:
            return
        norm = str(Path(folder))
        if any(lib["path"].lower() == norm.lower() for lib in self._libraries):
            QMessageBox.information(self, "Calibre", "Esta biblioteca já está na lista.")
            return
        suggested_name = Path(norm).name or "Biblioteca"
        name, ok = QInputDialog.getText(
            self, "Nome da Biblioteca", "Nome de exibição:", text=suggested_name
        )
        if not ok:
            return
        clean_name = name.strip() or suggested_name
        self._libraries.append({"name": clean_name, "path": norm})
        if not self._default_path:
            self._default_path = norm
        self._persist_libraries()
        self._render_libraries()

    def _remove_library(self) -> None:
        row = self.libraries_list.currentRow()
        if not (0 <= row < len(self._libraries)):
            return
        removed = self._libraries.pop(row)
        if removed["path"] == self._default_path:
            self._default_path = self._libraries[0]["path"] if self._libraries else ""
        self._persist_libraries()
        self._render_libraries()

    def _set_default_library(self) -> None:
        row = self.libraries_list.currentRow()
        if not (0 <= row < len(self._libraries)):
            return
        self._default_path = self._libraries[row]["path"]
        self._persist_libraries()
        self._render_libraries()

    def _open_library_folder(self) -> None:
        row = self.libraries_list.currentRow()
        if not (0 <= row < len(self._libraries)):
            return
        lib_path = self._libraries[row]["path"]
        if Path(lib_path).exists():
            open_folder(str(Path(lib_path) / "metadata.db"))

    def _render_libraries(self) -> None:
        self.libraries_list.clear()
        for lib in self._libraries:
            p = lib["path"]
            has_db = (Path(p) / "metadata.db").exists()
            badge = " [Padrão]" if p == self._default_path else ""
            status = "OK" if has_db else "metadata.db ausente"
            self.libraries_list.addItem(f"{lib['name']}{badge} — {p} ({status})")
        self.lib_status_lbl.setText(
            f"{len(self._libraries)} biblioteca(s) cadastrada(s)."
            + (f" Padrão para sorteio: {self._default_path}" if self._default_path else "")
        )

    def _persist_libraries(self) -> None:
        self.db.finder.set_setting("calibre_libraries", self._libraries)
        self.db.finder.set_setting("calibre_library_path", self._default_path)
        self.libraries_changed.emit(self.get_libraries())

    def load_settings(self) -> None:
        raw_libs: Any = self.db.finder.get_setting("calibre_libraries", [])
        self._default_path = str(self.db.finder.get_setting("calibre_library_path", "") or "")

        libs: List[Dict[str, str]] = []
        if isinstance(raw_libs, list):
            for item in raw_libs:
                if isinstance(item, dict) and item.get("path"):
                    libs.append(
                        {
                            "name": str(item.get("name") or Path(item["path"]).name),
                            "path": str(item["path"]),
                        }
                    )
        # Auto-migra biblioteca única antiga para a lista
        if not libs and self._default_path:
            libs.append({"name": Path(self._default_path).name, "path": self._default_path})
            self._libraries = libs
            self._persist_libraries()
        else:
            self._libraries = libs
            if not self._default_path and libs:
                self._default_path = libs[0]["path"]

        self._render_libraries()
        self.libraries_changed.emit(self.get_libraries())

        try:
            cfg = self.telegram_config_repo.load()
            self.calibredb_edit.setText(str(getattr(cfg, "calibredb_path", "calibredb") or "calibredb"))
            self.ebook_meta_edit.setText(str(getattr(cfg, "ebook_meta_path", "ebook-meta") or "ebook-meta"))
        except Exception:
            self.calibredb_edit.setText("calibredb")
            self.ebook_meta_edit.setText("ebook-meta")

    def save_settings(self) -> None:
        self._persist_libraries()
        try:
            cfg = self.telegram_config_repo.load()
            cfg.calibredb_path = self.calibredb_edit.text().strip() or "calibredb"
            cfg.ebook_meta_path = self.ebook_meta_edit.text().strip() or "ebook-meta"
            self.telegram_config_repo.save(cfg)
        except Exception as exc:
            QMessageBox.warning(self, "Calibre", f"Erro ao salvar executáveis: {exc}")
            return
        self._render_libraries()
        QMessageBox.information(self, "Calibre", "Configurações do Calibre salvas com sucesso.")


__all__ = ["CalibreTab"]
