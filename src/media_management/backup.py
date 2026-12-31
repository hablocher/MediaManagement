"""Exportação e importação de backup JSON das configurações (sem segredos)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from media_management.database import UnifiedDatabase

_SECRET_KEY_TOKENS = ("api_id", "api_hash", "token", "secret", "password", "key")


def _is_secret_key(key: str) -> bool:
    low = key.lower()
    return any(tok in low for tok in _SECRET_KEY_TOKENS)


def export_settings_backup(db: UnifiedDatabase, target_path: str | Path) -> Dict[str, int]:
    """Exporta configurações não secretas, presets, favoritos e configs de plugins."""
    raw_settings = db.finder.get_all_settings()
    safe_settings = {
        k: v for k, v in raw_settings.items() if not _is_secret_key(str(k))
    }

    presets = []
    try:
        rows = db.finder._conn.execute("SELECT name, config_json FROM filter_presets").fetchall()
        for r in rows:
            presets.append({"name": str(r[0]), "config_json": str(r[1])})
    except Exception:
        pass

    plugins = []
    try:
        rows = db.finder._conn.execute(
            "SELECT plugin_id, enabled, priority, config_json FROM plugin_configs"
        ).fetchall()
        for r in rows:
            plugins.append(
                {
                    "plugin_id": str(r[0]),
                    "enabled": int(r[1]),
                    "priority": int(r[2]),
                    "config_json": str(r[3]),
                }
            )
    except Exception:
        pass

    payload: Dict[str, Any] = {
        "format": "mediamanagement-backup-v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "settings": safe_settings,
        "filter_presets": presets,
        "plugin_configs": plugins,
    }
    out = Path(target_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "settings": len(safe_settings),
        "filter_presets": len(presets),
        "plugin_configs": len(plugins),
    }


def import_settings_backup(db: UnifiedDatabase, source_path: str | Path) -> Dict[str, int]:
    """Restaura configurações não secretas, presets e configs de plugins de um JSON."""
    data = json.loads(Path(source_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Arquivo de backup inválido.")

    settings = data.get("settings") or {}
    imported_settings = 0
    if isinstance(settings, dict):
        safe = {
            str(k): v for k, v in settings.items() if not _is_secret_key(str(k))
        }
        if safe:
            db.finder.set_many_settings(safe)
            imported_settings = len(safe)

    imported_presets = 0
    presets = data.get("filter_presets") or []
    if isinstance(presets, list):
        with db.finder.transaction() as conn:
            for item in presets:
                if not isinstance(item, dict) or not item.get("name"):
                    continue
                conn.execute(
                    """
                    INSERT INTO filter_presets (name, config_json)
                    VALUES (?, ?)
                    ON CONFLICT(name) DO UPDATE SET config_json = excluded.config_json
                    """,
                    (str(item["name"]), str(item.get("config_json") or "{}")),
                )
                imported_presets += 1

    imported_plugins = 0
    plugins = data.get("plugin_configs") or []
    if isinstance(plugins, list):
        now_iso = datetime.now(timezone.utc).isoformat()
        with db.finder.transaction() as conn:
            for item in plugins:
                if not isinstance(item, dict) or not item.get("plugin_id"):
                    continue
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
                        str(item["plugin_id"]),
                        int(item.get("enabled", 1)),
                        int(item.get("priority", 100)),
                        str(item.get("config_json") or "{}"),
                        now_iso,
                    ),
                )
                imported_plugins += 1

    return {
        "settings": imported_settings,
        "filter_presets": imported_presets,
        "plugin_configs": imported_plugins,
    }


__all__ = ["export_settings_backup", "import_settings_backup"]
