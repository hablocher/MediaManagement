"""Testes do verificador de integridade, rastreador de episódios, duplicatas e Dashboard."""

from __future__ import annotations

import zipfile
from pathlib import Path

from PyQt6.QtWidgets import QApplication

from media_management.database import UnifiedDatabase
from media_management.finder.collection_health import (
    find_cross_library_duplicates,
    get_collection_summary,
)
from media_management.finder.watch_tracker import WatchTracker
from media_management.plugins import PluginManager
from media_management.plugins.builtin import IntegrityCheckerPlugin
from media_management.plugins.builtin.integrity_checker import validate_file_integrity
from media_management.ui.dashboard_tab import DashboardTab


def test_validate_file_integrity_and_plugin(tmp_path: Path) -> None:
    empty = tmp_path / "vazio.pdf"
    empty.write_bytes(b"")
    ok, _ = validate_file_integrity(empty)
    assert ok is False

    bad_pdf = tmp_path / "ruim.pdf"
    bad_pdf.write_bytes(b"NOT_A_PDF")
    ok, _ = validate_file_integrity(bad_pdf)
    assert ok is False

    good_pdf = tmp_path / "bom.pdf"
    good_pdf.write_bytes(b"%PDF-1.7\ncontent")
    ok, _ = validate_file_integrity(good_pdf)
    assert ok is True

    good_cbz = tmp_path / "hq.cbz"
    with zipfile.ZipFile(good_cbz, "w") as zf:
        zf.writestr("001.jpg", b"img")
    ok, _ = validate_file_integrity(good_cbz)
    assert ok is True

    with UnifiedDatabase(tmp_path / "u.db") as db:
        mgr = PluginManager(db)
        mgr.register(IntegrityCheckerPlugin(), enabled_by_default=True, priority=5)
        res_bad = mgr.process_file(bad_pdf)
        assert res_bad[0].action == "needs_review"
        res_ok = mgr.process_file(good_pdf)
        assert res_ok[0].action == "skipped"


def test_watch_tracker_and_migration_v7(tmp_path: Path) -> None:
    with UnifiedDatabase(tmp_path / "u.db") as db:
        versions = [
            int(r[0])
            for r in db.finder._conn.execute("SELECT version FROM schema_migrations").fetchall()
        ]
        assert 7 in versions

        wt = WatchTracker(db)
        wt.mark_watched("Serie X", 1, 2, "a.mkv")
        wt.mark_watched("Serie X", 1, 3, "b.mkv")
        assert wt.get_next_episode("Serie X") == (1, 4)

        prog = wt.list_progress()
        assert len(prog) == 1
        assert prog[0]["watched_count"] == 2
        assert prog[0]["last_episode"] == 3


def test_collection_health_and_dashboard_tab(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None

    with UnifiedDatabase(tmp_path / "u.db") as db:
        with db.finder.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO media_items (path, name, media_type, ext, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("dir1/HQ.cbr", "HQ.cbr", "comic", ".cbr", "finder", "2026-01-01", "2026-01-01"),
                    ("dir2/HQ.cbr", "HQ.cbr", "comic", ".cbr", "telegram", "2026-01-01", "2026-01-01"),
                ],
            )
        dups = find_cross_library_duplicates(db)
        assert len(dups) == 1
        assert dups[0]["count"] == 2

        summary = get_collection_summary(db)
        assert summary["media_items"] == 2

        tab = DashboardTab(db)
        assert tab.dup_table.rowCount() == 1
        tab.close()
