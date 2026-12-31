"""Testes da camada SQLite unificada e migração de bancos legados."""

from pathlib import Path

from media_management.database import UnifiedDatabase, migrate_legacy_dbs
from media_management.finder.database import Database as FinderDatabase
from media_management.integrations import register_download_folder_in_finder
from media_management.telegram.config import ChannelConfig
from media_management.telegram.database import StateDatabase as TelegramDatabase


def test_unified_database_creates_both_schemas(tmp_path: Path) -> None:
    db_path = tmp_path / "media_management.db"
    with UnifiedDatabase(db_path) as db:
        db.finder.set_setting("folders", [str(tmp_path)])
        db.finder.add_favorite(str(tmp_path / "book.epub"), label="Book")
        db.telegram.upsert_channel(
            ChannelConfig(channel_id=12345, name="Canal Teste", download_path=str(tmp_path))
        )

    assert db_path.exists()
    with UnifiedDatabase(db_path) as db:
        assert db.finder.get_setting("folders") == [str(tmp_path)]
        assert len(db.finder.list_favorites()) == 1
        channels = db.telegram.list_channels()
        assert len(channels) == 1
        assert channels[0].name == "Canal Teste"


def test_migrate_legacy_dbs_is_readonly_and_idempotent(tmp_path: Path) -> None:
    legacy_finder = tmp_path / "media_finder.db"
    legacy_telegram = tmp_path / "telegram_downloads.db"
    target = tmp_path / "media_management.db"

    f_db = FinderDatabase(legacy_finder)
    f_db.set_setting("exclude_prefix", "_DONE_")
    f_db.add_favorite(str(tmp_path / "movie.mkv"), label="Movie")
    f_db.close()

    t_db = TelegramDatabase(str(legacy_telegram))
    t_db.upsert_channel(ChannelConfig(channel_id=99, name="Livros", download_path=str(tmp_path)))
    t_db.close()

    first = migrate_legacy_dbs(target, legacy_finder, legacy_telegram)
    assert first.finder_copied["settings"] == 1
    assert first.finder_copied["favorites"] == 1
    assert first.telegram_copied["channels"] == 1

    # Segunda execução deve ser idempotente
    second = migrate_legacy_dbs(target, legacy_finder, legacy_telegram)
    assert second.total_rows == 0

    with UnifiedDatabase(target) as db:
        assert db.finder.get_setting("exclude_prefix") == "_DONE_"
        assert db.finder.list_favorites()[0]["label"] == "Movie"
        assert db.telegram.list_channels()[0].name == "Livros"


def test_register_download_folder_in_finder_no_duplicates(tmp_path: Path) -> None:
    target = tmp_path / "media_management.db"
    dl_dir = tmp_path / "downloads"
    with UnifiedDatabase(target) as db:
        folders_1 = register_download_folder_in_finder(db, dl_dir)
        folders_2 = register_download_folder_in_finder(db, dl_dir)
    assert folders_1 == [str(dl_dir)]
    assert folders_2 == [str(dl_dir)]
