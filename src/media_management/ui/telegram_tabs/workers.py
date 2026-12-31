"""QThread workers para executar tarefas assíncronas do Telethon sem travar a UI."""

from __future__ import annotations

import asyncio
import datetime
import threading
from typing import Sequence

from PyQt6.QtCore import QThread, pyqtSignal

from media_management.telegram.config import AppConfig
from media_management.telegram.telegram_service import DownloadSummary, ScannedFileItem, TelegramService


class _BaseTelegramWorker(QThread):
    """Base para workers que rodam corrotinas do TelegramService em event loop dedicado."""

    log_emitted = pyqtSignal(str)
    progress_updated = pyqtSignal(int, int, str)
    error_occurred = pyqtSignal(str)

    def __init__(self, config: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self._state_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._main_task: asyncio.Task | None = None

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.pause_event.set()
            self.log_emitted.emit("[INFO] Pausando após o arquivo atual...")
        else:
            self.pause_event.clear()
            self.log_emitted.emit("[INFO] Retomando execução...")

    def request_cancel(self) -> None:
        """Cancela a tarefa imediatamente (comportamento equivalente a Ctrl-C)."""
        first_call = not self.cancel_event.is_set()
        self.cancel_event.set()
        if first_call:
            self.log_emitted.emit("[INFO] Interrompendo imediatamente (Ctrl-C)...")
        with self._state_lock:
            loop = self._loop
            task = self._main_task
        if loop is not None and not loop.is_closed() and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass

    def _run_coro(self, coro):
        """Executa a corrotina em um event loop próprio com suporte a task.cancel()."""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        task = loop.create_task(coro)
        with self._state_lock:
            self._loop = loop
            self._main_task = task
        try:
            if self.cancel_event.is_set():
                task.cancel()
            return loop.run_until_complete(task)
        finally:
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for p in pending:
                    p.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            with self._state_lock:
                self._main_task = None
                self._loop = None
            loop.close()

    def _build_service(self) -> TelegramService:
        return TelegramService(
            config=self.config,
            log_callback=self.log_emitted.emit,
            progress_callback=self.progress_updated.emit,
        )


class IncrementalDownloadWorker(_BaseTelegramWorker):
    """Executa download incremental a partir do próximo ID salvo."""

    finished_summary = pyqtSignal(object)  # DownloadSummary

    def run(self) -> None:
        service = self._build_service()
        try:
            summary: DownloadSummary = self._run_coro(
                service.download_incremental(cancel_event=self.cancel_event)
            )
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class ScanDateRangeWorker(_BaseTelegramWorker):
    """Varre mensagens do canal entre data inicial e final."""

    finished_items = pyqtSignal(list)  # List[ScannedFileItem]

    def __init__(
        self,
        config: AppConfig,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre_catalog: bool = True,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.start_date = start_date
        self.end_date = end_date
        self.check_calibre_catalog = check_calibre_catalog

    def run(self) -> None:
        service = self._build_service()
        try:
            items: list[ScannedFileItem] = self._run_coro(
                service.scan_by_date_range(
                    start_date=self.start_date,
                    end_date=self.end_date,
                    check_calibre_catalog=self.check_calibre_catalog,
                    cancel_event=self.cancel_event,
                )
            )
            self.finished_items.emit(items)
        except asyncio.CancelledError:
            self.finished_items.emit([])
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class ImportSelectedWorker(_BaseTelegramWorker):
    """Baixa e importa apenas as mensagens selecionadas pelo usuário."""

    finished_summary = pyqtSignal(object)  # DownloadSummary

    def __init__(
        self,
        config: AppConfig,
        message_ids: Sequence[int],
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.message_ids = list(message_ids)

    def run(self) -> None:
        service = self._build_service()
        try:
            summary: DownloadSummary = self._run_coro(
                service.import_selected_messages(
                    message_ids=self.message_ids,
                    cancel_event=self.cancel_event,
                )
            )
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class SyncPeriodWorker(_BaseTelegramWorker):
    """Executa o fluxo completo do período: coleta nomes → identifica pendentes → baixa só eles."""

    items_ready = pyqtSignal(list)  # List[ScannedFileItem]
    finished_summary = pyqtSignal(object)  # DownloadSummary

    def __init__(
        self,
        config: AppConfig,
        start_date: datetime.date,
        end_date: datetime.date,
        check_calibre_catalog: bool = True,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.start_date = start_date
        self.end_date = end_date
        self.check_calibre_catalog = check_calibre_catalog

    def run(self) -> None:
        service = self._build_service()
        try:
            items, summary = self._run_coro(
                service.sync_period_missing(
                    start_date=self.start_date,
                    end_date=self.end_date,
                    check_calibre_catalog=self.check_calibre_catalog,
                    cancel_event=self.cancel_event,
                )
            )
            self.items_ready.emit(items)
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class ListChannelsWorker(_BaseTelegramWorker):
    """Lista os canais e grupos assinados pela conta do Telegram."""

    channels_loaded = pyqtSignal(list)  # List[dict]

    def run(self) -> None:
        service = self._build_service()
        try:
            channels = self._run_coro(
                service.list_subscribed_channels(cancel_event=self.cancel_event)
            )
            self.channels_loaded.emit(channels)
        except asyncio.CancelledError:
            self.channels_loaded.emit([])
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class GetLatestMessageIdWorker(_BaseTelegramWorker):
    """Obtém o ID da última mensagem de um canal recém-selecionado."""

    latest_id_loaded = pyqtSignal(int, dict)  # (latest_message_id, channel_info)

    def __init__(
        self,
        config: AppConfig,
        channel_info: dict,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.channel_info = dict(channel_info)

    def run(self) -> None:
        service = self._build_service()
        try:
            latest_id = self._run_coro(
                service.get_latest_message_id(
                    channel_id=int(self.channel_info["channel_id"]),
                    cancel_event=self.cancel_event,
                )
            )
            self.latest_id_loaded.emit(int(latest_id), self.channel_info)
        except asyncio.CancelledError:
            self.latest_id_loaded.emit(1, self.channel_info)
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class MultiChannelIncrementalWorker(_BaseTelegramWorker):
    """Executa download incremental em Round-Robin (1 conexão, concorrência adaptativa)."""

    finished_summary = pyqtSignal(object)  # DownloadSummary agregado
    channel_status_updated = pyqtSignal(int, str, str, int, int, int, int)

    def __init__(self, base_config: AppConfig, channels: Sequence, parent=None) -> None:
        super().__init__(base_config, parent)
        self.channels = list(channels)

    def run(self) -> None:
        service = TelegramService(
            config=self.config,
            log_callback=self.log_emitted.emit,
            progress_callback=self.progress_updated.emit,
            channel_status_callback=self.channel_status_updated.emit,
        )
        try:
            summary: DownloadSummary = self._run_coro(
                service.download_channels_round_robin(
                    channels=self.channels,
                    cancel_event=self.cancel_event,
                    pause_event=self.pause_event,
                )
            )
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class GlobalSearchWorker(_BaseTelegramWorker):
    """Busca arquivos por palavras em todos os canais assinados."""

    finished_results = pyqtSignal(list)  # List[GlobalSearchResult]

    def __init__(
        self,
        config: AppConfig,
        query: str,
        limit_per_channel: int = 30,
        parent=None,
        start_date=None,
        end_date=None,
    ) -> None:
        super().__init__(config, parent)
        self.query = query
        self.limit_per_channel = int(limit_per_channel)
        self.start_date = start_date
        self.end_date = end_date

    def run(self) -> None:
        service = self._build_service()
        try:
            results = self._run_coro(
                service.search_files_across_channels(
                    query=self.query,
                    limit_per_channel=self.limit_per_channel,
                    cancel_event=self.cancel_event,
                    start_date=self.start_date,
                    end_date=self.end_date,
                )
            )
            self.finished_results.emit(results)
        except asyncio.CancelledError:
            self.finished_results.emit([])
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class DownloadSearchResultsWorker(_BaseTelegramWorker):
    """Baixa os arquivos escolhidos na busca global para uma pasta específica."""

    finished_summary = pyqtSignal(object)  # DownloadSummary

    def __init__(
        self,
        config: AppConfig,
        results: Sequence,
        dest_dir: str,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.results = list(results)
        self.dest_dir = dest_dir

    def run(self) -> None:
        service = self._build_service()
        try:
            summary: DownloadSummary = self._run_coro(
                service.download_search_results(
                    results=self.results,
                    dest_dir=self.dest_dir,
                    cancel_event=self.cancel_event,
                )
            )
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class DownloadByLinkWorker(_BaseTelegramWorker):
    """Baixa um arquivo específico a partir de um link t.me/..."""

    finished_summary = pyqtSignal(object)  # DownloadSummary

    def __init__(
        self,
        config: AppConfig,
        url: str,
        dest_dir: str,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.url = url
        self.dest_dir = dest_dir

    def run(self) -> None:
        service = self._build_service()
        try:
            summary: DownloadSummary = self._run_coro(
                service.download_by_link(
                    url=self.url,
                    dest_dir=self.dest_dir,
                    cancel_event=self.cancel_event,
                )
            )
            self.finished_summary.emit(summary)
        except asyncio.CancelledError:
            self.finished_summary.emit(DownloadSummary(cancelled=True))
        except Exception as exc:
            self.error_occurred.emit(str(exc))


class MessageContextWorker(_BaseTelegramWorker):
    """Obtém o texto do post (ou do anterior se vazio) em 1 única chamada RPC."""

    context_loaded = pyqtSignal(object, int, str)  # (channel_id 64-bit, message_id, text)

    def __init__(
        self,
        config: AppConfig,
        channel_id: int,
        message_id: int,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.channel_id = int(channel_id)
        self.message_id = int(message_id)

    def run(self) -> None:
        service = self._build_service()
        try:
            text = self._run_coro(
                service.fetch_message_context(
                    channel_id=self.channel_id,
                    message_id=self.message_id,
                )
            )
            self.context_loaded.emit(self.channel_id, self.message_id, str(text or ""))
        except asyncio.CancelledError:
            self.context_loaded.emit(self.channel_id, self.message_id, "")
        except Exception as exc:
            self.error_occurred.emit(f"{type(exc).__name__}: {exc}")


class MessagePostsWorker(_BaseTelegramWorker):
    """Obtém o post do arquivo e até 2 anteriores com capa em memória."""

    posts_loaded = pyqtSignal(object, int, list)  # (channel_id 64-bit, message_id, List[dict])

    def __init__(
        self,
        config: AppConfig,
        channel_id: int,
        message_id: int,
        previous_count: int = 2,
        parent=None,
    ) -> None:
        super().__init__(config, parent)
        self.channel_id = int(channel_id)
        self.message_id = int(message_id)
        self.previous_count = int(previous_count)

    def run(self) -> None:
        service = self._build_service()
        try:
            posts = self._run_coro(
                service.fetch_message_posts(
                    channel_id=self.channel_id,
                    message_id=self.message_id,
                    previous_count=self.previous_count,
                )
            )
            self.posts_loaded.emit(self.channel_id, self.message_id, list(posts or []))
        except asyncio.CancelledError:
            self.posts_loaded.emit(self.channel_id, self.message_id, [])
        except Exception as exc:
            self.error_occurred.emit(f"{type(exc).__name__}: {exc}")
