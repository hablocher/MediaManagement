"""Testes da Camada 1 do smart_organizer (conteúdo existente) e do detector de faltantes."""

from __future__ import annotations

from pathlib import Path

from media_management.database import UnifiedDatabase
from media_management.finder.missing_issues import find_missing_issues
from media_management.plugins import PluginManager
from media_management.plugins.builtin import SmartOrganizerPlugin


def test_smart_organizer_matches_existing_series_inside_generic_folder(tmp_path: Path) -> None:
    db_path = tmp_path / "u.db"
    src_dir = tmp_path / "download"
    dst_root = tmp_path / "comics"
    generic_sub = dst_root / "Minisseries" / "F"
    src_dir.mkdir()
    generic_sub.mkdir(parents=True)

    # Pasta já contém edições #02, #03 e #04 da série "Felon"
    for n in (2, 3, 4):
        (generic_sub / f"Felon #{n:02d}.cbr").write_bytes(b"cbr")

    incoming = src_dir / "Felon #01.cbr"
    incoming.write_bytes(b"cbr")

    with UnifiedDatabase(db_path) as db:
        mgr = PluginManager(db)
        mgr.register(SmartOrganizerPlugin(), enabled_by_default=True, priority=20)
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
        results = mgr.process_file(incoming)
        assert results[0].action == "moved"
        assert results[0].confidence >= 0.95
        assert Path(results[0].destination or "") == generic_sub / "Felon #01.cbr"


def test_find_missing_issues_detects_missing_first_and_middle(tmp_path: Path) -> None:
    felon = tmp_path / "Felon"
    felon.mkdir()
    for n in (2, 3, 4):
        (felon / f"Felon #{n:02d}.cbr").write_bytes(b"x")

    sandman = tmp_path / "Sandman"
    sandman.mkdir()
    for n in (1, 3, 5):
        (sandman / f"Sandman #{n:02d}.cbz").write_bytes(b"x")

    found = find_missing_issues(tmp_path, max_depth=3)
    by_name = {item.series_name: item for item in found}

    assert "Felon" in by_name
    assert by_name["Felon"].missing_numbers == [1]
    assert by_name["Felon"].suggested_query(1) == "Felon 01"

    assert "Sandman" in by_name
    assert by_name["Sandman"].missing_numbers == [2, 4]


def test_clean_search_title_strips_publisher_and_subtitle() -> None:
    from media_management.finder.missing_issues import MissingIssueSeries, clean_search_title

    cleaned = clean_search_title("[Grafipar] Especial de Quadrinhos 02 - Sertão e Pampas")
    assert cleaned == "Especial de Quadrinhos"

    series = MissingIssueSeries(
        folder="/comics/especial",
        series_name="[Grafipar] Especial de Quadrinhos 02 - Sertão e Pampas",
        found_numbers=[2],
        missing_numbers=[1, 3, 4, 5],
    )
    assert series.suggested_query() == "Especial de Quadrinhos (01 OR 03 OR 04 OR 05)"


def test_boolean_and_or_search_parser_and_matcher() -> None:
    from media_management.telegram.service.global_search import (
        matches_boolean_query,
        parse_boolean_search,
    )

    remote, req, groups = parse_boolean_search("Especial de Quadrinhos (01 OR 03 OR 04)")
    assert remote == "Especial de Quadrinhos"
    assert req == ["especial", "de", "quadrinhos"]
    assert groups == [["01", "03", "04"]]

    assert matches_boolean_query("Especial de Quadrinhos #01.cbr", req, groups) is True
    assert matches_boolean_query("Especial de Quadrinhos 03 (2024).cbz", req, groups) is True
    assert matches_boolean_query("Especial de Quadrinhos 02.cbr", req, groups) is False
    # Não deve confundir '01' com '2014'
    assert matches_boolean_query("Especial de Quadrinhos 02 (2014).cbr", req, groups) is False

    # Sem parênteses também funciona
    remote2, req2, groups2 = parse_boolean_search("Felon 01 OR 05")
    assert remote2 == "Felon"
    assert groups2 == [["01", "05"]]
    assert matches_boolean_query("Felon #05.cbr", req2, groups2) is True
    assert matches_boolean_query("Felon #02.cbr", req2, groups2) is False
