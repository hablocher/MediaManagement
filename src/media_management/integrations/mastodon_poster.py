"""Publicação padronizada no Mastodon (REST API) com capa opcional, sem dependências extras.

Credenciais são lidas **exclusivamente** de variáveis de ambiente:
- ``MASTODON_INSTANCE_URL`` (ex.: ``https://mastodon.social``)
- ``MASTODON_ACCESS_TOKEN`` (escopos ``write:statuses`` e ``write:media``)
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from media_management.database import UnifiedDatabase
from media_management.finder.video_classifier import classify_video

_log = logging.getLogger(__name__)

DEFAULT_TEMPLATES = {
    "comic": "📚 Acabei de ler: {title} #quadrinhos #hq",
    "book": "📖 Acabei de ler: {title} #livros #leitura",
    "movie": "🎬 Acabei de assistir: {title} #filmes #cinema",
    "series": "📺 Acabei de assistir: {title} #series",
    "cartoon": "🎨 Acabei de assistir: {title} #animacao #desenhos",
}
MAX_POST_LEN = 500
POST_FOOTER = "Copyright MediaManagement — https://github.com/hablocher/MediaManagement"
MAX_MEDIA_BYTES = 8_000_000  # ~8 MB

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_LEADING_READ_RE = re.compile(r"^(?:L_|l_|W_|w_)")
_BRACKETS_RE = re.compile(r"\[[^\]]*\]")
_PAREN_GROUP_RE = re.compile(
    r"\((?=[^)]*(?:scans?|digital|só\s*quadrinhos|so\s*quadrinhos|telegram|hq|tradu[cç]|gibis|comics?))[^)]*\)",
    re.IGNORECASE,
)
_VIDEO_NOISE_RE = re.compile(
    r"(?i)\b(?:480p|576p|720p|1080p|2160p|4k|hdr|bluray|bdrip|brrip|dvdrip|web[._-]?dl|"
    r"webrip|hdtv|x264|x265|h264|h265|hevc|avc|aac|ac3|dts|dublado|legendado|dual|"
    r"multi|remux|repack|proper|extended|unrated|handjob|yify|rarbg)\b"
)


@dataclass
class MastodonPostResult:
    ok: bool
    message: str
    status_id: Optional[str] = None
    url: Optional[str] = None
    text: str = ""
    media_uploaded: bool = False


def get_env_credentials() -> tuple[str, str]:
    """Lê ``(instance_url, access_token)`` exclusivamente de variáveis de ambiente."""
    instance = os.environ.get("MASTODON_INSTANCE_URL", "").strip().rstrip("/")
    token = os.environ.get("MASTODON_ACCESS_TOKEN", "").strip()
    return instance, token


def has_required_credentials() -> bool:
    instance, token = get_env_credentials()
    return bool(instance and token)


def sanitize_media_title(filename_or_path: str, media_type: str = "comic") -> str:
    """Extrai um título limpo e público (sem caminhos, prefixos, extensões ou tags)."""
    name = Path(str(filename_or_path)).stem
    name = _LEADING_READ_RE.sub("", name)
    name = _BRACKETS_RE.sub(" ", name)
    name = _PAREN_GROUP_RE.sub(" ", name)
    name = name.replace("_", " ")
    if media_type in ("movie", "series", "cartoon"):
        name = name.replace(".", " ")
        name = _VIDEO_NOISE_RE.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" -_.,;:")
    return name


def _resolve_post_kind(filename_or_path: str, media_type: str) -> str:
    if media_type == "movie":
        try:
            vinfo = classify_video(Path(str(filename_or_path)).name)
            if vinfo.kind in ("series", "cartoon"):
                return vinfo.kind
        except Exception:
            pass
        return "movie"
    return media_type if media_type in DEFAULT_TEMPLATES else "comic"


def format_media_post(
    filename_or_path: str,
    media_type: str = "comic",
    template: Optional[str] = None,
) -> str:
    """Monta o texto padronizado do post garantindo limite de 500 caracteres."""
    kind = _resolve_post_kind(filename_or_path, media_type)
    title = sanitize_media_title(filename_or_path, media_type=kind)
    if not title:
        return ""
    tpl = (template or DEFAULT_TEMPLATES.get(kind, DEFAULT_TEMPLATES["comic"])).strip()
    if "{title}" not in tpl:
        tpl = f"{tpl} {{title}}".strip()
    footer_block = f"\n\n{POST_FOOTER}"
    body_limit = max(20, MAX_POST_LEN - len(footer_block))
    rendered = tpl.replace("{title}", title).strip()
    if len(rendered) > body_limit:
        overflow = len(rendered) - body_limit + 1
        short_title = title[:-overflow].rstrip(" -_.,;:") + "…" if overflow < len(title) else ""
        rendered = tpl.replace("{title}", short_title).strip()[:body_limit]
    return f"{rendered}{footer_block}"


def _guess_mime(ext: str) -> str:
    ext = ext.lower()
    if ext == ".png":
        return "image/png"
    if ext == ".webp":
        return "image/webp"
    return "image/jpeg"


def _extract_image_from_zip(
    zf: zipfile.ZipFile, prefer_cover_name: bool = False
) -> Optional[tuple[bytes, str, str]]:
    candidates = [
        info
        for info in zf.infolist()
        if not info.is_dir() and Path(info.filename).suffix.lower() in _IMAGE_EXTS
    ]
    if not candidates:
        return None
    if prefer_cover_name:
        cover_first = [c for c in candidates if "cover" in Path(c.filename).stem.lower()]
        if cover_first:
            candidates = cover_first
    candidates.sort(key=lambda info: info.filename.lower())
    chosen = candidates[0]
    try:
        data = zf.read(chosen)
    except Exception:
        return None
    if not data or len(data) > MAX_MEDIA_BYTES:
        return None
    ext = Path(chosen.filename).suffix.lower()
    return (data, Path(chosen.filename).name or f"cover{ext}", _guess_mime(ext))


def _extract_yac_cover(
    db: UnifiedDatabase, file_path: str | Path
) -> Optional[tuple[bytes, str, str]]:
    """Busca a capa já gerada pelo YACReaderLibrary (``covers/<hash>.jpg``) em modo read-only."""
    from media_management.finder.library_checker import _configured_libraries, _resolve_yac_db

    p = Path(file_path)
    libs = _configured_libraries(db, "yac_libraries", "yac_library_path")
    if not libs:
        return None

    p_norm = str(p).replace("\\", "/").lower()
    for _lib_name, lib_str in libs:
        lib_path = Path(lib_str)
        lib_root = lib_path.parent if lib_path.name.lower() == ".yacreaderlibrary" else lib_path
        root_norm = str(lib_root).replace("\\", "/").rstrip("/").lower()
        if not root_norm or not p_norm.startswith(root_norm + "/"):
            continue
        ydb = _resolve_yac_db(lib_str)
        if ydb is None:
            continue
        try:
            rel = "/" + p.relative_to(lib_root).as_posix()
        except ValueError:
            continue
        unprefixed = _LEADING_READ_RE.sub("", p.name)
        rel_alt = "/" + (p.parent / unprefixed).relative_to(lib_root).as_posix() if unprefixed != p.name else rel
        candidates = [rel] if rel_alt == rel else [rel, rel_alt]

        try:
            con = sqlite3.connect(ydb.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        except sqlite3.Error:
            continue
        try:
            row = None
            for cand_rel in candidates:
                row = con.execute(
                    """
                    SELECT ci.hash
                    FROM comic c
                    JOIN comic_info ci ON ci.id = c.comicInfoId
                    WHERE lower(c.path) = lower(?)
                    LIMIT 1
                    """,
                    (cand_rel,),
                ).fetchone()
                if row and row[0]:
                    break
            if not row or not row[0]:
                continue
            cov_hash = str(row[0]).strip()
            for iext in (".jpg", ".jpeg", ".png", ".webp"):
                cov_path = ydb.parent / "covers" / f"{cov_hash}{iext}"
                if cov_path.is_file():
                    data = cov_path.read_bytes()
                    if 0 < len(data) <= MAX_MEDIA_BYTES:
                        return (data, cov_path.name, _guess_mime(iext))
        except (sqlite3.Error, OSError):
            continue
        finally:
            con.close()
    return None


def extract_cover_image(
    file_path: str | Path,
    db: Optional[UnifiedDatabase] = None,
) -> Optional[tuple[bytes, str, str]]:
    """Extrai ``(bytes, filename, mime_type)`` da capa (priorizando cache do YAC se ``db`` for informado)."""
    if db is not None:
        yac_cov = _extract_yac_cover(db, file_path)
        if yac_cov is not None:
            return yac_cov

    p = Path(file_path)
    if not p.is_file():
        return None
    ext = p.suffix.lower()

    if ext in {".cbz", ".zip", ".epub"}:
        try:
            with zipfile.ZipFile(p, "r") as zf:
                return _extract_image_from_zip(zf, prefer_cover_name=(ext == ".epub"))
        except Exception:
            return None

    if ext in {".cbr", ".rar"}:
        try:
            import rarfile  # type: ignore

            with rarfile.RarFile(p, "r") as rf:
                imgs = [
                    info
                    for info in rf.infolist()
                    if not info.is_dir() and Path(info.filename).suffix.lower() in _IMAGE_EXTS
                ]
                if not imgs:
                    return None
                imgs.sort(key=lambda info: info.filename.lower())
                chosen = imgs[0]
                data = rf.read(chosen)
                if not data or len(data) > MAX_MEDIA_BYTES:
                    return None
                iext = Path(chosen.filename).suffix.lower()
                return (data, Path(chosen.filename).name or f"cover{iext}", _guess_mime(iext))
        except Exception:
            return None

    parent = p.parent
    if parent.is_dir():
        stems = [
            p.stem.lower(),
            _LEADING_READ_RE.sub("", p.stem).lower(),
            "poster",
            "cover",
            "folder",
        ]
        for stem in stems:
            for iext in (".jpg", ".jpeg", ".png", ".webp"):
                cand = parent / f"{stem}{iext}"
                if cand.is_file():
                    try:
                        data = cand.read_bytes()
                        if 0 < len(data) <= MAX_MEDIA_BYTES:
                            return (data, cand.name, _guess_mime(iext))
                    except OSError:
                        continue
    return None


def _upload_media(
    instance_url: str,
    token: str,
    image_bytes: bytes,
    filename: str,
    mime_type: str,
    timeout: int = 25,
) -> Optional[str]:
    """Faz upload da capa via ``POST /api/v2/media`` e retorna ``media_id``."""
    boundary = f"----MediaManagement{secrets.token_hex(12)}"
    body = b"".join(
        [
            f"--{boundary}\r\n".encode("ascii"),
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode("utf-8"),
            f"Content-Type: {mime_type}\r\n\r\n".encode("ascii"),
            image_bytes,
            f"\r\n--{boundary}--\r\n".encode("ascii"),
        ]
    )
    req = urllib.request.Request(
        f"{instance_url}/api/v2/media",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "MediaManagement/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            mid = str(data.get("id") or "").strip()
            return mid or None
    except Exception as exc:
        _log.warning("Mastodon media upload failed: %s", exc)
        return None


def post_status(
    text: str,
    cover_image: Optional[tuple[bytes, str, str]] = None,
    visibility: str = "public",
    timeout: int = 15,
) -> MastodonPostResult:
    """Publica um status no Mastodon via ``POST /api/v1/statuses``."""
    clean_text = (text or "").strip()
    if not clean_text:
        return MastodonPostResult(ok=False, message="Texto do post vazio.")

    instance_url, token = get_env_credentials()
    if not (instance_url and token):
        return MastodonPostResult(
            ok=False,
            message=(
                "Credenciais do Mastodon ausentes nas variáveis de ambiente "
                "(MASTODON_INSTANCE_URL e MASTODON_ACCESS_TOKEN)."
            ),
            text=clean_text,
        )

    media_id: Optional[str] = None
    if cover_image is not None:
        media_id = _upload_media(
            instance_url, token, cover_image[0], cover_image[1], cover_image[2]
        )

    payload_obj: dict = {"status": clean_text, "visibility": visibility}
    if media_id:
        payload_obj["media_ids"] = [media_id]

    req = urllib.request.Request(
        f"{instance_url}/api/v1/statuses",
        data=json.dumps(payload_obj).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "MediaManagement/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
            sid = str(data.get("id") or "") or None
            url = str(data.get("url") or "") or None
            return MastodonPostResult(
                ok=True,
                message=f"Publicado no Mastodon (id={sid})." if sid else "Publicado no Mastodon.",
                status_id=sid,
                url=url,
                text=clean_text,
                media_uploaded=bool(media_id),
            )
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return MastodonPostResult(
            ok=False,
            message=f"Erro HTTP {exc.code} ao publicar no Mastodon: {body[:200]}",
            text=clean_text,
        )
    except Exception as exc:
        return MastodonPostResult(
            ok=False,
            message=f"Falha ao publicar no Mastodon: {exc}",
            text=clean_text,
        )


def post_media_consumed_if_enabled(
    db: UnifiedDatabase,
    file_path_or_name: str,
    media_type: str = "comic",
    *,
    async_send: bool = True,
    on_done: Optional[Callable[[MastodonPostResult], None]] = None,
) -> Optional[MastodonPostResult]:
    """Publica no Mastodon (com capa quando disponível) se ``mastodon_auto_post`` estiver ativo."""
    if not bool(db.finder.get_setting("mastodon_auto_post", False)):
        return None
    kind = _resolve_post_kind(file_path_or_name, media_type)
    text = format_media_post(file_path_or_name, media_type=kind)
    if not text:
        return None

    def _run() -> MastodonPostResult:
        try:
            cover = extract_cover_image(file_path_or_name, db=db if kind == "comic" else None)
            res = post_status(text, cover_image=cover)
            if res.ok:
                _log.info("Mastodon post ok (media=%s): %s", res.media_uploaded, res.status_id or res.message)
            else:
                _log.warning("Mastodon post failed: %s", res.message)
        except Exception as exc:
            _log.exception("Mastodon post unexpected error: %s", exc)
            res = MastodonPostResult(ok=False, message=f"Erro inesperado ao publicar no Mastodon: {exc}", text=text)
        try:
            ts = time.strftime("%d/%m %H:%M:%S")
            prefix = "✅" if res.ok else "⚠️"
            media_tag = " [capa]" if res.media_uploaded else ""
            db.finder.set_setting("mastodon_last_status", f"{prefix} {ts}{media_tag} — {res.message}")
        except Exception:
            pass
        if on_done is not None:
            try:
                on_done(res)
            except Exception as cb_exc:
                _log.warning("Mastodon post callback failed: %s", cb_exc)
        return res

    if async_send:
        threading.Thread(target=_run, daemon=True, name="mastodon-poster").start()
        return None
    return _run()


__all__ = [
    "DEFAULT_TEMPLATES",
    "MastodonPostResult",
    "extract_cover_image",
    "format_media_post",
    "get_env_credentials",
    "has_required_credentials",
    "post_media_consumed_if_enabled",
    "post_status",
    "sanitize_media_title",
]
