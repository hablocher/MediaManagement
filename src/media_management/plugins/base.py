"""Contratos base para plugins pós-download do MediaManagement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set

from media_management.database import UnifiedDatabase


@dataclass
class PluginContext:
    """Contexto passado para um plugin ao processar um arquivo baixado."""

    file_path: Path
    media_type: str  # "comic" | "movie" | "book" | "other"
    db: UnifiedDatabase
    config: Dict[str, Any] = field(default_factory=dict)
    channel_id: Optional[int] = None
    channel_name: str = ""
    log: Callable[[str, str], None] = lambda _msg, _level="info": None


@dataclass
class PluginResult:
    """Resultado padronizado da execução de um plugin."""

    handled: bool
    action: str  # "moved" | "simulated" | "imported" | "skipped" | "needs_review" | "error"
    destination: Optional[str] = None
    confidence: float = 0.0
    reason: str = ""
    suggestions: list[str] = field(default_factory=list)


class PostDownloadPlugin(ABC):
    """Interface abstrata para plugins pós-download configuráveis."""

    plugin_id: str = ""
    display_name: str = ""
    description: str = ""
    supported_extensions: Set[str] = set()

    def default_config(self) -> Dict[str, Any]:
        """Configuração padrão serializável em JSON."""
        return {}

    def supports_file(self, file_path: Path) -> bool:
        """Retorna True se a extensão do arquivo for suportada pelo plugin."""
        if not self.supported_extensions:
            return True
        return file_path.suffix.lower() in self.supported_extensions

    @abstractmethod
    def process(self, ctx: PluginContext) -> PluginResult:
        """Processa um arquivo e retorna ``PluginResult``."""


def detect_media_type(file_path: Path) -> str:
    """Classifica o tipo de mídia pela extensão do arquivo."""
    ext = file_path.suffix.lower()
    if ext in {".cbr", ".cbz", ".cb7", ".cbt"}:
        return "comic"
    if ext in {".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"}:
        return "movie"
    if ext in {".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"}:
        return "book"
    return "other"


__all__ = ["PluginContext", "PluginResult", "PostDownloadPlugin", "detect_media_type"]
