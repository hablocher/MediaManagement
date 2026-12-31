"""Testes unitários para src.state."""

from media_management.telegram.state import ImportedRecord, StateRepository


def test_state_id_and_advance(tmp_path):
    repo = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(tmp_path / "dups.log"),
        default_start_message_id=100,
    )

    assert repo.load_next_message_id() == 100
    repo.save_next_message_id(200)
    assert repo.load_next_message_id() == 200

    # Não deve retroceder
    assert repo.advance_next_message_id(150) is False
    assert repo.load_next_message_id() == 200

    # Deve avançar
    assert repo.advance_next_message_id(205) is True
    assert repo.load_next_message_id() == 205


def test_imported_history_and_duplicates_log(tmp_path):
    dups_log = tmp_path / "dups.log"
    dups_log.write_text(
        "[2026-08-27T09:26:43] DUPLICADO: 'Os crimes ABC - Agatha Christie.epub'\n"
        "  Title: Os crimes ABC\n",
        encoding="utf-8",
    )

    repo = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(dups_log),
    )

    repo.log_imported_record(
        ImportedRecord(
            message_id=501,
            filename="Duna - Frank Herbert.epub",
            file_size=123456,
            message_date="2026-12-01T10:00:00+00:00",
            status="imported",
        )
    )
    history = repo.load_imported_history_by_id()
    assert 501 in history
    assert history[501].status == "imported"
    assert repo.find_imported_status(501) == "imported"

    dups = repo.load_duplicate_filenames()
    assert "os crimes abc agatha christie epub" in dups
