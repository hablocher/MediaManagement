"""Aba dedicada do Calibre (configurações de biblioteca, CLI e sorteio de livros)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PyQt6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.file_picker import open_folder
from media_management.telegram.config import ConfigRepository as TelegramConfigRepository


class CalibreTab(QWidget):
    """Gerencia configurações e ações do Calibre separadas do módulo Telegram."""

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
        self._build_ui()
        self.load_settings()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel("Calibre")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Configurações da biblioteca local e executáveis CLI (calibredb / ebook-meta).")
        subtitle.setObjectName("pageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Biblioteca local
        lib_group = QGroupBox("Biblioteca Local")
        lib_layout = QVBoxLayout(lib_group)
        lib_row = QHBoxLayout()
        lib_row.addWidget(QLabel("Pasta da biblioteca (metadata.db):"))
        self.library_edit = QLineEdit()
        self.library_edit.setPlaceholderText("ex.: D:\\Calibre\\Biblioteca")
        btn_browse_lib = QPushButton("Procurar...")
        btn_browse_lib.clicked.connect(self._browse_library)
        lib_row.addWidget(self.library_edit, stretch=1)
        lib_row.addWidget(btn_browse_lib)
        lib_layout.addLayout(lib_row)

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
        db_row.addWidget(self.calibredb_edit, stretch=1)
        cli_layout.addLayout(db_row)

        meta_row = QHBoxLayout()
        meta_row.addWidget(QLabel("ebook-meta:"))
        self.ebook_meta_edit = QLineEdit()
        self.ebook_meta_edit.setPlaceholderText("ebook-meta")
        meta_row.addWidget(self.ebook_meta_edit, stretch=1)
        cli_layout.addLayout(meta_row)
        layout.addWidget(cli_group)

        # Ações
        actions = QHBoxLayout()
        btn_save = QPushButton("Salvar Configurações")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self.save_settings)
        btn_pick = QPushButton("Sortear Livro Aleatório")
        btn_pick.clicked.connect(self._on_pick_random_book)
        btn_open_dir = QPushButton("Abrir pasta da biblioteca")
        btn_open_dir.clicked.connect(self._open_library_folder)
        actions.addWidget(btn_save)
        actions.addWidget(btn_pick)
        actions.addWidget(btn_open_dir)
        if self._on_open_calibre_plugin is not None:
            btn_plugin = QPushButton("Configurar Plugin Importador")
            btn_plugin.clicked.connect(self._on_open_calibre_plugin)
            actions.addWidget(btn_plugin)
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()

    def _browse_library(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Selecionar biblioteca do Calibre")
        if selected:
            self.library_edit.setText(selected)
            self._update_lib_status()

    def _update_lib_status(self) -> None:
        raw = self.library_edit.text().strip()
        if not raw:
            self.lib_status_lbl.setText("Nenhuma biblioteca definida.")
            return
        meta_db = Path(raw) / "metadata.db"
        if meta_db.exists():
            self.lib_status_lbl.setText(f"metadata.db encontrado em: {meta_db}")
        else:
            self.lib_status_lbl.setText(f"Aviso: metadata.db não encontrado em: {raw}")

    def _open_library_folder(self) -> None:
        raw = self.library_edit.text().strip()
        if raw and Path(raw).exists():
            open_folder(str(Path(raw) / "metadata.db"))

    def load_settings(self) -> None:
        lib_path = str(self.db.finder.get_setting("calibre_library_path", "") or "")
        self.library_edit.setText(lib_path)
        try:
            cfg = self.telegram_config_repo.load()
            self.calibredb_edit.setText(str(getattr(cfg, "calibredb_path", "calibredb") or "calibredb"))
            self.ebook_meta_edit.setText(str(getattr(cfg, "ebook_meta_path", "ebook-meta") or "ebook-meta"))
        except Exception:
            self.calibredb_edit.setText("calibredb")
            self.ebook_meta_edit.setText("ebook-meta")
        self._update_lib_status()

    def save_settings(self) -> None:
        lib_path = self.library_edit.text().strip()
        self.db.finder.set_setting("calibre_library_path", lib_path)
        try:
            cfg = self.telegram_config_repo.load()
            cfg.calibredb_path = self.calibredb_edit.text().strip() or "calibredb"
            cfg.ebook_meta_path = self.ebook_meta_edit.text().strip() or "ebook-meta"
            self.telegram_config_repo.save(cfg)
        except Exception as exc:
            QMessageBox.warning(self, "Calibre", f"Erro ao salvar executáveis: {exc}")
            return
        self._update_lib_status()
        QMessageBox.information(self, "Calibre", "Configurações do Calibre salvas com sucesso.")


__all__ = ["CalibreTab"]
