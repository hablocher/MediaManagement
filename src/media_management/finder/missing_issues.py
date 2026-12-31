"""Detector determinístico de edições/números faltantes em pastas de quadrinhos."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set, Tuple

from media_management.finder.sequential_selector import (
    extract_collection_name,
    extract_number_from_filename,
)

_COMIC_EXTS = {".cbr", ".cbz", ".cb7", ".cbt", ".pdf"}


def _norm_key(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    ascii_txt = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"[^a-zA-Z0-9]+", " ", ascii_txt).strip().lower()


def clean_search_title(name: str) -> str:
    """Extrai o título limpo para busca global no Telegram.

    Remove tags entre colchetes/parênteses (ex.: ``[Grafipar]``, ``(2024)``),
    subtítulos após `` - `` (ex.: ``- Sertão e Pampas``) e numerações soltas.
    """
    txt = name or ""
    txt = re.sub(r"\[[^\]]*\]", " ", txt)
    txt = re.sub(r"\([^\)]*\)", " ", txt)
    txt = re.split(r"\s+-\s+", txt, maxsplit=1)[0]
    txt = re.sub(r"#\d+.*$", " ", txt)
    txt = re.sub(r"\b(?:vol(?:ume)?|cap(?:itulo)?|ch(?:apter)?|part(?:e)?|ed(?:icao)?)\.?\s*\d+.*$", " ", txt, flags=re.IGNORECASE)
    txt = re.sub(r"\s+\d{1,4}\s*$", " ", txt)
    txt = re.sub(r"[_]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" -_.,;:")
    return txt or name.strip()


@dataclass
class MissingIssueSeries:
    """Representa uma série com números faltantes em uma pasta."""

    folder: str
    series_name: str
    found_numbers: List[int]
    missing_numbers: List[int]

    def suggested_query(self, issue_number: int | None = None, max_numbers: int = 5) -> str:
        clean_title = clean_search_title(self.series_name)
        if issue_number is not None:
            return f"{clean_title} {issue_number:02d}"
        nums = self.missing_numbers[:max_numbers]
        if len(nums) == 1:
            return f"{clean_title} {nums[0]:02d}"
        if nums:
            or_expr = " OR ".join(f"{n:02d}" for n in nums)
            return f"{clean_title} ({or_expr})"
        return clean_title


def find_missing_issues(
    root_path: str | Path,
    max_depth: int = 4,
    min_series_size: int = 2,
) -> List[MissingIssueSeries]:
    """Escaneia ``root_path`` e detecta lacunas de numeração por série/pasta.

    Inclui o caso de faltar o ``#01`` quando existem ``#02, #03, #04`` (desde
    que o menor número encontrado seja ``<= 3``).
    """
    root = Path(root_path)
    if not root.exists() or not root.is_dir():
        return []

    findings: List[MissingIssueSeries] = []
    stack: List[Tuple[Path, int]] = [(root, 0)]

    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            continue

        # Agrupa arquivos da pasta atual por série normalizada
        series_map: Dict[str, Tuple[str, Set[int]]] = {}
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.name.startswith("."):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if depth < max_depth:
                            stack.append((Path(entry.path), depth + 1))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    ext = os.path.splitext(entry.name)[1].lower()
                    if ext not in _COMIC_EXTS:
                        continue
                    num_info = extract_number_from_filename(entry.name)
                    if num_info is None:
                        continue
                    num_val, _kind = num_info
                    if num_val < 1 or abs(num_val - round(num_val)) > 1e-6:
                        continue
                    issue_num = int(round(num_val))
                    if issue_num > 2000:  # ignora anos (ex.: 2024)
                        continue
                    col_name = extract_collection_name(entry.name).strip()
                    key = _norm_key(col_name)
                    if len(key) < 3:
                        continue
                    display_name, nums = series_map.get(key, (col_name, set()))
                    nums.add(issue_num)
                    series_map[key] = (display_name, nums)
        except OSError:
            continue

        for display_name, nums in series_map.values():
            if len(nums) < min_series_size:
                continue
            min_n = min(nums)
            max_n = max(nums)
            if max_n - min_n > 300:
                continue
            start_n = 1 if min_n <= 3 else min_n
            missing = [n for n in range(start_n, max_n + 1) if n not in nums]
            if missing:
                findings.append(
                    MissingIssueSeries(
                        folder=str(current),
                        series_name=display_name,
                        found_numbers=sorted(nums),
                        missing_numbers=missing,
                    )
                )

    findings.sort(key=lambda item: (item.series_name.lower(), item.folder.lower()))
    return findings


__all__ = ["MissingIssueSeries", "clean_search_title", "find_missing_issues"]
