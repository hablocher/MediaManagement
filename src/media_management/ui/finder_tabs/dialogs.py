"""Diálogos PyQt6 do módulo Media Finder (paridade com a interface original)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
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


class AdvancedSettingsDialog(QDialog):
    """Janela de opções avançadas do Media Finder."""

    def __init__(
        self,
        config: Dict[str, Any],
        on_save: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Opções Avançadas — Media Finder")
        self.resize(620, 560)
        self._config = dict(config)
        self._on_save = on_save
        self._build_ui()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(8)

        # Prefixos excluídos
        row_prefix = QHBoxLayout()
        row_prefix.addWidget(QLabel("Prefixos a excluir:"))
        self.exclude_prefix_edit = QLineEdit(str(self._config.get("exclude_prefix", "L_,W_")))
        self.exclude_prefix_edit.setPlaceholderText("ex.: L_,W_")
        row_prefix.addWidget(self.exclude_prefix_edit, stretch=1)
        layout.addLayout(row_prefix)

        hint_prefix = QLabel("Separados por vírgula. Pastas iniciadas com '.' são ignoradas automaticamente.")
        hint_prefix.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(hint_prefix)

        # Limite de histórico
        row_hist = QHBoxLayout()
        row_hist.addWidget(QLabel("Limite do histórico (1–50):"))
        self.history_limit_spin = QSpinBox()
        self.history_limit_spin.setRange(1, 50)
        try:
            hist_val = int(self._config.get("history_limit", 30))
        except (TypeError, ValueError):
            hist_val = 30
        self.history_limit_spin.setValue(max(1, min(50, hist_val)))
        row_hist.addWidget(self.history_limit_spin)
        row_hist.addStretch()
        layout.addLayout(row_hist)

        # Palavras-chave
        layout.addWidget(QLabel("Palavras-chave (separadas por vírgula):"))
        raw_kw = self._config.get("keywords", "")
        if isinstance(raw_kw, list):
            raw_kw = ", ".join(str(k) for k in raw_kw)
        self.keywords_edit = QLineEdit(str(raw_kw or ""))
        self.keywords_edit.setPlaceholderText("ex.: batman, 2024")
        layout.addWidget(self.keywords_edit)

        self.keywords_match_all_chk = QCheckBox("Exigir TODAS as palavras-chave (AND)")
        self.keywords_match_all_chk.setChecked(bool(self._config.get("keywords_match_all", False)))
        layout.addWidget(self.keywords_match_all_chk)

        # Extensões ignoradas
        layout.addWidget(QLabel("Ignorar extensões (separadas por vírgula):"))
        raw_ext = self._config.get("ignored_extensions", "")
        if isinstance(raw_ext, list):
            raw_ext = ",".join(str(e) for e in raw_ext)
        self.ignored_ext_edit = QLineEdit(str(raw_ext or ""))
        self.ignored_ext_edit.setPlaceholderText("ex.: srt,sub,txt,nfo,jpg")
        layout.addWidget(self.ignored_ext_edit)

        # Pastas ignoradas
        layout.addWidget(QLabel("Pastas ignoradas (uma por linha):"))
        self.ignored_folders_edit = QPlainTextEdit()
        self.ignored_folders_edit.setMaximumHeight(95)
        raw_if = self._config.get("ignored_folders") or []
        if isinstance(raw_if, str):
            raw_if = [x.strip() for x in raw_if.split(",") if x.strip()]
        self.ignored_folders_edit.setPlainText("\n".join(str(f) for f in raw_if))
        layout.addWidget(self.ignored_folders_edit)

        # Opções booleanas
        self.open_folder_chk = QCheckBox("Abrir pasta após seleção")
        self.open_folder_chk.setChecked(bool(self._config.get("open_folder", False)))
        layout.addWidget(self.open_folder_chk)

        self.open_file_chk = QCheckBox("Abrir arquivo após seleção")
        self.open_file_chk.setChecked(bool(self._config.get("open_file", True)))
        layout.addWidget(self.open_file_chk)

        self.use_sequence_chk = QCheckBox("Seleção sequencial (detecta ordenação de séries)")
        self.use_sequence_chk.setChecked(bool(self._config.get("use_sequence", True)))
        layout.addWidget(self.use_sequence_chk)

        self.process_zip_chk = QCheckBox("Processar arquivos compactados (ZIP/RAR)")
        self.process_zip_chk.setChecked(bool(self._config.get("process_zip", True)))
        layout.addWidget(self.process_zip_chk)

        self.use_cache_chk = QCheckBox("Usar cache de arquivos (busca mais rápida)")
        self.use_cache_chk.setChecked(bool(self._config.get("use_cache", True)))
        layout.addWidget(self.use_cache_chk)

        self.cloud_hydration_chk = QCheckBox("Forçar download de nuvem (OneDrive/Google Drive)")
        self.cloud_hydration_chk.setChecked(bool(self._config.get("enable_cloud_hydration", False)))
        layout.addWidget(self.cloud_hydration_chk)

        layout.addStretch()
        scroll.setWidget(content)
        outer.addWidget(scroll, stretch=1)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_save = QPushButton("Salvar e Fechar")
        btn_save.clicked.connect(self._save)
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        outer.addLayout(btns)

    def _save(self) -> None:
        updated = dict(self._config)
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
        updated["open_folder"] = self.open_folder_chk.isChecked()
        updated["open_file"] = self.open_file_chk.isChecked()
        updated["use_sequence"] = self.use_sequence_chk.isChecked()
        updated["process_zip"] = self.process_zip_chk.isChecked()
        updated["use_cache"] = self.use_cache_chk.isChecked()
        updated["enable_cloud_hydration"] = self.cloud_hydration_chk.isChecked()
        self._on_save(updated)
        self.accept()


class StatsDialog(QDialog):
    """Exibe estatísticas de consumo da biblioteca."""

    def __init__(self, service: LibraryService, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Estatísticas de Consumo")
        self.resize(480, 380)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Estatísticas de Consumo</b>"))
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(service.format_stats_report())
        layout.addWidget(text, stretch=1)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        layout.addWidget(btn_close, alignment=Qt.AlignmentFlag.AlignRight)


class FavoritesDialog(QDialog):
    """Gerencia favoritos salvos no SQLite."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Meus Favoritos")
        self.resize(640, 400)
        self._service = service
        self._on_open = on_open
        self._fav_paths: List[str] = []

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Favoritos</b>"))
        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_open = QPushButton("Abrir arquivo")
        btn_open.clicked.connect(self._open_selected)
        btn_folder = QPushButton("Abrir pasta")
        btn_folder.clicked.connect(self._open_folder_selected)
        btn_remove = QPushButton("Remover")
        btn_remove.clicked.connect(self._remove_selected)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_open)
        btns.addWidget(btn_folder)
        btns.addWidget(btn_remove)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self._refresh()

    def _refresh(self) -> None:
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
            self._refresh()


class InstantSearchDialog(QDialog):
    """Diálogo de busca instantânea (SQLite FTS5)."""

    def __init__(
        self,
        service: LibraryService,
        on_open: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Busca Rápida (FTS5)")
        self.resize(700, 440)
        self._service = service
        self._on_open = on_open
        self._results: List[str] = []

        layout = QVBoxLayout(self)
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Digite para buscar no catálogo local...")
        self.query_edit.textChanged.connect(self._do_search)
        layout.addWidget(self.query_edit)

        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._open_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_open = QPushButton("Abrir arquivo")
        btn_open.clicked.connect(self._open_selected)
        btn_folder = QPushButton("Abrir pasta")
        btn_folder.clicked.connect(self._open_folder_selected)
        btn_fav = QPushButton("Favoritar")
        btn_fav.clicked.connect(self._toggle_fav_selected)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_open)
        btns.addWidget(btn_folder)
        btns.addWidget(btn_fav)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self.query_edit.setFocus()

    def _do_search(self, text: str) -> None:
        self.list_widget.clear()
        self._results = []
        query = text.strip()
        if not query:
            return
        found = self._service.instant_search(query, limit=100)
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


class PresetsDialog(QDialog):
    """Gerencia presets de filtros salvos no SQLite."""

    def __init__(
        self,
        service: LibraryService,
        get_current_config: Callable[[], Dict[str, Any]],
        apply_config: Callable[[Dict[str, Any]], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Presets de Filtros")
        self.resize(480, 360)
        self._service = service
        self._get_current_config = get_current_config
        self._apply_config = apply_config

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Presets Salvos</b>"))
        self.list_widget = QListWidget()
        self.list_widget.itemDoubleClicked.connect(lambda _item: self._load_selected())
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_save = QPushButton("Salvar atual")
        btn_save.clicked.connect(self._save_new)
        btn_apply = QPushButton("Aplicar")
        btn_apply.clicked.connect(self._load_selected)
        btn_del = QPushButton("Excluir")
        btn_del.clicked.connect(self._delete_selected)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_save)
        btns.addWidget(btn_apply)
        btns.addWidget(btn_del)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self._refresh()

    def _refresh(self) -> None:
        self.list_widget.clear()
        for name in self._service.list_presets():
            self.list_widget.addItem(name)

    def _save_new(self) -> None:
        name, ok = QInputDialog.getText(self, "Salvar Preset", "Nome do preset:")
        if ok and name.strip():
            self._service.save_preset(name.strip(), self._get_current_config())
            self._refresh()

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
            self._refresh()


class ProgressDialog(QDialog):
    """Exibe progresso de leitura (X/Y lidos e %) por pasta com reset seletivo."""

    def __init__(
        self,
        service: LibraryService,
        folders: List[str],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Progresso por Coleção")
        self.resize(640, 380)
        self._service = service
        self._folders = list(folders)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<b>Progresso de Leitura</b>"))
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, stretch=1)

        btns = QHBoxLayout()
        btn_reset = QPushButton("Resetar pasta selecionada")
        btn_reset.clicked.connect(self._reset_selected)
        btn_close = QPushButton("Fechar")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_reset)
        btns.addStretch()
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self._refresh()

    def _refresh(self) -> None:
        self.list_widget.clear()
        for folder in self._folders:
            prog = self._service.get_folder_progress(folder)
            self.list_widget.addItem(
                f"[{prog['read_count']}/{prog['total_count']} - {prog['percent']}%] {folder}"
            )

    def _reset_selected(self) -> None:
        row = self.list_widget.currentRow()
        if 0 <= row < len(self._folders):
            folder = self._folders[row]
            self._service.reset_folder_progress(folder)
            self._refresh()


__all__ = [
    "AdvancedSettingsDialog",
    "FavoritesDialog",
    "InstantSearchDialog",
    "PresetsDialog",
    "ProgressDialog",
    "StatsDialog",
]
