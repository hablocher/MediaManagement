"""Busca global em canais (messages.searchGlobal) e download por resultados/link."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

_SUBTITLE_EXTS = {".srt", ".sub", ".ass", ".ssa", ".vtt"}


def _move_file_no_overwrite(src_path: str, target_dir: str) -> Optional[str]:
    """Move ``src_path`` para ``target_dir`` sem sobrescrever arquivos existentes."""
    src = Path(src_path)
    dst_dir = Path(target_dir)
    if not src.is_file() or not target_dir:
        return None
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    if dst.exists():
        return None
    shutil.move(str(src), str(dst))
    return str(dst)


def _match_subtitle_stem(video_stem: str, candidate_name: str) -> bool:
    """Confere se ``candidate_name`` é uma legenda correspondente a ``video_stem``."""
    cand = Path(candidate_name)
    if cand.suffix.lower() not in _SUBTITLE_EXTS:
        return False
    v_norm = normalize_text(video_stem)
    c_norm = normalize_text(cand.stem)
    if not v_norm or not c_norm:
        return False
    return c_norm == v_norm or c_norm.startswith(v_norm) or v_norm.startswith(c_norm)

_log = logging.getLogger(__name__)

from telethon import errors
from telethon.tl.types import InputMessagesFilterDocument

from media_management.calibre.service import CalibreService, normalize_text
from media_management.plugins.base import detect_media_type
from media_management.telegram import file_utils
from media_management.telegram.concurrency import (
    AdaptiveConcurrencyLimiter,
    compute_jittered_interval,
)
from media_management.telegram.file_utils import format_bytes, sanitize_filename
from media_management.telegram.state import ImportedRecord

from .models import DownloadSummary, GlobalSearchResult, parse_telegram_message_link


def parse_boolean_search(raw_query: str) -> Tuple[str, List[str], List[List[str]]]:
    """Interpreta consultas com ``AND`` / ``OR`` e parênteses para busca local segura.

    Retorna ``(remote_query, required_tokens, any_groups)``:
    - ``remote_query``: apenas os termos obrigatórios (enviados em 1 única chamada
      ``messages.searchGlobal`` ao Telegram, sem penalizar a API).
    - ``required_tokens``: todos devem existir no nome normalizado do arquivo.
    - ``any_groups``: cada grupo é uma lista ``OR`` (ao menos 1 termo deve bater).
    """
    text = (raw_query or "").strip()
    if not text:
        return ("", [], [])

    any_groups: List[List[str]] = []

    def _extract_group(match: re.Match[str]) -> str:
        inner = match.group(1)
        if re.search(r"\bOR\b", inner, flags=re.IGNORECASE):
            opts = [normalize_text(p).strip() for p in re.split(r"\bOR\b", inner, flags=re.IGNORECASE)]
            opts = [o for o in opts if o]
            if opts:
                any_groups.append(opts)
            return " "
        return f" {inner} "

    # 1. Extrai grupos entre parênteses contendo OR (ex.: "(01 OR 03 OR 04)")
    remainder = re.sub(r"\(([^()]+)\)", _extract_group, text)

    # 2. Trata OR sem parênteses (ex.: "Especial 01 OR 03 OR 04")
    required_raw: List[str] = []
    if re.search(r"\bOR\b", remainder, flags=re.IGNORECASE):
        tokens_raw = remainder.split()
        i = 0
        while i < len(tokens_raw):
            tok = tokens_raw[i]
            if tok.upper() == "AND":
                i += 1
                continue
            if i + 2 < len(tokens_raw) and tokens_raw[i + 1].upper() == "OR":
                group = [normalize_text(tok).strip()]
                while i + 2 < len(tokens_raw) and tokens_raw[i + 1].upper() == "OR":
                    group.append(normalize_text(tokens_raw[i + 2]).strip())
                    i += 2
                group = [g for g in group if g]
                if group:
                    any_groups.append(group)
            elif tok.upper() != "OR":
                required_raw.append(tok)
            i += 1
    else:
        required_raw = [t for t in remainder.split() if t.upper() != "AND"]

    remote_query = " ".join(required_raw).strip()
    required_tokens = [t for t in normalize_text(remote_query).split() if t]

    # Se não houver termo obrigatório, usa o primeiro termo do primeiro grupo OR
    if not remote_query and any_groups:
        remote_query = any_groups[0][0]

    return (remote_query, required_tokens, any_groups)


def _token_matches(token: str, fname_norm: str) -> bool:
    """Usa borda de palavra para tokens curtos/numéricos (ex.: '01' não bate em '2014')."""
    if token.isdigit() or len(token) <= 2:
        return bool(re.search(rf"(?<!\d){re.escape(token)}(?!\d)", fname_norm))
    return token in fname_norm


def matches_boolean_query(
    filename: str,
    required_tokens: List[str],
    any_groups: List[List[str]],
) -> bool:
    """Avalia localmente os operadores AND/OR no nome do arquivo."""
    fname_norm = normalize_text(filename)
    if required_tokens and not all(_token_matches(tok, fname_norm) for tok in required_tokens):
        return False
    for group in any_groups:
        if not any(_token_matches(opt, fname_norm) for opt in group):
            return False
    return True


class GlobalSearchMixin:
    async def search_files_across_channels(
        self,
        query: str,
        limit_per_channel: int = 100,
        cancel_event: Optional[threading.Event] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> List[GlobalSearchResult]:
        """Busca arquivos em todos os canais usando messages.searchGlobal (entity=None).

        Suporta operadores locais ``AND`` / ``OR`` (ex.: ``"Especial (01 OR 03)"``),
        enviando ao Telegram apenas os termos obrigatórios em 1 única chamada.
        Quando ``start_date`` / ``end_date`` são informadas, usa ``offset_date`` nativo
        e encerra a paginação assim que encontrar mensagens anteriores a ``start_date``.
        """
        clean_query = (query or "").strip()
        if not clean_query:
            return []

        remote_query, required_tokens, any_groups = parse_boolean_search(clean_query)
        if not remote_query:
            return []
        results: List[GlobalSearchResult] = []
        raw_limit = int(limit_per_channel)
        limit: Optional[int] = None if raw_limit <= 0 else raw_limit
        limit_label = "tudo (sem limite)" if limit is None else f"{limit} resultado(s)"
        iter_kwargs = {
            "search": remote_query,
            "filter": InputMessagesFilterDocument(),
            "limit": limit,
        }
        if end_date is not None:
            iter_kwargs["offset_date"] = datetime(
                end_date.year, end_date.month, end_date.day, tzinfo=timezone.utc
            ) + timedelta(days=1)

        range_label = ""
        if start_date or end_date:
            s_lbl = start_date.strftime("%d/%m/%Y") if start_date else "..."
            e_lbl = end_date.strftime("%d/%m/%Y") if end_date else "..."
            range_label = f" | período: {s_lbl} a {e_lbl}"

        if any_groups:
            self._emit(
                f"[BUSCA GLOBAL] Pesquisando '{remote_query}' no Telegram + filtro AND/OR local "
                f"'{clean_query}' (limite: {limit_label}{range_label})..."
            )
        else:
            self._emit(
                f"[BUSCA GLOBAL] Pesquisando '{remote_query}' via searchGlobal "
                f"(limite: {limit_label}{range_label})..."
            )
        client = self._create_client()
        try:
            await client.start()
            for attempt in range(2):
                try:
                    seen_count = 0
                    async for message in client.iter_messages(None, **iter_kwargs):
                        if cancel_event and cancel_event.is_set():
                            self._emit("[BUSCA GLOBAL] Cancelada pelo usuário.")
                            break
                        if start_date is not None or end_date is not None:
                            msg_dt = getattr(message, "date", None)
                            if msg_dt is not None:
                                msg_date = msg_dt.date() if isinstance(msg_dt, datetime) else msg_dt
                                if end_date is not None and msg_date > end_date:
                                    continue
                                if start_date is not None and msg_date < start_date:
                                    self._emit(
                                        f"[BUSCA GLOBAL] Atingida data anterior a {start_date:%d/%m/%Y} — "
                                        "encerrando paginação."
                                    )
                                    break
                        seen_count += 1
                        if seen_count % 25 == 0:
                            self._emit_progress(
                                seen_count,
                                limit if limit is not None else 0,
                                f"Processando resultados ({len(results)} encontrado(s))...",
                            )

                        # Mantém apenas canais e grupos (ignora conversas privadas)
                        is_ch_or_grp = bool(
                            getattr(message, "is_channel", False)
                            or getattr(message, "is_group", False)
                        )
                        if not is_ch_or_grp:
                            continue

                        doc_info = self._extract_document_info(message)
                        if not doc_info:
                            continue
                        filename, ext, file_size = doc_info
                        if not filename:
                            continue
                        caption = str(
                            getattr(message, "message", None)
                            or getattr(message, "text", None)
                            or ""
                        )
                        if not matches_boolean_query(
                            f"{filename} {caption}", required_tokens, any_groups
                        ):
                            continue

                        chat = getattr(message, "chat", None)
                        ch_id = int(
                            getattr(message, "chat_id", None)
                            or getattr(chat, "id", 0)
                            or 0
                        )
                        ch_name = str(
                            getattr(chat, "title", None)
                            or getattr(chat, "name", None)
                            or ch_id
                        )
                        date_local, date_iso = self._format_local_date(
                            getattr(message, "date", None)
                        )
                        results.append(
                            GlobalSearchResult(
                                channel_id=ch_id,
                                channel_name=ch_name,
                                message_id=int(message.id),
                                date_local=date_local,
                                date_iso=date_iso,
                                filename=filename,
                                ext=ext,
                                file_size=file_size,
                                caption=caption.strip(),
                            )
                        )
                    break
                except errors.FloodWaitError as exc:
                    if exc.seconds <= 30 and attempt == 0:
                        wait_s = exc.seconds + 2
                        self._emit(
                            f"[BUSCA GLOBAL] FloodWait ({exc.seconds}s) — "
                            f"aguardando {wait_s}s e tentando novamente..."
                        )
                        await self._cancellable_sleep(wait_s, cancel_event)
                        if cancel_event and cancel_event.is_set():
                            break
                        continue
                    self._emit(
                        f"[BUSCA GLOBAL] FloodWait prolongado ({exc.seconds}s) — "
                        "busca interrompida para proteger a conta."
                    )
                    break

            # Enriquece resultados com status local do SQLite (sem RPC extra)
            ids_by_ch: dict[int, list[int]] = {}
            for item in results:
                ids_by_ch.setdefault(item.channel_id, []).append(item.message_id)
            for ch_id, ch_ids in ids_by_ch.items():
                known = self.state.db.get_imported_by_ids(ch_ids, channel_id=ch_id)
                for item in results:
                    if item.channel_id == ch_id and item.message_id in known:
                        item.local_status = known[item.message_id].status

            self._emit(
                f"[BUSCA GLOBAL] Concluída! {len(results)} arquivo(s) encontrado(s)."
            )
            return results
        except asyncio.CancelledError:
            self._emit("[BUSCA GLOBAL] Interrompida imediatamente pelo usuário.")
            return results
        finally:
            await self._safe_disconnect(client)

    async def fetch_message_posts(
        self, channel_id: int, message_id: int, previous_count: int = 2
    ) -> List[dict]:
        """Busca o post do arquivo e até ``previous_count`` anteriores com capa em memória."""
        target_id = int(message_id)
        min_id = max(1, target_id - max(0, int(previous_count)))
        ids = list(range(min_id, target_id + 1))
        _log.info("fetch_message_posts: channel_id=%s ids=%s", channel_id, ids)
        client = self._create_client()
        try:
            for attempt in range(3):
                try:
                    await asyncio.wait_for(client.start(), timeout=20.0)
                    break
                except Exception as exc:
                    if "locked" in str(exc).lower() and attempt < 2:
                        await asyncio.sleep(0.5 * (attempt + 1))
                        continue
                    raise
            try:
                entity = await asyncio.wait_for(
                    client.get_entity(int(channel_id)), timeout=15.0
                )
            except Exception as exc:
                _log.warning(
                    "fetch_message_posts: get_entity(%s) falhou (%s); tentando ID direto",
                    channel_id,
                    exc,
                )
                entity = int(channel_id)
            messages = await asyncio.wait_for(
                client.get_messages(entity, ids=ids), timeout=20.0
            )
            if not isinstance(messages, list):
                messages = [messages]
            by_id = {
                int(getattr(m, "id", 0) or 0): m for m in messages if m is not None
            }
            _log.info(
                "fetch_message_posts: retornou %d/%d mensagem(ns) para channel_id=%s",
                len(by_id),
                len(ids),
                channel_id,
            )
            posts: List[dict] = []
            for mid in ids:
                msg = by_id.get(mid)
                if msg is None:
                    continue
                txt = str(
                    getattr(msg, "message", None) or getattr(msg, "text", None) or ""
                ).strip()
                has_photo = getattr(msg, "photo", None) is not None
                doc_info = self._extract_document_info(msg)
                if not txt and not has_photo and mid != target_id:
                    continue
                photo_bytes: Optional[bytes] = None
                if has_photo:
                    try:
                        raw = await asyncio.wait_for(
                            client.download_media(msg, file=bytes), timeout=10.0
                        )
                        if isinstance(raw, (bytes, bytearray)) and len(raw) <= 5 * 1024 * 1024:
                            photo_bytes = bytes(raw)
                    except Exception as exc:
                        _log.warning("fetch_message_posts: falha ao baixar capa #%s: %s", mid, exc)
                        photo_bytes = None
                date_lbl, _ = self._format_local_date(getattr(msg, "date", None))
                posts.append(
                    {
                        "message_id": mid,
                        "is_target": mid == target_id,
                        "text": txt,
                        "date_local": date_lbl,
                        "views": int(getattr(msg, "views", 0) or 0),
                        "photo_bytes": photo_bytes,
                        "filename": doc_info[0] if doc_info else "",
                        "file_size": int(doc_info[2]) if doc_info else 0,
                    }
                )
            return posts
        except errors.FloodWaitError as exc:
            _log.warning("fetch_message_posts: FloodWait %ss", exc.seconds)
            self._emit(
                f"[CONTEXTO] FloodWait ({exc.seconds}s) — consulta cancelada para proteger a conta."
            )
            return []
        except asyncio.TimeoutError:
            _log.warning("fetch_message_posts: timeout para channel_id=%s ids=%s", channel_id, ids)
            raise TimeoutError("Tempo esgotado ao consultar o Telegram (20s).")
        finally:
            await self._safe_disconnect(client)

    async def fetch_message_context(
        self, channel_id: int, message_id: int, previous_count: int = 2
    ) -> str:
        """Busca o post do arquivo e até ``previous_count`` posts anteriores em 1 única chamada RPC.

        Retorna os blocos formatados em ordem cronológica (mais antigo -> post do arquivo).
        """
        target_id = int(message_id)
        min_id = max(1, target_id - max(0, int(previous_count)))
        ids = list(range(min_id, target_id + 1))
        client = self._create_client()
        try:
            await client.start()
            messages = await client.get_messages(int(channel_id), ids=ids)
            if not isinstance(messages, list):
                messages = [messages]
            by_id = {
                int(getattr(m, "id", 0) or 0): m for m in messages if m is not None
            }
            blocks: List[str] = []
            for mid in ids:
                msg = by_id.get(mid)
                if msg is None:
                    continue
                txt = str(
                    getattr(msg, "message", None) or getattr(msg, "text", None) or ""
                ).strip()
                if not txt:
                    continue
                date_lbl, _ = self._format_local_date(getattr(msg, "date", None))
                tag = "Post do arquivo" if mid == target_id else f"Post anterior (#{mid})"
                header = f"{tag} • {date_lbl}" if date_lbl else tag
                blocks.append(f"[{header}]\n{txt}")
            return "\n\n".join(blocks)
        except errors.FloodWaitError as exc:
            self._emit(
                f"[CONTEXTO] FloodWait ({exc.seconds}s) — consulta cancelada para proteger a conta."
            )
            return ""
        finally:
            await self._safe_disconnect(client)

    async def download_search_results(
        self,
        results: Sequence[GlobalSearchResult],
        dest_dir: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> DownloadSummary:
        """Baixa os resultados selecionados da busca global para dest_dir."""
        summary = DownloadSummary()
        items = list(results)
        if not items:
            self._emit("[BUSCA GLOBAL] Nenhum arquivo selecionado para download.")
            return summary

        os.makedirs(dest_dir, exist_ok=True)
        total = len(items)
        max_concurrent = max(1, int(self.config.max_concurrent_downloads))
        base_interval = max(0, int(self.config.global_download_interval))
        jitter_pct = max(0, min(90, int(self.config.interval_jitter_percent)))
        limiter = AdaptiveConcurrencyLimiter(initial_limit=max_concurrent)
        active_tasks: set[asyncio.Task] = set()
        global_cooldown_until = 0.0
        last_download_at: Optional[float] = None

        self._emit(
            f"[BUSCA GLOBAL] Iniciando {total} download(s) | Simultâneos: {max_concurrent} "
            f"(auto-reduz p/ 1 em FloodWait) | Intervalo: {base_interval}s (±{jitter_pct}%)..."
        )
        client = self._create_client()
        entity_cache: dict[int, object] = {}
        prefetched: dict[tuple[int, int], object] = {}
        try:
            await client.start()

            # Pré-busca mensagens em lotes por canal (até 100 IDs por RPC)
            ids_by_ch: dict[int, list[int]] = {}
            for item in items:
                ids_by_ch.setdefault(item.channel_id, []).append(item.message_id)
            for ch_id, ch_ids in ids_by_ch.items():
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    break
                entity = await client.get_entity(ch_id)
                entity_cache[ch_id] = entity
                unique_ids = sorted(set(ch_ids))
                for start in range(0, len(unique_ids), 100):
                    chunk = unique_ids[start : start + 100]
                    batch = await client.get_messages(entity, ids=chunk)
                    if isinstance(batch, list):
                        for msg in batch:
                            if msg is not None and hasattr(msg, "id"):
                                prefetched[(ch_id, int(msg.id))] = msg
                    elif batch is not None and hasattr(batch, "id"):
                        prefetched[(ch_id, int(batch.id))] = batch

            async def _download_one(
                idx_num: int,
                sr_item: GlobalSearchResult,
                msg_obj,
                safe_name_str: str,
                target_p: str,
                part_p: str,
            ) -> None:
                nonlocal global_cooldown_until, last_download_at
                try:
                    conc_info = (
                        f" (concorrência: {limiter.active} de máx. {limiter.current_limit})"
                        if total > 1
                        else ""
                    )
                    self._emit(
                        f"[{sr_item.channel_name}] ({idx_num}/{total}) Baixando '{safe_name_str}'{conc_info}..."
                    )
                    progress_cb = self._make_download_progress_cb(
                        f"[{sr_item.channel_name}] {idx_num}/{total} {safe_name_str}"
                    )
                    cooldown_state = {"until": global_cooldown_until}
                    path = await self._download_media_atomic(
                        message=msg_obj,
                        target_path=target_p,
                        part_path=part_p,
                        expected_size=sr_item.file_size,
                        progress_cb=progress_cb,
                        log_prefix=f"[{sr_item.channel_name}]",
                        summary=summary,
                        cancel_event=cancel_event,
                        limiter=limiter,
                        cooldown_state=cooldown_state,
                    )
                    global_cooldown_until = max(
                        global_cooldown_until, cooldown_state["until"]
                    )
                    if "last_download_at" in cooldown_state:
                        last_download_at = cooldown_state["last_download_at"]

                    if summary.cancelled:
                        return
                    if path:
                        summary.downloaded += 1
                        summary.last_downloaded_id = sr_item.message_id
                        actual_size = sr_item.file_size or (
                            os.path.getsize(path) if os.path.exists(path) else 0
                        )
                        if sr_item.channel_name and sr_item.channel_id:
                            self.state.db.set_state(
                                f"channel_name_{sr_item.channel_id}",
                                str(sr_item.channel_name),
                            )
                        rec_status = "downloaded_only"
                        rec_details = f"Canal: {sr_item.channel_name} | Salvo em {path}"
                        calibre_id = None
                        media_kind = detect_media_type(Path(safe_name_str))
                        if media_kind == "movie":
                            video_stem = Path(safe_name_str).stem
                            sub_path: Optional[str] = None
                            entity = entity_cache.get(sr_item.channel_id)
                            if entity is not None and not (cancel_event and cancel_event.is_set()):
                                try:
                                    sub_msg = None
                                    sub_name = ""
                                    sub_size = 0
                                    adj_ids = [
                                        i
                                        for i in (
                                            sr_item.message_id - 2,
                                            sr_item.message_id - 1,
                                            sr_item.message_id + 1,
                                            sr_item.message_id + 2,
                                        )
                                        if i > 0
                                    ]
                                    adj_msgs = await client.get_messages(entity, ids=adj_ids)
                                    if not isinstance(adj_msgs, list):
                                        adj_msgs = [adj_msgs]
                                    for m in adj_msgs:
                                        if m is None:
                                            continue
                                        di = self._extract_document_info(m)
                                        if di and _match_subtitle_stem(video_stem, di[0]):
                                            sub_msg, sub_name, sub_size = m, di[0], int(di[2] or 0)
                                            break
                                    if sub_msg is None:
                                        short_q = video_stem[:40].replace(".", " ").strip()
                                        if short_q:
                                            async for m in client.iter_messages(
                                                entity,
                                                search=short_q,
                                                filter=InputMessagesFilterDocument(),
                                                limit=10,
                                            ):
                                                di = self._extract_document_info(m)
                                                if di and _match_subtitle_stem(video_stem, di[0]):
                                                    sub_msg, sub_name, sub_size = m, di[0], int(di[2] or 0)
                                                    break
                                    if sub_msg is not None and sub_name:
                                        safe_sub = sanitize_filename(sub_name)
                                        sub_target = os.path.join(dest_dir, safe_sub)
                                        sub_part = f"{sub_target}.part"
                                        self._emit(
                                            f"[{sr_item.channel_name}] Legenda encontrada — baixando '{safe_sub}'..."
                                        )
                                        sub_cb = self._make_download_progress_cb(
                                            f"[{sr_item.channel_name}] Legenda {safe_sub}"
                                        )
                                        sub_path = await self._download_media_atomic(
                                            message=sub_msg,
                                            target_path=sub_target,
                                            part_path=sub_part,
                                            expected_size=sub_size,
                                            progress_cb=sub_cb,
                                            log_prefix=f"[{sr_item.channel_name}]",
                                            summary=summary,
                                            cancel_event=cancel_event,
                                            limiter=limiter,
                                            cooldown_state=cooldown_state,
                                        )
                                        if sub_path:
                                            self._emit(
                                                f"[{sr_item.channel_name}] Legenda salva em '{sub_path}'."
                                            )
                                except Exception as sub_exc:
                                    _log.warning("Falha ao buscar/baixar legenda para %s: %s", safe_name_str, sub_exc)

                            # Move vídeo (e legenda, se baixada) para a biblioteca padrão de Filmes/Séries/Desenhos
                            from media_management.finder.video_classifier import classify_video

                            vkind = classify_video(
                                safe_name_str, channel_name=sr_item.channel_name
                            ).kind
                            target_key = (
                                "cartoon_library_path"
                                if vkind == "cartoon"
                                else ("series_library_path" if vkind == "series" else "movie_library_path")
                            )
                            lib_root = ""
                            try:
                                row = self.state.db._conn.execute(
                                    "SELECT value FROM settings WHERE key = ?",
                                    (target_key,),
                                ).fetchone()
                                if row and row[0]:
                                    import json as _json

                                    parsed = _json.loads(row[0])
                                    lib_root = str(parsed if isinstance(parsed, str) else row[0]).strip()
                            except Exception:
                                lib_root = ""
                            if lib_root:
                                moved_vid = _move_file_no_overwrite(path, lib_root)
                                if moved_vid:
                                    path = moved_vid
                                    self._emit(
                                        f"[{sr_item.channel_name}] Vídeo movido para '{moved_vid}'."
                                    )
                                    rec_details = f"Canal: {sr_item.channel_name} | Movido para {moved_vid}"
                                if sub_path:
                                    moved_sub = _move_file_no_overwrite(sub_path, lib_root)
                                    if moved_sub:
                                        self._emit(
                                            f"[{sr_item.channel_name}] Legenda movida para '{moved_sub}'."
                                        )
                        elif (
                            media_kind == "book"
                            and self.config.calibre_library_path
                        ):
                            self._emit(
                                f"[{sr_item.channel_name}] Importando '{safe_name_str}' na biblioteca Calibre padrão..."
                            )
                            cal_svc = CalibreService(self.config, log_callback=self._emit)
                            res = await asyncio.to_thread(
                                cal_svc.add_to_library, path, cancel_event
                            )
                            calibre_id = res.matched_ids[0] if res.matched_ids else None
                            if res.status == "imported":
                                summary.imported += 1
                                rec_status = "imported"
                                rec_details = f"Canal: {sr_item.channel_name} | {res.message}"
                            elif res.status == "duplicate":
                                summary.duplicates += 1
                                rec_status = "duplicate"
                                rec_details = f"Canal: {sr_item.channel_name} | {res.message}"
                            elif res.status == "skipped":
                                rec_status = "downloaded_only"
                                rec_details = f"Canal: {sr_item.channel_name} | {res.message}"
                            else:
                                summary.errors_count += 1
                                rec_status = "error"
                                rec_details = f"Canal: {sr_item.channel_name} | {res.message}"

                        self.state.log_imported_record(
                            ImportedRecord(
                                channel_id=sr_item.channel_id,
                                message_id=sr_item.message_id,
                                filename=safe_name_str,
                                file_size=actual_size,
                                message_date=sr_item.date_iso,
                                status=rec_status,
                                details=rec_details,
                                calibre_id=calibre_id,
                                ext=sr_item.ext,
                                source="global_search",
                            )
                        )
                        if rec_status == "imported":
                            self._emit(
                                f"[{sr_item.channel_name}] Importado no Calibre e removido de '{path}'."
                            )
                        else:
                            self._emit(f"[{sr_item.channel_name}] Salvo em '{path}'.")
                    else:
                        summary.errors_count += 1
                        self._emit(
                            f"[{sr_item.channel_name}] [ERRO] Falha ao baixar '{safe_name_str}'."
                        )
                finally:
                    await limiter.release()

            for idx, item in enumerate(items, start=1):
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    self._emit("[BUSCA GLOBAL] Download cancelado pelo usuário.")
                    break
                summary.total_seen += 1
                safe_name = sanitize_filename(
                    item.filename, fallback=f"msg_{item.message_id}{item.ext}"
                )
                ok_space, free_bytes = file_utils.has_enough_disk_space(dest_dir, item.file_size)
                if not ok_space:
                    self._emit(
                        f"[{item.channel_name}] [ESPAÇO INSUFICIENTE] '{safe_name}': "
                        f"precisa {format_bytes(item.file_size)}, livre {format_bytes(free_bytes)}."
                    )
                    summary.errors_count += 1
                    continue

                message = prefetched.get((item.channel_id, item.message_id))
                if not message:
                    self._emit(
                        f"[{item.channel_name}] [AVISO] Mensagem ID {item.message_id} não encontrada."
                    )
                    summary.errors_count += 1
                    continue

                await limiter.acquire()
                if cancel_event and cancel_event.is_set():
                    await limiter.release()
                    summary.cancelled = True
                    break

                if last_download_at is not None and base_interval > 0:
                    wait_s = compute_jittered_interval(base_interval, jitter_pct)
                    elapsed = asyncio.get_running_loop().time() - last_download_at
                    remaining = wait_s - elapsed
                    if remaining > 0:
                        await self._cancellable_sleep(remaining, cancel_event)
                        if cancel_event and cancel_event.is_set():
                            await limiter.release()
                            summary.cancelled = True
                            break

                target_path = os.path.join(dest_dir, safe_name)
                part_path = f"{target_path}.part"
                for p in (part_path, target_path):
                    if os.path.exists(p):
                        try:
                            os.remove(p)
                        except OSError:
                            pass

                task = asyncio.create_task(
                    _download_one(idx, item, message, safe_name, target_path, part_path)
                )
                active_tasks.add(task)
                task.add_done_callback(active_tasks.discard)

            if active_tasks:
                if summary.cancelled:
                    for t in list(active_tasks):
                        t.cancel()
                await asyncio.gather(*list(active_tasks), return_exceptions=True)

            self._emit(
                f"[BUSCA GLOBAL] Download finalizado! Selecionados: {total} | "
                f"Baixados: {summary.downloaded} | Erros: {summary.errors_count}"
            )
        except asyncio.CancelledError:
            summary.cancelled = True
            for t in list(active_tasks):
                t.cancel()
            if active_tasks:
                await asyncio.gather(*list(active_tasks), return_exceptions=True)
            self._emit("[BUSCA GLOBAL] Download interrompido imediatamente.")
        except Exception as exc:
            self._emit(f"[BUSCA GLOBAL] Erro no download: {exc}")
            summary.errors_count += 1
        finally:
            await self._safe_disconnect(client)

        return summary

    async def download_by_link(
        self,
        url: str,
        dest_dir: str,
        cancel_event: Optional[threading.Event] = None,
    ) -> DownloadSummary:
        """Baixa um único arquivo a partir de um link t.me/c/<id>/<msg_id> ou t.me/<user>/<msg_id>."""
        parsed = parse_telegram_message_link(url)
        if parsed is None:
            self._emit(f"[LINK] URL inválida: '{url}'")
            return DownloadSummary(errors_count=1)

        peer, msg_id = parsed
        self._emit(f"[LINK] Buscando mensagem ID {msg_id} em {peer}...")
        client = self._create_client()
        try:
            await client.start()
            entity = await client.get_entity(peer)
            message = await client.get_messages(entity, ids=msg_id)
            if not message:
                self._emit(f"[LINK] Mensagem ID {msg_id} não encontrada.")
                return DownloadSummary(errors_count=1)
            doc_info = self._extract_document_info(message)
            if not doc_info:
                self._emit(f"[LINK] Mensagem ID {msg_id} não possui arquivo/documento.")
                return DownloadSummary(ignored=1)
            filename, ext, file_size = doc_info
            ch_id = int(getattr(entity, "id", 0) or (peer if isinstance(peer, int) else 0))
            if ch_id > 0 and not str(ch_id).startswith("-100"):
                ch_id = int(f"-100{ch_id}")
            ch_name = str(getattr(entity, "title", None) or peer)
            date_local, date_iso = self._format_local_date(getattr(message, "date", None))
            item = GlobalSearchResult(
                channel_id=ch_id,
                channel_name=ch_name,
                message_id=int(msg_id),
                date_local=date_local,
                date_iso=date_iso,
                filename=filename or f"msg_{msg_id}{ext}",
                ext=ext,
                file_size=file_size,
            )
        except asyncio.CancelledError:
            return DownloadSummary(cancelled=True)
        except Exception as exc:
            self._emit(f"[LINK] Erro ao buscar mensagem: {exc}")
            return DownloadSummary(errors_count=1)
        finally:
            await self._safe_disconnect(client)

        return await self.download_search_results(
            [item], dest_dir=dest_dir, cancel_event=cancel_event
        )

__all__ = ["GlobalSearchMixin"]
