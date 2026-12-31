"""Aba principal de download incremental."""

from __future__ import annotations

from typing import List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.state import StateRepository
from media_management.telegram.telegram_service import DownloadSummary
from media_management.ui.telegram_tabs.table_utils import enable_cell_copy_menu


def _make_stat_card(title: str) -> tuple[QFrame, QLabel]:
    card = QFrame()
    card.setObjectName("statCard")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 8, 12, 8)
    layout.setSpacing(2)

    title_label = QLabel(title)
    title_label.setObjectName("statTitle")
    value_label = QLabel("0")
    value_label.setObjectName("statValue")

    layout.addWidget(title_label)
    layout.addWidget(value_label)
    return card, value_label


class DownloadTab(QWidget):
    """Tela para disparar e acompanhar o download incremental do canal."""

    start_requested = pyqtSignal()
    pause_toggled = pyqtSignal(bool)
    stop_requested = pyqtSignal()

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self._config = config
        self._channels: List[ChannelConfig] = []
        self._build_ui()
        self.refresh_summary(config)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        # Seleção de canal
        channel_row = QHBoxLayout()
        channel_row.addWidget(QLabel("Canal para download:"))
        self.channel_combo = QComboBox()
        self.channel_combo.currentIndexChanged.connect(self._update_info_labels)
        channel_row.addWidget(self.channel_combo, 1)
        layout.addLayout(channel_row)

        # Resumo da configuração ativa
        info_group = QGroupBox("Resumo da Configuração Atual")
        info_grid = QGridLayout(info_group)
        info_grid.setSpacing(6)

        self.channel_label = QLabel()
        self.next_id_label = QLabel()
        self.download_path_label = QLabel()
        self.calibre_label = QLabel()
        self.extensions_label = QLabel()

        info_grid.addWidget(QLabel("Canal ID:"), 0, 0)
        info_grid.addWidget(self.channel_label, 0, 1)
        info_grid.addWidget(QLabel("Próximo ID (estado):"), 0, 2)
        info_grid.addWidget(self.next_id_label, 0, 3)

        info_grid.addWidget(QLabel("Pasta de download:"), 1, 0)
        info_grid.addWidget(self.download_path_label, 1, 1, 1, 3)

        info_grid.addWidget(QLabel("Biblioteca Calibre:"), 2, 0)
        info_grid.addWidget(self.calibre_label, 2, 1, 1, 3)

        info_grid.addWidget(QLabel("Extensões permitidas:"), 3, 0)
        info_grid.addWidget(self.extensions_label, 3, 1, 1, 3)

        info_grid.setColumnStretch(1, 1)
        info_grid.setColumnStretch(3, 1)
        layout.addWidget(info_group)

        # Controles de execução
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(10)

        self.start_btn = QPushButton("▶  Iniciar Download")
        self.start_btn.setObjectName("primaryButton")
        self.start_btn.setMinimumHeight(38)
        self.start_btn.clicked.connect(self.start_requested.emit)

        self.stop_btn = QPushButton("■  Parar")
        self.stop_btn.setObjectName("dangerButton")
        self.stop_btn.setMinimumHeight(38)
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_requested.emit)

        self.pause_btn = QPushButton("❚❚  Pausar")
        self.pause_btn.setMinimumHeight(38)
        self.pause_btn.setCheckable(True)
        self.pause_btn.setEnabled(False)
        self.pause_btn.toggled.connect(self._on_pause_toggled)

        ctrl_row.addWidget(self.start_btn)
        ctrl_row.addWidget(self.pause_btn)
        ctrl_row.addWidget(self.stop_btn)
        ctrl_row.addStretch(1)

        self.status_label = QLabel("Pronto para iniciar.")
        ctrl_row.addWidget(self.status_label)
        layout.addLayout(ctrl_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        layout.addWidget(self.progress_bar)

        # Cards de estatísticas
        stats_group = QGroupBox("Resumo da Última Execução")
        stats_grid = QGridLayout(stats_group)
        stats_grid.setSpacing(8)

        card_seen, self.stat_seen = _make_stat_card("Mensagens vistas")
        card_dl, self.stat_downloaded = _make_stat_card("Baixados")
        card_imp, self.stat_imported = _make_stat_card("Importados Calibre")
        card_dup, self.stat_duplicates = _make_stat_card("Duplicados")
        card_ign, self.stat_ignored = _make_stat_card("Ignorados")
        card_err, self.stat_errors = _make_stat_card("Erros")

        stats_grid.addWidget(card_seen, 0, 0)
        stats_grid.addWidget(card_dl, 0, 1)
        stats_grid.addWidget(card_imp, 0, 2)
        stats_grid.addWidget(card_dup, 0, 3)
        stats_grid.addWidget(card_ign, 0, 4)
        stats_grid.addWidget(card_err, 0, 5)
        layout.addWidget(stats_group)

        # Painel de status ao vivo por canal
        ch_status_group = QGroupBox("Status por Canal (Execução Atual)")
        ch_status_layout = QVBoxLayout(ch_status_group)
        self.channel_status_table = QTableWidget(0, 6)
        self.channel_status_table.setHorizontalHeaderLabels(
            ["Canal", "Status", "Baixados", "Importados", "Duplicados", "Erros"]
        )
        self.channel_status_table.setAlternatingRowColors(True)
        self.channel_status_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.channel_status_table.verticalHeader().setVisible(False)
        hdr = self.channel_status_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        ch_status_layout.addWidget(self.channel_status_table)
        enable_cell_copy_menu(self.channel_status_table)
        layout.addWidget(ch_status_group, 1)

        self._status_rows: dict[int, int] = {}

    def set_channels(self, channels: List[ChannelConfig]) -> None:
        current_data = self.channel_combo.currentData()
        self._channels = list(channels)
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        active_count = sum(1 for c in self._channels if c.enabled)
        self.channel_combo.addItem(
            f"Todos os canais ativos ({active_count})", "__all__"
        )
        for ch in self._channels:
            suffix = "" if ch.enabled else " [inativo]"
            self.channel_combo.addItem(
                f"{ch.name} ({ch.channel_id}){suffix}", ch.channel_id
            )
        # Restaura seleção anterior se ainda existir
        idx = self.channel_combo.findData(current_data)
        self.channel_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_combo.blockSignals(False)
        self._update_info_labels()

    def get_selected_channels(self) -> List[ChannelConfig]:
        data = self.channel_combo.currentData()
        if data == "__all__" or data is None:
            return [c for c in self._channels if c.enabled]
        return [c for c in self._channels if c.channel_id == int(data)]

    def _update_info_labels(self) -> None:
        selected = self.get_selected_channels()
        if len(selected) == 1:
            ch = selected[0]
            self.channel_label.setText(f"{ch.name} ({ch.channel_id})")
            self.next_id_label.setText(str(ch.next_message_id))
            self.download_path_label.setText(ch.download_path or "(não configurada)")
            cal_text = (
                ch.calibre_library_path
                if (ch.import_to_calibre and ch.calibre_library_path)
                else "(somente download)"
            )
            self.calibre_label.setText(cal_text)
            self.extensions_label.setText(
                ", ".join(sorted(ch.allowed_extensions_set))
            )
            return
        if len(selected) > 1:
            self.channel_label.setText(f"{len(selected)} canais ativos selecionados")
            self.next_id_label.setText("Individual por canal")
            self.download_path_label.setText("Configurada por canal")
            self.calibre_label.setText("Configurada por canal")
            self.extensions_label.setText("Configurada por canal")
            return

        # Fallback caso nenhum canal ativo exista
        config = self._config
        state = StateRepository(
            state_file_path=config.state_file_path,
            ignored_log_path=config.ignored_log_file_path,
            imported_history_path=config.imported_history_file_path,
            calibre_log_path=config.calibre_log_file_path,
            default_start_message_id=config.default_start_message_id,
            database_path=config.database_file_path,
        )
        self.channel_label.setText(str(config.channel_id))
        self.next_id_label.setText(str(state.load_next_message_id()))
        self.download_path_label.setText(config.download_path or "(não configurada)")
        self.calibre_label.setText(config.calibre_library_path or "(não configurada)")
        self.extensions_label.setText(", ".join(sorted(config.allowed_extensions_set)))

    def refresh_summary(self, config: AppConfig) -> None:
        self._config = config
        self._update_info_labels()

    def _on_pause_toggled(self, checked: bool) -> None:
        self.pause_btn.setText("▶  Retomar" if checked else "❚❚  Pausar")
        self.pause_toggled.emit(bool(checked))

    def set_busy(self, busy: bool, is_active_tab_task: bool = False) -> None:
        self.start_btn.setEnabled(not busy)
        self.channel_combo.setEnabled(not busy)
        self.pause_btn.setEnabled(busy and is_active_tab_task)
        if not busy:
            self.pause_btn.blockSignals(True)
            self.pause_btn.setChecked(False)
            self.pause_btn.setText("❚❚  Pausar")
            self.pause_btn.blockSignals(False)
        self.stop_btn.setEnabled(busy and is_active_tab_task)
        if busy and is_active_tab_task:
            self.progress_bar.setRange(0, 0)  # modo indeterminado
            self.status_label.setText("Executando download...")
        elif not busy:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.status_label.setText("Pronto para iniciar.")

    def update_progress(self, current: int, total: int, label: str) -> None:
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
        if label:
            self.status_label.setText(label)

    def reset_channel_statuses(self, channels: List[ChannelConfig]) -> None:
        self._status_rows = {}
        self.channel_status_table.setRowCount(len(channels))
        for row, ch in enumerate(channels):
            self._status_rows[ch.channel_id] = row
            self.channel_status_table.setItem(row, 0, QTableWidgetItem(ch.name))
            self.channel_status_table.setItem(row, 1, QTableWidgetItem("Aguardando"))
            for col in (2, 3, 4, 5):
                item = QTableWidgetItem("0")
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
                self.channel_status_table.setItem(row, col, item)

    def update_channel_status(
        self,
        channel_id: int,
        name: str,
        status: str,
        downloaded: int,
        imported: int,
        duplicates: int,
        errors_count: int,
    ) -> None:
        row = self._status_rows.get(channel_id)
        if row is None:
            row = self.channel_status_table.rowCount()
            self.channel_status_table.insertRow(row)
            self._status_rows[channel_id] = row
        self.channel_status_table.setItem(row, 0, QTableWidgetItem(name))
        self.channel_status_table.setItem(row, 1, QTableWidgetItem(status))
        for col, val in (
            (2, downloaded),
            (3, imported),
            (4, duplicates),
            (5, errors_count),
        ):
            item = QTableWidgetItem(str(val))
            item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.channel_status_table.setItem(row, col, item)

    def show_summary(self, summary: DownloadSummary) -> None:
        self.stat_seen.setText(str(summary.total_seen))
        self.stat_downloaded.setText(str(summary.downloaded))
        self.stat_imported.setText(str(summary.imported))
        self.stat_duplicates.setText(str(summary.duplicates))
        self.stat_ignored.setText(str(summary.ignored))
        self.stat_errors.setText(str(summary.errors_count))
        self.refresh_summary(self._config)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if not summary.cancelled else 0)
        self.status_label.setText(
            "Execução interrompida." if summary.cancelled else "Download concluído."
        )
