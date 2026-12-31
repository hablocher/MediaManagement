"""Testes das integrações bidirecionais (Fases 1, 2 e 3)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.integrations.pipeline import (
    get_collection_search_query,
    get_finder_status_for_file,
    get_telegram_origin_for_file,
    index_file_in_finder,
    list_unified_library,
)


def test_index_file_and_finder_status(tmp_path: Path) -> None:
    db_path = tmp_path / "unified.db"
    sample = tmp_path / "Batman Vol. 01.cbz"
    sample.write_bytes(b"fake-cbz")

    with UnifiedDatabase(db_path) as db:
        assert index_file_in_finder(db, sample) is True

        status = get_finder_status_for_file(db, sample)
        assert status["in_local_cache"] is True
        assert status["is_read"] is False
        assert status["is_favorite"] is False

        db.finder.mark_file_read(str(sample.parent), sample.name)
        db.finder.add_favorite(str(sample), label="Batman 1")

        status_after = get_finder_status_for_file(db, sample)
        assert status_after["is_read"] is True
        assert status_after["is_favorite"] is True

        # Busca instantânea FTS5 encontra o arquivo indexado
        results = db.finder.search_instant("Batman")
        assert any(r["name"] == sample.name for r in results)


def test_telegram_origin_and_unified_library(tmp_path: Path) -> None:
    db_path = tmp_path / "unified.db"
    dl_dir = tmp_path / "downloads"
    dl_dir.mkdir()
    comic = dl_dir / "Sandman #01.cbr"
    comic.write_bytes(b"fake-cbr")

    with UnifiedDatabase(db_path) as db:
        now = datetime.now(timezone.utc).isoformat()
        with db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT INTO channels (channel_id, name, download_path, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (100, "QuadrinhosHQ", str(dl_dir), now, now),
            )
            conn.execute(
                """
                INSERT INTO imported_files (
                    channel_id, message_id, filename, filename_norm, ext,
                    file_size, status, source, processed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (100, 1, comic.name, comic.name.lower(), ".cbr", 8, "downloaded", "download", now),
            )

        origin = get_telegram_origin_for_file(db, comic)
        assert origin is not None
        assert origin["channel_name"] == "QuadrinhosHQ"
        assert origin["message_id"] == 1

        unified_all = list_unified_library(db, source_filter="all")
        assert any(item["name"] == comic.name for item in unified_all)

        unified_tg = list_unified_library(db, source_filter="telegram", query="Sandman")
        assert len(unified_tg) == 1
        assert "QuadrinhosHQ" in unified_tg[0]["source"]


def test_collection_search_query() -> None:
    assert "Quarteto" in get_collection_search_query("Quarteto Fantastico - Volume 01.cbr")
    assert get_collection_search_query("Sandman #01.cbz").lower().startswith("sandman")
