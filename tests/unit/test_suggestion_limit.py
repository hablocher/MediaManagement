"""Testes da configuração de quantidade de resultados em Sugestão Telegram."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtCore import QDate
from PyQt6.QtWidgets import QApplication

from media_management.database import UnifiedDatabase
from media_management.telegram.config import AppConfig
from media_management.telegram.service.global_search import GlobalSearchMixin
from media_management.ui.suggestion_tab import SuggestionTab


def _ensure_qapp() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_suggestion_tab_limit_combo_persists_and_includes_all(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=123, api_hash="abc")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        labels = [tab.limit_combo.itemText(i) for i in range(tab.limit_combo.count())]
        values = [tab.limit_combo.itemData(i) for i in range(tab.limit_combo.count())]
        assert "Tudo" in labels
        assert 0 in values
        assert tab._selected_limit() == 50

        # Seleciona "Tudo" (0) e verifica persistência
        all_idx = tab.limit_combo.findData(0)
        assert all_idx >= 0
        tab.limit_combo.setCurrentIndex(all_idx)
        assert tab._selected_limit() == 0
        assert db.finder.get_setting("suggestion_search_limit") == 0

        # Nova instância restaura "Tudo"
        tab2 = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        assert tab2._selected_limit() == 0


def test_suggestion_tab_passes_selected_limit_to_worker(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=123, api_hash="abc")
    captured: dict = {}

    class _FakeWorker:
        def __init__(self, config, query, limit_per_channel, parent=None, start_date=None, end_date=None):
            captured["limit"] = limit_per_channel
            captured["query"] = query
            captured["start_date"] = start_date
            captured["end_date"] = end_date
            self.log_emitted = SimpleNamespace(connect=lambda _cb: None)
            self.finished_results = SimpleNamespace(connect=lambda _cb: None)
            self.error_occurred = SimpleNamespace(connect=lambda _cb: None)
            self.finished = SimpleNamespace(connect=lambda _cb: None)

        def start(self):
            captured["started"] = True

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        tab.limit_combo.setCurrentIndex(tab.limit_combo.findData(0))
        tab._pending_queries = ["cbr"]

        with patch("media_management.ui.suggestion_tab.GlobalSearchWorker", _FakeWorker):
            tab._run_next_query()

        assert captured == {
            "limit": 0,
            "query": "cbr",
            "start_date": None,
            "end_date": None,
            "started": True,
        }

        # Habilita faixa de datas e confirma envio ao worker
        tab.date_filter_chk.setChecked(True)
        tab.start_date_edit.setDate(QDate(2025, 1, 10))
        tab.end_date_edit.setDate(QDate(2025, 6, 20))
        tab._pending_queries = ["cbz"]
        captured.clear()
        with patch("media_management.ui.suggestion_tab.GlobalSearchWorker", _FakeWorker):
            tab._run_next_query()

        assert captured["start_date"] == date(2025, 1, 10)
        assert captured["end_date"] == date(2025, 6, 20)


def test_suggestion_tab_date_filter_persists_and_filters_local_pool(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=0, api_hash="")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        with db.finder.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO suggestion_pool (
                    channel_id, channel_name, message_id, filename, ext,
                    file_size, date_local, date_iso, category, fetched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (1, "C", 1, "Antigo.cbr", ".cbr", 10, "01/01/2023", "2023-01-01T10:00:00", "comic", "2026-01-01"),
                    (1, "C", 2, "Dentro.cbr", ".cbr", 10, "15/03/2025", "2025-03-15T10:00:00", "comic", "2026-01-01"),
                ],
            )
        tab.date_filter_chk.setChecked(True)
        tab.start_date_edit.setDate(QDate(2025, 1, 1))
        tab.end_date_edit.setDate(QDate(2025, 12, 31))

        picked = tab.pick_random()
        assert picked is not None
        assert picked.filename == "Dentro.cbr"

        # Persiste entre instâncias
        tab2 = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        assert tab2.date_filter_chk.isChecked() is True
        assert tab2._selected_date_range() == (date(2025, 1, 1), date(2025, 12, 31))


def test_global_search_date_range_uses_offset_date_and_breaks_early() -> None:
    captured = {}

    class _FakeMsg:
        def __init__(self, msg_id: int, dt: datetime):
            self.id = msg_id
            self.date = dt
            self.is_channel = True
            self.is_group = False

    class _FakeClient:
        async def start(self):
            return None

        async def disconnect(self):
            return None

        async def iter_messages(self, entity, search=None, filter=None, limit=None, offset_date=None):
            captured["offset_date"] = offset_date
            yield _FakeMsg(1, datetime(2025, 5, 10, 12, 0, tzinfo=timezone.utc))
            yield _FakeMsg(2, datetime(2024, 12, 1, 12, 0, tzinfo=timezone.utc))  # anterior a start_date -> break
            captured["after_break"] = True

    class _DummyService(GlobalSearchMixin):
        def _create_client(self):
            return _FakeClient()

        def _extract_document_info(self, _msg):
            return None

        def _emit(self, _msg):
            pass

        def _emit_progress(self, _cur, _total, _msg):
            pass

        async def _safe_disconnect(self, _client):
            pass

    svc = _DummyService()
    asyncio.run(
        svc.search_files_across_channels(
            "cbr",
            limit_per_channel=50,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 6, 30),
        )
    )
    assert captured["offset_date"] == datetime(2025, 7, 1, 0, 0, tzinfo=timezone.utc)
    assert "after_break" not in captured


def test_suggestion_tab_stop_button_cancels_worker_and_queue(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=123, api_hash="abc")
    cancel_calls = {"count": 0}

    class _FakeRunningWorker:
        def request_cancel(self):
            cancel_calls["count"] += 1

        def deleteLater(self):
            pass

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        assert tab.btn_stop.isEnabled() is False

        tab._worker = _FakeRunningWorker()
        tab._pending_queries = ["cbz", "epub"]
        tab._set_updating_state(True)
        assert tab.btn_stop.isEnabled() is True
        assert tab.btn_fetch.isEnabled() is False
        assert tab.btn_pick.isEnabled() is False
        assert tab.btn_search_pool.isEnabled() is False
        assert tab.btn_download.isEnabled() is False
        assert tab.btn_clear_pool.isEnabled() is False

        tab._stop_search()
        assert cancel_calls["count"] == 1
        assert tab._cancelled is True
        assert tab._pending_queries == []
        assert tab.btn_stop.isEnabled() is False

        tab._on_worker_finished()
        assert tab._worker is None
        assert tab.btn_fetch.isEnabled() is True
        assert tab.btn_pick.isEnabled() is True
        assert tab.btn_search_pool.isEnabled() is True
        assert tab.btn_clear_pool.isEnabled() is True
        assert "interrompida" in tab.status_lbl.text().lower()


def test_suggestion_tab_clear_pool_by_category_and_all(tmp_path: Path) -> None:
    from PyQt6.QtWidgets import QMessageBox

    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=123, api_hash="abc")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        with db.finder.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO suggestion_pool (
                    channel_id, channel_name, message_id, filename, ext,
                    file_size, date_local, date_iso, category, fetched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (1, "C", 1, "HQ.cbr", ".cbr", 10, "", "", "comic", "2026-01-01"),
                    (1, "C", 2, "Livro.epub", ".epub", 10, "", "", "book", "2026-01-01"),
                ],
            )

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            # Limpa apenas Quadrinhos
            tab.cat_combo.setCurrentIndex(tab.cat_combo.findData("comic"))
            tab._clear_pool()
            remaining = db.finder._conn.execute("SELECT filename FROM suggestion_pool").fetchall()
            assert [r[0] for r in remaining] == ["Livro.epub"]

            # Limpa tudo
            tab.cat_combo.setCurrentIndex(tab.cat_combo.findData("all"))
            tab._clear_pool()
            remaining_all = db.finder._conn.execute("SELECT COUNT(*) FROM suggestion_pool").fetchone()
            assert int(remaining_all[0]) == 0


def test_suggestion_tab_search_pool_filters_and_selects_row(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=0, api_hash="")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        with db.finder.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO suggestion_pool (
                    channel_id, channel_name, message_id, filename, ext,
                    file_size, date_local, date_iso, category, fetched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (1, "Canal A", 1, "Batman #001 (2025).cbr", ".cbr", 1024, "01/05/2025", "2025-05-01T10:00:00", "comic", "2026-01-01"),
                    (1, "Canal A", 2, "Duna.epub", ".epub", 2048, "02/05/2025", "2025-05-02T10:00:00", "book", "2026-01-01"),
                    (1, "Canal B", 3, "Batman #002 (2025).cbr", ".cbr", 3072, "03/05/2025", "2025-05-03T10:00:00", "comic", "2026-01-01"),
                ],
            )

        tab.kw_edit.setText("batman")
        tab.btn_search_pool.click()  # simula sinal clicked(bool=False) do Qt
        assert tab.pool_table.rowCount() == 2
        results = tab.search_pool()
        assert [r.filename for r in results] == ["Batman #002 (2025).cbr", "Batman #001 (2025).cbr"]

        tab.pool_table.selectRow(1)
        tab._on_pool_row_selected()
        assert tab._current is not None
        assert tab._current.filename == "Batman #001 (2025).cbr"
        assert tab.btn_download.isEnabled() is True


def test_suggestion_tab_incremental_update_uses_latest_pool_date(tmp_path: Path) -> None:
    _app = _ensure_qapp()
    assert _app is not None
    cfg = AppConfig(api_id=123, api_hash="abc")
    captured: dict = {}

    class _FakeWorker:
        def __init__(self, config, query, limit_per_channel, parent=None, start_date=None, end_date=None):
            captured["limit"] = limit_per_channel
            captured["start_date"] = start_date
            captured["end_date"] = end_date
            self.log_emitted = SimpleNamespace(connect=lambda _cb: None)
            self.finished_results = SimpleNamespace(connect=lambda _cb: None)
            self.error_occurred = SimpleNamespace(connect=lambda _cb: None)
            self.finished = SimpleNamespace(connect=lambda _cb: None)

        def start(self):
            captured["started"] = True

    with UnifiedDatabase(tmp_path / "u.db") as db:
        tab = SuggestionTab(db=db, get_telegram_config=lambda: cfg)
        with db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT INTO suggestion_pool (
                    channel_id, channel_name, message_id, filename, ext,
                    file_size, date_local, date_iso, category, fetched_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (1, "C", 10, "Ultimo.cbr", ".cbr", 10, "20/12/2026", "2026-12-20T12:00:00", "comic", "2026-12-21"),
            )

        assert tab.pool_repo.get_latest_date() == date(2026, 12, 20)
        with patch("media_management.ui.suggestion_tab.GlobalSearchWorker", _FakeWorker):
            tab._fetch_incremental_from_telegram()

        assert captured["limit"] == 0
        assert captured["start_date"] == date(2026, 12, 20)
        assert tab.btn_stop.isEnabled() is True
        assert tab.btn_fetch_incremental.isEnabled() is False
        assert tab.btn_fetch.isEnabled() is False


def test_global_search_zero_limit_passes_none_to_telethon() -> None:
    captured_limit = {"unset": True}

    class _FakeClient:
        async def start(self):
            return None

        async def disconnect(self):
            return None

        async def iter_messages(self, entity, search=None, filter=None, limit=None):
            captured_limit["limit"] = limit
            if False:
                yield None

    class _DummyService(GlobalSearchMixin):
        def _create_client(self):
            return _FakeClient()

        def _emit(self, _msg):
            pass

        def _emit_progress(self, _cur, _total, _msg):
            pass

        async def _safe_disconnect(self, _client):
            pass

    svc = _DummyService()
    results = asyncio.run(svc.search_files_across_channels("cbr", limit_per_channel=0))
    assert results == []
    assert captured_limit["limit"] is None
