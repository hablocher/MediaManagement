"""Cliente oficial Microsoft Graph API para OneDrive (OAuth2 Bearer token)."""

from __future__ import annotations

import os
import urllib.parse
from typing import List

import requests

from .base import CloudFile, CloudProvider, DEFAULT_PREVIEW_MAX_BYTES

_GRAPH_BASE = "https://graph.microsoft.com/v1.0/me/drive"


class OneDriveClient(CloudProvider):
    """Lista e obtém prévias/arquivos via Microsoft Graph sem hidratar placeholders locais."""

    provider_name = "onedrive"

    def __init__(self, access_token: str = "", timeout: int = 20) -> None:
        self.access_token = (
            access_token.strip() or os.environ.get("ONEDRIVE_ACCESS_TOKEN", "").strip()
        )
        self.timeout = int(timeout)

    def _headers(self) -> dict[str, str]:
        if not self.access_token:
            raise ValueError(
                "Informe o token OAuth2 do OneDrive (ou defina ONEDRIVE_ACCESS_TOKEN)."
            )
        return {"Authorization": f"Bearer {self.access_token}"}

    def list_files(
        self,
        folder: str = "",
        query: str = "",
        limit: int = 200,
    ) -> List[CloudFile]:
        rel = (folder or "").strip("/")
        if query and query.strip():
            safe_q = urllib.parse.quote(query.strip())
            url = f"{_GRAPH_BASE}/root/search(q='{safe_q}')"
        elif rel:
            encoded = urllib.parse.quote(rel, safe="/")
            url = f"{_GRAPH_BASE}/root:/{encoded}:/children"
        else:
            url = f"{_GRAPH_BASE}/root/children"

        resp = requests.get(
            url,
            headers=self._headers(),
            params={"$top": min(200, max(1, int(limit)))},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        items: List[CloudFile] = []
        for entry in payload.get("value", []) or []:
            is_dir = "folder" in entry
            file_info = entry.get("file") or {}
            parent = (entry.get("parentReference") or {}).get("path") or ""
            name = str(entry.get("name") or "")
            items.append(
                CloudFile(
                    provider=self.provider_name,
                    remote_id=str(entry.get("id") or ""),
                    name=name,
                    path=f"{parent}/{name}" if parent else name,
                    size=int(entry.get("size") or 0),
                    is_dir=is_dir,
                    mime_type=str(file_info.get("mimeType") or ""),
                    modified_at=str(entry.get("lastModifiedDateTime") or ""),
                )
            )
        items.sort(key=lambda x: (not x.is_dir, x.name.lower()))
        return items

    def download_bytes(
        self,
        item: CloudFile,
        max_bytes: int = DEFAULT_PREVIEW_MAX_BYTES,
    ) -> bytes:
        url = f"{_GRAPH_BASE}/items/{item.remote_id}/content"
        resp = requests.get(url, headers=self._headers(), stream=True, timeout=self.timeout)
        resp.raise_for_status()
        chunks: List[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Arquivo excede o limite de {max_bytes} bytes para download/prévia.")
            chunks.append(chunk)
        return b"".join(chunks)


__all__ = ["OneDriveClient"]
