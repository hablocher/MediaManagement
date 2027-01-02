"""Página de Dashboard unificado da coleção, progresso de séries/desenhos e duplicatas."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.collection_health import (
    find_cross_library_duplicates,
    get_collection_summary,
)
from media_management.finder.mark_consumed import sync_yac_read_status
from media_management.finder.watch_tracker import WatchTracker
from media_management.integrations.mastodon_poster import (
    has_required_credentials as has_mastodon_credentials,
    post_status as post_mastodon_status,
)
from media_management.plugins.base import detect_media_type

_INDEX_EXTS = {
    ".cbr", ".cbz", ".cb7", ".cbt",
    ".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf",
    ".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v",
}


class _ReindexWorker(QThread):
    """Varre bibliotecas configuradas em background e atualiza ``media_items``."""

    done = pyqtSignal(int)

    def __init__(self, db_path: Path, roots: list[str], parent=None) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._roots = roots

    def run(self) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        batch: list[tuple] = []
        seen: set[str] = set()
        for root_str in self._roots:
            root = Path(root_str)
            if not root.is_dir():
                continue
            try:
                for p in root.rglob("*"):
                    if not p.is_file() or p.suffix.lower() not in _INDEX_EXTS:
                        continue
                    norm = str(p).lower()
                    if norm in seen:
                        continue
                    seen.add(norm)
                    try:
                        st = p.stat()
                        fsize, fmtime = int(st.st_size), float(st.st_mtime)
                    except OSError:
                        fsize, fmtime = 0, 0.0
                    is_read = 1 if p.name.startswith(("L_", "l_", "W_", "w_")) else 0
                    batch.append(
                        (
                            str(p),
                            p.name,
                            detect_media_type(p),
                            p.suffix.lower(),
                            fsize,
                            fmtime,
                            "reindex",
                            is_read,
                            now_iso,
                            now_iso,
                        )
                    )
            except OSError:
                continue

        if batch:
            with UnifiedDatabase(self._db_path) as db:
                with db.finder.transaction() as conn:
                    conn.executemany(
                        """
                        INSERT INTO media_items
                            (path, name, media_type, ext, size, mtime, source, is_read, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(path) DO UPDATE SET
                            name = excluded.name,
                            media_type = excluded.media_type,
                            ext = excluded.ext,
                            size = excluded.size,
                            mtime = excluded.mtime,
                            is_read = excluded.is_read,
                            updated_at = excluded.updated_at
                        """,
                        batch,
                    )
        self.done.emit(len(batch))


class _YacSyncWorker(QThread):
    """Sincroniza quadrinhos com prefixo L_ no banco unificado e nos library.ydb do YAC."""

    done = pyqtSignal(dict)

    def __init__(self, db_path: Path, parent=None) -> None:
        super().__init__(parent)
        self._db_path = db_path

    def run(self) -> None:
        with UnifiedDatabase(self._db_path) as db:
            stats = sync_yac_read_status(db)
        self.done.emit(stats)


class _MastodonTestPostWorker(QThread):
    """Envia um post de teste ao Mastodon em paralelo sem bloquear a UI."""

    done = pyqtSignal(object)

    def run(self) -> None:
        res = post_mastodon_status("🧪 Teste de integração do MediaManagement.")
        self.done.emit(res)


class _MastodonLogDialog(QDialog):
    """Janela de inspeção rápida dos logs de publicação no Mastodon."""

    def __init__(self, log_path: Path, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Log de Postagens no Mastodon")
        self.resize(760, 420)
        self._log_path = log_path
        lay = QVBoxLayout(self)
        self._edit = QPlainTextEdit()
        self._edit.setReadOnly(True)
        self._edit.setStyleSheet("font-family: Consolas, monospace; font-size: 11px;")
        lay.addWidget(self._edit, stretch=1)

        btns = QHBoxLayout()
        btn_reload = QPushButton("Atualizar")
        btn_reload.clicked.connect(self.reload)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.close)
        btns.addStretch()
        btns.addWidget(btn_reload)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        self.reload()

    def reload(self) -> None:
        if not self._log_path.is_file():
            self._edit.setPlainText(f"Arquivo de log não encontrado: {self._log_path}")
            return
        try:
            lines = self._log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            self._edit.setPlainText(f"Erro ao ler log: {exc}")
            return
        matched = [ln for ln in lines if ("Mastodon" in ln or "mastodon_poster" in ln)]
        if matched:
            self._edit.setPlainText("\n".join(matched[-200:]))
        else:
            self._edit.setPlainText("Nenhum registro de postagem no Mastodon encontrado ainda.")


class DashboardTab(QWidget):
    """Visão geral da coleção, duplicatas potenciais e séries/desenhos assistidos."""

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self.watch_tracker = WatchTracker(db)
        self._reindex_worker: Optional[_ReindexWorker] = None
        self._yac_sync_worker: Optional[_YacSyncWorker] = None
        self._mastodon_test_worker: Optional[_MastodonTestPostWorker] = None
        self._cards: dict[str, QLabel] = {}
        self._build_ui()
        self.refresh()

    def _make_card(self, key: str, title: str) -> QFrame:
        card = QFrame()
        card.setObjectName("statCard")
        lay = QVBoxLayout(card)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("statTitle")
        lbl_v = QLabel("0")
        lbl_v.setObjectName("statValue")
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_v)
        self._cards[key] = lbl_v
        return card

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        header = QVBoxLayout()
        title = QLabel("Dashboard da Coleção")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Resumo local unificado, duplicatas detectadas e progresso de séries/desenhos.")
        subtitle.setObjectName("pageSubtitle")
        header.addWidget(title)
        header.addWidget(subtitle)
        self.btn_reindex = QPushButton("Reindexar bibliotecas")
        self.btn_reindex.setObjectName("primaryButton")
        self.btn_reindex.clicked.connect(self._on_reindex)
        self.btn_sync_yac = QPushButton("Sincronizar L_ → YAC")
        self.btn_sync_yac.clicked.connect(self._on_sync_yac)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh)
        top.addLayout(header, stretch=1)
        top.addWidget(self.btn_reindex)
        top.addWidget(self.btn_sync_yac)
        top.addWidget(btn_refresh)
        layout.addLayout(top)

        m_row = QHBoxLayout()
        self.mastodon_autopost_chk = QCheckBox(
            "Postar no Mastodon ao marcar como lido/assistido (com capa, em segundo plano)"
        )
        self.mastodon_autopost_chk.setChecked(
            bool(self.db.finder.get_setting("mastodon_auto_post", False))
        )
        self.mastodon_autopost_chk.toggled.connect(self._on_mastodon_autopost_toggled)
        self.mastodon_creds_lbl = QLabel(
            "Credenciais: OK" if has_mastodon_credentials() else "Credenciais: ausentes no ambiente"
        )
        self.mastodon_creds_lbl.setObjectName("pageSubtitle")
        self.btn_mastodon_test = QPushButton("Testar post")
        self.btn_mastodon_test.clicked.connect(self._on_mastodon_test_post)
        self.btn_mastodon_log = QPushButton("Ver log")
        self.btn_mastodon_log.clicked.connect(self._on_mastodon_view_log)
        m_row.addWidget(self.mastodon_autopost_chk)
        m_row.addWidget(self.mastodon_creds_lbl)
        m_row.addStretch()
        m_row.addWidget(self.btn_mastodon_test)
        m_row.addWidget(self.btn_mastodon_log)
        layout.addLayout(m_row)

        self.mastodon_last_status_lbl = QLabel("")
        self.mastodon_last_status_lbl.setObjectName("pageSubtitle")
        layout.addWidget(self.mastodon_last_status_lbl)

        grid = QGridLayout()
        grid.addWidget(self._make_card("pool_total", "Pool Telegram (Total)"), 0, 0)
        grid.addWidget(self._make_card("pool_comic", "Pool Quadrinhos"), 0, 1)
        grid.addWidget(self._make_card("pool_book", "Pool Livros"), 0, 2)
        grid.addWidget(self._make_card("pool_movie", "Pool Vídeos"), 0, 3)
        grid.addWidget(self._make_card("wishlist", "Wishlist"), 1, 0)
        grid.addWidget(self._make_card("pending_review", "Triagem Manual"), 1, 1)
        grid.addWidget(self._make_card("media_items", "Índice Local (FTS5)"), 1, 2)
        grid.addWidget(self._make_card("watched_series", "Séries/Desenhos Assistidos"), 1, 3)
        layout.addLayout(grid)

        dup_lbl = QLabel("Duplicatas potenciais (mesmo nome em caminhos diferentes)")
        dup_lbl.setObjectName("sectionHeader")
        layout.addWidget(dup_lbl)
        self.dup_table = QTableWidget(0, 3)
        self.dup_table.setHorizontalHeaderLabels(["Arquivo", "Cópias", "Caminhos"])
        self.dup_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.dup_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.dup_table.verticalHeader().setVisible(False)
        dh = self.dup_table.horizontalHeader()
        dh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        dh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.dup_table, stretch=1)

        watch_lbl = QLabel("Progresso de Séries e Desenhos")
        watch_lbl.setObjectName("sectionHeader")
        layout.addWidget(watch_lbl)
        self.watch_table = QTableWidget(0, 4)
        self.watch_table.setHorizontalHeaderLabels(["Série / Desenho", "Último", "Próximo", "Assistidos"])
        self.watch_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.watch_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.watch_table.verticalHeader().setVisible(False)
        wh = self.watch_table.horizontalHeader()
        wh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        wh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        wh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        wh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.watch_table, stretch=1)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("pageSubtitle")
        layout.addWidget(self.status_lbl)

    def _collect_library_roots(self) -> list[str]:
        roots: list[str] = []
        seen: set[str] = set()
        for list_key, def_key in (
            ("yac_libraries", "yac_library_path"),
            ("movie_libraries", "movie_library_path"),
            ("series_libraries", "series_library_path"),
            ("cartoon_libraries", "cartoon_library_path"),
        ):
            raw = self.db.finder.get_setting(list_key, [])
            if isinstance(raw, list):
                for it in raw:
                    if isinstance(it, dict) and it.get("path"):
                        p = str(it["path"]).strip()
                        norm = p.replace("\\", "/").rstrip("/").lower()
                        if p and norm not in seen:
                            seen.add(norm)
                            roots.append(p)
            dval = str(self.db.finder.get_setting(def_key, "") or "").strip()
            if dval:
                norm = dval.replace("\\", "/").rstrip("/").lower()
                if norm not in seen:
                    seen.add(norm)
                    roots.append(dval)
        return roots

    def _on_reindex(self) -> None:
        if self._reindex_worker is not None:
            return
        roots = self._collect_library_roots()
        if not roots:
            self.status_lbl.setText("Nenhuma biblioteca configurada na aba 'Bibliotecas'.")
            return
        self.btn_reindex.setEnabled(False)
        self.status_lbl.setText(f"Reindexando {len(roots)} biblioteca(s) em background...")
        worker = _ReindexWorker(Path(self.db.db_path), roots, parent=self)
        worker.done.connect(self._on_reindex_done)
        worker.finished.connect(worker.deleteLater)
        self._reindex_worker = worker
        worker.start()

    def _on_reindex_done(self, count: int) -> None:
        self._reindex_worker = None
        self.btn_reindex.setEnabled(True)
        self.refresh()
        self.status_lbl.setText(f"Reindexação concluída: {count} arquivo(s) catalogado(s).")

    def _on_sync_yac(self) -> None:
        if self._yac_sync_worker is not None:
            return
        self.btn_sync_yac.setEnabled(False)
        self.status_lbl.setText("Sincronizando quadrinhos L_ com banco e YAC Library...")
        worker = _YacSyncWorker(Path(self.db.db_path), parent=self)
        worker.done.connect(self._on_sync_yac_done)
        worker.finished.connect(worker.deleteLater)
        self._yac_sync_worker = worker
        worker.start()

    def _on_sync_yac_done(self, stats: dict) -> None:
        self._yac_sync_worker = None
        self.btn_sync_yac.setEnabled(True)
        self.refresh()
        warns = stats.get("warnings") or []
        msg = (
            f"YAC sincronizado: {stats.get('found', 0)} L_ encontrado(s) | "
            f"{stats.get('db_marked', 0)} novo(s) no DB | "
            f"{stats.get('yac_updated', 0)} atualizado(s) no YAC | "
            f"{stats.get('yac_missing', 0)} ausente(s)."
        )
        if warns:
            msg += f" Avisos: {'; '.join(warns)}"
        self.status_lbl.setText(msg)

    def _on_mastodon_autopost_toggled(self, checked: bool) -> None:
        self.db.finder.set_setting("mastodon_auto_post", bool(checked))
        self.mastodon_creds_lbl.setText(
            "Credenciais: OK" if has_mastodon_credentials() else "Credenciais: ausentes no ambiente"
        )
        state_txt = "ativada" if checked else "desativada"
        self.status_lbl.setText(f"Postagem automática no Mastodon {state_txt}.")

    def _on_mastodon_test_post(self) -> None:
        if self._mastodon_test_worker is not None:
            return
        self.btn_mastodon_test.setEnabled(False)
        self.status_lbl.setText("Enviando post de teste no Mastodon em segundo plano...")
        worker = _MastodonTestPostWorker(parent=self)
        worker.done.connect(self._on_mastodon_test_post_done)
        worker.finished.connect(worker.deleteLater)
        self._mastodon_test_worker = worker
        worker.start()

    def _on_mastodon_test_post_done(self, res) -> None:
        self._mastodon_test_worker = None
        self.btn_mastodon_test.setEnabled(True)
        msg = str(getattr(res, "message", "Concluído."))
        ts = time.strftime("%d/%m %H:%M:%S")
        prefix = "✅" if getattr(res, "ok", False) else "⚠️"
        formatted = f"{prefix} {ts} — {msg}"
        self.db.finder.set_setting("mastodon_last_status", formatted)
        self.mastodon_last_status_lbl.setText(f"Último post no Mastodon: {formatted}")
        self.status_lbl.setText(msg)

    def _on_mastodon_view_log(self) -> None:
        log_path = Path("logs") / "media_management.log"
        dlg = _MastodonLogDialog(log_path, parent=self)
        dlg.exec()

    def refresh(self) -> None:
        last_m = str(self.db.finder.get_setting("mastodon_last_status", "") or "").strip()
        self.mastodon_last_status_lbl.setText(
            f"Último post no Mastodon: {last_m}"
            if last_m
            else "Último post no Mastodon: nenhum envio registrado."
        )
        summary = get_collection_summary(self.db)
        for key, lbl in self._cards.items():
            lbl.setText(str(summary.get(key, 0)))

        dups = find_cross_library_duplicates(self.db, limit=100)
        self.dup_table.setRowCount(0)
        for d in dups:
            r = self.dup_table.rowCount()
            self.dup_table.insertRow(r)
            self.dup_table.setItem(r, 0, QTableWidgetItem(str(d["name"])))
            self.dup_table.setItem(r, 1, QTableWidgetItem(str(d["count"])))
            self.dup_table.setItem(r, 2, QTableWidgetItem(str(d["paths"])))

        prog = self.watch_tracker.list_progress(limit=50)
        self.watch_table.setRowCount(0)
        for p in prog:
            r = self.watch_table.rowCount()
            self.watch_table.insertRow(r)
            s_val, e_val = int(p["last_season"]), int(p["last_episode"])
            self.watch_table.setItem(r, 0, QTableWidgetItem(str(p["series_name"])))
            self.watch_table.setItem(r, 1, QTableWidgetItem(f"T{s_val:02d}E{e_val:02d}"))
            self.watch_table.setItem(r, 2, QTableWidgetItem(f"T{s_val:02d}E{e_val + 1:02d}"))
            self.watch_table.setItem(r, 3, QTableWidgetItem(str(p["watched_count"])))


__all__ = ["DashboardTab"]
