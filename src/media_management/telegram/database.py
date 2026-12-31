"""Persistência estruturada em SQLite para controle de estado, importações e varreduras."""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Set

from media_management.telegram.calibre_service import normalize_text
from media_management.telegram.config import ChannelConfig

_DUPLICATE_RE = re.compile(r"DUPLICADO:\s*'([^']+)'")


@dataclass
class ImportedRecord:
    """Registro de uma mensagem/arquivo já processado."""

    message_id: int
    filename: str
    file_size: int
    message_date: str
    status: str  # "imported" | "duplicate" | "downloaded_only" | "error"
    processed_at: str = ""
    details: str = ""
    ext: str = ""
    calibre_id: Optional[int] = None
    source: str = "download"
    channel_id: int = 0


class StateDatabase:
    """Gerencia o banco SQLite de controle (estado, arquivos importados, ignorados e varreduras)."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._write_lock = threading.Lock()
        self._local = threading.local()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=20)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._local.conn = conn
        return conn

    def close(self) -> None:
        conn: Optional[sqlite3.Connection] = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            self._local.conn = None

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS imported_files (
                    channel_id INTEGER NOT NULL DEFAULT 0,
                    message_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    filename_norm TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    message_date TEXT,
                    status TEXT NOT NULL,
                    calibre_id INTEGER,
                    source TEXT NOT NULL DEFAULT 'download',
                    details TEXT,
                    processed_at TEXT NOT NULL,
                    PRIMARY KEY (channel_id, message_id)
                );

                CREATE INDEX IF NOT EXISTS idx_imported_filename_norm
                    ON imported_files (filename_norm);
                CREATE INDEX IF NOT EXISTS idx_imported_status
                    ON imported_files (status);

                CREATE TABLE IF NOT EXISTS legacy_duplicates (
                    filename_norm TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    imported_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ignored_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    logged_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_ignored_message_id
                    ON ignored_files (message_id);

                CREATE TABLE IF NOT EXISTS period_scans (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    total_found INTEGER NOT NULL,
                    pending_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS period_scan_items (
                    scan_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    message_date TEXT,
                    status TEXT NOT NULL,
                    status_detail TEXT,
                    PRIMARY KEY (scan_id, message_id),
                    FOREIGN KEY (scan_id) REFERENCES period_scans (id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS search_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    searched_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS channels (
                    channel_id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    default_start_message_id INTEGER NOT NULL DEFAULT 1,
                    next_message_id INTEGER NOT NULL DEFAULT 1,
                    download_path TEXT NOT NULL DEFAULT '',
                    delay_between_downloads INTEGER NOT NULL DEFAULT 2,
                    allowed_extensions TEXT NOT NULL DEFAULT '.epub,.pdf,.mobi,.azw3',
                    import_to_calibre INTEGER NOT NULL DEFAULT 1,
                    calibre_library_path TEXT NOT NULL DEFAULT '',
                    include_keywords TEXT NOT NULL DEFAULT '',
                    exclude_keywords TEXT NOT NULL DEFAULT '',
                    min_size_mb INTEGER NOT NULL DEFAULT 0,
                    max_size_mb INTEGER NOT NULL DEFAULT 0,
                    subfolder_mode TEXT NOT NULL DEFAULT 'none',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Migração segura de schema para adicionar channel_id em tabelas existentes
            for table in ("imported_files", "ignored_files", "period_scans"):
                cols = {
                    row["name"]
                    for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                if "channel_id" not in cols:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN channel_id INTEGER NOT NULL DEFAULT 0"
                    )

            # Adiciona import_to_calibre na tabela channels se ainda não existir
            ch_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(channels)").fetchall()
            }
            if "import_to_calibre" not in ch_cols:
                conn.execute(
                    "ALTER TABLE channels ADD COLUMN import_to_calibre INTEGER NOT NULL DEFAULT 1"
                )
                conn.execute(
                    "UPDATE channels SET import_to_calibre = 0 WHERE trim(calibre_library_path) = ''"
                )

            extra_channel_cols = (
                ("include_keywords", "TEXT NOT NULL DEFAULT ''"),
                ("exclude_keywords", "TEXT NOT NULL DEFAULT ''"),
                ("min_size_mb", "INTEGER NOT NULL DEFAULT 0"),
                ("max_size_mb", "INTEGER NOT NULL DEFAULT 0"),
                ("subfolder_mode", "TEXT NOT NULL DEFAULT 'none'"),
            )
            for col_name, col_def in extra_channel_cols:
                if col_name not in ch_cols:
                    conn.execute(
                        f"ALTER TABLE channels ADD COLUMN {col_name} {col_def}"
                    )

            # Migra imported_files de PK simples (message_id) para PK composta (channel_id, message_id)
            pk_cols = [
                row["name"]
                for row in sorted(
                    conn.execute("PRAGMA table_info(imported_files)").fetchall(),
                    key=lambda r: int(r["pk"]),
                )
                if int(row["pk"]) > 0
            ]
            if pk_cols == ["message_id"]:
                conn.executescript(
                    """
                    CREATE TABLE imported_files_new (
                        channel_id INTEGER NOT NULL DEFAULT 0,
                        message_id INTEGER NOT NULL,
                        filename TEXT NOT NULL,
                        filename_norm TEXT NOT NULL,
                        ext TEXT NOT NULL,
                        file_size INTEGER NOT NULL DEFAULT 0,
                        message_date TEXT,
                        status TEXT NOT NULL,
                        calibre_id INTEGER,
                        source TEXT NOT NULL DEFAULT 'download',
                        details TEXT,
                        processed_at TEXT NOT NULL,
                        PRIMARY KEY (channel_id, message_id)
                    );
                    INSERT OR IGNORE INTO imported_files_new (
                        channel_id, message_id, filename, filename_norm, ext, file_size,
                        message_date, status, calibre_id, source, details, processed_at
                    )
                    SELECT
                        channel_id, message_id, filename, filename_norm, ext, file_size,
                        message_date, status, calibre_id, source, details, processed_at
                    FROM imported_files;
                    DROP TABLE imported_files;
                    ALTER TABLE imported_files_new RENAME TO imported_files;
                    CREATE INDEX IF NOT EXISTS idx_imported_filename_norm
                        ON imported_files (filename_norm);
                    CREATE INDEX IF NOT EXISTS idx_imported_status
                        ON imported_files (status);
                    """
                )

            # Migração única: atribui linhas legadas com channel_id = 0 ao primeiro canal cadastrado
            first_ch = conn.execute(
                "SELECT channel_id FROM channels ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if first_ch is not None:
                default_cid = int(first_ch["channel_id"])
                conn.execute(
                    "UPDATE OR IGNORE imported_files SET channel_id = ? WHERE channel_id = 0",
                    (default_cid,),
                )
                conn.execute(
                    "UPDATE ignored_files SET channel_id = ? WHERE channel_id = 0",
                    (default_cid,),
                )
                conn.execute(
                    "UPDATE period_scans SET channel_id = ? WHERE channel_id = 0",
                    (default_cid,),
                )

    @staticmethod
    def _now_iso() -> str:
        return datetime.datetime.now().isoformat()

    # --- app_state ---

    def get_state(self, key: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM app_state WHERE key = ?", (key,)
            ).fetchone()
            return str(row["value"]) if row else None

    def set_state(self, key: str, value: str) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_state (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, str(value), self._now_iso()),
            )

    # --- imported_files ---

    def upsert_imported_record(self, record: ImportedRecord) -> None:
        processed_at = record.processed_at or self._now_iso()
        ext = record.ext or os.path.splitext(record.filename)[1].lower()
        filename_norm = normalize_text(record.filename)
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO imported_files (
                    channel_id, message_id, filename, filename_norm, ext, file_size,
                    message_date, status, calibre_id, source, details, processed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, message_id) DO UPDATE SET
                    filename = excluded.filename,
                    filename_norm = excluded.filename_norm,
                    ext = excluded.ext,
                    file_size = excluded.file_size,
                    message_date = excluded.message_date,
                    status = excluded.status,
                    calibre_id = excluded.calibre_id,
                    source = excluded.source,
                    details = excluded.details,
                    processed_at = excluded.processed_at
                """,
                (
                    int(record.channel_id or 0),
                    int(record.message_id),
                    record.filename,
                    filename_norm,
                    ext,
                    int(record.file_size or 0),
                    record.message_date,
                    record.status,
                    record.calibre_id,
                    record.source,
                    record.details,
                    processed_at,
                ),
            )

    def get_imported_by_ids(
        self,
        message_ids: Sequence[int],
        channel_id: Optional[int] = None,
    ) -> Dict[int, ImportedRecord]:
        if not message_ids:
            return {}
        result: Dict[int, ImportedRecord] = {}
        ids = [int(mid) for mid in message_ids]
        chunk_size = 500
        with self._connect() as conn:
            for start in range(0, len(ids), chunk_size):
                chunk = ids[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                if channel_id is not None:
                    rows = conn.execute(
                        f"SELECT * FROM imported_files "
                        f"WHERE channel_id = ? AND message_id IN ({placeholders})",
                        [int(channel_id), *chunk],
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"SELECT * FROM imported_files WHERE message_id IN ({placeholders})",
                        chunk,
                    ).fetchall()
                for row in rows:
                    result[int(row["message_id"])] = self._row_to_record(row)
        return result

    def get_all_imported(
        self, channel_id: Optional[int] = None
    ) -> Dict[int, ImportedRecord]:
        result: Dict[int, ImportedRecord] = {}
        with self._connect() as conn:
            if channel_id is not None:
                rows = conn.execute(
                    "SELECT * FROM imported_files WHERE channel_id = ?",
                    (int(channel_id),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM imported_files").fetchall()
            for row in rows:
                result[int(row["message_id"])] = self._row_to_record(row)
        return result

    def query_imported_files(
        self,
        channel_id: Optional[int] = None,
        status: Optional[str] = None,
        search: str = "",
        limit: int = 500,
    ) -> List[ImportedRecord]:
        """Consulta paginada do histórico de arquivos processados com filtros."""
        clauses: List[str] = []
        params: List[object] = []

        if channel_id is not None:
            clauses.append("channel_id = ?")
            params.append(int(channel_id))
        if status:
            clauses.append("status = ?")
            params.append(status)
        if search.strip():
            norm = normalize_text(search)
            if norm:
                clauses.append("(filename_norm LIKE ? OR lower(filename) LIKE ?)")
                params.extend([f"%{norm}%", f"%{search.strip().lower()}%"])
            else:
                clauses.append("lower(filename) LIKE ?")
                params.append(f"%{search.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM imported_files {where_sql} "
            "ORDER BY processed_at DESC LIMIT ?"
        )
        params.append(max(1, int(limit)))

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_record(row) for row in rows]

    def get_imported_filename_norms(
        self, statuses: Iterable[str] = ("imported", "duplicate")
    ) -> Set[str]:
        status_list = list(statuses)
        if not status_list:
            return set()
        placeholders = ",".join("?" for _ in status_list)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT DISTINCT filename_norm FROM imported_files WHERE status IN ({placeholders})",
                status_list,
            ).fetchall()
            return {str(row["filename_norm"]) for row in rows if row["filename_norm"]}

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> ImportedRecord:
        keys = set(row.keys())
        return ImportedRecord(
            message_id=int(row["message_id"]),
            filename=str(row["filename"]),
            file_size=int(row["file_size"] or 0),
            message_date=str(row["message_date"] or ""),
            status=str(row["status"]),
            processed_at=str(row["processed_at"]),
            details=str(row["details"] or ""),
            ext=str(row["ext"] or ""),
            calibre_id=int(row["calibre_id"]) if row["calibre_id"] is not None else None,
            source=str(row["source"] or "download"),
            channel_id=int(row["channel_id"]) if "channel_id" in keys else 0,
        )

    # --- legacy_duplicates ---

    def add_legacy_duplicate(self, filename: str) -> None:
        norm = normalize_text(filename)
        if not norm:
            return
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO legacy_duplicates (filename_norm, filename, imported_at)
                VALUES (?, ?, ?)
                """,
                (norm, filename.strip(), self._now_iso()),
            )

    def get_legacy_duplicate_norms(self) -> Set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT filename_norm FROM legacy_duplicates"
            ).fetchall()
            return {str(row["filename_norm"]) for row in rows}

    # --- ignored_files ---

    def log_ignored(
        self, message_id: int, filename: str, ext: str, channel_id: int = 0
    ) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ignored_files (channel_id, message_id, filename, ext, logged_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (int(channel_id or 0), int(message_id), filename, ext, self._now_iso()),
            )

    # --- period_scans ---

    def save_period_scan(
        self,
        start_date: str,
        end_date: str,
        items: Sequence[dict],
        channel_id: int = 0,
        keep_last: int = 30,
    ) -> int:
        pending_count = sum(1 for i in items if i.get("status") == "pending")
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO period_scans (
                    channel_id, start_date, end_date, total_found, pending_count, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    int(channel_id or 0),
                    start_date,
                    end_date,
                    len(items),
                    pending_count,
                    self._now_iso(),
                ),
            )
            scan_id = int(cur.lastrowid or 0)
            conn.executemany(
                """
                INSERT OR REPLACE INTO period_scan_items (
                    scan_id, message_id, filename, ext, file_size,
                    message_date, status, status_detail
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        scan_id,
                        int(item["message_id"]),
                        str(item["filename"]),
                        str(item["ext"]),
                        int(item.get("file_size", 0)),
                        str(item.get("message_date", "")),
                        str(item["status"]),
                        str(item.get("status_detail", "")),
                    )
                    for item in items
                ],
            )
        if keep_last > 0:
            self.prune_old_period_scans(keep_last=keep_last)
        return scan_id

    def prune_old_period_scans(self, keep_last: int = 30) -> int:
        """Mantém apenas as N varreduras mais recentes para limitar o tamanho do banco."""
        if keep_last <= 0:
            return 0
        with self._write_lock, self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM period_scans
                WHERE id NOT IN (
                    SELECT id FROM period_scans ORDER BY id DESC LIMIT ?
                )
                """,
                (int(keep_last),),
            )
            return int(cur.rowcount or 0)

    # --- search_history ---

    def record_search_query(self, query: str, keep_last: int = 30) -> None:
        clean = (query or "").strip()
        if not clean:
            return
        now = self._now_iso()
        limit = max(1, int(keep_last))
        with self._write_lock, self._connect() as conn:
            # Remove e reinsere para garantir novo id crescente e mover ao topo
            conn.execute("DELETE FROM search_history WHERE query = ?", (clean,))
            conn.execute(
                "INSERT INTO search_history (query, searched_at) VALUES (?, ?)",
                (clean, now),
            )
            conn.execute(
                """
                DELETE FROM search_history
                WHERE id NOT IN (
                    SELECT id FROM search_history ORDER BY searched_at DESC, id DESC LIMIT ?
                )
                """,
                (limit,),
            )

    def list_search_history(self, limit: int = 30) -> List[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT query FROM search_history ORDER BY searched_at DESC, id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [str(row["query"]) for row in rows]

    def clear_search_history(self) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute("DELETE FROM search_history")

    # --- channels ---

    def list_channels(self, only_enabled: bool = False) -> List[ChannelConfig]:
        query = "SELECT * FROM channels"
        if only_enabled:
            query += " WHERE enabled = 1"
        query += " ORDER BY lower(name) ASC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
            return [self._row_to_channel(row) for row in rows]

    def get_channel(self, channel_id: int) -> Optional[ChannelConfig]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM channels WHERE channel_id = ?", (int(channel_id),)
            ).fetchone()
            return self._row_to_channel(row) if row else None

    def upsert_channel(self, channel: ChannelConfig) -> None:
        now = self._now_iso()
        exts_csv = ",".join(sorted(channel.allowed_extensions_set))
        with self._write_lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channels (
                    channel_id, name, username, enabled,
                    default_start_message_id, next_message_id,
                    download_path, delay_between_downloads,
                    allowed_extensions, import_to_calibre, calibre_library_path,
                    include_keywords, exclude_keywords, min_size_mb, max_size_mb,
                    subfolder_mode, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    name = excluded.name,
                    username = excluded.username,
                    enabled = excluded.enabled,
                    default_start_message_id = excluded.default_start_message_id,
                    next_message_id = excluded.next_message_id,
                    download_path = excluded.download_path,
                    delay_between_downloads = excluded.delay_between_downloads,
                    allowed_extensions = excluded.allowed_extensions,
                    import_to_calibre = excluded.import_to_calibre,
                    calibre_library_path = excluded.calibre_library_path,
                    include_keywords = excluded.include_keywords,
                    exclude_keywords = excluded.exclude_keywords,
                    min_size_mb = excluded.min_size_mb,
                    max_size_mb = excluded.max_size_mb,
                    subfolder_mode = excluded.subfolder_mode,
                    updated_at = excluded.updated_at
                """,
                (
                    int(channel.channel_id),
                    channel.name.strip() or str(channel.channel_id),
                    channel.username.strip(),
                    1 if channel.enabled else 0,
                    int(channel.default_start_message_id),
                    int(channel.next_message_id),
                    channel.download_path.strip(),
                    int(channel.delay_between_downloads),
                    exts_csv,
                    1 if channel.import_to_calibre else 0,
                    channel.calibre_library_path.strip(),
                    channel.include_keywords.strip(),
                    channel.exclude_keywords.strip(),
                    max(0, int(channel.min_size_mb)),
                    max(0, int(channel.max_size_mb)),
                    (channel.subfolder_mode or "none").strip().lower(),
                    now,
                    now,
                ),
            )

    def delete_channel(self, channel_id: int) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute(
                "DELETE FROM channels WHERE channel_id = ?", (int(channel_id),)
            )

    def get_channel_next_message_id(self, channel_id: int, default_id: int = 1) -> int:
        ch = self.get_channel(channel_id)
        if ch is not None:
            return ch.next_message_id
        val = self.get_state("next_message_id")
        if val is not None:
            try:
                return int(val)
            except ValueError:
                pass
        return default_id

    def set_channel_next_message_id(self, channel_id: int, next_id: int) -> None:
        with self._write_lock, self._connect() as conn:
            conn.execute(
                "UPDATE channels SET next_message_id = ?, updated_at = ? WHERE channel_id = ?",
                (int(next_id), self._now_iso(), int(channel_id)),
            )

    @staticmethod
    def _row_to_channel(row: sqlite3.Row) -> ChannelConfig:
        keys = set(row.keys())
        raw_exts = str(row["allowed_extensions"] or "")
        exts = [e.strip().lower() for e in raw_exts.split(",") if e.strip()]
        calibre_path = str(row["calibre_library_path"] or "")
        import_to_calibre = (
            bool(row["import_to_calibre"])
            if "import_to_calibre" in keys
            else bool(calibre_path)
        )
        return ChannelConfig(
            channel_id=int(row["channel_id"]),
            name=str(row["name"]),
            username=str(row["username"] or ""),
            enabled=bool(row["enabled"]),
            default_start_message_id=int(row["default_start_message_id"] or 1),
            next_message_id=int(row["next_message_id"] or 1),
            download_path=str(row["download_path"] or ""),
            delay_between_downloads=int(row["delay_between_downloads"] or 0),
            allowed_extensions=exts or [".epub", ".pdf", ".mobi", ".azw3"],
            import_to_calibre=import_to_calibre,
            calibre_library_path=calibre_path,
            include_keywords=str(row["include_keywords"] or "") if "include_keywords" in keys else "",
            exclude_keywords=str(row["exclude_keywords"] or "") if "exclude_keywords" in keys else "",
            min_size_mb=int(row["min_size_mb"] or 0) if "min_size_mb" in keys else 0,
            max_size_mb=int(row["max_size_mb"] or 0) if "max_size_mb" in keys else 0,
            subfolder_mode=str(row["subfolder_mode"] or "none") if "subfolder_mode" in keys else "none",
        )

    # --- Migração automática de arquivos legados ---

    def migrate_legacy_files(
        self,
        state_json_path: str,
        imported_jsonl_path: str,
        calibre_log_path: str,
        default_start_message_id: int,
    ) -> None:
        """Importa de forma idempotente os dados de JSON/JSONL/LOG legados para o SQLite."""
        # Saída rápida quando nenhum arquivo legado existe e o estado já foi inicializado
        has_any_legacy = any(
            os.path.exists(p)
            for p in (state_json_path, imported_jsonl_path, calibre_log_path)
            if p
        )
        if self.get_state("legacy_migration_done") == "1" and not has_any_legacy:
            return

        # 1. next_message_id
        if self.get_state("next_message_id") is None:
            next_id = default_start_message_id
            if os.path.exists(state_json_path):
                try:
                    with open(state_json_path, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                    next_id = int(data.get("next_message_id", default_start_message_id))
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            self.set_state("next_message_id", str(next_id))

        # 2. imported_history.jsonl (se existir e ainda não migrado)
        if os.path.exists(imported_jsonl_path) and not self.get_state(
            "migrated_imported_jsonl"
        ):
            try:
                with open(imported_jsonl_path, "r", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                            msg_id = int(data["message_id"])
                            filename = str(data.get("filename", ""))
                            self.upsert_imported_record(
                                ImportedRecord(
                                    message_id=msg_id,
                                    filename=filename,
                                    file_size=int(data.get("file_size", 0)),
                                    message_date=str(data.get("message_date", "")),
                                    status=str(data.get("status", "imported")),
                                    processed_at=str(data.get("processed_at", "")),
                                    details=str(data.get("details", "")),
                                    source="legacy_jsonl",
                                )
                            )
                        except (KeyError, ValueError, json.JSONDecodeError):
                            continue
                self.set_state("migrated_imported_jsonl", "1")
            except OSError:
                pass

        # 3. calibre_duplicates.log (atualiza sempre de forma idempotente)
        if os.path.exists(calibre_log_path):
            try:
                with open(
                    calibre_log_path, "r", encoding="utf-8", errors="replace"
                ) as fh:
                    for line in fh:
                        match = _DUPLICATE_RE.search(line)
                        if match:
                            self.add_legacy_duplicate(match.group(1))
            except OSError:
                pass

        self.set_state("legacy_migration_done", "1")
