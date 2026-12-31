"""Testes das migrações versionadas de schema (schema_migrations)."""

from __future__ import annotations

from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.migrations import run_migrations


def test_schema_migration_v1_idempotent_and_backfills(tmp_path: Path) -> None:
    db_path = tmp_path / "unified.db"
    with UnifiedDatabase(db_path) as db:
        # Simula dados pré-migração
        db.finder.set_setting("calibre_library_path", str(tmp_path / "calibre"))
        db.finder.add_history(str(tmp_path / "Batman #01.cbz"), limit=10)
        db.finder.add_history(str(tmp_path / "Matrix.mkv"), limit=10)
        db.finder.add_history(str(tmp_path / "Duna.epub"), limit=10)

        # Remove versão 1 para simular reexecução após dados inseridos
        with db.finder.transaction() as conn:
            conn.execute("DELETE FROM schema_migrations WHERE version IN (1, 2, 3)")
            conn.execute("UPDATE file_history SET media_type = 'other'")

        applied = run_migrations(db.finder._conn)
        assert applied == [1, 2, 3]

        # Reexecutar deve ser idempotente
        assert run_migrations(db.finder._conn) == []

        # Verifica tabela calibre_libraries migrada
        libs = db.finder._conn.execute("SELECT name, path, is_default FROM calibre_libraries").fetchall()
        assert len(libs) == 1
        assert libs[0][2] == 1

        # Verifica backfill de media_type em file_history
        types = {
            Path(r[0]).name: r[1]
            for r in db.finder._conn.execute("SELECT file_path, media_type FROM file_history").fetchall()
        }
        assert types["Batman #01.cbz"] == "comic"
        assert types["Matrix.mkv"] == "movie"
        assert types["Duna.epub"] == "book"

        # Verifica namespace em settings (v2)
        ns = db.finder._conn.execute(
            "SELECT namespace FROM settings WHERE key = 'calibre_library_path'"
        ).fetchone()
        assert ns is not None and ns[0] == "calibre"

        # Verifica tabela media_items criada (v3)
        count = db.finder._conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0]
        assert count >= 0
