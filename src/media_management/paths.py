"""Resolução centralizada de caminhos em desenvolvimento e executável (PyInstaller)."""

from __future__ import annotations

import sys
from pathlib import Path


DEFAULT_DB_FILENAME = "media_management.db"
DEFAULT_CONFIG_INI = "config.ini"
DEFAULT_LEGACY_CONFIG_JSON = "config.json"


def get_app_dir() -> Path:
    """Diretório base da aplicação (raiz de dados editáveis)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path.cwd()


def get_resource_dir() -> Path:
    """Diretório de recursos embutidos (assets, ícones)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path.cwd()


def get_assets_dir() -> Path:
    """Retorna o diretório de assets da aplicação."""
    return get_resource_dir() / "assets"


def get_default_db_path(base_dir: Path | None = None) -> Path:
    """Retorna o caminho padrão do banco SQLite unificado."""
    root = base_dir if base_dir is not None else get_app_dir()
    return root / DEFAULT_DB_FILENAME


def get_default_config_ini_path(base_dir: Path | None = None) -> Path:
    """Retorna o caminho padrão do ``config.ini``."""
    root = base_dir if base_dir is not None else get_app_dir()
    return root / DEFAULT_CONFIG_INI


def get_default_legacy_config_json_path(base_dir: Path | None = None) -> Path:
    """Retorna o caminho padrão do ``config.json`` legado do Media Finder."""
    root = base_dir if base_dir is not None else get_app_dir()
    return root / DEFAULT_LEGACY_CONFIG_JSON
