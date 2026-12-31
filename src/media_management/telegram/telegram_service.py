"""Serviço assíncrono de download, varredura por datas e importação seletiva do Telegram."""

from __future__ import annotations

import asyncio
import collections
import datetime
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

from telethon import TelegramClient, errors
from telethon.tl.types import InputMessagesFilterDocument

from media_management.telegram.calibre_service import CalibreCatalog, CalibreService, normalize_text
from media_management.telegram.concurrency import AdaptiveConcurrencyLimiter, compute_jittered_interval
from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.file_utils import (
    format_bytes,
    has_enough_disk_space,
    matches_channel_filters,
    resolve_download_dir,
    sanitize_filename,
)
from media_management.telegram.state import ImportedRecord, StateRepository

_PRIVATE_LINK_RE = re.compile(r"(?:https?://)?t\.me/c/(\d+)/(\d+)", re.IGNORECASE)
_PUBLIC_LINK_RE = re.compile(
    r"(?:https?://)?t\.me/([A-Za-z0-9_]{4,})/(\d+)", re.IGNORECASE
)


def parse_telegram_message_link(url: str) -> Optional[tuple[int | str, int]]:
    """Extrai (channel_id_ou_username, message_id) de um link t.me."""
    text = (url or "").strip()
    if not text:
        return None
    m_priv = _PRIVATE_LINK_RE.search(text)
    if m_priv:
        return int(f"-100{m_priv.group(1)}"), int(m_priv.group(2))
    m_pub = _PUBLIC_LINK_RE.search(text)
    if m_pub:
        username = m_pub.group(1)
        if username.lower() != "c":
            return username, int(m_pub.group(2))
    return None


__all__ = [
    "AdaptiveConcurrencyLimiter",
    "DownloadSummary",
    "GlobalSearchResult",
    "ScannedFileItem",
    "TelegramService",
    "compute_jittered_interval",
    "format_bytes",
    "has_enough_disk_space",
    "parse_telegram_message_link",
    "sanitize_filename",
]

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, str], None]
ChannelStatusCallback = Callable[[int, str, str, int, int, int, int], None]


@dataclass
class DownloadSummary:
    """Resumo final de uma execução de download incremental ou seletivo."""

    total_seen: int = 0
    downloaded: int = 0
    imported: int = 0
    duplicates: int = 0
    ignored: int = 0
    errors_count: int = 0
    last_downloaded_id: Optional[int] = None
    cancelled: bool = False


@dataclass
class ScannedFileItem:
    """Item encontrado durante a varredura de um intervalo de datas no canal."""

    message_id: int
    date_local: str
    date_iso: str
    filename: str
    ext: str
    file_size: int
    status: str  # "imported" | "duplicate" | "downloaded_local" | "pending" | "ignored"
    status_detail: str
    selected_by_default: bool


@dataclass
class GlobalSearchResult:
    """Resultado de busca global por palavras em um canal assinado."""

    channel_id: int
    channel_name: str
    message_id: int
    date_local: str
    date_iso: str
    filename: str
    ext: str
    file_size: int
    local_status: str = ""  # "" | "imported" | "duplicate" | "downloaded_only"


class TelegramService:
    """Orquestra operações com Telethon, estado local e CalibreService."""

    def __init__(
        self,
        config: AppConfig,
        log_callback: Optional[LogCallback] = None,
        progress_callback: Optional[ProgressCallback] = None,
        channel_status_callback: Optional[ChannelStatusCallback] = None,
    ) -> None:
        self.config = config
        self._log = log_callback or print
        self._progress = progress_callback
        self._channel_status = channel_status_callback
        self.state = StateRepository(
            state_file_path=config.state_file_path,
            ignored_log_path=config.ignored_log_file_path,
            imported_history_path=config.imported_history_file_path,
            calibre_log_path=config.calibre_log_file_path,
            default_start_message_id=config.default_start_message_id,
            database_path=config.database_file_path,
            channel_id=config.channel_id,
        )
        self.calibre = CalibreService(config, log_callback=self._log)

    def _emit(self, message: str) -> None:
        self._log(message)

    def _emit_progress(self, current: int, total: int, label: str = "") -> None:
        if self._progress:
            self._progress(current, total, label)

    def _emit_channel_status(
        self,
        channel_id: int,
        name: str,
        status: str,
        downloaded: int = 0,
        imported: int = 0,
        duplicates: int = 0,
        errors_count: int = 0,
    ) -> None:
        if self._channel_status:
            self._channel_status(
                channel_id, name, status, downloaded, imported, duplicates, errors_count
            )

    def _create_client(self) -> TelegramClient:
        return TelegramClient(
            self.config.session_path, self.config.api_id, self.config.api_hash
        )

    async def list_subscribed_channels(
        self, cancel_event: Optional[threading.Event] = None
    ) -> List[dict]:
        """Lista os canais e supergrupos assinados pela conta do Telegram."""
        self._emit("[CANAIS] Buscando canais assinados pela conta do Telegram...")
        channels: List[dict] = []
        client = self._create_client()
        try:
            await client.start()
            async for dialog in client.iter_dialogs():
                if cancel_event and cancel_event.is_set():
                    self._emit("[CANAIS] Busca interrompida pelo usuário.")
                    break
                if not (dialog.is_channel or dialog.is_group):
                    continue
                entity = dialog.entity
                username = str(getattr(entity, "username", "") or "")
                is_broadcast = bool(getattr(entity, "broadcast", False))
                channels.append(
                    {
                        "channel_id": int(dialog.id),
                        "name": str(dialog.name or dialog.title or dialog.id),
                        "username": username,
                        "is_broadcast": is_broadcast,
                    }
                )
            channels.sort(key=lambda c: c["name"].lower())
            self._emit(f"[CANAIS] {len(channels)} canal(is)/grupo(s) encontrado(s).")
            return channels
        except asyncio.CancelledError:
            self._emit("[CANAIS] Busca interrompida imediatamente.")
            return []
        finally:
            await self._safe_disconnect(client)

    async def get_latest_message_id(
        self, channel_id: int, cancel_event: Optional[threading.Event] = None
    ) -> int:
        """Retorna o ID da última mensagem de um canal (ou 1 se estiver vazio)."""
        self._emit(
            f"[CANAIS] Buscando o ID da última mensagem do canal {channel_id}..."
        )
        client = self._create_client()
        try:
            await client.start()
            if cancel_event and cancel_event.is_set():
                return 1
            entity = await client.get_entity(int(channel_id))
            messages = await client.get_messages(entity, limit=1)
            if messages and getattr(messages[0], "id", None) is not None:
                latest_id = int(messages[0].id)
                self._emit(
                    f"[CANAIS] Última mensagem do canal {channel_id}: ID {latest_id}."
                )
                return latest_id
            self._emit(
                f"[CANAIS] Nenhuma mensagem encontrada no canal {channel_id}; usando ID 1."
            )
            return 1
        except asyncio.CancelledError:
            self._emit("[CANAIS] Busca do último ID interrompida.")
            return 1
        finally:
            await self._safe_disconnect(client)

    async def search_files_across_channels(
        self,
        query: str,
        limit_per_channel: int = 100,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[GlobalSearchResult]:
        """Busca arquivos em todos os canais usando messages.searchGlobal (entity=None).

        É o mesmo RPC do cliente oficial do Telegram: muito mais rápido e muito
        mais seguro contra FloodWait do que iterar canal por canal.
        """
        clean_query = (query or "").strip()
        if not clean_query:
            return []

        tokens = [t for t in normalize_text(clean_query).split() if t]
        results: List[GlobalSearchResult] = []
        limit = max(1, int(limit_per_channel))

        self._emit(
            f"[BUSCA GLOBAL] Pesquisando '{clean_query}' via searchGlobal "
            f"(limite: {limit} resultado(s))..."
        )
        client = self._create_client()
        try:
            await client.start()
            for attempt in range(2):
                try:
                    seen_count = 0
                    async for message in client.iter_messages(
                        None,
                        search=clean_query,
                        filter=InputMessagesFilterDocument(),
                        limit=limit,
                    ):
                        if cancel_event and cancel_event.is_set():
                            self._emit("[BUSCA GLOBAL] Cancelada pelo usuário.")
                            break
                        seen_count += 1
                        if seen_count % 25 == 0:
                            self._emit_progress(
                                seen_count,
                                limit,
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
                        fname_norm = normalize_text(filename)
                        if tokens and not all(tok in fname_norm for tok in tokens):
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
                    self._emit(
                        f"[{sr_item.channel_name}] ({idx_num}/{total}) Baixando '{safe_name_str}' "
                        f"(ativos: {limiter.active}/{limiter.current_limit})..."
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
                        self.state.log_imported_record(
                            ImportedRecord(
                                channel_id=sr_item.channel_id,
                                message_id=sr_item.message_id,
                                filename=safe_name_str,
                                file_size=actual_size,
                                message_date=sr_item.date_iso,
                                status="downloaded_only",
                                details=f"Salvo em {path}",
                                ext=sr_item.ext,
                                source="global_search",
                            )
                        )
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
                ok_space, free_bytes = has_enough_disk_space(dest_dir, item.file_size)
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

    @staticmethod
    def _extract_document_info(message) -> Optional[tuple[str, str, int]]:
        """Extrai (filename, ext, size) se a mensagem contiver um documento."""
        if not message.media or not hasattr(message.media, "document"):
            return None
        doc = message.media.document
        filename = ""
        for attr in getattr(doc, "attributes", []) or []:
            if hasattr(attr, "file_name"):
                filename = attr.file_name or ""
                break
        ext = os.path.splitext(filename)[1].lower()
        size = int(getattr(doc, "size", 0) or 0)
        return filename, ext, size

    @staticmethod
    def _format_local_date(dt: Optional[datetime.datetime]) -> tuple[str, str]:
        if dt is None:
            return "", ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        local_dt = dt.astimezone()
        return local_dt.strftime("%d/%m/%Y %H:%M"), dt.isoformat()

    @staticmethod
    async def _safe_disconnect(client: TelegramClient) -> None:
        """Desconecta o cliente Telethon com timeout curto para nunca travar no encerramento."""
        try:
            await asyncio.wait_for(client.disconnect(), timeout=2.0)
        except Exception:
            pass

    def _make_download_progress_cb(self, label_prefix: str):
        """Cria callback de progresso em bytes/MB/velocidade com throttle (~0.25s)."""
        state = {"last_emit": 0.0, "start": time.monotonic()}

        def _cb(current: int, total: int) -> None:
            now = time.monotonic()
            if current < total and (now - state["last_emit"]) < 0.25:
                return
            state["last_emit"] = now
            elapsed = max(0.001, now - state["start"])
            speed = current / elapsed
            if total > 0:
                pct = (current / total) * 100.0
                text = (
                    f"{label_prefix}: {pct:.0f}% "
                    f"({format_bytes(current)} / {format_bytes(total)} — {format_bytes(speed)}/s)"
                )
                self._emit_progress(int(current), int(total), text)
            else:
                text = f"{label_prefix}: {format_bytes(current)} ({format_bytes(speed)}/s)"
                self._emit_progress(0, 0, text)

        return _cb

    async def _download_media_atomic(
        self,
        message,
        target_path: str,
        part_path: str,
        expected_size: int,
        progress_cb,
        log_prefix: str,
        summary: DownloadSummary,
        cancel_event: Optional[threading.Event] = None,
        limiter: Optional[AdaptiveConcurrencyLimiter] = None,
        cooldown_state: Optional[dict[str, float]] = None,
        max_network_retries: int = 3,
    ) -> Optional[str]:
        """Helper único de download atômico (.part + validação de tamanho + retries).

        Compartilhado entre Busca Global, Round-Robin e Download Incremental.
        """
        download_completed = False
        network_attempts = 0
        while True:
            if cancel_event and cancel_event.is_set():
                summary.cancelled = True
                return None

            if cooldown_state is not None:
                now_t = asyncio.get_running_loop().time()
                cd_until = cooldown_state.get("until", 0.0)
                if cd_until > now_t:
                    await self._cancellable_sleep(cd_until - now_t, cancel_event)
                    if cancel_event and cancel_event.is_set():
                        summary.cancelled = True
                        return None

            try:
                tmp_path = await message.download_media(
                    file=part_path, progress_callback=progress_cb
                )
                if tmp_path and os.path.exists(tmp_path):
                    if expected_size > 0:
                        actual_sz = os.path.getsize(tmp_path)
                        if actual_sz != expected_size:
                            raise ConnectionError(
                                f"download incompleto ({actual_sz}/{expected_size} bytes)"
                            )
                    os.replace(tmp_path, target_path)
                    path = target_path
                else:
                    path = None
                download_completed = True
                if cooldown_state is not None:
                    cooldown_state["last_download_at"] = asyncio.get_running_loop().time()
                return path
            except asyncio.CancelledError:
                summary.cancelled = True
                if not download_completed and os.path.exists(part_path):
                    try:
                        os.remove(part_path)
                        self._emit(f"{log_prefix} [CANCELADO] Arquivo parcial removido: {part_path}")
                    except OSError:
                        pass
                raise
            except errors.FloodWaitError as exc:
                if limiter is not None:
                    reduced, prev_lim = await limiter.on_flood_wait()
                    if reduced:
                        self._emit(
                            f"[AUTO-LIMIT] Telegram reclamou (FloodWait {exc.seconds}s). "
                            f"Reduzindo automaticamente de {prev_lim} para 1 download por vez!"
                        )
                wait_fw = exc.seconds + 5
                if cooldown_state is not None:
                    cooldown_state["until"] = max(
                        cooldown_state.get("until", 0.0),
                        asyncio.get_running_loop().time() + wait_fw,
                    )
                self._emit(
                    f"{log_prefix} FloodWait: aguardando {exc.seconds}s (+5s margem)..."
                )
                await self._cancellable_sleep(wait_fw, cancel_event)
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    return None
            except (ConnectionError, TimeoutError, OSError) as exc:
                network_attempts += 1
                if network_attempts > max_network_retries:
                    self._emit(
                        f"{log_prefix} [ERRO] Falha de rede após {max_network_retries} "
                        f"tentativa(s): {exc}"
                    )
                    return None
                backoff = 2 ** network_attempts
                self._emit(
                    f"{log_prefix} [REDE] Erro transitório ({exc}). "
                    f"Tentativa {network_attempts}/{max_network_retries} em {backoff}s..."
                )
                await self._cancellable_sleep(backoff, cancel_event)

    async def _download_and_process_message(
        self,
        message,
        filename: str,
        file_size: int,
        summary: DownloadSummary,
        advance_state_strict: bool,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Baixa um arquivo de mensagem com retry de FloodWait/rede, espaço em disco e Calibre."""
        download_dir = self.config.download_path
        os.makedirs(download_dir, exist_ok=True)
        safe_name = sanitize_filename(
            filename, fallback=f"msg_{message.id}"
        ) if filename else ""
        target_path = os.path.join(download_dir, safe_name) if safe_name else None

        ok_space, free_bytes = has_enough_disk_space(download_dir, file_size)
        if not ok_space:
            self._emit(
                f"[ESPAÇO INSUFICIENTE] ID {message.id} ('{safe_name}'): "
                f"precisa {format_bytes(file_size)}, livre {format_bytes(free_bytes)}."
            )
            summary.errors_count += 1
            return

        if target_path and os.path.exists(target_path):
            os.remove(target_path)
            self._emit(f"[SOBRESCREVENDO] Arquivo existente removido: {target_path}")

        self._emit(f"Baixando mensagem ID {message.id} | arquivo='{safe_name or filename}'...")
        _, msg_date_iso = self._format_local_date(getattr(message, "date", None))
        progress_cb = self._make_download_progress_cb(
            f"ID {message.id} ({safe_name or filename})"
        )

        download_completed = False
        network_attempts = 0
        max_network_retries = 3
        while True:
            if cancel_event and cancel_event.is_set():
                summary.cancelled = True
                return
            try:
                path = await message.download_media(
                    file=target_path or download_dir,
                    progress_callback=progress_cb,
                )
                download_completed = True
                if not path:
                    self._emit(
                        f"[ERRO] Não foi possível baixar mídia da mensagem ID {message.id}."
                    )
                    summary.errors_count += 1
                    return

                self._emit(f"Salvo em: {path}")
                summary.downloaded += 1
                summary.last_downloaded_id = message.id

                if advance_state_strict:
                    self.state.save_next_message_id(message.id + 1)
                else:
                    self.state.advance_next_message_id(message.id + 1)

                actual_size = file_size or (
                    os.path.getsize(path) if os.path.exists(path) else 0
                )
                calibre_result = await asyncio.to_thread(
                    self.calibre.add_to_library, path, cancel_event
                )
                if calibre_result.status == "imported":
                    summary.imported += 1
                    rec_status = "imported"
                elif calibre_result.status == "duplicate":
                    summary.duplicates += 1
                    rec_status = "duplicate"
                elif calibre_result.status == "skipped":
                    rec_status = "downloaded_only"
                else:
                    summary.errors_count += 1
                    rec_status = "error"

                calibre_id = (
                    calibre_result.matched_ids[0]
                    if calibre_result.matched_ids
                    else None
                )
                self.state.log_imported_record(
                    ImportedRecord(
                        message_id=message.id,
                        filename=filename or os.path.basename(path),
                        file_size=actual_size,
                        message_date=msg_date_iso,
                        status=rec_status,
                        details=calibre_result.message,
                        calibre_id=calibre_id,
                        source="download" if advance_state_strict else "period_import",
                    )
                )
                return
            except asyncio.CancelledError:
                summary.cancelled = True
                if not download_completed and target_path and os.path.exists(target_path):
                    try:
                        os.remove(target_path)
                        self._emit(
                            f"[CANCELADO] Arquivo parcial removido: {target_path}"
                        )
                    except OSError:
                        pass
                raise
            except errors.FloodWaitError as exc:
                wait_seconds = exc.seconds + 5
                self._emit(
                    f"FloodWait: aguardando {exc.seconds}s (+5s margem) antes de continuar..."
                )
                await self._cancellable_sleep(wait_seconds, cancel_event)
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    return
            except (ConnectionError, TimeoutError, OSError) as exc:
                network_attempts += 1
                if network_attempts > max_network_retries:
                    self._emit(
                        f"[ERRO] Falha de rede após {max_network_retries} tentativa(s) "
                        f"em ID {message.id}: {exc}"
                    )
                    summary.errors_count += 1
                    return
                backoff = 2 ** network_attempts
                self._emit(
                    f"[REDE] Erro transitório em ID {message.id} ({exc}). "
                    f"Tentativa {network_attempts}/{max_network_retries} em {backoff}s..."
                )
                await self._cancellable_sleep(backoff, cancel_event)

    @staticmethod
    async def _cancellable_sleep(
        seconds: float, cancel_event: Optional[threading.Event]
    ) -> None:
        if seconds <= 0:
            return
        if not cancel_event:
            await asyncio.sleep(seconds)
            return
        remaining = seconds
        while remaining > 0:
            if cancel_event.is_set():
                return
            step = min(0.25, remaining)
            await asyncio.sleep(step)
            remaining -= step

    async def download_incremental(
        self, cancel_event: Optional[threading.Event] = None
    ) -> DownloadSummary:
        """Executa o download incremental a partir do próximo ID salvo em estado."""
        summary = DownloadSummary()
        start_id = self.state.load_next_message_id()
        allowed_exts = self.config.allowed_extensions_set

        self._emit(
            f"Iniciando a partir do ID {start_id} "
            f"(lido de '{self.config.state_file_path}' ou padrão)"
        )

        client = self._create_client()
        try:
            await client.start()
            self._emit("Conectado ao Telegram com sucesso!")

            os.makedirs(self.config.download_path, exist_ok=True)
            entity = await client.get_entity(self.config.channel_id)
            self._emit(
                f"Iniciando busca a partir do ID {start_id} em ordem crescente..."
            )

            async for message in client.iter_messages(
                entity, offset_id=start_id - 1, reverse=True
            ):
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    self._emit("[CANCELADO] Execução interrompida pelo usuário.")
                    break

                summary.total_seen += 1
                doc_info = self._extract_document_info(message)
                if not doc_info:
                    continue

                filename, ext, file_size = doc_info
                if ext not in allowed_exts:
                    self._emit(
                        f"[IGNORADO] ID={message.id} | arquivo='{filename}' | extensão='{ext}'"
                    )
                    self.state.log_ignored_file(message.id, filename, ext)
                    summary.ignored += 1
                    continue

                self._emit_progress(
                    summary.downloaded,
                    0,
                    f"Baixando ID {message.id}: {filename}",
                )
                await self._download_and_process_message(
                    message=message,
                    filename=filename,
                    file_size=file_size,
                    summary=summary,
                    advance_state_strict=True,
                    cancel_event=cancel_event,
                )
                if summary.cancelled:
                    break

                wait_s = compute_jittered_interval(
                    self.config.delay_between_downloads,
                    self.config.interval_jitter_percent,
                )
                await self._cancellable_sleep(wait_s, cancel_event)

            if summary.last_downloaded_id is not None:
                self._emit(
                    f"Último ID baixado: {summary.last_downloaded_id} "
                    "(estado salvo progressivamente)"
                )

            self._emit(
                f"\nTotal de mensagens vistas: {summary.total_seen} | "
                f"Baixados: {summary.downloaded} | Importados Calibre: {summary.imported} | "
                f"Duplicados: {summary.duplicates} | Ignorados: {summary.ignored} | "
                f"Erros: {summary.errors_count}"
            )
            if not summary.cancelled:
                self._emit("\nDownload concluído com sucesso.")
        except asyncio.CancelledError:
            summary.cancelled = True
            self._emit("[CANCELADO] Download interrompido imediatamente pelo usuário.")
        except errors.FloodWaitError as exc:
            self._emit(
                f"FloodWait fora do loop principal: aguarde {exc.seconds}s e reinicie."
            )
            summary.errors_count += 1
        except Exception as exc:
            self._emit(f"Ocorreu um erro: {exc}")
            summary.errors_count += 1
        finally:
            await self._safe_disconnect(client)

        return summary

    async def download_channels_round_robin(
        self,
        channels: Sequence[ChannelConfig],
        cancel_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
    ) -> DownloadSummary:
        """Baixa de vários canais em 1 única conexão Telethon, alternando em Round-Robin.

        - Respeita 1 download por vez com intervalo global + jitter anti-flood.
        - Canais com import_to_calibre=True enviam o arquivo para uma fila local em
          background (com lock por biblioteca), rodando durante o intervalo anti-flood.
        - Canais com import_to_calibre=False apenas salvam na pasta configurada.
        """
        summary = DownloadSummary()
        channel_list = list(channels)
        if not channel_list:
            self._emit("[AGENDADOR] Nenhum canal ativo selecionado.")
            return summary

        base_interval = max(0, int(self.config.global_download_interval))
        jitter_pct = max(0, min(90, int(self.config.interval_jitter_percent)))
        files_per_turn = max(1, int(self.config.files_per_turn))
        max_per_session = max(0, int(self.config.max_downloads_per_session))
        max_concurrent = max(1, int(self.config.max_concurrent_downloads))
        cap_label = str(max_per_session) if max_per_session > 0 else "ilimitado"

        self._emit(
            f"[AGENDADOR] Iniciando Round-Robin em {len(channel_list)} canal(is) | "
            f"Simultâneos: {max_concurrent} (auto-reduz p/ 1 em FloodWait) | "
            f"Intervalo global: {base_interval}s (±{jitter_pct}%) | "
            f"Arquivos por turno: {files_per_turn} | Limite sessão: {cap_label}"
        )

        limiter = AdaptiveConcurrencyLimiter(initial_limit=max_concurrent)
        active_downloads: set[asyncio.Task] = set()
        planned_downloads = 0
        global_cooldown_until = 0.0

        # Fila local de importação no Calibre (roda durante o intervalo anti-flood)
        calibre_queue: asyncio.Queue = asyncio.Queue()
        library_locks: dict[str, asyncio.Lock] = {}
        ch_stats: dict[int, dict[str, int]] = {
            c.channel_id: {"dl": 0, "imp": 0, "dup": 0, "err": 0}
            for c in channel_list
        }

        def _push_status(ch_obj: ChannelConfig, label: str) -> None:
            st = ch_stats[ch_obj.channel_id]
            self._emit_channel_status(
                ch_obj.channel_id,
                ch_obj.name,
                label,
                st["dl"],
                st["imp"],
                st["dup"],
                st["err"],
            )

        async def _calibre_worker() -> None:
            while True:
                job = await calibre_queue.get()
                if job is None:
                    calibre_queue.task_done()
                    break
                ch_cfg, ch_state, ch_calibre, file_path, msg_id, fname, size, date_iso = job
                lib_key = os.path.normcase(os.path.abspath(ch_cfg.calibre_library_path))
                lock = library_locks.setdefault(lib_key, asyncio.Lock())
                try:
                    async with lock:
                        res = await asyncio.to_thread(
                            ch_calibre.add_to_library, file_path, cancel_event
                        )
                    if res.status == "imported":
                        summary.imported += 1
                        ch_stats[ch_cfg.channel_id]["imp"] += 1
                        rec_status = "imported"
                    elif res.status == "duplicate":
                        summary.duplicates += 1
                        ch_stats[ch_cfg.channel_id]["dup"] += 1
                        rec_status = "duplicate"
                    elif res.status == "skipped":
                        rec_status = "downloaded_only"
                    else:
                        summary.errors_count += 1
                        ch_stats[ch_cfg.channel_id]["err"] += 1
                        rec_status = "error"
                    _push_status(ch_cfg, "Na fila")
                    calibre_id = res.matched_ids[0] if res.matched_ids else None
                    ch_state.log_imported_record(
                        ImportedRecord(
                            channel_id=ch_cfg.channel_id,
                            message_id=msg_id,
                            filename=fname,
                            file_size=size,
                            message_date=date_iso,
                            status=rec_status,
                            details=res.message,
                            calibre_id=calibre_id,
                            source="round_robin",
                        )
                    )
                except asyncio.CancelledError:
                    calibre_queue.task_done()
                    raise
                except Exception as exc:
                    summary.errors_count += 1
                    self._emit(f"[{ch_cfg.name}] [CALIBRE] Erro na fila: {exc}")
                finally:
                    calibre_queue.task_done()

        calibre_task = asyncio.create_task(_calibre_worker())
        client = self._create_client()

        try:
            await client.start()
            self._emit("[AGENDADOR] Conectado ao Telegram (conexão única).")

            # Prepara cursores lazy por canal
            queue: collections.deque = collections.deque()
            for ch in channel_list:
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    break
                eff_cfg = ch.to_app_config(self.config)
                ch_state = StateRepository(
                    state_file_path=eff_cfg.state_file_path,
                    ignored_log_path=eff_cfg.ignored_log_file_path,
                    imported_history_path=eff_cfg.imported_history_file_path,
                    calibre_log_path=eff_cfg.calibre_log_file_path,
                    default_start_message_id=eff_cfg.default_start_message_id,
                    database_path=eff_cfg.database_file_path,
                    channel_id=ch.channel_id,
                )
                ch_log = lambda msg, _name=ch.name: self._emit(f"[{_name}] {msg}")
                ch_calibre = CalibreService(eff_cfg, log_callback=ch_log)
                start_id = ch_state.load_next_message_id()
                try:
                    entity = await client.get_entity(ch.channel_id)
                except Exception as exc:
                    self._emit(f"[{ch.name}] [ERRO] Não foi possível acessar canal: {exc}")
                    summary.errors_count += 1
                    continue

                os.makedirs(eff_cfg.download_path, exist_ok=True)
                mode_label = (
                    "Calibre" if (ch.import_to_calibre and ch.calibre_library_path) else "Somente download"
                )
                self._emit(
                    f"[{ch.name}] Na fila a partir do ID {start_id} ({mode_label} → {eff_cfg.download_path})."
                )
                it = client.iter_messages(
                    entity, offset_id=start_id - 1, reverse=True
                ).__aiter__()
                queue.append(
                    {
                        "ch": ch,
                        "cfg": eff_cfg,
                        "state": ch_state,
                        "calibre": ch_calibre,
                        "allowed": eff_cfg.allowed_extensions_set,
                        "it": it,
                    }
                )

            async def _execute_one_download(
                ch_obj: ChannelConfig,
                eff_cfg_obj: AppConfig,
                ch_state_obj: StateRepository,
                ch_calibre_obj: CalibreService,
                msg_obj,
                safe_name_str: str,
                file_sz: int,
                target_p: str,
                part_p: str,
                date_iso_str: str,
            ) -> None:
                nonlocal global_cooldown_until, last_download_at
                try:
                    self._emit(
                        f"[{ch_obj.name}] Baixando ID {msg_obj.id} | '{safe_name_str}' "
                        f"(ativos: {limiter.active}/{limiter.current_limit})..."
                    )
                    _push_status(ch_obj, f"Baixando ID {msg_obj.id}")
                    progress_cb = self._make_download_progress_cb(
                        f"[{ch_obj.name}] ID {msg_obj.id}"
                    )
                    cooldown_state = {"until": global_cooldown_until}
                    path = await self._download_media_atomic(
                        message=msg_obj,
                        target_path=target_p,
                        part_path=part_p,
                        expected_size=file_sz,
                        progress_cb=progress_cb,
                        log_prefix=f"[{ch_obj.name}]",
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
                    if not path:
                        self._emit(
                            f"[{ch_obj.name}] [ERRO] Falha ao baixar mídia da mensagem ID {msg_obj.id}."
                        )
                        summary.errors_count += 1
                        ch_stats[ch_obj.channel_id]["err"] += 1
                        return

                    summary.downloaded += 1
                    ch_stats[ch_obj.channel_id]["dl"] += 1
                    summary.last_downloaded_id = msg_obj.id
                    ch_state_obj.advance_next_message_id(msg_obj.id + 1)
                    _push_status(ch_obj, "Na fila")
                    actual_size = file_sz or (
                        os.path.getsize(path) if os.path.exists(path) else 0
                    )

                    if ch_obj.import_to_calibre and ch_obj.calibre_library_path:
                        self._emit(
                            f"[{ch_obj.name}] Salvo em '{path}' — enfileirado para Calibre."
                        )
                        await calibre_queue.put(
                            (
                                ch_obj,
                                ch_state_obj,
                                ch_calibre_obj,
                                path,
                                msg_obj.id,
                                safe_name_str,
                                actual_size,
                                date_iso_str,
                            )
                        )
                    else:
                        self._emit(
                            f"[{ch_obj.name}] Salvo em '{path}' (somente download)."
                        )
                        ch_state_obj.log_imported_record(
                            ImportedRecord(
                                channel_id=ch_obj.channel_id,
                                message_id=msg_obj.id,
                                filename=safe_name_str,
                                file_size=actual_size,
                                message_date=date_iso_str,
                                status="downloaded_only",
                                details=f"Salvo em {path}",
                                source="round_robin",
                            )
                        )
                finally:
                    await limiter.release()

            last_download_at: Optional[float] = None

            while queue:
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    self._emit("[CANCELADO] Agendador interrompido pelo usuário.")
                    break
                if max_per_session > 0 and planned_downloads >= max_per_session:
                    self._emit(
                        f"[LIMITE] Limite de {max_per_session} download(s) nesta sessão atingido."
                    )
                    break

                slot = queue.popleft()
                ch: ChannelConfig = slot["ch"]
                eff_cfg: AppConfig = slot["cfg"]
                ch_state: StateRepository = slot["state"]
                ch_calibre: CalibreService = slot["calibre"]
                allowed: set[str] = slot["allowed"]
                it = slot["it"]

                downloaded_this_turn = 0
                exhausted = False

                while downloaded_this_turn < files_per_turn:
                    if cancel_event and cancel_event.is_set():
                        summary.cancelled = True
                        break
                    if pause_event is not None and pause_event.is_set():
                        _push_status(ch, "Pausado")
                        self._emit_progress(
                            summary.downloaded, 0, "Pausado pelo usuário (clique em Retomar)"
                        )
                        while pause_event.is_set():
                            if cancel_event and cancel_event.is_set():
                                summary.cancelled = True
                                break
                            await asyncio.sleep(0.25)
                        if summary.cancelled:
                            break
                    if max_per_session > 0 and planned_downloads >= max_per_session:
                        break

                    try:
                        message = await it.__anext__()
                    except StopAsyncIteration:
                        exhausted = True
                        _push_status(ch, "Concluído")
                        self._emit(f"[{ch.name}] Sem mais mensagens novas.")
                        break

                    summary.total_seen += 1
                    doc_info = self._extract_document_info(message)
                    if not doc_info:
                        continue

                    raw_filename, ext, file_size = doc_info
                    safe_name = sanitize_filename(
                        raw_filename, fallback=f"msg_{message.id}{ext}"
                    )
                    if ext not in allowed:
                        self._emit(
                            f"[{ch.name}] [IGNORADO] ID={message.id} | '{safe_name}' | ext='{ext}'"
                        )
                        ch_state.log_ignored_file(message.id, safe_name, ext)
                        summary.ignored += 1
                        continue

                    ok_filter, filter_reason = matches_channel_filters(
                        safe_name,
                        file_size,
                        include_keywords=ch.include_keywords,
                        exclude_keywords=ch.exclude_keywords,
                        min_size_mb=ch.min_size_mb,
                        max_size_mb=ch.max_size_mb,
                    )
                    if not ok_filter:
                        self._emit(
                            f"[{ch.name}] [FILTRADO] ID={message.id} | '{safe_name}' — {filter_reason}"
                        )
                        ch_state.advance_next_message_id(message.id + 1)
                        summary.ignored += 1
                        continue

                    ok_space, free_bytes = has_enough_disk_space(
                        eff_cfg.download_path, file_size
                    )
                    if not ok_space:
                        self._emit(
                            f"[{ch.name}] [ESPAÇO INSUFICIENTE] ID {message.id} ('{safe_name}'): "
                            f"precisa {format_bytes(file_size)}, livre {format_bytes(free_bytes)}."
                        )
                        summary.errors_count += 1
                        continue

                    # Aguarda vaga no limitador adaptativo (2 → 1 automaticamente se FloodWait)
                    await limiter.acquire()
                    if cancel_event and cancel_event.is_set():
                        await limiter.release()
                        summary.cancelled = True
                        break

                    # Aguarda intervalo global anti-flood (com jitter) entre inícios de download
                    if last_download_at is not None and base_interval > 0:
                        wait_s = compute_jittered_interval(base_interval, jitter_pct)
                        elapsed = asyncio.get_running_loop().time() - last_download_at
                        remaining = wait_s - elapsed
                        if remaining > 0:
                            self._emit_progress(
                                summary.downloaded,
                                0,
                                f"Anti-flood: aguardando {remaining:.1f}s (próx: {ch.name})",
                            )
                            await self._cancellable_sleep(remaining, cancel_event)
                            if cancel_event and cancel_event.is_set():
                                await limiter.release()
                                summary.cancelled = True
                                break

                    msg_dt = getattr(message, "date", None)
                    dest_dir = resolve_download_dir(
                        eff_cfg.download_path,
                        ext=ext,
                        message_dt=msg_dt,
                        subfolder_mode=ch.subfolder_mode,
                    )
                    os.makedirs(dest_dir, exist_ok=True)
                    target_path = os.path.join(dest_dir, safe_name)
                    part_path = f"{target_path}.part"
                    for p in (part_path, target_path):
                        if os.path.exists(p):
                            try:
                                os.remove(p)
                            except OSError:
                                pass

                    _, msg_date_iso = self._format_local_date(msg_dt)
                    planned_downloads += 1
                    downloaded_this_turn += 1
                    task = asyncio.create_task(
                        _execute_one_download(
                            ch,
                            eff_cfg,
                            ch_state,
                            ch_calibre,
                            message,
                            safe_name,
                            file_size,
                            target_path,
                            part_path,
                            msg_date_iso,
                        )
                    )
                    active_downloads.add(task)
                    task.add_done_callback(active_downloads.discard)

                if summary.cancelled:
                    break
                if not exhausted:
                    queue.append(slot)

            # Aguarda downloads simultâneos em andamento
            if active_downloads:
                if summary.cancelled:
                    for t in list(active_downloads):
                        t.cancel()
                await asyncio.gather(*list(active_downloads), return_exceptions=True)

            # Finaliza fila local do Calibre se não foi cancelado
            if not summary.cancelled and not calibre_queue.empty():
                self._emit(
                    f"[CALIBRE] Aguardando conclusão de {calibre_queue.qsize()} importação(ões) pendente(s)..."
                )
            if not summary.cancelled:
                await calibre_queue.put(None)
                await calibre_task
            else:
                calibre_task.cancel()
                try:
                    await calibre_task
                except asyncio.CancelledError:
                    pass

            self._emit(
                f"\n[AGENDADOR] Finalizado! Vistas: {summary.total_seen} | "
                f"Baixados: {summary.downloaded} | Importados Calibre: {summary.imported} | "
                f"Duplicados: {summary.duplicates} | Ignorados: {summary.ignored} | "
                f"Erros: {summary.errors_count}"
            )
        except asyncio.CancelledError:
            summary.cancelled = True
            for t in list(active_downloads):
                t.cancel()
            if active_downloads:
                await asyncio.gather(*list(active_downloads), return_exceptions=True)
            calibre_task.cancel()
            try:
                await calibre_task
            except asyncio.CancelledError:
                pass
            self._emit("[CANCELADO] Agendador Round-Robin interrompido imediatamente.")
        except Exception as exc:
            self._emit(f"[AGENDADOR] Erro: {exc}")
            summary.errors_count += 1
            calibre_task.cancel()
            try:
                await calibre_task
            except asyncio.CancelledError:
                pass
        finally:
            await self._safe_disconnect(client)

        return summary

    async def scan_by_date_range(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre_catalog: bool = True,
        cancel_event: Optional[threading.Event] = None,
    ) -> List[ScannedFileItem]:
        """Varre o canal entre start_date e end_date em 2 etapas:
        1. Coleta nomes e metadados apenas das extensões configuradas.
        2. Consulta SQLite + catálogo Calibre para identificar quais não foram importados.
        """
        if start_date > end_date:
            raise ValueError("A data inicial não pode ser maior que a data final.")

        local_tz = datetime.datetime.now().astimezone().tzinfo
        start_dt_utc = datetime.datetime.combine(
            start_date, datetime.time.min, tzinfo=local_tz
        ).astimezone(datetime.timezone.utc)
        end_dt_utc = datetime.datetime.combine(
            end_date, datetime.time.max, tzinfo=local_tz
        ).astimezone(datetime.timezone.utc)

        self._emit(
            f"[PERÍODO 1/2] Buscando nomes de arquivos ({', '.join(sorted(self.config.allowed_extensions_set))}) "
            f"de {start_date.strftime('%d/%m/%Y')} até {end_date.strftime('%d/%m/%Y')}..."
        )

        allowed_exts = self.config.allowed_extensions_set
        raw_candidates: List[tuple[int, str, str, str, str, int]] = []
        scanned_messages = 0
        skipped_other_ext = 0

        client = self._create_client()
        try:
            await client.start()
            self._emit("[PERÍODO] Conectado ao Telegram!")
            entity = await client.get_entity(self.config.channel_id)

            async for message in client.iter_messages(
                entity,
                offset_date=end_dt_utc,
                reverse=False,
                filter=InputMessagesFilterDocument(),
            ):
                if cancel_event and cancel_event.is_set():
                    self._emit("[PERÍODO] Cancelado pelo usuário na etapa de coleta.")
                    return []

                msg_dt = message.date
                if msg_dt is None:
                    continue
                if msg_dt.tzinfo is None:
                    msg_dt = msg_dt.replace(tzinfo=datetime.timezone.utc)

                if msg_dt < start_dt_utc:
                    break

                scanned_messages += 1
                if scanned_messages % 50 == 0:
                    self._emit_progress(
                        scanned_messages,
                        0,
                        f"Coletando nomes ({scanned_messages} msgs, {len(raw_candidates)} arquivos)...",
                    )

                doc_info = self._extract_document_info(message)
                if not doc_info:
                    continue

                filename, ext, file_size = doc_info
                if ext not in allowed_exts:
                    skipped_other_ext += 1
                    continue

                date_local, date_iso = self._format_local_date(msg_dt)
                raw_candidates.append(
                    (
                        message.id,
                        date_local,
                        date_iso,
                        filename or f"sem_nome_{message.id}{ext}",
                        ext,
                        file_size,
                    )
                )
        except asyncio.CancelledError:
            self._emit("[PERÍODO] Coleta interrompida imediatamente pelo usuário.")
            return []
        except Exception as exc:
            self._emit(f"[PERÍODO] Erro durante coleta de nomes: {exc}")
            raise
        finally:
            await self._safe_disconnect(client)

        raw_candidates.sort(key=lambda row: row[0])
        self._emit(
            f"[PERÍODO 2/2] {len(raw_candidates)} arquivo(s) elegível(is) coletado(s) "
            f"({skipped_other_ext} de outras extensões ignorados). "
            "Verificando no SQLite e no Calibre quais não foram importados..."
        )

        # Etapa 2: conferência em lote no SQLite + Calibre + pasta local
        candidate_ids = [row[0] for row in raw_candidates]
        history = self.state.load_imported_history_by_id(candidate_ids)
        imported_norms = self.state.load_imported_filename_norms()
        duplicate_norms = self.state.load_duplicate_filename_norms()

        catalog: Optional[CalibreCatalog] = None
        if check_calibre_catalog and raw_candidates:
            catalog = self.calibre.load_catalog()

        local_files = set()
        if os.path.isdir(self.config.download_path):
            try:
                local_files = {
                    entry.lower() for entry in os.listdir(self.config.download_path)
                }
            except OSError:
                pass

        items: List[ScannedFileItem] = []
        for msg_id, date_local, date_iso, filename, ext, file_size in raw_candidates:
            status, detail, selected = self._classify_scanned_file(
                message_id=msg_id,
                filename=filename,
                ext=ext,
                file_size=file_size,
                allowed_exts=allowed_exts,
                history=history,
                duplicate_names=duplicate_norms,
                local_files=local_files,
                catalog=catalog,
                imported_norms=imported_norms,
            )
            items.append(
                ScannedFileItem(
                    message_id=msg_id,
                    date_local=date_local,
                    date_iso=date_iso,
                    filename=filename,
                    ext=ext,
                    file_size=file_size,
                    status=status,
                    status_detail=detail,
                    selected_by_default=selected,
                )
            )

        # Registra a varredura no SQLite para auditoria/histórico
        try:
            self.state.save_period_scan(
                start_date=start_date.isoformat(),
                end_date=end_date.isoformat(),
                items=[
                    {
                        "message_id": i.message_id,
                        "filename": i.filename,
                        "ext": i.ext,
                        "file_size": i.file_size,
                        "message_date": i.date_iso,
                        "status": i.status,
                        "status_detail": i.status_detail,
                    }
                    for i in items
                ],
            )
        except Exception as exc:
            self._emit(f"[PERÍODO] Aviso ao salvar registro da varredura no SQLite: {exc}")

        pending_count = sum(1 for i in items if i.status in ("pending", "downloaded_local"))
        imported_count = sum(1 for i in items if i.status in ("imported", "duplicate"))
        self._emit(
            f"[PERÍODO] Verificação concluída! Mensagens vistas: {scanned_messages} | "
            f"Arquivos das extensões permitidas: {len(items)} | "
            f"Pendentes/Não importados: {pending_count} | "
            f"Já importados/Calibre: {imported_count}"
        )

        return items

    async def sync_period_missing(
        self,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre_catalog: bool = True,
        cancel_event: Optional[threading.Event] = None,
    ) -> tuple[List[ScannedFileItem], DownloadSummary]:
        """Fluxo completo em 3 etapas:
        1. Coleta nomes dos arquivos do período (somente extensões configuradas).
        2. Identifica quais não foram importados (SQLite + Calibre).
        3. Baixa e importa somente os não importados.
        """
        items = await self.scan_by_date_range(
            start_date=start_date,
            end_date=end_date,
            check_calibre_catalog=check_calibre_catalog,
            cancel_event=cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            return items, DownloadSummary(cancelled=True)

        missing_ids = [
            item.message_id
            for item in items
            if item.status in ("pending", "downloaded_local")
        ]
        if not missing_ids:
            self._emit(
                "[PERÍODO 3/3] Nenhum arquivo pendente para download neste período!"
            )
            return items, DownloadSummary()

        self._emit(
            f"[PERÍODO 3/3] Iniciando download somente dos {len(missing_ids)} arquivo(s) não importado(s)..."
        )
        summary = await self.import_selected_messages(
            message_ids=missing_ids, cancel_event=cancel_event
        )
        return items, summary

    @staticmethod
    def _classify_scanned_file(
        message_id: int,
        filename: str,
        ext: str,
        file_size: int,
        allowed_exts: set[str],
        history: dict[int, ImportedRecord],
        duplicate_names: set[str],
        local_files: set[str],
        catalog: Optional[CalibreCatalog],
        imported_norms: Optional[set[str]] = None,
    ) -> tuple[str, str, bool]:
        if ext not in allowed_exts:
            return "ignored", f"Extensão '{ext or '(vazia)'}' não permitida", False

        rec = history.get(message_id)
        if rec:
            if rec.status == "imported":
                return "imported", "Importado (SQLite)", False
            if rec.status == "duplicate":
                return "duplicate", "Duplicado registrado (SQLite)", False
            if rec.status == "downloaded_only":
                return "downloaded_local", "Baixado anteriormente (sem Calibre)", True

        fname_norm = normalize_text(filename)
        fname_lower = filename.lower()

        if imported_norms and fname_norm and fname_norm in imported_norms:
            return "imported", "Já importado anteriormente (nome no SQLite)", False

        if fname_norm and fname_norm in duplicate_names:
            return "duplicate", "Registrado em calibre_duplicates.log (SQLite)", False
        if fname_lower and fname_lower in duplicate_names:
            return "duplicate", "Registrado em calibre_duplicates.log (SQLite)", False

        if catalog and filename:
            matched = catalog.find_match_by_filename(filename, file_size)
            if matched:
                return (
                    "duplicate",
                    f"Encontrado no Calibre (ID {matched.get('id')}: "
                    f"'{matched.get('title', '')}')",
                    False,
                )

        if fname_lower and fname_lower in local_files:
            return "downloaded_local", "Já existe na pasta de download", True

        return "pending", "Não importado", True

    async def import_selected_messages(
        self,
        message_ids: Sequence[int],
        cancel_event: Optional[threading.Event] = None,
    ) -> DownloadSummary:
        """Baixa e importa apenas os message_ids especificados (sem retroceder o estado)."""
        summary = DownloadSummary()
        ids = sorted({int(mid) for mid in message_ids})
        if not ids:
            self._emit("[IMPORTAÇÃO SELETIVA] Nenhum arquivo selecionado.")
            return summary

        total = len(ids)
        allowed_exts = self.config.allowed_extensions_set
        self._emit(
            f"[IMPORTAÇÃO SELETIVA] Iniciando importação de {total} arquivo(s) selecionado(s)..."
        )

        client = self._create_client()
        try:
            await client.start()
            self._emit("[IMPORTAÇÃO SELETIVA] Conectado ao Telegram!")
            entity = await client.get_entity(self.config.channel_id)
            os.makedirs(self.config.download_path, exist_ok=True)

            # Pré-busca mensagens em lotes (até 100 IDs por RPC, como o cliente oficial)
            messages_by_id: dict[int, object] = {}
            for start in range(0, len(ids), 100):
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    self._emit("[IMPORTAÇÃO SELETIVA] Cancelada pelo usuário.")
                    break
                chunk = ids[start : start + 100]
                batch = await client.get_messages(entity, ids=chunk)
                if isinstance(batch, list):
                    for msg in batch:
                        if msg is not None and hasattr(msg, "id"):
                            messages_by_id[int(msg.id)] = msg
                elif batch is not None and hasattr(batch, "id"):
                    messages_by_id[int(batch.id)] = batch

            for idx, msg_id in enumerate(ids, start=1):
                if cancel_event and cancel_event.is_set():
                    summary.cancelled = True
                    self._emit("[IMPORTAÇÃO SELETIVA] Cancelada pelo usuário.")
                    break

                summary.total_seen += 1
                self._emit_progress(idx, total, f"Processando {idx}/{total} (ID {msg_id})")
                message = messages_by_id.get(msg_id)
                if not message:
                    self._emit(f"[AVISO] Mensagem ID {msg_id} não encontrada no canal.")
                    summary.errors_count += 1
                    continue

                doc_info = self._extract_document_info(message)
                if not doc_info:
                    self._emit(f"[AVISO] Mensagem ID {msg_id} não possui documento.")
                    summary.ignored += 1
                    continue

                filename, ext, file_size = doc_info
                if ext not in allowed_exts:
                    self._emit(
                        f"[IGNORADO] ID={msg_id} | arquivo='{filename}' | extensão='{ext}'"
                    )
                    summary.ignored += 1
                    continue

                await self._download_and_process_message(
                    message=message,
                    filename=filename,
                    file_size=file_size,
                    summary=summary,
                    advance_state_strict=False,
                    cancel_event=cancel_event,
                )
                if summary.cancelled:
                    break

                if idx < total:
                    wait_s = compute_jittered_interval(
                        self.config.delay_between_downloads,
                        self.config.interval_jitter_percent,
                    )
                    await self._cancellable_sleep(wait_s, cancel_event)

            self._emit(
                f"\n[IMPORTAÇÃO SELETIVA] Finalizada! Selecionados: {total} | "
                f"Baixados: {summary.downloaded} | Importados Calibre: {summary.imported} | "
                f"Duplicados: {summary.duplicates} | Erros: {summary.errors_count}"
            )
        except asyncio.CancelledError:
            summary.cancelled = True
            self._emit("[CANCELADO] Importação seletiva interrompida imediatamente pelo usuário.")
        except errors.FloodWaitError as exc:
            self._emit(
                f"FloodWait fora do loop principal: aguarde {exc.seconds}s e reinicie."
            )
            summary.errors_count += 1
        except Exception as exc:
            self._emit(f"[IMPORTAÇÃO SELETIVA] Erro: {exc}")
            summary.errors_count += 1
        finally:
            await self._safe_disconnect(client)

        return summary
