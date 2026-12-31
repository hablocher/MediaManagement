"""Plugin nativo de verificação básica de integridade (magic bytes / ZIP) pós-download."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, Dict, Tuple

from media_management.plugins.base import PluginContext, PluginResult, PostDownloadPlugin

_ZIP_EXTS = {".cbz", ".epub", ".zip"}
_RAR_EXTS = {".cbr", ".rar"}
_PDF_EXTS = {".pdf"}
_RAR_SIGNATURES = (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")


def validate_file_integrity(file_path: Path) -> Tuple[bool, str]:
    """Verifica se o arquivo não está vazio e possui cabeçalho válido para seu formato."""
    if not file_path.is_file():
        return False, "Arquivo não encontrado."
    size = file_path.stat().st_size
    if size <= 0:
        return False, "Arquivo vazio (0 bytes)."

    ext = file_path.suffix.lower()
    if ext in _ZIP_EXTS:
        if not zipfile.is_zipfile(file_path):
            return False, f"Cabeçalho ZIP inválido para '{ext}'."
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                if not zf.namelist():
                    return False, "Arquivo ZIP/CBZ/EPUB sem conteúdo."
        except zipfile.BadZipFile:
            return False, "Arquivo ZIP/CBZ/EPUB corrompido."
        return True, "Integridade ZIP/CBZ/EPUB OK."

    if ext in _RAR_EXTS:
        with open(file_path, "rb") as fh:
            header = fh.read(8)
        if not any(header.startswith(sig) for sig in _RAR_SIGNATURES):
            # Alguns .cbr são ZIP renomeados — aceita se for ZIP válido
            if zipfile.is_zipfile(file_path):
                return True, "CBR válido (formato ZIP interno)."
            return False, "Cabeçalho RAR inválido para arquivo .cbr/.rar."
        return True, "Integridade RAR/CBR OK."

    if ext in _PDF_EXTS:
        with open(file_path, "rb") as fh:
            header = fh.read(5)
        if header != b"%PDF-":
            return False, "Cabeçalho PDF inválido (ausente '%PDF-')."
        return True, "Integridade PDF OK."

    return True, "Formato sem validação estrutural específica."


class IntegrityCheckerPlugin(PostDownloadPlugin):
    """Detecta arquivos corrompidos/vazios antes de importar no Calibre ou mover."""

    plugin_id = "integrity_checker"
    display_name = "Verificador de Integridade (Pós-Download)"
    description = (
        "Valida cabeçalho e estrutura básica de .cbz, .cbr, .epub, .pdf e .zip "
        "após o download, enviando arquivos suspeitos para Triagem Manual."
    )
    supported_extensions = _ZIP_EXTS | _RAR_EXTS | _PDF_EXTS

    def default_config(self) -> Dict[str, Any]:
        return {"enabled_check": True}

    def process(self, ctx: PluginContext) -> PluginResult:
        ok, reason = validate_file_integrity(ctx.file_path)
        if ok:
            return PluginResult(handled=False, action="skipped", reason=reason)
        ctx.log(f"[INTEGRIDADE] Arquivo suspeito: {ctx.file_path.name} — {reason}", "warning")
        return PluginResult(
            handled=False,
            action="needs_review",
            confidence=1.0,
            reason=f"Falha de integridade: {reason}",
        )


__all__ = ["IntegrityCheckerPlugin", "validate_file_integrity"]
