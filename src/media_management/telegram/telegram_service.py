"""Fachada compatível do serviço Telegram composta por submódulos especializados."""

from __future__ import annotations

from typing import Optional

from telethon import TelegramClient

from media_management.calibre.service import CalibreService
from media_management.telegram.concurrency import (  # noqa: F401
    AdaptiveConcurrencyLimiter,
    compute_jittered_interval,
)
from media_management.telegram.config import AppConfig
from media_management.telegram.file_utils import (  # noqa: F401
    format_bytes,
    has_enough_disk_space,
    sanitize_filename,
)
from media_management.telegram.service import (
    DownloadSummary,
    DownloaderMixin,
    GlobalSearchMixin,
    GlobalSearchResult,
    ScannedFileItem,
    ScannerMixin,
    TelegramClientMixin,
    parse_telegram_message_link,
)
from media_management.telegram.service.models import (
    ChannelStatusCallback,
    LogCallback,
    ProgressCallback,
)
from media_management.telegram.state import StateRepository


class TelegramService(
    TelegramClientMixin,
    GlobalSearchMixin,
    DownloaderMixin,
    ScannerMixin,
):
    """Serviço assíncrono unificado de download, busca global e varredura do Telegram."""

    def __init__(
        self,
        config: AppConfig,
        log_callback: Optional[LogCallback] = None,
        progress_callback: Optional[ProgressCallback] = None,
        channel_status_callback: Optional[ChannelStatusCallback] = None,
    ) -> None:
        self.config = config
        self._log = log_callback or print
        self._progress = progress_callback
        self._channel_status = channel_status_callback
        self.state = StateRepository(
            state_file_path=config.state_file_path,
            ignored_log_path=config.ignored_log_file_path,
            imported_history_path=config.imported_history_file_path,
            calibre_log_path=config.calibre_log_file_path,
            default_start_message_id=config.default_start_message_id,
            database_path=config.database_file_path,
            channel_id=config.channel_id,
        )
        self.calibre = CalibreService(config, log_callback=self._log)

    def _emit(self, message: str) -> None:
        self._log(message)

    def _emit_progress(self, current: int, total: int, label: str = "") -> None:
        if self._progress:
            self._progress(current, total, label)

    def _emit_channel_status(
        self,
        channel_id: int,
        name: str,
        status: str,
        downloaded: int = 0,
        imported: int = 0,
        duplicates: int = 0,
        errors_count: int = 0,
    ) -> None:
        if self._channel_status:
            self._channel_status(
                channel_id, name, status, downloaded, imported, duplicates, errors_count
            )



__all__ = [
    "DownloadSummary",
    "GlobalSearchResult",
    "ScannedFileItem",
    "TelegramClient",
    "TelegramService",
    "has_enough_disk_space",
    "parse_telegram_message_link",
]
