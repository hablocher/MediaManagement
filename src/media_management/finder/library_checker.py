"""Verificação local somente leitura de existência de mídias nas bibliotecas padrão."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Optional

from media_management.calibre.service import normalize_text
from media_management.database import UnifiedDatabase
from media_management.finder.video_classifier import classify_video
from media_management.plugins.base import detect_media_type

_BRACKET_RE = re.compile(r"\[[^\]]*\]|\([^\)]*\)")
_LEADING_READ_RE = re.compile(r"^(?:L_|l_)")

# Cache leve por (caminho_db, mtime) para evitar releituras em sorteios rápidos
_CALIBRE_TITLES_CACHE: dict[str, tuple[float, list[tuple[str, str]]]] = {}
_YAC_FILES_CACHE: dict[str, tuple[float, list[tuple[str, str]]]] = {}


def _clean_stem(filename: str) -> str:
    stem = Path(str(filename)).stem
    stem = _LEADING_READ_RE.sub("", stem)
    stem = _BRACKET_RE.sub(" ", stem)
    stem = stem.replace("_", " ")
    stem = re.sub(r"\s+", " ", stem).strip(" -_.,;:")
    return stem


def _candidate_title_for_book(filename: str) -> str:
    stem = _clean_stem(filename)
    # Remove possível " - Autor" no final (ex.: "O Mundo Sombrio - Robert E. Howard")
    parts = [p.strip() for p in re.split(r"\s+-\s+", stem) if p.strip()]
    return parts[0] if parts else stem


def check_book_in_calibre(filename: str, library_path: str) -> Optional[str]:
    """Verifica se o livro existe em ``metadata.db`` da biblioteca Calibre padrão."""
    if not library_path:
        return None
    meta_db = Path(library_path) / "metadata.db"
    if not meta_db.is_file():
        return None
    title_raw = _candidate_title_for_book(filename)
    title_norm = normalize_text(title_raw)
    if len(title_norm) < 3:
        return None

    try:
        mtime = meta_db.stat().st_mtime
    except OSError:
        return None
    cache_key = str(meta_db.resolve())
    cached = _CALIBRE_TITLES_CACHE.get(cache_key)
    if cached is not None and cached[0] == mtime:
        entries = cached[1]
    else:
        uri = meta_db.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            rows = con.execute("SELECT title FROM books").fetchall()
            entries = [(str(t), normalize_text(str(t))) for (t,) in rows if t]
            _CALIBRE_TITLES_CACHE[cache_key] = (mtime, entries)
        except sqlite3.Error:
            return None
        finally:
            con.close()

    for orig_title, norm_title in entries:
        if norm_title == title_norm or title_norm in norm_title:
            return orig_title
    return None


def _resolve_yac_db(library_path: str) -> Optional[Path]:
    """Localiza ``library.ydb`` tanto na raiz da biblioteca quanto dentro de ``.yacreaderlibrary``."""
    base = Path(library_path)
    candidates = [
        base / ".yacreaderlibrary" / "library.ydb",
        base / "library.ydb",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def check_comic_in_yac(
    filename: str,
    library_path: str,
    db: Optional[UnifiedDatabase] = None,
) -> Optional[str]:
    """Verifica se o quadrinho existe em ``.yacreaderlibrary/library.ydb`` (ou no índice local)."""
    if not library_path:
        return None
    norm_target = normalize_text(_clean_stem(filename))
    if len(norm_target) < 3:
        return None

    ydb = _resolve_yac_db(library_path)
    if ydb is not None:
        try:
            mtime = ydb.stat().st_mtime
        except OSError:
            mtime = -1.0
        cache_key = str(ydb.resolve())
        cached = _YAC_FILES_CACHE.get(cache_key)
        if cached is not None and cached[0] == mtime:
            entries = cached[1]
        else:
            uri = ydb.resolve().as_uri() + "?mode=ro"
            con = sqlite3.connect(uri, uri=True, timeout=5)
            try:
                rows = con.execute("SELECT fileName FROM comic").fetchall()
                entries = [(str(fn), normalize_text(_clean_stem(str(fn)))) for (fn,) in rows if fn]
                _YAC_FILES_CACHE[cache_key] = (mtime, entries)
            except sqlite3.Error:
                entries = []
            finally:
                con.close()
        for orig_fn, norm_fn in entries:
            if norm_fn == norm_target or norm_target in norm_fn:
                return orig_fn

    # Fallback: índice local no UnifiedDatabase (media_items / cached_files)
    if db is not None:
        return _check_in_local_index(db, filename, library_path)
    return None


def _check_in_local_index(
    db: UnifiedDatabase,
    filename: str,
    root_path: str,
) -> Optional[str]:
    norm_root = str(root_path).replace("\\", "/").rstrip("/").lower()
    stem_q = _clean_stem(filename).lower()
    if len(stem_q) < 3:
        return None
    try:
        rows = db.finder._conn.execute(
            "SELECT path, name FROM media_items WHERE lower(name) LIKE ? LIMIT 25",
            (f"%{stem_q}%",),
        ).fetchall()
        for row in rows:
            p_norm = str(row["path"]).replace("\\", "/").lower()
            if not norm_root or p_norm.startswith(norm_root):
                return str(row["name"])
    except sqlite3.Error:
        pass
    try:
        rows = db.finder._conn.execute(
            "SELECT cf.file_path, cf.name FROM cached_files cf WHERE lower(cf.name) LIKE ? LIMIT 25",
            (f"%{stem_q}%",),
        ).fetchall()
        for row in rows:
            p_norm = str(row["file_path"]).replace("\\", "/").lower()
            if not norm_root or p_norm.startswith(norm_root):
                return str(row["name"])
    except sqlite3.Error:
        pass
    return None


def check_movie_in_library(
    filename: str,
    library_path: str,
    db: Optional[UnifiedDatabase] = None,
) -> Optional[str]:
    """Verifica se o filme existe no índice local sob a pasta de filmes padrão."""
    if not library_path or db is None:
        return None
    return _check_in_local_index(db, filename, library_path)


def _configured_libraries(
    db: UnifiedDatabase, list_key: str, default_key: str
) -> list[tuple[str, str]]:
    """Retorna todas as bibliotecas ``(nome, caminho)`` configuradas (incluindo a padrão)."""
    seen: set[str] = set()
    result: list[tuple[str, str]] = []

    raw_list = db.finder.get_setting(list_key, [])
    if isinstance(raw_list, list):
        for item in raw_list:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path_str = str(item["path"]).strip()
            norm = path_str.replace("\\", "/").rstrip("/").lower()
            if path_str and norm not in seen:
                seen.add(norm)
                name = str(item.get("name") or Path(path_str).name)
                result.append((name, path_str))

    default_path = str(db.finder.get_setting(default_key, "") or "").strip()
    if default_path:
        norm_def = default_path.replace("\\", "/").rstrip("/").lower()
        if norm_def not in seen:
            result.append((Path(default_path).name or default_path, default_path))

    return result


def check_item_owned(
    db: UnifiedDatabase,
    filename: str,
    category: Optional[str] = None,
    caption: str = "",
    channel_name: str = "",
) -> Optional[str]:
    """Retorna mensagem amigável se o item já existir em qualquer biblioteca configurada."""
    cat = category or detect_media_type(Path(filename))
    if cat == "book":
        for name, lib_path in _configured_libraries(db, "calibre_libraries", "calibre_library_path"):
            match = check_book_in_calibre(filename, lib_path)
            if match:
                return f"✅ Já existe na biblioteca Calibre '{name}': {match}"
        return None
    if cat == "comic":
        for name, lib_path in _configured_libraries(db, "yac_libraries", "yac_library_path"):
            match = check_comic_in_yac(filename, lib_path, db=db)
            if match:
                return f"✅ Já existe na biblioteca YAC '{name}': {match}"
        return None
    if cat == "movie":
        vinfo = classify_video(filename, caption=caption, channel_name=channel_name)
        if vinfo.kind == "cartoon":
            search_order = (
                ("cartoon_libraries", "cartoon_library_path", "Desenhos"),
                ("series_libraries", "series_library_path", "Séries"),
                ("movie_libraries", "movie_library_path", "Filmes"),
            )
        elif vinfo.kind == "series":
            search_order = (
                ("series_libraries", "series_library_path", "Séries"),
                ("cartoon_libraries", "cartoon_library_path", "Desenhos"),
                ("movie_libraries", "movie_library_path", "Filmes"),
            )
        else:
            search_order = (
                ("movie_libraries", "movie_library_path", "Filmes"),
                ("series_libraries", "series_library_path", "Séries"),
                ("cartoon_libraries", "cartoon_library_path", "Desenhos"),
            )
        for list_key, def_key, label in search_order:
            for name, lib_path in _configured_libraries(db, list_key, def_key):
                match = check_movie_in_library(filename, lib_path, db=db)
                if match:
                    return f"✅ Já existe na biblioteca de {label} '{name}': {match}"
        return None
    return None


__all__ = [
    "check_book_in_calibre",
    "check_comic_in_yac",
    "check_item_owned",
    "check_movie_in_library",
]
