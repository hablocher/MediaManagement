"""Testes para cache de catálogo Calibre, retenção SQLite, env vars e sanitização."""

from media_management.telegram.calibre_service import CalibreService, invalidate_catalog_cache
from media_management.telegram.config import AppConfig, ConfigRepository
from media_management.telegram.database import StateDatabase


def test_env_var_overrides_config(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.ini"
    repo = ConfigRepository(str(cfg_path))
    repo.save(
        AppConfig(
            api_id=111,
            api_hash="from_file",
            database_file="test.db",
            max_downloads_per_session=50,
            base_dir=str(tmp_path),
        )
    )
    monkeypatch.setenv("TELEGRAM_API_ID", "999888")
    monkeypatch.setenv("TELEGRAM_API_HASH", "from_env")

    loaded = repo.load()
    assert loaded.api_id == 999888
    assert loaded.api_hash == "from_env"
    assert loaded.max_downloads_per_session == 50


def test_period_scan_retention_prunes_old_rows(tmp_path):
    db = StateDatabase(str(tmp_path / "retention.db"))
    for i in range(5):
        db.save_period_scan(
            start_date=f"2026-12-0{i+1}",
            end_date=f"2026-12-0{i+1}",
            items=[
                {
                    "message_id": i + 1,
                    "filename": f"livro_{i}.epub",
                    "ext": ".epub",
                    "file_size": 100,
                    "message_date": "",
                    "status": "pending",
                    "status_detail": "",
                }
            ],
            channel_id=-1001,
            keep_last=2,
        )
    conn = db._connect()
    count = conn.execute("SELECT COUNT(*) FROM period_scans").fetchone()[0]
    assert count == 2
    db.close()


def test_calibre_catalog_ttl_cache(tmp_path, monkeypatch):
    invalidate_catalog_cache()
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        calibre_library_path=str(tmp_path / "lib"),
        base_dir=str(tmp_path),
    )
    svc = CalibreService(cfg, log_callback=lambda _: None)

    calls = 0

    def fake_list_books(search_query=""):
        nonlocal calls
        calls += 1
        return [{"id": 1, "title": "Duna", "authors": "Frank Herbert", "size": 1000}]

    monkeypatch.setattr(svc, "list_books", fake_list_books)

    cat1 = svc.load_catalog()
    cat2 = svc.load_catalog()
    assert cat1 is not None and cat2 is cat1
    assert calls == 1

    cat3 = svc.load_catalog(force_refresh=True)
    assert cat3 is not None
    assert calls == 2
    invalidate_catalog_cache()


def test_max_downloads_per_session_validation():
    cfg = AppConfig(api_id=1, api_hash="x", database_file="a.db", max_downloads_per_session=-5)
    assert any("Limite por sessão" in err for err in cfg.validate())
