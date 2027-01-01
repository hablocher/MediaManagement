"""Persistência SQLite unificada para MediaManagement.

Reúne no mesmo arquivo ``media_management.db`` (modo WAL):
- Tabelas do módulo **finder** (``settings``, ``file_history``, ``read_files``,
  ``cached_folders``, ``cached_files`` + FTS5, ``favorites``, ``tags``,
  ``file_tags``, ``filter_presets``, ``tmdb_cache``, ``access_stats``).
- Tabelas do módulo **telegram** (``app_state``, ``imported_files``,
  ``legacy_duplicates``, ``ignored_files``, ``period_scans``,
  ``period_scan_items``, ``search_history``, ``channels``).

Os nomes de tabelas não colidem entre os dois domínios.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional


@contextmanager
def open_readonly(db_path: str | Path, timeout: float = 10.0) -> Iterator[sqlite3.Connection]:
    """Abre um banco SQLite em modo somente leitura (``?mode=ro``) com fechamento garantido."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

from media_management.finder.database import Database as FinderDatabase
from media_management.paths import get_default_db_path
from media_management.telegram.database import StateDatabase as TelegramDatabase

FINDER_TABLES: tuple[str, ...] = (
    "settings",
    "file_history",
    "read_files",
    "cached_folders",
    "cached_files",
    "favorites",
    "tags",
    "file_tags",
    "filter_presets",
    "tmdb_cache",
    "access_stats",
)

TELEGRAM_TABLES: tuple[str, ...] = (
    "app_state",
    "imported_files",
    "legacy_duplicates",
    "ignored_files",
    "period_scans",
    "period_scan_items",
    "search_history",
    "channels",
)


@dataclass
class MigrationReport:
    """Resumo da migração a partir dos bancos SQLite legados."""

    target_db: str
    finder_copied: Dict[str, int] = field(default_factory=dict)
    telegram_copied: Dict[str, int] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    @property
    def total_rows(self) -> int:
        return sum(self.finder_copied.values()) + sum(self.telegram_copied.values())


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    """Abre um banco SQLite em modo somente leitura para preservar o original."""
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [str(r["name"]) for r in rows]


def _copy_tables(
    src_conn: sqlite3.Connection,
    dst_conn: sqlite3.Connection,
    tables: Iterable[str],
) -> Dict[str, int]:
    """Copia tabelas existentes usando apenas colunas comuns com ``INSERT OR IGNORE``."""
    copied: Dict[str, int] = {}
    for table in tables:
        if not _table_exists(src_conn, table) or not _table_exists(dst_conn, table):
            continue
        src_cols = _table_columns(src_conn, table)
        dst_cols = set(_table_columns(dst_conn, table))
        common_cols = [c for c in src_cols if c in dst_cols]
        if not common_cols:
            continue
        cols_sql = ", ".join(common_cols)
        placeholders = ", ".join("?" for _ in common_cols)
        rows = src_conn.execute(f"SELECT {cols_sql} FROM {table}").fetchall()
        if not rows:
            copied[table] = 0
            continue
        before = dst_conn.total_changes
        dst_conn.executemany(
            f"INSERT OR IGNORE INTO {table} ({cols_sql}) VALUES ({placeholders})",
            [tuple(row[c] for c in common_cols) for row in rows],
        )
        copied[table] = dst_conn.total_changes - before
    return copied


def migrate_legacy_dbs(
    target_db_path: Path | str,
    finder_db_path: Optional[Path | str] = None,
    telegram_db_path: Optional[Path | str] = None,
) -> MigrationReport:
    """Migra ``media_finder.db`` e/ou ``telegram_downloads.db`` para o banco unificado.

    A leitura dos bancos antigos é sempre feita em modo somente leitura (``mode=ro``),
    garantindo que os arquivos originais nunca sejam modificados. A operação é idempotente.
    """
    target = Path(target_db_path)
    report = MigrationReport(target_db=str(target))

    # Garante que todo o schema unificado exista antes de copiar
    unified = UnifiedDatabase(target)
    try:
        dst_conn = sqlite3.connect(str(target), timeout=20)
        dst_conn.row_factory = sqlite3.Row
        try:
            dst_conn.execute("PRAGMA journal_mode=WAL;")
            dst_conn.execute("PRAGMA busy_timeout=15000;")
            dst_conn.execute("PRAGMA foreign_keys=OFF;")

            if finder_db_path is not None:
                f_path = Path(finder_db_path)
                if f_path.exists():
                    src_conn = _connect_readonly(f_path)
                    try:
                        report.finder_copied = _copy_tables(src_conn, dst_conn, FINDER_TABLES)
                        dst_conn.commit()
                    finally:
                        src_conn.close()
                else:
                    report.warnings.append(f"Banco finder não encontrado: {f_path}")

            if telegram_db_path is not None:
                t_path = Path(telegram_db_path)
                if t_path.exists():
                    src_conn = _connect_readonly(t_path)
                    try:
                        report.telegram_copied = _copy_tables(src_conn, dst_conn, TELEGRAM_TABLES)
                        dst_conn.commit()
                    finally:
                        src_conn.close()
                else:
                    report.warnings.append(f"Banco telegram não encontrado: {t_path}")

            dst_conn.execute("PRAGMA foreign_keys=ON;")
        finally:
            dst_conn.close()
    finally:
        unified.close()

    return report


class UnifiedDatabase:
    """Fachada que inicializa e expõe os dois domínios no mesmo arquivo SQLite."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        resolved = Path(db_path) if db_path is not None else get_default_db_path()
        self.db_path = str(resolved)
        self.finder = FinderDatabase(self.db_path)
        self.telegram = TelegramDatabase(self.db_path)
        from media_management.migrations import run_migrations

        run_migrations(self.finder._conn)

    def close(self) -> None:
        """Fecha ambas as conexões SQLite."""
        self.telegram.close()
        self.finder.close()

    def __enter__(self) -> "UnifiedDatabase":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
