"""Persistência de estado de download, histórico de importação e logs (SQLite + espelho legado)."""

from __future__ import annotations

import datetime
import json
import os
from typing import Dict, Optional, Sequence, Set

from media_management.telegram.calibre_service import normalize_text
from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.database import ImportedRecord, StateDatabase

__all__ = ["ImportedRecord", "StateRepository"]


class StateRepository:
    """Fachada de persistência usando SQLite com migração e espelho em download_state.json."""

    def __init__(
        self,
        state_file_path: str,
        ignored_log_path: str,
        imported_history_path: str,
        calibre_log_path: str,
        default_start_message_id: int = 1,
        database_path: Optional[str] = None,
        channel_id: Optional[int] = None,
    ) -> None:
        self.state_file_path = state_file_path
        self.ignored_log_path = ignored_log_path
        self.imported_history_path = imported_history_path
        self.calibre_log_path = calibre_log_path
        self.default_start_message_id = default_start_message_id
        self.channel_id = channel_id

        if not database_path:
            base_dir = os.path.dirname(state_file_path) or os.getcwd()
            database_path = os.path.join(base_dir, "telegram_downloads.db")
        self.db = StateDatabase(database_path)
        self.db.migrate_legacy_files(
            state_json_path=state_file_path,
            imported_jsonl_path=imported_history_path,
            calibre_log_path=calibre_log_path,
            default_start_message_id=default_start_message_id,
        )

    def ensure_default_channel(self, config: AppConfig) -> ChannelConfig:
        """Garante que o canal legado de config.ini exista na tabela channels."""
        existing = self.db.get_channel(config.channel_id)
        if existing is not None:
            return existing
        channels = self.db.list_channels()
        if channels:
            return channels[0]

        next_id = self.default_start_message_id
        val = self.db.get_state("next_message_id")
        if val is not None:
            try:
                next_id = int(val)
            except ValueError:
                pass

        default_name = f"Canal {config.channel_id}"
        channel = ChannelConfig(
            channel_id=config.channel_id,
            name=default_name,
            username="",
            enabled=True,
            default_start_message_id=config.default_start_message_id,
            next_message_id=next_id,
            download_path=config.download_path,
            delay_between_downloads=config.delay_between_downloads,
            allowed_extensions=sorted(config.allowed_extensions_set),
            import_to_calibre=bool(config.calibre_library_path),
            calibre_library_path=config.calibre_library_path,
        )
        self.db.upsert_channel(channel)
        return channel

    def list_channels(self, only_enabled: bool = False) -> list[ChannelConfig]:
        return self.db.list_channels(only_enabled=only_enabled)

    def get_channel(self, channel_id: int) -> Optional[ChannelConfig]:
        return self.db.get_channel(channel_id)

    def save_channel(self, channel: ChannelConfig) -> None:
        self.db.upsert_channel(channel)

    def delete_channel(self, channel_id: int) -> None:
        self.db.delete_channel(channel_id)

    def load_next_message_id(self) -> int:
        if self.channel_id:
            ch = self.db.get_channel(self.channel_id)
            if ch is not None:
                return ch.next_message_id
        val = self.db.get_state("next_message_id")
        if val is not None:
            try:
                return int(val)
            except ValueError:
                pass
        return self.default_start_message_id

    def save_next_message_id(self, message_id: int) -> None:
        msg_id = int(message_id)
        if self.channel_id:
            self.db.set_channel_next_message_id(self.channel_id, msg_id)
        self.db.set_state("next_message_id", str(msg_id))

    def advance_next_message_id(self, candidate_next_id: int) -> bool:
        """Avança next_message_id apenas se candidate_next_id for maior que o atual."""
        current = self.load_next_message_id()
        if candidate_next_id > current:
            self.save_next_message_id(candidate_next_id)
            return True
        return False

    def log_ignored_file(self, message_id: int, filename: str, ext: str) -> None:
        self.db.log_ignored(message_id, filename, ext, channel_id=self.channel_id or 0)

    def log_imported_record(self, record: ImportedRecord) -> None:
        if not record.processed_at:
            record.processed_at = datetime.datetime.now().isoformat()
        if not record.channel_id and self.channel_id:
            record.channel_id = int(self.channel_id)
        self.db.upsert_imported_record(record)

    def load_imported_history_by_id(
        self, message_ids: Optional[Sequence[int]] = None
    ) -> Dict[int, ImportedRecord]:
        if message_ids is not None:
            return self.db.get_imported_by_ids(
                message_ids, channel_id=self.channel_id
            )
        return self.db.get_all_imported(channel_id=self.channel_id)

    def load_imported_filename_norms(self) -> Set[str]:
        return self.db.get_imported_filename_norms()

    def load_duplicate_filename_norms(self) -> Set[str]:
        return self.db.get_legacy_duplicate_norms()

    def load_duplicate_filenames(self) -> Set[str]:
        """Compatibilidade: retorna nomes normalizados de duplicados legados."""
        return {normalize_text(name) for name in self.db.get_legacy_duplicate_norms()}

    def save_period_scan(
        self, start_date: str, end_date: str, items: Sequence[dict]
    ) -> int:
        return self.db.save_period_scan(
            start_date, end_date, items, channel_id=self.channel_id or 0
        )

    def query_imported_files(
        self,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        search: str = "",
        limit: int = 500,
    ) -> list[ImportedRecord]:
        return self.db.query_imported_files(
            channel_id=channel_id, status=status, search=search, limit=limit
        )

    def record_search_query(self, query: str, keep_last: int = 30) -> None:
        self.db.record_search_query(query, keep_last=keep_last)

    def list_search_history(self, limit: int = 30) -> list[str]:
        return self.db.list_search_history(limit=limit)

    def clear_search_history(self) -> None:
        self.db.clear_search_history()

    def find_imported_status(self, message_id: int) -> Optional[str]:
        record = self.db.get_imported_by_ids(
            [message_id], channel_id=self.channel_id
        ).get(message_id)
        return record.status if record else None
