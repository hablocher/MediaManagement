"""Página dedicada de Sugestão Telegram (usa busca global oficial + pool SQLite anti-ban)."""

from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt6.QtCore import QDate, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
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
        self._cancelled: bool = False
        self._next_query_timer: Optional[QTimer] = None
        self._pool_results: List[GlobalSearchResult] = []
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

        filters.addWidget(QLabel("Quantidade:"))
        self.limit_combo = QComboBox()
        for label, value in (
            ("50", 50),
            ("100", 100),
            ("250", 250),
            ("500", 500),
            ("1000", 1000),
            ("Tudo", 0),
        ):
            self.limit_combo.addItem(label, value)
        self.limit_combo.setToolTip(
            "Quantidade máxima de resultados por termo na busca global. "
            "'Tudo' pagina todos os resultados (respeitando FloodWait automaticamente)."
        )
        saved_limit = self.db.finder.get_setting("suggestion_search_limit", 50)
        try:
            saved_limit_int = int(saved_limit)
        except (TypeError, ValueError):
            saved_limit_int = 50
        saved_idx = self.limit_combo.findData(saved_limit_int)
        if saved_idx >= 0:
            self.limit_combo.setCurrentIndex(saved_idx)
        self.limit_combo.currentIndexChanged.connect(self._on_limit_changed)
        filters.addWidget(self.limit_combo)

        filters.addWidget(QLabel("Palavra-chave (opcional):"))
        self.kw_edit = QLineEdit()
        self.kw_edit.setPlaceholderText("ex.: batman, duna, 2024 (ou vazio p/ buscar por extensão)")
        self.kw_edit.returnPressed.connect(self.search_pool)
        filters.addWidget(self.kw_edit, stretch=1)
        layout.addLayout(filters)

        # Faixa de datas (opcional)
        date_row = QHBoxLayout()
        saved_date_on = bool(self.db.finder.get_setting("suggestion_date_filter_enabled", False))
        self.date_filter_chk = QCheckBox("Filtrar por data")
        self.date_filter_chk.setChecked(saved_date_on)
        self.date_filter_chk.toggled.connect(self._on_date_filter_changed)
        date_row.addWidget(self.date_filter_chk)

        today = QDate.currentDate()
        saved_start = str(self.db.finder.get_setting("suggestion_start_date", "") or "")
        saved_end = str(self.db.finder.get_setting("suggestion_end_date", "") or "")
        q_start = QDate.fromString(saved_start, "yyyy-MM-dd") if saved_start else QDate()
        q_end = QDate.fromString(saved_end, "yyyy-MM-dd") if saved_end else QDate()

        date_row.addWidget(QLabel("De:"))
        self.start_date_edit = QDateEdit(q_start if q_start.isValid() else today.addDays(-30))
        self.start_date_edit.setDisplayFormat("dd/MM/yyyy")
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setMinimumWidth(118)
        self.start_date_edit.setEnabled(saved_date_on)
        self.start_date_edit.dateChanged.connect(self._on_date_filter_changed)
        date_row.addWidget(self.start_date_edit)

        date_row.addWidget(QLabel("Até:"))
        self.end_date_edit = QDateEdit(q_end if q_end.isValid() else today)
        self.end_date_edit.setDisplayFormat("dd/MM/yyyy")
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setMinimumWidth(118)
        self.end_date_edit.setEnabled(saved_date_on)
        self.end_date_edit.dateChanged.connect(self._on_date_filter_changed)
        date_row.addWidget(self.end_date_edit)
        date_row.addStretch()
        layout.addLayout(date_row)

        # Estatísticas do pool local
        self.pool_stats_lbl = QLabel("")
        self.pool_stats_lbl.setObjectName("originBadge")
        layout.addWidget(self.pool_stats_lbl)

        # Ações de busca e sorteio
        btns = QHBoxLayout()
        self.btn_fetch = QPushButton("Atualizar Pool (Busca Global Telegram)")
        self.btn_fetch.setObjectName("primaryButton")
        self.btn_fetch.clicked.connect(self._fetch_from_telegram)
        self.btn_stop = QPushButton("Parar")
        self.btn_stop.setObjectName("dangerButton")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_search)
        self.btn_pick = QPushButton("Sortear do Pool / Outro")
        self.btn_pick.clicked.connect(self.pick_random)
        self.btn_search_pool = QPushButton("Buscar no Pool")
        self.btn_search_pool.clicked.connect(self.search_pool)
        self.btn_download = QPushButton("Baixar este arquivo")
        self.btn_download.setObjectName("successButton")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._on_download)
        self.btn_clear_pool = QPushButton("Limpar Pool")
        self.btn_clear_pool.clicked.connect(self._clear_pool)
        btns.addWidget(self.btn_fetch)
        btns.addWidget(self.btn_stop)
        btns.addWidget(self.btn_pick)
        btns.addWidget(self.btn_search_pool)
        btns.addWidget(self.btn_download)
        btns.addWidget(self.btn_clear_pool)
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

        # Resultados da busca local no pool
        self.pool_table = QTableWidget(0, 5)
        self.pool_table.setHorizontalHeaderLabels(["Arquivo", "Canal", "Categoria", "Data", "Tamanho"])
        self.pool_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pool_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.pool_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pool_table.verticalHeader().setVisible(False)
        header = self.pool_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.pool_table.itemSelectionChanged.connect(self._on_pool_row_selected)
        self.pool_table.cellDoubleClicked.connect(lambda _r, _c: self._on_download())
        layout.addWidget(self.pool_table, stretch=1)

    def _selected_extensions(self) -> List[str]:
        cat = str(self.cat_combo.currentData() or "all")
        return list(_CATEGORY_EXTS[cat] if cat in _CATEGORY_EXTS else _ALL_EXTS)

    def _selected_limit(self) -> int:
        data = self.limit_combo.currentData()
        try:
            return int(data) if data is not None else 50
        except (TypeError, ValueError):
            return 50

    def _on_limit_changed(self) -> None:
        self.db.finder.set_setting("suggestion_search_limit", self._selected_limit())

    def _on_date_filter_changed(self) -> None:
        enabled = self.date_filter_chk.isChecked()
        self.start_date_edit.setEnabled(enabled)
        self.end_date_edit.setEnabled(enabled)
        self.db.finder.set_setting("suggestion_date_filter_enabled", enabled)
        self.db.finder.set_setting(
            "suggestion_start_date", self.start_date_edit.date().toString("yyyy-MM-dd")
        )
        self.db.finder.set_setting(
            "suggestion_end_date", self.end_date_edit.date().toString("yyyy-MM-dd")
        )

    def _selected_date_range(self) -> Tuple[Optional[date], Optional[date]]:
        if not self.date_filter_chk.isChecked():
            return None, None
        qs = self.start_date_edit.date()
        qe = self.end_date_edit.date()
        return date(qs.year(), qs.month(), qs.day()), date(qe.year(), qe.month(), qe.day())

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
        start_dt, end_dt = self._selected_date_range()
        if start_dt and end_dt and start_dt > end_dt:
            QMessageBox.warning(
                self,
                "Sugestão Telegram",
                "A data inicial ('De') não pode ser maior que a data final ('Até').",
            )
            return
        self._cancelled = False
        self._pending_queries = self._build_queries()
        self._batch_added = 0
        self.btn_fetch.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self._run_next_query()

    def _stop_search(self) -> None:
        self._cancelled = True
        self._pending_queries.clear()
        if self._next_query_timer is not None:
            self._next_query_timer.stop()
            self._next_query_timer.deleteLater()
            self._next_query_timer = None
        self.btn_stop.setEnabled(False)
        if self._worker is not None:
            self.status_lbl.setText("Interrompendo busca...")
            self._worker.request_cancel()
        else:
            self.btn_fetch.setEnabled(True)
            self._update_pool_stats()
            self.status_lbl.setText(
                f"Busca interrompida pelo usuário. {self._batch_added} item(ns) salvo(s) no pool."
            )

    def _run_next_query(self) -> None:
        if self._cancelled or not self._pending_queries:
            self.btn_fetch.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self._update_pool_stats()
            if self._cancelled:
                self.status_lbl.setText(
                    f"Busca interrompida pelo usuário. {self._batch_added} item(ns) salvo(s) no pool."
                )
                return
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
        start_dt, end_dt = self._selected_date_range()
        worker = GlobalSearchWorker(
            config=cfg,
            query=query,
            limit_per_channel=self._selected_limit(),
            start_date=start_dt,
            end_date=end_dt,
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
        if self._cancelled:
            self.btn_fetch.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self._update_pool_stats()
            self.status_lbl.setText(
                f"Busca interrompida pelo usuário. {self._batch_added} item(ns) salvo(s) no pool."
            )
            return
        if self._pending_queries:
            # Intervalo conservador anti-ban entre termos de busca global
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_next_query_timer)
            self._next_query_timer = timer
            timer.start(1500)
        else:
            self.btn_fetch.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self._update_pool_stats()
            if self._batch_added > 0:
                self.status_lbl.setText(
                    f"Pool atualizado com {self._batch_added} item(ns) da busca global."
                )
                self.pick_random()
            elif not self.status_lbl.text().startswith("Erro"):
                self.status_lbl.setText("Nenhum novo item encontrado para os filtros.")

    def _on_next_query_timer(self) -> None:
        if self._next_query_timer is not None:
            self._next_query_timer.deleteLater()
            self._next_query_timer = None
        self._run_next_query()

    def _pool_filter_sql(self) -> Tuple[str, List[object]]:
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
        start_dt, end_dt = self._selected_date_range()
        if start_dt is not None:
            clauses.append("date_iso != '' AND substr(date_iso, 1, 10) >= ?")
            params.append(start_dt.isoformat())
        if end_dt is not None:
            clauses.append("date_iso != '' AND substr(date_iso, 1, 10) <= ?")
            params.append(end_dt.isoformat())
        return " AND ".join(clauses), params

    def _row_to_result(self, row: sqlite3.Row) -> GlobalSearchResult:
        return GlobalSearchResult(
            channel_id=int(row["channel_id"]),
            channel_name=str(row["channel_name"] or f"Canal {row['channel_id']}"),
            message_id=int(row["message_id"]),
            date_local=str(row["date_local"] or ""),
            date_iso=str(row["date_iso"] or ""),
            filename=str(row["filename"]),
            ext=str(row["ext"] or ""),
            file_size=int(row["file_size"] or 0),
        )

    def _show_current(self, result: GlobalSearchResult) -> None:
        self._current = result
        self.filename_lbl.setText(result.filename)
        self.meta_lbl.setText(
            f"Canal: {result.channel_name}  |  Data: {result.date_local or '-'}  |  "
            f"Tamanho: {format_bytes(result.file_size)}  |  Formato: {result.ext or '-'}"
        )
        self.btn_download.setEnabled(result.channel_id != 0)

    def search_pool(self, limit: int = 200) -> List[GlobalSearchResult]:
        """Busca localmente no ``suggestion_pool`` aplicando os filtros atuais."""
        where_sql, params = self._pool_filter_sql()
        db_uri = Path(self.db.db_path).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(db_uri, uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            rows = con.execute(
                f"SELECT * FROM suggestion_pool WHERE {where_sql} "
                "ORDER BY date_iso DESC, id DESC LIMIT ?",
                params + [max(1, int(limit))],
            ).fetchall()
        finally:
            con.close()

        cat_labels = {"comic": "Quadrinhos", "book": "Livros", "movie": "Filmes"}
        self._pool_results = []
        self.pool_table.setRowCount(0)
        for row in rows:
            item = self._row_to_result(row)
            self._pool_results.append(item)
            r = self.pool_table.rowCount()
            self.pool_table.insertRow(r)
            self.pool_table.setItem(r, 0, QTableWidgetItem(item.filename))
            self.pool_table.setItem(r, 1, QTableWidgetItem(item.channel_name))
            cat_txt = cat_labels.get(str(row["category"] or ""), str(row["category"] or "-"))
            self.pool_table.setItem(r, 2, QTableWidgetItem(cat_txt))
            self.pool_table.setItem(r, 3, QTableWidgetItem(item.date_local or "-"))
            size_item = QTableWidgetItem(format_bytes(item.file_size))
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.pool_table.setItem(r, 4, size_item)

        self.status_lbl.setText(
            f"Busca local no pool: {len(self._pool_results)} resultado(s) encontrado(s)."
        )
        return self._pool_results

    def _on_pool_row_selected(self) -> None:
        row = self.pool_table.currentRow()
        if 0 <= row < len(self._pool_results):
            self._show_current(self._pool_results[row])

    def pick_random(self) -> Optional[GlobalSearchResult]:
        where_sql, params = self._pool_filter_sql()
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

        result = self._row_to_result(row)
        self._show_current(result)
        return result

    def _clear_pool(self) -> None:
        cat = str(self.cat_combo.currentData() or "all")
        cat_label = self.cat_combo.currentText()
        if cat == "all":
            prompt = "Deseja remover TODOS os itens do pool local de sugestões?"
        else:
            prompt = f"Deseja remover todos os itens da categoria '{cat_label}' do pool local?"
        reply = QMessageBox.question(
            self,
            "Limpar Pool",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        with self.db.finder.transaction() as conn:
            if cat == "all":
                cur = conn.execute("DELETE FROM suggestion_pool")
            else:
                cur = conn.execute("DELETE FROM suggestion_pool WHERE category = ?", (cat,))
            removed = int(cur.rowcount or 0)
        self._current = None
        self._pool_results.clear()
        self.pool_table.setRowCount(0)
        self.btn_download.setEnabled(False)
        self.filename_lbl.setText(
            "Clique em 'Atualizar Pool' para buscar no Telegram ou 'Sortear do Pool' se já houver itens."
        )
        self.meta_lbl.setText("")
        self._update_pool_stats()
        self.status_lbl.setText(f"Pool limpo: {removed} item(ns) removido(s).")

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
