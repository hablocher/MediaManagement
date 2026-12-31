"""Aba PyQt6 principal do Media Finder com paridade funcional da GUI original."""

from __future__ import annotations

import os
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QAction, QIcon, QMovie, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from media_management.database import UnifiedDatabase
from media_management.finder.archive_extractor import ArchiveExtractor
from media_management.calibre.picker import pick_random_calibre_book
from media_management.finder.config_manager import ConfigManager
from media_management.finder.file_picker import open_folder, pick_random_file_with_zip_support
from media_management.finder.library_service import LibraryService
from media_management.finder.sequential_selector import select_file_with_sequence_logic
from media_management.integrations.pipeline import (
    get_collection_search_query,
    get_telegram_origin_for_file,
)
from media_management.paths import get_assets_dir
from media_management.plugins.base import detect_media_type

from .helpers import open_path_default, parse_csv_list
from .panels import (
    AdvancedSettingsPanel,
    FavoritesPanel,
    InstantSearchPanel,
    PresetsPanel,
    ProgressPanel,
    StatsPanel,
)

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


def _pil_to_qpixmap(pil_image) -> QPixmap:
    """Converte uma imagem PIL para QPixmap sem dependências extras."""
    buf = BytesIO()
    img = pil_image.convert("RGB") if pil_image.mode not in ("RGB", "RGBA") else pil_image
    img.save(buf, format="PNG")
    pixmap = QPixmap()
    pixmap.loadFromData(buf.getvalue(), "PNG")
    return pixmap


def _parse_keywords(raw: Any) -> List[str]:
    return parse_csv_list(raw)


def _parse_extensions(raw: Any) -> List[str]:
    return parse_csv_list(raw, strip_leading_dot=True)


class _PickWorker(QThread):
    """Executa a seleção de arquivo em background sem travar a UI."""

    finished_pick = pyqtSignal(object, str)  # (resultado_dict | None, mensagem_log)
    failed_pick = pyqtSignal(str)

    def __init__(
        self,
        folders: List[str],
        use_sequence: bool,
        keywords: List[str],
        keywords_match_all: bool,
        exclude_prefix: str,
        ignored_extensions: List[str],
        process_zip: bool,
        use_cache: bool,
        check_accessibility: bool,
        db: Optional[UnifiedDatabase] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.folders = folders
        self.use_sequence = use_sequence
        self.keywords = keywords
        self.keywords_match_all = keywords_match_all
        self.exclude_prefix = exclude_prefix
        self.ignored_extensions = ignored_extensions
        self.process_zip = process_zip
        self.use_cache = use_cache
        self.check_accessibility = check_accessibility
        self.db = db

    def run(self) -> None:
        try:
            logs: List[str] = []
            if self.use_sequence:
                result, info = select_file_with_sequence_logic(
                    self.folders,
                    exclude_prefix=self.exclude_prefix,
                    use_sequence=True,
                    keywords=self.keywords or None,
                    keywords_match_all=self.keywords_match_all,
                    process_zip=self.process_zip,
                    use_cache=self.use_cache,
                    ignored_extensions=self.ignored_extensions or None,
                )
                if info.get("sequence_detected"):
                    logs.append(
                        f"Sequência detectada em {info.get('folder') or 'pasta'} "
                        f"(método: {info.get('method', 'sequence')})."
                    )
                else:
                    logs.append("Nenhuma sequência pendente; seleção aleatória aplicada.")
                self.finished_pick.emit(result, "\n".join(logs))
                return

            # Caminho rápido via SQLite (ORDER BY RANDOM() LIMIT 1) quando cache está ativo
            if self.use_cache and self.db is not None and not self.check_accessibility and not self.process_zip:
                prefixes = [p.strip() for p in self.exclude_prefix.split(",") if p.strip()]
                fast_hit = self.db.finder.pick_random_cached_file(
                    keywords=self.keywords or None,
                    keywords_match_all=self.keywords_match_all,
                    exclude_prefixes=prefixes,
                    ignored_extensions=self.ignored_extensions or None,
                )
                if fast_hit and Path(fast_hit).exists():
                    self.finished_pick.emit(
                        {
                            "file_path": fast_hit,
                            "is_from_zip": False,
                            "zip_path": None,
                            "file_in_zip": None,
                            "temp_dir": None,
                        },
                        "Seleção aleatória instantânea (índice SQLite).",
                    )
                    return

            result = pick_random_file_with_zip_support(
                self.folders,
                exclude_prefix=self.exclude_prefix,
                check_accessibility=self.check_accessibility,
                keywords=self.keywords or None,
                keywords_match_all=self.keywords_match_all,
                process_zip=self.process_zip,
                use_cache=self.use_cache,
                ignored_extensions=self.ignored_extensions or None,
            )
            self.finished_pick.emit(result, "Seleção aleatória concluída.")
        except ValueError as exc:
            self.finished_pick.emit(None, str(exc))
        except Exception as exc:  # pragma: no cover - proteção de thread de UI
            self.failed_pick.emit(str(exc))


class _PreviewWorker(QThread):
    """Extrai prévia (imagem, PDF, CBZ/CBR/ZIP/RAR, vídeo/TMDb) em background."""

    preview_ready = pyqtSignal(str, object, str)  # (path, QPixmap | None, legenda)

    def __init__(
        self,
        file_path: str,
        tmdb_api_key: Optional[str],
        db: UnifiedDatabase,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.file_path = file_path
        self.tmdb_api_key = tmdb_api_key
        self.db = db

    def run(self) -> None:
        path = Path(self.file_path)
        if not path.exists():
            self.preview_ready.emit(self.file_path, None, f"Arquivo inacessível:\n{path.name}")
            return
        # Para livros do Calibre (ou pastas com cover.jpg), prioriza a capa real
        # em vez de extrair a primeira imagem interna de um EPUB/ZIP.
        sibling_cover = path.parent / "cover.jpg"
        if path.suffix.lower() in {".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"} and sibling_cover.exists():
            pixmap = QPixmap(str(sibling_cover))
            if not pixmap.isNull():
                self.preview_ready.emit(self.file_path, pixmap, "")
                return
        ext = path.suffix.lower()
        if ext in _IMAGE_EXTS:
            pixmap = QPixmap(self.file_path)
            if not pixmap.isNull():
                self.preview_ready.emit(self.file_path, pixmap, "")
                return
        try:
            extractor = ArchiveExtractor(tmdb_api_key=self.tmdb_api_key, db=self.db.finder)
            pil_img, count, status = extractor.extract_first_image_from_file(self.file_path)
            if pil_img is not None:
                pixmap = _pil_to_qpixmap(pil_img)
                caption = ""
                if count:
                    caption = f"{path.name} ({count})"
                self.preview_ready.emit(self.file_path, pixmap, caption)
                return
            msg = status or path.name
            self.preview_ready.emit(self.file_path, None, msg)
        except Exception as exc:  # pragma: no cover - proteção de prévia
            self.preview_ready.emit(self.file_path, None, f"{path.name}\n({exc})")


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
        self._worker: Optional[_PickWorker] = None
        self._preview_worker: Optional[_PreviewWorker] = None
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
        self.btn_calibre_book = QPushButton("Sortear Livro (Calibre)")
        self.btn_calibre_book.setToolTip("Sorteia um livro aleatório da biblioteca Calibre")
        self.btn_calibre_book.clicked.connect(self._on_pick_calibre_book)

        for btn in (
            self.btn_pick,
            self.btn_calibre_book,
            self.btn_open_folder,
            self.btn_mark_read,
            self.btn_fav,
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
        history_group = QGroupBox("Histórico")
        history_layout = QVBoxLayout(history_group)
        hist_filter_row = QHBoxLayout()
        hist_filter_row.addWidget(QLabel("Categoria:"))
        self.history_cat_combo = QComboBox()
        for label, key in (
            ("Todos", "all"),
            ("Quadrinhos", "comic"),
            ("Filmes", "movie"),
            ("Livros", "book"),
            ("Outros", "other"),
        ):
            self.history_cat_combo.addItem(label, key)
        self.history_cat_combo.currentIndexChanged.connect(self._refresh_history)
        hist_filter_row.addWidget(self.history_cat_combo, stretch=1)
        history_layout.addLayout(hist_filter_row)

        self.history_scroll = QScrollArea()
        self.history_scroll.setWidgetResizable(True)
        self.history_container = QWidget()
        self.history_items_layout = QVBoxLayout(self.history_container)
        self.history_items_layout.setContentsMargins(4, 4, 4, 4)
        self.history_items_layout.setSpacing(4)
        self.history_items_layout.addStretch()
        self.history_scroll.setWidget(self.history_container)
        history_layout.addWidget(self.history_scroll, stretch=1)
        splitter.addWidget(history_group)

        splitter.setSizes([420, 300, 380])
        picker_layout.addWidget(splitter, stretch=1)

        # Monta todas as abas internas do Media Finder
        self.favorites_panel = FavoritesPanel(
            self.library, on_open=self._open_and_select, parent=self
        )
        self.search_panel = InstantSearchPanel(
            self.library, on_open=self._open_and_select, parent=self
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

        self.tabs.addTab(picker_page, "Sortear")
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

        self._worker = _PickWorker(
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

    def _set_current_file(self, path: str) -> None:
        self._current_file = path
        self.selected_label.setText(f"Selecionado: {path}")
        for btn in (
            self.btn_open_folder,
            self.btn_mark_read,
            self.btn_fav,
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
        self._preview_worker = _PreviewWorker(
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

    # ---------- Histórico categorizado com menu "..." ----------

    def _refresh_history(self) -> None:
        while self.history_items_layout.count():
            item = self.history_items_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        cfg = self.config_manager.load_config()
        try:
            limit = max(1, min(50, int(cfg.get("history_limit", 30))))
        except (TypeError, ValueError):
            limit = 30

        history = self.db.finder.get_history(limit=limit * 4)
        categories = [
            ("comic", "Quadrinhos"),
            ("movie", "Filmes"),
            ("book", "Livros"),
            ("other", "Outros"),
        ]
        grouped: Dict[str, List[str]] = {k: [] for k, _ in categories}
        for file_path in history:
            cat_key = detect_media_type(Path(file_path))
            if len(grouped[cat_key]) < limit:
                grouped[cat_key].append(file_path)

        total_shown = sum(len(v) for v in grouped.values())
        # Atualiza contagens no seletor sem disparar recursão
        selected_key = str(self.history_cat_combo.currentData() or "all")
        self.history_cat_combo.blockSignals(True)
        self.history_cat_combo.setItemText(0, f"Todos ({total_shown})")
        for idx_cat, (key, label) in enumerate(categories, start=1):
            self.history_cat_combo.setItemText(idx_cat, f"{label} ({len(grouped[key])})")
        self.history_cat_combo.blockSignals(False)

        to_render = (
            [(k, lbl) for k, lbl in categories if grouped[k]]
            if selected_key == "all"
            else [(k, lbl) for k, lbl in categories if k == selected_key]
        )
        if not any(grouped[k] for k, _ in to_render):
            empty_lbl = QLabel("Nenhum item nesta categoria.")
            empty_lbl.setObjectName("pageSubtitle")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.history_items_layout.addWidget(empty_lbl)
            self.history_items_layout.addStretch()
            return

        for key, label in to_render:
            items_in_cat = grouped[key]
            if not items_in_cat:
                continue
            header = QLabel(f"{label} ({len(items_in_cat)})")
            header.setObjectName("sectionHeader")
            self.history_items_layout.addWidget(header)

            for idx, file_path in enumerate(items_in_cat, start=1):
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(0, 0, 0, 0)
                row_layout.setSpacing(4)

                name = Path(file_path).name
                display = name if len(name) <= 44 else name[:41] + "..."
                btn_item = QPushButton(f"{idx}. {display.replace('&', '&&')}")
                btn_item.setToolTip(file_path)
                btn_item.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                btn_item.clicked.connect(lambda _chk=False, p=file_path: self._open_and_select(p))
                row_layout.addWidget(btn_item, stretch=1)

                btn_menu = QToolButton()
                btn_menu.setText("...")
                btn_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                menu = QMenu(btn_menu)

                act_open = QAction("Abrir arquivo", menu)
                act_open.triggered.connect(lambda _chk=False, p=file_path: self._open_and_select(p))
                menu.addAction(act_open)

                act_folder = QAction("Abrir pasta", menu)
                act_folder.triggered.connect(lambda _chk=False, p=file_path: open_folder(p))
                menu.addAction(act_folder)

                act_read = QAction("Marcar como lido", menu)
                act_read.triggered.connect(lambda _chk=False, p=file_path: self._mark_path_read(p))
                menu.addAction(act_read)

                act_fav = QAction("Favoritar / Desfavoritar", menu)
                act_fav.triggered.connect(lambda _chk=False, p=file_path: self._toggle_path_fav(p))
                menu.addAction(act_fav)

                act_copy = QAction("Copiar caminho", menu)
                act_copy.triggered.connect(
                    lambda _chk=False, p=file_path: QApplication.clipboard().setText(p)
                )
                menu.addAction(act_copy)

                btn_menu.setMenu(menu)
                row_layout.addWidget(btn_menu)
                self.history_items_layout.addWidget(row)

        self.history_items_layout.addStretch()

    # ---------- Ações ----------

    def _on_pick_calibre_book(self) -> None:
        cfg = self.config_manager.load_config()
        lib_path = str(
            cfg.get("calibre_library_path")
            or self.db.finder.get_setting("calibre_library_path", "")
            or ""
        ).strip()
        if not lib_path:
            QMessageBox.information(
                self,
                "Biblioteca Calibre",
                "Defina a pasta da biblioteca Calibre em Media Finder → Configurações.",
            )
            return
        keywords = _parse_keywords(self.keywords_edit.text())
        book = pick_random_calibre_book(lib_path, keywords=keywords or None)
        if not book:
            self._append_log("Nenhum livro encontrado na biblioteca Calibre.", "warning")
            self._set_status("Nenhum livro encontrado", "warning")
            return
        meta = f"{book['title']} — {book['author']}"
        if book.get("series"):
            meta += f" ({book['series']} #{book.get('series_index')})"
        self._current_file = book["file_path"]
        self.selected_label.setText(f"Livro (Calibre): {meta}")
        self.origin_label.setText(f"Formato: {book.get('format') or '?'} | Calibre")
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
        self._append_log(f"Livro sorteado (Calibre): {meta}", "success")
        self._set_status("Pronto", "success")

    def _on_open_folder(self) -> None:
        if self._current_file:
            target = (
                str(self._current_result["zip_path"])
                if self._current_result and self._current_result.get("zip_path")
                else self._current_file
            )
            open_folder(target)

    def _mark_path_read(self, path: str) -> None:
        self.library.mark_file_read(path)
        self._append_log(f"Marcado como lido: {Path(path).name}", "success")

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
