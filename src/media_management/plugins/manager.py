"""Gerenciador de plugins pós-download persistido no UnifiedDatabase."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from media_management.database import UnifiedDatabase
from media_management.plugins.base import (
    PluginContext,
    PluginResult,
    PostDownloadPlugin,
    detect_media_type,
)

_PLUGIN_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS plugin_configs (
    plugin_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 100,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plugin_actions_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plugin_id TEXT NOT NULL,
    action TEXT NOT NULL,
    src_path TEXT NOT NULL,
    dst_path TEXT,
    confidence REAL NOT NULL DEFAULT 0.0,
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'done',
    created_at TEXT NOT NULL
);
"""


class PluginManager:
    """Registra, configura, executa e audita plugins pós-download."""

    def __init__(self, db: UnifiedDatabase) -> None:
        self.db = db
        self._plugins: Dict[str, PostDownloadPlugin] = {}
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.db.finder.transaction() as conn:
            conn.executescript(_PLUGIN_SCHEMA_SQL)

    def register(
        self,
        plugin: PostDownloadPlugin,
        enabled_by_default: bool = True,
        priority: int = 100,
    ) -> None:
        """Registra um plugin e cria sua linha padrão em ``plugin_configs`` se ausente."""
        self._plugins[plugin.plugin_id] = plugin
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO plugin_configs (plugin_id, enabled, priority, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    plugin.plugin_id,
                    1 if enabled_by_default else 0,
                    int(priority),
                    json.dumps(plugin.default_config(), ensure_ascii=False),
                    now_iso,
                ),
            )

    def list_plugins(self) -> List[Dict[str, Any]]:
        """Lista todos os plugins registrados com seu estado persistido."""
        rows = {
            str(r["plugin_id"]): dict(r)
            for r in self.db.finder._conn.execute("SELECT * FROM plugin_configs").fetchall()
        }
        items: List[Dict[str, Any]] = []
        for pid, plugin in self._plugins.items():
            row = rows.get(pid, {})
            try:
                cfg = json.loads(row.get("config_json") or "{}")
            except (TypeError, ValueError):
                cfg = plugin.default_config()
            items.append(
                {
                    "plugin_id": pid,
                    "display_name": plugin.display_name or pid,
                    "description": plugin.description,
                    "enabled": bool(row.get("enabled", 1)),
                    "priority": int(row.get("priority", 100)),
                    "config": cfg,
                    "supported_extensions": sorted(plugin.supported_extensions),
                }
            )
        items.sort(key=lambda x: (x["priority"], x["plugin_id"]))
        return items

    def get_plugin_config(self, plugin_id: str) -> Dict[str, Any]:
        """Obtém a configuração atual de um plugin (mesclada com o padrão)."""
        plugin = self._plugins.get(plugin_id)
        base = plugin.default_config() if plugin else {}
        row = self.db.finder._conn.execute(
            "SELECT config_json FROM plugin_configs WHERE plugin_id = ?",
            (plugin_id,),
        ).fetchone()
        if row and row["config_json"]:
            try:
                loaded = json.loads(row["config_json"])
                if isinstance(loaded, dict):
                    base.update(loaded)
            except (TypeError, ValueError):
                pass
        return base

    def save_plugin_settings(
        self,
        plugin_id: str,
        enabled: bool,
        priority: int,
        config: Dict[str, Any],
    ) -> None:
        """Salva estado e configuração JSON de um plugin no SQLite."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self.db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT INTO plugin_configs (plugin_id, enabled, priority, config_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(plugin_id) DO UPDATE SET
                    enabled = excluded.enabled,
                    priority = excluded.priority,
                    config_json = excluded.config_json,
                    updated_at = excluded.updated_at
                """,
                (
                    plugin_id,
                    1 if enabled else 0,
                    int(priority),
                    json.dumps(config, ensure_ascii=False),
                    now_iso,
                ),
            )

    def _record_action(
        self,
        plugin_id: str,
        src_path: str,
        result: PluginResult,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        status = "pending_review" if result.action == "needs_review" else "done"
        with self.db.finder.transaction() as conn:
            conn.execute(
                """
                INSERT INTO plugin_actions_log
                    (plugin_id, action, src_path, dst_path, confidence, reason, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plugin_id,
                    result.action,
                    src_path,
                    result.destination,
                    float(result.confidence),
                    result.reason,
                    status,
                    now_iso,
                ),
            )

    def process_file(
        self,
        file_path: str | Path,
        channel_id: Optional[int] = None,
        channel_name: str = "",
        log: Optional[Callable[[str, str], None]] = None,
    ) -> List[PluginResult]:
        """Executa plugins habilitados por ordem de prioridade, encadeando movimentações."""
        current_path = Path(file_path)
        media_type = detect_media_type(current_path)
        logger = log or (lambda _msg, _level="info": None)
        results: List[PluginResult] = []

        for meta in self.list_plugins():
            if not meta["enabled"]:
                continue
            plugin = self._plugins[meta["plugin_id"]]
            if not plugin.supports_file(current_path):
                continue
            ctx = PluginContext(
                file_path=current_path,
                media_type=media_type,
                db=self.db,
                config=self.get_plugin_config(meta["plugin_id"]),
                channel_id=channel_id,
                channel_name=channel_name,
                log=logger,
            )
            try:
                res = plugin.process(ctx)
            except Exception as exc:
                res = PluginResult(
                    handled=False,
                    action="error",
                    reason=f"{type(exc).__name__}: {exc}",
                )
                logger(f"[{plugin.plugin_id}] Erro: {res.reason}", "error")
            self._record_action(plugin.plugin_id, str(current_path), res)
            results.append(res)
            if res.handled and res.action == "imported":
                break
            if res.handled and res.action == "moved" and res.destination:
                next_path = Path(res.destination)
                if next_path.exists():
                    current_path = next_path
        return results

    def list_actions(
        self,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Lista histórico de ações registradas em ``plugin_actions_log``."""
        if status:
            rows = self.db.finder._conn.execute(
                """
                SELECT * FROM plugin_actions_log
                WHERE status = ?
                ORDER BY id DESC LIMIT ?
                """,
                (status, limit),
            ).fetchall()
        else:
            rows = self.db.finder._conn.execute(
                "SELECT * FROM plugin_actions_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_action_status(self, action_id: int, new_status: str) -> None:
        with self.db.finder.transaction() as conn:
            conn.execute(
                "UPDATE plugin_actions_log SET status = ? WHERE id = ?",
                (new_status, int(action_id)),
            )

    def undo_move(self, action_id: int) -> tuple[bool, str]:
        """Desfaz uma movimentação registrada se o arquivo de destino existir."""
        row = self.db.finder._conn.execute(
            "SELECT * FROM plugin_actions_log WHERE id = ?",
            (int(action_id),),
        ).fetchone()
        if row is None:
            return False, "Ação não encontrada."
        if row["action"] != "moved" or not row["dst_path"]:
            return False, "Apenas ações do tipo 'moved' podem ser desfeitas."
        src = Path(row["src_path"])
        dst = Path(row["dst_path"])
        if not dst.exists():
            return False, f"Arquivo de destino não encontrado: {dst}"
        if src.exists():
            return False, f"Já existe arquivo no caminho original: {src}"
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dst), str(src))
        self.update_action_status(action_id, "undone")
        return True, f"Movimentação desfeita: {src}"


__all__ = ["PluginManager"]
