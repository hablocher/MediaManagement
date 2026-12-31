"""Plugin inteligente de organização de quadrinhos e filmes (regras + Gemini API opcional)."""

from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from media_management.finder.sequential_selector import extract_collection_name
from media_management.integrations.pipeline import index_file_in_finder
from media_management.plugins.base import (
    PluginContext,
    PluginResult,
    PostDownloadPlugin,
    detect_media_type,
)

GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


def _normalize(text: str) -> str:
    """Remove acentos, pontuação extra e coloca em minúsculas para comparação."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    ascii_text = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-zA-Z0-9]+", " ", ascii_text).strip().lower()
    return cleaned


def _scan_candidate_folders(root: Path, max_depth: int = 3) -> List[Path]:
    """Lista subpastas existentes até ``max_depth`` usando ``os.scandir()``."""
    if not root.exists() or not root.is_dir():
        return []
    candidates: List[Path] = []
    stack: List[Tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        if depth >= max_depth:
            continue
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        sub = Path(entry.path)
                        candidates.append(sub)
                        stack.append((sub, depth + 1))
        except OSError:
            continue
    return candidates


_STOPWORDS = {
    "a", "o", "as", "os", "e", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "um", "uma", "para", "com", "por",
    "the", "of", "and", "in", "on", "to", "vol", "volume", "ed",
}


def _score_folder(collection_norm: str, filename_norm: str, folder_name_norm: str) -> float:
    """Calcula pontuação determinística entre arquivo e nome da pasta.

    Ignora pastas de 1–2 caracteres (ex.: índices alfabéticos ``A``..``Z``) e
    palavras muito curtas/stopwords (ex.: ``e``, ``de``, ``o``) para evitar
    falsos positivos como ``Terry e os Piratas`` → pasta ``E``.
    """
    if not folder_name_norm or len(folder_name_norm) < 3:
        return 0.0
    if folder_name_norm in _STOPWORDS:
        return 0.0
    if collection_norm and collection_norm == folder_name_norm:
        return 0.96
    if collection_norm and len(folder_name_norm) >= 4:
        if folder_name_norm in collection_norm or collection_norm in folder_name_norm:
            return 0.86
    tokens_file = {t for t in filename_norm.split() if len(t) >= 3 and t not in _STOPWORDS}
    tokens_folder = {t for t in folder_name_norm.split() if len(t) >= 3 and t not in _STOPWORDS}
    if not tokens_folder:
        return 0.0
    overlap = len(tokens_file & tokens_folder)
    if overlap == 0:
        return 0.0
    ratio = overlap / len(tokens_folder)
    if ratio >= 1.0 and len(tokens_folder) >= 2:
        return 0.85
    if ratio >= 0.75 and len(tokens_folder) >= 2:
        return 0.65
    if ratio >= 1.0 and len(next(iter(tokens_folder))) >= 5:
        return 0.70
    return min(0.50, ratio * 0.5)


def _is_within_root(candidate: Path, root: Path) -> bool:
    """Protege contra path traversal garantindo que o destino esteja dentro da raiz."""
    try:
        return candidate.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def _ask_gemini_folder(
    filename: str,
    rel_candidates: List[str],
    model: str = "gemini-2.5-flash",
    timeout: int = 12,
) -> Optional[Tuple[str, float, str]]:
    """Consulta opcional à API do Gemini enviando APENAS nome do arquivo e pastas relativas."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not rel_candidates:
        return None
    prompt = (
        "Você é um organizador de biblioteca de mídia. "
        "Escolha a pasta de destino mais adequada para o arquivo abaixo usando APENAS "
        "uma das pastas candidatas fornecidas. Responda SOMENTE em JSON válido no formato:\n"
        '{"folder": "<caminho_relativo_exato_ou_null>", "confidence": 0.0, "reason": "<curto>"}\n\n'
        f"Arquivo: {filename}\n"
        "Pastas candidatas:\n"
        + "\n".join(f"- {c}" for c in rel_candidates[:40])
    )
    url = GEMINI_API_URL.format(model=model)
    try:
        resp = requests.post(
            url,
            params={"key": api_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.1},
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.IGNORECASE | re.MULTILINE).strip()
        parsed = json.loads(text)
        folder = parsed.get("folder")
        if not folder or folder not in rel_candidates:
            return None
        conf = max(0.0, min(1.0, float(parsed.get("confidence", 0.0))))
        reason = str(parsed.get("reason", "Sugestão Gemini"))
        return (folder, conf, reason)
    except Exception:
        return None


class SmartOrganizerPlugin(PostDownloadPlugin):
    """Move quadrinhos/filmes baixados para pastas organizadas usando regras + Gemini opcional."""

    plugin_id = "smart_organizer"
    display_name = "Organizador Inteligente (Quadrinhos / Filmes)"
    description = (
        "Analisa arquivos baixados e sugere ou move para subpastas existentes "
        "usando regras determinísticas e fallback opcional via Gemini API "
        "(usa GEMINI_API_KEY do ambiente). Inicia em modo dry-run (simulate)."
    )
    supported_extensions = {
        ".cbr", ".cbz", ".cb7", ".cbt",
        ".mkv", ".mp4", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v",
    }

    def default_config(self) -> Dict[str, Any]:
        return {
            "mode": "simulate",  # "simulate" (dry-run) | "ask" | "auto_move"
            "confidence_threshold": 0.75,
            "max_depth": 3,
            "comic_target_root": "",
            "movie_target_root": "",
            "use_ai": False,
            "gemini_model": "gemini-2.5-flash",
        }

    def _target_root_for(self, media_type: str, cfg: Dict[str, Any]) -> Optional[Path]:
        key = "comic_target_root" if media_type == "comic" else "movie_target_root"
        raw = str(cfg.get(key, "") or "").strip()
        return Path(raw) if raw else None

    def process(self, ctx: PluginContext) -> PluginResult:
        cfg = ctx.config
        media_type = ctx.media_type if ctx.media_type in {"comic", "movie"} else detect_media_type(ctx.file_path)
        root = self._target_root_for(media_type, cfg)
        if root is None:
            return PluginResult(
                handled=False,
                action="skipped",
                reason=f"Pasta raiz de destino não configurada para '{media_type}'.",
            )
        if not root.exists() or not root.is_dir():
            return PluginResult(
                handled=False,
                action="needs_review",
                reason=f"Pasta raiz de destino indisponível: {root}",
            )

        candidates = _scan_candidate_folders(root, max_depth=int(cfg.get("max_depth", 3)))
        if not candidates:
            return PluginResult(
                handled=False,
                action="needs_review",
                reason=f"Nenhuma subpasta encontrada em {root}",
            )

        collection = extract_collection_name(ctx.file_path.name)
        col_norm = _normalize(collection)
        file_norm = _normalize(ctx.file_path.stem)

        scored: List[Tuple[float, Path]] = []
        for folder in candidates:
            score = _score_folder(col_norm, file_norm, _normalize(folder.name))
            if score > 0:
                scored.append((score, folder))
        scored.sort(key=lambda x: x[0], reverse=True)

        threshold = float(cfg.get("confidence_threshold", 0.75))
        best_folder: Optional[Path] = scored[0][1] if scored else None
        best_conf: float = scored[0][0] if scored else 0.0
        reason = f"Correspondência determinística para '{collection}'" if best_folder else ""

        suggestions = [str(f) for _, f in scored[:3]]

        # Camada 2: Gemini API opcional somente se Camada 1 ficar abaixo do limiar
        if best_conf < threshold and bool(cfg.get("use_ai", False)):
            rel_pool = [
                str(f.relative_to(root)).replace("\\", "/")
                for _, f in (scored[:40] if scored else [(0.0, c) for c in candidates[:40]])
            ]
            ai_res = _ask_gemini_folder(
                filename=ctx.file_path.name,
                rel_candidates=rel_pool,
                model=str(cfg.get("gemini_model", "gemini-2.5-flash")),
            )
            if ai_res is not None:
                rel_choice, ai_conf, ai_reason = ai_res
                ai_path = root / rel_choice
                if _is_within_root(ai_path, root) and ai_path.is_dir():
                    best_folder = ai_path
                    best_conf = ai_conf
                    reason = f"Gemini: {ai_reason}"
                    if str(ai_path) not in suggestions:
                        suggestions.insert(0, str(ai_path))

        if best_folder is None or best_conf < threshold:
            return PluginResult(
                handled=False,
                action="needs_review",
                destination=str(best_folder / ctx.file_path.name) if best_folder else None,
                confidence=best_conf,
                reason=reason or "Confiança insuficiente para mover automaticamente.",
                suggestions=suggestions,
            )

        dst_file = best_folder / ctx.file_path.name
        if not _is_within_root(dst_file, root):
            return PluginResult(
                handled=False,
                action="error",
                reason="Destino inválido fora da pasta raiz permitida (proteção path traversal).",
            )

        if dst_file.exists():
            return PluginResult(
                handled=False,
                action="needs_review",
                destination=str(dst_file),
                confidence=best_conf,
                reason=f"Já existe arquivo com mesmo nome no destino: {dst_file}",
                suggestions=suggestions,
            )

        mode = str(cfg.get("mode", "simulate"))
        if mode == "simulate":
            msg = f"[DRY-RUN] Moveria para {dst_file} (confiança {best_conf:.0%})"
            ctx.log(msg, "info")
            return PluginResult(
                handled=True,
                action="simulated",
                destination=str(dst_file),
                confidence=best_conf,
                reason=f"{msg} — {reason}",
                suggestions=suggestions,
            )
        if mode == "ask":
            return PluginResult(
                handled=False,
                action="needs_review",
                destination=str(dst_file),
                confidence=best_conf,
                reason=f"Aguardando aprovação manual ({best_conf:.0%}) — {reason}",
                suggestions=suggestions,
            )

        # mode == "auto_move"
        shutil.move(str(ctx.file_path), str(dst_file))
        index_file_in_finder(ctx.db, dst_file)
        ctx.log(f"Movido para {dst_file} ({best_conf:.0%})", "success")
        return PluginResult(
            handled=True,
            action="moved",
            destination=str(dst_file),
            confidence=best_conf,
            reason=reason,
            suggestions=suggestions,
        )
