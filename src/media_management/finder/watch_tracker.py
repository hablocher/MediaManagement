"""Rastreador de episódios assistidos (Séries e Desenhos Animados) no UnifiedDatabase."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from media_management.database import UnifiedDatabase


class WatchTracker:
    """Registra episódios assistidos e sugere o próximo episódio da série/desenho."""

    def __init__(self, db: UnifiedDatabase) -> None:
        self.db = db

    def mark_watched(
        self,
        series_name: str,
        season: int,
        episode: int,
        file_path: str = "",
    ) -> None:
        clean = str(series_name or "").strip()
        if not clean:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO watched_episodes
                    (series_name, season, episode, file_path, watched_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean, int(season), int(episode), str(file_path or ""), now_iso),
            )

    def get_next_episode(self, series_name: str) -> Optional[Tuple[int, int]]:
        """Retorna ``(season, episode + 1)`` baseado no último episódio assistido."""
        row = self.db.finder._conn.execute(
            """
            SELECT season, episode FROM watched_episodes
            WHERE lower(series_name) = lower(?)
            ORDER BY season DESC, episode DESC
            LIMIT 1
            """,
            (str(series_name or "").strip(),),
        ).fetchone()
        if row is None:
            return None
        return (int(row[0]), int(row[1]) + 1)

    def list_progress(self, limit: int = 50) -> List[Dict[str, object]]:
        """Lista progresso resumido por série/desenho."""
        rows = self.db.finder._conn.execute(
            """
            SELECT series_name, MAX(season) AS last_season, MAX(episode) AS last_ep,
                   COUNT(*) AS watched_count, MAX(watched_at) AS updated_at
            FROM watched_episodes
            GROUP BY lower(series_name)
            ORDER BY updated_at DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        return [
            {
                "series_name": str(r[0]),
                "last_season": int(r[1]),
                "last_episode": int(r[2]),
                "watched_count": int(r[3]),
                "updated_at": str(r[4] or ""),
            }
            for r in rows
        ]


__all__ = ["WatchTracker"]
