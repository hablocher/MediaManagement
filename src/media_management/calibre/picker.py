"""Leitura somente-leitura do metadata.db do Calibre (listagem e sorteio)."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


def _connect_metadata_readonly(library_path: str | Path) -> Optional[sqlite3.Connection]:
    meta_db = Path(library_path) / "metadata.db"
    if not meta_db.exists():
        return None
    uri = meta_db.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def list_calibre_books(
    library_path: str | Path,
    query: str = "",
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Lista livros da biblioteca Calibre em modo somente leitura."""
    lib_dir = Path(library_path)
    conn = _connect_metadata_readonly(lib_dir)
    if conn is None:
        return []
    try:
        q = query.strip().lower()
        params: List[Any] = []
        where_sql = ""
        if q:
            where_sql = "WHERE LOWER(b.title) LIKE ? OR LOWER(b.author_sort) LIKE ?"
            params.extend([f"%{q}%", f"%{q}%"])
        params.append(limit)
        rows = conn.execute(
            f"""
            SELECT b.id, b.title, b.author_sort, b.path, b.series_index,
                   (SELECT d.name || '.' || LOWER(d.format)
                    FROM data d WHERE d.book = b.id LIMIT 1) AS file_name
            FROM books b
            {where_sql}
            ORDER BY b.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        results: List[Dict[str, Any]] = []
        for row in rows:
            fname = str(row["file_name"] or "")
            book_dir = lib_dir / str(row["path"])
            fpath = str(book_dir / fname) if fname else str(book_dir)
            cover = book_dir / "cover.jpg"
            results.append(
                {
                    "id": int(row["id"]),
                    "title": str(row["title"]),
                    "author": str(row["author_sort"] or ""),
                    "file_path": fpath,
                    "cover_path": str(cover) if cover.exists() else None,
                    "book_dir": str(book_dir),
                }
            )
        return results
    finally:
        conn.close()


def pick_random_calibre_book(
    library_path: str | Path,
    keywords: Optional[List[str]] = None,
    preferred_formats: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Seleciona um livro aleatório da biblioteca Calibre sem modificar o banco."""
    lib_dir = Path(library_path)
    conn = _connect_metadata_readonly(lib_dir)
    if conn is None:
        return None
    try:
        clauses: List[str] = []
        params: List[Any] = []
        for kw in keywords or []:
            term = kw.strip().lower()
            if term:
                clauses.append("(LOWER(b.title) LIKE ? OR LOWER(b.author_sort) LIKE ?)")
                params.extend([f"%{term}%", f"%{term}%"])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        row = conn.execute(
            f"""
            SELECT b.id, b.title, b.author_sort, b.path, b.series_index,
                   s.name AS series_name
            FROM books b
            LEFT JOIN books_series_link bsl ON bsl.book = b.id
            LEFT JOIN series s ON s.id = bsl.series
            {where_sql}
            ORDER BY RANDOM()
            LIMIT 1
            """,
            params,
        ).fetchone()
        if row is None:
            return None

        book_dir = lib_dir / str(row["path"])
        data_rows = conn.execute(
            "SELECT format, name FROM data WHERE book = ?",
            (row["id"],),
        ).fetchall()

        pref = [f.upper().lstrip(".") for f in (preferred_formats or ["EPUB", "MOBI", "AZW3", "PDF"])]
        chosen_file: Optional[Path] = None
        chosen_fmt = ""
        by_fmt = {str(d["format"]).upper(): str(d["name"]) for d in data_rows}
        for fmt in pref:
            if fmt in by_fmt:
                candidate = book_dir / f"{by_fmt[fmt]}.{fmt.lower()}"
                if candidate.exists():
                    chosen_file = candidate
                    chosen_fmt = fmt
                    break
        if chosen_file is None and data_rows:
            first = data_rows[0]
            fmt = str(first["format"]).upper()
            chosen_file = book_dir / f"{first['name']}.{fmt.lower()}"
            chosen_fmt = fmt

        cover = book_dir / "cover.jpg"
        return {
            "id": int(row["id"]),
            "title": str(row["title"]),
            "author": str(row["author_sort"] or ""),
            "series": str(row["series_name"] or ""),
            "series_index": row["series_index"],
            "format": chosen_fmt,
            "file_path": str(chosen_file) if chosen_file else str(book_dir),
            "cover_path": str(cover) if cover.exists() else None,
            "book_dir": str(book_dir),
        }
    finally:
        conn.close()


def pick_random_calibre_book_from_libraries(
    libraries: List[Dict[str, str] | str | Path],
    keywords: Optional[List[str]] = None,
    preferred_formats: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Sorteia uniformemente um livro considerando todas as bibliotecas Calibre informadas."""
    clauses: List[str] = []
    params: List[Any] = []
    for kw in keywords or []:
        term = kw.strip().lower()
        if term:
            clauses.append("(LOWER(b.title) LIKE ? OR LOWER(b.author_sort) LIKE ?)")
            params.extend([f"%{term}%", f"%{term}%"])
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    weighted: List[tuple[str, str, int]] = []
    seen: set[str] = set()
    for entry in libraries:
        if isinstance(entry, dict):
            path_str = str(entry.get("path") or "").strip()
            name = str(entry.get("name") or Path(path_str).name)
        else:
            path_str = str(entry).strip()
            name = Path(path_str).name
        if not path_str:
            continue
        norm = path_str.replace("\\", "/").rstrip("/").lower()
        if norm in seen:
            continue
        seen.add(norm)
        conn = _connect_metadata_readonly(path_str)
        if conn is None:
            continue
        try:
            row = conn.execute(f"SELECT COUNT(*) FROM books b {where_sql}", params).fetchone()
            cnt = int(row[0] or 0) if row else 0
            if cnt > 0:
                weighted.append((name, path_str, cnt))
        finally:
            conn.close()

    if not weighted:
        return None
    total = sum(c for _, _, c in weighted)
    pick = random.randint(1, total)
    acc = 0
    chosen_name, chosen_path = weighted[-1][0], weighted[-1][1]
    for name, path_str, cnt in weighted:
        acc += cnt
        if pick <= acc:
            chosen_name, chosen_path = name, path_str
            break

    book = pick_random_calibre_book(
        chosen_path, keywords=keywords, preferred_formats=preferred_formats
    )
    if book is not None:
        book["library_name"] = chosen_name
        book["library_path"] = chosen_path
    return book


__all__ = [
    "list_calibre_books",
    "pick_random_calibre_book",
    "pick_random_calibre_book_from_libraries",
]
