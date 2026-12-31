"""Testes para AdaptiveConcurrencyLimiter e fallback automático de 2 para 1 em FloodWait."""

import asyncio
import datetime
import os
from types import SimpleNamespace

from telethon import errors

from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.state import StateRepository
from media_management.telegram.telegram_service import AdaptiveConcurrencyLimiter, TelegramService


def test_adaptive_limiter_reduces_to_one_on_flood_wait():
    async def _run():
        limiter = AdaptiveConcurrencyLimiter(initial_limit=2)
        await limiter.acquire()
        await limiter.acquire()
        assert limiter.active == 2
        assert limiter.current_limit == 2

        reduced, prev = await limiter.on_flood_wait()
        assert reduced is True
        assert prev == 2
        assert limiter.current_limit == 1
        assert limiter.throttled is True

        # Segunda chamada não reduz novamente
        reduced2, prev2 = await limiter.on_flood_wait()
        assert reduced2 is False
        assert prev2 == 1

        await limiter.release()
        await limiter.release()
        assert limiter.active == 0

    asyncio.run(_run())


def test_round_robin_runs_concurrently_and_drops_to_one_on_flood_wait(
    tmp_path, monkeypatch
):
    logs: list[str] = []
    in_flight = 0
    peak_in_flight = 0
    flood_triggered = False

    class _ConcurrentMsg:
        def __init__(self, msg_id: int, filename: str, raise_flood: bool = False):
            self.id = msg_id
            self.date = datetime.datetime(2026, 12, 20, tzinfo=datetime.timezone.utc)
            self.media = SimpleNamespace(
                document=SimpleNamespace(
                    attributes=[SimpleNamespace(file_name=filename)], size=50
                )
            )
            self._raise_flood = raise_flood

        async def download_media(self, file: str, progress_callback=None):
            nonlocal in_flight, peak_in_flight, flood_triggered
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            try:
                await asyncio.sleep(0.05)
                if self._raise_flood and not flood_triggered:
                    flood_triggered = True
                    raise errors.FloodWaitError(request=None, capture=0)
                os.makedirs(os.path.dirname(file), exist_ok=True)
                with open(file, "wb") as fh:
                    fh.write(b"x" * 50)
                return file
            finally:
                in_flight -= 1

    class _FakeClient:
        def __init__(self, by_ch):
            self._by_ch = by_ch

        async def start(self):
            pass

        async def disconnect(self):
            pass

        async def get_entity(self, cid):
            return cid

        async def iter_messages(self, entity, offset_id=0, reverse=True):
            for m in self._by_ch.get(entity, []):
                yield m

    ch1 = ChannelConfig(
        channel_id=-1001,
        name="Canal1",
        download_path=str(tmp_path / "c1"),
        allowed_extensions=[".epub"],
        import_to_calibre=False,
    )
    ch2 = ChannelConfig(
        channel_id=-1002,
        name="Canal2",
        download_path=str(tmp_path / "c2"),
        allowed_extensions=[".epub"],
        import_to_calibre=False,
    )
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "ac.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        files_per_turn=1,
        max_concurrent_downloads=2,
        base_dir=str(tmp_path),
    )
    repo = StateRepository(
        state_file_path=str(tmp_path / "s.json"),
        ignored_log_path=str(tmp_path / "i.jsonl"),
        imported_history_path=str(tmp_path / "h.jsonl"),
        calibre_log_path=str(tmp_path / "d.log"),
        database_path=cfg.database_file_path,
    )
    repo.save_channel(ch1)
    repo.save_channel(ch2)

    client = _FakeClient(
        {
            -1001: [_ConcurrentMsg(1, "a.epub"), _ConcurrentMsg(2, "c.epub")],
            -1002: [
                _ConcurrentMsg(10, "b.epub", raise_flood=True),
                _ConcurrentMsg(11, "d.epub"),
            ],
        }
    )

    svc = TelegramService(cfg, log_callback=logs.append)
    monkeypatch.setattr(svc, "_create_client", lambda: client)
    monkeypatch.setattr(svc, "_cancellable_sleep", lambda *a, **kw: asyncio.sleep(0))

    summary = asyncio.run(svc.download_channels_round_robin([ch1, ch2]))
    assert summary.downloaded == 4
    assert peak_in_flight == 2
    assert flood_triggered is True
    assert any("[AUTO-LIMIT]" in line for line in logs)
