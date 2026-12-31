"""Testes completos para src.calibre_service."""

import json
import os
import sqlite3
import subprocess
import threading
from types import SimpleNamespace

import pytest

from media_management.telegram.calibre_service import (
    CalibreCatalog,
    CalibreService,
    invalidate_catalog_cache,
    normalize_text,
)
from media_management.telegram.config import AppConfig


def _make_service(tmp_path, lib_path=None):
    logs = []
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        calibre_library_path=str(lib_path) if lib_path is not None else "",
        calibredb_path="calibredb",
        ebook_meta_path="ebook-meta",
        base_dir=str(tmp_path),
    )
    return CalibreService(cfg, log_callback=logs.append), logs


def test_normalize_empty_and_catalog_len_and_no_size():
    assert normalize_text("") == ""
    cat = CalibreCatalog(
        [
            {"id": 1, "title": "O Senhor dos Anéis: A Sociedade", "authors": "Tolkien", "size": 0},
            {"id": 2, "title": "", "authors": "", "size": 0},
        ]
    )
    assert len(cat) == 2
    assert cat.find_match_by_filename("   .epub", 0) is None
    assert cat.find_match_by_filename("a.epub", 0) is None
    # Sem file_size retorna match direto pelo título curto
    hit = cat.find_match_by_filename("O Senhor dos Anéis - Tolkien.epub", 0)
    assert hit is not None and hit["id"] == 1
    assert cat.find_match_by_filename("Inexistente.epub", 5000) is None


def test_extract_book_metadata_success_and_errors(tmp_path, monkeypatch):
    book = tmp_path / "livro.epub"
    book.write_bytes(b"x" * 100)
    svc, logs = _make_service(tmp_path, tmp_path / "lib")

    def fake_ok(*args, **kwargs):
        return SimpleNamespace(
            stdout="Title: Duna\nAuthor(s): Frank Herbert\nISBN: unknown\nPublisher: Aleph\n"
        )

    monkeypatch.setattr(subprocess, "run", fake_ok)
    meta = svc.extract_book_metadata(str(book))
    assert meta["title"] == "Duna"
    assert meta["publisher"] == "Aleph"
    assert "isbn" not in meta
    assert meta["file_size"] == 100

    def fake_not_found(*args, **kwargs):
        raise FileNotFoundError()

    monkeypatch.setattr(subprocess, "run", fake_not_found)
    meta2 = svc.extract_book_metadata(str(book))
    assert meta2 == {"file_size": 100}
    assert any("não encontrado" in m for m in logs)

    def fake_err(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(subprocess, "run", fake_err)
    svc.extract_book_metadata(str(book))
    assert any("boom" in m for m in logs)


def test_list_books_success_stderr_not_found_and_exception(tmp_path, monkeypatch):
    svc_empty, _ = _make_service(tmp_path, None)
    assert svc_empty.list_books() == []

    svc, logs = _make_service(tmp_path, tmp_path / "lib")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([{"id": 1, "title": "Duna"}]), stderr=""
        ),
    )
    assert svc.list_books("title:Duna") == [{"id": 1, "title": "Duna"}]

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="locked"),
    )
    assert svc.list_books() == []
    assert any("locked" in m for m in logs)

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError())
    )
    assert svc.list_books() == []

    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("x"))
    )
    assert svc.list_books() == []


def test_read_catalog_from_metadata_db_and_load_catalog_fallback(tmp_path, monkeypatch):
    invalidate_catalog_cache()
    svc_no_lib, _ = _make_service(tmp_path, None)
    assert svc_no_lib.load_catalog() is None

    lib_dir = tmp_path / "calibre_lib"
    lib_dir.mkdir()
    db_file = lib_dir / "metadata.db"
    con = sqlite3.connect(str(db_file))
    con.executescript(
        """
        CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE authors (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE books_authors_link (book INTEGER, author INTEGER);
        CREATE TABLE data (book INTEGER, uncompressed_size INTEGER);
        CREATE TABLE identifiers (book INTEGER, type TEXT, val TEXT);
        INSERT INTO books VALUES (1, 'Duna');
        INSERT INTO authors VALUES (1, 'Frank Herbert');
        INSERT INTO books_authors_link VALUES (1, 1);
        INSERT INTO data VALUES (1, 250000);
        INSERT INTO identifiers VALUES (1, 'isbn', '9780441172719');
        """
    )
    con.close()

    svc, _ = _make_service(tmp_path, lib_dir)
    cat = svc.load_catalog(force_refresh=True)
    assert cat is not None and len(cat) == 1

    # Fallback para calibredb list quando metadata.db não existe
    empty_lib = tmp_path / "empty_lib"
    empty_lib.mkdir()
    svc2, _ = _make_service(tmp_path, empty_lib)
    monkeypatch.setattr(svc2, "list_books", lambda q="": [])
    assert svc2.load_catalog(force_refresh=True) is None
    monkeypatch.setattr(
        svc2, "list_books", lambda q="": [{"id": 2, "title": "X", "authors": "", "size": 1}]
    )
    assert svc2.load_catalog(force_refresh=True) is not None
    invalidate_catalog_cache(str(lib_dir))
    invalidate_catalog_cache()


def test_run_subprocess_cancellable_paths(tmp_path, monkeypatch):
    svc, _ = _make_service(tmp_path, tmp_path / "lib")

    class _FakeProc:
        def __init__(self, mode="ok"):
            self.mode = mode
            self.returncode = 0
            self.terminated = False
            self.killed = False
            self.calls = 0

        def communicate(self, timeout=None):
            self.calls += 1
            if self.mode == "timeout" and self.calls == 1:
                raise subprocess.TimeoutExpired("cmd", timeout)
            return "out", "err"

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

        def wait(self, timeout=None):
            return 0

    proc = _FakeProc("ok")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc)
    rc, out, err = svc._run_subprocess_cancellable(["echo"], timeout=5)
    assert (rc, out, err) == (0, "out", "err")

    ev = threading.Event()
    ev.set()
    proc2 = _FakeProc("ok")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc2)
    with pytest.raises(InterruptedError):
        svc._run_subprocess_cancellable(["echo"], timeout=5, cancel_event=ev)
    assert proc2.terminated is True

    proc3 = _FakeProc("timeout")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: proc3)
    with pytest.raises(subprocess.TimeoutExpired):
        svc._run_subprocess_cancellable(["echo"], timeout=0)
    assert proc3.killed is True


def test_add_to_library_all_outcomes(tmp_path, monkeypatch):
    book = tmp_path / "duna.epub"
    book.write_bytes(b"123456")

    # Sem biblioteca
    svc_skip, _ = _make_service(tmp_path, None)
    assert svc_skip.add_to_library(str(book)).status == "skipped"

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir()
    svc, _ = _make_service(tmp_path, lib_dir)

    # 1. Match por ISBN
    monkeypatch.setattr(
        svc,
        "extract_book_metadata",
        lambda p: {"file_size": 1000, "isbn": "978-0-441-17271-9", "title": "Duna"},
    )
    monkeypatch.setattr(
        svc, "list_books", lambda q="": [{"id": 7, "title": "Duna", "size": 1000}]
    )
    res_isbn = svc.add_to_library(str(book))
    assert res_isbn.status == "duplicate" and res_isbn.matched_ids == [7]

    # 2. Match por título+autor+tamanho
    monkeypatch.setattr(
        svc,
        "extract_book_metadata",
        lambda p: {"file_size": 1000, "title": "Duna", "author(s)": "Frank Herbert"},
    )
    res_ta = svc.add_to_library(str(book))
    assert res_ta.status == "duplicate"

    # 3. Título encontrado mas tamanho difere → adiciona com sucesso e remove arquivo
    monkeypatch.setattr(
        svc,
        "list_books",
        lambda q="": [{"id": 8, "title": "Duna", "size": 999_999}],
    )
    monkeypatch.setattr(
        svc, "_run_subprocess_cancellable", lambda *a, **kw: (0, "Added book ids: 9", "")
    )
    res_add = svc.add_to_library(str(book))
    assert res_add.status == "imported"
    assert not os.path.exists(book)

    # Recria arquivo para testar erros
    book.write_bytes(b"123456")
    monkeypatch.setattr(
        svc, "extract_book_metadata", lambda p: {"file_size": 0, "title": "Outro"}
    )
    monkeypatch.setattr(svc, "list_books", lambda q="": [])

    monkeypatch.setattr(
        svc, "_run_subprocess_cancellable", lambda *a, **kw: (1, "", "falha add")
    )
    assert svc.add_to_library(str(book)).status == "error"

    monkeypatch.setattr(
        svc,
        "_run_subprocess_cancellable",
        lambda *a, **kw: (_ for _ in ()).throw(InterruptedError()),
    )
    assert svc.add_to_library(str(book)).status == "skipped"

    monkeypatch.setattr(
        svc,
        "_run_subprocess_cancellable",
        lambda *a, **kw: (_ for _ in ()).throw(FileNotFoundError()),
    )
    assert svc.add_to_library(str(book)).status == "error"

    monkeypatch.setattr(
        svc,
        "_run_subprocess_cancellable",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert svc.add_to_library(str(book)).status == "error"
