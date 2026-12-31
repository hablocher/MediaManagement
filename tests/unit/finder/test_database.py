"""Testes unitários para a camada SQLite unificada e integrações."""

import json
import os
import time

import pytest

from media_management.finder.cache_manager import CacheManager
from media_management.finder.config_manager import ConfigManager
from media_management.finder.database import Database
from media_management.finder.sequential_selector import SequentialFileTracker


class TestDatabase:
    def test_settings_crud(self):
        with Database(":memory:") as db:
            assert db.get_setting("missing", "fallback") == "fallback"
            db.set_setting("exclude_prefix", "_L_")
            db.set_setting("folders", ["/a", "/b"])
            db.set_many_settings({"use_sequence": True, "history_limit": 10})

            assert db.get_setting("exclude_prefix") == "_L_"
            assert db.get_setting("folders") == ["/a", "/b"]
            all_cfg = db.get_all_settings()
            assert all_cfg["use_sequence"] is True
            assert all_cfg["history_limit"] == 10

    def test_history_order_dedup_and_limit(self):
        with Database(":memory:") as db:
            db.add_history("/a.cbz", limit=3)
            db.add_history("/b.cbz", limit=3)
            db.add_history("/c.cbz", limit=3)
            db.add_history("/d.cbz", limit=3)
            assert db.get_history() == ["/d.cbz", "/c.cbz", "/b.cbz"]

            db.add_history("/b.cbz", limit=3)
            assert db.get_history() == ["/b.cbz", "/d.cbz", "/c.cbz"]

            db.replace_history(["/1.cbz", "/2.cbz"], limit=5)
            assert db.get_history() == ["/1.cbz", "/2.cbz"]

    def test_read_files_tracker_ops(self):
        with Database(":memory:") as db:
            assert not db.is_file_read("/series", "01.cbz")
            db.mark_file_read("/series", "01.cbz")
            db.mark_file_read("/series", "01.cbz")  # idempotente
            db.mark_file_read("/series", "02.cbz")
            assert db.is_file_read("/series", "01.cbz")
            assert db.get_read_files("/series") == ["01.cbz", "02.cbz"]

            db.reset_folder_read("/series")
            assert db.get_read_files("/series") == []

    def test_file_cache_queries_and_stats(self, tmp_path):
        db_path = tmp_path / "media.db"
        with Database(db_path) as db:
            assert db.get_cached_folder_meta("/lib") is None
            files = [
                {"path": "/lib/batman_arkham_01.cbz", "name": "batman_arkham_01.cbz", "size": 100, "mtime": 1.0},
                {"path": "/lib/superman_red_01.cbz", "name": "superman_red_01.cbz", "size": 200, "mtime": 2.0},
                {"path": "/lib/batman_superman_01.cbz", "name": "batman_superman_01.cbz", "size": 300, "mtime": 3.0},
            ]
            db.replace_folder_cache("/lib", "hash1", 123.0, files)

            meta = db.get_cached_folder_meta("/lib")
            assert meta["config_hash"] == "hash1"
            assert len(db.query_cached_files()) == 3
            assert len(db.query_cached_files(["arkham", "red"], match_all=False)) == 2
            assert len(db.query_cached_files(["batman", "superman"], match_all=True)) == 1

            stats = db.get_cache_stats()
            assert stats["folder_count"] == 1
            assert stats["file_count"] == 3
            assert stats["file_size"] > 0

            db.clear_file_cache()
            assert db.get_cache_stats()["folder_count"] == 0

    def test_favorites_crud(self):
        with Database(":memory:") as db:
            db.add_favorite("/fav/movie.mkv", label="Favorito")
            db.add_favorite("/fav/movie.mkv", label="Atualizado")
            favs = db.list_favorites()
            assert len(favs) == 1
            assert favs[0]["label"] == "Atualizado"

            db.remove_favorite("/fav/movie.mkv")
            assert db.list_favorites() == []

    def test_transaction_rollback(self):
        with Database(":memory:") as db:
            db.set_setting("k", "initial")
            with pytest.raises(RuntimeError):
                with db.transaction() as conn:
                    conn.execute(
                        "UPDATE settings SET value = ? WHERE key = ?",
                        (json.dumps("mutated"), "k"),
                    )
                    raise RuntimeError("boom")
            assert db.get_setting("k") == "initial"

    def test_migrate_from_json_config_and_tracker(self, tmp_path):
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(
            json.dumps(
                {
                    "folders": ["/comics"],
                    "tmdb_api_key": "abc-key",
                    "file_history": ["/comics/01.cbz", "/comics/02.cbz"],
                }
            ),
            encoding="utf-8",
        )
        tracker_file = tmp_path / "read_files_tracker.json"
        tracker_file.write_text(
            json.dumps({"/comics": ["01.cbz", "02.cbz"]}), encoding="utf-8"
        )

        with Database(":memory:") as db:
            assert db.migrate_from_json_config(cfg_file) is True
            assert db.migrate_from_json_config(cfg_file) is False  # não sobrescreve
            assert db.get_setting("tmdb_api_key") == "abc-key"
            assert db.get_history() == ["/comics/01.cbz", "/comics/02.cbz"]

            imported = db.migrate_from_read_tracker(tracker_file)
            assert imported == 2
            assert db.is_file_read("/comics", "01.cbz")

    def test_migrate_ignores_missing_or_corrupt_files(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{oops", encoding="utf-8")
        with Database(":memory:") as db:
            assert db.migrate_from_json_config(tmp_path / "missing.json") is False
            assert db.migrate_from_json_config(bad) is False
            assert db.migrate_from_read_tracker(tmp_path / "missing.json") == 0
            assert db.migrate_from_read_tracker(bad) == 0


class TestSQLiteIntegrations:
    def test_config_manager_with_sqlite(self, tmp_path):
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(
            json.dumps({"folders": ["/x"], "tmdb_api_key": "migrated-key"}),
            encoding="utf-8",
        )
        with Database(":memory:") as db:
            mgr = ConfigManager(cfg_file, db=db)
            loaded = mgr.load_config()
            assert loaded["folders"] == ["/x"]
            assert loaded["tmdb_api_key"] == "migrated-key"

            loaded["keywords"] = "matrix"
            assert mgr.save_config(loaded) is True
            assert mgr.get("keywords") == "matrix"
            assert db.get_setting("keywords") == "matrix"

    def test_cache_manager_with_sqlite(self, tmp_path):
        folder = tmp_path / "media"
        folder.mkdir()
        f1 = folder / "dune_2021.mkv"
        f2 = folder / "matrix_1999.mkv"
        f1.touch()
        f2.touch()

        with Database(":memory:") as db:
            cm = CacheManager(db=db)
            assert cm.get_cache_info() is None
            assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

            files = [{"path": str(f1), "name": f1.name}, {"path": str(f2), "name": f2.name}]
            assert cm.save_cache(files, [str(folder)], "_L_", ".", [], True) is True
            assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is True
            assert len(cm.load_cache()["files"]) == 2
            assert len(cm.get_cached_files(["dune"])) == 1
            assert cm.get_cache_info()["file_count"] == 2

            future = time.time() + 10
            os.utime(folder, (future, future))
            assert cm.is_cache_valid([str(folder)], "_L_", ".", [], True) is False

            assert cm.clear_cache() is True
            assert cm.get_cache_info() is None

    def test_sequential_tracker_with_sqlite(self, tmp_path):
        legacy = tmp_path / "tracker.json"
        folder = tmp_path / "hq"
        legacy.write_text(json.dumps({str(folder): ["01.cbz"]}), encoding="utf-8")

        with Database(":memory:") as db:
            tracker = SequentialFileTracker(tracker_file=str(legacy), db=db)
            assert tracker.is_read(str(folder / "01.cbz")) is True

            tracker.mark_as_read(str(folder / "02.cbz"))
            assert tracker.get_read_files(str(folder)) == ["01.cbz", "02.cbz"]

            tracker.reset_folder(str(folder))
            assert tracker.get_read_files(str(folder)) == []
