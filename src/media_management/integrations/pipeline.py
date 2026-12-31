"""Pipeline de integração entre downloads do Telegram e o índice do Media Finder."""

from __future__ import annotations

from pathlib import Path
from typing import List

from media_management.config import create_finder_config_manager
from media_management.database import UnifiedDatabase


def register_download_folder_in_finder(
    db: UnifiedDatabase,
    folder_path: str | Path,
) -> List[str]:
    """Garante que uma pasta de download do Telegram conste na lista de pastas do Finder."""
    normalized = str(Path(folder_path))
    cfg_mgr = create_finder_config_manager(db)
    cfg = cfg_mgr.load_config()
    folders: List[str] = list(cfg.get("folders") or [])
    if normalized not in folders:
        folders.append(normalized)
        cfg["folders"] = folders
        cfg_mgr.save_config(cfg)
    return folders
