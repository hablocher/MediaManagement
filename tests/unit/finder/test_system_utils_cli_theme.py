"""Testes unitários para system_utils, cli e gui.theme."""

import sys
from unittest.mock import MagicMock, patch

import pytest

from random_file_picker import cli
from random_file_picker.gui.theme import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    apply_theme,
    choose_best_ttk_theme,
    get_palette,
)
from random_file_picker.utils import system_utils, system_utils_linux, system_utils_windows


class TestGuiTheme:
    def test_get_palette_light_and_dark_and_fallback(self):
        assert get_palette("light")["bg"] == LIGHT_PALETTE["bg"]
        assert get_palette("dark")["bg"] == DARK_PALETTE["bg"]
        assert get_palette("unknown")["bg"] == LIGHT_PALETTE["bg"]

    def test_choose_best_ttk_theme(self):
        assert choose_best_ttk_theme(["default", "clam", "azure"]) == "azure"
        assert choose_best_ttk_theme(["default", "clam"]) == "clam"
        assert choose_best_ttk_theme(["custom"]) == "custom"
        assert choose_best_ttk_theme([]) == "default"

    def test_apply_theme_configures_style_and_root(self):
        root = MagicMock()
        style = MagicMock()
        style.theme_names.return_value = ["clam", "default"]

        palette = apply_theme(root, style, theme_name="dark")
        assert palette["bg"] == DARK_PALETTE["bg"]
        style.theme_use.assert_called_once_with("clam")
        root.configure.assert_called_once_with(background=DARK_PALETTE["bg"])
        assert style.configure.call_count >= 8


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


class TestCLI:
    def test_cli_missing_folder_exits_1(self, tmp_path):
        missing = str(tmp_path / "nope")
        with patch.object(sys, "argv", ["rfp", missing]):
            with pytest.raises(SystemExit) as exc:
                cli.main()
        assert exc.value.code == 1

    def test_cli_random_mode_success(self, tmp_path, capsys):
        folder = tmp_path / "media"
        folder.mkdir()
        target = folder / "movie.mp4"
        target.touch()

        fake_result = {
            "file_path": str(target),
            "is_from_zip": False,
            "zip_path": None,
            "file_in_zip": None,
        }
        with patch.object(sys, "argv", ["rfp", str(folder), "--no-sequence", "--no-zip"]), patch(
            "media_management.finder.file_picker.pick_random_file_with_zip_support",
            return_value=fake_result,
        ):
            cli.main()

        out = capsys.readouterr().out
        assert "Arquivo selecionado:" in out
        assert "movie.mp4" in out

    def test_cli_sequential_mode_success_with_open_folder(self, tmp_path, capsys):
        folder = tmp_path / "media"
        folder.mkdir()
        fake_result = {
            "file_path": str(folder / "01.cbz"),
            "is_from_zip": True,
            "zip_path": str(folder / "bundle.zip"),
            "file_in_zip": "01.cbz",
        }
        fake_info = {"sequence_detected": True, "sequence_info": {"collection": "Hero"}}

        with patch.object(sys, "argv", ["rfp", str(folder), "--open-folder"]), patch.object(
            cli, "select_file_with_sequence_logic", return_value=(fake_result, fake_info)
        ), patch.object(cli, "open_folder") as mock_open:
            cli.main()

        mock_open.assert_called_once_with(fake_result["zip_path"])
        out = capsys.readouterr().out
        assert "Sequência detectada" in out
        assert "Hero" in out
