"""Página dedicada de Nuvem (WebDAV, Google Drive v3 e OneDrive Graph) em PyQt6."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from media_management.cloud import (
    CloudFile,
    CloudProvider,
    GoogleDriveClient,
    OneDriveClient,
    WebDAVClient,
)
from media_management.telegram.file_utils import format_bytes


class _CloudListWorker(QThread):
    finished_items = pyqtSignal(list)
    error_occurred = pyqtSignal(str)

    def __init__(self, provider: CloudProvider, folder: str, query: str, parent=None) -> None:
        super().__init__(parent)
        self._provider = provider
        self._folder = folder
        self._query = query

    def run(self) -> None:
        try:
            items = self._provider.list_files(folder=self._folder, query=self._query)
            self.finished_items.emit(items)
        except Exception as exc:
            self.error_occurred.emit(f"{type(exc).__name__}: {exc}")


class _CloudBytesWorker(QThread):
    finished_bytes = pyqtSignal(object, bytes)
    error_occurred = pyqtSignal(str)

    def __init__(self, provider: CloudProvider, item: CloudFile, parent=None) -> None:
        super().__init__(parent)
        self._provider = provider
        self._item = item

    def run(self) -> None:
        try:
            data = self._provider.download_bytes(self._item)
            self.finished_bytes.emit(self._item, data)
        except Exception as exc:
            self.error_occurred.emit(f"{type(exc).__name__}: {exc}")


class CloudTab(QWidget):
    """Lista, pré-visualiza e baixa arquivos da nuvem via APIs oficiais (sem placeholders)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._items: List[CloudFile] = []
        self._list_worker: Optional[_CloudListWorker] = None
        self._bytes_worker: Optional[_CloudBytesWorker] = None
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        title = QLabel("Nuvem (WebDAV / Google Drive / OneDrive)")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "Lista e pré-visualiza arquivos diretamente pelas APIs oficiais sem acionar "
            "sincronização local de placeholders. Credenciais ficam apenas em memória "
            "(ou em WEBDAV_USERNAME / WEBDAV_PASSWORD / GOOGLE_DRIVE_ACCESS_TOKEN / ONEDRIVE_ACCESS_TOKEN)."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Linha 1: provedor + URL/pasta + filtro
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Provedor:"))
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("WebDAV", "webdav")
        self.provider_combo.addItem("Google Drive (API v3)", "gdrive")
        self.provider_combo.addItem("OneDrive (Graph)", "onedrive")
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        row1.addWidget(self.provider_combo)

        row1.addWidget(QLabel("URL / Pasta:"))
        self.endpoint_edit = QLineEdit()
        self.endpoint_edit.setPlaceholderText("https://servidor/webdav (ou ID/caminho da pasta)")
        row1.addWidget(self.endpoint_edit, stretch=1)

        row1.addWidget(QLabel("Filtro:"))
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("opcional (ex.: .cbr, batman)")
        self.query_edit.returnPressed.connect(self._on_list)
        row1.addWidget(self.query_edit)
        layout.addLayout(row1)

        # Linha 2: credenciais em memória (mascaradas) + ações
        row2 = QHBoxLayout()
        self.user_lbl = QLabel("Usuário:")
        self.user_edit = QLineEdit()
        self.user_edit.setPlaceholderText("opcional ou WEBDAV_USERNAME")
        self.secret_lbl = QLabel("Senha / Token:")
        self.secret_edit = QLineEdit()
        self.secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_edit.setPlaceholderText("não salvo em disco (prefira variável de ambiente)")
        self.btn_list = QPushButton("Listar arquivos")
        self.btn_list.setObjectName("primaryButton")
        self.btn_list.clicked.connect(self._on_list)
        self.btn_preview = QPushButton("Pré-visualizar")
        self.btn_preview.clicked.connect(self._on_preview)
        self.btn_download = QPushButton("Baixar arquivo...")
        self.btn_download.setObjectName("successButton")
        self.btn_download.clicked.connect(self._on_download)
        row2.addWidget(self.user_lbl)
        row2.addWidget(self.user_edit)
        row2.addWidget(self.secret_lbl)
        row2.addWidget(self.secret_edit, stretch=1)
        row2.addWidget(self.btn_list)
        row2.addWidget(self.btn_preview)
        row2.addWidget(self.btn_download)
        layout.addLayout(row2)

        # Corpo: tabela + painel de prévia
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Nome", "Tipo", "Tamanho", "Modificado"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._on_row_double_click)
        splitter.addWidget(self.table)

        preview_box = QWidget()
        pv = QVBoxLayout(preview_box)
        pv.addWidget(QLabel("<b>Prévia em memória</b>"))
        self.preview_lbl = QLabel("Selecione um arquivo de imagem e clique em 'Pré-visualizar'.")
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_lbl.setWordWrap(True)
        self.preview_lbl.setMinimumWidth(280)
        pv.addWidget(self.preview_lbl, stretch=1)
        splitter.addWidget(preview_box)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, stretch=1)

        self.status_lbl = QLabel("Pronto.")
        self.status_lbl.setObjectName("pageSubtitle")
        layout.addWidget(self.status_lbl)
        self._on_provider_changed()

    def _on_provider_changed(self) -> None:
        prov = str(self.provider_combo.currentData() or "webdav")
        is_webdav = prov == "webdav"
        self.user_lbl.setVisible(is_webdav)
        self.user_edit.setVisible(is_webdav)
        if prov == "webdav":
            self.endpoint_edit.setPlaceholderText("https://servidor/webdav")
            self.secret_edit.setPlaceholderText("senha ou WEBDAV_PASSWORD")
        elif prov == "gdrive":
            self.endpoint_edit.setPlaceholderText("ID da pasta (vazio = root)")
            self.secret_edit.setPlaceholderText("token OAuth2 ou GOOGLE_DRIVE_ACCESS_TOKEN")
        else:
            self.endpoint_edit.setPlaceholderText("caminho da pasta (vazio = raiz)")
            self.secret_edit.setPlaceholderText("token OAuth2 ou ONEDRIVE_ACCESS_TOKEN")

    def _build_provider(self) -> CloudProvider:
        prov = str(self.provider_combo.currentData() or "webdav")
        if prov == "webdav":
            return WebDAVClient(
                base_url=self.endpoint_edit.text().strip(),
                username=self.user_edit.text().strip(),
                password=self.secret_edit.text(),
            )
        if prov == "gdrive":
            return GoogleDriveClient(access_token=self.secret_edit.text())
        return OneDriveClient(access_token=self.secret_edit.text())

    def _selected_item(self) -> Optional[CloudFile]:
        row = self.table.currentRow()
        if row < 0:
            return None
        cell = self.table.item(row, 0)
        idx = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else row
        if isinstance(idx, int) and 0 <= idx < len(self._items):
            return self._items[idx]
        return None

    def _on_list(self) -> None:
        if self._list_worker is not None:
            return
        prov_code = str(self.provider_combo.currentData() or "webdav")
        folder = "" if prov_code == "webdav" else self.endpoint_edit.text().strip()
        try:
            provider = self._build_provider()
        except Exception as exc:
            QMessageBox.warning(self, "Nuvem", str(exc))
            return
        self.btn_list.setEnabled(False)
        self.status_lbl.setText("Listando arquivos na nuvem...")
        worker = _CloudListWorker(provider, folder=folder, query=self.query_edit.text().strip(), parent=self)
        worker.finished_items.connect(self._on_items_loaded)
        worker.error_occurred.connect(self._on_error)
        worker.finished.connect(self._on_list_finished)
        self._list_worker = worker
        worker.start()

    def _on_items_loaded(self, items: List[CloudFile]) -> None:
        self._items = items
        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for idx, it in enumerate(items):
            r = self.table.rowCount()
            self.table.insertRow(r)
            name_item = QTableWidgetItem(f"[Pasta] {it.name}" if it.is_dir else it.name)
            name_item.setData(Qt.ItemDataRole.UserRole, idx)
            self.table.setItem(r, 0, name_item)
            self.table.setItem(r, 1, QTableWidgetItem("Pasta" if it.is_dir else (it.mime_type or Path(it.name).suffix)))
            self.table.setItem(r, 2, QTableWidgetItem("-" if it.is_dir else format_bytes(it.size)))
            self.table.setItem(r, 3, QTableWidgetItem(it.modified_at or "-"))
        self.table.setSortingEnabled(was_sorting)
        self.status_lbl.setText(f"{len(items)} item(ns) retornado(s).")

    def _on_list_finished(self) -> None:
        if self._list_worker is not None:
            self._list_worker.deleteLater()
            self._list_worker = None
        self.btn_list.setEnabled(True)

    def _on_row_double_click(self, _row: int, _col: int) -> None:
        item = self._selected_item()
        if item is not None and item.is_dir:
            prov_code = str(self.provider_combo.currentData() or "webdav")
            if prov_code == "gdrive":
                self.endpoint_edit.setText(item.remote_id)
            elif prov_code == "webdav":
                self.endpoint_edit.setText(item.remote_id if item.remote_id.startswith("http") else self.endpoint_edit.text().strip())
            else:
                self.endpoint_edit.setText(item.path.lstrip("/"))
            self._on_list()
        else:
            self._on_preview()

    def _on_preview(self) -> None:
        item = self._selected_item()
        if item is None or item.is_dir or self._bytes_worker is not None:
            return
        provider = self._build_provider()
        self.preview_lbl.setText(f"Baixando prévia de '{item.name}'...")
        worker = _CloudBytesWorker(provider, item, parent=self)
        worker.finished_bytes.connect(self._on_preview_bytes)
        worker.error_occurred.connect(self._on_error)
        worker.finished.connect(self._on_bytes_finished)
        self._bytes_worker = worker
        worker.start()

    def _on_preview_bytes(self, item: CloudFile, data: bytes) -> None:
        pix = QPixmap()
        if pix.loadFromData(data):
            self.preview_lbl.setPixmap(
                pix.scaled(
                    320,
                    420,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self.status_lbl.setText(f"Prévia carregada em memória: {item.name} ({format_bytes(len(data))})")
        else:
            self.preview_lbl.setText(
                f"Arquivo: {item.name}\nTamanho: {format_bytes(len(data))}\n\n"
                "(Sem prévia de imagem direta para este formato.)"
            )

    def _on_download(self) -> None:
        item = self._selected_item()
        if item is None or item.is_dir:
            return
        dest_dir = QFileDialog.getExistingDirectory(self, "Escolher pasta de destino")
        if not dest_dir:
            return
        try:
            dest = self._build_provider().download_to(item, dest_dir)
            self.status_lbl.setText(f"Baixado: {dest}")
            QMessageBox.information(self, "Nuvem", f"Arquivo salvo em:\n{dest}")
        except Exception as exc:
            self._on_error(f"{type(exc).__name__}: {exc}")

    def _on_bytes_finished(self) -> None:
        if self._bytes_worker is not None:
            self._bytes_worker.deleteLater()
            self._bytes_worker = None

    def _on_error(self, msg: str) -> None:
        self.status_lbl.setText(f"Erro: {msg}")
        QMessageBox.warning(self, "Nuvem", msg)


__all__ = ["CloudTab"]
