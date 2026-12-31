"""Testa cancelamento imediato (estilo Ctrl-C) no worker QThread/asyncio."""

import asyncio
import time

from PyQt6.QtCore import QCoreApplication

from media_management.telegram.config import AppConfig
from media_management.ui.telegram_tabs.workers import _BaseTelegramWorker


class _SlowWorker(_BaseTelegramWorker):
    def __init__(self, config: AppConfig) -> None:
        super().__init__(config)
        self.cancelled = False

    def run(self) -> None:
        try:
            self._run_coro(asyncio.sleep(60))
        except asyncio.CancelledError:
            self.cancelled = True


def test_worker_instant_cancellation():
    app = QCoreApplication.instance() or QCoreApplication([])
    assert app is not None

    worker = _SlowWorker(AppConfig())
    worker.start()
    time.sleep(0.15)

    t0 = time.monotonic()
    worker.request_cancel()
    finished = worker.wait(2000)
    elapsed = time.monotonic() - t0

    assert finished is True
    assert worker.cancelled is True
    assert elapsed < 1.0
