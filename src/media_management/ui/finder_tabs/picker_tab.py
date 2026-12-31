"""Aba PyQt6 de seleção aleatória/sequencial do Media Finder."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.config_manager import ConfigManager
from media_management.finder.file_picker import open_folder, pick_random_file_with_zip_support
from media_management.finder.library_service import LibraryService
from media_management.finder.sequential_selector import (
    SequentialFileTracker,
    select_file_with_sequence_logic,
)


def _open_path_default(path: str) -> None:
    """Abre um arquivo usando o aplicativo padrão do sistema operacional."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


class _PickWorker(QThread):
    """Executa a seleção de arquivo em background sem travar a UI."""

    finished_pick = pyqtSignal(object, str)  # (resultado_path, mensagem_log)
    failed_pick = pyqtSignal(str)

    def __init__(
        self,
        folders: List[str],
        mode: str,
        keywords: List[str],
        exclude_prefix: str,
        ignored_extensions: List[str],
        tracker: Optional[SequentialFileTracker],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.folders = folders
        self.mode = mode
        self.keywords = keywords
        self.exclude_prefix = exclude_prefix
        self.ignored_extensions = ignored_extensions
        self.tracker = tracker

    def run(self) -> None:
        try:
            logs: List[str] = []
            if self.mode == "sequential" and self.tracker is not None and len(self.folders) == 1:
                chosen = select_file_with_sequence_logic(
                    self.folders[0],
                    self.tracker,
                    keywords=self.keywords or None,
                    exclude_prefix=self.exclude_prefix,
                    ignored_extensions=self.ignored_extensions or None,
                )
                if chosen:
                    logs.append(f"Seleção sequencial: {chosen}")
                    self.finished_pick.emit(str(chosen), "\n".join(logs))
                    return
                logs.append("Nenhum arquivo sequencial encontrado; tentando aleatório.")

            result = pick_random_file_with_zip_support(
                self.folders,
                exclude_prefix=self.exclude_prefix,
                keywords=self.keywords or None,
                ignored_extensions=self.ignored_extensions or None,
            )
            if isinstance(result, tuple):
                chosen_path = result[0]
                if len(result) > 1 and result[1]:
                    logs.append(str(result[1]))
            else:
                chosen_path = result
            if chosen_path:
                self.finished_pick.emit(str(chosen_path), "\n".join(logs))
            else:
                self.finished_pick.emit(None, "Nenhum arquivo compatível encontrado.")
        except Exception as exc:  # pragma: no cover - proteção de thread de UI
            self.failed_pick.emit(str(exc))


class FinderPickerTab(QWidget):
    """Aba principal do Media Finder em PyQt6."""

    def __init__(
        self,
        db: UnifiedDatabase,
        config_manager: ConfigManager,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.config_manager = config_manager
        self.library = LibraryService(db.finder)
        self.tracker = SequentialFileTracker(db=db.finder)
        self._current_file: Optional[str] = None
        self._worker: Optional[_PickWorker] = None

        self._build_ui()
        self._load_state()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)

        # Pastas monitoradas
        folders_group = QGroupBox("Pastas de mídia")
        folders_layout = QVBoxLayout(folders_group)
        self.folders_list = QListWidget()
        self.folders_list.setMaximumHeight(110)
        folders_layout.addWidget(self.folders_list)

        folder_btns = QHBoxLayout()
        btn_add = QPushButton("Adicionar pasta")
        btn_add.clicked.connect(self._add_folder)
        btn_remove = QPushButton("Remover selecionada")
        btn_remove.clicked.connect(self._remove_folder)
        folder_btns.addWidget(btn_add)
        folder_btns.addWidget(btn_remove)
        folder_btns.addStretch()
        folders_layout.addLayout(folder_btns)
        root_layout.addWidget(folders_group)

        # Opções de seleção
        opts_layout = QHBoxLayout()
        opts_layout.addWidget(QLabel("Modo:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Aleatório", "random")
        self.mode_combo.addItem("Sequencial", "sequential")
        opts_layout.addWidget(self.mode_combo)

        opts_layout.addWidget(QLabel("Palavras-chave:"))
        self.keywords_edit = QLineEdit()
        self.keywords_edit.setPlaceholderText("ex.: batman, 2024")
        opts_layout.addWidget(self.keywords_edit)

        opts_layout.addWidget(QLabel("Excluir prefixo:"))
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText("ex.: _L_")
        self.exclude_edit.setMaximumWidth(120)
        opts_layout.addWidget(self.exclude_edit)

        self.ignore_ext_edit = QLineEdit()
        self.ignore_ext_edit.setPlaceholderText("Ignorar ext.: srt,txt")
        self.ignore_ext_edit.setMaximumWidth(150)
        opts_layout.addWidget(self.ignore_ext_edit)

        self.ignore_read_chk = QCheckBox("Ignorar lidos")
        self.ignore_read_chk.setChecked(True)
        opts_layout.addWidget(self.ignore_read_chk)
        root_layout.addLayout(opts_layout)

        # Barra de ação principal
        actions_layout = QHBoxLayout()
        self.btn_pick = QPushButton("Sortear / Selecionar arquivo")
        self.btn_pick.clicked.connect(self._on_pick)
        self.btn_open = QPushButton("Abrir arquivo")
        self.btn_open.clicked.connect(self._on_open_file)
        self.btn_open.setEnabled(False)
        self.btn_open_folder = QPushButton("Abrir pasta")
        self.btn_open_folder.clicked.connect(self._on_open_folder)
        self.btn_open_folder.setEnabled(False)
        self.btn_mark_read = QPushButton("Marcar como lido")
        self.btn_mark_read.clicked.connect(self._on_mark_read)
        self.btn_mark_read.setEnabled(False)
        self.btn_fav = QPushButton("Favoritar")
        self.btn_fav.clicked.connect(self._on_toggle_favorite)
        self.btn_fav.setEnabled(False)

        for btn in (
            self.btn_pick,
            self.btn_open,
            self.btn_open_folder,
            self.btn_mark_read,
            self.btn_fav,
        ):
            actions_layout.addWidget(btn)
        actions_layout.addStretch()
        root_layout.addLayout(actions_layout)

        # Área central dividida: Resultado/Log | Prévia | Histórico
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        self.selected_label = QLabel("Nenhum arquivo selecionado.")
        self.selected_label.setWordWrap(True)
        left_layout.addWidget(self.selected_label)
        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        left_layout.addWidget(self.log_box)
        splitter.addWidget(left_widget)

        preview_group = QGroupBox("Prévia")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel("Sem prévia")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumSize(220, 220)
        preview_layout.addWidget(self.preview_label)
        splitter.addWidget(preview_group)

        history_group = QGroupBox("Histórico recente")
        history_layout = QVBoxLayout(history_group)
        self.history_list = QListWidget()
        self.history_list.itemDoubleClicked.connect(self._on_history_activated)
        history_layout.addWidget(self.history_list)
        splitter.addWidget(history_group)

        root_layout.addWidget(splitter, stretch=1)

    def _load_state(self) -> None:
        cfg = self.config_manager.load_config()
        folders = cfg.get("folders") or []
        self.folders_list.clear()
        for folder in folders:
            self.folders_list.addItem(str(folder))
        self.exclude_edit.setText(str(cfg.get("exclude_prefix", "_L_")))
        ignored = cfg.get("ignored_extensions") or []
        if isinstance(ignored, list):
            self.ignore_ext_edit.setText(",".join(str(x) for x in ignored))
        self._refresh_history()

    def _save_folders(self) -> None:
        cfg = self.config_manager.load_config()
        cfg["folders"] = [
            self.folders_list.item(i).text() for i in range(self.folders_list.count())
        ]
        cfg["exclude_prefix"] = self.exclude_edit.text().strip()
        cfg["ignored_extensions"] = [
            x.strip().lstrip(".") for x in self.ignore_ext_edit.text().split(",") if x.strip()
        ]
        self.config_manager.save_config(cfg)

    def add_folder_path(self, folder: str) -> None:
        """Adiciona programaticamente uma pasta (ex.: vindo do módulo Telegram)."""
        existing = {self.folders_list.item(i).text() for i in range(self.folders_list.count())}
        if folder and folder not in existing:
            self.folders_list.addItem(folder)
            self._save_folders()

    def _add_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Selecionar pasta de mídia")
        if selected:
            self.add_folder_path(selected)

    def _remove_folder(self) -> None:
        row = self.folders_list.currentRow()
        if row >= 0:
            self.folders_list.takeItem(row)
            self._save_folders()

    def _on_pick(self) -> None:
        folders = [self.folders_list.item(i).text() for i in range(self.folders_list.count())]
        if not folders:
            QMessageBox.information(self, "Media Finder", "Adicione ao menos uma pasta de mídia.")
            return
        self._save_folders()
        keywords = [k.strip() for k in self.keywords_edit.text().split(",") if k.strip()]
        ignored_ext = [
            e.strip().lstrip(".") for e in self.ignore_ext_edit.text().split(",") if e.strip()
        ]
        mode = str(self.mode_combo.currentData())
        self.btn_pick.setEnabled(False)
        self.log_box.append(f"Buscando arquivo ({mode}) em {len(folders)} pasta(s)...")

        self._worker = _PickWorker(
            folders=folders,
            mode=mode,
            keywords=keywords,
            exclude_prefix=self.exclude_edit.text().strip(),
            ignored_extensions=ignored_ext,
            tracker=self.tracker if self.ignore_read_chk.isChecked() else None,
            parent=self,
        )
        self._worker.finished_pick.connect(self._on_pick_done)
        self._worker.failed_pick.connect(self._on_pick_failed)
        self._worker.start()

    def _on_pick_done(self, chosen: Optional[str], message: str) -> None:
        self.btn_pick.setEnabled(True)
        if message:
            self.log_box.append(message)
        if not chosen:
            self.selected_label.setText("Nenhum arquivo encontrado.")
            return
        self._set_current_file(chosen)
        self.db.finder.add_history(chosen, limit=50)
        self.library.record_file_opened(chosen)
        self._refresh_history()

    def _on_pick_failed(self, error: str) -> None:
        self.btn_pick.setEnabled(True)
        self.log_box.append(f"Erro na busca: {error}")

    def _set_current_file(self, path: str) -> None:
        self._current_file = path
        self.selected_label.setText(f"Selecionado: {path}")
        for btn in (self.btn_open, self.btn_open_folder, self.btn_mark_read, self.btn_fav):
            btn.setEnabled(True)
        self._update_preview(path)

    def _update_preview(self, path: str) -> None:
        ext = Path(path).suffix.lower()
        if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"} and Path(path).exists():
            pixmap = QPixmap(path)
            if not pixmap.isNull():
                self.preview_label.setPixmap(
                    pixmap.scaled(
                        self.preview_label.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
                return
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText(Path(path).name)

    def _refresh_history(self) -> None:
        self.history_list.clear()
        for item in self.db.finder.get_history(limit=50):
            self.history_list.addItem(item)

    def _on_history_activated(self, item) -> None:
        self._set_current_file(item.text())

    def _on_open_file(self) -> None:
        if self._current_file and Path(self._current_file).exists():
            _open_path_default(self._current_file)

    def _on_open_folder(self) -> None:
        if self._current_file:
            open_folder(str(Path(self._current_file).parent))

    def _on_mark_read(self) -> None:
        if self._current_file:
            self.library.mark_file_read(self._current_file)
            self.log_box.append(f"Marcado como lido: {Path(self._current_file).name}")

    def _on_toggle_favorite(self) -> None:
        if self._current_file:
            added = self.library.toggle_favorite(self._current_file)
            status = "adicionado aos" if added else "removido dos"
            self.log_box.append(f"Favorito {status} favoritos: {Path(self._current_file).name}")
