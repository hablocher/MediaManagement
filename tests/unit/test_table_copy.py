"""Testes do filtro global de cópia em células de tabelas (botão direito)."""

from __future__ import annotations

from unittest.mock import patch

from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QApplication, QMenu, QTableWidget, QTableWidgetItem

from media_management.ui.table_copy import install_table_copy_filter


def test_table_copy_filter_is_idempotent_and_copies_cell() -> None:
    app = QApplication.instance() or QApplication([])
    flt1 = install_table_copy_filter(app)
    flt2 = install_table_copy_filter(app)
    assert flt1 is flt2

    tbl = QTableWidget(1, 2)
    tbl.setItem(0, 0, QTableWidgetItem("Valor A"))
    tbl.setItem(0, 1, QTableWidgetItem("Valor B"))
    tbl.resize(400, 120)
    tbl.show()
    app.processEvents()

    rect = tbl.visualRect(tbl.model().index(0, 1))
    local_pos = rect.center()
    global_pos = tbl.viewport().mapToGlobal(local_pos)
    ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, local_pos, global_pos)

    with patch.object(
        QMenu, "exec", lambda self, _pos: self.actions()[0]
    ):
        handled = flt1.eventFilter(tbl.viewport(), ev)
        assert handled is True
        assert app.clipboard().text() == "Valor B"

    tbl.close()
