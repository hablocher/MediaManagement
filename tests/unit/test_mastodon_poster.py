"""Testes da publicação padronizada no Mastodon (REST API + upload de capa)."""

from __future__ import annotations

import json
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from media_management.database import UnifiedDatabase
from media_management.integrations.mastodon_poster import (
    extract_cover_image,
    format_media_post,
    post_media_consumed_if_enabled,
    post_status,
)


def test_format_media_post_sanitizes_and_detects_types() -> None:
    comic = format_media_post(r"L:\Privado\L_Blade_Runner_v2_01_(2026)_[Scan].cbz", media_type="comic")
    assert "Privado" not in comic
    assert "Scan" not in comic
    assert ".cbz" not in comic
    assert comic.startswith("📚 Acabei de ler: Blade Runner v2 01 (2026)")

    book = format_media_post("Duna - Frank Herbert.epub", media_type="book")
    assert book.startswith("📖 Acabei de ler: Duna - Frank Herbert")

    movie = format_media_post("W_Night.of.the.Blood.Beast.1958.DVDRip.x264.mkv", media_type="movie")
    assert movie.startswith("🎬 Acabei de assistir: Night of the Blood Beast 1958")
    assert "DVDRip" not in movie

    series = format_media_post("W_Breaking.Bad.S01E01.1080p.WEB-DL.mkv", media_type="movie")
    assert series.startswith("📺 Acabei de assistir: Breaking Bad S01E01")
    for post in (comic, book, movie, series):
        assert "Copyright MediaManagement — https://github.com/hablocher/MediaManagement" in post
        assert len(post) <= 500


def test_post_status_missing_credentials(monkeypatch) -> None:
    monkeypatch.delenv("MASTODON_INSTANCE_URL", raising=False)
    monkeypatch.delenv("MASTODON_ACCESS_TOKEN", raising=False)
    res = post_status("Teste")
    assert res.ok is False
    assert "MASTODON_INSTANCE_URL" in res.message


def test_post_with_cover_and_auto_hook_mocked(tmp_path: Path, monkeypatch) -> None:
    cbz = tmp_path / "L_Hero #01.cbz"
    with zipfile.ZipFile(cbz, "w") as zf:
        zf.writestr("002.jpg", b"page2")
        zf.writestr("001.jpg", b"\xff\xd8\xff\xe0cover")

    cover = extract_cover_image(cbz)
    assert cover is not None and cover[1] == "001.jpg"

    monkeypatch.setenv("MASTODON_INSTANCE_URL", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "fake_token")

    calls = []

    class _FakeResp:
        def __init__(self, body: dict):
            self._body = body

        def __enter__(self):
            return BytesIO(json.dumps(self._body).encode("utf-8"))

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=15):
        calls.append(req.full_url)
        assert req.headers.get("Authorization") == "Bearer fake_token"
        if req.full_url.endswith("/api/v2/media"):
            return _FakeResp({"id": "555"})
        payload = json.loads(req.data.decode("utf-8"))
        assert payload["media_ids"] == ["555"]
        assert "Hero #01" in payload["status"]
        return _FakeResp({"id": "999", "url": "https://mastodon.example/@u/999"})

    with UnifiedDatabase(tmp_path / "u.db") as db:
        assert post_media_consumed_if_enabled(db, str(cbz), media_type="comic", async_send=False) is None
        db.finder.set_setting("mastodon_auto_post", True)
        with patch("media_management.integrations.mastodon_poster.urllib.request.urlopen", _fake_urlopen):
            res = post_media_consumed_if_enabled(db, str(cbz), media_type="comic", async_send=False)
        last = db.finder.get_setting("mastodon_last_status", "")

    assert res is not None and res.ok is True
    assert res.media_uploaded is True
    assert res.status_id == "999"
    assert "✅" in str(last) and "[capa]" in str(last)
    assert calls == [
        "https://mastodon.example/api/v2/media",
        "https://mastodon.example/api/v1/statuses",
    ]


def test_extract_cover_prefers_yac_library_cache(tmp_path: Path) -> None:
    import sqlite3

    lib_root = tmp_path / "Quadrinhos"
    sub = lib_root / "DC"
    sub.mkdir(parents=True)
    ydb_dir = lib_root / ".yacreaderlibrary"
    covers_dir = ydb_dir / "covers"
    covers_dir.mkdir(parents=True)

    # .cbr vazio (sem extração RAR) — a capa vem 100% do cache do YAC
    cbr = sub / "L_Batman #01.cbr"
    cbr.write_bytes(b"fake")
    cover_file = covers_dir / "abc123.jpg"
    cover_file.write_bytes(b"\xff\xd8\xff\xe0yac_cover")

    ydb = ydb_dir / "library.ydb"
    con = sqlite3.connect(ydb)
    con.execute("CREATE TABLE comic_info (id INTEGER PRIMARY KEY, hash TEXT)")
    con.execute("CREATE TABLE comic (id INTEGER PRIMARY KEY, comicInfoId INTEGER, path TEXT)")
    con.execute("INSERT INTO comic_info VALUES (1, 'abc123')")
    con.execute("INSERT INTO comic VALUES (1, 1, '/DC/Batman #01.cbr')")
    con.commit()
    con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting(
            "yac_libraries",
            [{"name": "Q1", "path": str(ydb_dir), "default": True}],
        )
        cov = extract_cover_image(cbr, db=db)

    assert cov is not None
    assert cov[0] == b"\xff\xd8\xff\xe0yac_cover"
    assert cov[1] == "abc123.jpg"
    assert cov[2] == "image/jpeg"

