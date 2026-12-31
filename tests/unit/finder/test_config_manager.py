"""Testes unitários para ConfigManager."""

import json

from media_management.finder.config_manager import ConfigManager


class TestConfigManager:
    def test_load_missing_returns_defaults(self, tmp_path):
        mgr = ConfigManager(tmp_path / "config.json")
        cfg = mgr.load_config()
        assert cfg["exclude_prefix"] == "_L_"
        assert cfg["tmdb_api_key"] == ""
        assert cfg["history_limit"] == 5
        assert cfg["ignored_folders"] == []

    def test_load_corrupted_returns_defaults(self, tmp_path):
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text("{invalid json", encoding="utf-8")
        mgr = ConfigManager(cfg_file)
        cfg = mgr.load_config()
        assert cfg["folders"] == []

    def test_save_and_load_preserves_tmdb_api_key(self, tmp_path):
        cfg_file = tmp_path / "nested" / "config.json"
        mgr = ConfigManager(cfg_file)
        data = {
            "folders": ["/a", "/b"],
            "tmdb_api_key": "my-secret-key",
            "ignored_folders": "Temp, Cache",
            "history_limit": 10,
            "use_cache": False,
        }
        assert mgr.save_config(data) is True
        assert mgr.get("tmdb_api_key") == "my-secret-key"
        assert mgr.get("ignored_folders") == ["Temp", "Cache"]
        assert mgr.get("use_cache") is False

        reloaded = ConfigManager(cfg_file).load_config()
        assert reloaded["tmdb_api_key"] == "my-secret-key"
        assert reloaded["folders"] == ["/a", "/b"]

    def test_get_loads_config_lazily(self, tmp_path):
        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(json.dumps({"keywords": "batman"}), encoding="utf-8")
        mgr = ConfigManager(cfg_file)
        assert mgr.get("keywords") == "batman"
        assert mgr.get("nonexistent", "fallback") == "fallback"

    def test_store_initial_and_has_changed(self, tmp_path):
        mgr = ConfigManager(tmp_path / "config.json")
        initial = {"folders": ["/a"]}
        mgr.store_initial_config(initial)
        assert not mgr.has_changed({"folders": ["/a"]})
        assert mgr.has_changed({"folders": ["/a", "/b"]})

    def test_validate_config_fixes_invalid_types(self, tmp_path):
        mgr = ConfigManager(tmp_path / "config.json")
        validated = mgr.validate_config(
            {
                "folders": "not-a-list",
                "exclude_prefix": 123,
                "open_folder": "yes",
                "open_file": "no",
                "use_sequence": 1,
                "history_limit": 999,
                "keywords": 456,
                "process_zip": "true",
                "use_cache": "true",
                "keywords_match_all": "all",
                "ignored_extensions": 789,
                "ignored_folders": 123,
                "enable_cloud_hydration": "yes",
                "tmdb_api_key": 999,
                "file_history": "bad",
                "last_opened_folder": 42,
            }
        )
        assert validated["folders"] == []
        assert validated["exclude_prefix"] == "_L_"
        assert validated["open_folder"] is True
        assert validated["open_file"] is True
        assert validated["use_sequence"] is True
        assert validated["history_limit"] == 5
        assert validated["keywords"] == ""
        assert validated["process_zip"] is True
        assert validated["use_cache"] is True
        assert validated["keywords_match_all"] is False
        assert validated["ignored_extensions"] == ""
        assert validated["ignored_folders"] == []
        assert validated["enable_cloud_hydration"] is False
        assert validated["tmdb_api_key"] == ""
        assert validated["file_history"] == []
        assert validated["last_opened_folder"] is None

    def test_save_config_handles_os_error(self, tmp_path):
        bad_path = tmp_path / "dir_as_file"
        bad_path.mkdir()
        mgr = ConfigManager(bad_path)
        assert mgr.save_config({"folders": []}) is False
