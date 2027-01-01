"""Testes da aba 'Em Andamento' (ReadingListPanel)."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtWidgets import QApplication

from media_management.database import UnifiedDatabase
from media_management.ui.finder_tabs.reading_list_tab import ReadingListPanel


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
        panel.folders_list.setCurrentRow(0)  # já sincroniza automaticamente

        assert "L_Vingadores #01.cbr" in db.finder.get_read_files(str(saga))
        indexed_cnt = db.finder._conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
        assert int(indexed_cnt) == 3

        # Ordem numérica real: #01, #02, #10
        names = [panel.table.item(r, 1).text() for r in range(panel.table.rowCount())]
        assert names == ["L_Vingadores #01.cbr", "Vingadores #02.cbr", "Vingadores #10.cbr"]
        assert panel.progress_bar.value() == 1

        # Marca #02 como lido -> adiciona L_ e atualiza DB
        panel.table.selectRow(1)
        panel._mark_selected_read()
        assert (saga / "L_Vingadores #02.cbr").exists()
        assert not (saga / "Vingadores #02.cbr").exists()
        assert panel.progress_bar.value() == 2

        # Desmarca #02 -> remove L_ e apaga do read_files
        panel.table.selectRow(1)
        panel._unmark_selected()
        assert (saga / "Vingadores #02.cbr").exists()
        assert panel.progress_bar.value() == 1
        panel.close()
