"""Camada de persistência SQLite unificada para o Media Finder.

Centraliza configurações, histórico de arquivos, rastreamento sequencial,
cache de arquivos indexados e favoritos em um único banco SQLite seguro
(sem ``pickle``), com suporte a WAL e acesso thread-safe.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional


DEFAULT_DB_PATH = Path("media_finder.db")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS file_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    opened_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS read_files (
    folder TEXT NOT NULL,
    filename TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY (folder, filename)
);

CREATE TABLE IF NOT EXISTS cached_folders (
    folder_path TEXT PRIMARY KEY,
    config_hash TEXT NOT NULL,
    folder_mtime REAL NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cached_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_path TEXT NOT NULL,
    path TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER DEFAULT 0,
    mtime REAL DEFAULT 0.0,
    FOREIGN KEY (folder_path) REFERENCES cached_folders(folder_path) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_cached_files_folder ON cached_files(folder_path);
CREATE INDEX IF NOT EXISTS idx_cached_files_name ON cached_files(name);

CREATE TABLE IF NOT EXISTS favorites (
    file_path TEXT PRIMARY KEY,
    label TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS file_tags (
    file_path TEXT NOT NULL,
    tag_id INTEGER NOT NULL,
    PRIMARY KEY (file_path, tag_id),
    FOREIGN KEY (tag_id) REFERENCES tags(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS filter_presets (
    name TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tmdb_cache (
    query_key TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS access_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    collection TEXT,
    opened_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_access_stats_opened_at ON access_stats(opened_at);
CREATE INDEX IF NOT EXISTS idx_access_stats_collection ON access_stats(collection);
"""


def _utc_now_iso() -> str:
    """Retorna timestamp UTC atual em formato ISO-8601."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Gerencia a conexão e as operações do banco SQLite."""

    def __init__(self, db_path: Optional[Path | str] = None):
        """Inicializa o banco SQLite e garante que o schema existe.

        Args:
            db_path: Caminho para o arquivo ``.db`` (ou ``":memory:"`` para testes).
        """
        self.db_path = str(db_path) if db_path is not None else str(DEFAULT_DB_PATH)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.executescript(_SCHEMA_SQL)
            self._has_fts5 = self._init_fts5()
            self._conn.commit()

    def _init_fts5(self) -> bool:
        """Inicializa índice FTS5 para busca rápida se disponível no SQLite."""
        try:
            self._conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS cached_files_fts
                USING fts5(path UNINDEXED, name, folder_path UNINDEXED);
                """
            )
            return True
        except sqlite3.OperationalError:
            return False

    def close(self) -> None:
        """Fecha a conexão com o banco de dados."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Context manager thread-safe com commit automático ou rollback em erro."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # ------------------------------------------------------------------
    # Settings (configurações chave-valor serializadas em JSON)
    # ------------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Obtém uma configuração por chave."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (json.JSONDecodeError, TypeError):
            return default

    def set_setting(self, key: str, value: Any) -> None:
        """Define/atualiza uma configuração."""
        encoded = json.dumps(value, ensure_ascii=False)
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, encoded, _utc_now_iso()),
            )

    def get_all_settings(self) -> Dict[str, Any]:
        """Retorna todas as configurações salvas como dicionário."""
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        result: Dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except (json.JSONDecodeError, TypeError):
                continue
        return result

    def set_many_settings(self, settings: Dict[str, Any]) -> None:
        """Salva múltiplas configurações em uma única transação."""
        now = _utc_now_iso()
        with self.transaction() as conn:
            for key, value in settings.items():
                encoded = json.dumps(value, ensure_ascii=False)
                conn.execute(
                    """
                    INSERT INTO settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, encoded, now),
                )

    # ------------------------------------------------------------------
    # File history
    # ------------------------------------------------------------------

    def add_history(self, file_path: str, limit: int = 50) -> None:
        """Adiciona um arquivo ao histórico (mais recente primeiro) respeitando o limite."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM file_history WHERE file_path = ?", (file_path,))
            conn.execute(
                "INSERT INTO file_history (file_path, opened_at) VALUES (?, ?)",
                (file_path, _utc_now_iso()),
            )
            conn.execute(
                """
                DELETE FROM file_history
                WHERE id NOT IN (
                    SELECT id FROM file_history ORDER BY id DESC LIMIT ?
                )
                """,
                (max(1, limit),),
            )

    def get_history(self, limit: int = 50) -> List[str]:
        """Retorna os caminhos do histórico do mais recente ao mais antigo."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT file_path FROM file_history ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [row["file_path"] for row in rows]

    def replace_history(self, file_paths: List[str], limit: int = 50) -> None:
        """Substitui o histórico inteiro (ordem: mais recente primeiro)."""
        trimmed = file_paths[: max(1, limit)]
        now = _utc_now_iso()
        with self.transaction() as conn:
            conn.execute("DELETE FROM file_history")
            # Insere do mais antigo para o mais recente para preservar ORDER BY id DESC
            for path in reversed(trimmed):
                conn.execute(
                    "INSERT INTO file_history (file_path, opened_at) VALUES (?, ?)",
                    (path, now),
                )

    # ------------------------------------------------------------------
    # Sequential read tracker
    # ------------------------------------------------------------------

    def mark_file_read(self, folder: str, filename: str) -> None:
        """Marca um arquivo como lido em uma pasta."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO read_files (folder, filename, read_at)
                VALUES (?, ?, ?)
                """,
                (folder, filename, _utc_now_iso()),
            )

    def is_file_read(self, folder: str, filename: str) -> bool:
        """Verifica se um arquivo já foi marcado como lido."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM read_files WHERE folder = ? AND filename = ?",
                (folder, filename),
            ).fetchone()
        return row is not None

    def get_read_files(self, folder: str) -> List[str]:
        """Lista os arquivos lidos de uma pasta."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT filename FROM read_files WHERE folder = ? ORDER BY read_at ASC",
                (folder,),
            ).fetchall()
        return [row["filename"] for row in rows]

    def reset_folder_read(self, folder: str) -> None:
        """Remove todos os registros de leitura de uma pasta."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM read_files WHERE folder = ?", (folder,))

    # ------------------------------------------------------------------
    # Cache de arquivos
    # ------------------------------------------------------------------

    def get_cached_folder_meta(self, folder_path: str) -> Optional[Dict[str, Any]]:
        """Retorna metadados de cache para uma pasta."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT folder_path, config_hash, folder_mtime, updated_at
                FROM cached_folders WHERE folder_path = ?
                """,
                (folder_path,),
            ).fetchone()
        return dict(row) if row is not None else None

    def replace_folder_cache(
        self,
        folder_path: str,
        config_hash: str,
        folder_mtime: float,
        files: List[Dict[str, Any]],
    ) -> None:
        """Substitui atomicamente o cache de uma pasta."""
        now = _utc_now_iso()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO cached_folders (folder_path, config_hash, folder_mtime, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(folder_path) DO UPDATE SET
                    config_hash = excluded.config_hash,
                    folder_mtime = excluded.folder_mtime,
                    updated_at = excluded.updated_at
                """,
                (folder_path, config_hash, folder_mtime, now),
            )
            conn.execute("DELETE FROM cached_files WHERE folder_path = ?", (folder_path,))
            rows = [
                (
                    folder_path,
                    f["path"],
                    f.get("name") or Path(f["path"]).name,
                    int(f.get("size", 0)),
                    float(f.get("mtime", 0.0)),
                )
                for f in files
            ]
            conn.executemany(
                """
                INSERT INTO cached_files (folder_path, path, name, size, mtime)
                VALUES (?, ?, ?, ?, ?)
                """,
                rows,
            )
            if self._has_fts5:
                conn.execute(
                    "DELETE FROM cached_files_fts WHERE folder_path = ?",
                    (folder_path,),
                )
                conn.executemany(
                    "INSERT INTO cached_files_fts (path, name, folder_path) VALUES (?, ?, ?)",
                    [(r[1], r[2], r[0]) for r in rows],
                )

    def query_cached_files(
        self,
        keywords: Optional[List[str]] = None,
        match_all: bool = False,
    ) -> List[Dict[str, Any]]:
        """Consulta arquivos em cache com filtro opcional de palavras-chave (AND/OR)."""
        sql = "SELECT folder_path, path, name, size, mtime FROM cached_files"
        params: List[Any] = []
        if keywords:
            clauses = []
            for kw in keywords:
                clauses.append("LOWER(name) LIKE ?")
                params.append(f"%{kw.lower()}%")
            joiner = " AND " if match_all else " OR "
            sql += " WHERE " + joiner.join(clauses)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def pick_random_cached_file(
        self,
        keywords: Optional[List[str]] = None,
        keywords_match_all: bool = False,
        exclude_prefixes: Optional[List[str]] = None,
        ignored_extensions: Optional[List[str]] = None,
    ) -> Optional[str]:
        """Sorteia um arquivo diretamente no SQLite (``ORDER BY RANDOM() LIMIT 1``)."""
        clauses: List[str] = []
        params: List[Any] = []

        kws = [k.strip().lower() for k in (keywords or []) if k.strip()]
        if kws:
            joiner = " AND " if keywords_match_all else " OR "
            sub = [f"LOWER(name) LIKE ?" for _ in kws]
            clauses.append(f"({joiner.join(sub)})")
            params.extend(f"%{k}%" for k in kws)

        for prefix in exclude_prefixes or []:
            if prefix:
                clauses.append("name NOT LIKE ?")
                params.append(f"{prefix}%")

        for ext in ignored_extensions or []:
            clean = ext.strip().lower().lstrip(".")
            if clean:
                clauses.append("LOWER(name) NOT LIKE ?")
                params.append(f"%.{clean}")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            row = self._conn.execute(
                f"SELECT path FROM cached_files {where_sql} ORDER BY RANDOM() LIMIT 1",
                params,
            ).fetchone()
        return str(row["path"]) if row is not None else None

    def clear_file_cache(self) -> None:
        """Remove todos os dados de cache de arquivos."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM cached_files")
            conn.execute("DELETE FROM cached_folders")
            if self._has_fts5:
                conn.execute("DELETE FROM cached_files_fts")

    def search_instant(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Busca instantânea de arquivos via SQLite FTS5 (com fallback LIKE)."""
        term = (query or "").strip()
        if not term:
            return []
        safe_limit = max(1, min(int(limit), 500))
        with self._lock:
            if self._has_fts5:
                # Sanitiza tokens para consulta FTS5 segura (prefix match)
                tokens = [
                    "".join(ch for ch in part if ch.isalnum() or ch == "_")
                    for part in term.split()
                ]
                tokens = [t for t in tokens if t]
                if not tokens:
                    return []
                fts_query = " AND ".join(f'"{t}"*' for t in tokens)
                try:
                    rows = self._conn.execute(
                        """
                        SELECT cf.folder_path, cf.path, cf.name, cf.size, cf.mtime
                        FROM cached_files_fts fts
                        JOIN cached_files cf ON cf.path = fts.path AND cf.folder_path = fts.folder_path
                        WHERE cached_files_fts MATCH ?
                        LIMIT ?
                        """,
                        (fts_query, safe_limit),
                    ).fetchall()
                    return [dict(row) for row in rows]
                except sqlite3.OperationalError:
                    pass
            rows = self._conn.execute(
                """
                SELECT folder_path, path, name, size, mtime
                FROM cached_files
                WHERE LOWER(name) LIKE ?
                LIMIT ?
                """,
                (f"%{term.lower()}%", safe_limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_cache_stats(self) -> Dict[str, Any]:
        """Retorna estatísticas do cache armazenado no SQLite."""
        with self._lock:
            folder_rows = self._conn.execute(
                """
                SELECT cf.folder_path, cf.updated_at, COUNT(f.id) AS file_count
                FROM cached_folders cf
                LEFT JOIN cached_files f ON f.folder_path = cf.folder_path
                GROUP BY cf.folder_path
                """
            ).fetchall()
        total_files = sum(row["file_count"] for row in folder_rows)
        db_size = 0
        if self.db_path != ":memory:":
            p = Path(self.db_path)
            if p.exists():
                db_size = p.stat().st_size
        return {
            "folder_count": len(folder_rows),
            "file_count": total_files,
            "file_size": db_size,
            "folders": [
                {
                    "folder": row["folder_path"],
                    "files": row["file_count"],
                    "updated": row["updated_at"],
                }
                for row in folder_rows
            ],
        }

    # ------------------------------------------------------------------
    # Favoritos (suporte para evolução de features)
    # ------------------------------------------------------------------

    def add_favorite(self, file_path: str, label: str = "") -> None:
        """Adiciona ou atualiza um arquivo favorito."""
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO favorites (file_path, label, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET label = excluded.label
                """,
                (file_path, label, _utc_now_iso()),
            )

    def remove_favorite(self, file_path: str) -> None:
        """Remove um arquivo dos favoritos."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM favorites WHERE file_path = ?", (file_path,))

    def list_favorites(self) -> List[Dict[str, str]]:
        """Lista todos os favoritos."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT file_path, label, created_at FROM favorites ORDER BY created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Tags personalizadas
    # ------------------------------------------------------------------

    def add_tag(self, file_path: str, tag_name: str) -> None:
        """Associa uma tag a um arquivo (criando a tag se necessário)."""
        clean_tag = tag_name.strip().lower()
        if not clean_tag:
            return
        with self.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (clean_tag,))
            row = conn.execute("SELECT id FROM tags WHERE name = ?", (clean_tag,)).fetchone()
            conn.execute(
                "INSERT OR IGNORE INTO file_tags (file_path, tag_id) VALUES (?, ?)",
                (file_path, row["id"]),
            )

    def remove_tag(self, file_path: str, tag_name: str) -> None:
        """Remove uma tag de um arquivo."""
        clean_tag = tag_name.strip().lower()
        with self.transaction() as conn:
            conn.execute(
                """
                DELETE FROM file_tags
                WHERE file_path = ? AND tag_id = (SELECT id FROM tags WHERE name = ?)
                """,
                (file_path, clean_tag),
            )

    def get_file_tags(self, file_path: str) -> List[str]:
        """Retorna todas as tags associadas a um arquivo."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT t.name FROM tags t
                JOIN file_tags ft ON ft.tag_id = t.id
                WHERE ft.file_path = ?
                ORDER BY t.name ASC
                """,
                (file_path,),
            ).fetchall()
        return [row["name"] for row in rows]

    def get_files_by_tag(self, tag_name: str) -> List[str]:
        """Lista todos os arquivos associados a uma tag."""
        clean_tag = tag_name.strip().lower()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT ft.file_path FROM file_tags ft
                JOIN tags t ON t.id = ft.tag_id
                WHERE t.name = ?
                ORDER BY ft.file_path ASC
                """,
                (clean_tag,),
            ).fetchall()
        return [row["file_path"] for row in rows]

    # ------------------------------------------------------------------
    # Presets de filtros salvos
    # ------------------------------------------------------------------

    def save_preset(self, name: str, config: Dict[str, Any]) -> None:
        """Salva ou atualiza um preset de filtros."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("O nome do preset não pode ser vazio.")
        encoded = json.dumps(config, ensure_ascii=False)
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO filter_presets (name, config_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (clean_name, encoded, _utc_now_iso()),
            )

    def get_preset(self, name: str) -> Optional[Dict[str, Any]]:
        """Obtém um preset salvo pelo nome."""
        with self._lock:
            row = self._conn.execute(
                "SELECT config_json FROM filter_presets WHERE name = ?", (name.strip(),)
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["config_json"])
        except (json.JSONDecodeError, TypeError):
            return None

    def list_presets(self) -> List[str]:
        """Lista os nomes de todos os presets salvos."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM filter_presets ORDER BY name ASC"
            ).fetchall()
        return [row["name"] for row in rows]

    def delete_preset(self, name: str) -> None:
        """Remove um preset salvo."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM filter_presets WHERE name = ?", (name.strip(),))

    # ------------------------------------------------------------------
    # Cache de metadados TMDb
    # ------------------------------------------------------------------

    def get_tmdb_cache(self, query_key: str) -> Optional[Dict[str, Any]]:
        """Obtém metadados TMDb em cache."""
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM tmdb_cache WHERE query_key = ?", (query_key,)
            ).fetchone()
        if row is None:
            return None
        try:
            return json.loads(row["payload_json"])
        except (json.JSONDecodeError, TypeError):
            return None

    def set_tmdb_cache(self, query_key: str, payload: Dict[str, Any]) -> None:
        """Armazena metadados TMDb em cache no SQLite."""
        encoded = json.dumps(payload, ensure_ascii=False)
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO tmdb_cache (query_key, payload_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(query_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                (query_key, encoded, _utc_now_iso()),
            )

    # ------------------------------------------------------------------
    # Estatísticas de consumo
    # ------------------------------------------------------------------

    def record_access(self, file_path: str, collection: Optional[str] = None) -> None:
        """Registra abertura/seleção de um arquivo para estatísticas."""
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO access_stats (file_path, collection, opened_at) VALUES (?, ?, ?)",
                (file_path, collection, _utc_now_iso()),
            )

    def get_consumption_stats(self, limit_top: int = 10) -> Dict[str, Any]:
        """Retorna resumo de estatísticas de consumo."""
        with self._lock:
            total_opened = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM access_stats"
            ).fetchone()["cnt"]
            total_read = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM read_files"
            ).fetchone()["cnt"]
            total_favorites = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM favorites"
            ).fetchone()["cnt"]
            top_collections = self._conn.execute(
                """
                SELECT collection, COUNT(*) AS cnt
                FROM access_stats
                WHERE collection IS NOT NULL AND collection != ''
                GROUP BY collection
                ORDER BY cnt DESC
                LIMIT ?
                """,
                (max(1, limit_top),),
            ).fetchall()
            recent_daily = self._conn.execute(
                """
                SELECT SUBSTR(opened_at, 1, 10) AS day, COUNT(*) AS cnt
                FROM access_stats
                GROUP BY day
                ORDER BY day DESC
                LIMIT 30
                """
            ).fetchall()
        return {
            "total_opened": total_opened,
            "total_read": total_read,
            "total_favorites": total_favorites,
            "top_collections": [dict(row) for row in top_collections],
            "daily_activity": [dict(row) for row in recent_daily],
        }

    def get_collection_progress(self, folder: str, all_filenames: List[str]) -> Dict[str, Any]:
        """Calcula progresso de leitura de uma coleção/pasta."""
        read_set = set(self.get_read_files(folder))
        total = len(all_filenames)
        read_count = sum(1 for name in all_filenames if name in read_set)
        percent = (read_count / total * 100.0) if total > 0 else 0.0
        return {
            "folder": folder,
            "read_count": read_count,
            "total_count": total,
            "percent": round(percent, 1),
            "unread": [name for name in all_filenames if name not in read_set],
        }

    # ------------------------------------------------------------------
    # Migração não destrutiva de arquivos JSON legados
    # ------------------------------------------------------------------

    def migrate_from_json_config(self, config_path: Path | str) -> bool:
        """Importa configurações e histórico de ``config.json`` se o banco estiver vazio."""
        path = Path(config_path)
        if not path.exists() or self.get_all_settings():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        if not isinstance(data, dict):
            return False

        history = data.pop("file_history", [])
        self.set_many_settings(data)
        if isinstance(history, list) and history:
            self.replace_history([str(item) for item in history], limit=max(50, len(history)))
        return True

    def migrate_from_read_tracker(self, tracker_path: Path | str) -> int:
        """Importa registros de leitura de ``read_files_tracker.json``."""
        path = Path(tracker_path)
        if not path.exists():
            return 0
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return 0
        if not isinstance(data, dict):
            return 0

        imported = 0
        now = _utc_now_iso()
        with self.transaction() as conn:
            for folder, filenames in data.items():
                if not isinstance(filenames, list):
                    continue
                for filename in filenames:
                    cursor = conn.execute(
                        """
                        INSERT OR IGNORE INTO read_files (folder, filename, read_at)
                        VALUES (?, ?, ?)
                        """,
                        (str(folder), str(filename), now),
                    )
                    imported += cursor.rowcount
        return imported
