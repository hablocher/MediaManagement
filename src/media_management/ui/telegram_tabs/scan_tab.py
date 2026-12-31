"""Aba de varredura por intervalo de datas e importação seletiva de arquivos não importados."""

from __future__ import annotations

import datetime
from typing import Dict, List, Optional

from PyQt6.QtCore import QDate, Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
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

from media_management.telegram.config import ChannelConfig
from media_management.telegram.telegram_service import ScannedFileItem
from media_management.ui.telegram_tabs.table_utils import enable_cell_copy_menu

_STATUS_META: Dict[str, tuple[str, str]] = {
    "pending": ("Não importado", "#f9e2af"),
    "downloaded_local": ("Baixado localmente", "#89dceb"),
    "imported": ("Importado", "#a6e3a1"),
    "duplicate": ("Já no Calibre", "#94e2d5"),
    "ignored": ("Ignorado", "#7f849c"),
}


def _format_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "—"
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


class ScanTab(QWidget):
    """Permite varrer o canal entre duas datas e importar apenas arquivos não importados."""

    scan_requested = pyqtSignal(object, object, bool)  # (start_date, end_date, check_calibre)
    sync_period_requested = pyqtSignal(object, object, bool)  # fluxo completo em 3 etapas
    import_requested = pyqtSignal(list)  # List[int] message_ids
    stop_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._items: List[ScannedFileItem] = []
        self._selected_ids: set[int] = set()
        self._channels: List[ChannelConfig] = []
        self._updating_table = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        # Seleção de canal
        channel_row = QHBoxLayout()
        channel_row.addWidget(QLabel("Canal:"))
        self.channel_combo = QComboBox()
        channel_row.addWidget(self.channel_combo, 1)
        layout.addLayout(channel_row)

        # --- Filtros de data ---
        filter_group = QGroupBox("Parâmetros de Varredura")
        filter_row = QHBoxLayout(filter_group)
        filter_row.setSpacing(10)

        today = QDate.currentDate()
        one_month_ago = today.addMonths(-1)

        filter_row.addWidget(QLabel("Data inicial:"))
        self.start_date_edit = QDateEdit()
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("dd/MM/yyyy")
        self.start_date_edit.setDate(one_month_ago)
        filter_row.addWidget(self.start_date_edit)

        filter_row.addWidget(QLabel("Data final:"))
        self.end_date_edit = QDateEdit()
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("dd/MM/yyyy")
        self.end_date_edit.setDate(today)
        filter_row.addWidget(self.end_date_edit)

        self.check_calibre_box = QCheckBox("Conferir catálogo do Calibre")
        self.check_calibre_box.setChecked(True)
        self.check_calibre_box.setToolTip(
            "Carrega a lista de livros do Calibre em memória para detectar arquivos já importados "
            "mesmo antes do histórico local existir."
        )
        filter_row.addWidget(self.check_calibre_box)

        filter_row.addStretch(1)

        self.scan_btn = QPushButton("🔍  Apenas Varrer")
        self.scan_btn.setObjectName("primaryButton")
        self.scan_btn.setToolTip(
            "Coleta os nomes das extensões configuradas no período e mostra o que já foi importado."
        )
        self.scan_btn.clicked.connect(self._on_scan_clicked)
        filter_row.addWidget(self.scan_btn)

        self.sync_btn = QPushButton("⬇  Baixar Não Importados")
        self.sync_btn.setObjectName("successButton")
        self.sync_btn.setToolTip(
            "1) Coleta os nomes do período  2) Verifica no SQLite/Calibre  3) Baixa só os pendentes."
        )
        self.sync_btn.clicked.connect(self._on_sync_clicked)
        filter_row.addWidget(self.sync_btn)

        self.stop_btn = QPushButton("■  Parar")
        self.stop_btn.setObjectName("dangerButton")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        filter_row.addWidget(self.stop_btn)

        layout.addWidget(filter_group)

        # --- Barra de progresso e filtro de exibição ---
        status_row = QHBoxLayout()
        status_row.addWidget(QLabel("Exibir:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Todos os arquivos", "all")
        self.filter_combo.addItem("Não importados", "pending")
        self.filter_combo.addItem("Baixados localmente", "downloaded_local")
        self.filter_combo.addItem("Importados / Já no Calibre", "imported_or_dup")
        self.filter_combo.addItem("Ignorados (extensão)", "ignored")
        self.filter_combo.currentIndexChanged.connect(self._render_table)
        status_row.addWidget(self.filter_combo)

        self.summary_label = QLabel("Nenhuma varredura realizada ainda.")
        status_row.addWidget(self.summary_label, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(220)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        status_row.addWidget(self.progress_bar)
        layout.addLayout(status_row)

        # --- Tabela de resultados ---
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["", "ID", "Data", "Arquivo", "Tamanho", "Status", "Detalhes"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._on_item_changed)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)

        enable_cell_copy_menu(self.table)
        layout.addWidget(self.table, 1)

        # --- Barra de ações de seleção e importação ---
        actions_row = QHBoxLayout()
        self.select_pending_btn = QPushButton("Selecionar não importados")
        self.select_pending_btn.clicked.connect(self._select_all_pending)
        actions_row.addWidget(self.select_pending_btn)

        self.clear_selection_btn = QPushButton("Desmarcar todos")
        self.clear_selection_btn.clicked.connect(self._clear_selection)
        actions_row.addWidget(self.clear_selection_btn)

        actions_row.addStretch(1)

        self.import_btn = QPushButton("⬇  Importar selecionados (0)")
        self.import_btn.setObjectName("successButton")
        self.import_btn.setMinimumHeight(34)
        self.import_btn.setEnabled(False)
        self.import_btn.clicked.connect(self._on_import_clicked)
        actions_row.addWidget(self.import_btn)

        layout.addLayout(actions_row)

    def _on_scan_clicked(self) -> None:
        q_start = self.start_date_edit.date()
        q_end = self.end_date_edit.date()
        start_dt = datetime.date(q_start.year(), q_start.month(), q_start.day())
        end_dt = datetime.date(q_end.year(), q_end.month(), q_end.day())
        self.scan_requested.emit(start_dt, end_dt, self.check_calibre_box.isChecked())

    def _on_sync_clicked(self) -> None:
        q_start = self.start_date_edit.date()
        q_end = self.end_date_edit.date()
        start_dt = datetime.date(q_start.year(), q_start.month(), q_start.day())
        end_dt = datetime.date(q_end.year(), q_end.month(), q_end.day())
        self.sync_period_requested.emit(
            start_dt, end_dt, self.check_calibre_box.isChecked()
        )

    def _on_import_clicked(self) -> None:
        ids = sorted(self._selected_ids)
        if ids:
            self.import_requested.emit(ids)

    def set_results(self, items: List[ScannedFileItem]) -> None:
        self._items = items
        self._selected_ids = {
            item.message_id for item in items if item.selected_by_default
        }
        self._render_table()
        self._update_summary_label()
        self._update_import_button()

    def _filtered_items(self) -> List[ScannedFileItem]:
        mode = self.filter_combo.currentData()
        if mode == "pending":
            return [i for i in self._items if i.status == "pending"]
        if mode == "downloaded_local":
            return [i for i in self._items if i.status == "downloaded_local"]
        if mode == "imported_or_dup":
            return [i for i in self._items if i.status in ("imported", "duplicate")]
        if mode == "ignored":
            return [i for i in self._items if i.status == "ignored"]
        return self._items

    def _render_table(self) -> None:
        self._updating_table = True
        try:
            visible = self._filtered_items()
            self.table.setRowCount(len(visible))
            for row, item in enumerate(visible):
                check_item = QTableWidgetItem()
                check_item.setData(Qt.ItemDataRole.UserRole, item.message_id)
                flags = Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                if item.status == "ignored":
                    flags = Qt.ItemFlag.NoItemFlags
                check_item.setFlags(flags)
                check_item.setCheckState(
                    Qt.CheckState.Checked
                    if item.message_id in self._selected_ids
                    else Qt.CheckState.Unchecked
                )
                self.table.setItem(row, 0, check_item)

                id_item = QTableWidgetItem(str(item.message_id))
                id_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, 1, id_item)

                self.table.setItem(row, 2, QTableWidgetItem(item.date_local))
                self.table.setItem(row, 3, QTableWidgetItem(item.filename))

                size_item = QTableWidgetItem(_format_size(item.file_size))
                size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, 4, size_item)

                label, color_hex = _STATUS_META.get(item.status, (item.status, "#cdd6f4"))
                status_item = QTableWidgetItem(label)
                status_item.setForeground(QColor(color_hex))
                self.table.setItem(row, 5, status_item)

                self.table.setItem(row, 6, QTableWidgetItem(item.status_detail))
        finally:
            self._updating_table = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.column() != 0:
            return
        msg_id = item.data(Qt.ItemDataRole.UserRole)
        if msg_id is None:
            return
        if item.checkState() == Qt.CheckState.Checked:
            self._selected_ids.add(int(msg_id))
        else:
            self._selected_ids.discard(int(msg_id))
        self._update_import_button()

    def _select_all_pending(self) -> None:
        self._selected_ids = {
            item.message_id
            for item in self._items
            if item.status in ("pending", "downloaded_local")
        }
        self._render_table()
        self._update_import_button()

    def _clear_selection(self) -> None:
        self._selected_ids.clear()
        self._render_table()
        self._update_import_button()

    def _update_summary_label(self) -> None:
        total = len(self._items)
        pending = sum(1 for i in self._items if i.status == "pending")
        local = sum(1 for i in self._items if i.status == "downloaded_local")
        done = sum(1 for i in self._items if i.status in ("imported", "duplicate"))
        ignored = sum(1 for i in self._items if i.status == "ignored")
        self.summary_label.setText(
            f"Total: {total} | Não importados: {pending} | Locais: {local} | "
            f"Importados/Calibre: {done} | Ignorados: {ignored}"
        )

    def _update_import_button(self) -> None:
        count = len(self._selected_ids)
        self.import_btn.setText(f"⬇  Importar selecionados ({count})")
        self.import_btn.setEnabled(count > 0 and self.scan_btn.isEnabled())

    def set_channels(self, channels: List[ChannelConfig]) -> None:
        current_id = self.channel_combo.currentData()
        self._channels = list(channels)
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        for ch in self._channels:
            self.channel_combo.addItem(
                f"{ch.name} ({ch.channel_id})", ch.channel_id
            )
        idx = self.channel_combo.findData(current_id)
        self.channel_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_combo.blockSignals(False)

    def get_selected_channel(self) -> Optional[ChannelConfig]:
        cid = self.channel_combo.currentData()
        if cid is None:
            return None
        return next((c for c in self._channels if c.channel_id == int(cid)), None)

    def set_busy(self, busy: bool, is_active_tab_task: bool = False) -> None:
        self.scan_btn.setEnabled(not busy)
        self.sync_btn.setEnabled(not busy)
        self.channel_combo.setEnabled(not busy)
        self.stop_btn.setEnabled(busy and is_active_tab_task)
        self.select_pending_btn.setEnabled(not busy)
        self.clear_selection_btn.setEnabled(not busy)
        self.import_btn.setEnabled((not busy) and len(self._selected_ids) > 0)
        if busy and is_active_tab_task:
            self.progress_bar.setRange(0, 0)
        elif not busy:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)

    def update_progress(self, current: int, total: int, label: str) -> None:
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(current)
        if label:
            self.summary_label.setText(label)

    def mark_imported_ids_from_history(self, history_by_id: dict) -> None:
        """Atualiza o status das linhas da tabela após importação seletiva."""
        for item in self._items:
            rec = history_by_id.get(item.message_id)
            if not rec:
                continue
            if rec.status == "imported":
                item.status = "imported"
                item.status_detail = "Importado agora (histórico)"
                self._selected_ids.discard(item.message_id)
            elif rec.status == "duplicate":
                item.status = "duplicate"
                item.status_detail = "Duplicado no Calibre"
                self._selected_ids.discard(item.message_id)
            elif rec.status == "downloaded_only":
                item.status = "downloaded_local"
                item.status_detail = "Baixado localmente (sem Calibre)"
        self._render_table()
        self._update_summary_label()
        self._update_import_button()
