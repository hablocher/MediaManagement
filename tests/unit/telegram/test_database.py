"""Testes unitários para src.database (SQLite) e migração de arquivos legados."""

import json

from media_management.telegram.database import ImportedRecord, StateDatabase


def test_sqlite_migration_and_queries(tmp_path):
    state_json = tmp_path / "download_state.json"
    state_json.write_text(json.dumps({"next_message_id": 177211}), encoding="utf-8")

    imported_jsonl = tmp_path / "imported_history.jsonl"
    imported_jsonl.write_text(
        json.dumps(
            {
                "message_id": 177001,
                "filename": "Duna - Frank Herbert.epub",
                "file_size": 3000000,
                "message_date": "2026-12-01T12:00:00+00:00",
                "status": "imported",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    dups_log = tmp_path / "calibre_duplicates.log"
    dups_log.write_text(
        "[2026-08-27T09:26:43] DUPLICADO: 'Os crimes ABC - Agatha Christie.epub'\n",
        encoding="utf-8",
    )

    db = StateDatabase(str(tmp_path / "telegram_downloads.db"))
    db.migrate_legacy_files(
        state_json_path=str(state_json),
        imported_jsonl_path=str(imported_jsonl),
        calibre_log_path=str(dups_log),
        default_start_message_id=100,
    )

    assert db.get_state("next_message_id") == "177211"
    by_id = db.get_imported_by_ids([177001])
    assert 177001 in by_id
    assert by_id[177001].status == "imported"

    norms = db.get_imported_filename_norms()
    assert "duna frank herbert epub" in norms

    dup_norms = db.get_legacy_duplicate_norms()
    assert "os crimes abc agatha christie epub" in dup_norms

    # Testa registro de varredura por período
    scan_id = db.save_period_scan(
        start_date="2026-11-27",
        end_date="2026-12-27",
        items=[
            {
                "message_id": 177001,
                "filename": "Duna - Frank Herbert.epub",
                "ext": ".epub",
                "file_size": 3000000,
                "message_date": "2026-12-01T12:00:00+00:00",
                "status": "imported",
                "status_detail": "Importado (SQLite)",
            },
            {
                "message_id": 177002,
                "filename": "Fundação - Isaac Asimov.epub",
                "ext": ".epub",
                "file_size": 1500000,
                "message_date": "2026-12-02T12:00:00+00:00",
                "status": "pending",
                "status_detail": "Não importado",
            },
        ],
    )
    assert scan_id > 0

    # Testa upsert
    db.upsert_imported_record(
        ImportedRecord(
            message_id=177002,
            filename="Fundação - Isaac Asimov.epub",
            file_size=1500000,
            message_date="2026-12-02T12:00:00+00:00",
            status="imported",
            calibre_id=456,
        )
    )
    updated = db.get_imported_by_ids([177002])[177002]
    assert updated.calibre_id == 456
    assert updated.status == "imported"

    # Testa filtros de consulta do histórico
    found = db.query_imported_files(status="imported", search="fundacao")
    assert len(found) == 1
    assert found[0].message_id == 177002
    assert db.query_imported_files(status="error") == []

    # Testa histórico de buscas (deduplicação + retenção)
    db.record_search_query("duna", keep_last=3)
    db.record_search_query("matrix", keep_last=3)
    db.record_search_query("batman", keep_last=3)
    db.record_search_query("DUNA", keep_last=3)  # move para o topo sem duplicar
    assert db.list_search_history(limit=3) == ["DUNA", "batman", "matrix"]
    db.record_search_query("tolkien", keep_last=3)
    assert db.list_search_history(limit=3) == ["tolkien", "DUNA", "batman"]
