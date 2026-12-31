"""Contratos comuns para provedores de armazenamento em nuvem."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

DEFAULT_PREVIEW_MAX_BYTES = 10 * 1024 * 1024  # 10 MB


@dataclass(frozen=True)
class CloudFile:
    """Metadados de um arquivo ou pasta remota (sem hidratar placeholders locais)."""

    provider: str
    remote_id: str
    name: str
    path: str
    size: int = 0
    is_dir: bool = False
    mime_type: str = ""
    modified_at: str = ""
    thumbnail_url: str = ""


class CloudProvider(ABC):
    """Interface comum para WebDAV, Google Drive v3 e Microsoft Graph (OneDrive)."""

    provider_name: str = "cloud"

    @abstractmethod
    def list_files(
        self,
        folder: str = "",
        query: str = "",
        limit: int = 200,
    ) -> List[CloudFile]:
        """Lista arquivos e pastas sem baixar o conteúdo."""

    @abstractmethod
    def download_bytes(
        self,
        item: CloudFile,
        max_bytes: int = DEFAULT_PREVIEW_MAX_BYTES,
    ) -> bytes:
        """Baixa o conteúdo (ou capa/miniatura) em memória respeitando ``max_bytes``."""

    def download_to(
        self,
        item: CloudFile,
        dest_dir: str | Path,
        max_bytes: Optional[int] = None,
    ) -> Path:
        """Baixa o arquivo para ``dest_dir`` (em stream seguro)."""
        target_dir = Path(dest_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(item.name).name
        dest_path = target_dir / safe_name
        data = self.download_bytes(
            item,
            max_bytes=max_bytes if max_bytes is not None else 500 * 1024 * 1024,
        )
        dest_path.write_bytes(data)
        return dest_path


__all__ = ["CloudFile", "CloudProvider", "DEFAULT_PREVIEW_MAX_BYTES"]
