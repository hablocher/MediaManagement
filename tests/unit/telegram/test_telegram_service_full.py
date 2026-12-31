"""Testes completos (mockados) para src.telegram_service."""

import asyncio
import datetime
import os
import threading
from types import SimpleNamespace

import pytest
from telethon import errors

from media_management.telegram.calibre_service import CalibreImportResult
from media_management.telegram.config import AppConfig
from media_management.telegram.telegram_service import TelegramService


class _FakeDoc:
    def __init__(self, filename: str, size: int = 100) -> None:
        self.attributes = [SimpleNamespace(file_name=filename)]
        self.size = size


class _FakeMsg:
    def __init__(self, msg_id: int, filename: str, dt=None, fail_seq=None, size=100):
        self.id = msg_id
        self.date = dt or datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)
        self.media = SimpleNamespace(document=_FakeDoc(filename, size=size)) if filename is not None else None
        self._filename = filename
        self._fail_seq = list(fail_seq or [])

    async def download_media(self, file: str, progress_callback=None):
        if self._fail_seq:
            exc = self._fail_seq.pop(0)
            if isinstance(exc, asyncio.CancelledError):
                with open(file, "wb") as fh:
                    fh.write(b"partial")
            raise exc
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(file, "wb") as fh:
            fh.write(b"ok")
        if progress_callback:
            progress_callback(1, 2)
            progress_callback(2, 2)
        return file


class _FakeClient:
    def __init__(self, messages=None, dialogs=None, by_id=None):
        self.messages = list(messages or [])
        self.dialogs = list(dialogs or [])
        self.by_id = dict(by_id or {})

    async def start(self):
        return None

    async def disconnect(self):
        return None

    async def get_entity(self, cid):
        return cid

    async def iter_dialogs(self):
        for d in self.dialogs:
            yield d

    async def iter_messages(self, entity, offset_id=0, offset_date=None, reverse=False, filter=None):
        if reverse:
            for m in self.messages:
                if m.id >= offset_id + 1:
                    yield m
        else:
            for m in reversed(self.messages):
                yield m

    async def get_messages(self, entity, limit=None, ids=None):
        if ids is not None:
            if isinstance(ids, list):
                return [self.by_id.get(i) for i in ids]
            return self.by_id.get(ids)
        return self.messages[:limit] if limit else self.messages


def _make_cfg(tmp_path):
    return AppConfig(
        api_id=1,
        api_hash="x",
        channel_id=-1001,
        default_start_message_id=1,
        download_path=str(tmp_path / "dl"),
        delay_between_downloads=0,
        allowed_extensions=[".epub", ".pdf"],
        database_file=str(tmp_path / "svc.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        files_per_turn=1,
        calibre_library_path=str(tmp_path / "cal"),
        base_dir=str(tmp_path),
    )


def test_list_channels_and_latest_message_id(tmp_path, monkeypatch):
    cfg = _make_cfg(tmp_path)
    svc = TelegramService(cfg, log_callback=lambda _: None)

    dialogs = [
        SimpleNamespace(
            id=-1002,
            name="Zeta",
            title="Zeta",
            is_channel=True,
            is_group=False,
            entity=SimpleNamespace(username="zeta", broadcast=True),
        ),
        SimpleNamespace(
            id=42,
            name="Private",
            title="Private",
            is_channel=False,
            is_group=False,
            entity=SimpleNamespace(username="priv", broadcast=False),
        ),
        SimpleNamespace(
            id=-1001,
            name="Alfa",
            title="Alfa",
            is_channel=True,
            is_group=False,
            entity=SimpleNamespace(username="", broadcast=True),
        ),
    ]
    client = _FakeClient(messages=[_FakeMsg(555, "a.epub")], dialogs=dialogs)
    monkeypatch.setattr(svc, "_create_client", lambda: client)

    found = asyncio.run(svc.list_subscribed_channels())
    assert [c["name"] for c in found] == ["Alfa", "Zeta"]
    assert asyncio.run(svc.get_latest_message_id(-1001)) == 555

    empty_client = _FakeClient(messages=[])
    monkeypatch.setattr(svc, "_create_client", lambda: empty_client)
    assert asyncio.run(svc.get_latest_message_id(-1001)) == 1


def test_download_incremental_scan_sync_and_import(tmp_path, monkeypatch):
    cfg = _make_cfg(tmp_path)
    prog_events = []
    svc = TelegramService(
        cfg,
        log_callback=lambda _: None,
        progress_callback=lambda c, t, l: prog_events.append((c, t, l)),
    )

    m1 = _FakeMsg(1, "livro1.epub")
    m2 = _FakeMsg(2, "sticker.webp")
    m3 = _FakeMsg(3, None)
    m4 = _FakeMsg(4, "livro2.pdf")
    client = _FakeClient(messages=[m1, m2, m3, m4], by_id={1: m1, 2: m2, 3: m3, 4: m4})
    monkeypatch.setattr(svc, "_create_client", lambda: client)
    monkeypatch.setattr(
        svc.calibre,
        "add_to_library",
        lambda path, cancel_event=None: CalibreImportResult(
            status="imported", message="ok", matched_ids=[9]
        ),
    )

    summary = asyncio.run(svc.download_incremental())
    assert summary.downloaded == 2
    assert summary.imported == 2
    assert summary.ignored == 1

    # Varredura por período + sync
    today = datetime.date(2026, 12, 10)
    monkeypatch.setattr(svc.calibre, "load_catalog", lambda: None)
    items = asyncio.run(svc.scan_by_date_range(today, today, check_calibre_catalog=True))
    assert len(items) == 2
    assert all(i.status == "imported" for i in items)

    with pytest.raises(ValueError):
        asyncio.run(svc.scan_by_date_range(datetime.date(2026, 12, 20), today))

    # Importação seletiva vazia e com IDs inválidos/válidos
    assert asyncio.run(svc.import_selected_messages([])).total_seen == 0
    sel_sum = asyncio.run(svc.import_selected_messages([1, 2, 3, 999]))
    assert sel_sum.downloaded == 1
    assert sel_sum.ignored == 2
    assert sel_sum.errors_count == 1

    # Sync sem pendentes
    sync_items, sync_sum = asyncio.run(svc.sync_period_missing(today, today))
    assert len(sync_items) == 2
    assert sync_sum.downloaded == 0


def test_download_retries_and_cancellation(tmp_path, monkeypatch):
    cfg = _make_cfg(tmp_path)
    svc = TelegramService(cfg, log_callback=lambda _: None)

    # Cancellable sleep helper
    ev = threading.Event()
    ev.set()
    asyncio.run(svc._cancellable_sleep(5, ev))
    asyncio.run(svc._cancellable_sleep(0, None))
    asyncio.run(svc._cancellable_sleep(0.01, None))

    # Progress callback with total == 0
    cb = svc._make_download_progress_cb("T")
    cb(10, 0)

    # Network retry recovery + FloodWait recovery + cancel cleanup
    m_net = _FakeMsg(10, "net.epub", fail_seq=[ConnectionError("drop")])
    m_cancel = _FakeMsg(11, "cancel.epub", fail_seq=[asyncio.CancelledError()])
    m_fail = _FakeMsg(
        12,
        "fail.epub",
        fail_seq=[
            ConnectionError("1"),
            ConnectionError("2"),
            ConnectionError("3"),
            ConnectionError("4"),
        ],
    )
    monkeypatch.setattr(
        svc.calibre,
        "add_to_library",
        lambda path, cancel_event=None: CalibreImportResult(status="duplicate", message="dup"),
    )
    monkeypatch.setattr(svc, "_cancellable_sleep", lambda *a, **kw: asyncio.sleep(0))

    summary = asyncio.run(
        svc._download_and_process_message(m_net, "net.epub", 100, _new_sum(), True)
    )
    s = _new_sum()
    asyncio.run(svc._download_and_process_message(m_fail, "fail.epub", 100, s, True))
    assert s.errors_count == 1

    s_cancel = _new_sum()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            svc._download_and_process_message(m_cancel, "cancel.epub", 100, s_cancel, True)
        )
    assert s_cancel.cancelled is True
    assert not os.path.exists(tmp_path / "dl" / "cancel.epub")


def _new_sum():
    from media_management.telegram.telegram_service import DownloadSummary

    return DownloadSummary()
