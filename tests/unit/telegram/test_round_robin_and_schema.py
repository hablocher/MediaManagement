"""Testes para PK composta (channel_id, message_id), sanitização, jitter e import_to_calibre."""

import sqlite3

from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.database import ImportedRecord, StateDatabase
from media_management.telegram.telegram_service import compute_jittered_interval, sanitize_filename


def test_composite_pk_prevents_channel_collision(tmp_path):
    db = StateDatabase(str(tmp_path / "comp.db"))

    # Mesmo message_id (100) em dois canais distintos
    db.upsert_imported_record(
        ImportedRecord(
            channel_id=-1001,
            message_id=100,
            filename="Livro A.epub",
            file_size=1000,
            message_date="",
            status="imported",
        )
    )
    db.upsert_imported_record(
        ImportedRecord(
            channel_id=-1002,
            message_id=100,
            filename="Livro B.pdf",
            file_size=2000,
            message_date="",
            status="downloaded_only",
        )
    )

    rec_a = db.get_imported_by_ids([100], channel_id=-1001)[100]
    rec_b = db.get_imported_by_ids([100], channel_id=-1002)[100]
    assert rec_a.filename == "Livro A.epub"
    assert rec_a.status == "imported"
    assert rec_b.filename == "Livro B.pdf"
    assert rec_b.status == "downloaded_only"


def test_legacy_single_pk_migrates_to_composite_preserving_rows(tmp_path):
    db_path = tmp_path / "legacy.db"
    con = sqlite3.connect(str(db_path))
    con.executescript(
        """
        CREATE TABLE imported_files (
            message_id INTEGER PRIMARY KEY,
            filename TEXT NOT NULL,
            filename_norm TEXT NOT NULL,
            ext TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            message_date TEXT,
            status TEXT NOT NULL,
            calibre_id INTEGER,
            source TEXT NOT NULL DEFAULT 'download',
            details TEXT,
            processed_at TEXT NOT NULL
        );
        INSERT INTO imported_files VALUES (
            777, 'Antigo.epub', 'antigo epub', '.epub', 500, '', 'imported', 12, 'download', '', '2026-01-01'
        );
        """
    )
    con.close()

    db = StateDatabase(str(db_path))
    rows = db.get_all_imported()
    assert 777 in rows
    assert rows[777].filename == "Antigo.epub"


def test_import_to_calibre_flag_in_channel_config():
    base = AppConfig(api_id=1, api_hash="x", database_file="t.db")
    ch_no_cal = ChannelConfig(
        channel_id=-1009,
        name="PDFs",
        download_path="D:/PDFs",
        import_to_calibre=False,
        calibre_library_path="D:/Calibre/Lib",
    )
    eff = ch_no_cal.to_app_config(base)
    assert eff.calibre_library_path == ""

    ch_with_cal = ChannelConfig(
        channel_id=-1008,
        name="Livros",
        download_path="D:/Livros",
        import_to_calibre=True,
        calibre_library_path="D:/Calibre/Lib",
    )
    assert ch_with_cal.to_app_config(base).calibre_library_path == "D:/Calibre/Lib"


def test_sanitize_filename_and_jitter():
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename('Livro: "Teste"*?.epub') == "Livro_ _Teste___.epub"
    assert sanitize_filename("", fallback="sem_nome.epub") == "sem_nome.epub"

    assert compute_jittered_interval(0, 25) == 0.0
    for _ in range(20):
        val = compute_jittered_interval(10.0, 25)
        assert 7.5 <= val <= 12.5
