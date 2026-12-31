"""Testes unitários para FTS5, tags, presets, estatísticas, progresso e TMDb cache/env."""

from unittest.mock import MagicMock, patch

import pytest

from media_management.finder.config_manager import ConfigManager
from media_management.finder.database import Database
from media_management.finder.library_service import LibraryService
from media_management.finder.movie_poster import MoviePosterFetcher


class TestFTS5AndLibraryService:
    def test_instant_search_fts5_and_empty_query(self):
        with Database(":memory:") as db:
            db.replace_folder_cache(
                "/lib",
                "h",
                1.0,
                [
                    {"path": "/lib/batman_year_one.cbz", "name": "batman_year_one.cbz"},
                    {"path": "/lib/superman_red_son.cbz", "name": "superman_red_son.cbz"},
                    {"path": "/lib/batman_dark_knight.cbz", "name": "batman_dark_knight.cbz"},
                ],
            )
            svc = LibraryService(db)
            assert svc.instant_search("") == []
            assert svc.instant_search("   ") == []
            assert len(svc.instant_search("batman")) == 2
            assert len(svc.instant_search("batman dark")) == 1
            assert svc.instant_search("nonexistent") == []

    def test_favorites_toggle(self):
        with Database(":memory:") as db:
            svc = LibraryService(db)
            assert svc.toggle_favorite("/comics/01.cbz") is True
            assert len(svc.list_favorites()) == 1
            assert svc.toggle_favorite("/comics/01.cbz") is False
            assert svc.list_favorites() == []

    def test_tags_crud(self):
        with Database(":memory:") as db:
            svc = LibraryService(db)
            tags = svc.add_tags("/m/dune.mkv", ["Sci-Fi", "4K", "  "])
            assert tags == ["4k", "sci-fi"]
            assert svc.find_by_tag("sci-fi") == ["/m/dune.mkv"]

            svc.remove_tag("/m/dune.mkv", "4k")
            assert svc.get_file_tags("/m/dune.mkv") == ["sci-fi"]

    def test_presets_crud(self):
        with Database(":memory:") as db:
            svc = LibraryService(db)
            with pytest.raises(ValueError):
                svc.save_preset("   ", {})

            svc.save_preset("Quadrinhos", {"keywords": "batman", "use_sequence": True})
            assert svc.list_presets() == ["Quadrinhos"]
            assert svc.load_preset("Quadrinhos")["keywords"] == "batman"
            assert svc.load_preset("Inexistente") is None

            svc.delete_preset("Quadrinhos")
            assert svc.list_presets() == []

    def test_stats_and_collection_progress(self, tmp_path):
        folder = tmp_path / "Sandman"
        folder.mkdir()
        (folder / "01.cbz").touch()
        (folder / "02.cbz").touch()
        (folder / "03.cbz").touch()

        with Database(":memory:") as db:
            svc = LibraryService(db)
            svc.record_file_opened(str(folder / "01.cbz"))
            svc.record_file_opened(str(folder / "02.cbz"))
            svc.mark_file_read(str(folder / "01.cbz"))
            svc.toggle_favorite(str(folder / "01.cbz"))

            report = svc.format_stats_report()
            assert "Total de arquivos abertos: 2" in report
            assert "Total marcados como lidos: 1" in report
            assert "Total de favoritos: 1" in report
            assert "Sandman: 2 acesso(s)" in report

            prog = svc.get_folder_progress(str(folder))
            assert prog["read_count"] == 1
            assert prog["total_count"] == 3
            assert prog["percent"] == pytest.approx(33.3, abs=0.1)

            svc.reset_folder_progress(str(folder))
            assert svc.get_folder_progress(str(folder))["read_count"] == 0


class TestTMDBEnvAndCache:
    def test_config_manager_prefers_env_tmdb_key(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TMDB_API_KEY", "env-secret-key")
        mgr = ConfigManager(tmp_path / "config.json")
        assert mgr.get("tmdb_api_key") == "env-secret-key"

        assert mgr.validate_config({"theme": "dark"})["theme"] == "dark"
        assert mgr.validate_config({"theme": "invalid"})["theme"] == "light"

    def test_movie_poster_fetcher_reads_env_and_caches_in_sqlite(self, monkeypatch):
        monkeypatch.setenv("TMDB_API_KEY", "env-key")
        with Database(":memory:") as db:
            fetcher = MoviePosterFetcher(db=db)
            assert fetcher.enabled is True
            assert fetcher.api_key == "env-key"

            mock_resp = MagicMock(
                status_code=200,
                json=lambda: {
                    "results": [
                        {
                            "id": 603,
                            "title": "The Matrix",
                            "original_title": "The Matrix",
                            "release_date": "1999-03-31",
                            "popularity": 80,
                            "vote_average": 8.7,
                            "vote_count": 20000,
                            "poster_path": "/matrix.jpg",
                        }
                    ]
                },
            )
            with patch(
                "media_management.finder.movie_poster.requests.get", return_value=mock_resp
            ) as mock_get:
                first = fetcher.search_movie("The Matrix", 1999)
                second = fetcher.search_movie("The Matrix", 1999)

            assert first["id"] == 603
            assert second["id"] == 603
            # Segunda chamada veio do cache SQLite (apenas 2 requests da 1ª busca: pt-BR + en-US)
            assert mock_get.call_count == 2
