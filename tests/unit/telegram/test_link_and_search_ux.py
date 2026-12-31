"""Testes para download por link t.me, filtro de extensão, status local e limpeza de buscas."""

import asyncio
import datetime
import os
from types import SimpleNamespace

from PyQt6.QtWidgets import QApplication, QMessageBox

from media_management.telegram.config import AppConfig
from media_management.telegram.telegram_service import (
    DownloadSummary,
    GlobalSearchResult,
    TelegramService,
    parse_telegram_message_link,
)
from media_management.ui.telegram_tabs.search_tab import SearchTab
from media_management.ui.telegram_tabs.workers import DownloadByLinkWorker

_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def test_parse_telegram_message_link():
    assert parse_telegram_message_link("https://t.me/c/2172964896/47624") == (
        -1002172964896,
        47624,
    )
    assert parse_telegram_message_link("t.me/c/123456/99") == (-100123456, 99)
    assert parse_telegram_message_link("https://t.me/canal_exemplo/42") == (
        "canal_exemplo",
        42,
    )
    assert parse_telegram_message_link("") is None
    assert parse_telegram_message_link("https://google.com") is None


def test_download_by_link_and_clear_history(tmp_path, monkeypatch):
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "lk.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        base_dir=str(tmp_path),
    )
    svc = TelegramService(cfg, log_callback=lambda _: None)

    # Link inválido
    assert asyncio.run(svc.download_by_link("invalid", str(tmp_path))).errors_count == 1

    # Clear search history
    svc.state.record_search_query("duna")
    assert svc.state.list_search_history() == ["duna"]
    svc.state.clear_search_history()
    assert svc.state.list_search_history() == []

    # Link válido
    msg = SimpleNamespace(
        id=47624,
        date=datetime.datetime(2026, 7, 27, 10, 38, tzinfo=datetime.timezone.utc),
        media=SimpleNamespace(
            document=SimpleNamespace(
                attributes=[SimpleNamespace(file_name="HQ.zip")], size=4
            )
        ),
    )

    async def fake_dl(file: str, progress_callback=None):
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(file, "wb") as fh:
            fh.write(b"1234")
        return file

    msg.download_media = fake_dl

    class _Client:
        async def start(self):
            pass

        async def disconnect(self):
            pass

        async def get_entity(self, peer):
            return SimpleNamespace(id=2172964896, title="Packs")

        async def get_messages(self, entity, ids=None):
            return msg

    monkeypatch.setattr(svc, "_create_client", lambda: _Client())
    summary = asyncio.run(
        svc.download_by_link("https://t.me/c/2172964896/47624", str(tmp_path / "out"))
    )
    assert summary.downloaded == 1
    assert os.path.exists(tmp_path / "out" / "HQ.zip")


def test_search_tab_ext_filter_status_and_link(tmp_path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)

    tab = SearchTab(default_dest_dir=str(tmp_path))
    r1 = GlobalSearchResult(-1001, "A", 1, "", "", "livro.epub", ".epub", 10, local_status="imported")
    r2 = GlobalSearchResult(-1002, "B", 2, "", "", "filme.mkv", ".mkv", 20, local_status="")
    tab.set_results([r1, r2])

    assert tab.table.rowCount() == 2
    assert tab.ext_filter_combo.count() == 3  # Todas, .epub, .mkv
    idx_epub = tab.ext_filter_combo.findData(".epub")
    tab.ext_filter_combo.setCurrentIndex(idx_epub)
    assert tab.table.rowCount() == 1
    assert tab.table.item(0, 7).text() == "Já importado"

    # Link signal
    emitted_links = []
    tab.link_download_requested.connect(lambda u, d: emitted_links.append((u, d)))
    tab._on_link_download_clicked()  # vazio
    tab.link_edit.setText("https://t.me/c/123456/7")
    tab._on_link_download_clicked()
    assert emitted_links == [("https://t.me/c/123456/7", str(tmp_path))]

    # Worker
    cfg = AppConfig(api_id=1, api_hash="x", database_file=str(tmp_path / "wl.db"), base_dir=str(tmp_path))

    class _FakeSvc:
        async def download_by_link(self, *a, **kw):
            return DownloadSummary(downloaded=1)

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _FakeSvc())
    w = DownloadByLinkWorker(cfg, "https://t.me/c/1/2", str(tmp_path))
    got = []
    w.finished_summary.connect(got.append)
    w.run()
    assert got[0].downloaded == 1

    # MainWindow: _clear_search_history e _start_link_download
    from PyQt6.QtWidgets import QSystemTrayIcon

    from media_management.telegram.config import ConfigRepository
    from media_management.ui.telegram_tabs.main_window import MainWindow

    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    repo = ConfigRepository(str(tmp_path / "config.ini"))
    repo.save(
        AppConfig(
            api_id=12345,
            api_hash="secret",
            database_file=str(tmp_path / "mwl.db"),
            minimize_to_tray=False,
            base_dir=str(tmp_path),
        )
    )
    mw = MainWindow(repo)

    class _StubW:
        def __init__(self, *a, **kw):
            self.log_emitted = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.progress_updated = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished_summary = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.error_occurred = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)
            self.finished = SimpleNamespace(connect=lambda *x: None, disconnect=lambda: None)

        def start(self):
            pass

        def deleteLater(self):
            pass

    monkeypatch.setattr("media_management.ui.telegram_tabs.main_window.DownloadByLinkWorker", _StubW)
    mw._clear_search_history()
    mw._start_link_download("https://t.me/c/1/2", str(tmp_path))
    mw._cleanup_worker()
    mw._quit_app()

    # Open dest folder
    monkeypatch.setattr("os.startfile", lambda p: None, raising=False)
    tab._on_open_dest()
    tab.set_dest_dir("")
    tab._on_open_dest()
    tab._on_link_download_clicked()  # sem pasta destino

    # Worker cancel/error paths
    class _ErrSvc:
        async def download_by_link(self, *a, **kw):
            raise RuntimeError("boom")

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _ErrSvc())
    w.run()

    class _CancelSvc:
        async def download_by_link(self, *a, **kw):
            raise asyncio.CancelledError()

    monkeypatch.setattr("media_management.ui.telegram_tabs.workers.TelegramService", lambda **kw: _CancelSvc())
    w.run()

    # download_by_link: mensagem não encontrada, sem documento, exceção
    svc = TelegramService(cfg, log_callback=lambda _: None)

    class _EmptyC:
        async def start(self):
            pass

        async def disconnect(self):
            pass

        async def get_entity(self, p):
            return SimpleNamespace(id=1, title="T")

        async def get_messages(self, e, ids=None):
            return None

    monkeypatch.setattr(svc, "_create_client", lambda: _EmptyC())
    assert asyncio.run(svc.download_by_link("https://t.me/c/1/2", str(tmp_path))).errors_count == 1

    class _NoDocC(_EmptyC):
        async def get_messages(self, e, ids=None):
            return SimpleNamespace(id=2, media=None)

    monkeypatch.setattr(svc, "_create_client", lambda: _NoDocC())
    assert asyncio.run(svc.download_by_link("https://t.me/c/1/2", str(tmp_path))).ignored == 1
