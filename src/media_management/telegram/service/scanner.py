"""Varredura por período, sincronização de faltantes e importação seletiva."""

from __future__ import annotations

import asyncio
import datetime
import os
import threading
from typing import List, Optional, Sequence

from telethon import errors
from telethon.tl.types import InputMessagesFilterDocument

from media_management.calibre.service import CalibreCatalog, normalize_text
from media_management.telegram.concurrency import compute_jittered_interval
from media_management.telegram.state import ImportedRecord

from .models import DownloadSummary, ScannedFileItem


class ScannerMixin:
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

__all__ = ["ScannerMixin"]
