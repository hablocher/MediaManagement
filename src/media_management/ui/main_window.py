"""Janela principal unificada (PyQt6) do MediaManagement."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import QApplication, QMainWindow, QTabWidget

from media_management.config import (
    create_finder_config_manager,
    create_telegram_config_repo,
)
from media_management.database import UnifiedDatabase
from media_management.paths import get_default_config_ini_path, get_default_db_path
from media_management.ui.finder_tabs import FinderLibraryTab, FinderPickerTab
from media_management.ui.telegram_tabs.main_window import MainWindow as TelegramMainWindow
from media_management.ui.telegram_tabs.styles import APP_STYLESHEET


class MediaManagementWindow(QMainWindow):
    """Shell principal reunindo Telegram/Calibre e Media Finder em abas PyQt6."""

    def __init__(
        self,
        db_path: Optional[Path | str] = None,
        config_ini_path: Optional[Path | str] = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("MediaManagement — Telegram & Media Finder")
        self.resize(1320, 820)

        resolved_db = Path(db_path) if db_path else get_default_db_path()
        resolved_ini = Path(config_ini_path) if config_ini_path else get_default_config_ini_path()

        self.unified_db = UnifiedDatabase(resolved_db)
        self.finder_config = create_finder_config_manager(self.unified_db)
        self.telegram_config_repo = create_telegram_config_repo(
            config_ini_path=resolved_ini,
            db_path=resolved_db,
        )

        self.root_tabs = QTabWidget()
        self.setCentralWidget(self.root_tabs)

        # Módulo Telegram → Calibre Downloader (janela completa embarcada como aba)
        self.telegram_window = TelegramMainWindow(self.telegram_config_repo)
        self.root_tabs.addTab(self.telegram_window, "Telegram & Calibre")

        # Módulo Media Finder (PyQt6 nativo)
        self.picker_tab = FinderPickerTab(self.unified_db, self.finder_config, parent=self)
        self.library_tab = FinderLibraryTab(self.unified_db, parent=self)
        self.root_tabs.addTab(self.picker_tab, "Media Finder")
        self.root_tabs.addTab(self.library_tab, "Biblioteca")

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.unified_db.close()
        super().closeEvent(event)


def main() -> int:
    """Ponto de entrada da interface gráfica PyQt6."""
    app = QApplication(sys.argv)
    app.setApplicationName("MediaManagement")
    app.setStyleSheet(APP_STYLESHEET)
    window = MediaManagementWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
