"""Testes extras para elevar a cobertura global para >= 90%."""

import asyncio
import datetime
import os
import threading
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QSystemTrayIcon

from media_management.telegram.calibre_service import CalibreImportResult
from media_management.telegram.config import AppConfig, ChannelConfig, ConfigRepository
from media_management.telegram.database import StateDatabase
from media_management.telegram.telegram_service import DownloadSummary, TelegramService
from media_management.ui.telegram_tabs.channels_tab import AddChannelDialog, ChannelConfigDialog, ChannelsTab
from media_management.ui.telegram_tabs.main_window import MainWindow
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


def test_workers_run_all_paths(tmp_path, monkeypatch):
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "w.db"),
        base_dir=str(tmp_path),
    )
    d = datetime.date(2026, 12, 1)
    ch = ChannelConfig(channel_id=-1001, name="C", download_path=str(tmp_path))

    class _FakeSvc:
        async def download_incremental(self, cancel_event=None):
            return DownloadSummary(downloaded=1)

        async def scan_by_date_range(self, *a, **kw):
            return []

        async def import_selected_messages(self, *a, **kw):
            return DownloadSummary(imported=1)

        async def sync_period_missing(self, *a, **kw):
            return [], DownloadSummary(imported=2)

        async def list_subscribed_channels(self, *a, **kw):
            return [{"channel_id": -1001, "name": "C"}]

        async def get_latest_message_id(self, *a, **kw):
            return 77

        async def download_channels_round_robin(self, *a, **kw):
            return DownloadSummary(downloaded=3)

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _FakeSvc())

    for worker in (
        IncrementalDownloadWorker(cfg),
        ScanDateRangeWorker(cfg, d, d),
        ImportSelectedWorker(cfg, [1]),
        SyncPeriodWorker(cfg, d, d),
        ListChannelsWorker(cfg),
        GetLatestMessageIdWorker(cfg, {"channel_id": -1001, "name": "C"}),
        MultiChannelIncrementalWorker(cfg, [ch]),
    ):
        worker.run()
        worker.request_cancel()

    # Caminho de erro
    class _ErrSvc:
        async def download_incremental(self, cancel_event=None):
            raise RuntimeError("boom")

        async def scan_by_date_range(self, *a, **kw):
            raise RuntimeError("boom")

        async def import_selected_messages(self, *a, **kw):
            raise RuntimeError("boom")

        async def sync_period_missing(self, *a, **kw):
            raise RuntimeError("boom")

        async def list_subscribed_channels(self, *a, **kw):
            raise RuntimeError("boom")

        async def get_latest_message_id(self, *a, **kw):
            raise RuntimeError("boom")

        async def download_channels_round_robin(self, *a, **kw):
            raise RuntimeError("boom")

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _ErrSvc())
    errs = []
    for worker in (
        IncrementalDownloadWorker(cfg),
        ScanDateRangeWorker(cfg, d, d),
        ImportSelectedWorker(cfg, [1]),
        SyncPeriodWorker(cfg, d, d),
        ListChannelsWorker(cfg),
        GetLatestMessageIdWorker(cfg, {"channel_id": -1001, "name": "C"}),
        MultiChannelIncrementalWorker(cfg, [ch]),
    ):
        worker.error_occurred.connect(errs.append)
        worker.run()
    assert len(errs) == 7

    # Caminho CancelledError
    class _CancelSvc:
        async def download_incremental(self, cancel_event=None):
            raise asyncio.CancelledError()

        async def scan_by_date_range(self, *a, **kw):
            raise asyncio.CancelledError()

        async def import_selected_messages(self, *a, **kw):
            raise asyncio.CancelledError()

        async def sync_period_missing(self, *a, **kw):
            raise asyncio.CancelledError()

        async def list_subscribed_channels(self, *a, **kw):
            raise asyncio.CancelledError()

        async def get_latest_message_id(self, *a, **kw):
            raise asyncio.CancelledError()

        async def download_channels_round_robin(self, *a, **kw):
            raise asyncio.CancelledError()

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _CancelSvc())
    for worker in (
        IncrementalDownloadWorker(cfg),
        ScanDateRangeWorker(cfg, d, d),
        ImportSelectedWorker(cfg, [1]),
        SyncPeriodWorker(cfg, d, d),
        ListChannelsWorker(cfg),
        GetLatestMessageIdWorker(cfg, {"channel_id": -1001, "name": "C"}),
        MultiChannelIncrementalWorker(cfg, [ch]),
    ):
        worker.run()


def test_main_window_actions_tray_and_workers(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    monkeypatch.setattr(QSystemTrayIcon, "supportsMessages", staticmethod(lambda: True))

    cfg_path = tmp_path / "config.ini"
    repo = ConfigRepository(str(cfg_path))
    repo.save(
        AppConfig(
            api_id=12345,
            api_hash="secret",
            database_file=str(tmp_path / "mw2.db"),
            auto_check_enabled=True,
            auto_check_interval_minutes=5,
            minimize_to_tray=True,
            base_dir=str(tmp_path),
        )
    )
    mw = MainWindow(repo)
    mw._update_tray_tooltip()
    mw._notify("T", "M")
    mw._minimize_to_tray()
    mw._restore_from_tray()

    # Worker fake que não abre thread real
    class _StubWorker:
        def __init__(self, *a, **kw):
            self.log_emitted = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.progress_updated = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished_summary = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished_items = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.items_ready = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.channels_loaded = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.latest_id_loaded = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.channel_status_updated = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.error_occurred = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.started = False
            self.cancelled = False

        def start(self):
            self.started = True

        def request_cancel(self):
            self.cancelled = True

        def isRunning(self):
            return True

        def wait(self, ms=0):
            return True

        def terminate(self):
            pass

        def deleteLater(self):
            pass

    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.MultiChannelIncrementalWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.ScanDateRangeWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.SyncPeriodWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.ImportSelectedWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.ListChannelsWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.GetLatestMessageIdWorker", _StubWorker)

    # Cria canal ativo
    ch = ChannelConfig(channel_id=-1001, name="A", download_path=str(tmp_path), import_to_calibre=False)
    mw._on_channel_saved(ch)

    d1 = datetime.date(2026, 12, 1)
    d2 = datetime.date(2026, 12, 10)

    # Dispara cada ação e limpa worker
    mw._start_incremental_download()
    mw._on_auto_check_tick()  # deve pular pois há worker ativo
    mw._stop_active_worker()
    mw._cleanup_worker()

    mw._start_scan(d2, d1, False)  # datas invertidas
    mw._start_scan(d1, d2, False)
    mw._cleanup_worker()

    mw._start_sync_period(d2, d1, False)
    mw._start_sync_period(d1, d2, False)
    mw._cleanup_worker()

    mw._start_selective_import([1, 2])
    mw._cleanup_worker()

    mw._start_fetch_channels()
    mw._cleanup_worker()

    mw._start_fetch_latest_id({"channel_id": -1002, "name": "B"})
    mw._cleanup_worker()

    mw._trigger_background_check(from_timer=True)
    mw._on_worker_error("err")
    mw._cleanup_worker()

    # Validação de config inválida
    mw.config.api_id = 0
    assert mw._validate_current_config() is False
    mw.config.api_id = 12345

    # closeEvent com minimize_to_tray=True e depois _quit_app com worker ativo
    class _FakeEv:
        def __init__(self):
            self.ignored = False
            self.accepted = False

        def ignore(self):
            self.ignored = True

        def accept(self):
            self.accepted = True

    ev1 = _FakeEv()
    mw.closeEvent(ev1)
    assert ev1.ignored is True

    mw._active_worker = _StubWorker()
    mw._force_quit = True
    ev2 = _FakeEv()
    mw.closeEvent(ev2)
    assert ev2.accepted is True


def test_channels_tab_dialogs_and_telegram_error_branches(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(tmp_path))

    ch = ChannelConfig(
        channel_id=-1001,
        name="C",
        download_path=str(tmp_path),
        import_to_calibre=True,
        calibre_library_path=str(tmp_path),
    )
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        download_path=str(tmp_path / "dl"),
        database_file=str(tmp_path / "c.db"),
        base_dir=str(tmp_path),
    )

    # Validações de ChannelConfigDialog
    dlg = ChannelConfigDialog(ch)
    dlg._browse_folder(dlg.download_path_edit, "Pasta")
    dlg._set_category("E-books", False)
    dlg.custom_ext_edit.setText("")
    for cb in dlg._ext_checkboxes.values():
        cb.setChecked(False)
    dlg._on_accept()  # sem extensões
    dlg._set_category("E-books", True)
    dlg.download_path_edit.setText("")
    dlg._on_accept()  # sem pasta
    dlg.download_path_edit.setText(str(tmp_path))
    dlg.calibre_path_edit.setText("")
    dlg._on_accept()  # sem biblioteca calibre
    dlg.calibre_path_edit.setText(str(tmp_path))
    dlg._on_accept()

    # ChannelsTab ações sem seleção e com seleção
    ctab = ChannelsTab(cfg)
    ctab._on_edit_clicked()
    ctab._on_open_folder_clicked()
    ctab._on_delete_clicked()
    ctab.set_channels([ch], cfg)
    ctab.table.selectRow(0)
    monkeypatch.setattr("os.startfile", lambda p: None, raising=False)
    ctab._on_open_folder_clicked()

    # open_add_dialog e open_config_dialog_for_new_channel
    monkeypatch.setattr(AddChannelDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    monkeypatch.setattr(ChannelConfigDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    orig_init = AddChannelDialog.__init__

    def fake_add_init(self, *a, **kw):
        orig_init(self, *a, **kw)
        self.selected_channel = {"channel_id": -1009, "name": "Novo", "username": "n"}

    monkeypatch.setattr(AddChannelDialog, "__init__", fake_add_init)
    emitted_new = []
    ctab.new_channel_selected.connect(emitted_new.append)
    ctab.open_add_dialog([{"channel_id": -1009, "name": "Novo", "username": "n", "is_broadcast": True}])
    assert len(emitted_new) == 1
    ctab.open_config_dialog_for_new_channel({"channel_id": -1009, "name": "Novo", "username": "n"}, 123)

    # Extra TelegramService error branches (espaco insuficiente + cancel)
    svc = TelegramService(cfg, log_callback=lambda _: None)
    monkeypatch.setattr(
        "media_management.telegram.telegram_service.has_enough_disk_space", lambda *a, **kw: (False, 10)
    )
    s = DownloadSummary()
    fake_msg = SimpleNamespace(id=5, date=None)
    asyncio.run(svc._download_and_process_message(fake_msg, "big.mkv", 10**9, s, True))
    assert s.errors_count == 1

    # Round-Robin: canal vazio, canal com erro de entidade, ignorado e espaço insuficiente
    monkeypatch.setattr(
        "media_management.telegram.telegram_service.has_enough_disk_space", lambda *a, **kw: (True, 10**9)
    )
    assert asyncio.run(svc.download_channels_round_robin([])).downloaded == 0

    class _RRClient:
        async def start(self):
            pass

        async def disconnect(self):
            pass

        async def get_entity(self, cid):
            if cid == -999:
                raise RuntimeError("no access")
            return cid

        async def iter_messages(self, entity, offset_id=0, reverse=True):
            yield SimpleNamespace(
                id=1,
                date=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc),
                media=None,
            )
            yield SimpleNamespace(
                id=2,
                date=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc),
                media=SimpleNamespace(
                    document=SimpleNamespace(
                        attributes=[SimpleNamespace(file_name="x.webp")], size=10
                    )
                ),
            )

    monkeypatch.setattr(svc, "_create_client", lambda: _RRClient())
    rr_sum = asyncio.run(
        svc.download_channels_round_robin(
            [
                ChannelConfig(channel_id=-999, name="Bad", download_path=str(tmp_path)),
                ChannelConfig(
                    channel_id=-1001,
                    name="Good",
                    download_path=str(tmp_path),
                    allowed_extensions=[".epub"],
                    import_to_calibre=False,
                ),
            ]
        )
    )
    assert rr_sum.errors_count == 1
    assert rr_sum.ignored == 1

    # Caminho de erro e cancelamento em download_incremental, scan_by_date_range, import_selected
    class _FailClient:
        async def start(self):
            raise RuntimeError("conn fail")

        async def disconnect(self):
            pass

    monkeypatch.setattr(svc, "_create_client", lambda: _FailClient())
    assert asyncio.run(svc.download_incremental()).errors_count == 1
    assert asyncio.run(svc.import_selected_messages([1])).errors_count == 1
    with pytest.raises(RuntimeError):
        asyncio.run(
            svc.scan_by_date_range(
                datetime.date(2026, 12, 1), datetime.date(2026, 12, 2), False
            )
        )
    assert asyncio.run(svc.download_channels_round_robin([ch])).errors_count == 1

    class _CancelClient:
        async def start(self):
            raise asyncio.CancelledError()

        async def disconnect(self):
            pass

    monkeypatch.setattr(svc, "_create_client", lambda: _CancelClient())
    assert asyncio.run(svc.download_incremental()).cancelled is True
    assert asyncio.run(svc.import_selected_messages([1])).cancelled is True
    assert (
        asyncio.run(
            svc.scan_by_date_range(
                datetime.date(2026, 12, 1), datetime.date(2026, 12, 2), False
            )
        )
        == []
    )
    assert asyncio.run(svc.download_channels_round_robin([ch])).cancelled is True
    assert asyncio.run(svc.list_subscribed_channels()) == []
    assert asyncio.run(svc.get_latest_message_id(-1001)) == 1
