"""Repositório SQLite (com FTS5) para o pool local de Sugestão Telegram."""

from __future__ import annotations

import random
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

from media_management.database import UnifiedDatabase
from media_management.plugins.base import detect_media_type
from media_management.telegram.service.models import GlobalSearchResult

_FTS_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _to_fts_match(raw_query: str) -> str:
    """Converte texto livre em expressão FTS5 segura por prefixo (AND implícito)."""
    tokens = [tok for tok in _FTS_TOKEN_RE.findall(raw_query) if tok]
    return " ".join(f'"{tok}"*' for tok in tokens)


class SuggestionPoolRepository:
    """Encapsula todas as operações SQL sobre ``suggestion_pool`` e ``suggestion_pool_fts``."""

    def __init__(self, db: UnifiedDatabase) -> None:
        self.db = db
        self._fts_available: Optional[bool] = None

    @contextmanager
    def _connect_ro(self) -> Iterator[sqlite3.Connection]:
        db_uri = Path(self.db.db_path).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(db_uri, uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()

    def _has_fts(self, con: sqlite3.Connection) -> bool:
        if self._fts_available is None:
            row = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'suggestion_pool_fts'"
            ).fetchone()
            self._fts_available = row is not None
        return bool(self._fts_available)

    def _build_where(
        self,
        con: sqlite3.Connection,
        category: str = "all",
        keyword: str = "",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        channel_id: Optional[int] = None,
        exclude_dismissed: bool = True,
        wishlisted_only: bool = False,
    ) -> Tuple[str, List[object]]:
        clauses: List[str] = ["p.filename IS NOT NULL", "p.filename != ''"]
        params: List[object] = []
        if exclude_dismissed and not wishlisted_only:
            clauses.append("COALESCE(p.dismissed, 0) = 0")
        if wishlisted_only:
            clauses.append("COALESCE(p.wishlisted, 0) = 1")
        if channel_id is not None and int(channel_id) != 0:
            clauses.append("p.channel_id = ?")
            params.append(int(channel_id))
        if category and category != "all":
            clauses.append("p.category = ?")
            params.append(category)
        kw = (keyword or "").strip()
        if kw:
            fts_expr = _to_fts_match(kw) if self._has_fts(con) else ""
            if fts_expr:
                clauses.append(
                    "p.id IN (SELECT rowid FROM suggestion_pool_fts WHERE suggestion_pool_fts MATCH ?)"
                )
                params.append(fts_expr)
            else:
                clauses.append("LOWER(p.filename) LIKE ?")
                params.append(f"%{kw.lower()}%")
        if start_date is not None:
            clauses.append("p.date_iso != '' AND substr(p.date_iso, 1, 10) >= ?")
            params.append(start_date.isoformat())
        if end_date is not None:
            clauses.append("p.date_iso != '' AND substr(p.date_iso, 1, 10) <= ?")
            params.append(end_date.isoformat())
        return " AND ".join(clauses), params

    @staticmethod
    def _row_to_result(row: sqlite3.Row) -> GlobalSearchResult:
        keys = row.keys()
        return GlobalSearchResult(
            channel_id=int(row["channel_id"]),
            channel_name=str(row["channel_name"] or f"Canal {row['channel_id']}"),
            message_id=int(row["message_id"]),
            date_local=str(row["date_local"] or ""),
            date_iso=str(row["date_iso"] or ""),
            filename=str(row["filename"]),
            ext=str(row["ext"] or ""),
            file_size=int(row["file_size"] or 0),
            caption=str(row["caption"] or "") if "caption" in keys else "",
        )

    def get_stats(self) -> Dict[str, int]:
        """Retorna contagem por categoria (``comic``, ``book``, ``movie``, ``total``)."""
        with self._connect_ro() as con:
            rows = con.execute(
                "SELECT category, COUNT(*) FROM suggestion_pool GROUP BY category"
            ).fetchall()
        counts = {str(r[0]): int(r[1]) for r in rows}
        counts["total"] = sum(counts.values())
        return counts

    def get_latest_date(self) -> Optional[date]:
        """Retorna a data mais recente (``YYYY-MM-DD``) presente no pool local."""
        with self._connect_ro() as con:
            row = con.execute(
                "SELECT MAX(substr(date_iso, 1, 10)) FROM suggestion_pool WHERE date_iso != ''"
            ).fetchone()
        if not row or not row[0]:
            return None
        try:
            return date.fromisoformat(str(row[0])[:10])
        except ValueError:
            return None

    def add_results(
        self,
        results: Sequence[GlobalSearchResult],
        allowed_exts: Optional[Sequence[str]] = None,
    ) -> int:
        """Insere resultados (ignorando duplicatas) e retorna a quantidade filtrada enviada."""
        now_iso = datetime.now(timezone.utc).isoformat()
        allowed = {e.lower() for e in allowed_exts} if allowed_exts else None
        batch = []
        for item in results:
            ext = str(item.ext or Path(item.filename).suffix).lower()
            if allowed is not None and ext not in allowed:
                continue
            cat = detect_media_type(Path(item.filename))
            batch.append(
                (
                    int(item.channel_id),
                    str(item.channel_name),
                    int(item.message_id),
                    str(item.filename),
                    ext,
                    int(item.file_size),
                    str(item.date_local),
                    str(item.date_iso),
                    cat,
                    now_iso,
                    str(getattr(item, "caption", "") or ""),
                )
            )
        if batch:
            with self.db.finder.transaction() as conn:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO suggestion_pool (
                        channel_id, channel_name, message_id, filename, ext,
                        file_size, date_local, date_iso, category, fetched_at, caption
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
        return len(batch)

    def update_caption(self, channel_id: int, message_id: int, caption: str) -> None:
        """Salva/atualiza a legenda de um item do pool em cache local."""
        with self.db.finder.transaction() as conn:
            conn.execute(
                "UPDATE suggestion_pool SET caption = ? WHERE channel_id = ? AND message_id = ?",
                (str(caption or "").strip(), int(channel_id), int(message_id)),
            )

    def list_channels(self) -> List[Tuple[int, str, int]]:
        """Retorna ``[(channel_id, channel_name, count), ...]`` presentes no pool."""
        with self._connect_ro() as con:
            rows = con.execute(
                """
                SELECT channel_id, COALESCE(MAX(channel_name), '') AS name, COUNT(*) AS cnt
                FROM suggestion_pool
                GROUP BY channel_id
                ORDER BY LOWER(COALESCE(MAX(channel_name), ''))
                """
            ).fetchall()
        return [(int(r[0]), str(r[1] or r[0]), int(r[2])) for r in rows]

    def set_dismissed(self, channel_id: int, message_id: int, dismissed: bool = True) -> None:
        with self.db.finder.transaction() as conn:
            conn.execute(
                "UPDATE suggestion_pool SET dismissed = ? WHERE channel_id = ? AND message_id = ?",
                (1 if dismissed else 0, int(channel_id), int(message_id)),
            )

    def set_wishlisted(self, channel_id: int, message_id: int, wishlisted: bool = True) -> None:
        with self.db.finder.transaction() as conn:
            conn.execute(
                "UPDATE suggestion_pool SET wishlisted = ? WHERE channel_id = ? AND message_id = ?",
                (1 if wishlisted else 0, int(channel_id), int(message_id)),
            )

    def search(
        self,
        category: str = "all",
        keyword: str = "",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        limit: int = 200,
        channel_id: Optional[int] = None,
        wishlisted_only: bool = False,
    ) -> Tuple[List[Tuple[GlobalSearchResult, str]], int]:
        """Busca itens localmente (FTS5 quando disponível).

        Retorna ``([(GlobalSearchResult, category), ...], total_matching)``.
        """
        with self._connect_ro() as con:
            where_sql, params = self._build_where(
                con,
                category=category,
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                channel_id=channel_id,
                wishlisted_only=wishlisted_only,
            )
            cnt_row = con.execute(
                f"SELECT COUNT(*) FROM suggestion_pool p WHERE {where_sql}",
                params,
            ).fetchone()
            total = int(cnt_row[0] or 0) if cnt_row else 0
            rows = con.execute(
                f"SELECT p.* FROM suggestion_pool p WHERE {where_sql} "
                "ORDER BY p.date_iso DESC, p.id DESC LIMIT ?",
                params + [max(1, int(limit))],
            ).fetchall()
        return [(self._row_to_result(r), str(r["category"] or "")) for r in rows], total

    def pick_random(
        self,
        category: str = "all",
        keyword: str = "",
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        channel_id: Optional[int] = None,
    ) -> Optional[GlobalSearchResult]:
        """Sorteia um item aleatório respeitando os filtros informados."""
        with self._connect_ro() as con:
            where_sql, params = self._build_where(
                con,
                category=category,
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                channel_id=channel_id,
            )
            cnt = con.execute(
                f"SELECT COUNT(*) FROM suggestion_pool p WHERE {where_sql}",
                params,
            ).fetchone()
            total = int(cnt[0] or 0) if cnt else 0
            if total <= 0:
                return None
            offset = random.randint(0, total - 1)
            row = con.execute(
                f"SELECT p.* FROM suggestion_pool p WHERE {where_sql} LIMIT 1 OFFSET ?",
                params + [offset],
            ).fetchone()
        return self._row_to_result(row) if row is not None else None

    def clear(self, category: str = "all") -> int:
        """Remove todos os itens ou apenas os de uma categoria específica."""
        with self.db.finder.transaction() as conn:
            if category == "all":
                cur = conn.execute("DELETE FROM suggestion_pool")
            else:
                cur = conn.execute("DELETE FROM suggestion_pool WHERE category = ?", (category,))
            return int(cur.rowcount or 0)


__all__ = ["SuggestionPoolRepository"]
