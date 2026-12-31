"""Testes para busca global em todos os canais, download de resultados e SearchTab."""

import asyncio
import datetime
import os
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from media_management.telegram.config import AppConfig
from media_management.telegram.telegram_service import (
    DownloadSummary,
    GlobalSearchResult,
    TelegramService,
)
from media_management.ui.telegram_tabs.search_tab import SearchTab
from media_management.ui.telegram_tabs.workers import DownloadSearchResultsWorker, GlobalSearchWorker

_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


class _FakeDoc:
    def __init__(self, filename: str, size: int = 128) -> None:
        self.attributes = [SimpleNamespace(file_name=filename)]
        self.size = size


class _FakeMessage:
    def __init__(
        self,
        msg_id: int,
        filename: str,
        size: int = 128,
        chat_id: int = -1001,
        chat_title: str = "Canal A",
        is_channel: bool = True,
    ) -> None:
        self.id = msg_id
        self.date = datetime.datetime(2026, 12, 20, 12, 0, tzinfo=datetime.timezone.utc)
        self.media = SimpleNamespace(document=_FakeDoc(filename, size=size))
        self.chat_id = chat_id
        self.chat = SimpleNamespace(id=chat_id, title=chat_title)
        self.is_channel = is_channel
        self.is_group = False

    async def download_media(self, file: str, progress_callback=None):
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(file, "wb") as fh:
            fh.write(b"data")
        if progress_callback:
            progress_callback(4, 4)
        return file


class _FakeSearchClient:
    def __init__(self, all_messages, messages_by_ch):
        self._all_messages = all_messages
        self._messages_by_ch = messages_by_ch

    async def start(self):
        pass

    async def disconnect(self):
        pass

    async def get_entity(self, cid):
        return cid

    async def iter_messages(self, entity, search=None, filter=None, limit=30):
        # entity=None simula messages.searchGlobal
        source = self._all_messages if entity is None else self._messages_by_ch.get(entity, [])
        for m in source[:limit]:
            yield m

    async def get_messages(self, entity, ids=None):
        if isinstance(ids, list):
            by_id = {m.id: m for m in self._messages_by_ch.get(entity, [])}
            return [by_id.get(i) for i in ids]
        for m in self._messages_by_ch.get(entity, []):
            if m.id == ids:
                return m
        return None


def test_search_files_across_channels_and_download(tmp_path, monkeypatch):
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "gs.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        base_dir=str(tmp_path),
    )
    m1 = _FakeMessage(10, "Duna - Frank Herbert.epub", 4, -1001, "Canal A", True)
    m2 = _FakeMessage(11, "Outro Livro.epub", 4, -1001, "Canal A", True)
    m3 = _FakeMessage(20, "Duna Parte 2.mkv", 4, -1002, "Canal B", True)
    m_dm = _FakeMessage(30, "Duna DM.pdf", 4, 55, "DM", False)

    by_ch = {
        -1001: [m1, m2],
        -1002: [m3],
    }
    svc = TelegramService(cfg, log_callback=lambda _: None)
    monkeypatch.setattr(
        svc, "_create_client", lambda: _FakeSearchClient([m1, m2, m3, m_dm], by_ch)
    )

    assert asyncio.run(svc.search_files_across_channels("   ")) == []

    results = asyncio.run(svc.search_files_across_channels("duna", limit_per_channel=10))
    assert len(results) == 2
    assert {r.channel_id for r in results} == {-1001, -1002}

    dest_dir = str(tmp_path / "custom_dest")
    summary = asyncio.run(svc.download_search_results(results, dest_dir))
    assert summary.downloaded == 2
    assert summary.errors_count == 0
    assert os.path.exists(os.path.join(dest_dir, "Duna - Frank Herbert.epub"))
    assert os.path.exists(os.path.join(dest_dir, "Duna Parte 2.mkv"))

    # Confirma que os downloads da busca global foram registrados no histórico SQLite
    hist = svc.state.query_imported_files()
    assert len(hist) == 2
    assert all(r.source == "global_search" for r in hist)

    # Casos extras: lista vazia, espaço insuficiente e mensagem inexistente
    assert asyncio.run(svc.download_search_results([], dest_dir)).downloaded == 0
    monkeypatch.setattr("media_management.telegram.telegram_service.has_enough_disk_space", lambda *a, **kw: (False, 10))
    assert asyncio.run(svc.download_search_results([results[0]], dest_dir)).errors_count == 1
    monkeypatch.setattr("media_management.telegram.telegram_service.has_enough_disk_space", lambda *a, **kw: (True, 10**9))
    missing = GlobalSearchResult(-1001, "Canal A", 9999, "", "", "miss.epub", ".epub", 10)
    assert asyncio.run(svc.download_search_results([missing], dest_dir)).errors_count == 1

    # Cancelamento e erro durante busca global
    class _CancelSearchClient:
        async def start(self):
            raise asyncio.CancelledError()

        async def disconnect(self):
            pass

    monkeypatch.setattr(svc, "_create_client", lambda: _CancelSearchClient())
    assert asyncio.run(svc.search_files_across_channels("duna")) == []
    assert asyncio.run(svc.download_search_results([results[0]], dest_dir)).cancelled is True


def test_download_search_results_parallel_and_flood_fallback(tmp_path, monkeypatch):
    from telethon import errors

    logs: list[str] = []
    in_flight = 0
    peak = 0
    raised = False

    class _ParMsg:
        def __init__(self, msg_id: int, filename: str, flood: bool = False):
            self.id = msg_id
            self.flood = flood

        async def download_media(self, file: str, progress_callback=None):
            nonlocal in_flight, peak, raised
            in_flight += 1
            peak = max(peak, in_flight)
            try:
                await asyncio.sleep(0.04)
                if self.flood and not raised:
                    raised = True
                    raise errors.FloodWaitError(request=None, capture=0)
                os.makedirs(os.path.dirname(file), exist_ok=True)
                with open(file, "wb") as fh:
                    fh.write(b"ok")
                return file
            finally:
                in_flight -= 1

    m1 = _ParMsg(1, "a.epub", flood=False)
    m2 = _ParMsg(2, "b.epub", flood=True)
    m3 = _ParMsg(3, "c.epub", flood=False)

    class _Client:
        async def start(self):
            pass

        async def disconnect(self):
            pass

        async def get_entity(self, cid):
            return cid

        async def get_messages(self, entity, ids=None):
            return [m1, m2, m3]

    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "gs_par.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        max_concurrent_downloads=2,
        base_dir=str(tmp_path),
    )
    svc = TelegramService(cfg, log_callback=logs.append)
    monkeypatch.setattr(svc, "_create_client", lambda: _Client())
    monkeypatch.setattr(svc, "_cancellable_sleep", lambda *a, **kw: asyncio.sleep(0))

    items = [
        GlobalSearchResult(-1001, "C", 1, "", "", "a.epub", ".epub", 2),
        GlobalSearchResult(-1001, "C", 2, "", "", "b.epub", ".epub", 2),
        GlobalSearchResult(-1001, "C", 3, "", "", "c.epub", ".epub", 2),
    ]
    summary = asyncio.run(svc.download_search_results(items, str(tmp_path / "out")))
    assert summary.downloaded == 3
    assert peak == 2
    assert raised is True
    assert any("[AUTO-LIMIT]" in line for line in logs)


def test_search_tab_and_workers(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **kw: str(tmp_path))

    tab = SearchTab()
    tab.set_search_history(["duna", "matrix"])
    assert tab.query_combo.count() == 2
    assert tab.query_combo.itemText(0) == "duna"
    tab.query_combo.setCurrentText("")
    tab._on_search_clicked()  # query vazia
    tab._on_browse_dest()
    assert tab.dest_dir_edit.text() == str(tmp_path)

    r1 = GlobalSearchResult(-1001, "Canal A", 10, "20/12/2026 12:00", "2026-12-20T12:00:00", "Duna.epub", ".epub", 1000)
    r2 = GlobalSearchResult(-1002, "Canal B", 2, "21/12/2026 12:00", "2026-12-21T12:00:00", "Duna2.mkv", ".mkv", 5000)
    tab.set_results([r1, r2])
    assert tab.table.rowCount() == 2
    assert tab.download_btn.isEnabled() is False

    # Ordenação numérica por ID (2 antes de 10, não "10" antes de "2")
    tab.table.sortItems(2, Qt.SortOrder.AscendingOrder)
    assert tab.table.item(0, 2).text() == "2"
    assert tab.table.item(1, 2).text() == "10"

    # Ordenação numérica por Tamanho (5000 antes de 1000)
    tab.table.sortItems(6, Qt.SortOrder.DescendingOrder)
    assert tab.table.item(0, 4).text() == "Duna2.mkv"

    tab._select_all()
    assert tab.download_btn.isEnabled() is True
    tab.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
    assert len(tab._selected_keys) == 1

    emitted_dl = []
    tab.download_requested.connect(lambda items, dest: emitted_dl.append((items, dest)))
    tab._on_download_clicked()
    assert len(emitted_dl) == 1
    tab._download_check = True
    assert emitted_dl[0][0][0].message_id == 10

    tab._clear_selection()
    assert len(tab._selected_keys) == 0
    tab.set_busy(True, is_active_tab_task=True)
    tab.update_progress(1, 2, "1/2")
    tab.set_busy(False)

    # Workers
    cfg = AppConfig(api_id=1, api_hash="x", database_file=str(tmp_path / "gw.db"), base_dir=str(tmp_path))

    class _FakeSvc:
        async def search_files_across_channels(self, *a, **kw):
            return [r1]

        async def download_search_results(self, *a, **kw):
            return DownloadSummary(downloaded=1)

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _FakeSvc())
    w_search = GlobalSearchWorker(cfg, "duna", 10)
    got = []
    w_search.finished_results.connect(got.append)
    w_search.run()
    assert len(got[0]) == 1

    w_dl = DownloadSearchResultsWorker(cfg, [r1], str(tmp_path))
    sums = []
    w_dl.finished_summary.connect(sums.append)
    w_dl.run()
    assert sums[0].downloaded == 1

    # Caminho de erro e cancelamento dos workers
    class _ErrSvc:
        async def search_files_across_channels(self, *a, **kw):
            raise RuntimeError("boom")

        async def download_search_results(self, *a, **kw):
            raise RuntimeError("boom")

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _ErrSvc())
    w_search.run()
    w_dl.run()

    class _CancelSvc:
        async def search_files_across_channels(self, *a, **kw):
            raise asyncio.CancelledError()

        async def download_search_results(self, *a, **kw):
            raise asyncio.CancelledError()

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _CancelSvc())
    w_search.run()
    w_dl.run()


def test_main_window_global_search_and_retry_errors(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QSystemTrayIcon

    from media_management.telegram.config import ConfigRepository
    from media_management.ui.telegram_tabs.main_window import MainWindow

    _ensure_app()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))

    cfg_path = tmp_path / "config.ini"
    repo = ConfigRepository(str(cfg_path))
    repo.save(
        AppConfig(
            api_id=12345,
            api_hash="secret",
            database_file=str(tmp_path / "mw_s.db"),
            minimize_to_tray=False,
            base_dir=str(tmp_path),
        )
    )
    mw = MainWindow(repo)

    class _StubWorker:
        def __init__(self, *a, **kw):
            self.log_emitted = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.progress_updated = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished_results = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished_summary = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.error_occurred = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)

        def start(self):
            pass

        def set_paused(self, paused):
            pass

        def deleteLater(self):
            pass

    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.GlobalSearchWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.DownloadSearchResultsWorker", _StubWorker)
    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.ImportSelectedWorker", _StubWorker)

    mw._save_search_dest_dir(str(tmp_path / "out"))
    mw._start_global_search("duna", 10)
    mw._toggle_pause_active_worker(True)
    mw._cleanup_worker()

    r1 = GlobalSearchResult(-1001, "Canal A", 10, "20/12/2026 12:00", "", "Duna.epub", ".epub", 1000)
    mw._start_search_download([r1], str(tmp_path / "out"))
    mw._on_search_download_finished(DownloadSummary(downloaded=1))
    mw._cleanup_worker()

    mw._retry_history_errors([(-1001, 10)])
    mw._cleanup_worker()
    mw._quit_app()
