"""Painéis reutilizáveis (QWidget) das seções do Media Finder para uso em abas e diálogos."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from media_management.finder.file_picker import open_folder
from media_management.finder.library_service import LibraryService


class AdvancedSettingsPanel(QWidget):
    """Painel de opções avançadas do Media Finder."""

    def __init__(
        self,
        get_config: Callable[[], Dict[str, Any]],
        on_save: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._get_config = get_config
        self._on_save = on_save
        self._build_ui()
        self.load_from_config(get_config())

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(8)

        row_prefix = QHBoxLayout()
        row_prefix.addWidget(QLabel("Prefixos a excluir:"))
        self.exclude_prefix_edit = QLineEdit()
        self.exclude_prefix_edit.setPlaceholderText("ex.: L_,W_")
        row_prefix.addWidget(self.exclude_prefix_edit, stretch=1)
        layout.addLayout(row_prefix)

        hint_prefix = QLabel(
            "Separados por vírgula. Pastas iniciadas com '.' são ignoradas automaticamente."
        )
        hint_prefix.setObjectName("pageSubtitle")
        layout.addWidget(hint_prefix)

        row_hist = QHBoxLayout()
        row_hist.addWidget(QLabel("Limite do histórico por categoria (1–50):"))
        self.history_limit_spin = QSpinBox()
        self.history_limit_spin.setRange(1, 50)
        row_hist.addWidget(self.history_limit_spin)
        row_hist.addStretch()
        layout.addLayout(row_hist)

        layout.addWidget(QLabel("Palavras-chave (separadas por vírgula):"))
        self.keywords_edit = QLineEdit()
        self.keywords_edit.setPlaceholderText("ex.: batman, 2024")
        layout.addWidget(self.keywords_edit)

        self.keywords_match_all_chk = QCheckBox("Exigir TODAS as palavras-chave (AND)")
        layout.addWidget(self.keywords_match_all_chk)

        layout.addWidget(QLabel("Ignorar extensões (separadas por vírgula):"))
        self.ignored_ext_edit = QLineEdit()
        self.ignored_ext_edit.setPlaceholderText("ex.: srt,sub,txt,nfo,jpg")
        layout.addWidget(self.ignored_ext_edit)

        layout.addWidget(QLabel("Pastas ignoradas (uma por linha):"))
        self.ignored_folders_edit = QPlainTextEdit()
        self.ignored_folders_edit.setMaximumHeight(95)
        layout.addWidget(self.ignored_folders_edit)

        layout.addWidget(QLabel("Pasta da biblioteca Calibre (para sortear livros):"))
        calibre_row = QHBoxLayout()
        self.calibre_lib_edit = QLineEdit()
        self.calibre_lib_edit.setPlaceholderText("ex.: D:\\Calibre\\Biblioteca")
        btn_calibre_browse = QPushButton("Procurar...")
        btn_calibre_browse.clicked.connect(self._browse_calibre_lib)
        calibre_row.addWidget(self.calibre_lib_edit, stretch=1)
        calibre_row.addWidget(btn_calibre_browse)
        layout.addLayout(calibre_row)

        self.open_folder_chk = QCheckBox("Abrir pasta após seleção")
        layout.addWidget(self.open_folder_chk)

        self.open_file_chk = QCheckBox("Abrir arquivo após seleção")
        layout.addWidget(self.open_file_chk)

        self.use_sequence_chk = QCheckBox("Seleção sequencial (detecta ordenação de séries)")
        layout.addWidget(self.use_sequence_chk)

        self.process_zip_chk = QCheckBox("Processar arquivos compactados (ZIP/RAR)")
        layout.addWidget(self.process_zip_chk)

        self.use_cache_chk = QCheckBox("Usar cache de arquivos (busca mais rápida)")
        layout.addWidget(self.use_cache_chk)

        self.cloud_hydration_chk = QCheckBox("Forçar download de nuvem (OneDrive/Google Drive)")
        layout.addWidget(self.cloud_hydration_chk)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_save = QPushButton("Salvar Configurações")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_save)
        outer.addLayout(btns)

    def load_from_config(self, cfg: Dict[str, Any]) -> None:
        self.exclude_prefix_edit.setText(str(cfg.get("exclude_prefix", "L_,W_")))
        try:
            hist_val = int(cfg.get("history_limit", 30))
        except (TypeError, ValueError):
            hist_val = 30
        self.history_limit_spin.setValue(max(1, min(50, hist_val)))
        raw_kw = cfg.get("keywords", "")
        if isinstance(raw_kw, list):
            raw_kw = ", ".join(str(k) for k in raw_kw)
        self.keywords_edit.setText(str(raw_kw or ""))
        self.keywords_match_all_chk.setChecked(bool(cfg.get("keywords_match_all", False)))
        raw_ext = cfg.get("ignored_extensions", "")
        if isinstance(raw_ext, list):
            raw_ext = ",".join(str(e) for e in raw_ext)
        self.ignored_ext_edit.setText(str(raw_ext or ""))
        raw_if = cfg.get("ignored_folders") or []
        if isinstance(raw_if, str):
            raw_if = [x.strip() for x in raw_if.split(",") if x.strip()]
        self.ignored_folders_edit.setPlainText("\n".join(str(f) for f in raw_if))
        self.calibre_lib_edit.setText(str(cfg.get("calibre_library_path", "") or ""))
        self.open_folder_chk.setChecked(bool(cfg.get("open_folder", False)))
        self.open_file_chk.setChecked(bool(cfg.get("open_file", True)))
        self.use_sequence_chk.setChecked(bool(cfg.get("use_sequence", True)))
        self.process_zip_chk.setChecked(bool(cfg.get("process_zip", True)))
        self.use_cache_chk.setChecked(bool(cfg.get("use_cache", True)))
        self.cloud_hydration_chk.setChecked(bool(cfg.get("enable_cloud_hydration", False)))

    def _browse_calibre_lib(self) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Selecionar biblioteca do Calibre")
        if selected:
            self.calibre_lib_edit.setText(selected)

    def _save(self) -> None:
        updated = dict(self._get_config())
        updated["exclude_prefix"] = self.exclude_prefix_edit.text().strip()
        updated["history_limit"] = self.history_limit_spin.value()
        updated["keywords"] = self.keywords_edit.text().strip()
        updated["keywords_match_all"] = self.keywords_match_all_chk.isChecked()
        updated["ignored_extensions"] = [
            e.strip().lstrip(".") for e in self.ignored_ext_edit.text().split(",") if e.strip()
        ]
        updated["ignored_folders"] = [
            line.strip()
            for line in self.ignored_folders_edit.toPlainText().splitlines()
            if line.strip()
        ]
        updated["calibre_library_path"] = self.calibre_lib_edit.text().strip()
        updated["open_folder"] = self.open_folder_chk.isChecked()
        updated["open_file"] = self.open_file_chk.isChecked()
        updated["use_sequence"] = self.use_sequence_chk.isChecked()
        updated["process_zip"] = self.process_zip_chk.isChecked()
        updated["use_cache"] = self.use_cache_chk.isChecked()
        updated["enable_cloud_hydration"] = self.cloud_hydration_chk.isChecked()
        self._on_save(updated)


class FavoritesPanel(QWidget):
    """Painel de gerenciamento de favoritos."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._on_open = on_open
        self._fav_paths: List[str] = []

        layout = QVBoxLayout(self)
        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_open = QPushButton("Abrir arquivo")
        btn_open.setObjectName("primaryButton")
        btn_open.clicked.connect(self._open_selected)
        btn_folder = QPushButton("Abrir pasta")
        btn_folder.clicked.connect(self._open_folder_selected)
        btn_remove = QPushButton("Remover")
        btn_remove.setObjectName("dangerButton")
        btn_remove.clicked.connect(self._remove_selected)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh)
        btns.addWidget(btn_open)
        btns.addWidget(btn_folder)
        btns.addWidget(btn_remove)
        btns.addStretch()
        btns.addWidget(btn_refresh)
        layout.addLayout(btns)
        self.refresh()

    def refresh(self) -> None:
        self.list_widget.clear()
        favs = self._service.list_favorites()
        self._fav_paths = [f["file_path"] for f in favs]
        for f in favs:
            label = f.get("label") or Path(f["file_path"]).name
            self.list_widget.addItem(f"{label} — {f['file_path']}")

    def _selected_path(self) -> Optional[str]:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._fav_paths):
            return self._fav_paths[row]
        return None

    def _open_selected(self) -> None:
        path = self._selected_path()
        if path:
            self._on_open(path)

    def _open_folder_selected(self) -> None:
        path = self._selected_path()
        if path:
            open_folder(path)

    def _remove_selected(self) -> None:
        path = self._selected_path()
        if path:
            self._service.toggle_favorite(path)
            self.refresh()


class InstantSearchPanel(QWidget):
    """Painel de busca instantânea unificada (Finder, Telegram, Calibre, Favoritos, Lidos)."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        db: Optional[Any] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._db = db
        self._on_open = on_open
        self._results: List[str] = []

        layout = QVBoxLayout(self)
        top_row = QHBoxLayout()
        top_row.addWidget(QLabel("Origem:"))
        self.source_combo = QComboBox()
        for label, key in (
            ("Todos", "all"),
            ("Finder / Local", "finder"),
            ("Telegram", "telegram"),
            ("Calibre", "calibre"),
            ("Favoritos", "favorites"),
            ("Lidos", "read"),
        ):
            self.source_combo.addItem(label, key)
        self.source_combo.currentIndexChanged.connect(lambda _i: self._do_search(self.query_edit.text()))
        top_row.addWidget(self.source_combo)

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Digite para buscar na biblioteca unificada...")
        self.query_edit.textChanged.connect(self._do_search)
        top_row.addWidget(self.query_edit, stretch=1)
        layout.addLayout(top_row)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_open = QPushButton("Abrir arquivo")
        btn_open.setObjectName("primaryButton")
        btn_open.clicked.connect(self._open_selected)
        btn_folder = QPushButton("Abrir pasta")
        btn_folder.clicked.connect(self._open_folder_selected)
        btn_fav = QPushButton("Favoritar")
        btn_fav.clicked.connect(self._toggle_fav_selected)
        btns.addWidget(btn_open)
        btns.addWidget(btn_folder)
        btns.addWidget(btn_fav)
        btns.addStretch()
        layout.addLayout(btns)

    def refresh(self) -> None:
        self._do_search(self.query_edit.text())

    def _do_search(self, text: str) -> None:
        self.list_widget.clear()
        self._results = []
        query = text.strip()
        source = str(self.source_combo.currentData() or "all")
        if self._db is not None:
            from media_management.integrations.pipeline import list_unified_library

            found = list_unified_library(self._db, source_filter=source, query=query, limit=200)
            for item in found:
                path = str(item.get("path") or "")
                name = str(item.get("name") or Path(path).name)
                origin = str(item.get("source") or "")
                flags = []
                if item.get("is_favorite"):
                    flags.append("★")
                if item.get("is_read"):
                    flags.append("Lido")
                badge = f"[{' | '.join([origin] + flags)}]" if origin or flags else ""
                label = f"{badge} {name}".strip()
                if path:
                    label = f"{label} — {path}"
                self._results.append(path)
                self.list_widget.addItem(label)
            return
        if not query:
            return
        found = self._service.instant_search(query, limit=150)
        self._results = [str(item.get("path", "")) for item in found if item.get("path")]
        for item in found:
            path = item.get("path", "")
            name = item.get("name") or Path(path).name
            self.list_widget.addItem(f"{name} — {path}")

    def _selected_path(self) -> Optional[str]:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._results):
            return self._results[row]
        return None

    def _open_selected(self) -> None:
        path = self._selected_path()
        if path:
            self._on_open(path)

    def _open_folder_selected(self) -> None:
        path = self._selected_path()
        if path:
            open_folder(path)

    def _toggle_fav_selected(self) -> None:
        path = self._selected_path()
        if path:
            added = self._service.toggle_favorite(path)
            msg = "adicionado aos favoritos." if added else "removido dos favoritos."
            QMessageBox.information(self, "Favoritos", f"{Path(path).name} {msg}")


class PresetsPanel(QWidget):
    """Painel de gerenciamento de presets de filtros."""

    def __init__(
        self,
        service: LibraryService,
        get_current_config: Callable[[], Dict[str, Any]],
        apply_config: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._get_current_config = get_current_config
        self._apply_config = apply_config

        layout = QVBoxLayout(self)
        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._load_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_save = QPushButton("Salvar configuração atual")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._save_new)
        btn_apply = QPushButton("Aplicar preset")
        btn_apply.clicked.connect(self._load_selected)
        btn_del = QPushButton("Excluir")
        btn_del.setObjectName("dangerButton")
        btn_del.clicked.connect(self._delete_selected)
        btns.addWidget(btn_save)
        btns.addWidget(btn_apply)
        btns.addWidget(btn_del)
        btns.addStretch()
        layout.addLayout(btns)
        self.refresh()

    def refresh(self) -> None:
        self.list_widget.clear()
        for name in self._service.list_presets():
            self.list_widget.addItem(name)

    def _save_new(self) -> None:
        name, ok = QInputDialog.getText(self, "Salvar Preset", "Nome do preset:")
        if ok and name.strip():
            self._service.save_preset(name.strip(), self._get_current_config())
            self.refresh()

    def _load_selected(self) -> None:
        item = self.list_widget.currentItem()
        if not item:
            return
        name = item.text()
        cfg = self._service.load_preset(name)
        if cfg is not None:
            self._apply_config(cfg)
            QMessageBox.information(self, "Preset", f"Preset '{name}' aplicado!")

    def _delete_selected(self) -> None:
        item = self.list_widget.currentItem()
        if item:
            self._service.delete_preset(item.text())
            self.refresh()


class ProgressPanel(QWidget):
    """Painel de progresso de leitura por coleção com reset seletivo."""

    def __init__(
        self,
        service: LibraryService,
        get_folders: Callable[[], List[str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._get_folders = get_folders
        self._folders: List[str] = []

        layout = QVBoxLayout(self)
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_reset = QPushButton("Resetar pasta selecionada")
        btn_reset.setObjectName("dangerButton")
        btn_reset.clicked.connect(self._reset_selected)
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh)
        btns.addWidget(btn_reset)
        btns.addStretch()
        btns.addWidget(btn_refresh)
        layout.addLayout(btns)

    def refresh(self) -> None:
        self.list_widget.clear()
        self._folders = list(self._get_folders())
        for folder in self._folders:
            prog = self._service.get_folder_progress(folder)
            self.list_widget.addItem(
                f"[{prog['read_count']}/{prog['total_count']} - {prog['percent']}%] {folder}"
            )

    def _reset_selected(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._folders):
            self._service.reset_folder_progress(self._folders[row])
            self.refresh()


class StatsPanel(QWidget):
    """Painel de estatísticas de consumo."""

    def __init__(self, service: LibraryService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = service
        layout = QVBoxLayout(self)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text, stretch=1)
        btns = QHBoxLayout()
        btns.addStretch()
        btn_refresh = QPushButton("Atualizar")
        btn_refresh.clicked.connect(self.refresh)
        btns.addWidget(btn_refresh)
        layout.addLayout(btns)
        self.refresh()

    def refresh(self) -> None:
        self.text.setPlainText(self._service.format_stats_report())


__all__ = [
    "AdvancedSettingsPanel",
    "FavoritesPanel",
    "InstantSearchPanel",
    "PresetsPanel",
    "ProgressPanel",
    "StatsPanel",
]
