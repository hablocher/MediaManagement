"""Testes unitários do plugin ComicRenamerPlugin e do encadeamento pós-download."""

from __future__ import annotations

from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.plugins import PluginManager
from media_management.plugins.builtin import ComicRenamerPlugin, SmartOrganizerPlugin
from media_management.plugins.builtin.comic_renamer import build_standardized_filename


def test_build_standardized_filename_strips_scan_tags_and_pads_issue() -> None:
    path = Path("Flash - Absoluto 1 (DarkseidClub) (2025).cbr")
    assert build_standardized_filename(path) == "Flash - Absoluto #001 (2025).cbr"


def test_build_standardized_filename_preserves_read_prefix() -> None:
    path = Path("L_Novos Vingadores 1 (2013).cbr")
    assert build_standardized_filename(path) == "L_Novos Vingadores #001 (2013).cbr"


def test_build_standardized_filename_supports_decimal_issue() -> None:
    path = Path("Mulher-Maravilha Absoluta 16.5 (2026).cbr")
    assert build_standardized_filename(path) == "Mulher-Maravilha Absoluta #016.5 (2026).cbr"


def test_build_standardized_filename_expands_configured_abbreviations() -> None:
    path = Path("AbsltFlsh 2 (2025).cbz")
    result = build_standardized_filename(path, abbreviations={"AbsltFlsh": "Flash - Absoluto"})
    assert result == "Flash - Absoluto #002 (2025).cbz"


def test_build_standardized_filename_strips_brackets_and_duplicate_marker() -> None:
    path = Path("[Grafipar] Especial de Quadrinhos 3 (2) (ZonaFantasma) (1980).cbr")
    assert build_standardized_filename(path) == "Especial de Quadrinhos #003 (1980).cbr"


def test_build_standardized_filename_returns_none_without_issue_number() -> None:
    path = Path("Sandman Preludio.cbr")
    assert build_standardized_filename(path) is None


def test_build_standardized_filename_avoids_roman_x_and_year_as_issue() -> None:
    assert (
        build_standardized_filename(Path("X-Men - Outback 005 (10-2026) [Só Quadrinhos].cbr"))
        == "X-Men - Outback #005 (2026).cbr"
    )
    assert build_standardized_filename(Path("Red Sonja 1973 (one-shot).cbr")) is None


def test_comic_renamer_dry_run_does_not_rename_on_disk(tmp_path: Path) -> None:
    src = tmp_path / "Flash - Absoluto 1 (DarkseidClub) (2025).cbr"
    src.write_bytes(b"cbr")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        mgr = PluginManager(db)
        mgr.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)
        results = mgr.process_file(src)

        assert len(results) == 1
        assert results[0].action == "simulated"
        assert results[0].handled is True
        assert src.exists()
        assert not (tmp_path / "Flash - Absoluto #001 (2025).cbr").exists()


def test_comic_renamer_auto_rename_and_collision_needs_review(tmp_path: Path) -> None:
    src = tmp_path / "Flash - Absoluto 1 (DarkseidClub) (2025).cbr"
    src.write_bytes(b"cbr")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        mgr = PluginManager(db)
        mgr.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)
        mgr.save_plugin_settings(
            "comic_renamer",
            enabled=True,
            priority=30,
            config={"mode": "auto_rename", "abbreviations": {}},
        )
        results = mgr.process_file(src)

        dst = tmp_path / "Flash - Absoluto #001 (2025).cbr"
        assert len(results) == 1
        assert results[0].action == "moved"
        assert not src.exists()
        assert dst.exists()

        # Colisão: cria novamente o arquivo original; não deve sobrescrever o existente
        dup = tmp_path / "Flash - Absoluto 1 (OutroScan) (2025).cbr"
        dup.write_bytes(b"dup")
        res_dup = mgr.process_file(dup)
        assert res_dup[0].action == "needs_review"
        assert res_dup[0].handled is False
        assert dup.exists()
        assert dst.read_bytes() == b"cbr"


def test_comic_renamer_skips_already_standardized_file(tmp_path: Path) -> None:
    src = tmp_path / "Flash - Absoluto #001 (2025).cbr"
    src.write_bytes(b"cbr")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        mgr = PluginManager(db)
        mgr.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)
        results = mgr.process_file(src)
        assert len(results) == 1
        assert results[0].action == "skipped"


def test_smart_organizer_chains_into_comic_renamer(tmp_path: Path) -> None:
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    series_dir = dst_root / "Minisseries" / "F"
    src_dir.mkdir()
    series_dir.mkdir(parents=True)

    for n in (2, 3, 4):
        (series_dir / f"Felon #{n:03d} (2024).cbr").write_bytes(b"existing")

    incoming = src_dir / "Felon 1 (DarkseidClub) (2024).cbr"
    incoming.write_bytes(b"new")

    with UnifiedDatabase(tmp_path / "u.db") as db:
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
        mgr.register(ComicRenamerPlugin(), enabled_by_default=True, priority=30)
        mgr.save_plugin_settings(
            "smart_organizer",
            enabled=True,
            priority=20,
            config={
                "mode": "auto_move",
                "confidence_threshold": 0.75,
                "max_depth": 3,
                "comic_target_root": str(dst_root),
                "movie_target_root": "",
                "use_ai": False,
            },
        )
        mgr.save_plugin_settings(
            "comic_renamer",
            enabled=True,
            priority=30,
            config={"mode": "auto_rename", "abbreviations": {}},
        )

        results = mgr.process_file(incoming)
        assert len(results) == 2
        assert results[0].action == "moved"
        assert results[1].action == "moved"
        expected = series_dir / "Felon #001 (2024).cbr"
        assert Path(results[1].destination or "") == expected
        assert expected.exists()
        assert not incoming.exists()
        assert not (series_dir / "Felon 1 (DarkseidClub) (2024).cbr").exists()
