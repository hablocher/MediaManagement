"""Helpers compartilhados pelas abas e diálogos do Media Finder."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, List


def open_path_default(path: str) -> None:
    """Abre um arquivo usando o aplicativo padrão do sistema operacional."""
    if sys.platform.startswith("win"):
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def parse_csv_list(raw: Any, strip_leading_dot: bool = False) -> List[str]:
    """Converte string separada por vírgulas ou lista em lista limpa de strings."""
    items = raw if isinstance(raw, list) else str(raw or "").split(",")
    cleaned = [str(item).strip() for item in items if str(item).strip()]
    if strip_leading_dot:
        cleaned = [item.lstrip(".") for item in cleaned if item.lstrip(".")]
    return cleaned


__all__ = ["open_path_default", "parse_csv_list"]
