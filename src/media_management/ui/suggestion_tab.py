"""Página dedicada de Sugestão Telegram (busca global oficial + pool SQLite FTS5 + prévia estilo Telegram)."""

from __future__ import annotations

import html
import logging
import re
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt6.QtCore import QDate, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QKeySequence, QPixmap, QShortcut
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
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.library_checker import check_item_owned
from media_management.finder.video_classifier import classify_video
from media_management.plugins.base import detect_media_type
from media_management.telegram.config import AppConfig
from media_management.telegram.file_utils import format_bytes
from media_management.telegram.service.models import GlobalSearchResult
from media_management.telegram.suggestion_pool import SuggestionPoolRepository
from media_management.ui.telegram_tabs.workers import (
    GlobalSearchWorker,
    MessagePostsWorker,
)

_log = logging.getLogger(__name__)

_CATEGORY_EXTS = {
    "comic": (".cbr", ".cbz", ".cb7", ".cbt"),
    "book": (".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"),
    "movie": (".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"),
}
_ALL_EXTS = _CATEGORY_EXTS["comic"] + _CATEGORY_EXTS["book"] + _CATEGORY_EXTS["movie"]

_TAG_RE = re.compile(r"([@#][\w_]+)")


def _format_telegram_html(raw_text: str) -> str:
    """Converte texto do post em HTML simples estilo Telegram (título em negrito + @/# destacados)."""
    lines = [ln for ln in (raw_text or "").splitlines()]
    out_lines: List[str] = []
    for idx, line in enumerate(lines):
        esc = html.escape(line)
        esc = _TAG_RE.sub(r'<span style="color:#6ea8fe;">\1</span>', esc)
        if idx == 0 and esc.strip():
            esc = f"<b>{esc}</b>"
        out_lines.append(esc)
    return "<br>".join(out_lines)


class _NumericSortItem(QTableWidgetItem):
    """Permite ordenação numérica (ex.: tamanho em bytes) na QTableWidget."""

    def __init__(self, text: str, sort_value: float | int) -> None:
        super().__init__(text)
        self._sort_value = sort_value

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if isinstance(other, _NumericSortItem):
            return self._sort_value < other._sort_value
        return super().__lt__(other)


class SuggestionTab(QWidget):
    """Descobre mídias aleatórias via ``messages.searchGlobal`` persistidas em ``suggestion_pool``.

    - ``Atualizar Pool`` executa ``GlobalSearchWorker`` (RPC oficial).
    - ``Sortear do Pool / Outro`` escolhe no SQLite local e carrega o post + até 2 anteriores
      em formato de bolhas estilo Telegram (incluindo capa em memória quando houver foto).
    - ``Buscar no Pool`` exibe a tabela local (FTS5) sob demanda.
    """

    download_requested = pyqtSignal(object)  # GlobalSearchResult
    download_batch_requested = pyqtSignal(list)  # List[GlobalSearchResult]

    def __init__(
        self,
        db: UnifiedDatabase,
        get_telegram_config,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.pool_repo = SuggestionPoolRepository(db)
        self._get_telegram_config = get_telegram_config
        self._current: Optional[GlobalSearchResult] = None
        self._worker: Optional[GlobalSearchWorker] = None
        self._context_worker: Optional[MessagePostsWorker] = None
        self._pending_context_item: Optional[GlobalSearchResult] = None
        self._pending_queries: List[str] = []
        self._batch_added: int = 0
        self._cancelled: bool = False
        self._incremental_mode: bool = False
        self._incremental_range: Tuple[Optional[date], Optional[date]] = (None, None)
        self._next_query_timer: Optional[QTimer] = None
        self._pool_results: List[GlobalSearchResult] = []
        self._build_ui()
        self._update_pool_stats()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        title = QLabel("Sugestão Telegram")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Usa a busca global oficial (messages.searchGlobal) com pool local em SQLite (FTS5) "
            "para sortear e pesquisar sem penalizar a API do Telegram."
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

        date_row.addWidget(QLabel("Canal:"))
        self.channel_combo = QComboBox()
        self.channel_combo.setMinimumWidth(160)
        self.channel_combo.addItem("Todos os canais", 0)
        date_row.addWidget(self.channel_combo)

        saved_hide = bool(self.db.finder.get_setting("suggestion_hide_owned", False))
        self.hide_owned_chk = QCheckBox("Ocultar o que já tenho")
        self.hide_owned_chk.setChecked(saved_hide)
        self.hide_owned_chk.toggled.connect(
            lambda checked: self.db.finder.set_setting("suggestion_hide_owned", bool(checked))
        )
        date_row.addWidget(self.hide_owned_chk)

        saved_auto = bool(self.db.finder.get_setting("suggestion_auto_incremental_enabled", False))
        self.auto_inc_chk = QCheckBox("Auto-incremental (1×/dia)")
        self.auto_inc_chk.setChecked(saved_auto)
        self.auto_inc_chk.toggled.connect(
            lambda checked: self.db.finder.set_setting(
                "suggestion_auto_incremental_enabled", bool(checked)
            )
        )
        date_row.addWidget(self.auto_inc_chk)
        date_row.addStretch()
        layout.addLayout(date_row)

        # Estatísticas do pool local
        self.pool_stats_lbl = QLabel("")
        self.pool_stats_lbl.setObjectName("originBadge")
        layout.addWidget(self.pool_stats_lbl)

        # Ações organizadas em dois grupos: Atualização do Pool | Descoberta & Ações
        pool_btns = QHBoxLayout()
        pool_btns.addWidget(QLabel("Atualização do Pool:"))
        self.btn_fetch_incremental = QPushButton("Atualizar Incremental")
        self.btn_fetch_incremental.setObjectName("primaryButton")
        self.btn_fetch_incremental.setToolTip(
            "Busca apenas posts criados desde a data mais recente já salva no pool "
            "(para automaticamente ao atingir a data anterior)."
        )
        self.btn_fetch_incremental.clicked.connect(self._fetch_incremental_from_telegram)
        self.btn_fetch = QPushButton("Atualizar Completo")
        self.btn_fetch.setToolTip(
            "Atualiza o pool usando os filtros atuais (categoria, quantidade e faixa de datas)."
        )
        self.btn_fetch.clicked.connect(self._fetch_from_telegram)
        self.btn_stop = QPushButton("Parar")
        self.btn_stop.setObjectName("dangerButton")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_search)
        self.btn_clear_pool = QPushButton("Limpar Pool")
        self.btn_clear_pool.clicked.connect(self._clear_pool)
        pool_btns.addWidget(self.btn_fetch_incremental)
        pool_btns.addWidget(self.btn_fetch)
        pool_btns.addWidget(self.btn_stop)
        pool_btns.addWidget(self.btn_clear_pool)
        pool_btns.addStretch()
        layout.addLayout(pool_btns)

        action_btns = QHBoxLayout()
        action_btns.addWidget(QLabel("Descoberta:"))
        self.btn_pick = QPushButton("Sortear do Pool / Outro")
        self.btn_pick.clicked.connect(self.pick_random)
        self.btn_search_pool = QPushButton("Buscar no Pool")
        self.btn_search_pool.clicked.connect(self.search_pool)
        self.btn_download = QPushButton("Baixar este arquivo")
        self.btn_download.setObjectName("successButton")
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self._on_download)
        self.btn_wishlist = QPushButton("Quero depois")
        self.btn_wishlist.setEnabled(False)
        self.btn_wishlist.clicked.connect(self._on_add_wishlist)
        self.btn_show_wishlist = QPushButton("Ver Wishlist")
        self.btn_show_wishlist.clicked.connect(self.show_wishlist)
        self.btn_dismiss = QPushButton("Não sugerir mais")
        self.btn_dismiss.setEnabled(False)
        self.btn_dismiss.clicked.connect(self._on_dismiss_current)
        self.btn_open_tg = QPushButton("Abrir no Telegram")
        self.btn_open_tg.setEnabled(False)
        self.btn_open_tg.clicked.connect(self._on_open_in_telegram)
        action_btns.addWidget(self.btn_pick)
        action_btns.addWidget(self.btn_search_pool)
        action_btns.addWidget(self.btn_show_wishlist)
        action_btns.addWidget(self.btn_wishlist)
        action_btns.addWidget(self.btn_dismiss)
        action_btns.addWidget(self.btn_open_tg)
        action_btns.addWidget(self.btn_download)
        action_btns.addStretch()
        layout.addLayout(action_btns)

        # Atalhos úteis na aba Sugestão Telegram
        sc_find = QShortcut(QKeySequence("Ctrl+F"), self)
        sc_find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc_find.activated.connect(self.kw_edit.setFocus)
        sc_next = QShortcut(QKeySequence("Alt+S"), self)
        sc_next.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        sc_next.activated.connect(self.pick_random)

        # Card do item sorteado + prévia em bolhas estilo Telegram
        card = QFrame()
        card.setObjectName("statCard")
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(6)
        self.filename_lbl = QLabel(
            "Clique em 'Atualizar Pool' para buscar no Telegram ou 'Sortear do Pool' se já houver itens."
        )
        self.filename_lbl.setWordWrap(True)
        self.filename_lbl.setStyleSheet("font-size: 16px; font-weight: 700;")
        self.meta_lbl = QLabel("")
        self.meta_lbl.setObjectName("pageSubtitle")
        self.meta_lbl.setWordWrap(True)
        self.owned_lbl = QLabel("")
        self.owned_lbl.setWordWrap(True)
        self.owned_lbl.setStyleSheet("color: #2ecc71; font-weight: 600; font-size: 12px;")
        self.owned_lbl.setVisible(False)
        card_layout.addWidget(self.filename_lbl)
        card_layout.addWidget(self.meta_lbl)
        card_layout.addWidget(self.owned_lbl)

        self.posts_scroll = QScrollArea()
        self.posts_scroll.setWidgetResizable(True)
        self.posts_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.posts_container = QWidget()
        self.posts_layout = QVBoxLayout(self.posts_container)
        self.posts_layout.setContentsMargins(4, 6, 4, 6)
        self.posts_layout.setSpacing(10)
        self.posts_layout.addStretch()
        self.posts_scroll.setWidget(self.posts_container)
        self.posts_scroll.setVisible(False)
        card_layout.addWidget(self.posts_scroll, stretch=1)
        layout.addWidget(card, stretch=1)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("pageSubtitle")
        layout.addWidget(self.status_lbl)

        # Resultados da busca local no pool (oculta por padrão até clicar em 'Buscar no Pool')
        self.pool_results_bar = QWidget()
        bar_layout = QHBoxLayout(self.pool_results_bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        self.pool_results_lbl = QLabel("Resultados da busca no pool")
        self.pool_results_lbl.setObjectName("sectionHeader")
        self.btn_hide_pool = QPushButton("Ocultar lista")
        self.btn_hide_pool.clicked.connect(self._hide_pool_table)
        self.btn_download_selected = QPushButton("Baixar selecionados")
        self.btn_download_selected.clicked.connect(self._on_download_selected)
        self.btn_remove_wishlist = QPushButton("Remover da Wishlist")
        self.btn_remove_wishlist.setVisible(False)
        self.btn_remove_wishlist.clicked.connect(self._on_remove_selected_wishlist)
        bar_layout.addWidget(self.pool_results_lbl)
        bar_layout.addStretch()
        bar_layout.addWidget(self.btn_remove_wishlist)
        bar_layout.addWidget(self.btn_download_selected)
        bar_layout.addWidget(self.btn_hide_pool)
        self.pool_results_bar.setVisible(False)
        layout.addWidget(self.pool_results_bar)

        self.pool_table = QTableWidget(0, 5)
        self.pool_table.setHorizontalHeaderLabels(["Arquivo", "Canal", "Categoria", "Data", "Tamanho"])
        self.pool_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.pool_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.pool_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.pool_table.setSortingEnabled(True)
        self.pool_table.verticalHeader().setVisible(False)
        header = self.pool_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.pool_table.itemSelectionChanged.connect(self._on_pool_row_selected)
        self.pool_table.cellDoubleClicked.connect(lambda _r, _c: self._on_download())
        self.pool_table.setVisible(False)
        layout.addWidget(self.pool_table, stretch=1)

    def _hide_pool_table(self) -> None:
        self.pool_results_bar.setVisible(False)
        self.pool_table.setVisible(False)

    def _clear_posts_view(self) -> None:
        while self.posts_layout.count() > 0:
            item = self.posts_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _add_bubble(self, widget: QWidget) -> None:
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.addWidget(widget)
        row_layout.addStretch()
        self.posts_layout.addWidget(row)

    def _make_telegram_bubble(
        self,
        title_line: str = "",
        body_text: str = "",
        footer_text: str = "",
        photo_bytes: Optional[bytes] = None,
        is_file_bubble: bool = False,
        file_name: str = "",
        file_size: int = 0,
    ) -> QFrame:
        bubble = QFrame()
        bubble.setObjectName("statCard")
        bubble.setMaximumWidth(560)
        bubble.setStyleSheet(
            "QFrame { border-radius: 12px; padding: 8px; border: 1px solid rgba(128,128,128,0.35); }"
        )
        bl = QVBoxLayout(bubble)
        bl.setSpacing(6)

        if title_line:
            tl = QLabel(html.escape(title_line))
            tl.setStyleSheet("color: #6ea8fe; font-weight: 700; font-size: 12px; border: none;")
            bl.addWidget(tl)

        if photo_bytes:
            pix = QPixmap()
            if pix.loadFromData(photo_bytes):
                img_lbl = QLabel()
                img_lbl.setStyleSheet("border: none;")
                img_lbl.setPixmap(
                    pix.scaled(
                        380,
                        420,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                bl.addWidget(img_lbl)

        if is_file_bubble and file_name:
            frow = QHBoxLayout()
            icon_lbl = QLabel("📄")
            icon_lbl.setStyleSheet("font-size: 26px; border: none;")
            finfo = QVBoxLayout()
            fn_lbl = QLabel(html.escape(file_name))
            fn_lbl.setWordWrap(True)
            fn_lbl.setStyleSheet("font-weight: 700; font-size: 13px; border: none;")
            fs_lbl = QLabel(format_bytes(file_size) if file_size else "")
            fs_lbl.setObjectName("pageSubtitle")
            fs_lbl.setStyleSheet("border: none;")
            finfo.addWidget(fn_lbl)
            if file_size:
                finfo.addWidget(fs_lbl)
            frow.addWidget(icon_lbl)
            frow.addLayout(finfo, stretch=1)
            bl.addLayout(frow)

        if body_text:
            body_lbl = QLabel(_format_telegram_html(body_text))
            body_lbl.setTextFormat(Qt.TextFormat.RichText)
            body_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            body_lbl.setWordWrap(True)
            body_lbl.setStyleSheet("font-size: 13px; border: none;")
            bl.addWidget(body_lbl)

        if footer_text:
            ft = QLabel(html.escape(footer_text))
            ft.setObjectName("pageSubtitle")
            ft.setAlignment(Qt.AlignmentFlag.AlignRight)
            ft.setStyleSheet("font-size: 11px; border: none;")
            bl.addWidget(ft)

        return bubble

    def _render_loading_bubble(self, msg: str) -> None:
        self._clear_posts_view()
        lbl = QLabel(msg)
        lbl.setObjectName("pageSubtitle")
        lbl.setWordWrap(True)
        self.posts_layout.addWidget(lbl)
        self.posts_layout.addStretch()
        self.posts_scroll.setVisible(True)

    def _render_posts(self, result: GlobalSearchResult, posts: List[dict]) -> None:
        self._clear_posts_view()
        for post in posts:
            views = int(post.get("views") or 0)
            date_lbl = str(post.get("date_local") or "")
            footer_parts = []
            if views > 0:
                footer_parts.append(f"👁 {views}")
            if date_lbl:
                footer_parts.append(date_lbl)
            footer = "  •  ".join(footer_parts)
            is_target = bool(post.get("is_target"))
            bubble = self._make_telegram_bubble(
                title_line=result.channel_name if is_target else "",
                body_text=str(post.get("text") or ""),
                footer_text=footer,
                photo_bytes=post.get("photo_bytes"),
                is_file_bubble=is_target,
                file_name=result.filename if is_target else "",
                file_size=result.file_size if is_target else 0,
            )
            self._add_bubble(bubble)
        self.posts_layout.addStretch()
        self.posts_scroll.setVisible(bool(posts))

    def _render_cached_caption(self, result: GlobalSearchResult, caption: str) -> None:
        self._clear_posts_view()
        bubble = self._make_telegram_bubble(
            title_line=result.channel_name,
            body_text=caption,
            footer_text=result.date_local,
            is_file_bubble=True,
            file_name=result.filename,
            file_size=result.file_size,
        )
        self._add_bubble(bubble)
        self.posts_layout.addStretch()
        self.posts_scroll.setVisible(True)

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

    def _selected_channel_id(self) -> Optional[int]:
        data = self.channel_combo.currentData()
        try:
            cid = int(data) if data is not None else 0
        except (TypeError, ValueError):
            cid = 0
        return cid if cid != 0 else None

    def _refresh_channels(self) -> None:
        current = self.channel_combo.currentData()
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        self.channel_combo.addItem("Todos os canais", 0)
        for cid, name, cnt in self.pool_repo.list_channels():
            self.channel_combo.addItem(f"{name} ({cnt})", cid)
        idx = self.channel_combo.findData(current)
        self.channel_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.channel_combo.blockSignals(False)

    def _update_pool_stats(self) -> None:
        counts = self.pool_repo.get_stats()
        self.pool_stats_lbl.setText(
            f"Pool local salvo: {counts.get('total', 0)} item(ns) — "
            f"Quadrinhos: {counts.get('comic', 0)} | "
            f"Livros: {counts.get('book', 0)} | "
            f"Filmes: {counts.get('movie', 0)}"
        )
        self._refresh_channels()

    def _build_queries(self) -> List[str]:
        kw = self.kw_edit.text().strip()
        if kw:
            return [kw]
        cat = str(self.cat_combo.currentData() or "all")
        if cat == "comic":
            return ["cbr", "cbz"]
        if cat == "book":
            return ["epub", "mobi", "pdf"]
        if cat == "movie":
            return ["mkv", "mp4"]
        return ["cbr", "cbz", "epub", "mobi", "pdf", "mkv", "mp4"]

    def _set_updating_state(self, updating: bool) -> None:
        """Garante exclusividade: enquanto atualiza o pool, só 'Parar' fica ativo."""
        self.btn_stop.setEnabled(updating)
        self.btn_fetch_incremental.setEnabled(not updating)
        self.btn_fetch.setEnabled(not updating)
        self.btn_pick.setEnabled(not updating)
        self.btn_search_pool.setEnabled(not updating)
        self.btn_clear_pool.setEnabled(not updating)
        if updating:
            self.btn_download.setEnabled(False)
        else:
            self.btn_download.setEnabled(self._current is not None and self._current.channel_id != 0)

    def _fetch_incremental_from_telegram(self) -> None:
        """Atualiza apenas posts criados desde a data mais recente presente no pool."""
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
        latest = self.pool_repo.get_latest_date()
        if latest is None:
            saved = str(self.db.finder.get_setting("suggestion_last_incremental_date", "") or "")
            try:
                latest = date.fromisoformat(saved[:10]) if saved else None
            except ValueError:
                latest = None
        if latest is None:
            qd = QDate.currentDate().addDays(-7)
            latest = date(qd.year(), qd.month(), qd.day())
        today_q = QDate.currentDate()
        today = date(today_q.year(), today_q.month(), today_q.day())

        self._incremental_mode = True
        self._incremental_range = (latest, today)
        self._cancelled = False
        self._pending_queries = self._build_queries()
        self._batch_added = 0
        self._set_updating_state(True)
        self.status_lbl.setText(
            f"Atualização incremental: buscando posts desde {latest:%d/%m/%Y} até {today:%d/%m/%Y}..."
        )
        self._run_next_query()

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
        self._incremental_mode = False
        self._incremental_range = (None, None)
        self._cancelled = False
        self._pending_queries = self._build_queries()
        self._batch_added = 0
        self._set_updating_state(True)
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
            self._set_updating_state(False)
            if self._incremental_mode and self._incremental_range[1] is not None:
                self.db.finder.set_setting(
                    "suggestion_last_incremental_date",
                    self._incremental_range[1].isoformat(),
                )
            self._incremental_mode = False
            self._incremental_range = (None, None)
            self._update_pool_stats()
            self.status_lbl.setText(
                f"Busca interrompida pelo usuário. {self._batch_added} item(ns) salvo(s) no pool."
            )

    def _run_next_query(self) -> None:
        if self._cancelled or not self._pending_queries:
            self._set_updating_state(False)
            if self._incremental_mode and self._incremental_range[1] is not None:
                self.db.finder.set_setting(
                    "suggestion_last_incremental_date",
                    self._incremental_range[1].isoformat(),
                )
            self._incremental_mode = False
            self._incremental_range = (None, None)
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
        if self._incremental_mode:
            start_dt, end_dt = self._incremental_range
            limit = 0  # sem limite; para automaticamente ao atingir data < start_dt
        else:
            start_dt, end_dt = self._selected_date_range()
            limit = self._selected_limit()
        worker = GlobalSearchWorker(
            config=cfg,
            query=query,
            limit_per_channel=limit,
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
        added = self.pool_repo.add_results(results, allowed_exts=self._selected_extensions())
        self._batch_added += added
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
            self._set_updating_state(False)
            if self._incremental_mode and self._incremental_range[1] is not None:
                self.db.finder.set_setting(
                    "suggestion_last_incremental_date",
                    self._incremental_range[1].isoformat(),
                )
            self._incremental_mode = False
            self._incremental_range = (None, None)
            self._update_pool_stats()
            self.status_lbl.setText(
                f"Busca interrompida pelo usuário. {self._batch_added} item(ns) salvo(s) no pool."
            )
            return
        if self._pending_queries:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._on_next_query_timer)
            self._next_query_timer = timer
            timer.start(1500)
        else:
            self._set_updating_state(False)
            if self._incremental_mode and self._incremental_range[1] is not None:
                self.db.finder.set_setting(
                    "suggestion_last_incremental_date",
                    self._incremental_range[1].isoformat(),
                )
            self._incremental_mode = False
            self._incremental_range = (None, None)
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

    def _show_current(self, result: GlobalSearchResult, auto_fetch_context: bool = False) -> None:
        self._current = result
        self.filename_lbl.setText(result.filename)
        extra_type = ""
        cap_txt = str(getattr(result, "caption", "") or "")
        if detect_media_type(Path(result.filename)) == "movie":
            vinfo = classify_video(
                result.filename, caption=cap_txt, channel_name=result.channel_name
            )
            extra_type = f"  |  Tipo: {vinfo.badge}"
        self.meta_lbl.setText(
            f"Canal: {result.channel_name}  |  Data: {result.date_local or '-'}  |  "
            f"Tamanho: {format_bytes(result.file_size)}  |  Formato: {result.ext or '-'}{extra_type}"
        )
        owned_msg = check_item_owned(
            self.db, result.filename, caption=cap_txt, channel_name=result.channel_name
        )
        if owned_msg:
            self.owned_lbl.setText(owned_msg)
            self.owned_lbl.setVisible(True)
        else:
            self.owned_lbl.clear()
            self.owned_lbl.setVisible(False)
        self.btn_download.setEnabled(self._worker is None and result.channel_id != 0)
        has_ids = result.channel_id != 0 and result.message_id > 0
        self.btn_wishlist.setEnabled(has_ids)
        self.btn_dismiss.setEnabled(has_ids)
        self.btn_open_tg.setEnabled(has_ids)
        if auto_fetch_context and self._worker is None:
            self._fetch_context()
        else:
            caption = str(getattr(result, "caption", "") or "").strip()
            if caption:
                self._render_cached_caption(result, caption)
            else:
                self._clear_posts_view()
                self.posts_scroll.setVisible(False)

    def _fetch_context(self) -> None:
        if self._current is None:
            return
        if self._current.channel_id == 0 or self._current.message_id <= 0:
            self.posts_scroll.setVisible(False)
            return
        cfg: AppConfig = self._get_telegram_config()
        if not cfg.api_id or not cfg.api_hash:
            caption = str(getattr(self._current, "caption", "") or "").strip()
            if caption:
                self._render_cached_caption(self._current, caption)
            else:
                self.posts_scroll.setVisible(False)
            return
        if self._context_worker is not None:
            self._pending_context_item = self._current
            self._context_worker.request_cancel()
            mid = self._current.message_id
            self._render_loading_bubble(
                f"Aguardando consulta anterior finalizar para carregar post #{mid}..."
            )
            return
        self._pending_context_item = None
        mid = self._current.message_id
        self._render_loading_bubble(
            f"Carregando post #{mid} e anteriores (#{max(1, mid - 2)}, #{max(1, mid - 1)}) do Telegram..."
        )
        worker = MessagePostsWorker(
            config=cfg,
            channel_id=self._current.channel_id,
            message_id=self._current.message_id,
            previous_count=2,
            parent=self,
        )
        worker.posts_loaded.connect(self._on_posts_loaded)
        worker.error_occurred.connect(self._on_context_error)
        worker.finished.connect(lambda w=worker: self._on_context_worker_finished(w))
        self._context_worker = worker
        worker.start()

    def _on_posts_loaded(self, channel_id: int, message_id: int, posts: list) -> None:
        if (
            self._current is None
            or self._current.channel_id != channel_id
            or self._current.message_id != message_id
        ):
            return
        if posts:
            self._render_posts(self._current, posts)
            text_summary = "\n\n".join(
                str(p.get("text") or "").strip() for p in posts if str(p.get("text") or "").strip()
            )
            if text_summary:
                self.pool_repo.update_caption(channel_id, message_id, text_summary)
                self._current.caption = text_summary
        else:
            caption = str(getattr(self._current, "caption", "") or "").strip()
            if caption:
                self._render_cached_caption(self._current, caption)
            else:
                self._render_loading_bubble("Nenhum texto ou capa encontrado para este post.")

    def _on_context_error(self, err: str) -> None:
        _log.warning("Erro ao carregar contexto do post: %s", err)
        self.status_lbl.setText(f"Erro ao carregar contexto: {err}")
        if self._current is not None:
            caption = str(getattr(self._current, "caption", "") or "").strip()
            if caption:
                self._render_cached_caption(self._current, caption)
            else:
                self._render_loading_bubble(f"Não foi possível carregar o post: {err}")

    def _on_context_worker_finished(self, worker: MessagePostsWorker) -> None:
        if self._context_worker is worker:
            self._context_worker = None
        worker.deleteLater()
        if self._pending_context_item is not None and self._worker is None:
            nxt = self._pending_context_item
            self._pending_context_item = None
            if self._current is not None and (
                self._current.channel_id == nxt.channel_id
                and self._current.message_id == nxt.message_id
            ):
                self._fetch_context()

    def search_pool(self, _checked: bool = False, limit: int = 200) -> List[GlobalSearchResult]:
        """Busca localmente no ``suggestion_pool`` (FTS5) aplicando os filtros atuais."""
        start_dt, end_dt = self._selected_date_range()
        rows, total = self.pool_repo.search(
            category=str(self.cat_combo.currentData() or "all"),
            keyword=self.kw_edit.text().strip(),
            start_date=start_dt,
            end_date=end_dt,
            limit=limit,
            channel_id=self._selected_channel_id(),
        )

        cat_labels = {"comic": "Quadrinhos", "book": "Livros", "movie": "Filmes"}
        self._pool_results = []
        was_sorting = self.pool_table.isSortingEnabled()
        self.pool_table.setSortingEnabled(False)
        self.pool_table.setRowCount(0)
        for item, cat_val in rows:
            idx = len(self._pool_results)
            self._pool_results.append(item)
            r = self.pool_table.rowCount()
            self.pool_table.insertRow(r)

            file_item = QTableWidgetItem(item.filename)
            file_item.setData(Qt.ItemDataRole.UserRole, idx)
            self.pool_table.setItem(r, 0, file_item)
            self.pool_table.setItem(r, 1, QTableWidgetItem(item.channel_name))
            cat_txt = cat_labels.get(cat_val, cat_val or "-")
            self.pool_table.setItem(r, 2, QTableWidgetItem(cat_txt))
            self.pool_table.setItem(r, 3, QTableWidgetItem(item.date_local or "-"))
            size_item = _NumericSortItem(format_bytes(item.file_size), item.file_size)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.pool_table.setItem(r, 4, size_item)
        self.pool_table.setSortingEnabled(was_sorting)

        msg = f"Busca local no pool: exibindo {len(self._pool_results)} de {total} resultado(s)."
        self.btn_remove_wishlist.setVisible(False)
        self.pool_results_lbl.setText(msg)
        self.pool_results_bar.setVisible(True)
        self.pool_table.setVisible(True)
        self.status_lbl.setText(msg)
        return self._pool_results

    def _on_pool_row_selected(self) -> None:
        row = self.pool_table.currentRow()
        if row < 0:
            return
        file_item = self.pool_table.item(row, 0)
        idx = file_item.data(Qt.ItemDataRole.UserRole) if file_item is not None else row
        if isinstance(idx, int) and 0 <= idx < len(self._pool_results):
            self._show_current(self._pool_results[idx], auto_fetch_context=True)

    def _populate_pool_table(
        self, rows: List[Tuple[GlobalSearchResult, str]], label: str
    ) -> List[GlobalSearchResult]:
        cat_labels = {"comic": "Quadrinhos", "book": "Livros", "movie": "Filmes"}
        self._pool_results = []
        was_sorting = self.pool_table.isSortingEnabled()
        self.pool_table.setSortingEnabled(False)
        self.pool_table.setRowCount(0)
        for item, cat_val in rows:
            idx = len(self._pool_results)
            self._pool_results.append(item)
            r = self.pool_table.rowCount()
            self.pool_table.insertRow(r)
            file_item = QTableWidgetItem(item.filename)
            file_item.setData(Qt.ItemDataRole.UserRole, idx)
            self.pool_table.setItem(r, 0, file_item)
            self.pool_table.setItem(r, 1, QTableWidgetItem(item.channel_name))
            cat_txt = cat_labels.get(cat_val, cat_val or "-")
            self.pool_table.setItem(r, 2, QTableWidgetItem(cat_txt))
            self.pool_table.setItem(r, 3, QTableWidgetItem(item.date_local or "-"))
            size_item = _NumericSortItem(format_bytes(item.file_size), item.file_size)
            size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.pool_table.setItem(r, 4, size_item)
        self.pool_table.setSortingEnabled(was_sorting)
        self.pool_results_lbl.setText(label)
        self.pool_results_bar.setVisible(True)
        self.pool_table.setVisible(True)
        self.status_lbl.setText(label)
        return self._pool_results

    def show_wishlist(self, _checked: bool = False, limit: int = 200) -> List[GlobalSearchResult]:
        rows, total = self.pool_repo.search(limit=limit, wishlisted_only=True)
        self.btn_remove_wishlist.setVisible(True)
        return self._populate_pool_table(
            rows, f"Wishlist: exibindo {len(rows)} de {total} item(ns) salvos."
        )

    def _on_remove_selected_wishlist(self) -> None:
        selected_rows = sorted({idx.row() for idx in self.pool_table.selectionModel().selectedRows()})
        removed = 0
        for r in selected_rows:
            file_item = self.pool_table.item(r, 0)
            pos = file_item.data(Qt.ItemDataRole.UserRole) if file_item is not None else r
            if isinstance(pos, int) and 0 <= pos < len(self._pool_results):
                item = self._pool_results[pos]
                self.pool_repo.set_wishlisted(item.channel_id, item.message_id, False)
                removed += 1
        if removed:
            self.show_wishlist()
            self.status_lbl.setText(f"{removed} item(ns) removido(s) da Wishlist.")

    def _on_add_wishlist(self) -> None:
        if self._current is None:
            return
        self.pool_repo.set_wishlisted(self._current.channel_id, self._current.message_id, True)
        self.status_lbl.setText(f"Salvo na Wishlist: {self._current.filename}")
        if self.pool_table.isVisible() and self.pool_results_lbl.text().startswith("Wishlist:"):
            self.show_wishlist()

    def _on_download_selected(self) -> None:
        selected_rows = sorted({idx.row() for idx in self.pool_table.selectionModel().selectedRows()})
        items: List[GlobalSearchResult] = []
        for r in selected_rows:
            file_item = self.pool_table.item(r, 0)
            pos = file_item.data(Qt.ItemDataRole.UserRole) if file_item is not None else r
            if isinstance(pos, int) and 0 <= pos < len(self._pool_results):
                items.append(self._pool_results[pos])
        if items:
            self.download_batch_requested.emit(items)

    def _on_dismiss_current(self) -> None:
        if self._current is None:
            return
        self.pool_repo.set_dismissed(self._current.channel_id, self._current.message_id, True)
        self.status_lbl.setText(f"Dispensado (não será mais sugerido): {self._current.filename}")
        self.pick_random()

    @staticmethod
    def build_telegram_link(channel_id: int, message_id: int) -> str:
        s = str(int(channel_id))
        internal = s[4:] if s.startswith("-100") else s.lstrip("-")
        return f"https://t.me/c/{internal}/{int(message_id)}"

    def _on_open_in_telegram(self) -> None:
        if self._current is None or self._current.channel_id == 0 or self._current.message_id <= 0:
            return
        url = self.build_telegram_link(self._current.channel_id, self._current.message_id)
        QDesktopServices.openUrl(QUrl(url))

    def maybe_auto_incremental(self) -> bool:
        """Dispara atualização incremental se habilitada e >24h desde a última execução."""
        if not bool(self.db.finder.get_setting("suggestion_auto_incremental_enabled", False)):
            return False
        if self._worker is not None:
            return False
        saved = str(self.db.finder.get_setting("suggestion_last_incremental_date", "") or "")
        today_q = QDate.currentDate()
        today = date(today_q.year(), today_q.month(), today_q.day())
        if saved:
            try:
                if (today - date.fromisoformat(saved[:10])).days < 1:
                    return False
            except ValueError:
                pass
        cfg: AppConfig = self._get_telegram_config()
        if not cfg.api_id or not cfg.api_hash:
            return False
        self._fetch_incremental_from_telegram()
        return True

    def pick_random(self) -> Optional[GlobalSearchResult]:
        start_dt, end_dt = self._selected_date_range()
        cat = str(self.cat_combo.currentData() or "all")
        kw = self.kw_edit.text().strip()
        ch_id = self._selected_channel_id()
        hide_owned = self.hide_owned_chk.isChecked()
        result: Optional[GlobalSearchResult] = None
        attempts = 25 if hide_owned else 1
        for _ in range(attempts):
            cand = self.pool_repo.pick_random(
                category=cat,
                keyword=kw,
                start_date=start_dt,
                end_date=end_dt,
                channel_id=ch_id,
            )
            if cand is None:
                break
            if hide_owned and check_item_owned(
                self.db,
                cand.filename,
                caption=str(getattr(cand, "caption", "") or ""),
                channel_name=cand.channel_name,
            ):
                continue
            result = cand
            break
        if result is None:
            self._current = None
            self.btn_download.setEnabled(False)
            self.btn_wishlist.setEnabled(False)
            self.btn_dismiss.setEnabled(False)
            self.btn_open_tg.setEnabled(False)
            self.owned_lbl.setVisible(False)
            self._clear_posts_view()
            self.posts_scroll.setVisible(False)
            self.filename_lbl.setText("Nenhum item no pool para este filtro.")
            self.meta_lbl.setText("Clique em 'Atualizar Incremental' ou 'Atualizar Completo' para popular.")
            return None
        self._show_current(result, auto_fetch_context=True)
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
        removed = self.pool_repo.clear(category=cat)
        self._current = None
        self._pool_results.clear()
        self.pool_table.setRowCount(0)
        self._hide_pool_table()
        self._clear_posts_view()
        self.posts_scroll.setVisible(False)
        self.btn_download.setEnabled(False)
        self.owned_lbl.setVisible(False)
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
