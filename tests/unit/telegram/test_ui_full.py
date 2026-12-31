"""Testes abrangentes (offscreen) para todas as abas, diálogos, workers e MainWindow."""

import datetime

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox

from media_management.telegram.config import AppConfig, ChannelConfig, ConfigRepository
from media_management.telegram.database import ImportedRecord
from media_management.telegram.telegram_service import DownloadSummary, ScannedFileItem
from media_management.ui.telegram_tabs.channels_tab import AddChannelDialog, ChannelConfigDialog, ChannelsTab
from media_management.ui.telegram_tabs.download_tab import DownloadTab
from media_management.ui.telegram_tabs.history_tab import HistoryTab
from media_management.ui.telegram_tabs.main_window import MainWindow
from media_management.ui.telegram_tabs.scan_tab import ScanTab
from media_management.ui.telegram_tabs.settings_tab import SettingsTab
from media_management.ui.telegram_tabs.styles import APP_STYLESHEET
from media_management.ui.telegram_tabs.workers import (
    GetLatestMessageIdWorker,
    ImportSelectedWorker,
    IncrementalDownloadWorker,
    ListChannelsWorker,
    MultiChannelIncrementalWorker,
    ScanDateRangeWorker,
    SyncPeriodWorker,
)


_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def test_styles_and_history_tab():
    _ensure_app()
    assert "QMainWindow" in APP_STYLESHEET

    tab = HistoryTab()
    ch = ChannelConfig(channel_id=-1001, name="Livros", download_path="D:/L")
    tab.set_channels([ch])
    tab.set_records(
        [
            ImportedRecord(
                channel_id=-1001,
                message_id=10,
                filename="Duna.epub",
                file_size=2048,
                message_date="",
                status="imported",
                calibre_id=42,
                processed_at="2026-12-28T10:00:00",
            ),
            ImportedRecord(
                channel_id=-1001,
                message_id=11,
                filename="Err.pdf",
                file_size=100,
                message_date="",
                status="error",
            ),
        ]
    )
    assert tab.table.rowCount() == 2
    assert "2 registro" in tab.count_label.text()
    assert tab.current_filters() == (None, None, "")
    emitted = []
    tab.refresh_requested.connect(lambda *a: emitted.append(a))
    tab.search_edit.setText("duna")
    tab._emit_refresh()
    assert emitted == [(None, None, "duna")]


def test_download_tab_and_live_channel_status(tmp_path):
    _ensure_app()
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "dl.db"),
        base_dir=str(tmp_path),
    )
    ch1 = ChannelConfig(
        channel_id=-1001,
        name="Livros",
        download_path=str(tmp_path / "l"),
        import_to_calibre=True,
        calibre_library_path=str(tmp_path / "cal"),
    )
    ch2 = ChannelConfig(
        channel_id=-1002,
        name="Filmes",
        download_path=str(tmp_path / "f"),
        import_to_calibre=False,
        enabled=False,
    )
    tab = DownloadTab(cfg)
    tab.set_channels([ch1, ch2])
    assert len(tab.get_selected_channels()) == 1

    tab.channel_combo.setCurrentIndex(1)
    assert tab.get_selected_channels()[0].channel_id == -1001
    tab.channel_combo.setCurrentIndex(2)
    assert "(somente download)" in tab.calibre_label.text()

    tab.reset_channel_statuses([ch1])
    tab.update_channel_status(-1001, "Livros", "Baixando ID 10", 1, 1, 0, 0)
    tab.update_channel_status(-1009, "Extra", "Na fila", 2, 0, 0, 1)
    assert tab.channel_status_table.rowCount() == 2

    tab.set_busy(True, is_active_tab_task=True)
    tab.update_progress(5, 10, "50%")
    tab.show_summary(
        DownloadSummary(
            total_seen=10, downloaded=5, imported=3, duplicates=1, ignored=1, errors_count=0
        )
    )
    tab.set_busy(False)
    assert tab.stat_downloaded.text() == "5"
    assert tab.stat_imported.text() == "3"


def test_scan_tab_filters_selection_and_history_sync():
    _ensure_app()
    tab = ScanTab()
    ch = ChannelConfig(channel_id=-1001, name="Livros", download_path="D:/L")
    tab.set_channels([ch])
    assert tab.get_selected_channel().channel_id == -1001

    items = [
        ScannedFileItem(1, "01/12/2026 10:00", "", "a.epub", ".epub", 500, "pending", "Não importado", True),
        ScannedFileItem(2, "01/12/2026 10:00", "", "b.pdf", ".pdf", 2048, "downloaded_local", "Local", True),
        ScannedFileItem(3, "01/12/2026 10:00", "", "c.epub", ".epub", 3 * 1024 * 1024, "imported", "Ok", False),
        ScannedFileItem(4, "01/12/2026 10:00", "", "d.webp", ".webp", 0, "ignored", "Ignorado", False),
    ]
    tab.set_results(items)
    assert tab.table.rowCount() == 4
    assert len(tab._selected_ids) == 2

    # Testa filtros
    for mode in ("pending", "downloaded_local", "imported_or_dup", "ignored", "all"):
        idx = tab.filter_combo.findData(mode)
        tab.filter_combo.setCurrentIndex(idx)

    # Toggle checkbox e botões de seleção
    tab.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert 1 not in tab._selected_ids
    tab._select_all_pending()
    assert tab._selected_ids == {1, 2}
    tab._clear_selection()
    assert tab._selected_ids == set()

    # Sinais
    scans = []
    syncs = []
    tab.scan_requested.connect(lambda *a: scans.append(a))
    tab.sync_period_requested.connect(lambda *a: syncs.append(a))
    tab._on_scan_clicked()
    tab._on_sync_clicked()
    assert len(scans) == 1 and len(syncs) == 1

    tab.set_busy(True, is_active_tab_task=True)
    tab.update_progress(2, 4, "2/4")
    tab.set_busy(False)

    tab.mark_imported_ids_from_history(
        {
            1: ImportedRecord(1, "a.epub", 500, "", "imported"),
            2: ImportedRecord(2, "b.pdf", 2048, "", "duplicate"),
        }
    )
    assert tab._items[0].status == "imported"
    assert tab._items[1].status == "duplicate"


def test_settings_tab_and_channels_dialogs(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)

    cfg = AppConfig(
        api_id=123,
        api_hash="abc",
        database_file=str(tmp_path / "x.db"),
        base_dir=str(tmp_path),
    )
    st = SettingsTab(cfg)
    st._toggle_api_hash_visibility(True)
    saved = []
    st.config_saved.connect(saved.append)
    st._on_save_clicked()
    assert len(saved) == 1

    st.api_id_edit.setText("not_an_int")
    st._on_save_clicked()
    assert len(saved) == 1

    # ChannelConfigDialog
    ch = ChannelConfig(
        channel_id=-1001,
        name="Canal X",
        download_path=str(tmp_path),
        allowed_extensions=[".epub", ".kfx"],
        import_to_calibre=True,
        calibre_library_path=str(tmp_path / "cal"),
    )
    dlg = ChannelConfigDialog(ch)
    dlg._set_category("Legendas", True)
    dlg._set_category("Legendas", False)
    dlg._toggle_calibre_fields(False)
    dlg._toggle_calibre_fields(True)
    built = dlg.build_channel_config()
    assert ".kfx" in built.allowed_extensions_set
    dlg.custom_ext_edit.setText(".kepub")
    assert ".kepub" in dlg._collect_extensions()

    # AddChannelDialog
    add_dlg = AddChannelDialog(
        [
            {"channel_id": -1001, "name": "Canal X", "username": "cx", "is_broadcast": True},
            {"channel_id": -1002, "name": "Filmes HD", "username": "fhd", "is_broadcast": False},
        ],
        already_added_ids={-1001},
    )
    add_dlg.search_edit.setText("filmes")
    assert add_dlg.table.rowCount() == 1
    add_dlg.table.selectRow(0)
    add_dlg._on_add_clicked()
    assert add_dlg.selected_channel["channel_id"] == -1002

    # ChannelsTab
    ctab = ChannelsTab(cfg)
    ctab.set_channels([ch], cfg)
    ctab.table.selectRow(0)
    assert ctab._selected_channel().channel_id == -1001
    ctab.set_busy(True)
    ctab.set_busy(False)
    deleted = []
    ctab.channel_deleted.connect(deleted.append)
    ctab._on_delete_clicked()
    assert deleted == [-1001]


def test_main_window_lifecycle_and_workers(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **kw: QMessageBox.StandardButton.Ok)

    cfg_path = tmp_path / "config.ini"
    repo = ConfigRepository(str(cfg_path))
    repo.save(
        AppConfig(
            api_id=12345,
            api_hash="secret",
            database_file=str(tmp_path / "mw.db"),
            auto_check_enabled=False,
            auto_check_interval_minutes=10,
            minimize_to_tray=False,
            base_dir=str(tmp_path),
        )
    )

    mw = MainWindow(repo)
    mw.append_log("linha1\nlinha2")
    mw._copy_log()
    mw._clear_log()
    assert mw.log_output.toPlainText() == ""

    # Salva e recarrega canal
    ch = ChannelConfig(
        channel_id=-1005,
        name="Canal Teste",
        download_path=str(tmp_path / "dl"),
        import_to_calibre=False,
    )
    mw._on_channel_saved(ch)
    assert mw.scan_tab.channel_combo.count() >= 1
    mw._on_config_saved(mw.config)
    mw._on_config_reload()
    mw._on_tray_auto_check_toggled(True)
    assert mw.config.auto_check_enabled is True
    mw._on_tray_auto_check_toggled(False)

    # Finalização e eventos
    mw._on_download_finished(DownloadSummary(downloaded=1, imported=1))
    mw._on_scan_finished([])
    mw._on_selective_import_finished(DownloadSummary(imported=1))
    mw._on_channel_deleted(-1005)
    mw._quit_app()

    # Instanciação dos workers
    cfg = repo.load()
    d = datetime.date(2026, 12, 1)
    assert IncrementalDownloadWorker(cfg) is not None
    assert ScanDateRangeWorker(cfg, d, d) is not None
    assert ImportSelectedWorker(cfg, [1, 2]) is not None
    assert SyncPeriodWorker(cfg, d, d) is not None
    assert ListChannelsWorker(cfg) is not None
    assert GetLatestMessageIdWorker(cfg, {"channel_id": -1001, "name": "A"}) is not None
    assert MultiChannelIncrementalWorker(cfg, [ch]) is not None
