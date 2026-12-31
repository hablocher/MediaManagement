"""Acesso unificado às configurações do MediaManagement."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from media_management.database import UnifiedDatabase
from media_management.finder.config_manager import ConfigManager as FinderConfigManager
from media_management.paths import (
    DEFAULT_DB_FILENAME,
    get_default_config_ini_path,
    get_default_db_path,
    get_default_legacy_config_json_path,
)
from media_management.telegram.config import (
    AppConfig,
    ChannelConfig,
    ConfigRepository as TelegramConfigRepository,
)


def create_telegram_config_repo(
    config_ini_path: Optional[Path | str] = None,
    db_path: Optional[Path | str] = None,
) -> TelegramConfigRepository:
    """Cria o ``ConfigRepository`` do módulo Telegram apontando para o banco unificado."""
    ini_path = str(config_ini_path) if config_ini_path else str(get_default_config_ini_path())
    repo = TelegramConfigRepository(ini_path)
    if db_path is not None:
        # Sobrescreve o arquivo de banco para usar o SQLite unificado quando informado
        resolved_db = str(db_path)
        orig_load = repo.load

        def _load_with_unified_db() -> AppConfig:
            cfg = orig_load()
            if not cfg.database_file or cfg.database_file == "telegram_downloads.db":
                cfg.database_file = resolved_db
            return cfg

        repo.load = _load_with_unified_db  # type: ignore[method-assign]
    return repo


def create_finder_config_manager(
    db: UnifiedDatabase,
    legacy_json_path: Optional[Path | str] = None,
) -> FinderConfigManager:
    """Cria o ``ConfigManager`` do módulo Finder apoiado no banco unificado."""
    json_path = (
        Path(legacy_json_path) if legacy_json_path else get_default_legacy_config_json_path()
    )
    return FinderConfigManager(config_file=json_path, db=db.finder)


__all__ = [
    "AppConfig",
    "ChannelConfig",
    "DEFAULT_DB_FILENAME",
    "FinderConfigManager",
    "TelegramConfigRepository",
    "create_finder_config_manager",
    "create_telegram_config_repo",
    "get_default_db_path",
]
