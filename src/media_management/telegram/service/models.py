"""Modelos de dados e utilitários de link do serviço Telegram."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

_PRIVATE_LINK_RE = re.compile(r"(?:https?://)?t\.me/c/(\d+)/(\d+)", re.IGNORECASE)
_PUBLIC_LINK_RE = re.compile(
    r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})/(\d+)", re.IGNORECASE
)


def parse_telegram_message_link(url: str) -> Optional[tuple[int | str, int]]:
    """Extrai (channel_id_ou_username, message_id) de um link t.me."""
    text = (url or "").strip()
    if not text:
        return None
    m_priv = _PRIVATE_LINK_RE.search(text)
    if m_priv:
        return int(f"-100{m_priv.group(1)}"), int(m_priv.group(2))
    m_pub = _PUBLIC_LINK_RE.search(text)
    if m_pub:
        username = m_pub.group(1)
        if username.lower() != "c":
            return username, int(m_pub.group(2))
    return None


__all__ = [
    "AdaptiveConcurrencyLimiter",
    "DownloadSummary",
    "GlobalSearchResult",
    "ScannedFileItem",
    "TelegramService",
    "compute_jittered_interval",
    "format_bytes",
    "has_enough_disk_space",
    "parse_telegram_message_link",
    "sanitize_filename",
]

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, str], None]
ChannelStatusCallback = Callable[[int, str, str, int, int, int, int], None]


@dataclass
class DownloadSummary:
    """Resumo final de uma execução de download incremental ou seletivo."""

    total_seen: int = 0
    downloaded: int = 0
    imported: int = 0
    duplicates: int = 0
    ignored: int = 0
    errors_count: int = 0
    last_downloaded_id: Optional[int] = None
    cancelled: bool = False


@dataclass
class ScannedFileItem:
    """Item encontrado durante a varredura de um intervalo de datas no canal."""

    message_id: int
    date_local: str
    date_iso: str
    filename: str
    ext: str
    file_size: int
    status: str  # "imported" | "duplicate" | "downloaded_local" | "pending" | "ignored"
    status_detail: str
    selected_by_default: bool


@dataclass
class GlobalSearchResult:
    """Resultado de busca global por palavras em um canal assinado."""

    channel_id: int
    channel_name: str
    message_id: int
    date_local: str
    date_iso: str
    filename: str
    ext: str
    file_size: int
    local_status: str = ""  # "" | "imported" | "duplicate" | "downloaded_only"
    caption: str = ""



__all__ = [
    "DownloadSummary",
    "GlobalSearchResult",
    "ScannedFileItem",
    "parse_telegram_message_link",
]
