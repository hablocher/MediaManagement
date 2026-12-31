"""Testes unitários do sistema de plugins, SmartOrganizer e CalibrePicker."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

from media_management.database import UnifiedDatabase
from media_management.finder.calibre_picker import pick_random_calibre_book
from media_management.plugins import PluginManager
from media_management.plugins.builtin import CalibreImporterPlugin, SmartOrganizerPlugin


def test_plugin_manager_register_config_and_undo(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    target_sub = dst_root / "Marvel" / "Indiana Jones"
    src_dir.mkdir()
    target_sub.mkdir(parents=True)

    comic = src_dir / "Indiana Jones #02.cbr"
    comic.write_bytes(b"cbr-data")

    with UnifiedDatabase(db_path) as db:
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        mgr.save_plugin_settings(
            "smart_organizer",
            enabled=True,
            priority=20,
            config={
                "mode": "auto_move",
                "confidence_threshold": 0.75,
                "max_depth": 3,
                "comic_target_root": str(dst_root),
                "movie_target_root": "",
                "use_ai": False,
            },
        )
        results = mgr.process_file(comic)
        assert len(results) == 1
        assert results[0].action == "moved"
        moved_to = Path(results[0].destination or "")
        assert moved_to.exists()
        assert not comic.exists()

        actions = mgr.list_actions()
        assert len(actions) == 1
        ok, _msg = mgr.undo_move(int(actions[0]["id"]))
        assert ok is True
        assert comic.exists()
        assert not moved_to.exists()


def test_smart_organizer_dry_run_default_does_not_move(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    (dst_root / "DC" / "Batman").mkdir(parents=True)
    src_dir.mkdir()

    comic = src_dir / "Batman #01.cbz"
    comic.write_bytes(b"cbz-data")

    with UnifiedDatabase(db_path) as db:
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        mgr.save_plugin_settings(
            "smart_organizer",
            enabled=True,
            priority=20,
            config={
                "mode": "simulate",
                "confidence_threshold": 0.75,
                "max_depth": 3,
                "comic_target_root": str(dst_root),
                "movie_target_root": "",
                "use_ai": False,
            },
        )
        results = mgr.process_file(comic)
        assert results[0].action == "simulated"
        assert comic.exists()  # Dry-run nunca move!


def test_smart_organizer_ignores_single_letter_index_folders(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    (dst_root / "Volumes Unicos" / "E").mkdir(parents=True)
    (dst_root / "Volumes Unicos" / "T").mkdir(parents=True)
    src_dir.mkdir()

    comic = src_dir / "Terry e os Piratas 01 (2024) (JBraga).cbz"
    comic.write_bytes(b"cbz-data")

    with UnifiedDatabase(db_path) as db:
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        mgr.save_plugin_settings(
            "smart_organizer",
            enabled=True,
            priority=20,
            config={
                "mode": "simulate",
                "confidence_threshold": 0.75,
                "max_depth": 3,
                "comic_target_root": str(dst_root),
                "movie_target_root": "",
                "use_ai": False,
            },
        )
        results = mgr.process_file(comic)
        assert results[0].action == "needs_review"
        assert results[0].destination is None


def test_smart_organizer_gemini_fallback_mocked(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    (dst_root / "Vertigo" / "Sandman").mkdir(parents=True)
    src_dir.mkdir()

    comic = src_dir / "Obras_Misteriosas_Parte_1.cbr"
    comic.write_bytes(b"cbr-data")

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": '{"folder": "Vertigo/Sandman", "confidence": 0.91, "reason": "Match"}'
                        }
                    ]
                }
            }
        ]
    }

    with (
        UnifiedDatabase(db_path) as db,
        patch.dict("os.environ", {"GEMINI_API_KEY": "fake-key"}),
        patch("media_management.plugins.builtin.smart_organizer.requests.post", return_value=fake_resp),
    ):
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        mgr.save_plugin_settings(
            "smart_organizer",
            enabled=True,
            priority=20,
            config={
                "mode": "simulate",
                "confidence_threshold": 0.75,
                "max_depth": 3,
                "comic_target_root": str(dst_root),
                "movie_target_root": "",
                "use_ai": True,
                "gemini_model": "gemini-2.5-flash",
            },
        )
        results = mgr.process_file(comic)
        assert results[0].action == "simulated"
        assert "Sandman" in (results[0].destination or "")
        assert results[0].confidence == 0.91


def test_calibre_importer_simulate(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    book = tmp_path / "Duna.epub"
    book.write_bytes(b"epub")
    with UnifiedDatabase(db_path) as db:
        mgr = PluginManager(db)
        mgr.register(CalibreImporterPlugin(), enabled_by_default=True, priority=10)
        mgr.save_plugin_settings(
            "calibre_importer",
            enabled=True,
            priority=10,
            config={"mode": "simulate", "library_path": str(tmp_path)},
        )
        results = mgr.process_file(book)
        assert results[0].action == "simulated"


def test_pick_random_calibre_book_readonly(tmp_path: Path) -> None:
    lib = tmp_path / "calibre_lib"
    book_dir = lib / "Frank Herbert" / "Duna (1)"
    book_dir.mkdir(parents=True)
    epub = book_dir / "Duna - Frank Herbert.epub"
    epub.write_bytes(b"epub")
    cover = book_dir / "cover.jpg"
    cover.write_bytes(b"jpg")

    con = sqlite3.connect(lib / "metadata.db")
    con.executescript(
        """
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author_sort TEXT, path TEXT, series_index REAL);
        CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_series_link (book INTEGER, series INTEGER);
        CREATE TABLE data (book INTEGER, format TEXT, name TEXT);
        """
    )
    con.execute(
        "INSERT INTO books VALUES (1, 'Duna', 'Herbert, Frank', 'Frank Herbert/Duna (1)', 1.0)"
    )
    con.execute("INSERT INTO series VALUES (1, 'Duna')")
    con.execute("INSERT INTO books_series_link VALUES (1, 1)")
    con.execute("INSERT INTO data VALUES (1, 'EPUB', 'Duna - Frank Herbert')")
    con.commit()
    con.close()

    picked = pick_random_calibre_book(lib, keywords=["Duna"])
    assert picked is not None
    assert picked["title"] == "Duna"
    assert picked["series"] == "Duna"
    assert picked["format"] == "EPUB"
    assert Path(picked["file_path"]) == epub
    assert Path(picked["cover_path"]) == cover
