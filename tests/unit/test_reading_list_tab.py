"""Testes da aba 'Em Andamento' (ReadingListPanel)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QApplication

from media_management.database import UnifiedDatabase
from media_management.ui.finder_tabs.reading_list_tab import ReadingListPanel


def _wait_sync(panel: ReadingListPanel, app: QApplication) -> None:
    if panel._sync_worker is not None:
        panel._sync_worker.wait(5000)
        app.processEvents()


def _wait_mark(panel: ReadingListPanel, app: QApplication) -> None:
    if panel._mark_worker is not None:
        panel._mark_worker.wait(5000)
        app.processEvents()


def test_reading_list_sync_numeric_sort_mark_and_unmark(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    saga = tmp_path / "Vingadores Hickman"
    saga.mkdir()
    (saga / "L_Vingadores #01.cbr").write_bytes(b"1")
    (saga / "Vingadores #10.cbr").write_bytes(b"10")
    (saga / "Vingadores #02.cbr").write_bytes(b"2")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        panel = ReadingListPanel(db)
        panel._folders = [str(saga)]
        panel.folders_list.addItem(str(saga))
        panel.folders_list.setCurrentRow(0)  # dispara cache + sync em background
        _wait_sync(panel, app)

        assert "L_Vingadores #01.cbr" in db.finder.get_read_files(str(saga))
        indexed_cnt = db.finder._conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
        assert int(indexed_cnt) == 3

        # Ordem numérica real: #01, #02, #10
        names = [panel.table.item(r, 1).text() for r in range(panel.table.rowCount())]
        assert names == ["L_Vingadores #01.cbr", "Vingadores #02.cbr", "Vingadores #10.cbr"]
        assert panel.progress_bar.value() == 1

        # Sem selecionar linha na tabela: ponteiro marca #02 (próximo não lido) -> #10
        panel.table.clearSelection()
        panel._mark_selected_read()
        _wait_mark(panel, app)
        assert (saga / "L_Vingadores #02.cbr").exists()
        assert not (saga / "Vingadores #02.cbr").exists()
        assert panel.progress_bar.value() == 2
        assert panel.table.currentRow() == 2

        # Marca #10 (último não lido) -> botão Marcar desabilita
        panel._mark_selected_read()
        _wait_mark(panel, app)
        assert (saga / "L_Vingadores #10.cbr").exists()
        assert panel.progress_bar.value() == 3
        assert panel.btn_mark.isEnabled() is False

        # Cancelar confirmação -> mantém #10 como lido
        from unittest.mock import patch
        from PyQt6.QtWidgets import QMessageBox

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            panel._unmark_selected()
        assert (saga / "L_Vingadores #10.cbr").exists()
        assert panel.progress_bar.value() == 3

        # Confirmar desmarcação sem selecionar linha: ponteiro volta de #10 -> #02
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            panel._unmark_selected()
            _wait_mark(panel, app)
        assert (saga / "Vingadores #10.cbr").exists()
        assert panel.progress_bar.value() == 2
        assert panel.btn_mark.isEnabled() is True
        assert panel.table.currentRow() == 2

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            panel._unmark_selected()
            _wait_mark(panel, app)
        assert (saga / "Vingadores #02.cbr").exists()
        assert panel.progress_bar.value() == 1
        assert panel.table.currentRow() == 1
        panel.close()


def test_reading_list_remove_folder_keeps_remaining_folder_visible(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    folder_a = tmp_path / "Saga A"
    folder_b = tmp_path / "Saga B"
    folder_a.mkdir()
    folder_b.mkdir()
    (folder_a / "A #01.cbr").write_bytes(b"a1")
    (folder_b / "B #01.cbr").write_bytes(b"b1")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        panel = ReadingListPanel(db)
        panel.add_folder_path(str(folder_a))
        _wait_sync(panel, app)
        panel.add_folder_path(str(folder_b))
        _wait_sync(panel, app)
        assert panel.folders_list.currentRow() == 1
        assert [panel.table.item(r, 1).text() for r in range(panel.table.rowCount())] == ["B #01.cbr"]

        # Remove a segunda pasta: a tabela deve manter o conteúdo da primeira
        panel._remove_folder()
        _wait_sync(panel, app)
        assert panel.folders_list.count() == 1
        assert panel.folders_list.currentRow() == 0
        assert [panel.table.item(r, 1).text() for r in range(panel.table.rowCount())] == ["A #01.cbr"]

        # Remove a última pasta: limpa tabela e progresso
        panel._remove_folder()
        _wait_sync(panel, app)
        assert panel.folders_list.count() == 0
        assert panel.table.rowCount() == 0
        assert panel.progress_bar.value() == 0
        panel.close()

