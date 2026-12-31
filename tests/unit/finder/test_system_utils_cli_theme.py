"""Testes unitários para system_utils (legados Tkinter removidos na migração PyQt6)."""

import sys
from unittest.mock import MagicMock, patch

import pytest

from media_management.finder import system_utils, system_utils_linux, system_utils_windows


class TestSystemUtils:
    def test_format_app_info_for_log(self):
        text = system_utils.format_app_info_for_log(
            {
                "display_name": "VLC",
                "name": "vlc.exe",
                "path": "C:/vlc.exe",
                "mime_type": "video/mp4",
                "extension": ".mp4",
            }
        )
        assert "VLC" in text
        assert "vlc.exe" in text
        assert "video/mp4" in text
        assert system_utils.format_app_info_for_log({}) == "  Informações não disponíveis"


class TestSystemUtilsWindows:
    def test_no_extension_returns_default(self):
        info = system_utils_windows.get_default_app_info("README")
        assert info["name"] == "Desconhecido"
        assert info["extension"] == ""

    def test_registry_first_avoids_subprocess(self):
        reg_info = {
            "name": "vlc.exe",
            "path": "C:/vlc.exe",
            "display_name": "vlc",
            "extension": ".mp4",
        }
        with patch.object(
            system_utils_windows, "get_app_from_registry", return_value=reg_info
        ), patch.object(
            system_utils_windows, "get_app_display_name_from_registry", return_value="VLC Media Player"
        ), patch.object(
            system_utils_windows.subprocess, "run"
        ) as mock_run:
            info = system_utils_windows.get_default_app_info("movie.mp4")

        assert info["display_name"] == "VLC Media Player"
        mock_run.assert_not_called()

    def test_malicious_extension_blocked_from_subprocess(self):
        with patch.object(
            system_utils_windows, "get_app_from_registry", return_value=None
        ), patch.object(system_utils_windows.subprocess, "run") as mock_run:
            info = system_utils_windows.get_default_app_info("evil.a&calc")

        mock_run.assert_not_called()
        assert info["extension"] == ".a&calc"

    def test_fallback_uses_shell_false(self):
        assoc_res = MagicMock(returncode=0, stdout=".cbz=CBZFile\n")
        ftype_res = MagicMock(returncode=0, stdout='CBZFile="C:\\nonexistent\\reader.exe" "%1"\n')
        with patch.object(
            system_utils_windows, "get_app_from_registry", return_value=None
        ), patch.object(
            system_utils_windows.subprocess, "run", side_effect=[assoc_res, ftype_res]
        ) as mock_run:
            info = system_utils_windows.get_default_app_info("comic.cbz")

        assert info["name"] == "reader.exe"
        for call in mock_run.call_args_list:
            assert call.kwargs.get("shell") is False


class TestSystemUtilsLinux:
    def test_find_desktop_file_blocks_path_traversal(self):
        assert system_utils_linux.find_desktop_file("../../etc/passwd") is None
        assert system_utils_linux.find_desktop_file("../evil.desktop") is None

    def test_parse_desktop_file(self, tmp_path):
        desktop = tmp_path / "reader.desktop"
        desktop.write_text(
            "[Desktop Entry]\nName=My Reader\nExec=myreader %u\n", encoding="utf-8"
        )
        with patch.object(system_utils_linux, "find_executable", return_value="/usr/bin/myreader"):
            info = system_utils_linux.parse_desktop_file(str(desktop))
        assert info == {
            "name": "myreader",
            "path": "/usr/bin/myreader",
            "display_name": "My Reader",
        }
