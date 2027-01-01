"""Testes de mark_item_consumed (comics L_, vídeos W_ + legenda, livros tag Calibre)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from media_management.database import UnifiedDatabase
from media_management.finder.mark_consumed import mark_item_consumed
from media_management.finder.watch_tracker import WatchTracker


def test_mark_comic_adds_prefix_and_updates_history(tmp_path: Path) -> None:
    hq = tmp_path / "Aliens #01.cbr"
    hq.write_bytes(b"cbr")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.add_history(str(hq))
        res = mark_item_consumed(db, str(hq))
        assert res.renamed is True
        expected = tmp_path / "L_Aliens #01.cbr"
        assert expected.exists()
        assert not hq.exists()
        assert str(expected) in db.finder.get_history(limit=10)

        # Idempotente: não duplica L_L_
        res2 = mark_item_consumed(db, str(expected))
        assert res2.renamed is False
        assert expected.exists()


def test_mark_video_adds_w_prefix_renames_subtitle_and_tracks_episode(tmp_path: Path) -> None:
    vid = tmp_path / "Show.S01E02.mkv"
    sub = tmp_path / "Show.S01E02.srt"
    vid.write_bytes(b"mkv")
    sub.write_bytes(b"srt")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        res = mark_item_consumed(db, str(vid))
        assert res.renamed is True
        assert (tmp_path / "W_Show.S01E02.mkv").exists()
        assert (tmp_path / "W_Show.S01E02.srt").exists()
        assert not vid.exists()
        assert not sub.exists()
        assert WatchTracker(db).get_next_episode("Show") == (1, 3)


def test_mark_book_tags_calibre_preserving_existing_tags(tmp_path: Path) -> None:
    lib = tmp_path / "calibre"
    book_dir = lib / "Autor" / "Duna (42)"
    book_dir.mkdir(parents=True)
    epub = book_dir / "Duna.epub"
    epub.write_bytes(b"epub")

    con = sqlite3.connect(lib / "metadata.db")
    con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, path TEXT)")
    con.execute("CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT)")
    con.execute("CREATE TABLE books_tags_link (book INTEGER, tag INTEGER)")
    con.execute("INSERT INTO books VALUES (42, 'Autor/Duna (42)')")
    con.execute("INSERT INTO tags VALUES (1, 'Ficção')")
    con.execute("INSERT INTO books_tags_link VALUES (42, 1)")
    con.commit()
    con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting("calibre_library_path", str(lib))
        with patch(
            "media_management.finder.mark_consumed.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
        ) as mock_run:
            res = mark_item_consumed(db, str(epub))
            assert res.calibre_tagged is True
            cmd = mock_run.call_args[0][0]
            assert "tags:Ficção,LIDO" in cmd


def test_mark_comic_updates_yac_library_ydb(tmp_path: Path) -> None:
    lib_root = tmp_path / "Quadrinhos"
    sub = lib_root / "DC" / "Batman"
    sub.mkdir(parents=True)
    ydb_dir = lib_root / ".yacreaderlibrary"
    ydb_dir.mkdir()
    ydb = ydb_dir / "library.ydb"

    hq = sub / "Batman #01.cbr"
    hq.write_bytes(b"cbr")

    con = sqlite3.connect(ydb)
    con.execute("CREATE TABLE comic_info (id INTEGER PRIMARY KEY, read INTEGER, hasBeenOpened INTEGER)")
    con.execute("CREATE TABLE comic (id INTEGER PRIMARY KEY, parentId INTEGER, comicInfoId INTEGER, fileName TEXT, path TEXT)")
    con.execute("INSERT INTO comic_info VALUES (10, 0, 0)")
    con.execute("INSERT INTO comic VALUES (1, 1, 10, 'Batman #01.cbr', '/DC/Batman/Batman #01.cbr')")
    con.commit()
    con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        # Configurado apontando diretamente para .yacreaderlibrary (caso real do usuário)
        db.finder.set_setting(
            "yac_libraries",
            [{"name": "Quadrinhos 1", "path": str(ydb_dir), "default": True}],
        )
        res = mark_item_consumed(db, str(hq))
        assert res.renamed is True
        assert res.yac_marked is True
        assert (sub / "L_Batman #01.cbr").exists()

    con = sqlite3.connect(ydb)
    read_val, opened_val = con.execute("SELECT read, hasBeenOpened FROM comic_info WHERE id = 10").fetchone()
    fname, rel_path = con.execute("SELECT fileName, path FROM comic WHERE id = 1").fetchone()
    con.close()
    assert (read_val, opened_val) == (1, 1)
    assert fname == "L_Batman #01.cbr"
    assert rel_path == "/DC/Batman/L_Batman #01.cbr"


def test_mark_pdf_inside_yac_and_unmark_reverts_ydb(tmp_path: Path) -> None:
    from media_management.finder.mark_consumed import sync_yac_read_status, unmark_item_consumed

    lib_root = tmp_path / "Quadrinhos"
    sub = lib_root / "Vertigo"
    sub.mkdir(parents=True)
    ydb_dir = lib_root / ".yacreaderlibrary"
    ydb_dir.mkdir()
    ydb = ydb_dir / "library.ydb"

    pdf = sub / "Sandman #01.pdf"
    pdf.write_bytes(b"pdf")
    l_cbr = sub / "L_Preacher #01.cbr"
    l_cbr.write_bytes(b"cbr")

    con = sqlite3.connect(ydb)
    con.execute("CREATE TABLE comic_info (id INTEGER PRIMARY KEY, read INTEGER, hasBeenOpened INTEGER)")
    con.execute("CREATE TABLE comic (id INTEGER PRIMARY KEY, parentId INTEGER, comicInfoId INTEGER, fileName TEXT, path TEXT)")
    con.execute("INSERT INTO comic_info VALUES (1, 0, 0)")
    con.execute("INSERT INTO comic_info VALUES (2, 0, 0)")
    con.execute("INSERT INTO comic VALUES (1, 1, 1, 'Sandman #01.pdf', '/Vertigo/Sandman #01.pdf')")
    con.execute("INSERT INTO comic VALUES (2, 1, 2, 'L_Preacher #01.cbr', '/Vertigo/L_Preacher #01.cbr')")
    con.commit()
    con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting(
            "yac_libraries",
            [{"name": "Quadrinhos", "path": str(ydb_dir), "default": True}],
        )
        # .pdf dentro da biblioteca YAC é tratado como comic (L_ + read=1 no YAC)
        res = mark_item_consumed(db, str(pdf))
        assert res.media_type == "comic"
        assert res.renamed is True
        assert res.yac_marked is True
        l_pdf = sub / "L_Sandman #01.pdf"
        assert l_pdf.exists()

        # Desmarcar remove L_ e volta read=0 no YAC
        unres = unmark_item_consumed(db, str(l_pdf))
        assert unres.renamed is True
        assert unres.yac_marked is True
        assert pdf.exists()
        assert l_pdf.name not in db.finder.get_read_files(str(sub))

        # sync_yac_read_status encontra L_Preacher #01.cbr e marca no DB + YAC
        stats = sync_yac_read_status(db)
        assert stats["found"] == 1
        assert stats["db_marked"] == 1
        assert stats["yac_updated"] == 1

    con = sqlite3.connect(ydb)
    r1 = con.execute("SELECT read FROM comic_info WHERE id = 1").fetchone()[0]
    r2 = con.execute("SELECT read FROM comic_info WHERE id = 2").fetchone()[0]
    p1 = con.execute("SELECT path FROM comic WHERE id = 1").fetchone()[0]
    con.close()
    assert r1 == 0
    assert r2 == 1
    assert p1 == "/Vertigo/Sandman #01.pdf"


