"""Submódulos organizados por responsabilidade do serviço Telegram."""

from .client import TelegramClientMixin
from .downloader import DownloaderMixin
from .global_search import GlobalSearchMixin
from .models import (
    DownloadSummary,
    GlobalSearchResult,
    ScannedFileItem,
    parse_telegram_message_link,
)
from .scanner import ScannerMixin

__all__ = [
    "DownloadSummary",
    "DownloaderMixin",
    "GlobalSearchMixin",
    "GlobalSearchResult",
    "ScannedFileItem",
    "ScannerMixin",
    "TelegramClientMixin",
    "parse_telegram_message_link",
]
