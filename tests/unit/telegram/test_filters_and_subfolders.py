"""Testes para filtros de canal, subpastas, reprocessamento de erros e pause/resume."""

import datetime
import os

from PyQt6.QtWidgets import QApplication

from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.database import ImportedRecord
from media_management.telegram.file_utils import matches_channel_filters, resolve_download_dir
from media_management.ui.telegram_tabs.download_tab import DownloadTab
from media_management.ui.telegram_tabs.history_tab import HistoryTab

_APP = None


def _ensure_app():
    global _APP
    if _APP is None:
        _APP = QApplication.instance() or QApplication([])
    return _APP


def test_matches_channel_filters():
    ok, _ = matches_channel_filters("Filme.1080p.PT-BR.mkv", 2_000_000_000)
    assert ok is True

    ok_inc, reason_inc = matches_channel_filters(
        "Filme.720p.mkv", 500_000_000, include_keywords="1080p, 4k"
    )
    assert ok_inc is False and "exigidas" in reason_inc

    ok_inc2, _ = matches_channel_filters(
        "Filme.1080p.mkv", 500_000_000, include_keywords="1080p, 4k"
    )
    assert ok_inc2 is True

    ok_exc, reason_exc = matches_channel_filters(
        "Filme.CAM.mkv", 500_000_000, exclude_keywords="cam, trailer"
    )
    assert ok_exc is False and "cam" in reason_exc

    ok_min, _ = matches_channel_filters(
        "Amostra.mp4", 2 * 1024 * 1024, min_size_mb=10
    )
    assert ok_min is False

    ok_max, _ = matches_channel_filters(
        "Remux.mkv", 50 * 1024 * 1024 * 1024, max_size_mb=1024
    )
    assert ok_max is False


def test_resolve_download_dir(tmp_path):
    base = str(tmp_path)
    dt = datetime.datetime(2026, 12, 15, 10, 0)
    assert resolve_download_dir(base, ".epub", dt, "none") == base
    assert resolve_download_dir(base, ".epub", dt, "extension") == os.path.join(base, "epub")
    assert resolve_download_dir(base, ".mp4", dt, "month") == os.path.join(base, "2026-12")


def test_history_retry_errors_and_pause_button(tmp_path):
    _ensure_app()
    htab = HistoryTab()
    htab.set_records(
        [
            ImportedRecord(channel_id=-1001, message_id=10, filename="ok.epub", file_size=10, message_date="", status="imported"),
            ImportedRecord(channel_id=-1001, message_id=11, filename="err.epub", file_size=10, message_date="", status="error"),
        ]
    )
    assert htab.retry_errors_btn.isEnabled() is True
    assert "(1)" in htab.retry_errors_btn.text()
    emitted = []
    htab.retry_errors_requested.connect(emitted.append)
    htab._emit_retry_errors()
    assert emitted == [[(-1001, 11)]]

    cfg = AppConfig(api_id=1, api_hash="x", database_file=str(tmp_path / "p.db"), base_dir=str(tmp_path))
    dtab = DownloadTab(cfg)
    paused = []
    dtab.pause_toggled.connect(paused.append)
    dtab.set_busy(True, is_active_tab_task=True)
    dtab.pause_btn.setChecked(True)
    dtab.pause_btn.setChecked(False)
    dtab.set_busy(False)
    assert paused == [True, False]
