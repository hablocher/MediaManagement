"""Utilitários compartilhados para tabelas PyQt6 (ex.: copiar célula/linha com botão direito)."""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QMenu, QTableWidget


def copy_cell_text(table: QTableWidget, row: int, column: int) -> str:
    """Copia o texto da célula (row, column) para a área de transferência."""
    item = table.item(row, column)
    text = item.text() if item is not None else ""
    clipboard = QApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(text)
    return text


def copy_row_text(table: QTableWidget, row: int) -> str:
    """Copia todos os textos da linha separados por tabulação."""
    parts = []
    for col in range(table.columnCount()):
        item = table.item(row, col)
        val = item.text() if item is not None else ""
        if val:
            parts.append(val)
    text = "\t".join(parts)
    clipboard = QApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(text)
    return text


def _show_copy_menu(table: QTableWidget, pos: QPoint) -> None:
    item = table.itemAt(pos)
    if item is None:
        return
    row = item.row()
    col = item.column()

    menu = QMenu(table)
    copy_cell_action = QAction("Copiar célula", menu)
    copy_cell_action.triggered.connect(lambda: copy_cell_text(table, row, col))
    menu.addAction(copy_cell_action)

    copy_row_action = QAction("Copiar linha", menu)
    copy_row_action.triggered.connect(lambda: copy_row_text(table, row))
    menu.addAction(copy_row_action)

    viewport = table.viewport()
    global_pos = viewport.mapToGlobal(pos) if viewport is not None else table.mapToGlobal(pos)
    menu.exec(global_pos)


def enable_cell_copy_menu(table: QTableWidget) -> None:
    """Habilita menu de contexto (botão direito) para copiar célula ou linha."""
    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    table.customContextMenuRequested.connect(
        lambda pos, t=table: _show_copy_menu(t, pos)
    )
