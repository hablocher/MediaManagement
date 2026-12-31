"""Primitivas de controle de concorrência e intervalo anti-flood para o Telegram."""

from __future__ import annotations

import asyncio
import random


def compute_jittered_interval(base_seconds: float, jitter_percent: int) -> float:
    """Aplica variação aleatória (±jitter_percent%) ao intervalo global anti-flood."""
    if base_seconds <= 0:
        return 0.0
    j = max(0, min(90, int(jitter_percent))) / 100.0
    if j == 0:
        return float(base_seconds)
    factor = random.uniform(1.0 - j, 1.0 + j)
    return max(0.0, float(base_seconds) * factor)


class AdaptiveConcurrencyLimiter:
    """Controlador de concorrência adaptativo.

    Permite iniciar com N downloads simultâneos (ex.: 2). Se o Telegram
    retornar FloodWaitError, reduz automaticamente o limite para 1 pelo
    restante da sessão.
    """

    def __init__(self, initial_limit: int = 2) -> None:
        self.initial_limit = max(1, int(initial_limit))
        self.current_limit = self.initial_limit
        self.active = 0
        self.throttled = False
        self._cond = asyncio.Condition()

    async def acquire(self) -> None:
        async with self._cond:
            while self.active >= self.current_limit:
                await self._cond.wait()
            self.active += 1

    async def release(self) -> None:
        async with self._cond:
            self.active = max(0, self.active - 1)
            self._cond.notify_all()

    async def on_flood_wait(self) -> tuple[bool, int]:
        """Reduz o limite para 1 caso esteja acima de 1. Retorna (reduziu, limite_anterior)."""
        async with self._cond:
            prev = self.current_limit
            self.throttled = True
            if self.current_limit > 1:
                self.current_limit = 1
                self._cond.notify_all()
                return True, prev
            return False, prev
