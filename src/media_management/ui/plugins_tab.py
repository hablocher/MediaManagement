"""Aba PyQt6 de gerenciamento de Plugins, Triagem Manual e Histórico/Undo."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from media_management.finder.file_picker import open_folder
from media_management.finder.missing_issues import MissingIssueSeries, find_missing_issues
from media_management.integrations.pipeline import index_file_in_finder
from media_management.plugins.manager import PluginManager


class _MissingIssuesWorker(QThread):
    finished_scan = pyqtSignal(list)

    def __init__(self, root_path: str, max_depth: int = 4, parent=None) -> None:
        super().__init__(parent)
        self.root_path = root_path
        self.max_depth = max_depth

    def run(self) -> None:
        self.finished_scan.emit(find_missing_issues(self.root_path, max_depth=self.max_depth))


class PluginsTab(QWidget):
    """Gerencia plugins pós-download, triagem manual, edições faltantes e desfazer."""

    search_in_telegram_requested = pyqtSignal(str)

    def __init__(self, manager: PluginManager, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._plugins_meta: List[Dict[str, Any]] = []
        self._review_actions: List[Dict[str, Any]] = []
        self._history_actions: List[Dict[str, Any]] = []
        self._missing_items: List[MissingIssueSeries] = []
        self._scan_worker: Optional[_MissingIssuesWorker] = None
        self._build_ui()
        self.refresh_all()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)

        self.tabs = QTabWidget()

        # Aba 1: Plugins Instalados
        installed_page = QWidget()
        i_layout = QHBoxLayout(installed_page)
        splitter = QSplitter()

        self.plugins_list = QListWidget()
        self.plugins_list.currentRowChanged.connect(self._on_plugin_selected)
        splitter.addWidget(self.plugins_list)

        editor = QWidget()
        e_layout = QVBoxLayout(editor)
        self.plugin_title_lbl = QLabel("Selecione um plugin")
        self.plugin_title_lbl.setObjectName("pageTitle")
        self.plugin_desc_lbl = QLabel("")
        self.plugin_desc_lbl.setObjectName("pageSubtitle")
        self.plugin_desc_lbl.setWordWrap(True)
        e_layout.addWidget(self.plugin_title_lbl)
        e_layout.addWidget(self.plugin_desc_lbl)

        opts_row = QHBoxLayout()
        self.enabled_chk = QCheckBox("Habilitado")
        opts_row.addWidget(self.enabled_chk)
        opts_row.addWidget(QLabel("Prioridade:"))
        self.priority_spin = QSpinBox()
        self.priority_spin.setRange(1, 999)
        opts_row.addWidget(self.priority_spin)
        opts_row.addStretch()
        e_layout.addLayout(opts_row)

        e_layout.addWidget(QLabel("Configuração (JSON):"))
        self.config_editor = QPlainTextEdit()
        self.config_editor.setObjectName("logOutput")
        e_layout.addWidget(self.config_editor, stretch=1)

        save_row = QHBoxLayout()
        btn_run_file = QPushButton("Executar em arquivo...")
        btn_run_file.clicked.connect(self._run_plugins_on_file)
        btn_run_folder = QPushButton("Executar em pasta...")
        btn_run_folder.clicked.connect(self._run_plugins_on_folder)
        save_row.addWidget(btn_run_file)
        save_row.addWidget(btn_run_folder)
        save_row.addStretch()
        btn_save = QPushButton("Salvar Plugin")
        btn_save.setObjectName("primaryButton")
        btn_save.clicked.connect(self._save_selected_plugin)
        save_row.addWidget(btn_save)
        e_layout.addLayout(save_row)

        splitter.addWidget(editor)
        splitter.setSizes([280, 560])
        i_layout.addWidget(splitter)
        self.tabs.addTab(installed_page, "Plugins Instalados")

        # Aba 2: Triagem Manual
        review_page = QWidget()
        r_layout = QVBoxLayout(review_page)
        r_layout.addWidget(
            QLabel(
                "Arquivos que não foram movidos automaticamente (baixa confiança, "
                "conflito de nome ou modo 'ask')."
            )
        )
        self.review_list = QListWidget()
        r_layout.addWidget(self.review_list, stretch=1)
        r_btns = QHBoxLayout()
        btn_approve = QPushButton("Aprovar e Mover")
        btn_approve.setObjectName("primaryButton")
        btn_approve.clicked.connect(self._approve_review)
        btn_choose_dir = QPushButton("Escolher pasta...")
        btn_choose_dir.clicked.connect(self._choose_folder_and_move)
        btn_ignore = QPushButton("Ignorar")
        btn_ignore.clicked.connect(self._ignore_review)
        btn_open_src = QPushButton("Abrir pasta de origem")
        btn_open_src.clicked.connect(self._open_review_folder)
        btn_r_refresh = QPushButton("Atualizar")
        btn_r_refresh.clicked.connect(self.refresh_all)
        r_btns.addWidget(btn_approve)
        r_btns.addWidget(btn_choose_dir)
        r_btns.addWidget(btn_ignore)
        r_btns.addWidget(btn_open_src)
        r_btns.addStretch()
        r_btns.addWidget(btn_r_refresh)
        r_layout.addLayout(r_btns)
        self.tabs.addTab(review_page, "Triagem Manual")

        # Aba 3: Histórico & Desfazer
        hist_page = QWidget()
        h_layout = QVBoxLayout(hist_page)
        self.history_list = QListWidget()
        h_layout.addWidget(self.history_list, stretch=1)
        h_btns = QHBoxLayout()
        btn_undo = QPushButton("Desfazer movimentação")
        btn_undo.setObjectName("dangerButton")
        btn_undo.clicked.connect(self._undo_selected)
        btn_h_refresh = QPushButton("Atualizar")
        btn_h_refresh.clicked.connect(self.refresh_all)
        h_btns.addWidget(btn_undo)
        h_btns.addStretch()
        h_btns.addWidget(btn_h_refresh)
        h_layout.addLayout(h_btns)
        self.tabs.addTab(hist_page, "Histórico && Desfazer")

        # Aba 4: Edições Faltantes (Quadrinhos)
        missing_page = QWidget()
        m_layout = QVBoxLayout(missing_page)
        m_row = QHBoxLayout()
        m_row.addWidget(QLabel("Pasta raiz:"))
        self.missing_root_edit = QLineEdit()
        org_cfg = self.manager.get_plugin_config("smart_organizer")
        self.missing_root_edit.setText(str(org_cfg.get("comic_target_root", "") or ""))
        btn_m_browse = QPushButton("Procurar...")
        btn_m_browse.clicked.connect(self._browse_missing_root)
        self.btn_m_scan = QPushButton("Escanear Faltantes")
        self.btn_m_scan.setObjectName("primaryButton")
        self.btn_m_scan.clicked.connect(self._start_missing_scan)
        m_row.addWidget(self.missing_root_edit, stretch=1)
        m_row.addWidget(btn_m_browse)
        m_row.addWidget(self.btn_m_scan)
        m_layout.addLayout(m_row)

        self.missing_status_lbl = QLabel("")
        self.missing_status_lbl.setObjectName("pageSubtitle")
        m_layout.addWidget(self.missing_status_lbl)

        self.missing_list = QListWidget()
        m_layout.addWidget(self.missing_list, stretch=1)

        m_btns = QHBoxLayout()
        btn_m_search = QPushButton("Buscar faltantes no Telegram")
        btn_m_search.setObjectName("successButton")
        btn_m_search.clicked.connect(self._search_selected_missing)
        btn_m_open = QPushButton("Abrir pasta da série")
        btn_m_open.clicked.connect(self._open_selected_missing_folder)
        m_btns.addWidget(btn_m_search)
        m_btns.addWidget(btn_m_open)
        m_btns.addStretch()
        m_layout.addLayout(m_btns)
        self.tabs.addTab(missing_page, "Edições Faltantes")

        self.tabs.currentChanged.connect(lambda _idx: self.refresh_all())
        root.addWidget(self.tabs, stretch=1)

    def refresh_all(self) -> None:
        prev_row = self.plugins_list.currentRow()
        self._plugins_meta = self.manager.list_plugins()
        self.plugins_list.blockSignals(True)
        self.plugins_list.clear()
        for meta in self._plugins_meta:
            state = "Ativo" if meta["enabled"] else "Inativo"
            self.plugins_list.addItem(f"[{state}] {meta['display_name']} (p={meta['priority']})")
        self.plugins_list.blockSignals(False)
        if self._plugins_meta:
            idx = prev_row if 0 <= prev_row < len(self._plugins_meta) else 0
            self.plugins_list.setCurrentRow(idx)
            self._on_plugin_selected(idx)

        self._review_actions = self.manager.list_actions(status="pending_review", limit=200)
        self.review_list.clear()
        for act in self._review_actions:
            dst = act.get("dst_path") or "(sem destino sugerido)"
            self.review_list.addItem(
                f"[{act['plugin_id']}] {Path(act['src_path']).name} -> {dst} | {act.get('reason', '')}"
            )

        self._history_actions = self.manager.list_actions(limit=200)
        self.history_list.clear()
        for act in self._history_actions:
            dst = f" -> {act['dst_path']}" if act.get("dst_path") else ""
            self.history_list.addItem(
                f"[{act['status']}] {act['plugin_id']} | {act['action']}: "
                f"{Path(act['src_path']).name}{dst} ({act.get('confidence', 0):.0%})"
            )

    def _on_plugin_selected(self, row: int) -> None:
        if not (0 <= row < len(self._plugins_meta)):
            return
        meta = self._plugins_meta[row]
        self.plugin_title_lbl.setText(meta["display_name"])
        self.plugin_desc_lbl.setText(meta.get("description", ""))
        self.enabled_chk.setChecked(bool(meta["enabled"]))
        self.priority_spin.setValue(int(meta["priority"]))
        self.config_editor.setPlainText(
            json.dumps(meta.get("config", {}), indent=2, ensure_ascii=False)
        )

    def _save_selected_plugin(self) -> None:
        row = self.plugins_list.currentRow()
        if not (0 <= row < len(self._plugins_meta)):
            return
        pid = self._plugins_meta[row]["plugin_id"]
        try:
            cfg = json.loads(self.config_editor.toPlainText() or "{}")
            if not isinstance(cfg, dict):
                raise ValueError("A configuração precisa ser um objeto JSON.")
        except Exception as exc:
            QMessageBox.warning(self, "JSON inválido", str(exc))
            return
        self.manager.save_plugin_settings(
            plugin_id=pid,
            enabled=self.enabled_chk.isChecked(),
            priority=self.priority_spin.value(),
            config=cfg,
        )
        self.refresh_all()
        QMessageBox.information(self, "Plugins", f"Configuração de '{pid}' salva.")

    def _run_plugins_on_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(self, "Selecionar arquivo para executar plugins")
        if not file_path:
            return
        results = self.manager.process_file(file_path)
        self.refresh_all()
        summary = "\n".join(f"• {r.action}: {r.reason}" for r in results) or "Nenhum plugin aplicável."
        QMessageBox.information(self, "Execução Manual de Plugins", summary)

    def _run_plugins_on_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar pasta para executar plugins")
        if not folder:
            return
        count = 0
        actions = 0
        for entry in sorted(Path(folder).iterdir()):
            if entry.is_file():
                res = self.manager.process_file(entry)
                count += 1
                actions += len(res)
        self.refresh_all()
        QMessageBox.information(
            self,
            "Execução Manual de Plugins",
            f"Processados {count} arquivo(s) ({actions} execução(ões) de plugin).\n"
            "Veja os detalhes em 'Triagem Manual' e 'Histórico & Desfazer'.",
        )

    def _approve_review(self) -> None:
        row = self.review_list.currentRow()
        if not (0 <= row < len(self._review_actions)):
            return
        act = self._review_actions[row]
        src = Path(act["src_path"])
        dst_raw = act.get("dst_path")
        if not dst_raw:
            QMessageBox.information(self, "Triagem", "Não há destino sugerido para este item.")
            return
        dst = Path(dst_raw)
        if dst.is_dir():
            dst = dst / src.name
        if not src.exists():
            QMessageBox.warning(self, "Triagem", f"Arquivo de origem não encontrado: {src}")
            return
        if dst.exists():
            QMessageBox.warning(self, "Triagem", f"Já existe arquivo no destino: {dst}")
            return
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        index_file_in_finder(self.manager.db, dst)
        self.manager.update_action_status(int(act["id"]), "approved_moved")
        self.refresh_all()

    def _choose_folder_and_move(self) -> None:
        row = self.review_list.currentRow()
        if not (0 <= row < len(self._review_actions)):
            return
        act = self._review_actions[row]
        src = Path(act["src_path"])
        if not src.exists():
            QMessageBox.warning(self, "Triagem", f"Arquivo de origem não encontrado: {src}")
            return
        folder = QFileDialog.getExistingDirectory(self, "Escolher pasta de destino")
        if not folder:
            return
        dst = Path(folder) / src.name
        if dst.exists():
            QMessageBox.warning(self, "Triagem", f"Já existe arquivo no destino: {dst}")
            return
        shutil.move(str(src), str(dst))
        index_file_in_finder(self.manager.db, dst)
        self.manager.update_action_status(int(act["id"]), "manual_moved")
        self.refresh_all()

    def _ignore_review(self) -> None:
        row = self.review_list.currentRow()
        if 0 <= row < len(self._review_actions):
            self.manager.update_action_status(int(self._review_actions[row]["id"]), "ignored")
            self.refresh_all()

    def _open_review_folder(self) -> None:
        row = self.review_list.currentRow()
        if 0 <= row < len(self._review_actions):
            open_folder(self._review_actions[row]["src_path"])

    def _undo_selected(self) -> None:
        row = self.history_list.currentRow()
        if not (0 <= row < len(self._history_actions)):
            return
        act_id = int(self._history_actions[row]["id"])
        ok, msg = self.manager.undo_move(act_id)
        if ok:
            QMessageBox.information(self, "Desfazer", msg)
        else:
            QMessageBox.warning(self, "Desfazer", msg)
        self.refresh_all()

    # ---------- Edições Faltantes ----------

    def _browse_missing_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecionar pasta raiz de quadrinhos")
        if folder:
            self.missing_root_edit.setText(folder)

    def _start_missing_scan(self) -> None:
        root = self.missing_root_edit.text().strip()
        if not root or not Path(root).exists():
            QMessageBox.information(self, "Edições Faltantes", "Informe uma pasta raiz válida.")
            return
        if self._scan_worker is not None:
            return
        self.btn_m_scan.setEnabled(False)
        self.missing_status_lbl.setText(f"Escaneando {root}...")
        self._scan_worker = _MissingIssuesWorker(root, max_depth=4, parent=self)
        self._scan_worker.finished_scan.connect(self._on_missing_scan_done)
        self._scan_worker.finished.connect(self._cleanup_scan_worker)
        self._scan_worker.start()

    def _on_missing_scan_done(self, items: List[MissingIssueSeries]) -> None:
        self._missing_items = items
        self.missing_list.clear()
        for item in items:
            miss_str = ", ".join(f"#{n:02d}" for n in item.missing_numbers[:10])
            if len(item.missing_numbers) > 10:
                miss_str += f" (+{len(item.missing_numbers) - 10})"
            found_str = ", ".join(f"#{n:02d}" for n in item.found_numbers[:6])
            self.missing_list.addItem(
                f"{item.series_name} — falta(m): {miss_str} (tem {found_str}) | {item.folder}"
            )
        self.missing_status_lbl.setText(
            f"Varredura concluída: {len(items)} série(s) com edições faltantes."
        )

    def _cleanup_scan_worker(self) -> None:
        if self._scan_worker is not None:
            self._scan_worker.deleteLater()
            self._scan_worker = None
        self.btn_m_scan.setEnabled(True)

    def _search_selected_missing(self) -> None:
        row = self.missing_list.currentRow()
        if not (0 <= row < len(self._missing_items)):
            return
        item = self._missing_items[row]
        if item.missing_numbers:
            query = item.suggested_query()
            self.search_in_telegram_requested.emit(query)

    def _open_selected_missing_folder(self) -> None:
        row = self.missing_list.currentRow()
        if 0 <= row < len(self._missing_items):
            open_folder(self._missing_items[row].folder)


__all__ = ["PluginsTab"]
