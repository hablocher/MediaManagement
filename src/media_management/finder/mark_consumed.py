"""Marcação unificada de itens como lidos/assistidos (DB + renomeio L_/W_ + tag Calibre)."""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from media_management.database import UnifiedDatabase
from media_management.finder.library_checker import _configured_libraries, _resolve_yac_db
from media_management.finder.video_classifier import classify_video
from media_management.finder.watch_tracker import WatchTracker
from media_management.plugins.base import detect_media_type

_SUBTITLE_EXTS = {".srt", ".sub", ".ass", ".ssa", ".vtt"}


@dataclass
class MarkConsumedResult:
    """Resultado da operação de marcar item como lido/assistido."""

    original_path: str
    final_path: str
    media_type: str
    renamed: bool = False
    renamed_subtitles: List[str] = field(default_factory=list)
    calibre_tagged: bool = False
    yac_marked: bool = False
    messages: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _add_prefix_safe(file_path: Path, prefix: str) -> Tuple[Path, bool, Optional[str]]:
    """Renomeia ``file_path`` adicionando ``prefix`` sem duplicar nem sobrescrever."""
    if not file_path.is_file():
        return file_path, False, f"Arquivo não encontrado para renomear: {file_path}"
    if file_path.name.startswith(prefix):
        return file_path, False, None
    dst = file_path.parent / f"{prefix}{file_path.name}"
    if dst.exists():
        return file_path, False, f"Já existe arquivo no destino (não sobrescrito): {dst.name}"
    try:
        os.rename(file_path, dst)
        return dst, True, None
    except OSError as exc:
        return file_path, False, f"Falha ao renomear '{file_path.name}': {exc}"


def _rename_companion_subtitles(video_path: Path, prefix: str) -> Tuple[List[str], List[str]]:
    """Renomeia legendas com o mesmo nome-base do vídeo (ex.: ``Filme.srt`` -> ``W_Filme.srt``)."""
    renamed: List[str] = []
    warnings: List[str] = []
    parent = video_path.parent
    if not parent.is_dir():
        return renamed, warnings
    v_stem_low = video_path.stem.lower()
    for entry in parent.iterdir():
        if not entry.is_file() or entry.suffix.lower() not in _SUBTITLE_EXTS:
            continue
        if entry.name.startswith(prefix):
            continue
        if entry.stem.lower() == v_stem_low or entry.stem.lower().startswith(v_stem_low + "."):
            dst, did_rename, warn = _add_prefix_safe(entry, prefix)
            if did_rename:
                renamed.append(str(dst))
            if warn:
                warnings.append(warn)
    return renamed, warnings


def _update_db_paths(db: UnifiedDatabase, old_path: str, new_path: str) -> None:
    """Atualiza referências do arquivo renomeado em ``file_history``, ``read_files`` e ``media_items``."""
    with db.finder.transaction() as conn:
        try:
            conn.execute(
                "UPDATE file_history SET file_path = ? WHERE file_path = ?",
                (new_path, old_path),
            )
        except sqlite3.Error:
            pass
        try:
            old_p, new_p = Path(old_path), Path(new_path)
            conn.execute(
                "UPDATE read_files SET folder = ?, filename = ? WHERE folder = ? AND filename = ?",
                (str(new_p.parent), new_p.name, str(old_p.parent), old_p.name),
            )
        except sqlite3.Error:
            pass
        try:
            new_name = Path(new_path).name
            conn.execute(
                "UPDATE media_items SET path = ?, name = ? WHERE path = ?",
                (new_path, new_name, old_path),
            )
        except sqlite3.Error:
            pass
        try:
            conn.execute(
                "UPDATE favorites SET file_path = ? WHERE file_path = ?",
                (new_path, old_path),
            )
        except sqlite3.Error:
            pass


def _find_calibre_book_for_path(
    db: UnifiedDatabase, file_path: str
) -> Optional[Tuple[str, int, List[str]]]:
    """Localiza ``(library_path, book_id, current_tags)`` para um ebook do Calibre."""
    norm_fp = str(file_path).replace("\\", "/").lower()
    candidates: List[str] = []
    raw_libs = db.finder.get_setting("calibre_libraries", [])
    if isinstance(raw_libs, list):
        for entry in raw_libs:
            if isinstance(entry, dict) and entry.get("path"):
                candidates.append(str(entry["path"]).strip())
    def_lib = str(db.finder.get_setting("calibre_library_path", "") or "").strip()
    if def_lib:
        candidates.append(def_lib)

    seen: set[str] = set()
    for lib_str in candidates:
        lp_norm = lib_str.replace("\\", "/").rstrip("/").lower()
        if not lp_norm or lp_norm in seen or not norm_fp.startswith(lp_norm + "/"):
            continue
        seen.add(lp_norm)
        meta_db = Path(lib_str) / "metadata.db"
        if not meta_db.is_file():
            continue
        rel_dir = str(Path(file_path).parent.relative_to(Path(lib_str))).replace("\\", "/")
        uri = meta_db.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=5)
        try:
            row = con.execute(
                "SELECT id FROM books WHERE replace(path, '\\', '/') = ? LIMIT 1",
                (rel_dir,),
            ).fetchone()
            if row is None:
                # Fallback: extrai ID entre parênteses no nome da pasta (ex.: "Livro (123)")
                m = re.search(r"\((\d+)\)$", Path(file_path).parent.name)
                if m:
                    row = con.execute(
                        "SELECT id FROM books WHERE id = ? LIMIT 1", (int(m.group(1)),)
                    ).fetchone()
            if row is None:
                continue
            book_id = int(row[0])
            tag_rows = con.execute(
                """
                SELECT t.name FROM tags t
                JOIN books_tags_link btl ON btl.tag = t.id
                WHERE btl.book = ?
                """,
                (book_id,),
            ).fetchall()
            tags = [str(r[0]) for r in tag_rows if r[0]]
            return (lib_str, book_id, tags)
        except sqlite3.Error:
            continue
        finally:
            con.close()
    return None


def _tag_calibre_book_read(
    db: UnifiedDatabase,
    file_path: str,
    tag_name: str = "LIDO",
    calibredb_path: str = "calibredb",
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Acrescenta ``tag_name`` às tags existentes do livro via ``calibredb set_metadata``."""
    found = _find_calibre_book_for_path(db, file_path)
    if found is None:
        return False, None, "Livro não localizado em nenhuma biblioteca Calibre configurada."
    lib_path, book_id, existing_tags = found
    if any(t.lower() == tag_name.lower() for t in existing_tags):
        return True, f"Livro já possui a tag '{tag_name}' no Calibre (id={book_id}).", None

    merged = ",".join(existing_tags + [tag_name])
    exe = str(db.finder.get_setting("calibre_calibredb_path", "") or calibredb_path or "calibredb")
    try:
        proc = subprocess.run(
            [
                exe,
                "set_metadata",
                str(book_id),
                "--with-library",
                lib_path,
                "--field",
                f"tags:{merged}",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if proc.returncode == 0:
            return True, f"Tag '{tag_name}' adicionada no Calibre (id={book_id}).", None
        err = (proc.stderr or proc.stdout or "").strip()
        return False, None, f"Não foi possível adicionar tag no Calibre (feche o Calibre se aberto): {err}"
    except FileNotFoundError:
        return False, None, f"Executável '{exe}' não encontrado para adicionar tag '{tag_name}'."
    except Exception as exc:
        return False, None, f"Erro ao atualizar tag no Calibre: {exc}"


def _is_inside_yac_library(db: UnifiedDatabase, file_path: Path) -> bool:
    """Retorna True se ``file_path`` estiver dentro de alguma biblioteca YAC configurada."""
    libs = _configured_libraries(db, "yac_libraries", "yac_library_path")
    if not libs:
        return False
    norm_fp = str(file_path).replace("\\", "/").lower()
    for _name, lib_str in libs:
        lp = Path(lib_str)
        lib_root = lp.parent if lp.name.lower() == ".yacreaderlibrary" else lp
        root_norm = str(lib_root).replace("\\", "/").rstrip("/").lower()
        if root_norm and norm_fp.startswith(root_norm + "/"):
            return True
    return False


def _update_yac_read_state(
    db: UnifiedDatabase,
    original_path: Path,
    final_path: Path,
    read_value: int,
    did_rename: bool = False,
) -> Tuple[bool, Optional[str], Optional[str]]:
    """Atualiza ``read`` (1 ou 0) no ``library.ydb`` correspondente.

    Quando o arquivo foi renomeado (ex.: ``L_`` adicionado ou removido), também
    atualiza ``comic.fileName`` e ``comic.path`` para que a próxima varredura do
    YACReaderLibrary preserve o status.
    """
    libs = _configured_libraries(db, "yac_libraries", "yac_library_path")
    if not libs:
        return False, None, None

    orig_norm = str(original_path).replace("\\", "/").lower()
    for lib_name, lib_str in libs:
        lib_path = Path(lib_str)
        lib_root = lib_path.parent if lib_path.name.lower() == ".yacreaderlibrary" else lib_path
        root_norm = str(lib_root).replace("\\", "/").rstrip("/").lower()
        if not root_norm or not orig_norm.startswith(root_norm + "/"):
            continue

        ydb = _resolve_yac_db(lib_str)
        if ydb is None:
            return False, None, f"YAC Library '{lib_name}' sem library.ydb acessível."

        try:
            rel_orig = "/" + original_path.relative_to(lib_root).as_posix()
            rel_final = "/" + final_path.relative_to(lib_root).as_posix()
        except ValueError:
            continue

        candidates: List[str] = [rel_orig]
        if rel_final != rel_orig:
            candidates.append(rel_final)

        try:
            con = sqlite3.connect(str(ydb), timeout=5)
        except sqlite3.Error as exc:
            return (
                False,
                None,
                f"Não foi possível abrir YAC Library '{lib_name}' (feche o YACReaderLibrary se aberto): {exc}",
            )
        try:
            row = None
            for rel in candidates:
                row = con.execute(
                    "SELECT id, comicInfoId, fileName, path FROM comic WHERE lower(path) = lower(?) LIMIT 1",
                    (rel,),
                ).fetchone()
                if row is not None:
                    break
            if row is None:
                return (
                    False,
                    None,
                    f"Quadrinho não encontrado no library.ydb da biblioteca YAC '{lib_name}'.",
                )

            comic_id, info_id, _cur_name, cur_path = int(row[0]), int(row[1]), str(row[2]), str(row[3])
            if read_value:
                con.execute(
                    "UPDATE comic_info SET read = 1, hasBeenOpened = 1 WHERE id = ?",
                    (info_id,),
                )
            else:
                con.execute(
                    "UPDATE comic_info SET read = 0 WHERE id = ?",
                    (info_id,),
                )
            path_updated = False
            if did_rename and rel_final.lower() != cur_path.lower():
                dup = con.execute(
                    "SELECT id FROM comic WHERE lower(path) = lower(?) AND id != ? LIMIT 1",
                    (rel_final, comic_id),
                ).fetchone()
                if dup is None:
                    con.execute(
                        "UPDATE comic SET fileName = ?, path = ? WHERE id = ?",
                        (final_path.name, rel_final, comic_id),
                    )
                    path_updated = True
            con.commit()
            verb = "lido" if read_value else "não lido"
            suffix = " (caminho atualizado)" if path_updated else ""
            return True, f"Marcado como {verb} no YAC Library '{lib_name}' (id={comic_id}){suffix}.", None
        except sqlite3.OperationalError as exc:
            return (
                False,
                None,
                f"Não foi possível atualizar YAC Library '{lib_name}' (feche o YACReaderLibrary se aberto): {exc}",
            )
        except sqlite3.Error as exc:
            return False, None, f"Erro ao atualizar YAC Library '{lib_name}': {exc}"
        finally:
            con.close()

    return False, None, None


def _mark_comic_read_in_yac(
    db: UnifiedDatabase,
    original_path: Path,
    final_path: Path,
    did_rename: bool = False,
) -> Tuple[bool, Optional[str], Optional[str]]:
    return _update_yac_read_state(db, original_path, final_path, read_value=1, did_rename=did_rename)


def _series_name_from_video(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^(?:W_|w_)", "", stem)
    cleaned = re.split(r"(?i)\b(?:S\d{1,2}\s*[._-]?\s*E\d{1,3}|T\d{1,2}\s*[._-]?\s*EP?\d{1,3}|\d{1,2}x\d{1,3}|ep\.?\s*\d{1,4})\b", stem)[0]
    cleaned = cleaned.replace(".", " ").replace("_", " ").strip(" -_.,;:")
    return cleaned or stem


def mark_item_consumed(
    db: UnifiedDatabase,
    file_path: str,
    comic_prefix: str = "L_",
    video_prefix: str = "W_",
    calibre_tag: str = "LIDO",
) -> MarkConsumedResult:
    """Aplica a regra completa de leitura/visualização conforme o tipo de mídia."""
    p = Path(file_path)
    media_type = detect_media_type(p)
    # Arquivos .pdf dentro de uma biblioteca YAC devem ser tratados como quadrinho
    if media_type == "book" and p.suffix.lower() == ".pdf" and _is_inside_yac_library(db, p):
        media_type = "comic"
    res = MarkConsumedResult(
        original_path=str(p),
        final_path=str(p),
        media_type=media_type,
    )

    # Sempre marca como lido no banco unificado
    db.finder.mark_file_read(str(p.parent), p.name)

    if media_type == "comic":
        dst, did_rename, warn = _add_prefix_safe(p, comic_prefix)
        if did_rename:
            res.renamed = True
            res.final_path = str(dst)
            _update_db_paths(db, str(p), str(dst))
            db.finder.mark_file_read(str(dst.parent), dst.name)
            res.messages.append(f"Comic renomeado: '{p.name}' → '{dst.name}'")
        if warn:
            res.warnings.append(warn)
        yac_ok, yac_msg, yac_warn = _mark_comic_read_in_yac(
            db, original_path=p, final_path=Path(res.final_path), did_rename=res.renamed
        )
        res.yac_marked = yac_ok
        if yac_msg:
            res.messages.append(yac_msg)
        if yac_warn:
            res.warnings.append(yac_warn)
        from media_management.integrations.mastodon_poster import post_media_consumed_if_enabled

        post_media_consumed_if_enabled(db, res.final_path, media_type="comic", async_send=True)
        res.messages.append(f"Marcado como lido: {Path(res.final_path).name}")
        return res

    if media_type == "book":
        tagged, msg, warn = _tag_calibre_book_read(db, str(p), tag_name=calibre_tag)
        res.calibre_tagged = tagged
        if msg:
            res.messages.append(msg)
        if warn:
            res.warnings.append(warn)
        from media_management.integrations.mastodon_poster import post_media_consumed_if_enabled

        post_media_consumed_if_enabled(db, str(p), media_type="book", async_send=True)
        res.messages.append(f"Livro marcado como lido: {p.name}")
        return res

    if media_type == "movie":
        vinfo = classify_video(p.name)
        if vinfo.kind in ("series", "cartoon") and vinfo.episode is not None:
            wt = WatchTracker(db)
            s_num = vinfo.season if vinfo.season is not None else 1
            wt.mark_watched(_series_name_from_video(p.name), s_num, vinfo.episode, str(p))
            res.messages.append(
                f"Registrado em assistidos ({vinfo.badge}): {_series_name_from_video(p.name)}"
            )

        dst, did_rename, warn = _add_prefix_safe(p, video_prefix)
        if did_rename:
            res.renamed = True
            res.final_path = str(dst)
            _update_db_paths(db, str(p), str(dst))
            db.finder.mark_file_read(str(dst.parent), dst.name)
            res.messages.append(f"Vídeo renomeado: '{p.name}' → '{dst.name}'")
            subs, sub_warns = _rename_companion_subtitles(p, video_prefix)
            res.renamed_subtitles = subs
            res.warnings.extend(sub_warns)
            for s in subs:
                res.messages.append(f"Legenda renomeada: '{Path(s).name}'")
        if warn:
            res.warnings.append(warn)
        from media_management.integrations.mastodon_poster import post_media_consumed_if_enabled

        post_media_consumed_if_enabled(db, res.final_path, media_type="movie", async_send=True)
        res.messages.append(f"Marcado como assistido: {Path(res.final_path).name}")
        return res

    res.messages.append(f"Marcado como lido: {p.name}")
    return res


def _strip_prefix_safe(file_path: Path, prefixes: Tuple[str, ...]) -> Tuple[Path, bool, Optional[str]]:
    new_name = file_path.name
    for pfx in prefixes:
        if new_name.startswith(pfx):
            new_name = new_name[len(pfx):]
            break
    if new_name == file_path.name or not file_path.is_file():
        return file_path, False, None
    dst = file_path.parent / new_name
    if dst.exists():
        return file_path, False, f"Já existe arquivo com nome '{new_name}'."
    try:
        os.rename(file_path, dst)
        return dst, True, None
    except OSError as exc:
        return file_path, False, f"Falha ao renomear '{file_path.name}': {exc}"


def _unrename_companion_subtitles(video_path: Path, prefixes: Tuple[str, ...]) -> List[str]:
    renamed: List[str] = []
    parent = video_path.parent
    if not parent.is_dir():
        return renamed
    raw_stem = video_path.stem
    for pfx in prefixes:
        if raw_stem.startswith(pfx):
            raw_stem = raw_stem[len(pfx):]
            break
    v_stem_low = raw_stem.lower()
    for entry in parent.iterdir():
        if not entry.is_file() or entry.suffix.lower() not in _SUBTITLE_EXTS:
            continue
        if not entry.name.startswith(prefixes):
            continue
        stripped_name = entry.name
        for pfx in prefixes:
            if stripped_name.startswith(pfx):
                stripped_name = stripped_name[len(pfx):]
                break
        s_stem_low = Path(stripped_name).stem.lower()
        if s_stem_low == v_stem_low or s_stem_low.startswith(v_stem_low + "."):
            dst, did_rename, _warn = _strip_prefix_safe(entry, prefixes)
            if did_rename:
                renamed.append(str(dst))
    return renamed


def unmark_item_consumed(
    db: UnifiedDatabase,
    file_path: str,
) -> MarkConsumedResult:
    """Reverte a marcação de lido/assistido (remove prefixo, limpa ``read_files`` e YAC ``read=0``)."""
    p = Path(file_path)
    media_type = detect_media_type(p)
    if media_type == "book" and p.suffix.lower() == ".pdf" and _is_inside_yac_library(db, p):
        media_type = "comic"

    res = MarkConsumedResult(original_path=str(p), final_path=str(p), media_type=media_type)
    prefixes = ("W_", "w_") if media_type == "movie" else ("L_", "l_")

    dst, did_rename, warn = _strip_prefix_safe(p, prefixes)
    if did_rename:
        res.renamed = True
        res.final_path = str(dst)
        _update_db_paths(db, str(p), str(dst))
        res.messages.append(f"Prefixo removido: '{p.name}' → '{dst.name}'")
        if media_type == "movie":
            res.renamed_subtitles = _unrename_companion_subtitles(p, prefixes)
    if warn:
        res.warnings.append(warn)

    with db.finder.transaction() as conn:
        conn.execute(
            "DELETE FROM read_files WHERE folder = ? AND filename IN (?, ?)",
            (str(p.parent), p.name, Path(res.final_path).name),
        )

    if media_type == "comic":
        yac_ok, yac_msg, yac_warn = _update_yac_read_state(
            db, original_path=p, final_path=Path(res.final_path), read_value=0, did_rename=res.renamed
        )
        res.yac_marked = yac_ok
        if yac_msg:
            res.messages.append(yac_msg)
        if yac_warn:
            res.warnings.append(yac_warn)

    res.messages.append(f"Desmarcado como lido: {Path(res.final_path).name}")
    return res


def sync_yac_read_status(db: UnifiedDatabase) -> dict[str, object]:
    """Varre todas as bibliotecas YAC configuradas e marca arquivos ``L_`` no DB e ``library.ydb``."""
    comic_exts = {".cbr", ".cbz", ".cb7", ".cbt", ".pdf"}
    libs = _configured_libraries(db, "yac_libraries", "yac_library_path")
    stats: dict[str, object] = {
        "libraries": len(libs),
        "found": 0,
        "db_marked": 0,
        "yac_updated": 0,
        "yac_already": 0,
        "yac_missing": 0,
        "warnings": [],
    }
    if not libs:
        return stats

    warnings: list[str] = []
    read_cache: dict[str, set[str]] = {}
    for lib_name, lib_str in libs:
        lp = Path(lib_str)
        lib_root = lp.parent if lp.name.lower() == ".yacreaderlibrary" else lp
        if not lib_root.is_dir():
            continue

        found_files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(lib_root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if fn.startswith(("L_", "l_")):
                    fp = Path(dirpath) / fn
                    if fp.suffix.lower() in comic_exts:
                        found_files.append(fp)

        stats["found"] = int(stats["found"]) + len(found_files)
        for fp in found_files:
            folder_str = str(fp.parent)
            if folder_str not in read_cache:
                read_cache[folder_str] = set(db.finder.get_read_files(folder_str))
            if fp.name not in read_cache[folder_str]:
                db.finder.mark_file_read(folder_str, fp.name)
                read_cache[folder_str].add(fp.name)
                stats["db_marked"] = int(stats["db_marked"]) + 1

        ydb = _resolve_yac_db(lib_str)
        if ydb is None or not found_files:
            continue
        try:
            con = sqlite3.connect(str(ydb), timeout=10)
        except sqlite3.Error as exc:
            warnings.append(f"{lib_name}: {exc}")
            continue
        try:
            rows = con.execute("SELECT path, comicInfoId FROM comic").fetchall()
            by_path = {str(r[0]).lower(): int(r[1]) for r in rows}
            read_map = {
                int(r[0]): int(r[1] or 0)
                for r in con.execute("SELECT id, read FROM comic_info").fetchall()
            }
            to_update: list[tuple[int,]] = []
            for fp in found_files:
                rel = "/" + fp.relative_to(lib_root).as_posix()
                info_id = by_path.get(rel.lower())
                if info_id is None:
                    stats["yac_missing"] = int(stats["yac_missing"]) + 1
                    continue
                if read_map.get(info_id, 0) == 1:
                    stats["yac_already"] = int(stats["yac_already"]) + 1
                else:
                    to_update.append((info_id,))
                    read_map[info_id] = 1
            if to_update:
                con.executemany(
                    "UPDATE comic_info SET read = 1, hasBeenOpened = 1 WHERE id = ?",
                    to_update,
                )
                con.commit()
                stats["yac_updated"] = int(stats["yac_updated"]) + len(to_update)
        except sqlite3.OperationalError as exc:
            warnings.append(f"{lib_name} (feche o YACReaderLibrary se aberto): {exc}")
        finally:
            con.close()

    stats["warnings"] = warnings
    return stats


__all__ = [
    "MarkConsumedResult",
    "mark_item_consumed",
    "sync_yac_read_status",
    "unmark_item_consumed",
]
