"""Configuração centralizada de logging rotativo em arquivo para o MediaManagement."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

from media_management.paths import get_app_dir

_CONFIGURED = False
_DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
_DEFAULT_BACKUP_COUNT = 3


def get_log_file_path(base_dir: Optional[Path | str] = None) -> Path:
    """Retorna o caminho padrão do arquivo de log rotativo."""
    root = Path(base_dir) if base_dir is not None else get_app_dir()
    return root / "logs" / "media_management.log"


def configure_logging(
    log_path: Optional[Path | str] = None,
    level: int = logging.INFO,
    force: bool = False,
) -> Path:
    """Configura ``RotatingFileHandler`` na raiz do logger ``media_management``.

    É idempotente (não duplica handlers em múltiplas chamadas).
    """
    global _CONFIGURED
    target = Path(log_path) if log_path is not None else get_log_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    pkg_logger = logging.getLogger("media_management")
    if _CONFIGURED and not force:
        return target

    if force:
        for handler in list(pkg_logger.handlers):
            pkg_logger.removeHandler(handler)
            handler.close()

    handler = RotatingFileHandler(
        target,
        maxBytes=_DEFAULT_LOG_MAX_BYTES,
        backupCount=_DEFAULT_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    pkg_logger.setLevel(level)
    pkg_logger.addHandler(handler)
    pkg_logger.propagate = False
    _CONFIGURED = True
    return target


__all__ = ["configure_logging", "get_log_file_path"]
