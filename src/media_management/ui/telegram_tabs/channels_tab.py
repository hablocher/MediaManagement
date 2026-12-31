"""Aba e diálogos para gerenciamento multicanal com busca nos canais da conta Telegram."""

from __future__ import annotations

import os
from typing import List, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.telegram.config import (
    AppConfig,
    ChannelConfig,
    EXTENSION_CATEGORIES,
    KNOWN_EXTENSIONS,
)
from media_management.ui.telegram_tabs.table_utils import enable_cell_copy_menu


class ChannelConfigDialog(QDialog):
    """Diálogo para criar ou editar a configuração individual de um canal."""

    def __init__(
        self,
        channel: ChannelConfig,
        parent=None,
        calibre_libraries: Optional[List[dict]] = None,
    ) -> None:
        super().__init__(parent)
        self._channel = channel
        self._calibre_libraries: List[dict] = list(calibre_libraries or [])
        self.setWindowTitle(f"Configurar Canal — {channel.name}")
        self.resize(620, 580)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        form_group = QGroupBox("Identificação e Caminhos")
        form = QFormLayout(form_group)
        form.setSpacing(8)

        form.addRow("Channel ID:", QLabel(str(self._channel.channel_id)))

        self.name_edit = QLineEdit(self._channel.name)
        form.addRow("Nome:", self.name_edit)

        self.enabled_check = QCheckBox("Canal ativo (incluir em 'Todos os canais ativos')")
        self.enabled_check.setChecked(self._channel.enabled)
        form.addRow("", self.enabled_check)

        self.next_id_spin = QSpinBox()
        self.next_id_spin.setRange(1, 2_000_000_000)
        self.next_id_spin.setValue(max(1, self._channel.next_message_id))
        form.addRow("Próximo ID (estado):", self.next_id_spin)

        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, 300)
        self.delay_spin.setSuffix(" s")
        self.delay_spin.setValue(max(0, self._channel.delay_between_downloads))
        form.addRow("Delay entre downloads:", self.delay_spin)

        dl_row = QHBoxLayout()
        self.download_path_edit = QLineEdit(self._channel.download_path)
        dl_btn = QPushButton("Procurar...")
        dl_btn.clicked.connect(
            lambda: self._browse_folder(self.download_path_edit, "Pasta de download do canal")
        )
        dl_row.addWidget(self.download_path_edit, 1)
        dl_row.addWidget(dl_btn)
        form.addRow("Pasta de download:", dl_row)

        self.import_to_calibre_check = QCheckBox(
            "Importar automaticamente para o Calibre"
        )
        self.import_to_calibre_check.setChecked(self._channel.import_to_calibre)
        self.import_to_calibre_check.toggled.connect(self._toggle_calibre_fields)
        form.addRow("", self.import_to_calibre_check)

        cal_container = QVBoxLayout()
        cal_container.setContentsMargins(0, 0, 0, 0)
        cal_container.setSpacing(4)
        self.calibre_combo = QComboBox()
        self.calibre_combo.addItem("(Selecionar biblioteca cadastrada...)", "")
        for lib in self._calibre_libraries:
            name = str(lib.get("name") or lib.get("path") or "")
            path = str(lib.get("path") or "")
            if path:
                self.calibre_combo.addItem(f"{name} — {path}", path)
        self.calibre_combo.currentIndexChanged.connect(self._on_calibre_combo_changed)
        cal_container.addWidget(self.calibre_combo)

        self.calibre_path_edit = QLineEdit(self._channel.calibre_library_path)
        self.calibre_path_edit.hide()
        self.calibre_browse_btn = QPushButton("Procurar...")
        self.calibre_browse_btn.hide()
        if self._calibre_libraries:
            match_idx = self.calibre_combo.findData(self._channel.calibre_library_path)
            if match_idx >= 0:
                self.calibre_combo.setCurrentIndex(match_idx)
        elif self._channel.calibre_library_path:
            # Preserva biblioteca já configurada mesmo antes de cadastrar na aba Calibre
            self.calibre_combo.addItem(
                self._channel.calibre_library_path, self._channel.calibre_library_path
            )
            self.calibre_combo.setCurrentIndex(self.calibre_combo.count() - 1)
        form.addRow("Biblioteca Calibre:", cal_container)
        self._toggle_calibre_fields(self._channel.import_to_calibre)

        layout.addWidget(form_group)

        # Filtros inteligentes e organização por subpasta
        filters_group = QGroupBox("Filtros e Organização (opcional)")
        filters_form = QFormLayout(filters_group)
        filters_form.setSpacing(6)

        self.include_kw_edit = QLineEdit(self._channel.include_keywords)
        self.include_kw_edit.setPlaceholderText("Ex: 1080p, PT-BR (separadas por vírgula)")
        filters_form.addRow("Incluir palavras-chave:", self.include_kw_edit)

        self.exclude_kw_edit = QLineEdit(self._channel.exclude_keywords)
        self.exclude_kw_edit.setPlaceholderText("Ex: CAM, trailer, amostra")
        filters_form.addRow("Excluir palavras-chave:", self.exclude_kw_edit)

        size_row = QHBoxLayout()
        self.min_size_spin = QSpinBox()
        self.min_size_spin.setRange(0, 100_000)
        self.min_size_spin.setSuffix(" MB")
        self.min_size_spin.setValue(max(0, self._channel.min_size_mb))
        self.max_size_spin = QSpinBox()
        self.max_size_spin.setRange(0, 100_000)
        self.max_size_spin.setSuffix(" MB")
        self.max_size_spin.setValue(max(0, self._channel.max_size_mb))
        size_row.addWidget(QLabel("Mín:"))
        size_row.addWidget(self.min_size_spin)
        size_row.addWidget(QLabel("Máx (0 = ilim.):"))
        size_row.addWidget(self.max_size_spin)
        size_row.addStretch(1)
        filters_form.addRow("Tamanho do arquivo:", size_row)

        self.subfolder_combo = QComboBox()
        self.subfolder_combo.addItem("Nenhuma (pasta direta)", "none")
        self.subfolder_combo.addItem("Por extensão (ex: epub/, mp4/)", "extension")
        self.subfolder_combo.addItem("Por mês (ex: 2026-12/)", "month")
        sub_idx = self.subfolder_combo.findData(self._channel.subfolder_mode)
        self.subfolder_combo.setCurrentIndex(sub_idx if sub_idx >= 0 else 0)
        filters_form.addRow("Subpastas:", self.subfolder_combo)

        layout.addWidget(filters_group)

        # Categorias de extensões
        ext_group = QGroupBox("Extensões permitidas deste canal")
        ext_vbox = QVBoxLayout(ext_group)
        self._ext_checkboxes: dict[str, QCheckBox] = {}
        self._category_checkboxes: dict[str, list[QCheckBox]] = {}
        active_exts = self._channel.allowed_extensions_set

        cat_grid = QGridLayout()
        cat_grid.setSpacing(6)
        for idx, (cat_name, exts) in enumerate(EXTENSION_CATEGORIES):
            cat_box = QGroupBox(cat_name)
            cat_inner = QVBoxLayout(cat_box)
            cat_inner.setContentsMargins(8, 10, 8, 6)
            cat_inner.setSpacing(4)

            g = QGridLayout()
            g.setSpacing(3)
            checks: list[QCheckBox] = []
            for e_idx, ext in enumerate(exts):
                cb = QCheckBox(ext)
                cb.setChecked(ext in active_exts)
                g.addWidget(cb, e_idx // 3, e_idx % 3)
                self._ext_checkboxes[ext] = cb
                checks.append(cb)
            self._category_checkboxes[cat_name] = checks
            cat_inner.addLayout(g)

            btns = QHBoxLayout()
            all_btn = QPushButton("Todas")
            all_btn.setMaximumHeight(22)
            all_btn.clicked.connect(
                lambda _=False, name=cat_name: self._set_category(name, True)
            )
            none_btn = QPushButton("Nenhuma")
            none_btn.setMaximumHeight(22)
            none_btn.clicked.connect(
                lambda _=False, name=cat_name: self._set_category(name, False)
            )
            btns.addWidget(all_btn)
            btns.addWidget(none_btn)
            btns.addStretch(1)
            cat_inner.addLayout(btns)

            cat_grid.addWidget(cat_box, idx // 2, idx % 2)
        ext_vbox.addLayout(cat_grid)

        custom_row = QHBoxLayout()
        custom_row.addWidget(QLabel("Outras:"))
        custom_exts = sorted(e for e in active_exts if e not in KNOWN_EXTENSIONS)
        self.custom_ext_edit = QLineEdit(", ".join(custom_exts))
        self.custom_ext_edit.setPlaceholderText("Ex: .kfx, .kepub")
        custom_row.addWidget(self.custom_ext_edit, 1)
        ext_vbox.addLayout(custom_row)
        layout.addWidget(ext_group)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _set_category(self, category_name: str, checked: bool) -> None:
        for cb in self._category_checkboxes.get(category_name, []):
            cb.setChecked(checked)

    def _on_calibre_combo_changed(self) -> None:
        selected = str(self.calibre_combo.currentData() or "")
        if selected:
            self.calibre_path_edit.setText(selected)

    def _toggle_calibre_fields(self, checked: bool) -> None:
        self.calibre_path_edit.setEnabled(checked)
        self.calibre_browse_btn.setEnabled(checked)
        if hasattr(self, "calibre_combo"):
            self.calibre_combo.setEnabled(checked)

    def _browse_folder(self, edit: QLineEdit, title: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, title, edit.text().strip())
        if folder:
            edit.setText(folder)

    def _collect_extensions(self) -> List[str]:
        selected = {ext for ext, cb in self._ext_checkboxes.items() if cb.isChecked()}
        for item in self.custom_ext_edit.text().split(","):
            cleaned = item.strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            selected.add(cleaned)
        return sorted(selected)

    def _on_accept(self) -> None:
        exts = self._collect_extensions()
        if not exts:
            QMessageBox.warning(
                self, "Validação", "Selecione ao menos uma extensão permitida."
            )
            return
        if not self.download_path_edit.text().strip():
            QMessageBox.warning(
                self, "Validação", "Informe a pasta de download para este canal."
            )
            return
        if (
            self.import_to_calibre_check.isChecked()
            and not self.calibre_path_edit.text().strip()
        ):
            QMessageBox.warning(
                self,
                "Validação",
                "Informe a pasta da biblioteca Calibre ou desmarque a importação automática.",
            )
            return
        self.accept()

    def build_channel_config(self) -> ChannelConfig:
        return ChannelConfig(
            channel_id=self._channel.channel_id,
            name=self.name_edit.text().strip() or self._channel.name,
            username=self._channel.username,
            enabled=self.enabled_check.isChecked(),
            default_start_message_id=self.next_id_spin.value(),
            next_message_id=self.next_id_spin.value(),
            download_path=self.download_path_edit.text().strip(),
            delay_between_downloads=self.delay_spin.value(),
            allowed_extensions=self._collect_extensions(),
            import_to_calibre=self.import_to_calibre_check.isChecked(),
            calibre_library_path=self.calibre_path_edit.text().strip(),
            include_keywords=self.include_kw_edit.text().strip(),
            exclude_keywords=self.exclude_kw_edit.text().strip(),
            min_size_mb=self.min_size_spin.value(),
            max_size_mb=self.max_size_spin.value(),
            subfolder_mode=str(self.subfolder_combo.currentData() or "none"),
        )


class AddChannelDialog(QDialog):
    """Permite buscar e selecionar um canal assinado pela conta Telegram."""

    def __init__(
        self,
        available_channels: List[dict],
        already_added_ids: set[int],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._available = available_channels
        self._already_added = already_added_ids
        self.selected_channel: Optional[dict] = None

        self.setWindowTitle("Adicionar Canal do Telegram")
        self.resize(620, 480)
        self._build_ui()
        self._render_list()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Buscar por nome:"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Digite parte do nome ou @username...")
        self.search_edit.textChanged.connect(self._render_list)
        search_row.addWidget(self.search_edit, 1)
        layout.addLayout(search_row)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Nome", "Username", "Channel ID", "Tipo"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.doubleClicked.connect(self._on_add_clicked)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        enable_cell_copy_menu(self.table)
        layout.addWidget(self.table, 1)

        self.count_label = QLabel()
        layout.addWidget(self.count_label)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        self.add_btn = QPushButton("Adicionar Canal Selecionado")
        self.add_btn.setObjectName("primaryButton")
        self.add_btn.clicked.connect(self._on_add_clicked)
        btn_row.addWidget(self.add_btn)
        layout.addLayout(btn_row)

    def _render_list(self) -> None:
        query = self.search_edit.text().strip().lower()
        filtered = [
            ch
            for ch in self._available
            if not query
            or query in ch["name"].lower()
            or query in ch.get("username", "").lower()
            or query in str(ch["channel_id"])
        ]
        self.table.setRowCount(len(filtered))
        for row, ch in enumerate(filtered):
            name_text = ch["name"]
            if ch["channel_id"] in self._already_added:
                name_text = f"{name_text} (já adicionado)"
            name_item = QTableWidgetItem(name_text)
            name_item.setData(Qt.ItemDataRole.UserRole, ch)
            self.table.setItem(row, 0, name_item)

            username = f"@{ch['username']}" if ch.get("username") else "—"
            self.table.setItem(row, 1, QTableWidgetItem(username))
            self.table.setItem(row, 2, QTableWidgetItem(str(ch["channel_id"])))
            tipo = "Canal" if ch.get("is_broadcast") else "Grupo"
            self.table.setItem(row, 3, QTableWidgetItem(tipo))

        self.count_label.setText(f"{len(filtered)} de {len(self._available)} canal(is) exibido(s).")

    def _on_add_clicked(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Seleção", "Selecione um canal da lista.")
            return
        item = self.table.item(row, 0)
        if item is None:
            return
        self.selected_channel = item.data(Qt.ItemDataRole.UserRole)
        self.accept()


class ChannelsTab(QWidget):
    """Aba de gerenciamento dos canais configurados."""

    fetch_channels_requested = pyqtSignal()
    new_channel_selected = pyqtSignal(dict)  # channel_info para buscar último ID
    channel_saved = pyqtSignal(object)  # ChannelConfig
    channel_deleted = pyqtSignal(int)  # channel_id

    def __init__(self, base_config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self._base_config = base_config
        self._channels: List[ChannelConfig] = []
        self._calibre_libraries: List[dict] = []
        self._updating_table = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        self.add_from_tg_btn = QPushButton("＋  Adicionar canal do Telegram")
        self.add_from_tg_btn.setObjectName("primaryButton")
        self.add_from_tg_btn.clicked.connect(self.fetch_channels_requested.emit)
        top_row.addWidget(self.add_from_tg_btn)

        self.edit_btn = QPushButton("Editar configuração")
        self.edit_btn.clicked.connect(self._on_edit_clicked)
        top_row.addWidget(self.edit_btn)

        self.open_folder_btn = QPushButton("Abrir pasta")
        self.open_folder_btn.clicked.connect(self._on_open_folder_clicked)
        top_row.addWidget(self.open_folder_btn)

        self.delete_btn = QPushButton("Remover canal")
        self.delete_btn.setObjectName("dangerButton")
        self.delete_btn.clicked.connect(self._on_delete_clicked)
        top_row.addWidget(self.delete_btn)

        top_row.addStretch(1)
        self.count_label = QLabel("0 canal(is) configurado(s)")
        top_row.addWidget(self.count_label)
        layout.addLayout(top_row)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Ativo", "Nome", "Channel ID", "Próx. ID", "Pasta Download", "Biblioteca Calibre", "Extensões"]
        )
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.doubleClicked.connect(self._on_edit_clicked)
        self.table.itemChanged.connect(self._on_item_changed)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        enable_cell_copy_menu(self.table)
        layout.addWidget(self.table, 1)

    def set_channels(self, channels: List[ChannelConfig], base_config: AppConfig) -> None:
        self._base_config = base_config
        self._channels = list(channels)
        self._updating_table = True
        try:
            self.table.setRowCount(len(self._channels))
            for row, ch in enumerate(self._channels):
                cb_item = QTableWidgetItem()
                cb_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                )
                cb_item.setCheckState(
                    Qt.CheckState.Checked if ch.enabled else Qt.CheckState.Unchecked
                )
                cb_item.setData(Qt.ItemDataRole.UserRole, ch)
                self.table.setItem(row, 0, cb_item)

                self.table.setItem(row, 1, QTableWidgetItem(ch.name))
                self.table.setItem(row, 2, QTableWidgetItem(str(ch.channel_id)))
                self.table.setItem(row, 3, QTableWidgetItem(str(ch.next_message_id)))
                self.table.setItem(row, 4, QTableWidgetItem(ch.download_path))
                cal_text = (
                    ch.calibre_library_path
                    if (ch.import_to_calibre and ch.calibre_library_path)
                    else "(somente download)"
                )
                self.table.setItem(row, 5, QTableWidgetItem(cal_text))
                self.table.setItem(
                    row, 6, QTableWidgetItem(", ".join(sorted(ch.allowed_extensions_set)))
                )
        finally:
            self._updating_table = False

        active_count = sum(1 for c in self._channels if c.enabled)
        self.count_label.setText(
            f"{len(self._channels)} canal(is) configurado(s) ({active_count} ativo(s))"
        )

    def set_busy(self, busy: bool) -> None:
        self.add_from_tg_btn.setEnabled(not busy)
        self.edit_btn.setEnabled(not busy)
        self.delete_btn.setEnabled(not busy)

    def _selected_channel(self) -> Optional[ChannelConfig]:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._channels):
            return None
        return self._channels[row]

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_table or item.column() != 0:
            return
        ch: Optional[ChannelConfig] = item.data(Qt.ItemDataRole.UserRole)
        if ch is None:
            return
        ch.enabled = item.checkState() == Qt.CheckState.Checked
        self.channel_saved.emit(ch)

    def set_calibre_libraries(self, libraries: List[dict]) -> None:
        """Atualiza a lista de bibliotecas Calibre disponíveis nos canais."""
        self._calibre_libraries = list(libraries or [])

    def _on_edit_clicked(self) -> None:
        ch = self._selected_channel()
        if ch is None:
            QMessageBox.information(self, "Canais", "Selecione um canal para editar.")
            return
        dlg = ChannelConfigDialog(ch, parent=self, calibre_libraries=self._calibre_libraries)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.channel_saved.emit(dlg.build_channel_config())

    def _on_open_folder_clicked(self) -> None:
        ch = self._selected_channel()
        if ch is None:
            QMessageBox.information(self, "Canais", "Selecione um canal para abrir a pasta.")
            return
        folder = ch.download_path.strip()
        if not folder or not os.path.isdir(folder):
            QMessageBox.warning(
                self,
                "Pasta não encontrada",
                f"A pasta de download não existe ainda:\n{folder or '(não configurada)'}",
            )
            return
        try:
            os.startfile(folder)  # type: ignore[attr-defined]
        except Exception as exc:
            QMessageBox.critical(self, "Erro ao abrir pasta", str(exc))

    def _on_delete_clicked(self) -> None:
        ch = self._selected_channel()
        if ch is None:
            QMessageBox.information(self, "Canais", "Selecione um canal para remover.")
            return
        reply = QMessageBox.question(
            self,
            "Remover canal",
            f"Remover o canal '{ch.name}' ({ch.channel_id}) da lista?\n"
            "O histórico de importações no SQLite será preservado.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.channel_deleted.emit(ch.channel_id)

    def open_add_dialog(self, available_channels: List[dict]) -> None:
        existing_ids = {ch.channel_id for ch in self._channels}
        dlg = AddChannelDialog(available_channels, existing_ids, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.selected_channel:
            return
        chosen = dlg.selected_channel
        cid = int(chosen["channel_id"])
        existing = next((c for c in self._channels if c.channel_id == cid), None)
        if existing is not None:
            cfg_dlg = ChannelConfigDialog(
                existing, parent=self, calibre_libraries=self._calibre_libraries
            )
            if cfg_dlg.exec() == QDialog.DialogCode.Accepted:
                self.channel_saved.emit(cfg_dlg.build_channel_config())
            return
        # Para canal novo, solicita primeiro o ID da última mensagem do canal
        self.new_channel_selected.emit(chosen)

    def open_config_dialog_for_new_channel(
        self, chosen: dict, latest_message_id: int
    ) -> None:
        cid = int(chosen["channel_id"])
        start_id = max(1, int(latest_message_id))
        template = ChannelConfig(
            channel_id=cid,
            name=str(chosen["name"]),
            username=str(chosen.get("username", "")),
            enabled=True,
            default_start_message_id=start_id,
            next_message_id=start_id,
            download_path=self._base_config.download_path,
            delay_between_downloads=self._base_config.delay_between_downloads,
            allowed_extensions=sorted(self._base_config.allowed_extensions_set),
            import_to_calibre=True,
            calibre_library_path=self._base_config.calibre_library_path,
        )
        cfg_dlg = ChannelConfigDialog(
            template, parent=self, calibre_libraries=self._calibre_libraries
        )
        if cfg_dlg.exec() == QDialog.DialogCode.Accepted:
            self.channel_saved.emit(cfg_dlg.build_channel_config())
