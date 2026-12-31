"""Testes para src.ui.table_utils (copiar célula/linha em qualquer tabela)."""

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtWidgets import QApplication, QMenu, QTableWidget, QTableWidgetItem

from media_management.ui.telegram_tabs.table_utils import (
    _show_copy_menu,
    copy_cell_text,
    copy_row_text,
    enable_cell_copy_menu,
)

_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def test_copy_cell_and_row_and_context_menu(monkeypatch):
    app = _ensure_app()
    table = QTableWidget(1, 3)
    table.setItem(0, 0, QTableWidgetItem("Canal A"))
    table.setItem(0, 1, QTableWidgetItem("12345"))
    table.setItem(0, 2, QTableWidgetItem("Duna.epub"))

    enable_cell_copy_menu(table)
    assert table.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu

    assert copy_cell_text(table, 0, 2) == "Duna.epub"
    assert app.clipboard().text() == "Duna.epub"

    assert copy_row_text(table, 0) == "Canal A\t12345\tDuna.epub"
    assert app.clipboard().text() == "Canal A\t12345\tDuna.epub"

    # Testa abertura do menu de contexto
    shown = []
    monkeypatch.setattr(QMenu, "exec", lambda self, pos: shown.append(len(self.actions())))
    table.resize(400, 200)
    pos = table.visualItemRect(table.item(0, 0)).center()
    _show_copy_menu(table, pos)
    assert shown == [2]

    # Posição vazia não abre menu
    _show_copy_menu(table, QPoint(399, 199))
    assert shown == [2]
