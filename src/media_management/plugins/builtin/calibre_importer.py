"""Plugin nativo de importação de livros para o Calibre."""

from __future__ import annotations

from typing import Any, Dict

from media_management.plugins.base import PluginContext, PluginResult, PostDownloadPlugin


class CalibreImporterPlugin(PostDownloadPlugin):
    """Encapsula a importação de ebooks (.epub, .mobi, .azw3, .pdf) para o Calibre."""

    plugin_id = "calibre_importer"
    display_name = "Importador Calibre (Livros)"
    description = (
        "Importa livros baixados automaticamente para a biblioteca Calibre configurada "
        "(usa calibredb configurado no módulo Telegram)."
    )
    supported_extensions = {".epub", ".mobi", ".azw", ".azw3", ".fb2", ".lit", ".pdf"}

    def default_config(self) -> Dict[str, Any]:
        return {
            "mode": "simulate",  # "simulate" | "auto_import"
            "library_path": "",
            "calibredb_path": "calibredb",
        }

    def process(self, ctx: PluginContext) -> PluginResult:
        mode = str(ctx.config.get("mode", "simulate"))
        library_path = str(ctx.config.get("library_path", "") or "").strip()
        if not library_path:
            return PluginResult(
                handled=False,
                action="skipped",
                reason="Nenhuma biblioteca Calibre configurada no plugin.",
            )
        if mode == "simulate":
            msg = f"[DRY-RUN] Livro seria importado para Calibre ({library_path}): {ctx.file_path.name}"
            ctx.log(msg, "info")
            return PluginResult(
                handled=True,
                action="simulated",
                destination=library_path,
                confidence=1.0,
                reason=msg,
            )

        from media_management.calibre.service import CalibreService
        from media_management.telegram.config import AppConfig

        calibredb = str(ctx.config.get("calibredb_path", "calibredb") or "calibredb")
        cfg = AppConfig(calibre_library_path=library_path, calibredb_path=calibredb)
        service = CalibreService(cfg, log_callback=lambda m: ctx.log(m, "info"))
        result = service.add_to_library(str(ctx.file_path))
        if result.status == "imported":
            cid = result.matched_ids[0] if result.matched_ids else None
            return PluginResult(
                handled=True,
                action="imported",
                destination=library_path,
                confidence=1.0,
                reason=f"Importado no Calibre (id={cid}).",
            )
        if result.status == "duplicate":
            return PluginResult(
                handled=True,
                action="skipped",
                destination=library_path,
                confidence=1.0,
                reason=f"Livro já existe no Calibre: {result.message}",
            )
        return PluginResult(
            handled=False,
            action="needs_review",
            reason=f"Falha ao importar no Calibre: {result.message}",
        )
