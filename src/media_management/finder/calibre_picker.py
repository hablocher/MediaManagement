"""Sorteio aleatório de livros diretamente do metadata.db do Calibre (somente leitura)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


def pick_random_calibre_book(
    library_path: str | Path,
    keywords: Optional[List[str]] = None,
    preferred_formats: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Seleciona um livro aleatório da biblioteca Calibre sem modificar o banco.

    Usa ``metadata.db`` em modo somente leitura (``?mode=ro``).
    """
    lib_dir = Path(library_path)
    meta_db = lib_dir / "metadata.db"
    if not meta_db.exists():
        return None

    uri = meta_db.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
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


__all__ = ["pick_random_calibre_book"]
