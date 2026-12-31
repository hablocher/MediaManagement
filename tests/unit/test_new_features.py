"""Testes das novas funcionalidades: v6 wishlist/dismiss/canal, SmartOrganizer vídeo, backup e link t.me."""

from __future__ import annotations

import json
from pathlib import Path

from media_management.backup import export_settings_backup, import_settings_backup
from media_management.database import UnifiedDatabase
from media_management.plugins.base import PluginContext
from media_management.plugins.builtin.smart_organizer import SmartOrganizerPlugin
from media_management.telegram.service.models import GlobalSearchResult
from media_management.telegram.suggestion_pool import SuggestionPoolRepository
from media_management.ui.suggestion_tab import SuggestionTab


def test_migration_v6_wishlist_dismiss_and_channel_filter(tmp_path: Path) -> None:
    with UnifiedDatabase(tmp_path / "u.db") as db:
        versions = [
            int(r[0])
            for r in db.finder._conn.execute("SELECT version FROM schema_migrations").fetchall()
        ]
        assert 6 in versions

        repo = SuggestionPoolRepository(db)
        repo.add_results(
            [
                GlobalSearchResult(-1001, "Canal A", 1, "", "2026-01-01T10:00:00", "Item1.cbr", ".cbr", 10),
                GlobalSearchResult(-1002, "Canal B", 2, "", "2026-01-02T10:00:00", "Item2.cbr", ".cbr", 10),
            ]
        )

        channels = repo.list_channels()
        assert len(channels) == 2

        rows_b, total_b = repo.search(channel_id=-1002)
        assert total_b == 1
        assert rows_b[0][0].filename == "Item2.cbr"

        repo.set_wishlisted(-1001, 1, True)
        wl, wl_total = repo.search(wishlisted_only=True)
        assert wl_total == 1
        assert wl[0][0].filename == "Item1.cbr"

        repo.set_dismissed(-1002, 2, True)
        rem, rem_total = repo.search()
        assert rem_total == 1
        assert rem[0][0].filename == "Item1.cbr"


def test_build_telegram_link() -> None:
    assert SuggestionTab.build_telegram_link(-1001197062299, 95430) == "https://t.me/c/1197062299/95430"


def test_smart_organizer_routes_cartoon_series_movie_via_classifier(tmp_path: Path) -> None:
    plugin = SmartOrganizerPlugin()
    with UnifiedDatabase(tmp_path / "u.db") as db:
        db.finder.set_setting("cartoon_library_path", str(tmp_path / "cartoons"))
        db.finder.set_setting("series_library_path", str(tmp_path / "series"))
        db.finder.set_setting("movie_library_path", str(tmp_path / "movies"))

        ctx_cartoon = PluginContext(
            file_path=tmp_path / "Desenho 1x3.mp4", media_type="movie", db=db, config={}
        )
        ctx_series = PluginContext(
            file_path=tmp_path / "Show.S01E02.mkv", media_type="movie", db=db, config={}
        )
        ctx_movie = PluginContext(
            file_path=tmp_path / "Filme Epico (2024).mkv", media_type="movie", db=db, config={}
        )
        assert plugin._target_root_for("movie", {}, ctx=ctx_cartoon) == tmp_path / "cartoons"
        assert plugin._target_root_for("movie", {}, ctx=ctx_series) == tmp_path / "series"
        assert plugin._target_root_for("movie", {}, ctx=ctx_movie) == tmp_path / "movies"


def test_backup_export_import_excludes_secrets(tmp_path: Path) -> None:
    backup_file = tmp_path / "backup.json"
    with UnifiedDatabase(tmp_path / "src.db") as src_db:
        src_db.finder.set_setting("ui_theme", "nord_mid")
        src_db.finder.set_setting("tmdb_api_key", "SECRET_KEY_123")
        src_db.finder.set_setting("api_hash", "SECRET_HASH")
        counts = export_settings_backup(src_db, backup_file)
        assert counts["settings"] >= 1

    raw = json.loads(backup_file.read_text(encoding="utf-8"))
    assert "tmdb_api_key" not in raw["settings"]
    assert "api_hash" not in raw["settings"]
    assert raw["settings"]["ui_theme"] == "nord_mid"

    with UnifiedDatabase(tmp_path / "dst.db") as dst_db:
        imported = import_settings_backup(dst_db, backup_file)
        assert imported["settings"] >= 1
        assert dst_db.finder.get_setting("ui_theme") == "nord_mid"
        assert dst_db.finder.get_setting("tmdb_api_key") is None
