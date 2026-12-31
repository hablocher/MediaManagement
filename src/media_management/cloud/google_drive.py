"""Cliente oficial Google Drive API v3 (OAuth2 Bearer token)."""

from __future__ import annotations

import os
from typing import List

import requests

from .base import CloudFile, CloudProvider, DEFAULT_PREVIEW_MAX_BYTES

_DRIVE_API = "https://www.googleapis.com/drive/v3/files"
_FOLDER_MIME = "application/vnd.google-apps.folder"


class GoogleDriveClient(CloudProvider):
    """Lista e obtém prévias/arquivos via Google Drive API v3 sem sincronização local."""

    provider_name = "gdrive"

    def __init__(self, access_token: str = "", timeout: int = 20) -> None:
        self.access_token = (
            access_token.strip() or os.environ.get("GOOGLE_DRIVE_ACCESS_TOKEN", "").strip()
        )
        self.timeout = int(timeout)

    def _headers(self) -> dict[str, str]:
        if not self.access_token:
            raise ValueError(
                "Informe o token OAuth2 do Google Drive (ou defina GOOGLE_DRIVE_ACCESS_TOKEN)."
            )
        return {"Authorization": f"Bearer {self.access_token}"}

    def list_files(
        self,
        folder: str = "",
        query: str = "",
        limit: int = 200,
    ) -> List[CloudFile]:
        parent_id = (folder or "root").strip()
        q_parts = [f"'{parent_id}' in parents", "trashed = false"]
        if query and query.strip():
            safe_q = query.strip().replace("'", "\\'")
            q_parts.append(f"name contains '{safe_q}'")

        resp = requests.get(
            _DRIVE_API,
            headers=self._headers(),
            params={
                "q": " and ".join(q_parts),
                "pageSize": min(1000, max(1, int(limit))),
                "fields": "files(id,name,mimeType,size,modifiedTime,thumbnailLink)",
                "orderBy": "folder,name",
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        items: List[CloudFile] = []
        for f in payload.get("files", []) or []:
            mime = str(f.get("mimeType") or "")
            items.append(
                CloudFile(
                    provider=self.provider_name,
                    remote_id=str(f.get("id") or ""),
                    name=str(f.get("name") or ""),
                    path=f"{parent_id}/{f.get('name') or ''}",
                    size=int(f.get("size") or 0),
                    is_dir=mime == _FOLDER_MIME,
                    mime_type=mime,
                    modified_at=str(f.get("modifiedTime") or ""),
                    thumbnail_url=str(f.get("thumbnailLink") or ""),
                )
            )
        return items

    def download_bytes(
        self,
        item: CloudFile,
        max_bytes: int = DEFAULT_PREVIEW_MAX_BYTES,
    ) -> bytes:
        url = f"{_DRIVE_API}/{item.remote_id}"
        resp = requests.get(
            url,
            headers=self._headers(),
            params={"alt": "media"},
            stream=True,
            timeout=self.timeout,
        )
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


__all__ = ["GoogleDriveClient"]
