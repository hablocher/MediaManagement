"""Download atômico, incremental e agendador Round-Robin multicanal."""

from __future__ import annotations

import asyncio
import collections
import logging
import os
import threading
import time
from typing import Optional, Sequence

_log = logging.getLogger(__name__)

from telethon import errors

from media_management.calibre.service import CalibreService
from media_management.telegram import file_utils
from media_management.telegram.concurrency import (
    AdaptiveConcurrencyLimiter,
    compute_jittered_interval,
)
from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.file_utils import (
    format_bytes,
    matches_channel_filters,
    resolve_download_dir,
    sanitize_filename,
)
from media_management.telegram.state import ImportedRecord, StateRepository

from .models import DownloadSummary


class DownloaderMixin:
    def _make_download_progress_cb(self, label_prefix: str):
        """Cria callback de progresso em bytes/MB/velocidade com throttle (~0.25s) e log periódico."""
        state = {
            "last_emit": 0.0,
            "last_log": 0.0,
            "last_bucket": -1,
            "start": time.monotonic(),
        }

        def _cb(current: int, total: int) -> None:
            now = time.monotonic()
            if current < total and (now - state["last_emit"]) < 0.25:
                return
            state["last_emit"] = now
            elapsed = max(0.001, now - state["start"])
            speed = current / elapsed
            if total > 0:
                pct = (current / total) * 100.0
                eta_part = ""
                if 0 < current < total and speed > 1:
                    rem_s = int((total - current) / speed)
                    mins, secs = divmod(rem_s, 60)
                    eta_part = f" | ETA {mins:02d}:{secs:02d}"
                text = (
                    f"{label_prefix}: {pct:.0f}% "
                    f"({format_bytes(current)} / {format_bytes(total)} — {format_bytes(speed)}/s{eta_part})"
                )
                self._emit_progress(int(current), int(total), text)
                bucket = int(pct // 25)
                if (
                    current >= total
                    or bucket > state["last_bucket"]
                    or (now - state["last_log"]) >= 10.0
                ):
                    state["last_bucket"] = bucket
                    state["last_log"] = now
                    _log.info("%s", text)
                    if current < total:
                        self._emit(f"[PROGRESSO] {text}")
            else:
                text = f"{label_prefix}: {format_bytes(current)} ({format_bytes(speed)}/s)"
                self._emit_progress(0, 0, text)
                if (now - state["last_log"]) >= 10.0:
                    state["last_log"] = now
                    _log.info("%s", text)
                    self._emit(f"[PROGRESSO] {text}")

        return _cb

    async def _download_with_large_parts(
        self,
        message,
        file_path: str,
        progress_cb,
        expected_size: int = 0,
    ) -> Optional[str]:
        """Baixa usando blocos oficiais de 512 KB na mesma conexão (fallback p/ download_media)."""
        client = getattr(message, "client", None)
        doc = getattr(message, "document", None)
        if client is not None and doc is not None and hasattr(client, "download_file"):
            result = await client.download_file(
                doc,
                file=file_path,
                part_size_kb=512,
                file_size=expected_size or getattr(doc, "size", None),
                progress_callback=progress_cb,
            )
            return result if isinstance(result, str) else file_path
        return await message.download_media(file=file_path, progress_callback=progress_cb)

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
                tmp_path = await self._download_with_large_parts(
                    message,
                    file_path=part_path,
                    progress_cb=progress_cb,
                    expected_size=expected_size,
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

        ok_space, free_bytes = file_utils.has_enough_disk_space(download_dir, file_size)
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
                        "entity": entity,
                        "cfg": eff_cfg,
                        "state": ch_state,
                        "calibre": ch_calibre,
                        "allowed": eff_cfg.allowed_extensions_set,
                        "it": it,
                    }
                )

            max_read_by_channel: dict[int, tuple[object, str, int]] = {}

            async def _execute_one_download(
                ch_obj: ChannelConfig,
                entity_obj,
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
                    prev_rec = max_read_by_channel.get(ch_obj.channel_id)
                    if prev_rec is None or int(msg_obj.id) > prev_rec[2]:
                        max_read_by_channel[ch_obj.channel_id] = (
                            entity_obj,
                            ch_obj.name,
                            int(msg_obj.id),
                        )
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

                    ok_space, free_bytes = file_utils.has_enough_disk_space(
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
                            slot["entity"],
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

            # Marca canais como lidos no Telegram (1 RPC oficial por canal) se habilitado
            if (
                not summary.cancelled
                and max_read_by_channel
                and getattr(self.config, "mark_read_after_download", False)
                and hasattr(client, "send_read_acknowledge")
            ):
                for _cid, (ent_obj, ch_name, max_mid) in max_read_by_channel.items():
                    try:
                        await client.send_read_acknowledge(ent_obj, max_id=max_mid)
                        self._emit(
                            f"[{ch_name}] Marcado como lido no Telegram até o ID {max_mid}."
                        )
                    except Exception as exc:
                        self._emit(
                            f"[{ch_name}] [AVISO] Não foi possível marcar como lido no Telegram: {exc}"
                        )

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


__all__ = ["DownloaderMixin"]
