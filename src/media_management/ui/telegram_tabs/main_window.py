"""Janela principal da interface gráfica."""

from __future__ import annotations

import datetime
from typing import List, Optional

from PyQt6.QtCore import QEvent, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from media_management.telegram.config import AppConfig, ChannelConfig, ConfigRepository
from media_management.telegram.state import StateRepository
from media_management.telegram.telegram_service import DownloadSummary, ScannedFileItem
from media_management.ui.telegram_tabs.channels_tab import ChannelsTab
from media_management.ui.telegram_tabs.download_tab import DownloadTab
from media_management.ui.telegram_tabs.history_tab import HistoryTab
from media_management.ui.telegram_tabs.scan_tab import ScanTab
from media_management.ui.telegram_tabs.search_tab import SearchTab
from media_management.ui.telegram_tabs.settings_tab import SettingsTab
from media_management.ui.telegram_tabs.workers import (
    DownloadByLinkWorker,
    DownloadSearchResultsWorker,
    GetLatestMessageIdWorker,
    GlobalSearchWorker,
    ImportSelectedWorker,
    ListChannelsWorker,
    MultiChannelIncrementalWorker,
    ScanDateRangeWorker,
    SyncPeriodWorker,
)


class MainWindow(QMainWindow):
    """Janela principal com abas (Download, Varredura, Configurações) e log persistente."""

    download_completed = pyqtSignal(object)  # DownloadSummary

    def __init__(self, config_repo: ConfigRepository) -> None:
        super().__init__()
        self.config_repo = config_repo
        self.config: AppConfig = config_repo.load()
        self._active_worker = None
        self._active_owner: Optional[str] = None  # "download" | "scan"
        self._force_quit = False
        self._tray_notified_once = False
        self._tray: Optional[QSystemTrayIcon] = None
        self._auto_check_action: Optional[QAction] = None

        self._auto_check_timer = QTimer(self)
        self._auto_check_timer.timeout.connect(self._on_auto_check_tick)

        self.setWindowTitle("Telegram → Calibre Downloader")
        self.resize(1100, 760)
        self.setMinimumSize(860, 600)

        self._build_ui()
        self._setup_tray()
        self._reload_channels()
        self._refresh_history()
        self._apply_auto_check_timer()
        self.append_log("Aplicação inicializada. Configurações carregadas com sucesso.")
        if self.config.check_on_startup:
            QTimer.singleShot(
                3000, lambda: self._trigger_background_check(from_timer=True)
            )

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 10)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # Parte superior: abas
        self.tabs = QTabWidget()
        self.download_tab = DownloadTab(self.config)
        self.scan_tab = ScanTab()
        saved_search_dir = (
            self._make_state_repo().db.get_state("global_search_dest_dir") or ""
        )
        self.search_tab = SearchTab(default_dest_dir=saved_search_dir)
        self.search_tab.set_search_history(
            self._make_state_repo().list_search_history(
                limit=self.config.search_history_limit
            )
        )
        self.history_tab = HistoryTab()
        self.channels_tab = ChannelsTab(self.config)
        self.settings_tab = SettingsTab(self.config)

        self.tabs.addTab(self.download_tab, "Download Incremental")
        self.tabs.addTab(self.scan_tab, "Varredura por Datas")
        self.tabs.addTab(self.search_tab, "Buscar em Canais")
        self.tabs.addTab(self.history_tab, "Histórico")
        self.tabs.addTab(self.channels_tab, "Canais")
        self.tabs.addTab(self.settings_tab, "Configurações")

        splitter.addWidget(self.tabs)

        # Parte inferior: log de execução persistente
        log_container = QWidget()
        log_layout = QVBoxLayout(log_container)
        log_layout.setContentsMargins(0, 6, 0, 0)
        log_layout.setSpacing(6)

        log_header = QHBoxLayout()
        log_title = QLabel("Log de Execução")
        log_title.setStyleSheet("font-weight: 700; color: #89b4fa;")
        log_header.addWidget(log_title)
        log_header.addStretch(1)

        copy_btn = QPushButton("Copiar Log")
        copy_btn.clicked.connect(self._copy_log)
        log_header.addWidget(copy_btn)

        clear_btn = QPushButton("Limpar Log")
        clear_btn.clicked.connect(self._clear_log)
        log_header.addWidget(clear_btn)
        log_layout.addLayout(log_header)

        self.log_output = QPlainTextEdit()
        self.log_output.setObjectName("logOutput")
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(5000)
        log_layout.addWidget(self.log_output, 1)

        splitter.addWidget(log_container)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([470, 260])

        main_layout.addWidget(splitter)

        # Sinais
        self.download_tab.start_requested.connect(self._start_incremental_download)
        self.download_tab.pause_toggled.connect(self._toggle_pause_active_worker)
        self.download_tab.stop_requested.connect(self._stop_active_worker)

        self.scan_tab.scan_requested.connect(self._start_scan)
        self.scan_tab.sync_period_requested.connect(self._start_sync_period)
        self.scan_tab.import_requested.connect(self._start_selective_import)
        self.scan_tab.stop_requested.connect(self._stop_active_worker)

        self.search_tab.search_requested.connect(self._start_global_search)
        self.search_tab.download_requested.connect(self._start_search_download)
        self.search_tab.link_download_requested.connect(self._start_link_download)
        self.search_tab.clear_history_requested.connect(self._clear_search_history)
        self.search_tab.dest_dir_changed.connect(self._save_search_dest_dir)
        self.search_tab.stop_requested.connect(self._stop_active_worker)

        self.history_tab.refresh_requested.connect(self._refresh_history)
        self.history_tab.retry_errors_requested.connect(self._retry_history_errors)

        self.channels_tab.fetch_channels_requested.connect(self._start_fetch_channels)
        self.channels_tab.new_channel_selected.connect(self._start_fetch_latest_id)
        self.channels_tab.channel_saved.connect(self._on_channel_saved)
        self.channels_tab.channel_deleted.connect(self._on_channel_deleted)

        self.settings_tab.config_saved.connect(self._on_config_saved)
        self.settings_tab.reload_requested.connect(self._on_config_reload)

    def append_log(self, message: str) -> None:
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        for line in str(message).splitlines() or [""]:
            self.log_output.appendPlainText(f"[{ts}] {line}")
        scrollbar = self.log_output.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def _copy_log(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.log_output.toPlainText())
            self.append_log("Log copiado para a área de transferência.")

    def _clear_log(self) -> None:
        self.log_output.clear()

    def _make_state_repo(self) -> StateRepository:
        return StateRepository(
            state_file_path=self.config.state_file_path,
            ignored_log_path=self.config.ignored_log_file_path,
            imported_history_path=self.config.imported_history_file_path,
            calibre_log_path=self.config.calibre_log_file_path,
            default_start_message_id=self.config.default_start_message_id,
            database_path=self.config.database_file_path,
        )

    def _setup_tray(self) -> None:
        self._tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown)
        tray = QSystemTrayIcon(icon, self)
        menu = QMenu(self)

        show_action = QAction("Mostrar janela", self)
        show_action.triggered.connect(self._restore_from_tray)
        menu.addAction(show_action)

        check_now_action = QAction("Verificar canais agora", self)
        check_now_action.triggered.connect(self._trigger_background_check)
        menu.addAction(check_now_action)

        auto_action = QAction("Verificação automática", self)
        auto_action.setCheckable(True)
        auto_action.setChecked(self.config.auto_check_enabled)
        auto_action.toggled.connect(self._on_tray_auto_check_toggled)
        menu.addAction(auto_action)
        self._auto_check_action = auto_action

        menu.addSeparator()
        quit_action = QAction("Sair", self)
        quit_action.triggered.connect(self._quit_app)
        menu.addAction(quit_action)

        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        tray.show()
        self._tray = tray
        self._update_tray_tooltip()

    def _update_tray_tooltip(self) -> None:
        if self._tray is None:
            return
        if self.config.auto_check_enabled:
            self._tray.setToolTip(
                f"Telegram → Calibre Downloader (Auto: {self.config.auto_check_interval_minutes} min)"
            )
        else:
            self._tray.setToolTip("Telegram → Calibre Downloader (Auto: desativada)")

    def _apply_auto_check_timer(self) -> None:
        if self._auto_check_action is not None:
            self._auto_check_action.blockSignals(True)
            self._auto_check_action.setChecked(self.config.auto_check_enabled)
            self._auto_check_action.blockSignals(False)
        self._update_tray_tooltip()

        if self.config.auto_check_enabled:
            interval_ms = max(1, self.config.auto_check_interval_minutes) * 60 * 1000
            self._auto_check_timer.start(interval_ms)
            self.append_log(
                f"[AUTO] Verificação automática ATIVA a cada "
                f"{self.config.auto_check_interval_minutes} minuto(s)."
            )
        else:
            if self._auto_check_timer.isActive():
                self.append_log("[AUTO] Verificação automática DESATIVADA.")
            self._auto_check_timer.stop()

    def _on_tray_auto_check_toggled(self, checked: bool) -> None:
        self.config.auto_check_enabled = bool(checked)
        self.settings_tab.auto_check_check.setChecked(bool(checked))
        try:
            self.config_repo.save(self.config)
        except Exception as exc:
            self.append_log(f"[AUTO] Aviso ao salvar config.ini: {exc}")
        self._apply_auto_check_timer()

    def _on_auto_check_tick(self) -> None:
        if not self.config.auto_check_enabled:
            return
        self._trigger_background_check(from_timer=True)

    def _trigger_background_check(self, from_timer: bool = False) -> None:
        if self._active_worker is not None:
            if from_timer:
                self.append_log(
                    "[AUTO] Verificação agendada pulada — já existe uma operação em andamento."
                )
            return
        if not self._validate_current_config():
            return
        state = self._make_state_repo()
        enabled_channels = state.list_channels(only_enabled=True)
        if not enabled_channels:
            self.append_log("[AUTO] Nenhum canal ativo configurado.")
            return
        prefix = "[AUTO]" if from_timer else "[TRAY]"
        self.append_log(
            f"{prefix} Iniciando verificação Round-Robin de {len(enabled_channels)} canal(is)..."
        )
        self._launch_round_robin_worker(enabled_channels)

    def _minimize_to_tray(self) -> None:
        if self._tray is None:
            return
        self.hide()
        if not self._tray_notified_once:
            self._tray_notified_once = True
            self._notify(
                "Telegram → Calibre Downloader",
                "Continuando em segundo plano na bandeja. Clique duplo para restaurar ou use o menu para sair.",
            )

    def _quit_app(self) -> None:
        self._force_quit = True
        self.close()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()

    def changeEvent(self, event) -> None:
        if (
            event.type() == QEvent.Type.WindowStateChange
            and self.isMinimized()
            and self.config.minimize_to_tray
            and self._tray is not None
        ):
            QTimer.singleShot(0, self._minimize_to_tray)
        super().changeEvent(event)

    def _notify(self, title: str, message: str) -> None:
        if self._tray is not None and QSystemTrayIcon.supportsMessages():
            self._tray.showMessage(
                title, message, QSystemTrayIcon.MessageIcon.Information, 4000
            )

    def _refresh_history(
        self,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        search: str = "",
    ) -> None:
        state = self._make_state_repo()
        records = state.query_imported_files(
            channel_id=channel_id, status=status, search=search, limit=500
        )
        self.history_tab.set_records(records)

    def _reload_channels(self) -> None:
        state = self._make_state_repo()
        state.ensure_default_channel(self.config)
        channels = state.list_channels()
        self.channels_tab.set_channels(channels, self.config)
        self.download_tab.set_channels(channels)
        self.scan_tab.set_channels(channels)
        self.history_tab.set_channels(channels)

    def _on_channel_saved(self, channel: ChannelConfig) -> None:
        state = self._make_state_repo()
        state.save_channel(channel)
        self._reload_channels()
        self.append_log(
            f"[CANAIS] Canal salvo: '{channel.name}' ({channel.channel_id})."
        )

    def _on_channel_deleted(self, channel_id: int) -> None:
        state = self._make_state_repo()
        state.delete_channel(channel_id)
        self._reload_channels()
        self.append_log(f"[CANAIS] Canal {channel_id} removido da lista.")

    def _start_fetch_channels(self) -> None:
        if self._active_worker is not None:
            return
        if not self._validate_current_config():
            return
        self.append_log("=== Buscando canais assinados na conta Telegram ===")
        worker = ListChannelsWorker(self.config, parent=self)
        worker.log_emitted.connect(self.append_log)
        worker.channels_loaded.connect(self._on_channels_fetched)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="channels")
        worker.start()

    def _on_channels_fetched(self, available_channels: list) -> None:
        # Adia o modal para garantir que worker.finished execute _cleanup_worker antes
        if available_channels:
            QTimer.singleShot(
                0, lambda: self.channels_tab.open_add_dialog(available_channels)
            )

    def _start_fetch_latest_id(self, channel_info: dict) -> None:
        if self._active_worker is not None:
            return
        if not self._validate_current_config():
            return
        name = channel_info.get("name", channel_info.get("channel_id"))
        self.append_log(f"=== Obtendo último ID de mensagem de '{name}' ===")
        worker = GetLatestMessageIdWorker(
            self.config, channel_info=channel_info, parent=self
        )
        worker.log_emitted.connect(self.append_log)
        worker.latest_id_loaded.connect(self._on_latest_id_loaded)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="channels")
        worker.start()

    def _on_latest_id_loaded(self, latest_id: int, channel_info: dict) -> None:
        QTimer.singleShot(
            0,
            lambda: self.channels_tab.open_config_dialog_for_new_channel(
                channel_info, latest_id
            ),
        )

    def _set_busy(self, busy: bool, owner: Optional[str] = None) -> None:
        self._active_owner = owner if busy else None
        self.download_tab.set_busy(busy, is_active_tab_task=(owner == "download"))
        self.scan_tab.set_busy(busy, is_active_tab_task=(owner == "scan"))
        self.search_tab.set_busy(busy, is_active_tab_task=(owner == "search"))
        self.channels_tab.set_busy(busy)
        self.settings_tab.save_btn.setEnabled(not busy)
        self.settings_tab.reload_btn.setEnabled(not busy)

    def _validate_current_config(self) -> bool:
        errors = self.config.validate()
        if errors:
            QMessageBox.warning(
                self,
                "Configurações inválidas",
                "Corrija as configurações antes de continuar:\n"
                + "\n".join(f"• {e}" for e in errors),
            )
            self.tabs.setCurrentWidget(self.settings_tab)
            return False
        return True

    def _start_incremental_download(self) -> None:
        if self._active_worker is not None:
            return
        if not self._validate_current_config():
            return

        selected_channels = self.download_tab.get_selected_channels()
        if not selected_channels:
            QMessageBox.warning(
                self,
                "Nenhum canal ativo",
                "Ative ou adicione ao menos um canal na aba 'Canais' antes de iniciar.",
            )
            return

        self.append_log(
            f"=== Iniciando download incremental ({len(selected_channels)} canal(is)) ==="
        )
        self._launch_round_robin_worker(selected_channels)

    def _launch_round_robin_worker(
        self, selected_channels: List[ChannelConfig]
    ) -> None:
        self.download_tab.reset_channel_statuses(selected_channels)
        worker = MultiChannelIncrementalWorker(
            self.config, channels=selected_channels, parent=self
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.download_tab.update_progress)
        worker.channel_status_updated.connect(self.download_tab.update_channel_status)
        worker.finished_summary.connect(self._on_download_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)

        self._active_worker = worker
        self._set_busy(True, owner="download")
        worker.start()

    def _effective_scan_config(self) -> AppConfig:
        ch = self.scan_tab.get_selected_channel()
        if ch is not None:
            return ch.to_app_config(self.config)
        return self.config

    def _start_scan(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre: bool,
    ) -> None:
        if self._active_worker is not None:
            return
        if start_date > end_date:
            QMessageBox.warning(
                self,
                "Datas inválidas",
                "A data inicial não pode ser maior que a data final.",
            )
            return
        if not self._validate_current_config():
            return

        eff_cfg = self._effective_scan_config()
        self.append_log(
            f"=== Iniciando varredura ({start_date.strftime('%d/%m/%Y')} → "
            f"{end_date.strftime('%d/%m/%Y')}) | Canal {eff_cfg.channel_id} ==="
        )
        worker = ScanDateRangeWorker(
            config=eff_cfg,
            start_date=start_date,
            end_date=end_date,
            check_calibre_catalog=check_calibre,
            parent=self,
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.scan_tab.update_progress)
        worker.finished_items.connect(self._on_scan_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)

        self._active_worker = worker
        self._set_busy(True, owner="scan")
        worker.start()

    def _start_sync_period(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre: bool,
    ) -> None:
        if self._active_worker is not None:
            return
        if start_date > end_date:
            QMessageBox.warning(
                self,
                "Datas inválidas",
                "A data inicial não pode ser maior que a data final.",
            )
            return
        if not self._validate_current_config():
            return

        eff_cfg = self._effective_scan_config()
        self.append_log(
            f"=== Sincronizando período ({start_date.strftime('%d/%m/%Y')} → "
            f"{end_date.strftime('%d/%m/%Y')}) | Canal {eff_cfg.channel_id} ==="
        )
        worker = SyncPeriodWorker(
            config=eff_cfg,
            start_date=start_date,
            end_date=end_date,
            check_calibre_catalog=check_calibre,
            parent=self,
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.scan_tab.update_progress)
        worker.items_ready.connect(self._on_scan_finished)
        worker.finished_summary.connect(self._on_selective_import_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)

        self._active_worker = worker
        self._set_busy(True, owner="scan")
        worker.start()

    def _start_selective_import(self, message_ids: List[int]) -> None:
        if self._active_worker is not None or not message_ids:
            return
        if not self._validate_current_config():
            return

        eff_cfg = self._effective_scan_config()
        self.append_log(
            f"=== Iniciando importação seletiva de {len(message_ids)} arquivo(s) | "
            f"Canal {eff_cfg.channel_id} ==="
        )
        worker = ImportSelectedWorker(
            config=eff_cfg, message_ids=message_ids, parent=self
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.scan_tab.update_progress)
        worker.finished_summary.connect(self._on_selective_import_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)

        self._active_worker = worker
        self._set_busy(True, owner="scan")
        worker.start()

    def _save_search_dest_dir(self, path: str) -> None:
        if path:
            self._make_state_repo().db.set_state("global_search_dest_dir", path)

    def _clear_search_history(self) -> None:
        state = self._make_state_repo()
        state.clear_search_history()
        self.search_tab.set_search_history([])
        self.append_log("[BUSCA GLOBAL] Histórico de buscas limpo.")

    def _start_link_download(self, url: str, dest_dir: str) -> None:
        if self._active_worker is not None:
            return
        if not self._validate_current_config():
            return
        self.append_log(f"=== Baixando por link: {url} → '{dest_dir}' ===")
        worker = DownloadByLinkWorker(
            self.config, url=url, dest_dir=dest_dir, parent=self
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.search_tab.update_progress)
        worker.finished_summary.connect(self._on_search_download_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="search")
        worker.start()

    def _start_global_search(self, query: str, limit_per_channel: int) -> None:
        if self._active_worker is not None:
            return
        if not self._validate_current_config():
            return
        state = self._make_state_repo()
        state.record_search_query(query, keep_last=self.config.search_history_limit)
        self.search_tab.set_search_history(
            state.list_search_history(limit=self.config.search_history_limit)
        )
        self.append_log(
            f"=== Buscando '{query}' em todos os canais assinados (máx {limit_per_channel}/canal) ==="
        )
        worker = GlobalSearchWorker(
            self.config,
            query=query,
            limit_per_channel=limit_per_channel,
            parent=self,
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.search_tab.update_progress)
        worker.finished_results.connect(self.search_tab.set_results)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="search")
        worker.start()

    def _start_search_download(self, results: list, dest_dir: str) -> None:
        if not results:
            return
        if self._active_worker is not None:
            QMessageBox.information(
                self,
                "Download em andamento",
                "Já existe uma operação do Telegram em execução. Aguarde concluir ou pare-a antes de baixar outro arquivo.",
            )
            return
        if not self._validate_current_config():
            return
        first_name = getattr(results[0], "filename", "arquivo")
        self.search_tab.progress_bar.setRange(0, 0)
        self.search_tab.status_label.setText(f"Iniciando download de '{first_name}'...")
        self.append_log(
            f"=== Baixando {len(results)} arquivo(s) da busca global para '{dest_dir}' ==="
        )
        worker = DownloadSearchResultsWorker(
            self.config,
            results=results,
            dest_dir=dest_dir,
            parent=self,
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.search_tab.update_progress)
        worker.finished_summary.connect(self._on_search_download_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="search")
        worker.start()

    def _on_search_download_finished(self, summary: DownloadSummary) -> None:
        self._refresh_history(*self.history_tab.current_filters())
        self.search_tab.status_label.setText(
            f"Download concluído! Baixados: {summary.downloaded} | Erros: {summary.errors_count}"
        )
        self._notify(
            "Busca Global — Download concluído",
            f"Baixados: {summary.downloaded} | Erros: {summary.errors_count}",
        )
        self.download_completed.emit(summary)

    def _retry_history_errors(self, error_pairs: list) -> None:
        if self._active_worker is not None or not error_pairs:
            return
        if not self._validate_current_config():
            return
        # Agrupa por primeiro canal com erro para manter o fluxo simples e seguro
        by_channel: dict[int, list[int]] = {}
        for cid, mid in error_pairs:
            by_channel.setdefault(int(cid), []).append(int(mid))
        first_cid, msg_ids = next(iter(by_channel.items()))
        state = self._make_state_repo()
        ch = state.get_channel(first_cid)
        eff_cfg = ch.to_app_config(self.config) if ch else self.config
        self.append_log(
            f"=== Reprocessando {len(msg_ids)} arquivo(s) com erro do canal {first_cid} ==="
        )
        worker = ImportSelectedWorker(
            config=eff_cfg, message_ids=msg_ids, parent=self
        )
        worker.log_emitted.connect(self.append_log)
        worker.progress_updated.connect(self.scan_tab.update_progress)
        worker.finished_summary.connect(self._on_selective_import_finished)
        worker.error_occurred.connect(self._on_worker_error)
        worker.finished.connect(self._cleanup_worker)
        self._active_worker = worker
        self._set_busy(True, owner="scan")
        worker.start()

    def _toggle_pause_active_worker(self, paused: bool) -> None:
        if self._active_worker is not None and hasattr(
            self._active_worker, "set_paused"
        ):
            self._active_worker.set_paused(paused)

    def _stop_active_worker(self) -> None:
        if self._active_worker is not None:
            self._active_worker.request_cancel()

    def _on_download_finished(self, summary: DownloadSummary) -> None:
        self._reload_channels()
        self._refresh_history(*self.history_tab.current_filters())
        self.download_tab.show_summary(summary)
        self._notify(
            "Download finalizado",
            f"Baixados: {summary.downloaded} | Calibre: {summary.imported} | "
            f"Duplicados: {summary.duplicates} | Erros: {summary.errors_count}",
        )
        self.download_completed.emit(summary)

    def prefill_global_search(self, query: str) -> None:
        """Alterna para a aba de busca global e preenche o campo 'Palavras:'."""
        self.tabs.setCurrentWidget(self.search_tab)
        if hasattr(self.search_tab, "query_combo"):
            self.search_tab.query_combo.setCurrentText(query)
            le = self.search_tab.query_combo.lineEdit()
            if le is not None:
                le.setFocus()
                le.selectAll()
        elif hasattr(self.search_tab, "query_edit"):
            self.search_tab.query_edit.setText(query)
            self.search_tab.query_edit.setFocus()

    def _on_scan_finished(self, items: List[ScannedFileItem]) -> None:
        self.scan_tab.set_results(items)

    def _on_selective_import_finished(self, summary: DownloadSummary) -> None:
        state = self._make_state_repo()
        self.scan_tab.mark_imported_ids_from_history(state.load_imported_history_by_id())
        self._reload_channels()
        self._refresh_history(*self.history_tab.current_filters())
        self.download_tab.refresh_summary(self.config)
        self.append_log(
            f"Importação seletiva concluída: {summary.imported} importado(s), "
            f"{summary.duplicates} duplicado(s), {summary.errors_count} erro(s)."
        )
        self._notify(
            "Importação por período concluída",
            f"Importados: {summary.imported} | Duplicados: {summary.duplicates} | Erros: {summary.errors_count}",
        )
        self.download_completed.emit(summary)

    def _on_worker_error(self, err: str) -> None:
        self.append_log(f"[ERRO] {err}")
        QMessageBox.critical(self, "Erro durante execução", err)

    def _cleanup_worker(self) -> None:
        if self._active_worker is not None:
            self._active_worker.deleteLater()
            self._active_worker = None
        self._set_busy(False)

    def _on_config_saved(self, new_config: AppConfig) -> None:
        try:
            self.config_repo.save(new_config)
            self.config = new_config
            self.download_tab.refresh_summary(new_config)
            self._apply_auto_check_timer()
            self.append_log("Configurações salvas em config.ini com sucesso.")
            QMessageBox.information(
                self, "Configurações", "Configurações salvas com sucesso!"
            )
        except Exception as exc:
            self.append_log(f"[ERRO] Falha ao salvar config.ini: {exc}")
            QMessageBox.critical(self, "Erro ao salvar", str(exc))

    def _on_config_reload(self) -> None:
        try:
            self.config = self.config_repo.load()
            self.settings_tab.set_config(self.config)
            self.download_tab.refresh_summary(self.config)
            self._apply_auto_check_timer()
            self.append_log("Configurações recarregadas do disco.")
        except Exception as exc:
            self.append_log(f"[ERRO] Falha ao recarregar config.ini: {exc}")
            QMessageBox.critical(self, "Erro ao recarregar", str(exc))

    def closeEvent(self, event) -> None:
        if (
            not self._force_quit
            and self.config.minimize_to_tray
            and self._tray is not None
        ):
            event.ignore()
            self._minimize_to_tray()
            return

        self._auto_check_timer.stop()
        worker = self._active_worker
        if worker is not None and worker.isRunning():
            reply = QMessageBox.question(
                self,
                "Tarefa em andamento",
                "Existe uma operação em andamento. Deseja interromper e fechar?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

            # Desconecta sinais antes de encerrar para evitar callbacks em widgets destruídos
            for sig_name in (
                "log_emitted",
                "progress_updated",
                "finished_summary",
                "finished_items",
                "finished_results",
                "items_ready",
                "channels_loaded",
                "latest_id_loaded",
                "channel_status_updated",
                "error_occurred",
                "finished",
            ):
                sig = getattr(worker, sig_name, None)
                if sig is not None:
                    try:
                        sig.disconnect()
                    except TypeError:
                        pass

            worker.request_cancel()
            if not worker.wait(3000):
                # Último recurso para impedir GPF ("QThread: Destroyed while thread is still running")
                worker.terminate()
                worker.wait(2000)
            self._active_worker = None
        event.accept()
