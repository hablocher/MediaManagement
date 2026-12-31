"""Testes para segurança de nomes Windows, espaço em disco e formatação de bytes."""

from media_management.telegram.telegram_service import (
    format_bytes,
    has_enough_disk_space,
    sanitize_filename,
)


def test_sanitize_windows_reserved_names():
    assert sanitize_filename("CON.mp4") == "_CON.mp4"
    assert sanitize_filename("nul") == "_nul"
    assert sanitize_filename("aux.srt") == "_aux.srt"
    assert sanitize_filename("COM1.mkv") == "_COM1.mkv"
    assert sanitize_filename("LPT9.epub") == "_LPT9.epub"
    assert sanitize_filename("filme_normal.mkv") == "filme_normal.mkv"


def test_format_bytes():
    assert format_bytes(512) == "512 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_bytes(5 * 1024 * 1024) == "5.0 MB"
    assert format_bytes(2.5 * 1024 * 1024 * 1024) == "2.5 GB"


def test_has_enough_disk_space(tmp_path):
    ok, free = has_enough_disk_space(str(tmp_path), 1024, safety_margin_bytes=0)
    assert ok is True
    assert free > 0

    ok_huge, _ = has_enough_disk_space(str(tmp_path), 10**18)
    assert ok_huge is False
