"""Testes unitários para src.config (formato mínimo global)."""

from media_management.telegram.config import AppConfig, ConfigRepository


def test_load_and_save_config_roundtrip(tmp_path):
    cfg_path = tmp_path / "config.ini"
    repo = ConfigRepository(str(cfg_path))

    original = AppConfig(
        api_id=123456,
        api_hash="abcdef123456",
        database_file="meu_controle.db",
        calibredb_path="calibredb",
        ebook_meta_path="ebook-meta",
        auto_check_enabled=True,
        auto_check_interval_minutes=15,
        minimize_to_tray=False,
        max_concurrent_downloads=3,
        base_dir=str(tmp_path),
    )

    repo.save(original)
    loaded = repo.load()

    assert loaded.api_id == 123456
    assert loaded.api_hash == "abcdef123456"
    assert loaded.database_file == "meu_controle.db"
    assert loaded.calibredb_path == "calibredb"
    assert loaded.ebook_meta_path == "ebook-meta"
    assert loaded.auto_check_enabled is True
    assert loaded.auto_check_interval_minutes == 15
    assert loaded.minimize_to_tray is False
    assert loaded.max_concurrent_downloads == 3
    assert loaded.validate() == []

    # Garante que config.ini contém apenas as seções globais mínimas
    text = cfg_path.read_text(encoding="utf-8")
    assert "[telegram]" in text
    assert "[database]" in text
    assert "[calibre]" in text
    assert "[download]" not in text


def test_validate_catches_invalid_fields():
    cfg = AppConfig(
        api_id=0,
        api_hash="",
        database_file="",
        global_download_interval=-1,
        interval_jitter_percent=95,
        files_per_turn=0,
        max_downloads_per_session=-1,
        max_concurrent_downloads=0,
        auto_check_interval_minutes=0,
        search_history_limit=0,
    )
    errors = cfg.validate()
    assert len(errors) == 10
