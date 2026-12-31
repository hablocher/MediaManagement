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


def test_check_item_owned_uses_default_libraries(tmp_path: Path) -> None:
    cal_lib = tmp_path / "cal"
    cal_lib.mkdir()
    con = sqlite3.connect(cal_lib / "metadata.db")
    con.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT)")
    con.execute("INSERT INTO books (id, title) VALUES (1, 'Duna')")
    con.commit()
    con.close()

    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting("calibre_library_path", str(cal_lib))
        msg = check_item_owned(db, "Duna - Frank Herbert.epub")
        assert msg is not None and "Calibre" in msg and "Duna" in msg
        assert check_item_owned(db, "Desconhecido.epub") is None
