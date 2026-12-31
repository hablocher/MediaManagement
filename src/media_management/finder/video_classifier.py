"""Classificador heurístico de arquivos de vídeo: Filme vs. Série.

Padrões baseados nas convenções mais comuns em PT-BR e EN (incluindo análise
agregada de ``suggestion_pool``): ``NxN`` (ex.: ``1x3``, ``01x02``), ``SxxExx``,
``TxxEyy``, ``Ep/Episódio/Cap``, ``Temporada/Season`` e ``Sxx``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_COMMON_RESOLUTIONS = {
    (3840, 2160),
    (2560, 1440),
    (1920, 1080),
    (1280, 720),
    (1024, 576),
    (854, 480),
    (720, 480),
    (640, 480),
    (640, 360),
}

_SXXEXX_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])S(?P<season>\d{1,2})\s*[._-]?\s*E(?P<ep>\d{1,3})(?:[-E]\d{1,3})?(?:$|[\s._\-\]\)])"
)
_TXXEYY_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])T(?P<season>\d{1,2})\s*[._-]?\s*EP?(?P<ep>\d{1,3})(?:$|[\s._\-\]\)])"
)
_NXNN_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])(?P<season>\d{1,2})\s*x\s*(?P<ep>\d{1,3})(?:$|[\s._\-\]\)])"
)
_EP_WORD_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])(?:ep|epis[oó]dio|cap(?:[ií]tulo)?)\.?\s*(?P<ep>\d{1,4})(?:$|[\s._\-\]\)])"
)
_SEASON_WORD_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])(?:(?P<s1>\d{1,2})[ªa]?\s*(?:temporada|temp\.?)|(?:temporada|season|temp\.?)\s*(?P<s2>\d{1,2}))(?:$|[\s._\-\]\)])"
)
_SEASON_ONLY_RE = re.compile(r"(?i)(?:^|[\s._\-\[\(])S(?P<season>\d{1,2})(?:$|[\s._\-\]\)])")
_STANDALONE_EP_RE = re.compile(r"(?i)(?:^|[\s._\-\[\(])E(?P<ep>\d{2,3})(?:$|[\s._\-\]\)])")
_CARTOON_RE = re.compile(
    r"(?i)(?:^|[\s._\-\[\(])(?:desenhos?|cartoons?|anima[cç][aã]o|animados?|animation|animes?|ova|ona|toons?)(?:$|[\s._\-\]\)])"
)
_DASH_EP_RE = re.compile(r"\s-\s*(?P<ep>\d{2,3})(?:\s|$|\.|\[|\()")


@dataclass(frozen=True)
class VideoClassification:
    """Resultado da classificação de um arquivo de vídeo."""

    kind: str  # "cartoon" | "series" | "movie"
    reason: str
    season: Optional[int] = None
    episode: Optional[int] = None

    @property
    def badge(self) -> str:
        prefix = "Desenho" if self.kind == "cartoon" else ("Série" if self.kind == "series" else "Filme")
        if self.kind in ("series", "cartoon"):
            if self.season is not None and self.episode is not None:
                return f"{prefix} (T{self.season:02d}E{self.episode:02d})"
            if self.episode is not None:
                return f"{prefix} (Ep {self.episode:02d})"
            if self.season is not None:
                return f"{prefix} (T{self.season:02d})"
        return prefix


def _detect_cartoon(filename: str, caption: str = "", channel_name: str = "") -> Optional[str]:
    for text, source in ((filename, "nome"), (caption, "legenda"), (channel_name, "canal")):
        if text and _CARTOON_RE.search(text):
            return source
    return None


def classify_video(
    filename: str, caption: str = "", channel_name: str = ""
) -> VideoClassification:
    """Classifica um arquivo de vídeo como ``cartoon``, ``series`` ou ``movie``."""
    stem = Path(str(filename)).stem
    cartoon_src = _detect_cartoon(stem, caption=caption or "", channel_name=channel_name or "")
    season: Optional[int] = None
    episode: Optional[int] = None
    base_kind = "movie"
    reason = "Sem padrão de série/episódio"

    for text, source in ((stem, "nome"), (caption or "", "legenda")):
        if not text:
            continue
        m = _SXXEXX_RE.search(text)
        if m:
            base_kind, reason = "series", f"Padrão SxxExx ({source})"
            season, episode = int(m.group("season")), int(m.group("ep"))
            break
        m = _TXXEYY_RE.search(text)
        if m:
            base_kind, reason = "series", f"Padrão TxxEyy ({source})"
            season, episode = int(m.group("season")), int(m.group("ep"))
            break
        for m in _NXNN_RE.finditer(text):
            s_val, e_val = int(m.group("season")), int(m.group("ep"))
            if (s_val, e_val) in _COMMON_RESOLUTIONS or s_val == 0:
                continue
            base_kind, reason = "series", f"Padrão NxN ({source})"
            season, episode = s_val, e_val
            break
        if base_kind == "series":
            break
        m = _EP_WORD_RE.search(text)
        if m:
            base_kind, reason = "series", f"Marcador de episódio ({source})"
            episode = int(m.group("ep"))
            break
        m = _SEASON_WORD_RE.search(text)
        if m:
            s_raw = m.group("s1") or m.group("s2")
            base_kind, reason = "series", f"Marcador de temporada ({source})"
            season = int(s_raw) if s_raw else None
            break

    if base_kind == "movie":
        m = _SEASON_ONLY_RE.search(stem)
        if m and 1 <= int(m.group("season")) <= 50:
            base_kind, reason = "series", "Indicador de temporada (Sxx)"
            season = int(m.group("season"))
        else:
            m = _STANDALONE_EP_RE.search(stem)
            if m:
                base_kind, reason = "series", "Indicador de episódio (Exx)"
                episode = int(m.group("ep"))
            else:
                m = _DASH_EP_RE.search(stem)
                if m:
                    ep_val = int(m.group("ep"))
                    if 1 <= ep_val <= 999 and ep_val not in (264, 265, 360, 480, 720):
                        base_kind, reason = "series", "Numeração de episódio após hífen"
                        episode = ep_val

    if cartoon_src is not None:
        return VideoClassification(
            kind="cartoon",
            reason=f"Desenho/animação ({cartoon_src})",
            season=season,
            episode=episode,
        )
    return VideoClassification(kind=base_kind, reason=reason, season=season, episode=episode)


def is_cartoon_filename(
    filename: str, caption: str = "", channel_name: str = ""
) -> bool:
    """Atalho booleano para verificar se o vídeo parece ser um desenho animado."""
    return classify_video(filename, caption=caption, channel_name=channel_name).kind == "cartoon"


def is_series_filename(filename: str, caption: str = "") -> bool:
    """Atalho booleano para verificar se o vídeo parece ser uma série."""
    return classify_video(filename, caption=caption).kind == "series"


__all__ = [
    "VideoClassification",
    "classify_video",
    "is_cartoon_filename",
    "is_series_filename",
]
