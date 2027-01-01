"""Testes das melhorias de engenharia: logging rotativo, FTS5 v4 e SuggestionPoolRepository."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.logging_setup import configure_logging
from media_management.telegram.service.downloader import DownloaderMixin
from media_management.telegram.service.models import GlobalSearchResult
from media_management.telegram.suggestion_pool import SuggestionPoolRepository


def test_configure_logging_creates_file_and_is_idempotent(tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "app.log"
    p1 = configure_logging(log_path=log_file, level=logging.INFO, force=True)
    assert p1 == log_file
    pkg_logger = logging.getLogger("media_management")
    handler_count = len(pkg_logger.handlers)
    assert handler_count == 1

    # Segunda chamada sem force não duplica handlers
    configure_logging(log_path=log_file, level=logging.INFO, force=False)
    assert len(pkg_logger.handlers) == 1

    logging.getLogger("media_management.test").info("mensagem de teste")
    for h in pkg_logger.handlers:
        h.flush()
    assert "mensagem de teste" in log_file.read_text(encoding="utf-8")


def test_migration_v4_and_suggestion_pool_repository_fts(tmp_path: Path) -> None:
    with UnifiedDatabase(tmp_path / "u.db") as db:
        versions = [
            int(r[0])
            for r in db.finder._conn.execute("SELECT version FROM schema_migrations").fetchall()
        ]
        assert 4 in versions

        repo = SuggestionPoolRepository(db)
        added = repo.add_results(
            [
                GlobalSearchResult(
                    channel_id=10,
                    channel_name="Quadrinhos BR",
                    message_id=1,
                    date_local="01/05/2025",
                    date_iso="2025-05-01T10:00:00",
                    filename="Cavaleiro das Trevas #001.cbr",
                    ext=".cbr",
                    file_size=1024,
                ),
                GlobalSearchResult(
                    channel_id=10,
                    channel_name="Livros",
                    message_id=2,
                    date_local="02/05/2025",
                    date_iso="2025-05-02T10:00:00",
                    filename="Fundação.epub",
                    ext=".epub",
                    file_size=2048,
                ),
            ]
        )
        assert added == 2
        stats = repo.get_stats()
        assert stats["total"] == 2
        assert stats["comic"] == 1
        assert stats["book"] == 1

        # Busca via FTS5 (prefixo) + faixa de datas
        rows, total = repo.search(
            category="comic",
            keyword="cavaleiro",
            start_date=date(2025, 1, 1),
            end_date=date(2025, 12, 31),
        )
        assert total == 1
        assert rows[0][0].filename == "Cavaleiro das Trevas #001.cbr"

        # Remoção dispara trigger delete no FTS5
        assert repo.clear("comic") == 1
        rows_after, total_after = repo.search(keyword="cavaleiro")
        assert total_after == 0
        assert rows_after == []


def test_downloader_progress_cb_emits_throttled_log() -> None:
    emitted_logs: list[str] = []
    emitted_progress: list[tuple[int, int, str]] = []

    class _Dummy(DownloaderMixin):
        def _emit(self, msg: str) -> None:
            emitted_logs.append(msg)

        def _emit_progress(self, cur: int, total: int, text: str) -> None:
            emitted_progress.append((cur, total, text))

    cb = _Dummy()._make_download_progress_cb("[Canal] 1/1 video.mp4")
    cb(25, 100)
    cb(100, 100)
    assert len(emitted_progress) == 2
    assert any("[PROGRESSO]" in m and "25%" in m for m in emitted_logs)


def test_suggestion_pool_caption_migration_v5_and_fts_search(tmp_path: Path) -> None:
    with UnifiedDatabase(tmp_path / "u.db") as db:
        versions = [
            int(r[0])
            for r in db.finder._conn.execute("SELECT version FROM schema_migrations").fetchall()
        ]
        assert 5 in versions

        repo = SuggestionPoolRepository(db)
        repo.add_results(
            [
                GlobalSearchResult(
                    channel_id=7,
                    channel_name="Filmes",
                    message_id=42,
                    date_local="01/05/2025",
                    date_iso="2025-05-01T10:00:00",
                    filename="arquivo_generico.mkv",
                    ext=".mkv",
                    file_size=1024,
                    caption="Ficção científica dirigida por Denis Villeneuve",
                ),
            ]
        )

        # Busca FTS5 encontra texto da legenda mesmo sem estar no nome do arquivo
        rows, total = repo.search(keyword="villeneuve")
        assert total == 1
        assert rows[0][0].caption == "Ficção científica dirigida por Denis Villeneuve"

        # update_caption atualiza o cache local e o FTS5
        repo.update_caption(7, 42, "Clássico restaurado em 4K")
        rows2, total2 = repo.search(keyword="restaurado")
        assert total2 == 1
        assert rows2[0][0].caption == "Clássico restaurado em 4K"


def test_fetch_message_posts_returns_ordered_posts() -> None:
    import asyncio
    from types import SimpleNamespace
    from media_management.telegram.service.global_search import GlobalSearchMixin

    captured = {}

    class _FakeClient:
        async def start(self):
            return None

        async def get_entity(self, channel_id):
            return channel_id

        async def get_messages(self, channel_id, ids):
            captured["channel_id"] = channel_id
            captured["ids"] = ids
            return [
                SimpleNamespace(id=100, message="Texto do arquivo", text="", date=None, photo=None, views=10),
                SimpleNamespace(id=99, message="Sinopse do post anterior", text="", date=None, photo=None, views=12),
                SimpleNamespace(id=98, message="Capa / anúncio", text="", date=None, photo=None, views=15),
            ]

    class _Dummy(GlobalSearchMixin):
        def _create_client(self):
            return _FakeClient()

        def _extract_document_info(self, _msg):
            return None

        def _format_local_date(self, _dt):
            return ("", "")

        def _emit(self, _msg):
            pass

        async def _safe_disconnect(self, _client):
            pass

    posts = asyncio.run(_Dummy().fetch_message_posts(channel_id=-1001, message_id=100))
    assert captured == {"channel_id": -1001, "ids": [98, 99, 100]}
    assert [p["text"] for p in posts] == ["Capa / anúncio", "Sinopse do post anterior", "Texto do arquivo"]
    assert posts[-1]["is_target"] is True


def test_message_posts_worker_supports_64bit_channel_id() -> None:
    from PyQt6.QtWidgets import QApplication
    from media_management.telegram.config import AppConfig
    from media_management.ui.telegram_tabs.workers import MessagePostsWorker

    app = QApplication.instance() or QApplication([])
    assert app is not None
    got = []
    worker = MessagePostsWorker(AppConfig(), channel_id=-1001197062299, message_id=95430)
    worker.posts_loaded.connect(lambda cid, mid, posts: got.append((cid, mid, posts)))
    worker.posts_loaded.emit(-1001197062299, 95430, [{"message_id": 95430, "text": "ok"}])
    assert got == [(-1001197062299, 95430, [{"message_id": 95430, "text": "ok"}])]
