"""Janela principal unificada (PyQt6) do MediaManagement com barra lateral."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from media_management.config import (
    create_finder_config_manager,
    create_telegram_config_repo,
)
from media_management.database import UnifiedDatabase
from media_management.integrations.pipeline import index_file_in_finder
from media_management.paths import get_default_config_ini_path, get_default_db_path
from media_management.plugins import PluginManager
from media_management.plugins.builtin import CalibreImporterPlugin, SmartOrganizerPlugin
from media_management.ui.calibre_tab import CalibreTab
from media_management.ui.finder_tabs import FinderLibraryTab, FinderPickerTab
from media_management.ui.plugins_tab import PluginsTab
from media_management.ui.telegram_tabs.main_window import MainWindow as TelegramMainWindow
from media_management.ui.theme import get_stylesheet
from media_management.ui.unified_settings_dialog import UnifiedSettingsDialog


class MediaManagementWindow(QMainWindow):
    """Shell principal reunindo Telegram/Calibre, Media Finder e Biblioteca."""

    def __init__(
        self,
        db_path: Optional[Path | str] = None,
        config_ini_path: Optional[Path | str] = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("MediaManagement")
        self.resize(1380, 860)
        self._is_dark_theme = True

        resolved_db = Path(db_path) if db_path else get_default_db_path()
        resolved_ini = Path(config_ini_path) if config_ini_path else get_default_config_ini_path()

        self.unified_db = UnifiedDatabase(resolved_db)
        saved_dark = self.unified_db.finder.get_setting("ui_dark_theme", True)
        self._is_dark_theme = bool(saved_dark)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(get_stylesheet(dark=self._is_dark_theme))
        saved_w = int(self.unified_db.finder.get_setting("ui_window_width", 1380) or 1380)
        saved_h = int(self.unified_db.finder.get_setting("ui_window_height", 860) or 860)
        self.resize(max(960, saved_w), max(640, saved_h))
        self.finder_config = create_finder_config_manager(self.unified_db)
        self.telegram_config_repo = create_telegram_config_repo(
            config_ini_path=resolved_ini,
            db_path=resolved_db,
        )

        # Sistema de plugins pós-download
        self.plugin_manager = PluginManager(self.unified_db)
        self.plugin_manager.register(CalibreImporterPlugin(), enabled_by_default=True, priority=10)
        self.plugin_manager.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)

        # Módulos principais (QMainWindow embutido precisa de WindowType.Widget)
        self.telegram_window = TelegramMainWindow(self.telegram_config_repo)
        self.telegram_window.setWindowFlags(Qt.WindowType.Widget)
        self.telegram_window.setAutoFillBackground(True)
        # Executáveis do Calibre são gerenciados exclusivamente na aba dedicada 'Calibre'
        if hasattr(self.telegram_window.settings_tab, "cal_group"):
            self.telegram_window.settings_tab.cal_group.setVisible(False)
        self.picker_tab = FinderPickerTab(self.unified_db, self.finder_config, parent=self.stack if hasattr(self, "stack") else None)
        self.library_tab = FinderLibraryTab(self.unified_db)
        self.plugins_tab = PluginsTab(self.plugin_manager)
        self.calibre_tab = CalibreTab(
            db=self.unified_db,
            telegram_config_repo=self.telegram_config_repo,
            on_pick_random_book=self._pick_calibre_from_tab,
            on_open_calibre_plugin=lambda: self._navigate_to(4),
        )
        for page in (self.picker_tab, self.library_tab, self.plugins_tab, self.calibre_tab):
            page.setAutoFillBackground(True)

        # Shell: barra lateral + pilha de páginas (sem abas aninhadas)
        central = QWidget()
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.picker_tab)       # 0: Media Finder
        self.stack.addWidget(self.library_tab)      # 1: Biblioteca
        self.stack.addWidget(self.telegram_window)  # 2: Telegram
        self.stack.addWidget(self.calibre_tab)      # 3: Calibre
        self.stack.addWidget(self.plugins_tab)      # 4: Plugins

        self.sidebar = self._build_sidebar()
        root_layout.addWidget(self.sidebar)
        root_layout.addWidget(self.stack, stretch=1)
        self.setCentralWidget(central)

        # Barra de status global unificada
        self._build_status_bar()

        # Integrações bidirecionais
        self.calibre_tab.libraries_changed.connect(
            self.telegram_window.channels_tab.set_calibre_libraries
        )
        self.telegram_window.channels_tab.set_calibre_libraries(
            self.calibre_tab.get_libraries()
        )
        self.telegram_window.download_completed.connect(self._on_telegram_download_completed)
        self.picker_tab.search_in_telegram_requested.connect(self._on_search_in_telegram)
        self.picker_tab.status_changed.connect(self._on_finder_status_changed)
        self.library_tab.open_in_finder_requested.connect(self._on_open_in_finder)

        # Atalho Esc para sair com confirmação quando houver download ativo
        self._esc_shortcut = QShortcut(QKeySequence("Esc"), self)
        self._esc_shortcut.activated.connect(self.request_exit)

        saved_page = int(self.unified_db.finder.get_setting("ui_last_page", 0) or 0)
        if not (0 <= saved_page < self.stack.count()):
            saved_page = 0
        self.picker_tab.set_dark_theme_flag(self._is_dark_theme)
        self._navigate_to(saved_page)

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(210)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(12, 18, 12, 14)
        layout.setSpacing(6)

        brand = QLabel("MediaManagement")
        brand.setObjectName("brandTitle")
        subtitle = QLabel("Coleção & Descoberta")
        subtitle.setObjectName("brandSubtitle")
        layout.addWidget(brand)
        layout.addWidget(subtitle)
        layout.addSpacing(18)

        self._nav_buttons: List[QPushButton] = []
        nav_items = [
            ("Media Finder", 0),
            ("Biblioteca", 1),
            ("Telegram", 2),
            ("Calibre", 3),
            ("Plugins", 4),
        ]
        for label, index in nav_items:
            btn = QPushButton(label)
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, idx=index: self._navigate_to(idx))
            layout.addWidget(btn)
            self._nav_buttons.append(btn)

        layout.addStretch()

        self.btn_theme_side = QPushButton("Alternar Tema")
        self.btn_theme_side.clicked.connect(self.toggle_theme)
        btn_settings_side = QPushButton("Configurações")
        btn_settings_side.clicked.connect(self._open_unified_settings)
        btn_exit_side = QPushButton("Sair (Esc)")
        btn_exit_side.setObjectName("dangerButton")
        btn_exit_side.clicked.connect(self.request_exit)
        layout.addWidget(self.btn_theme_side)
        layout.addWidget(btn_settings_side)
        layout.addWidget(btn_exit_side)
        return sidebar

    def _navigate_to(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self._nav_buttons):
            btn.setChecked(i == index)
        for i in range(self.stack.count()):
            w = self.stack.widget(i)
            if w is not None:
                w.setVisible(i == index)
        if index == 1:
            self.library_tab.refresh_all()
        elif index == 3:
            self.calibre_tab.load_settings()
        elif index == 4:
            self.plugins_tab.refresh_all()
        self.stack.update()

    def _pick_calibre_from_tab(self) -> None:
        self._navigate_to(0)
        self.picker_tab._on_pick_calibre_book()

    def request_exit(self) -> None:
        """Encerra a aplicação com segurança (confirma se houver download ativo)."""
        active = getattr(self.telegram_window, "_active_worker", None)
        if active is not None:
            reply = QMessageBox.question(
                self,
                "Confirmar saída",
                "Há uma operação do Telegram em andamento.\nDeseja realmente sair?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.telegram_window._force_quit = True
        self.close()

    def _build_status_bar(self) -> None:
        status = QStatusBar(self)
        self.setStatusBar(status)

        self.tg_status_label = QLabel("Telegram: pronto")
        self.finder_status_label = QLabel("Finder: pronto")
        status.addWidget(self.tg_status_label, stretch=1)
        status.addWidget(self.finder_status_label, stretch=1)

    def toggle_theme(self) -> None:
        """Alterna o tema global (escuro / claro) para todo o aplicativo."""
        app = QApplication.instance()
        if app is None:
            return
        self._is_dark_theme = not self._is_dark_theme
        self.unified_db.finder.set_setting("ui_dark_theme", self._is_dark_theme)
        app.setStyleSheet(get_stylesheet(dark=self._is_dark_theme))
        self.picker_tab.set_dark_theme_flag(self._is_dark_theme)

    def _on_telegram_download_completed(self, summary) -> None:
        """Indexa novos arquivos no FTS5 e atualiza a Biblioteca sem alterar as pastas do Finder."""
        indexed = 0
        try:
            state_repo = self.telegram_window._make_state_repo()
            for ch in state_repo.list_channels():
                ch_dir = str(getattr(ch, "download_path", "") or "").strip()
                if ch_dir:
                    rows = self.unified_db.finder._conn.execute(
                        """
                        SELECT filename FROM imported_files
                        WHERE channel_id = ?
                        ORDER BY processed_at DESC LIMIT 20
                        """,
                        (ch.channel_id,),
                    ).fetchall()
                    for row in rows:
                        candidate = Path(ch_dir) / str(row["filename"])
                        if candidate.exists():
                            index_file_in_finder(self.unified_db, candidate)
                            indexed += 1
                            self.plugin_manager.process_file(
                                candidate,
                                channel_id=ch.channel_id,
                                channel_name=ch.name or "",
                                log=self.picker_tab._append_log,
                            )
        except Exception:
            pass

        self.library_tab.refresh_all()
        self.plugins_tab.refresh_all()
        downloaded = int(getattr(summary, "downloaded", 0) or 0)
        imported = int(getattr(summary, "imported", 0) or 0)
        self.tg_status_label.setText(
            f"Telegram: concluído ({downloaded} baixado(s), {imported} Calibre, "
            f"{indexed} indexado(s) na Biblioteca)"
        )

    def _on_search_in_telegram(self, query: str) -> None:
        self._navigate_to(2)
        self.telegram_window.prefill_global_search(query)
        self.tg_status_label.setText(f"Telegram: busca preenchida — '{query}'")

    def _on_open_in_finder(self, file_path: str) -> None:
        self._navigate_to(0)
        self.picker_tab.open_file_from_telegram(file_path)

    def _on_finder_status_changed(self, message: str, _level: str) -> None:
        self.finder_status_label.setText(f"Finder: {message}")

    def _open_unified_settings(self) -> None:
        def open_tg_settings() -> None:
            self._navigate_to(2)
            self.telegram_window.tabs.setCurrentWidget(self.telegram_window.settings_tab)

        def open_finder_settings() -> None:
            self._navigate_to(0)
            self.picker_tab._open_advanced_settings()

        dlg = UnifiedSettingsDialog(
            db=self.unified_db,
            on_toggle_theme=self.toggle_theme,
            on_open_telegram_settings=open_tg_settings,
            on_open_finder_settings=open_finder_settings,
            parent=self,
        )
        dlg.exec()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        try:
            self.unified_db.finder.set_many_settings(
                {
                    "ui_dark_theme": self._is_dark_theme,
                    "ui_last_page": self.stack.currentIndex(),
                    "ui_window_width": self.width(),
                    "ui_window_height": self.height(),
                }
            )
        except Exception:
            pass
        self.unified_db.close()
        super().closeEvent(event)


def main() -> int:
    """Ponto de entrada da interface gráfica PyQt6."""
    app = QApplication(sys.argv)
    app.setApplicationName("MediaManagement")
    app.setStyleSheet(get_stylesheet(dark=True))
    window = MediaManagementWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
