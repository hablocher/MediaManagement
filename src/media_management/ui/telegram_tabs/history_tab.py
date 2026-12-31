"""Aba de histórico e consulta ao banco SQLite de arquivos processados."""

from __future__ import annotations

from typing import Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.telegram.config import ChannelConfig
from media_management.telegram.database import ImportedRecord
from media_management.telegram.file_utils import format_bytes
from media_management.ui.telegram_tabs.table_utils import enable_cell_copy_menu

_STATUS_DISPLAY: Dict[str, tuple[str, str]] = {
    "imported": ("Importado", "#a6e3a1"),
    "duplicate": ("Duplicado", "#94e2d5"),
    "downloaded_only": ("Somente download", "#89dceb"),
    "error": ("Erro", "#f38ba8"),
}


class HistoryTab(QWidget):
    """Permite consultar e filtrar o histórico de arquivos gravado no SQLite."""

    refresh_requested = pyqtSignal(object, object, str)  # (channel_id, status, search)
    retry_errors_requested = pyqtSignal(list)  # List[tuple[int, int]] (channel_id, message_id)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._channel_names: Dict[int, str] = {}
        self._records: List[ImportedRecord] = []
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        filters = QHBoxLayout()
        filters.setSpacing(8)

        filters.addWidget(QLabel("Canal:"))
        self.channel_combo = QComboBox()
        self.channel_combo.currentIndexChanged.connect(self._emit_refresh)
        filters.addWidget(self.channel_combo)

        filters.addWidget(QLabel("Status:"))
        self.status_combo = QComboBox()
        self.status_combo.addItem("Todos", None)
        self.status_combo.addItem("Importado", "imported")
        self.status_combo.addItem("Duplicado", "duplicate")
        self.status_combo.addItem("Somente download", "downloaded_only")
        self.status_combo.addItem("Erro", "error")
        self.status_combo.currentIndexChanged.connect(self._emit_refresh)
        filters.addWidget(self.status_combo)

        filters.addWidget(QLabel("Buscar:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Filtrar por nome do arquivo...")
        self.search_edit.returnPressed.connect(self._emit_refresh)
        filters.addWidget(self.search_edit, 1)

        self.refresh_btn = QPushButton("Atualizar")
        self.refresh_btn.setObjectName("primaryButton")
        self.refresh_btn.clicked.connect(self._emit_refresh)
        filters.addWidget(self.refresh_btn)

        self.retry_errors_btn = QPushButton("Reprocessar erros")
        self.retry_errors_btn.setEnabled(False)
        self.retry_errors_btn.clicked.connect(self._emit_retry_errors)
        filters.addWidget(self.retry_errors_btn)

        layout.addLayout(filters)

        self.count_label = QLabel("0 registro(s) exibido(s).")
        layout.addWidget(self.count_label)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Canal", "ID", "Arquivo", "Tamanho", "Status", "Calibre ID", "Processado em"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        enable_cell_copy_menu(self.table)
        layout.addWidget(self.table, 1)

    def set_channels(self, channels: List[ChannelConfig]) -> None:
        self._channel_names = {c.channel_id: c.name for c in channels}
        current = self.channel_combo.currentData()
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        self.channel_combo.addItem("Todos os canais", None)
        for ch in channels:
            self.channel_combo.addItem(f"{ch.name} ({ch.channel_id})", ch.channel_id)
        idx = self.channel_combo.findData(current)
        self.channel_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_combo.blockSignals(False)

    def _emit_refresh(self) -> None:
        self.refresh_requested.emit(
            self.channel_combo.currentData(),
            self.status_combo.currentData(),
            self.search_edit.text().strip(),
        )

    def _emit_retry_errors(self) -> None:
        error_pairs = [
            (rec.channel_id, rec.message_id)
            for rec in self._records
            if rec.status == "error" and rec.channel_id != 0
        ]
        if error_pairs:
            self.retry_errors_requested.emit(error_pairs)

    def set_records(self, records: List[ImportedRecord]) -> None:
        self._records = list(records)
        self.table.setRowCount(len(records))
        for row, rec in enumerate(records):
            ch_name = self._channel_names.get(rec.channel_id)
            if not ch_name and rec.details and rec.details.startswith("Canal: "):
                ch_name = rec.details.split(" | ", 1)[0].removeprefix("Canal: ").strip()
            ch_name = ch_name or str(rec.channel_id)
            self.table.setItem(row, 0, QTableWidgetItem(ch_name))

            id_item = QTableWidgetItem(str(rec.message_id))
            id_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(row, 1, id_item)

            self.table.setItem(row, 2, QTableWidgetItem(rec.filename))

            sz_item = QTableWidgetItem(format_bytes(rec.file_size))
            sz_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            self.table.setItem(row, 3, sz_item)

            label, color = _STATUS_DISPLAY.get(rec.status, (rec.status, "#cdd6f4"))
            st_item = QTableWidgetItem(label)
            st_item.setForeground(QColor(color))
            self.table.setItem(row, 4, st_item)

            cal_text = str(rec.calibre_id) if rec.calibre_id is not None else "—"
            self.table.setItem(row, 5, QTableWidgetItem(cal_text))

            ts = rec.processed_at.replace("T", " ")[:19] if rec.processed_at else ""
            self.table.setItem(row, 6, QTableWidgetItem(ts))

        error_count = sum(
            1 for r in records if r.status == "error" and r.channel_id != 0
        )
        self.retry_errors_btn.setEnabled(error_count > 0)
        self.retry_errors_btn.setText(
            f"Reprocessar erros ({error_count})" if error_count > 0 else "Reprocessar erros"
        )
        self.count_label.setText(f"{len(records)} registro(s) exibido(s).")

    def current_filters(self) -> tuple[Optional[int], Optional[str], str]:
        return (
            self.channel_combo.currentData(),
            self.status_combo.currentData(),
            self.search_edit.text().strip(),
        )
