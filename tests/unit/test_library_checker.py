"""Testes da verificação local nas bibliotecas padrão (Calibre, YAC Library e Filmes)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.finder.library_checker import (
    check_book_in_calibre,
    check_comic_in_yac,
    check_item_owned,
)


def test_check_book_in_calibre(tmp_path: Path) -> None:
    lib = tmp_path / "calibre"
    lib.mkdir()
    con = sqlite3.connect(lib / "metadata.db")
    con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
    con.execute("INSERT INTO books (id, title) VALUES (1, 'O Mundo Sombrio')")
    con.commit()
    con.close()

    assert check_book_in_calibre("O Mundo Sombrio - Robert E. Howard.epub", str(lib)) == "O Mundo Sombrio"
    assert check_book_in_calibre("Inexistente.epub", str(lib)) is None


def test_check_comic_in_yac_library_ydb(tmp_path: Path) -> None:
    lib = tmp_path / "comics"
    meta = lib / ".yacreaderlibrary"
    meta.mkdir(parents=True)
    con = sqlite3.connect(meta / "library.ydb")
    con.execute("CREATE TABLE comic (id INTEGER PRIMARY KEY, fileName TEXT)")
    con.execute("INSERT INTO comic (id, fileName) VALUES (1, 'Red Sonja - Berserker (one-shot).cbr')")
    con.commit()
    con.close()

    assert check_comic_in_yac("Red Sonja - Berserker (one-shot).cbr", str(lib)) is not None
    assert check_comic_in_yac("Outro Quadrinho.cbr", str(lib)) is None


def test_check_item_owned_checks_all_configured_libraries(tmp_path: Path) -> None:
    cal_default = tmp_path / "cal_default"
    cal_second = tmp_path / "cal_second"
    cal_default.mkdir()
    cal_second.mkdir()

    for lib, title in ((cal_default, "Duna"), (cal_second, "Fundação")):
        con = sqlite3.connect(lib / "metadata.db")
        con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
        con.execute("INSERT INTO books (id, title) VALUES (1, ?)", (title,))
        con.commit()
        con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting("calibre_library_path", str(cal_default))
        db.finder.set_setting(
            "calibre_libraries",
            [
                {"name": "Principal", "path": str(cal_default)},
                {"name": "Ficção", "path": str(cal_second)},
            ],
        )
        msg_def = check_item_owned(db, "Duna - Frank Herbert.epub")
        assert msg_def is not None and "Principal" in msg_def and "Duna" in msg_def

        msg_sec = check_item_owned(db, "Fundação - Isaac Asimov.epub")
        assert msg_sec is not None and "Ficção" in msg_sec and "Fundação" in msg_sec

        assert check_item_owned(db, "Desconhecido.epub") is None


def test_pick_random_calibre_book_from_multiple_libraries(tmp_path: Path) -> None:
    from media_management.calibre.picker import pick_random_calibre_book_from_libraries

    lib1 = tmp_path / "lib1"
    lib2 = tmp_path / "lib2"
    for lib, title in ((lib1, "Alfa"), (lib2, "Beta")):
        lib.mkdir()
        con = sqlite3.connect(lib / "metadata.db")
        con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT, author_sort TEXT, path TEXT, series_index REAL)")
        con.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, name TEXT)")
        con.execute("CREATE TABLE books_series_link (book INTEGER, series INTEGER)")
        con.execute("CREATE TABLE data (book INTEGER, format TEXT, name TEXT)")
        con.execute("INSERT INTO books VALUES (1, ?, 'Autor', 'Autor/Livro (1)', 1.0)", (title,))
        con.execute("INSERT INTO data VALUES (1, 'EPUB', 'livro')")
        con.commit()
        con.close()

    libs = [{"name": "Lib 1", "path": str(lib1)}, {"name": "Lib 2", "path": str(lib2)}]
    picked = pick_random_calibre_book_from_libraries(libs, keywords=["beta"])
    assert picked is not None
    assert picked["title"] == "Beta"
    assert picked["library_name"] == "Lib 2"
