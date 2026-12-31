"""Migrações versionadas e idempotentes do schema SQLite unificado."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Set, Tuple

from media_management.plugins.base import detect_media_type


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table: str) -> Set[str]:
    return {
        str(row[1])
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    if _table_exists(conn, table) and column not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _migration_v1_calibre_and_media_indexes(conn: sqlite3.Connection) -> None:
    """v1: tabela calibre_libraries, colunas media_type/ext e índices de performance."""
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Tabela relacional calibre_libraries
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS calibre_libraries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )

    # Migra bibliotecas existentes de settings (JSON + chave legada)
    if _table_exists(conn, "settings"):
        default_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'calibre_library_path'"
        ).fetchone()
        default_path = ""
        if default_row and default_row[0]:
            try:
                parsed = json.loads(default_row[0])
                default_path = str(parsed if isinstance(parsed, str) else default_row[0]).strip()
            except (TypeError, ValueError):
                default_path = str(default_row[0]).strip()

        libs_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'calibre_libraries'"
        ).fetchone()
        raw_libs: list = []
        if libs_row and libs_row[0]:
            try:
                parsed_libs = json.loads(libs_row[0])
                if isinstance(parsed_libs, list):
                    raw_libs = parsed_libs
            except (TypeError, ValueError):
                raw_libs = []

        if not raw_libs and default_path:
            raw_libs = [{"name": Path(default_path).name, "path": default_path}]

        for item in raw_libs:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            p_str = str(item["path"]).strip()
            name = str(item.get("name") or Path(p_str).name)
            is_def = 1 if (default_path and p_str.lower() == default_path.lower()) else 0
            conn.execute(
                """
                INSERT OR IGNORE INTO calibre_libraries (name, path, is_default, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (name, p_str, is_def, now_iso),
            )

    # 2. Colunas media_type e ext em cached_files + backfill + índice
    if _table_exists(conn, "cached_files"):
        _add_column_if_missing(conn, "cached_files", "media_type", "TEXT NOT NULL DEFAULT 'other'")
        _add_column_if_missing(conn, "cached_files", "ext", "TEXT NOT NULL DEFAULT ''")
        rows = conn.execute(
            "SELECT id, name FROM cached_files WHERE media_type = 'other' AND ext = ''"
        ).fetchall()
        updates = []
        for row_id, name in rows:
            p = Path(str(name))
            updates.append((detect_media_type(p), p.suffix.lower().lstrip("."), int(row_id)))
        if updates:
            conn.executemany(
                "UPDATE cached_files SET media_type = ?, ext = ? WHERE id = ?",
                updates,
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_cached_files_type_ext ON cached_files(media_type, ext)"
        )

    # 3. Coluna media_type em file_history + backfill + índice
    if _table_exists(conn, "file_history"):
        _add_column_if_missing(conn, "file_history", "media_type", "TEXT NOT NULL DEFAULT 'other'")
        rows = conn.execute(
            "SELECT id, file_path FROM file_history WHERE media_type = 'other'"
        ).fetchall()
        updates = []
        for row_id, fpath in rows:
            mtype = detect_media_type(Path(str(fpath)))
            if mtype != "other":
                updates.append((mtype, int(row_id)))
        if updates:
            conn.executemany(
                "UPDATE file_history SET media_type = ? WHERE id = ?",
                updates,
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_file_history_type_id ON file_history(media_type, id DESC)"
        )

    # 4. Índice para Triagem Manual em plugin_actions_log
    if _table_exists(conn, "plugin_actions_log"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_plugin_actions_status_id "
            "ON plugin_actions_log(status, id DESC)"
        )


def _migration_v2_unified_settings_and_retention(conn: sqlite3.Connection) -> None:
    """v2: adiciona namespace em settings, espelha app_state e cria índice de retenção."""
    # 1. Namespace em settings (finder / telegram / calibre / ui)
    if _table_exists(conn, "settings"):
        _add_column_if_missing(conn, "settings", "namespace", "TEXT NOT NULL DEFAULT 'finder'")
        conn.execute(
            "UPDATE settings SET namespace = 'telegram' WHERE key LIKE 'tg_%' AND namespace = 'finder'"
        )
        conn.execute(
            "UPDATE settings SET namespace = 'calibre' WHERE key LIKE 'calibre_%' AND namespace = 'finder'"
        )
        conn.execute(
            "UPDATE settings SET namespace = 'ui' WHERE key LIKE 'ui_%' AND namespace = 'finder'"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_settings_namespace ON settings(namespace)"
        )

    # 2. Espelha app_state -> settings (namespace='telegram') preservando app_state para compatibilidade
    if _table_exists(conn, "app_state") and _table_exists(conn, "settings"):
        cols = _table_columns(conn, "app_state")
        if {"key", "value"}.issubset(cols):
            for key, value in conn.execute("SELECT key, value FROM app_state").fetchall():
                ns_key = f"tg_state_{key}"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings (key, value, namespace)
                    VALUES (?, ?, 'telegram')
                    """,
                    (ns_key, json.dumps(value, ensure_ascii=False)),
                )

    # 3. Índice de data em period_scans / period_scan_items para retenção rápida
    if _table_exists(conn, "period_scans"):
        cols = _table_columns(conn, "period_scans")
        if "created_at" in cols:
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_period_scans_created_at ON period_scans(created_at)"
            )
    if _table_exists(conn, "imported_files"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_imported_files_status_norm "
            "ON imported_files(status, filename_norm)"
        )


def _migration_v3_media_items(conn: sqlite3.Connection) -> None:
    """v3: cria entidade central media_items + índice FTS5 unificado (sem remover tabelas antigas)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS media_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            media_type TEXT NOT NULL DEFAULT 'other',
            ext TEXT NOT NULL DEFAULT '',
            size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0.0,
            source TEXT NOT NULL DEFAULT 'finder',
            source_ref TEXT,
            is_read INTEGER NOT NULL DEFAULT 0,
            is_favorite INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_media_items_type_name ON media_items(media_type, name)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_media_items_source ON media_items(source)"
    )

    # Backfill a partir de cached_files
    if _table_exists(conn, "cached_files"):
        rows = conn.execute(
            "SELECT path, name, size, mtime FROM cached_files"
        ).fetchall()
        batch = []
        for fpath, name, size, mtime in rows:
            p = Path(str(name or fpath))
            batch.append(
                (
                    str(fpath),
                    str(name or p.name),
                    detect_media_type(p),
                    p.suffix.lower().lstrip("."),
                    int(size or 0),
                    float(mtime or 0.0),
                    "finder",
                    now_iso,
                    now_iso,
                )
            )
        if batch:
            conn.executemany(
                """
                INSERT OR IGNORE INTO media_items
                    (path, name, media_type, ext, size, mtime, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )

    # Sincroniza favoritos
    if _table_exists(conn, "favorites"):
        for (fpath,) in conn.execute("SELECT file_path FROM favorites").fetchall():
            p = Path(str(fpath))
            conn.execute(
                """
                INSERT INTO media_items
                    (path, name, media_type, ext, source, is_favorite, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'finder', 1, ?, ?)
                ON CONFLICT(path) DO UPDATE SET is_favorite = 1, updated_at = excluded.updated_at
                """,
                (str(fpath), p.name, detect_media_type(p), p.suffix.lower().lstrip("."), now_iso, now_iso),
            )

    # Sincroniza lidos
    if _table_exists(conn, "read_files"):
        for folder, fname in conn.execute("SELECT folder, filename FROM read_files").fetchall():
            p = Path(str(folder)) / str(fname)
            conn.execute(
                """
                INSERT INTO media_items
                    (path, name, media_type, ext, source, is_read, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'finder', 1, ?, ?)
                ON CONFLICT(path) DO UPDATE SET is_read = 1, updated_at = excluded.updated_at
                """,
                (str(p), str(fname), detect_media_type(p), p.suffix.lower().lstrip("."), now_iso, now_iso),
            )

    # Índice FTS5 unificado (quando suportado pelo SQLite)
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS media_items_fts
            USING fts5(path UNINDEXED, name, media_type UNINDEXED, source UNINDEXED);
            """
        )
        conn.execute("DELETE FROM media_items_fts")
        conn.execute(
            """
            INSERT INTO media_items_fts (path, name, media_type, source)
            SELECT path, name, media_type, source FROM media_items
            """
        )
    except sqlite3.OperationalError:
        pass


def _migration_v4_suggestion_pool_fts(conn: sqlite3.Connection) -> None:
    """v4: índice (category, date_iso) e FTS5 sincronizado para suggestion_pool."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS suggestion_pool (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL,
            channel_name TEXT,
            message_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            ext TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            date_local TEXT,
            date_iso TEXT,
            category TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            UNIQUE(channel_id, message_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_suggestion_pool_cat ON suggestion_pool(category)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_suggestion_pool_cat_date "
        "ON suggestion_pool(category, date_iso DESC)"
    )
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS suggestion_pool_fts
            USING fts5(filename, channel_name, content='suggestion_pool', content_rowid='id')
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_ai
            AFTER INSERT ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(rowid, filename, channel_name)
                VALUES (new.id, new.filename, COALESCE(new.channel_name, ''));
            END;
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_ad
            AFTER DELETE ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(suggestion_pool_fts, rowid, filename, channel_name)
                VALUES ('delete', old.id, old.filename, COALESCE(old.channel_name, ''));
            END;
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_au
            AFTER UPDATE ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(suggestion_pool_fts, rowid, filename, channel_name)
                VALUES ('delete', old.id, old.filename, COALESCE(old.channel_name, ''));
                INSERT INTO suggestion_pool_fts(rowid, filename, channel_name)
                VALUES (new.id, new.filename, COALESCE(new.channel_name, ''));
            END;
            """
        )
        conn.execute("INSERT INTO suggestion_pool_fts(suggestion_pool_fts) VALUES('rebuild')")
    except sqlite3.OperationalError:
        pass


def _migration_v5_suggestion_pool_caption(conn: sqlite3.Connection) -> None:
    """v5: adiciona coluna caption em suggestion_pool e atualiza o índice FTS5."""
    _add_column_if_missing(conn, "suggestion_pool", "caption", "TEXT NOT NULL DEFAULT ''")
    try:
        conn.execute("DROP TRIGGER IF EXISTS trg_suggestion_pool_ai")
        conn.execute("DROP TRIGGER IF EXISTS trg_suggestion_pool_ad")
        conn.execute("DROP TRIGGER IF EXISTS trg_suggestion_pool_au")
        conn.execute("DROP TABLE IF EXISTS suggestion_pool_fts")
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS suggestion_pool_fts
            USING fts5(filename, channel_name, caption, content='suggestion_pool', content_rowid='id')
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_ai
            AFTER INSERT ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(rowid, filename, channel_name, caption)
                VALUES (new.id, new.filename, COALESCE(new.channel_name, ''), COALESCE(new.caption, ''));
            END;
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_ad
            AFTER DELETE ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(suggestion_pool_fts, rowid, filename, channel_name, caption)
                VALUES ('delete', old.id, old.filename, COALESCE(old.channel_name, ''), COALESCE(old.caption, ''));
            END;
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_suggestion_pool_au
            AFTER UPDATE ON suggestion_pool BEGIN
                INSERT INTO suggestion_pool_fts(suggestion_pool_fts, rowid, filename, channel_name, caption)
                VALUES ('delete', old.id, old.filename, COALESCE(old.channel_name, ''), COALESCE(old.caption, ''));
                INSERT INTO suggestion_pool_fts(rowid, filename, channel_name, caption)
                VALUES (new.id, new.filename, COALESCE(new.channel_name, ''), COALESCE(new.caption, ''));
            END;
            """
        )
        conn.execute("INSERT INTO suggestion_pool_fts(suggestion_pool_fts) VALUES('rebuild')")
    except sqlite3.OperationalError:
        pass


def _migration_v6_suggestion_flags(conn: sqlite3.Connection) -> None:
    """v6: adiciona flags dismissed e wishlisted em suggestion_pool + índice de canal."""
    _add_column_if_missing(conn, "suggestion_pool", "dismissed", "INTEGER NOT NULL DEFAULT 0")
    _add_column_if_missing(conn, "suggestion_pool", "wishlisted", "INTEGER NOT NULL DEFAULT 0")
    if _table_exists(conn, "suggestion_pool"):
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_suggestion_pool_channel ON suggestion_pool(channel_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_suggestion_pool_flags "
            "ON suggestion_pool(dismissed, wishlisted, category)"
        )


def _migration_v7_watched_episodes(conn: sqlite3.Connection) -> None:
    """v7: cria tabela watched_episodes para rastreio de séries e desenhos."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS watched_episodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series_name TEXT NOT NULL,
            season INTEGER NOT NULL DEFAULT 1,
            episode INTEGER NOT NULL DEFAULT 1,
            file_path TEXT,
            watched_at TEXT NOT NULL,
            UNIQUE(series_name, season, episode)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_watched_series "
        "ON watched_episodes(series_name, season, episode)"
    )


MIGRATIONS: List[Tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "calibre_libraries_and_media_indexes", _migration_v1_calibre_and_media_indexes),
    (2, "unified_settings_namespace_and_retention", _migration_v2_unified_settings_and_retention),
    (3, "media_items_and_unified_fts", _migration_v3_media_items),
    (4, "suggestion_pool_fts_and_indexes", _migration_v4_suggestion_pool_fts),
    (5, "suggestion_pool_caption", _migration_v5_suggestion_pool_caption),
    (6, "suggestion_pool_flags", _migration_v6_suggestion_flags),
    (7, "watched_episodes", _migration_v7_watched_episodes),
]


def run_migrations(conn: sqlite3.Connection) -> List[int]:
    """Aplica migrações pendentes de forma transacional e idempotente.

    Retorna a lista de versões recém-aplicadas.
    """
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    applied = {
        int(row[0])
        for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    newly_applied: List[int] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for version, name, fn in MIGRATIONS:
        if version in applied:
            continue
        fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, name, now_iso),
        )
        newly_applied.append(version)
    conn.commit()
    return newly_applied


__all__ = ["MIGRATIONS", "run_migrations"]
