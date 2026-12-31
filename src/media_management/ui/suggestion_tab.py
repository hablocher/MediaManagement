"""Página dedicada de Sugestão Telegram (usa busca global oficial + pool SQLite anti-ban)."""

from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.plugins.base import detect_media_type
from media_management.telegram.config import AppConfig
from media_management.telegram.file_utils import format_bytes
from media_management.telegram.service.models import GlobalSearchResult
from media_management.ui.telegram_tabs.workers import GlobalSearchWorker

_CATEGORY_EXTS = {
    "comic": (".cbr", ".cbz", ".cb7", ".cbt"),
    "book": (".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"),
    "movie": (".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"),
}
_ALL_EXTS = _CATEGORY_EXTS["comic"] + _CATEGORY_EXTS["book"] + _CATEGORY_EXTS["movie"]

_POOL_SCHEMA = """
CREATE TABLE IF NOT EXISTS suggestion_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_id INTEGER NOT NULL,
    channel_name TEXT,
    message_id INTEGER NOT NULL,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    date_local TEXT,
    date_iso TEXT,
    category TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    UNIQUE(channel_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_suggestion_pool_cat ON suggestion_pool(category);
"""


class SuggestionTab(QWidget):
    """Descobre mídias aleatórias via ``messages.searchGlobal`` persistidas em ``suggestion_pool``.

    Fluxo seguro anti-ban:
    - ``Atualizar Pool (Telegram)`` executa ``GlobalSearchWorker`` (mesmo mecanismo oficial
      de ``Buscar em Canais``, conexão única e tratamento conservador de FloodWait).
    - Todos os resultados ficam salvos em ``suggestion_pool`` no ``media_management.db``.
    - ``Sortear Outro`` consulta apenas o SQLite local — zero chamadas extras à API.
    """

    download_requested = pyqtSignal(object)  # GlobalSearchResult

    def __init__(
        self,
        db: UnifiedDatabase,
        get_telegram_config,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self._get_telegram_config = get_telegram_config
        self._current: Optional[GlobalSearchResult] = None
        self._worker: Optional[GlobalSearchWorker] = None
        self._pending_queries: List[str] = []
        self._batch_added: int = 0
        self._ensure_schema()
        self._build_ui()
        self._update_pool_stats()

    def _ensure_schema(self) -> None:
        with self.db.finder.transaction() as conn:
            conn.executescript(_POOL_SCHEMA)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel("Sugestão Telegram")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Usa a busca global oficial (messages.searchGlobal) com pool local em SQLite "
            "para sortear sem penalizar a API do Telegram."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Filtros
        filters = QHBoxLayout()
        filters.addWidget(QLabel("Categoria:"))
        self.cat_combo = QComboBox()
        self.cat_combo.addItem("Todos", "all")
        self.cat_combo.addItem("Quadrinhos", "comic")
        self.cat_combo.addItem("Livros", "book")
        self.cat_combo.addItem("Filmes", "movie")
        filters.addWidget(self.cat_combo)

        filters.addWidget(QLabel("Palavra-chave (opcional):"))
        self.kw_edit = QLineEdit()
        self.kw_edit.setPlaceholderText("ex.: batman, duna, 2024 (ou vazio p/ buscar por extensão)")
        filters.addWidget(self.kw_edit, stretch=1)
        layout.addLayout(filters)

        # Estatísticas do pool local
        self.pool_stats_lbl = QLabel("")
        self.pool_stats_lbl.setObjectName("originBadge")
        layout.addWidget(self.pool_stats_lbl)

        # Ações de busca e sorteio
        btns = QHBoxLayout()
        self.btn_fetch = QPushButton("Atualizar Pool (Busca Global Telegram)")
        self.btn_fetch.setObjectName("primaryButton")
        self.btn_fetch.clicked.connect(self._fetch_from_telegram)
        self.btn_pick = QPushButton("Sortear do Pool / Outro")
        self.btn_pick.clicked.connect(self.pick_random)
        self.btn_download = QPushButton("Baixar este arquivo")
        self.btn_download.setObjectName("successButton")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._on_download)
        btns.addWidget(self.btn_fetch)
        btns.addWidget(self.btn_pick)
        btns.addWidget(self.btn_download)
        btns.addStretch()
        layout.addLayout(btns)

        # Card do item sorteado
        card = QFrame()
        card.setObjectName("statCard")
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(8)
        self.filename_lbl = QLabel(
            "Clique em 'Atualizar Pool' para buscar no Telegram ou 'Sortear do Pool' se já houver itens."
        )
        self.filename_lbl.setWordWrap(True)
        self.filename_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        self.meta_lbl = QLabel("")
        self.meta_lbl.setObjectName("pageSubtitle")
        self.meta_lbl.setWordWrap(True)
        card_layout.addWidget(self.filename_lbl)
        card_layout.addWidget(self.meta_lbl)
        layout.addWidget(card)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("pageSubtitle")
        layout.addWidget(self.status_lbl)
        layout.addStretch()

    def _selected_extensions(self) -> List[str]:
        cat = str(self.cat_combo.currentData() or "all")
        return list(_CATEGORY_EXTS[cat] if cat in _CATEGORY_EXTS else _ALL_EXTS)

    def _update_pool_stats(self) -> None:
        db_uri = Path(self.db.db_path).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(db_uri, uri=True, timeout=10)
        try:
            rows = con.execute(
                "SELECT category, COUNT(*) FROM suggestion_pool GROUP BY category"
            ).fetchall()
            counts = {str(r[0]): int(r[1]) for r in rows}
            total = sum(counts.values())
            self.pool_stats_lbl.setText(
                f"Pool local salvo: {total} item(ns) — "
                f"Quadrinhos: {counts.get('comic', 0)} | "
                f"Livros: {counts.get('book', 0)} | "
                f"Filmes: {counts.get('movie', 0)}"
            )
        finally:
            con.close()

    def _build_queries(self) -> List[str]:
        kw = self.kw_edit.text().strip()
        if kw:
            return [kw]
        # Quando vazio, busca pelas extensões da categoria via searchGlobal
        # (search_files_across_channels exige query não-vazia).
        cat = str(self.cat_combo.currentData() or "all")
        if cat == "comic":
            return ["cbr", "cbz"]
        if cat == "book":
            return ["epub", "mobi", "pdf"]
        if cat == "movie":
            return ["mkv", "mp4"]
        return ["cbr", "cbz", "epub", "mobi", "pdf", "mkv", "mp4"]

    def _fetch_from_telegram(self) -> None:
        if self._worker is not None:
            return
        cfg: AppConfig = self._get_telegram_config()
        if not cfg.api_id or not cfg.api_hash:
            QMessageBox.warning(
                self,
                "Telegram",
                "Configure api_id e api_hash (ou TELEGRAM_API_ID / TELEGRAM_API_HASH) antes de buscar.",
            )
            return
        self._pending_queries = self._build_queries()
        self._batch_added = 0
        self.btn_fetch.setEnabled(False)
        self._run_next_query()

    def _run_next_query(self) -> None:
        if not self._pending_queries:
            self.btn_fetch.setEnabled(True)
            self._update_pool_stats()
            self.status_lbl.setText(
                f"Concluído! {self._batch_added} novo(s) item(ns) processado(s) no pool."
            )
            if self._batch_added > 0:
                self.pick_random()
            return
        cfg: AppConfig = self._get_telegram_config()
        query = self._pending_queries.pop(0)
        remaining = len(self._pending_queries)
        self.status_lbl.setText(
            f"Buscando '{query}' via API oficial (messages.searchGlobal)... "
            f"({remaining} termo(s) restante(s))"
        )
        worker = GlobalSearchWorker(
            config=cfg,
            query=query,
            limit_per_channel=50,
            parent=self,
        )
        worker.log_emitted.connect(self.status_lbl.setText)
        worker.finished_results.connect(self._on_search_results)
        worker.error_occurred.connect(self._on_search_error)
        worker.finished.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()

    def _on_search_results(self, results: List[GlobalSearchResult]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        allowed_exts = {e.lower() for e in self._selected_extensions()}
        batch = []
        for item in results:
            ext = str(item.ext or Path(item.filename).suffix).lower()
            if allowed_exts and ext not in allowed_exts:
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
                )
            )
        if batch:
            with self.db.finder.transaction() as conn:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO suggestion_pool (
                        channel_id, channel_name, message_id, filename, ext,
                        file_size, date_local, date_iso, category, fetched_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    batch,
                )
        self._batch_added += len(batch)
        self._update_pool_stats()

    def _on_search_error(self, err: str) -> None:
        self._pending_queries.clear()
        self.status_lbl.setText(f"Erro na busca: {err}")
        QMessageBox.warning(self, "Sugestão Telegram", err)

    def _on_worker_finished(self) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        if self._pending_queries:
            from PyQt6.QtCore import QTimer

            # Intervalo conservador anti-ban entre termos de busca global
            QTimer.singleShot(1500, self._run_next_query)
        else:
            self.btn_fetch.setEnabled(True)
            self._update_pool_stats()
            if self._batch_added > 0:
                self.status_lbl.setText(
                    f"Pool atualizado com {self._batch_added} item(ns) da busca global."
                )
                self.pick_random()
            elif not self.status_lbl.text().startswith("Erro"):
                self.status_lbl.setText("Nenhum novo item encontrado para os filtros.")

    def pick_random(self) -> Optional[GlobalSearchResult]:
        cat = str(self.cat_combo.currentData() or "all")
        kw = self.kw_edit.text().strip().lower()

        clauses: List[str] = ["filename IS NOT NULL", "filename != ''"]
        params: List[object] = []
        if cat != "all":
            clauses.append("category = ?")
            params.append(cat)
        if kw:
            clauses.append("LOWER(filename) LIKE ?")
            params.append(f"%{kw}%")

        where_sql = " AND ".join(clauses)
        db_uri = Path(self.db.db_path).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(db_uri, uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            cnt = con.execute(
                f"SELECT COUNT(*) FROM suggestion_pool WHERE {where_sql}",
                params,
            ).fetchone()
            total = int(cnt[0] or 0) if cnt else 0
            row = None
            if total > 0:
                offset = random.randint(0, total - 1)
                row = con.execute(
                    f"SELECT * FROM suggestion_pool WHERE {where_sql} LIMIT 1 OFFSET ?",
                    params + [offset],
                ).fetchone()
        finally:
            con.close()

        if row is None:
            self._current = None
            self.btn_download.setEnabled(False)
            self.filename_lbl.setText("Nenhum item no pool para este filtro.")
            self.meta_lbl.setText("Clique em 'Atualizar Pool (Busca Global Telegram)' para popular.")
            return None

        result = GlobalSearchResult(
            channel_id=int(row["channel_id"]),
            channel_name=str(row["channel_name"] or f"Canal {row['channel_id']}"),
            message_id=int(row["message_id"]),
            date_local=str(row["date_local"] or ""),
            date_iso=str(row["date_iso"] or ""),
            filename=str(row["filename"]),
            ext=str(row["ext"] or ""),
            file_size=int(row["file_size"] or 0),
        )
        self._current = result
        self.filename_lbl.setText(result.filename)
        self.meta_lbl.setText(
            f"Canal: {result.channel_name}  |  Data: {result.date_local or '-'}  |  "
            f"Tamanho: {format_bytes(result.file_size)}  |  Formato: {result.ext or '-'}"
        )
        self.btn_download.setEnabled(result.channel_id != 0)
        return result

    def _on_download(self) -> None:
        if self._current is None:
            return
        reply = QMessageBox.question(
            self,
            "Baixar sugestão",
            f"Deseja baixar '{self._current.filename}' do canal '{self._current.channel_name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.download_requested.emit(self._current)


__all__ = ["SuggestionTab"]
