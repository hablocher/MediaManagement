"""Testes unitários dos clientes oficiais de nuvem (WebDAV, Google Drive v3 e OneDrive Graph)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from PyQt6.QtWidgets import QApplication

from media_management.cloud import GoogleDriveClient, OneDriveClient, WebDAVClient
from media_management.ui.cloud_tab import CloudTab


def _fake_stream_response(payload: bytes, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.raise_for_status = MagicMock()
    resp.iter_content = MagicMock(return_value=[payload])
    return resp


def test_webdav_list_and_download() -> None:
    xml_body = b"""<?xml version="1.0" encoding="utf-8"?>
    <d:multistatus xmlns:d="DAV:">
      <d:response>
        <d:href>/webdav/</d:href>
        <d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat>
      </d:response>
      <d:response>
        <d:href>/webdav/HQ%20Demo.cbr</d:href>
        <d:propstat><d:prop>
          <d:displayname>HQ Demo.cbr</d:displayname>
          <d:getcontentlength>1024</d:getcontentlength>
          <d:getcontenttype>application/x-cbr</d:getcontenttype>
          <d:getlastmodified>Wed, 31 Dec 2026 12:00:00 GMT</d:getlastmodified>
          <d:resourcetype/>
        </d:prop></d:propstat>
      </d:response>
    </d:multistatus>"""

    fake_propfind = MagicMock()
    fake_propfind.content = xml_body
    fake_propfind.raise_for_status = MagicMock()

    client = WebDAVClient("https://example.com/webdav", username="u", password="p")
    with patch("media_management.cloud.webdav.requests.request", return_value=fake_propfind):
        items = client.list_files()
    assert len(items) == 1
    assert items[0].name == "HQ Demo.cbr"
    assert items[0].size == 1024

    with patch(
        "media_management.cloud.webdav.requests.get",
        return_value=_fake_stream_response(b"BYTES"),
    ):
        data = client.download_bytes(items[0])
    assert data == b"BYTES"


def test_google_drive_list_and_download() -> None:
    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json.return_value = {
        "files": [
            {
                "id": "abc123",
                "name": "Livro Demo.epub",
                "mimeType": "application/epub+zip",
                "size": "2048",
                "modifiedTime": "2026-12-31T10:00:00Z",
            }
        ]
    }
    client = GoogleDriveClient(access_token="tok")
    with patch("media_management.cloud.google_drive.requests.get", return_value=fake_resp):
        items = client.list_files()
    assert len(items) == 1
    assert items[0].remote_id == "abc123"
    assert items[0].size == 2048

    with patch(
        "media_management.cloud.google_drive.requests.get",
        return_value=_fake_stream_response(b"EPUB"),
    ):
        assert client.download_bytes(items[0]) == b"EPUB"


def test_onedrive_list_and_download() -> None:
    fake_resp = MagicMock()
    fake_resp.raise_for_status = MagicMock()
    fake_resp.json.return_value = {
        "value": [
            {
                "id": "od1",
                "name": "Filme Demo.mkv",
                "size": 4096,
                "lastModifiedDateTime": "2026-12-31T11:00:00Z",
                "file": {"mimeType": "video/x-matroska"},
                "parentReference": {"path": "/drive/root:/Filmes"},
            }
        ]
    }
    client = OneDriveClient(access_token="tok")
    with patch("media_management.cloud.onedrive.requests.get", return_value=fake_resp):
        items = client.list_files()
    assert len(items) == 1
    assert items[0].name == "Filme Demo.mkv"
    assert items[0].size == 4096

    with patch(
        "media_management.cloud.onedrive.requests.get",
        return_value=_fake_stream_response(b"MKV"),
    ):
        assert client.download_bytes(items[0]) == b"MKV"


def test_cloud_tab_instantiation() -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    tab = CloudTab()
    assert tab.provider_combo.count() == 3
    tab.close()
