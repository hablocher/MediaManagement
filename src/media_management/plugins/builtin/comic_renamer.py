"""Plugin nativo para renomear quadrinhos no padrão '<Série> #<NNN> (<Ano>).<ext>'."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Optional

from media_management.finder.sequential_selector import (
    extract_collection_name,
    extract_number_from_filename,
)
from media_management.integrations.pipeline import index_file_in_finder
from media_management.plugins.base import PluginContext, PluginResult, PostDownloadPlugin

_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_DECIMAL_ISSUE_RE = re.compile(r"#?\b(\d{1,4}\.\d+)\b")
_DUP_MARKER_RE = re.compile(r"\(\s*\d{1,2}\s*\)")


def format_issue_number(raw_num: float, original_stem: str) -> str:
    """Formata número da edição com 3 dígitos na parte inteira (ex.: '#001', '#016.5')."""
    dec_match = _DECIMAL_ISSUE_RE.search(original_stem)
    if dec_match and abs(float(dec_match.group(1)) - raw_num) < 1e-6:
        int_part, frac_part = dec_match.group(1).split(".", 1)
        return f"#{int(int_part):03d}.{frac_part}"
    if abs(raw_num - round(raw_num)) < 1e-6:
        return f"#{int(round(raw_num)):03d}"
    int_part, frac_part = str(raw_num).split(".", 1)
    return f"#{int(int_part):03d}.{frac_part}"


def extract_year(stem: str) -> Optional[str]:
    """Extrai o ano de lançamento (1900–2099) se presente no nome."""
    # Prefere ano entre parênteses primeiro
    paren_years = re.findall(r"\(((?:19|20)\d{2})\)", stem)
    if paren_years:
        return paren_years[-1]
    all_years = _YEAR_RE.findall(stem)
    return all_years[-1] if all_years else None


def clean_series_name(
    raw_stem: str,
    abbreviations: Optional[Dict[str, str]] = None,
) -> str:
    """Limpa tags de grupo, duplicatas, anos e numeração para extrair o nome da série."""
    name = raw_stem
    # Remove abreviações configuradas pelo usuário
    if abbreviations:
        for abbr, full in abbreviations.items():
            if abbr and abbr.lower() in name.lower():
                name = re.sub(re.escape(abbr), full, name, flags=re.IGNORECASE)

    # Remove prefixo de leitura temporariamente (preservado fora desta função)
    if name.startswith(("L_", "l_")):
        name = name[2:]

    # Remove tags entre [...] e (...) (créditos de scan, ano, marcador (2), etc.)
    name = re.sub(r"\[[^\]]*\]", " ", name)
    name = re.sub(r"\([^\)]*\)", " ", name)
    name = _DUP_MARKER_RE.sub(" ", name)
    name = re.sub(r"_+", " ", name)
    name = re.sub(r"\s+", " ", name).strip()

    series = extract_collection_name(name).strip(" -_.,;:")
    series = re.sub(r"\s+\d{1,4}(?:\.\d+)?\s*$", "", series).strip(" -_.,;:")
    series = re.sub(r"\s+", " ", series).strip()
    return series or name.strip()


def build_standardized_filename(
    file_path: Path,
    abbreviations: Optional[Dict[str, str]] = None,
) -> Optional[str]:
    """Retorna o novo nome padronizado ou ``None`` se não houver número de edição."""
    orig_stem = file_path.stem
    ext = file_path.suffix  # preserva extensão original (.cbr, .cbz, etc.)

    has_read_prefix = orig_stem.startswith(("L_", "l_"))
    prefix = "L_" if has_read_prefix else ""

    stem_no_prefix = orig_stem[2:] if has_read_prefix else orig_stem
    year = extract_year(stem_no_prefix)

    # Remove tags, parênteses e anos soltos antes de extrair o número da edição
    stem_for_num = re.sub(r"\[[^\]]*\]", " ", stem_no_prefix)
    stem_for_num = re.sub(r"\([^\)]*\)", " ", stem_for_num)
    stem_for_num = re.sub(r"\b(?:19|20)\d{2}\b", " ", stem_for_num)
    stem_for_num = re.sub(r"\s+", " ", stem_for_num).strip()

    dec_match = _DECIMAL_ISSUE_RE.search(stem_for_num)
    if dec_match:
        raw_num = float(dec_match.group(1))
        int_part, frac_part = dec_match.group(1).split(".", 1)
        issue_token = f"#{int(int_part):03d}.{frac_part}"
    else:
        # Prefere número arábico explícito (evita interpretar 'X' em 'X-Men' como romano 10)
        arabic_matches = re.findall(r"#?(\d{1,4})\b", stem_for_num)
        if arabic_matches:
            raw_num = float(int(arabic_matches[-1]))
            issue_token = f"#{int(arabic_matches[-1]):03d}"
        else:
            num_info = extract_number_from_filename(f"{stem_for_num}{ext}")
            if num_info is None:
                return None
            raw_num, _kind = num_info
            issue_token = format_issue_number(raw_num, stem_for_num)

    if raw_num < 0 or raw_num > 2000:
        return None

    series = clean_series_name(stem_no_prefix, abbreviations=abbreviations)
    if not series:
        return None

    year_part = f" ({year})" if year else ""
    return f"{prefix}{series} {issue_token}{year_part}{ext}"


class ComicRenamerPlugin(PostDownloadPlugin):
    """Renomeia quadrinhos para '<Nome da Série> #<NNN> (<Ano>).<ext>' preservando 'L_'."""

    plugin_id = "comic_renamer"
    display_name = "Renomeador de Quadrinhos (Padrão #NNN)"
    description = (
        "Padroniza nomes de quadrinhos no formato '[L_]<Nome da Série> #<NNN> (<Ano>).<ext>', "
        "preservando o prefixo L_ (lido), removendo tags de scan e sem sobrescrever duplicatas. "
        "Inicia em modo dry-run (simulate)."
    )
    supported_extensions = {".cbr", ".cbz", ".cb7", ".cbt"}

    def default_config(self) -> Dict[str, Any]:
        return {
            "mode": "simulate",  # "simulate" (dry-run) | "auto_rename"
            "abbreviations": {},
        }

    def process(self, ctx: PluginContext) -> PluginResult:
        abbrs = ctx.config.get("abbreviations")
        new_name = build_standardized_filename(
            ctx.file_path,
            abbreviations=abbrs if isinstance(abbrs, dict) else None,
        )
        if not new_name:
            return PluginResult(
                handled=False,
                action="skipped",
                reason="Não foi possível identificar número da edição para renomear.",
            )
        if new_name == ctx.file_path.name:
            return PluginResult(
                handled=False,
                action="skipped",
                reason="Arquivo já está no padrão de nomenclatura.",
            )

        dst_path = ctx.file_path.parent / new_name
        if dst_path.exists():
            return PluginResult(
                handled=False,
                action="needs_review",
                destination=str(dst_path),
                confidence=1.0,
                reason=f"Já existe arquivo com o nome padronizado (duplicata preservada): {new_name}",
            )

        mode = str(ctx.config.get("mode", "simulate"))
        if mode == "simulate":
            msg = f"[DRY-RUN] Renomearia '{ctx.file_path.name}' -> '{new_name}'"
            ctx.log(msg, "info")
            return PluginResult(
                handled=True,
                action="simulated",
                destination=str(dst_path),
                confidence=1.0,
                reason=msg,
            )

        os.rename(ctx.file_path, dst_path)
        index_file_in_finder(ctx.db, dst_path)
        ctx.log(f"Renomeado: '{ctx.file_path.name}' -> '{new_name}'", "success")
        return PluginResult(
            handled=True,
            action="moved",
            destination=str(dst_path),
            confidence=1.0,
            reason=f"Renomeado para '{new_name}'",
        )


__all__ = [
    "ComicRenamerPlugin",
    "build_standardized_filename",
    "clean_series_name",
    "extract_year",
    "format_issue_number",
]
