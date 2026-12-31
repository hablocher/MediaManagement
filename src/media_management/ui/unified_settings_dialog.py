"""Diálogo único de Configurações Unificadas do MediaManagement."""

from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from media_management.backup import export_settings_backup, import_settings_backup
from media_management.database import UnifiedDatabase


class UnifiedSettingsDialog(QDialog):
    """Centraliza o acesso às configurações gerais, Telegram/Calibre e Media Finder."""

    def __init__(
        self,
        db: UnifiedDatabase,
        on_toggle_theme: Callable[[], None],
        on_open_telegram_settings: Callable[[], None],
        on_open_finder_settings: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configurações Unificadas — MediaManagement")
        self.resize(520, 320)
        self._db = db
        self._on_toggle_theme = on_toggle_theme
        self._on_open_telegram_settings = on_open_telegram_settings
        self._on_open_finder_settings = on_open_finder_settings
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        tabs = QTabWidget()

        # Geral & Tema
        general = QWidget()
        g_layout = QVBoxLayout(general)
        g_layout.addWidget(QLabel("<b>Preferências Gerais</b>"))
        g_layout.addWidget(QLabel(f"Banco SQLite unificado (WAL): {self._db.db_path}"))
        btn_theme = QPushButton("Alternar tema (Escuro / Claro)")
        btn_theme.clicked.connect(self._on_toggle_theme)
        g_layout.addWidget(btn_theme, alignment=Qt.AlignmentFlag.AlignLeft)

        backup_row = QHBoxLayout()
        btn_export = QPushButton("Exportar backup (JSON, sem segredos)...")
        btn_export.clicked.connect(self._export_backup)
        btn_import = QPushButton("Importar backup (JSON)...")
        btn_import.clicked.connect(self._import_backup)
        backup_row.addWidget(btn_export)
        backup_row.addWidget(btn_import)
        backup_row.addStretch()
        g_layout.addLayout(backup_row)
        g_layout.addStretch()
        tabs.addTab(general, "Geral & Tema")

        # Telegram & Calibre
        tg = QWidget()
        tg_layout = QVBoxLayout(tg)
        tg_layout.addWidget(QLabel("<b>Telegram & Calibre</b>"))
        tg_layout.addWidget(
            QLabel(
                "Configure credenciais, intervalos com jitter, auto-verificação e "
                "caminhos do Calibre na aba de Configurações do Telegram."
            )
        )
        btn_tg = QPushButton("Abrir Configurações do Telegram")
        btn_tg.clicked.connect(self._open_tg)
        tg_layout.addWidget(btn_tg, alignment=Qt.AlignmentFlag.AlignLeft)
        tg_layout.addStretch()
        tabs.addTab(tg, "Telegram & Calibre")

        # Media Finder
        finder = QWidget()
        f_layout = QVBoxLayout(finder)
        f_layout.addWidget(QLabel("<b>Media Finder</b>"))
        f_layout.addWidget(
            QLabel(
                "Configure prefixos, palavras-chave (AND/OR), extensões/pastas ignoradas, "
                "cache, ZIP/RAR, seleção sequencial e hidratação de nuvem."
            )
        )
        btn_finder = QPushButton("Abrir Opções Avançadas do Media Finder")
        btn_finder.clicked.connect(self._open_finder)
        f_layout.addWidget(btn_finder, alignment=Qt.AlignmentFlag.AlignLeft)
        f_layout.addStretch()
        tabs.addTab(finder, "Media Finder")

        layout.addWidget(tabs, stretch=1)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        layout.addLayout(btns)

    def _open_tg(self) -> None:
        self._on_open_telegram_settings()
        self.accept()

    def _open_finder(self) -> None:
        self._on_open_finder_settings()
        self.accept()

    def _export_backup(self) -> None:
        dest, _ = QFileDialog.getSaveFileName(
            self, "Exportar backup de configurações", "mediamanagement-backup.json", "JSON (*.json)"
        )
        if not dest:
            return
        try:
            counts = export_settings_backup(self._db, dest)
            QMessageBox.information(
                self,
                "Backup exportado",
                f"Backup salvo em:\n{dest}\n\n"
                f"Configurações: {counts['settings']} | "
                f"Presets: {counts['filter_presets']} | "
                f"Plugins: {counts['plugin_configs']}",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Erro ao exportar", str(exc))

    def _import_backup(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self, "Importar backup de configurações", "", "JSON (*.json)"
        )
        if not src:
            return
        try:
            counts = import_settings_backup(self._db, src)
            QMessageBox.information(
                self,
                "Backup importado",
                f"Configurações restauradas: {counts['settings']} | "
                f"Presets: {counts['filter_presets']} | "
                f"Plugins: {counts['plugin_configs']}\n\n"
                "Reinicie o aplicativo para recarregar todos os painéis.",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Erro ao importar", str(exc))


__all__ = ["UnifiedSettingsDialog"]
