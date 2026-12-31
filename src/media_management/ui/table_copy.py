"""Filtro global para menu de contexto (botão direito) de cópia em qualquer tabela PyQt6."""

from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QMenu, QTableView, QWidget


class TableCopyEventFilter(QObject):
    """Adiciona menu 'Copiar valor da célula' e 'Copiar linha' a qualquer QTableView/QTableWidget."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # type: ignore[override]
        if event.type() != QEvent.Type.ContextMenu or not isinstance(event, QContextMenuEvent):
            return False

        table = self._find_table(obj)
        if table is None:
            return False

        model = table.model()
        if model is None:
            return False

        # Coordenadas no viewport da tabela
        vp = table.viewport()
        pos_in_vp = vp.mapFromGlobal(event.globalPos()) if vp is not None else event.pos()
        index = table.indexAt(pos_in_vp)
        if not index.isValid():
            return False

        cell_text = str(index.data() or "")
        row = index.row()
        col_count = model.columnCount()
        row_values = [str(model.index(row, c).data() or "") for c in range(col_count)]
        row_text = "\t".join(row_values)

        menu = QMenu(table)
        act_cell = menu.addAction("Copiar valor da célula")
        act_row = menu.addAction("Copiar linha inteira")
        act_cell.setEnabled(bool(cell_text))
        act_row.setEnabled(any(row_values))

        chosen = menu.exec(event.globalPos())
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            if chosen is act_cell:
                clipboard.setText(cell_text)
            elif chosen is act_row:
                clipboard.setText(row_text)
        return True

    @staticmethod
    def _find_table(obj: QObject) -> Optional[QTableView]:
        cur: Optional[QObject] = obj
        while cur is not None:
            if isinstance(cur, QTableView):
                return cur
            if isinstance(cur, QWidget) and isinstance(cur.parentWidget(), QTableView):
                return cur.parentWidget()  # type: ignore[return-value]
            if isinstance(cur, QAbstractItemView):
                break
            cur = cur.parent()
        return None


def install_table_copy_filter(app: QApplication) -> TableCopyEventFilter:
    """Instala o filtro global de cópia em tabelas na instância ``QApplication``."""
    existing = getattr(app, "_media_table_copy_filter", None)
    if isinstance(existing, TableCopyEventFilter):
        return existing
    flt = TableCopyEventFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_media_table_copy_filter", flt)
    return flt


__all__ = ["TableCopyEventFilter", "install_table_copy_filter"]
