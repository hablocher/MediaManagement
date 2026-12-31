"""Métricas consolidadas da coleção e detecção rápida de duplicatas cross-library."""

from __future__ import annotations

import sqlite3
from typing import Dict, List

from media_management.database import UnifiedDatabase


def get_collection_summary(db: UnifiedDatabase) -> Dict[str, int]:
    """Coleta contagens unificadas para o Dashboard (somente SQLite local)."""
    conn = db.finder._conn
    summary: Dict[str, int] = {
        "pool_total": 0,
        "pool_comic": 0,
        "pool_book": 0,
        "pool_movie": 0,
        "wishlist": 0,
        "dismissed": 0,
        "pending_review": 0,
        "media_items": 0,
        "watched_series": 0,
    }
    try:
        for cat, cnt in conn.execute(
            "SELECT category, COUNT(*) FROM suggestion_pool GROUP BY category"
        ).fetchall():
            summary["pool_total"] += int(cnt)
            if cat in ("comic", "book", "movie"):
                summary[f"pool_{cat}"] = int(cnt)
        row_wl = conn.execute(
            "SELECT COUNT(*) FROM suggestion_pool WHERE COALESCE(wishlisted, 0) = 1"
        ).fetchone()
        summary["wishlist"] = int(row_wl[0] or 0) if row_wl else 0
        row_dis = conn.execute(
            "SELECT COUNT(*) FROM suggestion_pool WHERE COALESCE(dismissed, 0) = 1"
        ).fetchone()
        summary["dismissed"] = int(row_dis[0] or 0) if row_dis else 0
    except sqlite3.Error:
        pass

    try:
        row_pr = conn.execute(
            "SELECT COUNT(*) FROM plugin_actions_log WHERE status = 'pending_review'"
        ).fetchone()
        summary["pending_review"] = int(row_pr[0] or 0) if row_pr else 0
    except sqlite3.Error:
        pass

    try:
        row_mi = conn.execute("SELECT COUNT(*) FROM media_items").fetchone()
        summary["media_items"] = int(row_mi[0] or 0) if row_mi else 0
    except sqlite3.Error:
        pass

    try:
        row_ws = conn.execute(
            "SELECT COUNT(DISTINCT lower(series_name)) FROM watched_episodes"
        ).fetchone()
        summary["watched_series"] = int(row_ws[0] or 0) if row_ws else 0
    except sqlite3.Error:
        pass

    return summary


def find_cross_library_duplicates(db: UnifiedDatabase, limit: int = 100) -> List[Dict[str, object]]:
    """Lista arquivos com o mesmo nome normalizado em caminhos distintos no índice local."""
    conn = db.finder._conn
    try:
        rows = conn.execute(
            """
            SELECT lower(name) AS key_name, COUNT(*) AS cnt, GROUP_CONCAT(path, ' | ') AS paths
            FROM media_items
            GROUP BY lower(name)
            HAVING COUNT(*) > 1
            ORDER BY cnt DESC, key_name ASC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()
        return [
            {"name": str(r[0]), "count": int(r[1]), "paths": str(r[2] or "")}
            for r in rows
        ]
    except sqlite3.Error:
        return []


__all__ = ["find_cross_library_duplicates", "get_collection_summary"]
