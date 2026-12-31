"""Pipeline de integração bidirecional entre Telegram/Calibre e Media Finder."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from media_management.config import create_finder_config_manager
from media_management.database import UnifiedDatabase
from media_management.finder.sequential_selector import extract_collection_name


def register_download_folder_in_finder(
    db: UnifiedDatabase,
    folder_path: str | Path,
) -> List[str]:
    """Garante que uma pasta de download do Telegram conste na lista de pastas do Finder."""
    normalized = str(Path(folder_path))
    cfg_mgr = create_finder_config_manager(db)
    cfg = cfg_mgr.load_config()
    folders: List[str] = list(cfg.get("folders") or [])
    if normalized not in folders:
        folders.append(normalized)
        cfg["folders"] = folders
        cfg_mgr.save_config(cfg)
    return folders


def index_file_in_finder(
    db: UnifiedDatabase,
    file_path: str | Path,
) -> bool:
    """Indexa incrementalmente um arquivo baixado em ``cached_files`` e no FTS5.

    Retorna ``True`` se o arquivo foi inserido/atualizado, ``False`` se já não existir.
    """
    path = Path(file_path)
    folder_str = str(path.parent)
    file_str = str(path)
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        stat = path.stat()
        size = int(stat.st_size)
        mtime = float(stat.st_mtime)
    except OSError:
        size = 0
        mtime = 0.0

    with db.finder.transaction() as conn:
        conn.execute(
            """
            INSERT INTO cached_folders (folder_path, config_hash, folder_mtime, updated_at)
            VALUES (?, 'incremental', ?, ?)
            ON CONFLICT(folder_path) DO UPDATE SET
                folder_mtime = excluded.folder_mtime,
                updated_at = excluded.updated_at
            """,
            (folder_str, mtime, now_iso),
        )
        existing = conn.execute(
            "SELECT id FROM cached_files WHERE path = ?",
            (file_str,),
        ).fetchone()
        if existing is not None:
            conn.execute(
                "UPDATE cached_files SET name = ?, size = ?, mtime = ? WHERE id = ?",
                (path.name, size, mtime, existing["id"]),
            )
            rowid = int(existing["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO cached_files (folder_path, path, name, size, mtime)
                VALUES (?, ?, ?, ?, ?)
                """,
                (folder_str, file_str, path.name, size, mtime),
            )
            rowid = int(cur.lastrowid or 0)

        if getattr(db.finder, "_has_fts5", False) and rowid:
            conn.execute("DELETE FROM cached_files_fts WHERE path = ?", (file_str,))
            conn.execute(
                "INSERT INTO cached_files_fts (path, name, folder_path) VALUES (?, ?, ?)",
                (file_str, path.name, folder_str),
            )
    return True


def get_telegram_origin_for_file(
    db: UnifiedDatabase,
    file_path: str | Path,
) -> Optional[Dict[str, Any]]:
    """Consulta se um arquivo consta em ``imported_files`` do módulo Telegram."""
    name = Path(file_path).name
    norm = name.lower()
    row = db.finder._conn.execute(
        """
        SELECT i.channel_id, i.message_id, i.filename, i.status,
               i.calibre_id, i.source, i.processed_at,
               c.name AS channel_name
        FROM imported_files i
        LEFT JOIN channels c ON c.channel_id = i.channel_id
        WHERE LOWER(i.filename) = ? OR i.filename_norm = ?
        ORDER BY i.processed_at DESC
        LIMIT 1
        """,
        (norm, norm),
    ).fetchone()
    if row is None:
        return None
    return {
        "channel_id": row["channel_id"],
        "channel_name": row["channel_name"] or f"Canal {row['channel_id']}",
        "message_id": row["message_id"],
        "filename": row["filename"],
        "status": row["status"],
        "calibre_id": row["calibre_id"],
        "source": row["source"],
        "processed_at": row["processed_at"],
    }


def get_finder_status_for_file(
    db: UnifiedDatabase,
    file_path: str | Path,
) -> Dict[str, bool]:
    """Retorna status de leitura, favorito e presença no cache local do Finder."""
    path = Path(file_path)
    file_str = str(path)
    folder_str = str(path.parent)
    is_read = db.finder.is_file_read(folder_str, path.name)
    fav_row = db.finder._conn.execute(
        "SELECT 1 FROM favorites WHERE file_path = ?",
        (file_str,),
    ).fetchone()
    cache_row = db.finder._conn.execute(
        "SELECT 1 FROM cached_files WHERE LOWER(name) = ? LIMIT 1",
        (path.name.lower(),),
    ).fetchone()
    return {
        "is_read": bool(is_read),
        "is_favorite": fav_row is not None,
        "in_local_cache": cache_row is not None,
    }


def get_collection_search_query(file_path: str | Path) -> str:
    """Extrai o nome base da coleção/série para buscar continuação no Telegram."""
    name = Path(file_path).name
    collection = extract_collection_name(name).strip()
    return collection or Path(file_path).stem


def list_unified_library(
    db: UnifiedDatabase,
    source_filter: str = "all",
    query: str = "",
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Retorna uma lista unificada combinando Finder, Telegram e Favoritos.

    ``source_filter`` aceita: ``"all"``, ``"finder"``, ``"telegram"``,
    ``"favorites"``, ``"read"``.
    """
    q = query.strip().lower()
    fav_map = {f["file_path"]: f.get("label", "") for f in db.finder.list_favorites()}

    read_pairs = {
        (str(r["folder"]), str(r["filename"]))
        for r in db.finder._conn.execute("SELECT folder, filename FROM read_files").fetchall()
    }

    items: List[Dict[str, Any]] = []
    seen_paths: set[str] = set()

    if source_filter in {"all", "favorites"}:
        for fpath, label in fav_map.items():
            p = Path(fpath)
            if q and q not in p.name.lower() and q not in fpath.lower():
                continue
            items.append(
                {
                    "path": fpath,
                    "name": label or p.name,
                    "source": "Favorito",
                    "is_favorite": True,
                    "is_read": (str(p.parent), p.name) in read_pairs,
                }
            )
            seen_paths.add(fpath)

    if source_filter in {"all", "read"}:
        for folder, fname in sorted(read_pairs):
            fpath = str(Path(folder) / fname)
            if fpath in seen_paths:
                continue
            if q and q not in fname.lower() and q not in fpath.lower():
                continue
            items.append(
                {
                    "path": fpath,
                    "name": fname,
                    "source": "Lido",
                    "is_favorite": fpath in fav_map,
                    "is_read": True,
                }
            )
            seen_paths.add(fpath)

    if source_filter in {"all", "finder"}:
        found = (
            db.finder.search_instant(query, limit=limit)
            if q
            else [
                dict(r)
                for r in db.finder._conn.execute(
                    "SELECT path, name, folder_path FROM cached_files ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            ]
        )
        for row in found:
            fpath = str(row.get("path") or "")
            if not fpath or fpath in seen_paths:
                continue
            p = Path(fpath)
            items.append(
                {
                    "path": fpath,
                    "name": str(row.get("name") or p.name),
                    "source": "Finder",
                    "is_favorite": fpath in fav_map,
                    "is_read": (str(p.parent), p.name) in read_pairs,
                }
            )
            seen_paths.add(fpath)

    if source_filter in {"all", "telegram"}:
        params: List[Any] = []
        where_sql = ""
        if q:
            where_sql = "WHERE LOWER(i.filename) LIKE ?"
            params.append(f"%{q}%")
        params.append(limit)
        rows = db.finder._conn.execute(
            f"""
            SELECT i.filename, i.status, i.calibre_id, i.processed_at,
                   c.name AS channel_name, c.download_path AS download_path
            FROM imported_files i
            LEFT JOIN channels c ON c.channel_id = i.channel_id
            {where_sql}
            ORDER BY i.processed_at DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        for row in rows:
            fname = str(row["filename"])
            dl_dir = str(row["download_path"] or "")
            fpath = str(Path(dl_dir) / fname) if dl_dir else ""
            key = fpath or fname
            if key in seen_paths:
                continue
            ch_label = row["channel_name"] or "Telegram"
            items.append(
                {
                    "path": fpath,
                    "name": fname,
                    "source": f"Telegram ({ch_label})",
                    "is_favorite": fpath in fav_map if fpath else False,
                    "is_read": (dl_dir, fname) in read_pairs if dl_dir else False,
                }
            )
            seen_paths.add(key)

    if source_filter in {"all", "calibre"}:
        calibre_dir_raw = str(db.finder.get_setting("calibre_library_path", "") or "").strip()
        if calibre_dir_raw:
            from media_management.calibre.picker import list_calibre_books

            for book in list_calibre_books(calibre_dir_raw, query=query, limit=limit):
                fpath = str(book["file_path"])
                if fpath in seen_paths:
                    continue
                p = Path(fpath)
                items.append(
                    {
                        "path": fpath,
                        "name": f"{book['title']} — {book['author']}",
                        "source": "Calibre",
                        "is_favorite": fpath in fav_map,
                        "is_read": (str(p.parent), p.name) in read_pairs,
                    }
                )
                seen_paths.add(fpath)

    return items[:limit]


__all__ = [
    "get_collection_search_query",
    "get_finder_status_for_file",
    "get_telegram_origin_for_file",
    "index_file_in_finder",
    "list_unified_library",
    "register_download_folder_in_finder",
]
