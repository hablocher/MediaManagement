"""Janela principal unificada (PyQt6) do MediaManagement com barra lateral."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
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
from media_management.logging_setup import configure_logging
from media_management.paths import get_default_config_ini_path, get_default_db_path
from media_management.plugins import PluginManager
from media_management.plugins.builtin import (
    CalibreImporterPlugin,
    ComicRenamerPlugin,
    IntegrityCheckerPlugin,
    SmartOrganizerPlugin,
)
from media_management.ui.calibre_tab import CalibreTab
from media_management.ui.cloud_tab import CloudTab
from media_management.ui.dashboard_tab import DashboardTab
from media_management.ui.finder_tabs import FinderPickerTab
from media_management.ui.libraries_tab import LibrariesTab
from media_management.ui.plugins_tab import PluginsTab
from media_management.ui.suggestion_tab import SuggestionTab
from media_management.ui.table_copy import install_table_copy_filter
from media_management.ui.telegram_tabs.main_window import MainWindow as TelegramMainWindow
from media_management.ui.theme import get_theme_stylesheet, is_dark_theme, list_themes
from media_management.ui.unified_settings_dialog import UnifiedSettingsDialog


class _PostDownloadWorker(QThread):
    """Indexa arquivos baixados e executa plugins pós-download sem travar a UI."""

    log_emitted = pyqtSignal(str, str)
    done = pyqtSignal(int, int, int)  # (downloaded, imported, indexed)

    def __init__(
        self,
        db_path: Path,
        candidates: list[tuple[Optional[int], str, str, int]],
        downloaded: int,
        imported: int,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._candidates = candidates
        self._downloaded = downloaded
        self._imported = imported

    def run(self) -> None:
        indexed = 0
        processed_paths: set[str] = set()
        try:
            with UnifiedDatabase(self._db_path) as db:
                pm = PluginManager(db)
                pm.register(IntegrityCheckerPlugin(), enabled_by_default=True, priority=5)
                pm.register(CalibreImporterPlugin(), enabled_by_default=True, priority=10)
                pm.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
                pm.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)

                def _emit_log(msg: str, level: str = "info") -> None:
                    self.log_emitted.emit(str(msg), str(level))

                for ch_id, ch_name, target_dir, limit in self._candidates:
                    if ch_id is None:
                        rows = db.finder._conn.execute(
                            "SELECT filename FROM imported_files ORDER BY processed_at DESC LIMIT ?",
                            (limit,),
                        ).fetchall()
                    else:
                        rows = db.finder._conn.execute(
                            """
                            SELECT filename FROM imported_files
                            WHERE channel_id = ?
                            ORDER BY processed_at DESC LIMIT ?
                            """,
                            (ch_id, limit),
                        ).fetchall()
                    for row in rows:
                        candidate = Path(target_dir) / str(row["filename"])
                        key = str(candidate).lower()
                        if candidate.exists() and key not in processed_paths:
                            processed_paths.add(key)
                            index_file_in_finder(db, candidate)
                            indexed += 1
                            pm.process_file(
                                candidate,
                                channel_id=ch_id,
                                channel_name=ch_name,
                                log=_emit_log,
                            )
        except Exception as exc:
            self.log_emitted.emit(f"Erro no pós-download: {type(exc).__name__}: {exc}", "warning")
        self.done.emit(self._downloaded, self._imported, indexed)


class MediaManagementWindow(QMainWindow):
    """Shell principal reunindo Telegram/Calibre, Media Finder e Biblioteca."""

    def __init__(
        self,
        db_path: Optional[Path | str] = None,
        config_ini_path: Optional[Path | str] = None,
    ) -> None:
        super().__init__()
        configure_logging()
        self.setWindowTitle("MediaManagement")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint)
        self.resize(1380, 860)
        self._is_dark_theme = True
        self._progress_connected_worker = None
        self._post_download_worker: Optional[_PostDownloadWorker] = None

        resolved_db = Path(db_path) if db_path else get_default_db_path()
        resolved_ini = Path(config_ini_path) if config_ini_path else get_default_config_ini_path()

        self.unified_db = UnifiedDatabase(resolved_db)
        saved_theme = str(self.unified_db.finder.get_setting("ui_theme", "") or "")
        if not saved_theme:
            saved_dark = bool(self.unified_db.finder.get_setting("ui_dark_theme", True))
            saved_theme = "dark" if saved_dark else "light"
        self._theme_id = saved_theme
        self._is_dark_theme = is_dark_theme(saved_theme)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(get_theme_stylesheet(self._theme_id))
            install_table_copy_filter(app)
        saved_w = int(self.unified_db.finder.get_setting("ui_window_width", 1380) or 1380)
        saved_h = int(self.unified_db.finder.get_setting("ui_window_height", 860) or 860)
        self.resize(max(960, saved_w), max(640, saved_h))
        self.finder_config = create_finder_config_manager(self.unified_db)
        self.telegram_config_repo = create_telegram_config_repo(
            config_ini_path=resolved_ini,
            db_path=resolved_db,
        )

        # Sistema de plugins pós-download (encadeados por prioridade)
        self.plugin_manager = PluginManager(self.unified_db)
        self.plugin_manager.register(IntegrityCheckerPlugin(), enabled_by_default=True, priority=5)
        self.plugin_manager.register(CalibreImporterPlugin(), enabled_by_default=True, priority=10)
        self.plugin_manager.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        self.plugin_manager.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)

        # Módulos principais (QMainWindow embutido precisa de WindowType.Widget)
        self.telegram_window = TelegramMainWindow(self.telegram_config_repo)
        self.telegram_window.setWindowFlags(Qt.WindowType.Widget)
        self.telegram_window.setAutoFillBackground(True)
        # Executáveis do Calibre são gerenciados exclusivamente na aba dedicada 'Calibre'
        if hasattr(self.telegram_window.settings_tab, "cal_group"):
            self.telegram_window.settings_tab.cal_group.setVisible(False)
        self.picker_tab = FinderPickerTab(self.unified_db, self.finder_config)
        self.picker_tab.set_dark_theme_flag(self._is_dark_theme)
        self.suggestion_tab = SuggestionTab(
            db=self.unified_db,
            get_telegram_config=lambda: self.telegram_window.config,
        )
        self.plugins_tab = PluginsTab(self.plugin_manager)
        self.libraries_tab = LibrariesTab(self.unified_db)
        self.cloud_tab = CloudTab()
        self.dashboard_tab = DashboardTab(self.unified_db)
        self.calibre_tab = CalibreTab(
            db=self.unified_db,
            telegram_config_repo=self.telegram_config_repo,
            on_pick_random_book=self._pick_calibre_from_tab,
            on_open_calibre_plugin=lambda: self._navigate_to(5),
        )
        for page in (
            self.picker_tab,
            self.suggestion_tab,
            self.libraries_tab,
            self.cloud_tab,
            self.dashboard_tab,
            self.plugins_tab,
            self.calibre_tab,
        ):
            page.setAutoFillBackground(True)

        # Shell: barra lateral + pilha de páginas (sem abas aninhadas)
        central = QWidget()
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.picker_tab)       # 0: Media Finder (inclui Busca Rápida unificada)
        self.stack.addWidget(self.suggestion_tab)   # 1: Sugestão Telegram
        self.stack.addWidget(self.telegram_window)  # 2: Telegram
        self.stack.addWidget(self.calibre_tab)      # 3: Calibre
        self.stack.addWidget(self.libraries_tab)    # 4: Bibliotecas (Quadrinhos/YAC, Filmes, Séries)
        self.stack.addWidget(self.plugins_tab)      # 5: Plugins
        self.stack.addWidget(self.dashboard_tab)    # 6: Dashboard
        self.stack.addWidget(self.cloud_tab)        # 7: Nuvem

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
        self.plugins_tab.search_in_telegram_requested.connect(self._on_search_in_telegram)
        self.picker_tab.status_changed.connect(self._on_finder_status_changed)
        self.suggestion_tab.download_requested.connect(
            self._on_suggestion_download_requested
        )
        self.suggestion_tab.download_batch_requested.connect(
            self._on_suggestion_batch_download_requested
        )

        # Atalho Esc para sair com confirmação quando houver download ativo
        self._esc_shortcut = QShortcut(QKeySequence("Esc"), self)
        self._esc_shortcut.activated.connect(self.request_exit)
        # Atalho F11 para alternar tela cheia caso necessário
        self._fs_shortcut = QShortcut(QKeySequence("F11"), self)
        self._fs_shortcut.activated.connect(self._toggle_fullscreen)

        saved_page = int(self.unified_db.finder.get_setting("ui_last_page", 0) or 0)
        if not (0 <= saved_page < self.stack.count()):
            saved_page = 0
        self.picker_tab.set_dark_theme_flag(self._is_dark_theme)
        self._navigate_to(saved_page)
        QTimer.singleShot(4000, self.suggestion_tab.maybe_auto_incremental)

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
            ("Sugestão Telegram", 1),
            ("Telegram", 2),
            ("Calibre", 3),
            ("Bibliotecas", 4),
            ("Plugins", 5),
            ("Dashboard", 6),
            ("Nuvem", 7),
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

        theme_lbl = QLabel("Tema:")
        theme_lbl.setObjectName("brandSubtitle")
        self.theme_combo = QComboBox()
        for tid, tlabel in list_themes():
            self.theme_combo.addItem(tlabel, tid)
        cur_idx = self.theme_combo.findData(self._theme_id)
        if cur_idx >= 0:
            self.theme_combo.setCurrentIndex(cur_idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        btn_settings_side = QPushButton("Configurações")
        btn_settings_side.clicked.connect(self._open_unified_settings)
        btn_exit_side = QPushButton("Sair (Esc)")
        btn_exit_side.setObjectName("dangerButton")
        btn_exit_side.clicked.connect(self.request_exit)
        layout.addWidget(theme_lbl)
        layout.addWidget(self.theme_combo)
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
            self.suggestion_tab._update_pool_stats()
        elif index == 3:
            self.calibre_tab.load_settings()
        elif index == 4:
            self.libraries_tab.load_settings()
        elif index == 5:
            self.plugins_tab.refresh_all()
        elif index == 6:
            self.dashboard_tab.refresh()
        self._refresh_sidebar_badges()
        self.stack.update()

    def _refresh_sidebar_badges(self) -> None:
        from media_management.finder.collection_health import get_collection_summary

        summary = get_collection_summary(self.unified_db)
        wl = summary.get("wishlist", 0)
        pr = summary.get("pending_review", 0)
        if len(self._nav_buttons) > 1:
            self._nav_buttons[1].setText(f"Sugestão Telegram ({wl})" if wl else "Sugestão Telegram")
        if len(self._nav_buttons) > 5:
            self._nav_buttons[5].setText(f"Plugins ({pr})" if pr else "Plugins")

    def _on_suggestion_batch_download_requested(self, items: list) -> None:
        if not items:
            return
        self._navigate_to(2)
        search_tab = self.telegram_window.search_tab
        if hasattr(self.telegram_window, "tabs"):
            self.telegram_window.tabs.setCurrentWidget(search_tab)
        dest_dir = str(
            search_tab.dest_dir_edit.text() if hasattr(search_tab, "dest_dir_edit") else ""
        ).strip()
        if not dest_dir:
            from PyQt6.QtWidgets import QFileDialog

            chosen = QFileDialog.getExistingDirectory(
                self, "Selecionar pasta de destino", dest_dir
            )
            if not chosen:
                return
            dest_dir = chosen
            if hasattr(search_tab, "set_dest_dir"):
                search_tab.set_dest_dir(dest_dir)
            if hasattr(search_tab, "dest_dir_changed"):
                search_tab.dest_dir_changed.emit(dest_dir)
        default_cal = str(self.unified_db.finder.get_setting("calibre_library_path", "") or "").strip()
        if default_cal:
            self.telegram_window.config.calibre_library_path = default_cal
        self.telegram_window._start_search_download(items, dest_dir)

    def _pick_calibre_from_tab(self) -> None:
        self._navigate_to(0)
        self.picker_tab._on_pick_calibre_book()

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showMaximized()
        else:
            self.showFullScreen()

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
        self.global_progress_bar = QProgressBar(self)
        self.global_progress_bar.setMaximumWidth(220)
        self.global_progress_bar.setMaximumHeight(14)
        self.global_progress_bar.setVisible(False)
        self.finder_status_label = QLabel("Finder: pronto")
        status.addWidget(self.tg_status_label, stretch=1)
        status.addWidget(self.global_progress_bar)
        status.addWidget(self.finder_status_label, stretch=1)

    def _on_global_progress(self, current: int, total: int, text: str) -> None:
        self.global_progress_bar.setVisible(True)
        if total > 0:
            self.global_progress_bar.setRange(0, total)
            self.global_progress_bar.setValue(min(current, total))
        else:
            self.global_progress_bar.setRange(0, 0)
        if text:
            self.tg_status_label.setText(f"Telegram: {text}")
            self.suggestion_tab.status_lbl.setText(text)

    def _on_global_worker_finished(self) -> None:
        self.global_progress_bar.setVisible(False)
        self.global_progress_bar.setRange(0, 100)
        self.global_progress_bar.setValue(0)
        self._progress_connected_worker = None

    def _on_theme_changed(self) -> None:
        theme_id = str(self.theme_combo.currentData() or "dark")
        self.apply_theme(theme_id)

    def apply_theme(self, theme_id: str) -> None:
        """Aplica e persiste o tema escolhido para todo o aplicativo."""
        app = QApplication.instance()
        if app is None:
            return
        self._theme_id = theme_id
        self._is_dark_theme = is_dark_theme(theme_id)
        self.unified_db.finder.set_setting("ui_theme", theme_id)
        self.unified_db.finder.set_setting("ui_dark_theme", self._is_dark_theme)
        app.setStyleSheet(get_theme_stylesheet(theme_id))
        self.picker_tab.set_dark_theme_flag(self._is_dark_theme)

    def toggle_theme(self) -> None:
        """Alterna ciclicamente entre os temas disponíveis."""
        ids = [tid for tid, _ in list_themes()]
        nxt = ids[(ids.index(self._theme_id) + 1) % len(ids)] if self._theme_id in ids else "dark"
        idx = self.theme_combo.findData(nxt)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        else:
            self.apply_theme(nxt)

    def _on_suggestion_download_requested(self, item) -> None:
        """Segue o mesmo fluxo de 'Buscar em Canais' para baixar o item do pool."""
        self._navigate_to(2)
        search_tab = self.telegram_window.search_tab
        if hasattr(self.telegram_window, "tabs"):
            self.telegram_window.tabs.setCurrentWidget(search_tab)
        dest_dir = str(
            search_tab.dest_dir_edit.text() if hasattr(search_tab, "dest_dir_edit") else ""
        ).strip()
        if not dest_dir:
            from PyQt6.QtWidgets import QFileDialog

            chosen = QFileDialog.getExistingDirectory(
                self, "Selecionar pasta de destino", dest_dir
            )
            if not chosen:
                self.tg_status_label.setText(
                    "Telegram: download cancelado (defina a pasta de destino)."
                )
                return
            dest_dir = chosen
            if hasattr(search_tab, "set_dest_dir"):
                search_tab.set_dest_dir(dest_dir)
            if hasattr(search_tab, "dest_dir_changed"):
                search_tab.dest_dir_changed.emit(dest_dir)
        # Garante que a biblioteca Calibre padrão esteja sincronizada para importação de livros do pool
        default_cal = str(self.unified_db.finder.get_setting("calibre_library_path", "") or "").strip()
        if default_cal:
            self.telegram_window.config.calibre_library_path = default_cal

        self.tg_status_label.setText(f"Telegram: iniciando download de '{item.filename}'...")
        self.suggestion_tab.status_lbl.setText(f"Iniciando download de '{item.filename}'...")
        self.telegram_window._start_search_download([item], dest_dir)
        active = getattr(self.telegram_window, "_active_worker", None)
        if (
            active is not None
            and active is not self._progress_connected_worker
            and hasattr(active, "progress_updated")
        ):
            self._progress_connected_worker = active
            self.global_progress_bar.setRange(0, 0)
            self.global_progress_bar.setVisible(True)
            active.progress_updated.connect(self._on_global_progress)
            if hasattr(active, "finished"):
                active.finished.connect(self._on_global_worker_finished)

    def _on_telegram_download_completed(self, summary) -> None:
        """Indexa novos arquivos e executa plugins em background (sem travar a UI)."""
        downloaded = int(getattr(summary, "downloaded", 0) or 0)
        imported = int(getattr(summary, "imported", 0) or 0)
        if downloaded <= 0:
            self.tg_status_label.setText(
                f"Telegram: concluído ({downloaded} baixado(s), {imported} Calibre)"
            )
            return

        search_dir = ""
        if hasattr(self.telegram_window.search_tab, "dest_dir_edit"):
            search_dir = str(self.telegram_window.search_tab.dest_dir_edit.text() or "").strip()

        state_repo = self.telegram_window._make_state_repo()
        limit = min(max(downloaded, 1), 20)
        candidates: list[tuple[Optional[int], str, str, int]] = []
        if search_dir:
            candidates.append((None, "Busca Global", search_dir, limit))
        for ch in state_repo.list_channels():
            ch_dir = str(getattr(ch, "download_path", "") or "").strip()
            if ch_dir:
                candidates.append((ch.channel_id, ch.name or "", ch_dir, limit))

        self.tg_status_label.setText(
            f"Telegram: executando pós-download ({downloaded} arquivo(s))..."
        )
        worker = _PostDownloadWorker(
            db_path=Path(self.unified_db.db_path),
            candidates=candidates,
            downloaded=downloaded,
            imported=imported,
            parent=self,
        )
        worker.log_emitted.connect(self.picker_tab._append_log)
        worker.done.connect(self._on_post_download_done)
        worker.finished.connect(worker.deleteLater)
        self._post_download_worker = worker
        worker.start()

    def _on_post_download_done(self, downloaded: int, imported: int, indexed: int) -> None:
        self._post_download_worker = None
        self.picker_tab.search_panel.refresh()
        self.plugins_tab.refresh_all()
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
    app.setStyleSheet(get_theme_stylesheet("dark"))
    window = MediaManagementWindow()
    window.showFullScreen()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
