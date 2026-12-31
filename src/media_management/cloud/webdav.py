"""Cliente WebDAV oficial (PROPFIND / GET) compatível com Nextcloud, ownCloud, rclone, etc."""

from __future__ import annotations

import os
import urllib.parse
import xml.etree.ElementTree as ET
from typing import List, Optional, Tuple

import requests

from .base import CloudFile, CloudProvider, DEFAULT_PREVIEW_MAX_BYTES

_PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<d:propfind xmlns:d="DAV:">'
    "<d:prop>"
    "<d:displayname/>"
    "<d:getcontentlength/>"
    "<d:getcontenttype/>"
    "<d:getlastmodified/>"
    "<d:resourcetype/>"
    "</d:prop>"
    "</d:propfind>"
)


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


class WebDAVClient(CloudProvider):
    """Cliente WebDAV somente leitura/download com limite de tamanho e timeout."""

    provider_name = "webdav"

    def __init__(
        self,
        base_url: str,
        username: str = "",
        password: str = "",
        timeout: int = 20,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.username = username or os.environ.get("WEBDAV_USERNAME", "")
        self.password = password or os.environ.get("WEBDAV_PASSWORD", "")
        self.timeout = int(timeout)

    def _auth(self) -> Optional[Tuple[str, str]]:
        if self.username or self.password:
            return (self.username, self.password)
        return None

    def _build_url(self, folder: str) -> str:
        rel = (folder or "").strip("/")
        if not rel:
            return f"{self.base_url}/"
        encoded = urllib.parse.quote(rel, safe="/")
        return f"{self.base_url}/{encoded}"

    def list_files(
        self,
        folder: str = "",
        query: str = "",
        limit: int = 200,
    ) -> List[CloudFile]:
        if not self.base_url:
            raise ValueError("Informe a URL base do servidor WebDAV.")
        url = self._build_url(folder)
        resp = requests.request(
            "PROPFIND",
            url,
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
            data=_PROPFIND_BODY.encode("utf-8"),
            auth=self._auth(),
            timeout=self.timeout,
        )
        resp.raise_for_status()

        root = ET.fromstring(resp.content)
        req_path = urllib.parse.urlparse(url).path.rstrip("/")
        q_low = (query or "").strip().lower()
        items: List[CloudFile] = []

        for elem in root.iter():
            if _strip_ns(elem.tag) != "response":
                continue
            href = ""
            name = ""
            size = 0
            mime = ""
            modified = ""
            is_dir = False
            for child in elem.iter():
                tag = _strip_ns(child.tag)
                if tag == "href" and child.text:
                    href = urllib.parse.unquote(child.text.strip())
                elif tag == "displayname" and child.text:
                    name = child.text.strip()
                elif tag == "getcontentlength" and child.text:
                    try:
                        size = int(child.text.strip())
                    except ValueError:
                        size = 0
                elif tag == "getcontenttype" and child.text:
                    mime = child.text.strip()
                elif tag == "getlastmodified" and child.text:
                    modified = child.text.strip()
                elif tag == "collection":
                    is_dir = True

            if not href:
                continue
            if href.rstrip("/") == req_path:
                continue  # ignora a própria pasta raiz listada pelo PROPFIND
            if not name:
                name = href.rstrip("/").rsplit("/", 1)[-1]
            if q_low and q_low not in name.lower():
                continue

            items.append(
                CloudFile(
                    provider=self.provider_name,
                    remote_id=href,
                    name=name,
                    path=href,
                    size=size,
                    is_dir=is_dir,
                    mime_type=mime,
                    modified_at=modified,
                )
            )
            if len(items) >= max(1, int(limit)):
                break

        items.sort(key=lambda x: (not x.is_dir, x.name.lower()))
        return items

    def download_bytes(
        self,
        item: CloudFile,
        max_bytes: int = DEFAULT_PREVIEW_MAX_BYTES,
    ) -> bytes:
        parsed_base = urllib.parse.urlparse(self.base_url)
        if item.remote_id.startswith(("http://", "https://")):
            url = item.remote_id
        else:
            url = f"{parsed_base.scheme}://{parsed_base.netloc}{urllib.parse.quote(item.remote_id, safe='/')}"
        resp = requests.get(url, auth=self._auth(), stream=True, timeout=self.timeout)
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


__all__ = ["WebDAVClient"]
