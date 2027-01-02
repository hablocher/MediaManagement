"""Aba de configurações globais da aplicação (lê e grava config.ini mínimo)."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from media_management.telegram.config import AppConfig


class SettingsTab(QWidget):
    """Formulário para edição das configurações globais em config.ini."""

    config_saved = pyqtSignal(object)  # AppConfig
    reload_requested = pyqtSignal()

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self._current_config = config
        self._build_ui()
        self.set_config(config)

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(10, 10, 10, 10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        content = QWidget()
        form_container = QVBoxLayout(content)
        form_container.setSpacing(12)

        hint = QLabel(
            "Configurações específicas de cada canal (pasta de download, biblioteca Calibre, "
            "delay, próximo ID e extensões permitidas) são gerenciadas na aba <b>Canais</b>."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(
            "color: #a6adc8; background-color: #1a1c23; border: 1px solid #34394a; "
            "border-radius: 5px; padding: 8px;"
        )
        form_container.addWidget(hint)

        # --- Grupo Telegram ---
        tg_group = QGroupBox("Credenciais do Telegram")
        tg_form = QFormLayout(tg_group)
        tg_form.setSpacing(8)

        self.api_id_edit = QLineEdit()
        self.api_id_edit.setPlaceholderText("Ex: 12345678")
        tg_form.addRow("API ID:", self.api_id_edit)

        hash_row = QHBoxLayout()
        self.api_hash_edit = QLineEdit()
        self.api_hash_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.show_hash_check = QCheckBox("Mostrar")
        self.show_hash_check.toggled.connect(self._toggle_api_hash_visibility)
        hash_row.addWidget(self.api_hash_edit, 1)
        hash_row.addWidget(self.show_hash_check)
        tg_form.addRow("API Hash:", hash_row)

        form_container.addWidget(tg_group)

        # --- Grupo Banco de Dados ---
        db_group = QGroupBox("Banco de Controle (SQLite)")
        db_form = QFormLayout(db_group)
        db_form.setSpacing(8)

        db_row = QHBoxLayout()
        self.database_file_edit = QLineEdit()
        db_browse = QPushButton("Procurar...")
        db_browse.clicked.connect(
            lambda: self._browse_file(self.database_file_edit, "Selecionar banco SQLite")
        )
        db_row.addWidget(self.database_file_edit, 1)
        db_row.addWidget(db_browse)
        db_form.addRow("Arquivo SQLite:", db_row)

        form_container.addWidget(db_group)

        # --- Grupo Agendador Anti-Flood (Round-Robin) ---
        sched_group = QGroupBox("Agendador Anti-Flood (Round-Robin)")
        sched_form = QFormLayout(sched_group)
        sched_form.setSpacing(8)

        self.global_interval_spin = QSpinBox()
        self.global_interval_spin.setRange(0, 300)
        self.global_interval_spin.setSuffix(" s")
        sched_form.addRow("Intervalo global entre downloads:", self.global_interval_spin)

        self.jitter_spin = QSpinBox()
        self.jitter_spin.setRange(0, 90)
        self.jitter_spin.setSuffix(" %")
        sched_form.addRow("Variação aleatória (jitter):", self.jitter_spin)

        self.files_per_turn_spin = QSpinBox()
        self.files_per_turn_spin.setRange(1, 20)
        sched_form.addRow("Arquivos por canal por turno:", self.files_per_turn_spin)

        self.max_per_session_spin = QSpinBox()
        self.max_per_session_spin.setRange(0, 10000)
        self.max_per_session_spin.setSpecialValueText("Ilimitado")
        sched_form.addRow("Limite por sessão (0 = ilimitado):", self.max_per_session_spin)

        self.max_concurrent_spin = QSpinBox()
        self.max_concurrent_spin.setRange(1, 8)
        self.max_concurrent_spin.setToolTip(
            "Inicia com este número de downloads simultâneos. "
            "Se o Telegram retornar FloodWait, reduz automaticamente para 1."
        )
        sched_form.addRow("Downloads simultâneos (auto-reduz p/ 1):", self.max_concurrent_spin)

        self.auto_check_check = QCheckBox(
            "Verificar e baixar automaticamente em segundo plano"
        )
        sched_form.addRow("", self.auto_check_check)

        self.auto_check_interval_spin = QSpinBox()
        self.auto_check_interval_spin.setRange(1, 1440)
        self.auto_check_interval_spin.setSuffix(" min")
        sched_form.addRow("Intervalo de verificação:", self.auto_check_interval_spin)

        self.minimize_to_tray_check = QCheckBox(
            "Minimizar/fechar para a bandeja do sistema (tray icon)"
        )
        sched_form.addRow("", self.minimize_to_tray_check)

        self.check_on_startup_check = QCheckBox(
            "Executar verificação automática ao abrir o app"
        )
        sched_form.addRow("", self.check_on_startup_check)

        self.mark_read_after_download_check = QCheckBox(
            "Marcar canais como lidos no Telegram após download"
        )
        self.mark_read_after_download_check.setToolTip(
            "Envia uma única confirmação oficial (send_read_acknowledge) por canal ao "
            "final do lote, marcando os posts como lidos até o maior ID baixado."
        )
        sched_form.addRow("", self.mark_read_after_download_check)

        self.search_history_limit_spin = QSpinBox()
        self.search_history_limit_spin.setRange(1, 200)
        sched_form.addRow("Últimas buscas salvas (dropdown):", self.search_history_limit_spin)

        form_container.addWidget(sched_group)

        # --- Grupo Calibre ---
        self.cal_group = QGroupBox("Executáveis e Log do Calibre")
        cal_group = self.cal_group
        cal_form = QFormLayout(cal_group)
        cal_form.setSpacing(8)

        calibredb_row = QHBoxLayout()
        self.calibredb_edit = QLineEdit()
        calibredb_browse = QPushButton("Procurar...")
        calibredb_browse.clicked.connect(
            lambda: self._browse_file(self.calibredb_edit, "Selecionar executável calibredb")
        )
        calibredb_row.addWidget(self.calibredb_edit, 1)
        calibredb_row.addWidget(calibredb_browse)
        cal_form.addRow("Executável calibredb:", calibredb_row)

        ebook_meta_row = QHBoxLayout()
        self.ebook_meta_edit = QLineEdit()
        ebook_meta_browse = QPushButton("Procurar...")
        ebook_meta_browse.clicked.connect(
            lambda: self._browse_file(self.ebook_meta_edit, "Selecionar executável ebook-meta")
        )
        ebook_meta_row.addWidget(self.ebook_meta_edit, 1)
        ebook_meta_row.addWidget(ebook_meta_browse)
        cal_form.addRow("Executável ebook-meta:", ebook_meta_row)

        form_container.addWidget(cal_group)
        form_container.addStretch(1)

        scroll.setWidget(content)
        root_layout.addWidget(scroll, 1)

        # --- Botões inferiores ---
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.reload_btn = QPushButton("Recarregar do disco")
        self.reload_btn.clicked.connect(self.reload_requested.emit)
        btn_row.addWidget(self.reload_btn)

        self.save_btn = QPushButton("Salvar Configurações")
        self.save_btn.setObjectName("primaryButton")
        self.save_btn.clicked.connect(self._on_save_clicked)
        btn_row.addWidget(self.save_btn)

        root_layout.addLayout(btn_row)

    def _toggle_api_hash_visibility(self, checked: bool) -> None:
        self.api_hash_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )

    def _browse_file(self, target_edit: QLineEdit, title: str) -> None:
        current = target_edit.text().strip()
        file_path, _ = QFileDialog.getOpenFileName(self, title, current)
        if file_path:
            target_edit.setText(file_path)

    def set_config(self, config: AppConfig) -> None:
        self._current_config = config
        self.api_id_edit.setText(str(config.api_id))
        self.api_hash_edit.setText(config.api_hash)
        self.database_file_edit.setText(config.database_file)
        self.global_interval_spin.setValue(max(0, config.global_download_interval))
        self.jitter_spin.setValue(min(90, max(0, config.interval_jitter_percent)))
        self.files_per_turn_spin.setValue(max(1, config.files_per_turn))
        self.max_per_session_spin.setValue(max(0, config.max_downloads_per_session))
        self.max_concurrent_spin.setValue(max(1, config.max_concurrent_downloads))
        self.auto_check_check.setChecked(config.auto_check_enabled)
        self.auto_check_interval_spin.setValue(
            max(1, config.auto_check_interval_minutes)
        )
        self.minimize_to_tray_check.setChecked(config.minimize_to_tray)
        self.check_on_startup_check.setChecked(config.check_on_startup)
        self.mark_read_after_download_check.setChecked(config.mark_read_after_download)
        self.search_history_limit_spin.setValue(max(1, config.search_history_limit))
        self.calibredb_edit.setText(config.calibredb_path)
        self.ebook_meta_edit.setText(config.ebook_meta_path)

    def _build_config_from_form(self) -> AppConfig:
        try:
            api_id = int(self.api_id_edit.text().strip())
        except ValueError:
            raise ValueError("API ID deve ser um número inteiro válido.")

        return AppConfig(
            api_id=api_id,
            api_hash=self.api_hash_edit.text().strip(),
            database_file=(
                self.database_file_edit.text().strip() or "telegram_downloads.db"
            ),
            global_download_interval=self.global_interval_spin.value(),
            interval_jitter_percent=self.jitter_spin.value(),
            files_per_turn=self.files_per_turn_spin.value(),
            max_downloads_per_session=self.max_per_session_spin.value(),
            max_concurrent_downloads=self.max_concurrent_spin.value(),
            auto_check_enabled=self.auto_check_check.isChecked(),
            auto_check_interval_minutes=self.auto_check_interval_spin.value(),
            minimize_to_tray=self.minimize_to_tray_check.isChecked(),
            check_on_startup=self.check_on_startup_check.isChecked(),
            mark_read_after_download=self.mark_read_after_download_check.isChecked(),
            search_history_limit=self.search_history_limit_spin.value(),
            calibredb_path=self.calibredb_edit.text().strip() or "calibredb",
            ebook_meta_path=self.ebook_meta_edit.text().strip() or "ebook-meta",
            base_dir=self._current_config.base_dir,
        )

    def _on_save_clicked(self) -> None:
        try:
            new_config = self._build_config_from_form()
        except ValueError as exc:
            QMessageBox.warning(self, "Validação", str(exc))
            return

        errors = new_config.validate()
        if errors:
            QMessageBox.warning(
                self,
                "Configurações inválidas",
                "\n".join(f"• {err}" for err in errors),
            )
            return

        self._current_config = new_config
        self.config_saved.emit(new_config)
