"""Testes assíncronos (mockados) para o agendador Round-Robin multicanal."""

import asyncio
import datetime
import os
from types import SimpleNamespace

from media_management.telegram.calibre_service import CalibreImportResult
from media_management.telegram.config import AppConfig, ChannelConfig
from media_management.telegram.state import StateRepository
from media_management.telegram.telegram_service import TelegramService


class _FakeDocument:
    def __init__(self, filename: str, size: int = 4) -> None:
        self.attributes = [SimpleNamespace(file_name=filename)]
        self.size = size


class _FakeMessage:
    def __init__(self, msg_id: int, filename: str, order_log: list[str]) -> None:
        self.id = msg_id
        self.date = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)
        self.media = SimpleNamespace(document=_FakeDocument(filename))
        self._filename = filename
        self._order_log = order_log

    async def download_media(self, file: str, progress_callback=None):
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(file, "wb") as fh:
            fh.write(b"fake")
        if progress_callback:
            progress_callback(4, 4)
        self._order_log.append(f"{self.id}:{self._filename}")
        return file


class _FakeClient:
    def __init__(self, messages_by_channel: dict[int, list[_FakeMessage]]) -> None:
        self._messages_by_channel = messages_by_channel
        self.connected = False

    async def start(self) -> None:
        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False

    async def get_entity(self, channel_id: int):
        return int(channel_id)

    async def iter_messages(self, entity: int, offset_id: int = 0, reverse: bool = True):
        for msg in self._messages_by_channel.get(entity, []):
            if msg.id >= offset_id + 1:
                yield msg


def test_round_robin_alternation_and_calibre_mode(tmp_path, monkeypatch):
    order_log: list[str] = []
    calibre_added: list[str] = []

    ch_books = ChannelConfig(
        channel_id=-1001,
        name="Livros",
        download_path=str(tmp_path / "livros"),
        allowed_extensions=[".epub"],
        import_to_calibre=True,
        calibre_library_path=str(tmp_path / "calibre_lib"),
        next_message_id=1,
    )
    ch_videos = ChannelConfig(
        channel_id=-1002,
        name="Videos",
        download_path=str(tmp_path / "videos"),
        allowed_extensions=[".mp4"],
        import_to_calibre=False,
        calibre_library_path="",
        next_message_id=1,
    )

    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "rr.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        files_per_turn=1,
        max_downloads_per_session=0,
        base_dir=str(tmp_path),
    )

    # Salva os canais no SQLite
    repo = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(tmp_path / "dups.log"),
        database_path=cfg.database_file_path,
    )
    repo.save_channel(ch_books)
    repo.save_channel(ch_videos)

    fake_client = _FakeClient(
        {
            -1001: [
                _FakeMessage(1, "livro1.epub", order_log),
                _FakeMessage(2, "livro2.epub", order_log),
            ],
            -1002: [
                _FakeMessage(10, "video1.mp4", order_log),
                _FakeMessage(11, "video2.mp4", order_log),
            ],
        }
    )

    def fake_add_to_library(self, file_path: str, cancel_event=None):
        calibre_added.append(os.path.basename(file_path))
        return CalibreImportResult(status="imported", message="ok")

    service = TelegramService(config=cfg, log_callback=lambda _: None)
    monkeypatch.setattr(service, "_create_client", lambda: fake_client)
    monkeypatch.setattr(
        "media_management.telegram.calibre_service.CalibreService.add_to_library", fake_add_to_library
    )

    summary = asyncio.run(
        service.download_channels_round_robin(channels=[ch_books, ch_videos])
    )

    # Deve alternar 1 por vez entre Livros e Videos
    assert order_log == [
        "1:livro1.epub",
        "10:video1.mp4",
        "2:livro2.epub",
        "11:video2.mp4",
    ]
    assert summary.downloaded == 4
    assert summary.imported == 2
    assert calibre_added == ["livro1.epub", "livro2.epub"]
    assert repo.get_channel(-1001).next_message_id == 3
    assert repo.get_channel(-1002).next_message_id == 12


def test_round_robin_respects_max_downloads_per_session(tmp_path, monkeypatch):
    order_log: list[str] = []
    ch = ChannelConfig(
        channel_id=-1003,
        name="Filmes",
        download_path=str(tmp_path / "filmes"),
        allowed_extensions=[".mkv"],
        import_to_calibre=False,
        next_message_id=1,
    )
    cfg = AppConfig(
        api_id=1,
        api_hash="x",
        database_file=str(tmp_path / "cap.db"),
        global_download_interval=0,
        interval_jitter_percent=0,
        files_per_turn=5,
        max_downloads_per_session=2,
        base_dir=str(tmp_path),
    )
    repo = StateRepository(
        state_file_path=str(tmp_path / "state.json"),
        ignored_log_path=str(tmp_path / "ignored.jsonl"),
        imported_history_path=str(tmp_path / "imported.jsonl"),
        calibre_log_path=str(tmp_path / "dups.log"),
        database_path=cfg.database_file_path,
    )
    repo.save_channel(ch)

    fake_client = _FakeClient(
        {
            -1003: [
                _FakeMessage(1, "f1.mkv", order_log),
                _FakeMessage(2, "f2.mkv", order_log),
                _FakeMessage(3, "f3.mkv", order_log),
            ]
        }
    )
    service = TelegramService(config=cfg, log_callback=lambda _: None)
    monkeypatch.setattr(service, "_create_client", lambda: fake_client)

    summary = asyncio.run(service.download_channels_round_robin(channels=[ch]))
    assert summary.downloaded == 2
    assert order_log == ["1:f1.mkv", "2:f2.mkv"]
