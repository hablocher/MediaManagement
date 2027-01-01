"""Aba 'Em Andamento' do Media Finder — acompanhamento de leitura/visualização por pasta."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.file_picker import open_folder
from media_management.finder.mark_consumed import mark_item_consumed, unmark_item_consumed
from media_management.finder.sequential_selector import extract_number_from_filename
from media_management.integrations.pipeline import index_file_in_finder
from media_management.plugins.base import detect_media_type

from .helpers import open_path_default

_SUPPORTED_EXTS = {
    ".cbr", ".cbz", ".cb7", ".cbt",
    ".pdf", ".epub", ".mobi", ".azw", ".azw3", ".fb2",
    ".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v",
}
_READ_PREFIXES = ("L_", "l_", "W_", "w_")


def _sort_key_for_file(file_path: Path) -> Tuple[int, float, str]:
    clean_name = file_path.name
    for pfx in _READ_PREFIXES:
        if clean_name.startswith(pfx):
            clean_name = clean_name[len(pfx):]
            break
    num_info = extract_number_from_filename(clean_name)
    if num_info is not None:
        return (0, float(num_info[0]), clean_name.lower())
    return (1, 0.0, clean_name.lower())


def _is_marked_read_by_prefix(filename: str) -> bool:
    return filename.startswith(_READ_PREFIXES)


def _scan_and_sync_folder(db: UnifiedDatabase, folder_path: str) -> Tuple[List[Tuple[Path, bool]], int, bool]:
    """Lê a pasta, ordena numericamente e sincroniza L_/W_ no banco unificado."""
    root = Path(folder_path)
    if not root.is_dir():
        return [], 0, False

    files = [
        p for p in root.iterdir() if p.is_file() and p.suffix.lower() in _SUPPORTED_EXTS
    ]
    files.sort(key=_sort_key_for_file)

    synced = 0
    entries: List[Tuple[Path, bool]] = []
    read_set = set(db.finder.get_read_files(str(root)))
    now_iso = datetime.now(timezone.utc).isoformat()
    media_batch = []
    for f in files:
        index_file_in_finder(db, f)
        try:
            st = f.stat()
            fsize = int(st.st_size)
            fmtime = float(st.st_mtime)
        except OSError:
            fsize, fmtime = 0, 0.0
        has_pfx = _is_marked_read_by_prefix(f.name)
        if has_pfx and f.name not in read_set:
            db.finder.mark_file_read(str(root), f.name)
            read_set.add(f.name)
            synced += 1
        is_read = has_pfx or (f.name in read_set)
        entries.append((f, is_read))
        media_batch.append(
            (
                str(f),
                f.name,
                detect_media_type(f),
                f.suffix.lower(),
                fsize,
                fmtime,
                "reading_list",
                1 if is_read else 0,
                now_iso,
                now_iso,
            )
        )

    if media_batch:
        with db.finder.transaction() as conn:
            try:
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
                    media_batch,
                )
            except sqlite3.Error:
                pass
    return entries, synced, True


class _SyncFolderWorker(QThread):
    """Sincroniza uma pasta em background para não travar a UI em drives de nuvem."""

    done = pyqtSignal(str, list, int, bool)

    def __init__(self, db_path: Path, folder_path: str, parent=None) -> None:
        super().__init__(parent)
        self._db_path = db_path
        self._folder_path = folder_path

    def run(self) -> None:
        with UnifiedDatabase(self._db_path) as db:
            entries, synced, ok = _scan_and_sync_folder(db, self._folder_path)
        self.done.emit(self._folder_path, entries, synced, ok)


class ReadingListPanel(QWidget):
    """Permite fixar pastas de séries/sagas, sincronizar L_/W_ no DB e acompanhar progresso."""

    search_in_telegram_requested = pyqtSignal(str)

    def __init__(self, db: UnifiedDatabase, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.db = db
        self._folders: List[str] = []
        self._entries: List[Tuple[Path, bool]] = []  # (path, is_read)
        self._sync_worker: Optional[_SyncFolderWorker] = None
        self._build_ui()
        self._load_folders()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QLabel(
            "Adicione pastas de sagas/séries em andamento. Ao abrir ou sincronizar, "
            "arquivos com prefixo L_/W_ são marcados automaticamente no banco de dados."
        )
        header.setObjectName("pageSubtitle")
        header.setWordWrap(True)
        layout.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Painel esquerdo: pastas fixadas
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("<b>Pastas em Andamento</b>"))
        self.folders_list = QListWidget()
        self.folders_list.currentRowChanged.connect(lambda _r: self.refresh_current_folder())
        ll.addWidget(self.folders_list, stretch=1)

        fbtns = QHBoxLayout()
        btn_add = QPushButton("+ Adicionar pasta")
        btn_add.clicked.connect(self._add_folder)
        btn_rm = QPushButton("- Remover")
        btn_rm.clicked.connect(self._remove_folder)
        btn_open_dir = QPushButton("Abrir pasta")
        btn_open_dir.clicked.connect(self._open_selected_folder)
        fbtns.addWidget(btn_add)
        fbtns.addWidget(btn_rm)
        fbtns.addWidget(btn_open_dir)
        ll.addLayout(fbtns)
        splitter.addWidget(left)

        # Painel direito: lista de arquivos ordenada numericamente
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)

        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("Exibir:"))
        self.filter_combo = QComboBox()
        self.filter_combo.addItem("Todos", "all")
        self.filter_combo.addItem("Não lidos", "unread")
        self.filter_combo.addItem("Lidos", "read")
        self.filter_combo.currentIndexChanged.connect(self._render_table)
        top_bar.addWidget(self.filter_combo)

        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumHeight(16)
        top_bar.addWidget(self.progress_bar, stretch=1)

        btn_sync = QPushButton("Sincronizar")
        btn_sync.clicked.connect(self._refresh_current_folder_async)
        self.btn_sync = btn_sync
        top_bar.addWidget(btn_sync)
        rl.addLayout(top_bar)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["#", "Arquivo", "Status"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        rl.addWidget(self.table, stretch=1)

        abtns = QHBoxLayout()
        btn_next = QPushButton("Abrir próximo não lido")
        btn_next.setObjectName("primaryButton")
        btn_next.clicked.connect(self._open_next_unread)
        btn_open = QPushButton("Abrir selecionado")
        btn_open.clicked.connect(self._open_selected_file)
        btn_mark = QPushButton("Marcar como lido (L_/W_)")
        btn_mark.setObjectName("successButton")
        btn_mark.clicked.connect(self._mark_selected_read)
        btn_unmark = QPushButton("Desmarcar (remover prefixo)")
        btn_unmark.clicked.connect(self._unmark_selected)
        btn_missing = QPushButton("Buscar faltante no Telegram")
        btn_missing.clicked.connect(self._search_missing_in_telegram)
        abtns.addWidget(btn_next)
        abtns.addWidget(btn_open)
        abtns.addWidget(btn_mark)
        abtns.addWidget(btn_unmark)
        abtns.addWidget(btn_missing)
        abtns.addStretch()
        rl.addLayout(abtns)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("pageSubtitle")
        rl.addWidget(self.status_lbl)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, stretch=1)

    def _load_folders(self) -> None:
        raw = self.db.finder.get_setting("pinned_reading_folders", [])
        self._folders = [str(f).strip() for f in (raw if isinstance(raw, list) else []) if str(f).strip()]
        self.folders_list.clear()
        for f in self._folders:
            self.folders_list.addItem(f)
        if self._folders:
            self.folders_list.setCurrentRow(0)

    def _save_folders(self) -> None:
        self.db.finder.set_setting("pinned_reading_folders", self._folders)

    def add_folder_path(self, folder: str) -> bool:
        """Adiciona uma pasta à lista fixada, seleciona e sincroniza no database."""
        norm = str(Path(folder))
        if not norm or not Path(norm).is_dir():
            return False
        for i, f in enumerate(self._folders):
            if f.lower() == norm.lower():
                self.folders_list.setCurrentRow(i)
                self.sync_folder(f)
                return False
        self._folders.append(norm)
        self._save_folders()
        self.folders_list.addItem(norm)
        self.folders_list.setCurrentRow(len(self._folders) - 1)
        return True

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar pasta em andamento")
        if folder:
            self.add_folder_path(folder)

    def _remove_folder(self) -> None:
        row = self.folders_list.currentRow()
        if 0 <= row < len(self._folders):
            self._folders.pop(row)
            self._save_folders()
            self.folders_list.takeItem(row)
            self._entries.clear()
            self._render_table()

    def _open_selected_folder(self) -> None:
        row = self.folders_list.currentRow()
        if 0 <= row < len(self._folders):
            open_folder(self._folders[row])

    def _apply_sync_result(
        self, folder_path: str, entries: List[Tuple[Path, bool]], synced: int, ok: bool
    ) -> None:
        self._entries = entries
        if not ok:
            self.status_lbl.setText(f"Pasta não encontrada: {folder_path}")
            self._render_table()
            return
        self._render_table()
        total = len(self._entries)
        read_cnt = sum(1 for _, r in self._entries if r)
        pct = int((read_cnt / total) * 100) if total else 0
        self.progress_bar.setRange(0, max(1, total))
        self.progress_bar.setValue(read_cnt)
        self.progress_bar.setFormat(f"{read_cnt} / {total} lidos ({pct}%)")
        self.status_lbl.setText(
            f"Pasta sincronizada: {total} arquivo(s), {read_cnt} lido(s)"
            + (f" ({synced} atualizado(s) no banco)." if synced else ".")
        )

    def sync_folder(self, folder_path: str) -> int:
        """Lê a pasta, ordena numericamente e sincroniza arquivos L_/W_ no UnifiedDatabase."""
        entries, synced, ok = _scan_and_sync_folder(self.db, folder_path)
        self._apply_sync_result(folder_path, entries, synced, ok)
        return synced

    def _refresh_current_folder_async(self) -> None:
        row = self.folders_list.currentRow()
        if not (0 <= row < len(self._folders)):
            return
        folder = self._folders[row]
        if self._sync_worker is not None:
            return
        self.btn_sync.setEnabled(False)
        self.status_lbl.setText("Sincronizando pasta em background...")
        worker = _SyncFolderWorker(Path(self.db.db_path), folder, parent=self)
        worker.done.connect(self._on_async_sync_done)
        worker.finished.connect(worker.deleteLater)
        self._sync_worker = worker
        worker.start()

    def _on_async_sync_done(
        self, folder_path: str, entries: list, synced: int, ok: bool
    ) -> None:
        self._sync_worker = None
        self.btn_sync.setEnabled(True)
        self._apply_sync_result(folder_path, entries, synced, ok)

    def refresh_current_folder(self) -> None:
        row = self.folders_list.currentRow()
        if 0 <= row < len(self._folders):
            self.sync_folder(self._folders[row])

    def _render_table(self) -> None:
        flt = str(self.filter_combo.currentData() or "all")
        self.table.setRowCount(0)
        next_unread_marked = False
        read_bg = QColor(46, 204, 113, 35)
        next_bg = QColor(52, 152, 219, 40)
        read_status_fg = QColor("#2ecc71")
        pending_status_fg = QColor("#f39c12")

        idx_shown = 0
        for fpath, is_read in self._entries:
            if flt == "unread" and is_read:
                continue
            if flt == "read" and not is_read:
                continue
            idx_shown += 1
            r = self.table.rowCount()
            self.table.insertRow(r)

            is_next = (not is_read) and (not next_unread_marked)
            if is_next:
                next_unread_marked = True

            num_label = f"▶ {idx_shown}" if is_next else str(idx_shown)
            num_item = QTableWidgetItem(num_label)
            num_item.setData(Qt.ItemDataRole.UserRole, str(fpath))

            name_item = QTableWidgetItem(fpath.name)
            status_item = QTableWidgetItem("✅ Lido" if is_read else ("▶ Próximo" if is_next else "● Pendente"))

            font = QFont(name_item.font())
            if is_read:
                font.setItalic(True)
                status_item.setForeground(read_status_fg)
                name_item.setForeground(QColor(150, 160, 170))
                for cell in (num_item, name_item, status_item):
                    cell.setBackground(read_bg)
            else:
                if is_next:
                    font.setBold(True)
                    status_item.setForeground(QColor("#3498db"))
                    for cell in (num_item, name_item, status_item):
                        cell.setBackground(next_bg)
                else:
                    status_item.setForeground(pending_status_fg)
            name_item.setFont(font)

            sfont = QFont(status_item.font())
            sfont.setBold(True)
            status_item.setFont(sfont)

            self.table.setItem(r, 0, num_item)
            self.table.setItem(r, 1, name_item)
            self.table.setItem(r, 2, status_item)

    def _selected_path(self) -> Optional[Path]:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        val = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
        return Path(str(val)) if val else None

    def _on_double_click(self, _row: int, _col: int) -> None:
        self._open_selected_file()

    def _open_selected_file(self) -> None:
        p = self._selected_path()
        if p is not None and p.exists():
            open_path_default(str(p))

    def _open_next_unread(self) -> None:
        for fpath, is_read in self._entries:
            if not is_read and fpath.exists():
                open_path_default(str(fpath))
                self.status_lbl.setText(f"Aberto próximo não lido: {fpath.name}")
                return
        QMessageBox.information(self, "Em Andamento", "Todos os itens desta pasta já estão marcados como lidos!")

    def _mark_selected_read(self) -> None:
        p = self._selected_path()
        if p is None:
            return
        res = mark_item_consumed(self.db, str(p))
        self.refresh_current_folder()
        # Avança seleção automaticamente para o próximo não lido visível
        for r in range(self.table.rowCount()):
            cell = self.table.item(r, 2)
            if cell is not None and "Próximo" in cell.text():
                self.table.selectRow(r)
                break
        if res.warnings:
            self.status_lbl.setText(res.warnings[0])
        elif res.messages:
            self.status_lbl.setText(res.messages[0])

    def _search_missing_in_telegram(self) -> None:
        row = self.folders_list.currentRow()
        if not (0 <= row < len(self._folders)):
            return
        from media_management.finder.missing_issues import find_missing_issues

        missing = find_missing_issues(Path(self._folders[row]), max_depth=1)
        if not missing:
            QMessageBox.information(
                self, "Em Andamento", "Nenhuma edição faltante detectada nesta pasta."
            )
            return
        query = missing[0].suggested_query()
        self.search_in_telegram_requested.emit(query)

    def _unmark_selected(self) -> None:
        p = self._selected_path()
        if p is None:
            return
        res = unmark_item_consumed(self.db, str(p))
        self.refresh_current_folder()
        if res.warnings:
            self.status_lbl.setText(res.warnings[0])
        elif res.messages:
            self.status_lbl.setText(res.messages[0])


__all__ = ["ReadingListPanel"]
