"""Aba PyQt6 principal do Media Finder com paridade funcional da GUI original."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QMovie, QPixmap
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
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from media_management.calibre.picker import pick_random_calibre_book_from_libraries
from media_management.database import UnifiedDatabase
from media_management.finder.config_manager import ConfigManager
from media_management.finder.file_picker import open_folder
from media_management.finder.library_service import LibraryService
from media_management.finder.mark_consumed import mark_item_consumed
from media_management.plugins.base import detect_media_type
from media_management.integrations.pipeline import (
    get_collection_search_query,
    get_telegram_origin_for_file,
)
from media_management.paths import get_assets_dir

from .helpers import open_path_default, parse_csv_list
from .history_panel import HistoryPanel
from .reading_list_tab import ReadingListPanel
from .panels import (
    AdvancedSettingsPanel,
    FavoritesPanel,
    InstantSearchPanel,
    PresetsPanel,
    ProgressPanel,
    StatsPanel,
)
from .workers import PickWorker, PreviewWorker


def _parse_keywords(raw: Any) -> List[str]:
    return parse_csv_list(raw)


def _parse_extensions(raw: Any) -> List[str]:
    return parse_csv_list(raw, strip_leading_dot=True)


class FinderPickerTab(QWidget):
    """Aba principal do Media Finder em PyQt6 com recursos completos."""

    search_in_telegram_requested = pyqtSignal(str)
    status_changed = pyqtSignal(str, str)  # (mensagem, nível)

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
        self._current_file: Optional[str] = None
        self._current_result: Optional[Dict[str, Any]] = None
        self._worker: Optional[PickWorker] = None
        self._preview_worker: Optional[PreviewWorker] = None
        self._log_font_size = 11
        self._is_dark_theme = True
        self._spinning_movie: Optional[QMovie] = None
        self._roulette_icon: Optional[QIcon] = None

        self._build_ui()
        self._load_state()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(6)

        # Abas internas unificadas (mesmo padrão visual de Telegram && Calibre)
        self.tabs = QTabWidget()
        picker_page = QWidget()
        picker_layout = QVBoxLayout(picker_page)
        picker_layout.setContentsMargins(10, 10, 10, 10)
        picker_layout.setSpacing(6)

        # Pastas monitoradas + botão de roleta ao lado
        top_row = QHBoxLayout()
        folders_group = QGroupBox("Pastas para Buscar")
        folders_layout = QVBoxLayout(folders_group)
        self.folders_list = QListWidget()
        self.folders_list.setMinimumHeight(115)
        self.folders_list.setMaximumHeight(165)
        folders_layout.addWidget(self.folders_list)

        folder_btns = QHBoxLayout()
        btn_add = QPushButton("+ Adicionar")
        btn_add.clicked.connect(self._add_folder)
        btn_remove = QPushButton("- Remover")
        btn_remove.clicked.connect(self._remove_folder)
        btn_clear = QPushButton("Limpar")
        btn_clear.clicked.connect(self._clear_folders)
        folder_btns.addWidget(btn_add)
        folder_btns.addWidget(btn_remove)
        folder_btns.addWidget(btn_clear)
        folder_btns.addStretch()
        folders_layout.addLayout(folder_btns)
        top_row.addWidget(folders_group, stretch=1)

        # Botão da roleta (usa assets/roulette.png e assets/spinning.gif)
        self.btn_roulette = QPushButton()
        self.btn_roulette.setObjectName("rouletteButton")
        self.btn_roulette.setToolTip("Sortear / Selecionar arquivo")
        self.btn_roulette.setFixedSize(96, 96)
        self.btn_roulette.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_roulette.clicked.connect(self._on_pick)
        assets_dir = get_assets_dir()
        roulette_path = assets_dir / "roulette.png"
        if roulette_path.exists():
            self._roulette_icon = QIcon(str(roulette_path))
            self.btn_roulette.setIcon(self._roulette_icon)
            self.btn_roulette.setIconSize(QSize(76, 76))
        else:
            self.btn_roulette.setText("Sortear")
        spinning_path = assets_dir / "spinning.gif"
        if spinning_path.exists():
            self._spinning_movie = QMovie(str(spinning_path))
            self._spinning_movie.setScaledSize(QSize(76, 76))
            self._spinning_movie.frameChanged.connect(self._on_spinner_frame)
        top_row.addWidget(self.btn_roulette, alignment=Qt.AlignmentFlag.AlignVCenter)
        picker_layout.addLayout(top_row)

        # Opções rápidas de seleção
        opts_layout = QHBoxLayout()
        opts_layout.addWidget(QLabel("Modo:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Aleatório", "random")
        self.mode_combo.addItem("Sequencial", "sequential")
        self.mode_combo.setItemData(
            0,
            "Completamente aleatório: sorteia qualquer arquivo elegível (mais rápido via índice SQLite).",
            Qt.ItemDataRole.ToolTipRole,
        )
        self.mode_combo.setItemData(
            1,
            "Sequencial: em séries/coleções, escolhe sempre o menor número não lido "
            "(ignorando prefixos definidos em 'Excluir prefixo:' e arquivos lidos).",
            Qt.ItemDataRole.ToolTipRole,
        )
        self.mode_combo.setToolTip(
            "Aleatório: sorteia qualquer arquivo (mais rápido).\n"
            "Sequencial: escolhe o menor número não lido da coleção "
            "(ignorando prefixos definidos em 'Excluir prefixo:' e arquivos marcados como lidos)."
        )
        opts_layout.addWidget(self.mode_combo)

        opts_layout.addWidget(QLabel("Palavras-chave:"))
        self.keywords_edit = QLineEdit()
        self.keywords_edit.setPlaceholderText("ex.: batman, 2024")
        opts_layout.addWidget(self.keywords_edit, stretch=1)

        self.match_all_chk = QCheckBox("AND")
        self.match_all_chk.setToolTip("Exigir todas as palavras-chave (AND)")
        opts_layout.addWidget(self.match_all_chk)

        opts_layout.addWidget(QLabel("Excluir prefixo:"))
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText("ex.: L_,W_")
        self.exclude_edit.setMaximumWidth(110)
        opts_layout.addWidget(self.exclude_edit)

        self.ignore_ext_edit = QLineEdit()
        self.ignore_ext_edit.setPlaceholderText("Ignorar ext.: srt,txt")
        self.ignore_ext_edit.setMaximumWidth(145)
        opts_layout.addWidget(self.ignore_ext_edit)

        self.ignore_read_chk = QCheckBox("Ignorar lidos")
        self.ignore_read_chk.setChecked(True)
        opts_layout.addWidget(self.ignore_read_chk)
        picker_layout.addLayout(opts_layout)

        # Barra de ação principal (sem 'Abrir arquivo' redundante — clicar no histórico já abre)
        actions_layout = QHBoxLayout()
        self.btn_pick = QPushButton("Sortear / Selecionar arquivo")
        self.btn_pick.setObjectName("primaryButton")
        self.btn_pick.clicked.connect(self._on_pick)
        self.btn_open_folder = QPushButton("Abrir pasta")
        self.btn_open_folder.clicked.connect(self._on_open_folder)
        self.btn_open_folder.setEnabled(False)
        self.btn_mark_read = QPushButton("Marcar como lido")
        self.btn_mark_read.clicked.connect(self._on_mark_read)
        self.btn_mark_read.setEnabled(False)
        self.btn_fav = QPushButton("Favoritar")
        self.btn_fav.clicked.connect(self._on_toggle_favorite)
        self.btn_fav.setEnabled(False)
        self.btn_search_tg = QPushButton("Buscar no Telegram")
        self.btn_search_tg.setToolTip("Buscar continuação/volumes desta série no Telegram")
        self.btn_search_tg.clicked.connect(self._on_search_in_telegram)
        self.btn_search_tg.setEnabled(False)
        self.btn_track_folder = QPushButton("Acompanhar pasta")
        self.btn_track_folder.setToolTip("Adiciona a pasta deste arquivo à aba 'Em Andamento' e sincroniza no database")
        self.btn_track_folder.clicked.connect(self._on_track_folder)
        self.btn_track_folder.setEnabled(False)
        self.btn_calibre_book = QPushButton("Sortear Livro (Calibre)")
        self.btn_calibre_book.setToolTip("Sorteia um livro aleatório da biblioteca Calibre")
        self.btn_calibre_book.clicked.connect(self._on_pick_calibre_book)

        for btn in (
            self.btn_pick,
            self.btn_calibre_book,
            self.btn_open_folder,
            self.btn_mark_read,
            self.btn_fav,
            self.btn_track_folder,
            self.btn_search_tg,
        ):
            actions_layout.addWidget(btn)
        actions_layout.addStretch()
        picker_layout.addLayout(actions_layout)

        # Área central dividida: Log | Prévia | Histórico
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Painel de Log
        log_group = QGroupBox("Log de Execução")
        log_layout = QVBoxLayout(log_group)
        log_controls = QHBoxLayout()
        log_controls.addWidget(QLabel("Tamanho da fonte:"))
        btn_font_down = QPushButton("-")
        btn_font_down.setObjectName("miniButton")
        btn_font_down.setFixedSize(30, 26)
        btn_font_down.clicked.connect(lambda: self._adjust_log_font(-1))
        self.log_font_label = QLabel(f"{self._log_font_size}pt")
        btn_font_up = QPushButton("+")
        btn_font_up.setObjectName("miniButton")
        btn_font_up.setFixedSize(30, 26)
        btn_font_up.clicked.connect(lambda: self._adjust_log_font(1))
        btn_clear_log = QPushButton("Limpar log")
        btn_clear_log.clicked.connect(lambda: self.log_box.clear())
        log_controls.addWidget(btn_font_down)
        log_controls.addWidget(self.log_font_label)
        log_controls.addWidget(btn_font_up)
        log_controls.addStretch()
        log_controls.addWidget(btn_clear_log)
        log_layout.addLayout(log_controls)

        self.selected_label = QLabel("Nenhum arquivo selecionado.")
        self.selected_label.setWordWrap(True)
        log_layout.addWidget(self.selected_label)
        self.origin_label = QLabel("")
        self.origin_label.setObjectName("originBadge")
        self.origin_label.setWordWrap(True)
        self.origin_label.hide()
        log_layout.addWidget(self.origin_label)

        self.log_box = QTextEdit()
        self.log_box.setObjectName("logOutput")
        self.log_box.setReadOnly(True)
        self._apply_log_font()
        log_layout.addWidget(self.log_box, stretch=1)
        splitter.addWidget(log_group)

        # Painel de Prévia
        preview_group = QGroupBox("Prévia")
        preview_layout = QVBoxLayout(preview_group)
        self.preview_label = QLabel("Nenhum arquivo selecionado")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumSize(240, 260)
        preview_layout.addWidget(self.preview_label, stretch=1)
        self.preview_caption = QLabel("")
        self.preview_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_caption.setWordWrap(True)
        preview_layout.addWidget(self.preview_caption)
        splitter.addWidget(preview_group)

        # Painel de Histórico categorizado (Quadrinhos, Filmes, Livros, Outros)
        self.history_panel = HistoryPanel(
            get_history=self.db.finder.get_history,
            get_limit=self._get_history_limit,
            on_open=self._open_and_select,
            on_mark_read=self._mark_path_read,
            on_toggle_fav=self._toggle_path_fav,
            on_track_folder=lambda p: self._track_folder_path(str(Path(p).parent)),
            parent=self,
        )
        splitter.addWidget(self.history_panel)

        splitter.setSizes([420, 300, 380])
        picker_layout.addWidget(splitter, stretch=1)

        # Monta todas as abas internas do Media Finder
        self.favorites_panel = FavoritesPanel(
            self.library, on_open=self._open_and_select, parent=self
        )
        self.search_panel = InstantSearchPanel(
            self.library, on_open=self._open_and_select, db=self.db, parent=self
        )
        self.presets_panel = PresetsPanel(
            self.library,
            get_current_config=self._current_config,
            apply_config=self._apply_preset_config,
            parent=self,
        )
        self.progress_panel = ProgressPanel(
            self.library, get_folders=self._folder_list, parent=self
        )
        self.stats_panel = StatsPanel(self.library, parent=self)
        self.settings_panel = AdvancedSettingsPanel(
            get_config=self._current_config,
            on_save=self._on_settings_saved,
            parent=self,
        )

        self.reading_panel = ReadingListPanel(self.db)
        self.reading_panel.search_in_telegram_requested.connect(
            self.search_in_telegram_requested.emit
        )
        self.tabs.addTab(picker_page, "Sortear")
        self.tabs.addTab(self.reading_panel, "Em Andamento")
        self.tabs.addTab(self.favorites_panel, "Favoritos")
        self.tabs.addTab(self.search_panel, "Busca Rápida")
        self.tabs.addTab(self.presets_panel, "Presets")
        self.tabs.addTab(self.progress_panel, "Progresso")
        self.tabs.addTab(self.stats_panel, "Estatísticas")
        self.tabs.addTab(self.settings_panel, "Configurações")
        self.tabs.currentChanged.connect(self._on_tab_changed)

        root_layout.addWidget(self.tabs, stretch=1)

    # ---------- Configuração e Log ----------

    def _apply_log_font(self) -> None:
        font = self.log_box.font()
        font.setPointSize(self._log_font_size)
        self.log_box.setFont(font)
        self.log_font_label.setText(f"{self._log_font_size}pt")

    def _adjust_log_font(self, delta: int) -> None:
        self._log_font_size = max(8, min(24, self._log_font_size + delta))
        self._apply_log_font()

    def _append_log(self, message: str, level: str = "info") -> None:
        colors = {
            "info": "#d0d7de" if self._is_dark_theme else "#24292f",
            "success": "#2ecc71",
            "warning": "#f39c12",
            "error": "#e74c3c",
        }
        color = colors.get(level, colors["info"])
        ts = datetime.now().strftime("%H:%M:%S")
        escaped = (
            message.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("\n", "<br>")
        )
        self.log_box.append(f'<span style="color:{color}">[{ts}] {escaped}</span>')

    def _set_status(self, text: str, level: str = "success") -> None:
        self.status_changed.emit(text, level)

    def _load_state(self) -> None:
        cfg = self.config_manager.load_config()
        self._apply_config_to_ui(cfg)
        folders = cfg.get("folders") or []
        self._append_log(f"Configuração carregada: {len(folders)} pasta(s).", "success")
        self._refresh_history()

    def _apply_config_to_ui(self, cfg: Dict[str, Any]) -> None:
        folders = cfg.get("folders") or []
        self.folders_list.clear()
        for folder in folders:
            self.folders_list.addItem(str(folder))
        self.exclude_edit.setText(str(cfg.get("exclude_prefix", "L_,W_")))
        kw = _parse_keywords(cfg.get("keywords", ""))
        self.keywords_edit.setText(", ".join(kw))
        self.match_all_chk.setChecked(bool(cfg.get("keywords_match_all", False)))
        exts = _parse_extensions(cfg.get("ignored_extensions", []))
        self.ignore_ext_edit.setText(",".join(exts))
        idx = self.mode_combo.findData("sequential" if cfg.get("use_sequence", True) else "random")
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)

    def _current_config(self) -> Dict[str, Any]:
        cfg = dict(self.config_manager.load_config())
        cfg["folders"] = self._folder_list()
        cfg["exclude_prefix"] = self.exclude_edit.text().strip()
        cfg["keywords"] = self.keywords_edit.text().strip()
        cfg["keywords_match_all"] = self.match_all_chk.isChecked()
        cfg["ignored_extensions"] = _parse_extensions(self.ignore_ext_edit.text())
        cfg["use_sequence"] = self.mode_combo.currentData() == "sequential"
        if not cfg.get("calibre_library_path"):
            cfg["calibre_library_path"] = str(
                self.db.finder.get_setting("calibre_library_path", "") or ""
            )
        return cfg

    def _save_current_config(self) -> Dict[str, Any]:
        cfg = self._current_config()
        self.config_manager.save_config(cfg)
        return cfg

    def _folder_list(self) -> List[str]:
        return [self.folders_list.item(i).text() for i in range(self.folders_list.count())]

    # ---------- Abas e Configurações ----------

    def _on_tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is self.favorites_panel:
            self.favorites_panel.refresh()
        elif widget is self.search_panel:
            self.search_panel.refresh()
        elif widget is self.presets_panel:
            self.presets_panel.refresh()
        elif widget is self.progress_panel:
            self.progress_panel.refresh()
        elif widget is self.stats_panel:
            self.stats_panel.refresh()
        elif widget is self.settings_panel:
            self.settings_panel.load_from_config(self._current_config())

    def _on_settings_saved(self, updated: Dict[str, Any]) -> None:
        self.config_manager.save_config(updated)
        self._apply_config_to_ui(updated)
        self._refresh_history()
        self._append_log("Configurações avançadas salvas.", "success")
        self._set_status("Configurações salvas", "success")

    def _apply_preset_config(self, preset_cfg: Dict[str, Any]) -> None:
        merged = self._current_config()
        merged.update(preset_cfg)
        self.config_manager.save_config(merged)
        self._apply_config_to_ui(merged)
        self._append_log("Preset aplicado.", "success")

    def _open_advanced_settings(self) -> None:
        self.tabs.setCurrentWidget(self.settings_panel)

    def set_dark_theme_flag(self, is_dark: bool) -> None:
        self._is_dark_theme = is_dark

    # ---------- Pastas ----------

    def add_folder_path(self, folder: str) -> None:
        """Adiciona programaticamente uma pasta (ex.: vindo do módulo Telegram)."""
        existing = set(self._folder_list())
        if folder and folder not in existing:
            self.folders_list.addItem(folder)
            self._save_current_config()
            self._append_log(f"Pasta adicionada: {folder}", "info")

    def _add_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Selecionar pasta de mídia")
        if selected:
            self.add_folder_path(selected)

    def _remove_folder(self) -> None:
        row = self.folders_list.currentRow()
        if row >= 0:
            removed = self.folders_list.takeItem(row).text()
            self._save_current_config()
            self._append_log(f"Pasta removida: {removed}", "warning")

    def _clear_folders(self) -> None:
        if self.folders_list.count() == 0:
            return
        reply = QMessageBox.question(
            self,
            "Limpar pastas",
            "Remover todas as pastas da lista?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.folders_list.clear()
            self._save_current_config()
            self._append_log("Lista de pastas limpa.", "warning")

    # ---------- Seleção e Animação ----------

    def _on_spinner_frame(self) -> None:
        if self._spinning_movie is not None:
            self.btn_roulette.setIcon(QIcon(self._spinning_movie.currentPixmap()))

    def _set_busy(self, busy: bool) -> None:
        self.btn_pick.setEnabled(not busy)
        self.btn_roulette.setEnabled(not busy)
        if busy:
            self._set_status("Buscando arquivo...", "info")
            if self._spinning_movie is not None:
                self._spinning_movie.start()
        else:
            if self._spinning_movie is not None:
                self._spinning_movie.stop()
            if self._roulette_icon is not None:
                self.btn_roulette.setIcon(self._roulette_icon)

    def _on_pick(self) -> None:
        folders = self._folder_list()
        if not folders:
            QMessageBox.information(self, "Media Finder", "Adicione ao menos uma pasta de mídia.")
            return
        cfg = self._save_current_config()
        keywords = _parse_keywords(cfg.get("keywords", ""))
        ignored_ext = _parse_extensions(cfg.get("ignored_extensions", []))
        use_sequence = bool(cfg.get("use_sequence", True))

        self._set_busy(True)
        mode_label = "sequencial" if use_sequence else "aleatório"
        self._append_log(f"Buscando arquivo ({mode_label}) em {len(folders)} pasta(s)...", "info")

        self._worker = PickWorker(
            folders=folders,
            use_sequence=use_sequence,
            keywords=keywords,
            keywords_match_all=bool(cfg.get("keywords_match_all", False)),
            exclude_prefix=str(cfg.get("exclude_prefix", "")),
            ignored_extensions=ignored_ext,
            process_zip=bool(cfg.get("process_zip", True)),
            use_cache=bool(cfg.get("use_cache", True)),
            check_accessibility=bool(cfg.get("enable_cloud_hydration", False)),
            db=self.db,
            parent=self,
        )
        self._worker.finished_pick.connect(self._on_pick_done)
        self._worker.failed_pick.connect(self._on_pick_failed)
        self._worker.start()

    def _on_pick_done(self, result: Optional[Dict[str, Any]], message: str) -> None:
        self._set_busy(False)
        if message:
            self._append_log(message, "info" if result else "warning")
        if not result or not isinstance(result, dict) or not result.get("file_path"):
            self.selected_label.setText("Nenhum arquivo encontrado.")
            self._set_status("Nenhum arquivo encontrado", "warning")
            return

        chosen = str(result["file_path"])
        self._current_result = result
        cfg = self.config_manager.load_config()
        try:
            limit = max(1, min(50, int(cfg.get("history_limit", 30))))
        except (TypeError, ValueError):
            limit = 30

        self._set_current_file(chosen)
        self.db.finder.add_history(chosen, limit=limit * 4)
        self.library.record_file_opened(chosen)
        self._refresh_history()
        self._append_log(f"Selecionado: {chosen}", "success")
        self._set_status("Pronto", "success")

        if cfg.get("open_file", False) and Path(chosen).exists():
            open_path_default(chosen)
        if cfg.get("open_folder", False):
            target = str(result.get("zip_path") or chosen)
            open_folder(target)

    def _on_pick_failed(self, error: str) -> None:
        self._set_busy(False)
        self._append_log(f"Erro na busca: {error}", "error")
        self._set_status("Erro na busca", "error")

    # ---------- Arquivo atual e Prévia ----------

    def _open_and_select(self, path: str) -> None:
        self._set_current_file(path)
        if Path(path).exists():
            open_path_default(path)
            self.library.record_file_opened(path)

    def open_file_from_telegram(self, path: str) -> None:
        """Seleciona e exibe prévia de um arquivo enviado pelo módulo Telegram/Biblioteca."""
        self._set_current_file(path)
        self._append_log(f"Aberto via integração: {path}", "info")

    def _on_search_in_telegram(self) -> None:
        if not self._current_file:
            return
        query = get_collection_search_query(self._current_file)
        if query:
            self._append_log(f"Buscando continuação no Telegram: '{query}'", "info")
            self.search_in_telegram_requested.emit(query)

    def _find_calibre_library_name(self, file_path: str) -> Optional[str]:
        norm_fp = str(file_path).replace("\\", "/").lower()
        raw_libs = self.db.finder.get_setting("calibre_libraries", [])
        if isinstance(raw_libs, list):
            for entry in raw_libs:
                if isinstance(entry, dict) and entry.get("path"):
                    lp = str(entry["path"]).replace("\\", "/").rstrip("/").lower()
                    if lp and norm_fp.startswith(lp + "/"):
                        return str(entry.get("name") or Path(str(entry["path"])).name)
        def_path = str(self.db.finder.get_setting("calibre_library_path", "") or "").strip()
        if def_path:
            lp = def_path.replace("\\", "/").rstrip("/").lower()
            if lp and norm_fp.startswith(lp + "/"):
                return Path(def_path).name
        return None

    def _set_current_file(self, path: str) -> None:
        self._current_file = path
        cal_name = self._find_calibre_library_name(path)
        if cal_name:
            self.selected_label.setText(f"Selecionado ({cal_name}): {path}")
            self.origin_label.setText(f"Biblioteca Calibre: {cal_name}")
            self.origin_label.show()
        else:
            self.selected_label.setText(f"Selecionado: {path}")
        if hasattr(self, "btn_mark_read"):
            self.btn_mark_read.setText(
                "Marcar como assistido"
                if detect_media_type(Path(path)) == "movie"
                else "Marcar como lido"
            )
        for btn in (
            self.btn_open_folder,
            self.btn_mark_read,
            self.btn_fav,
            self.btn_track_folder,
            self.btn_search_tg,
        ):
            btn.setEnabled(True)
        origin = get_telegram_origin_for_file(self.db, path)
        if origin is not None:
            ch = origin.get("channel_name", "Telegram")
            dt = str(origin.get("processed_at") or "")[:10]
            self.origin_label.setText(f"Origem: Telegram — {ch}" + (f" ({dt})" if dt else ""))
            self.origin_label.show()
        else:
            self.origin_label.hide()
        self._start_preview(path)

    def _start_preview(self, path: str) -> None:
        self.preview_label.setPixmap(QPixmap())
        self.preview_label.setText("Carregando prévia...")
        self.preview_caption.setText("")

        cfg = self.config_manager.load_config()
        tmdb_key = cfg.get("tmdb_api_key") or os.environ.get("TMDB_API_KEY")
        self._preview_worker = PreviewWorker(
            file_path=path,
            tmdb_api_key=str(tmdb_key) if tmdb_key else None,
            db=self.db,
            parent=self,
        )
        self._preview_worker.preview_ready.connect(self._on_preview_ready)
        self._preview_worker.start()

    def _on_preview_ready(self, path: str, pixmap: Optional[QPixmap], caption: str) -> None:
        if path != self._current_file:
            return
        if pixmap is not None and not pixmap.isNull():
            target_size = self.preview_label.size()
            if target_size.width() < 100 or target_size.height() < 100:
                target_size = QSize(240, 320)
            self.preview_label.setPixmap(
                pixmap.scaled(
                    target_size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.preview_caption.setText(caption)
        else:
            self.preview_label.setPixmap(QPixmap())
            self.preview_label.setText(caption or Path(path).name)
            self.preview_caption.setText("")

    # ---------- Histórico categorizado ----------

    def _get_history_limit(self) -> int:
        cfg = self.config_manager.load_config()
        try:
            return max(1, min(50, int(cfg.get("history_limit", 30))))
        except (TypeError, ValueError):
            return 30

    def _refresh_history(self) -> None:
        self.history_panel.refresh()

    # ---------- Ações ----------

    def _on_pick_calibre_book(self) -> None:
        cfg = self.config_manager.load_config()
        libs: List[Dict[str, str]] = []
        raw_libs = self.db.finder.get_setting("calibre_libraries", [])
        if isinstance(raw_libs, list):
            for entry in raw_libs:
                if isinstance(entry, dict) and entry.get("path"):
                    libs.append(
                        {
                            "name": str(entry.get("name") or Path(entry["path"]).name),
                            "path": str(entry["path"]).strip(),
                        }
                    )
        default_lib = str(
            cfg.get("calibre_library_path")
            or self.db.finder.get_setting("calibre_library_path", "")
            or ""
        ).strip()
        if default_lib and not any(
            it["path"].replace("\\", "/").lower() == default_lib.replace("\\", "/").lower()
            for it in libs
        ):
            libs.append({"name": Path(default_lib).name, "path": default_lib})

        if not libs:
            QMessageBox.information(
                self,
                "Biblioteca Calibre",
                "Cadastre ao menos uma biblioteca na aba Calibre.",
            )
            return
        keywords = _parse_keywords(self.keywords_edit.text())
        book = pick_random_calibre_book_from_libraries(libs, keywords=keywords or None)
        if not book:
            self._append_log("Nenhum livro encontrado nas bibliotecas Calibre.", "warning")
            self._set_status("Nenhum livro encontrado", "warning")
            return
        meta = f"{book['title']} — {book['author']}"
        if book.get("series"):
            meta += f" ({book['series']} #{book.get('series_index')})"
        lib_label = str(book.get("library_name") or "Calibre")
        self._current_file = book["file_path"]
        self.selected_label.setText(f"Livro ({lib_label}): {meta}")
        self.origin_label.setText(f"Formato: {book.get('format') or '?'} | Calibre: {lib_label}")
        self.origin_label.show()
        for btn in (self.btn_open_folder, self.btn_mark_read, self.btn_fav, self.btn_search_tg):
            btn.setEnabled(True)
        try:
            limit = max(1, min(50, int(cfg.get("history_limit", 30))))
        except (TypeError, ValueError):
            limit = 30
        self.db.finder.add_history(book["file_path"], limit=limit * 4)
        self.library.record_file_opened(book["file_path"])
        self._refresh_history()
        cover = book.get("cover_path")
        if cover and Path(cover).exists():
            self._on_preview_ready(book["file_path"], QPixmap(cover), meta)
        else:
            self._on_preview_ready(book["file_path"], None, meta)
        self._append_log(f"Livro sorteado (Calibre — {lib_label}): {meta}", "success")
        self._set_status("Pronto", "success")

    def _track_folder_path(self, folder: str) -> None:
        self.reading_panel.add_folder_path(folder)
        self.tabs.setCurrentWidget(self.reading_panel)
        self._append_log(f"Pasta adicionada em 'Em Andamento': {folder}", "success")

    def _on_track_folder(self) -> None:
        if not self._current_file:
            return
        self._track_folder_path(str(Path(self._current_file).parent))

    def _on_open_folder(self) -> None:
        if self._current_file:
            target = (
                str(self._current_result["zip_path"])
                if self._current_result and self._current_result.get("zip_path")
                else self._current_file
            )
            open_folder(target)

    def _mark_path_read(self, path: str) -> None:
        outcome = mark_item_consumed(self.db, path)
        if self._current_file and self._current_file == path:
            self._current_file = outcome.final_path
            if outcome.renamed:
                self._set_current_file(outcome.final_path)
        for msg in outcome.messages:
            self._append_log(msg, "success")
        for warn in outcome.warnings:
            self._append_log(warn, "warning")
        self._refresh_history()
        status_txt = "Marcado como assistido" if outcome.media_type == "movie" else "Marcado como lido"
        self._set_status(status_txt, "success")

    def _toggle_path_fav(self, path: str) -> None:
        added = self.library.toggle_favorite(path)
        status = "adicionado aos" if added else "removido dos"
        self._append_log(f"{Path(path).name} {status} favoritos.", "success")

    def _on_mark_read(self) -> None:
        if self._current_file:
            self._mark_path_read(self._current_file)

    def _on_toggle_favorite(self) -> None:
        if self._current_file:
            self._toggle_path_fav(self._current_file)
