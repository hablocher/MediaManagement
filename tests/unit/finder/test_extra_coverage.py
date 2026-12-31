"""Testes adicionais para cli, file_loader, system_utils_windows e system_utils_linux."""

import configparser
import sys
from unittest.mock import MagicMock, patch

import pytest

from random_file_picker import cli
from media_management.finder.file_loader import is_cloud_placeholder
from random_file_picker.utils import system_utils_linux, system_utils_windows


class TestCLIRemaining:
    def test_cli_random_from_zip_and_keywords(self, tmp_path, capsys):
        folder = tmp_path / "media"
        folder.mkdir()
        fake = {
            "file_path": str(folder / "01.jpg"),
            "is_from_zip": True,
            "zip_path": str(folder / "pack.zip"),
            "file_in_zip": "01.jpg",
        }
        with patch.object(
            sys, "argv", ["rfp", str(folder), "--no-sequence", "--keywords", "pack"]
        ), patch(
            "media_management.finder.file_picker.pick_random_file_with_zip_support",
            return_value=fake,
        ):
            cli.main()
        out = capsys.readouterr().out
        assert "Arquivo extraído de ZIP:" in out
        assert "Palavras-chave: pack" in out

    def test_cli_sequential_no_file_found_exits_1(self, tmp_path):
        folder = tmp_path / "empty"
        folder.mkdir()
        with patch.object(sys, "argv", ["rfp", str(folder)]), patch.object(
            cli,
            "select_file_with_sequence_logic",
            return_value=({"file_path": None, "is_from_zip": False}, {"sequence_detected": False}),
        ):
            with pytest.raises(SystemExit) as exc:
                cli.main()
        assert exc.value.code == 1


class TestCloudPlaceholderWindowsBranches:
    def test_windows_recall_and_unpinned_attributes(self, tmp_path):
        f = tmp_path / "cloud.cbz"
        f.write_bytes(b"data")

        fake_ctypes = MagicMock()
        fake_ctypes.windll.kernel32.GetFileAttributesW.return_value = 0x00400000
        with patch("sys.platform", "win32"), patch.dict(sys.modules, {"ctypes": fake_ctypes}):
            assert is_cloud_placeholder(str(f)) == (True, "OneDrive")

        fake_ctypes.windll.kernel32.GetFileAttributesW.return_value = 0x00100000
        with patch("sys.platform", "win32"), patch.dict(sys.modules, {"ctypes": fake_ctypes}):
            assert is_cloud_placeholder(str(f)) == (True, "OneDrive")

        fake_ctypes.windll.kernel32.GetFileAttributesW.return_value = -1
        with patch("sys.platform", "win32"), patch.dict(sys.modules, {"ctypes": fake_ctypes}):
            assert is_cloud_placeholder(str(f)) == (False, "")

    def test_oserror_while_reading_flags_placeholder(self, tmp_path):
        od = tmp_path / "OneDrive"
        od.mkdir()
        f = od / "locked.bin"
        f.write_bytes(b"x" * 20_000)
        with patch("sys.platform", "linux"), patch("builtins.open", side_effect=OSError("locked")):
            assert is_cloud_placeholder(str(f)) == (True, "OneDrive")


class TestSystemUtilsLinuxMore:
    def test_get_default_app_info_via_xdg_mime(self):
        fake_run = MagicMock(returncode=0, stdout="reader.desktop\n")
        fake_desktop = {"name": "reader", "path": "/usr/bin/reader", "display_name": "Reader"}
        with patch.object(system_utils_linux.subprocess, "run", return_value=fake_run), patch.object(
            system_utils_linux, "find_desktop_file", return_value=fake_desktop
        ):
            info = system_utils_linux.get_default_app_info("doc.pdf")
        assert info["display_name"] == "Reader"
        assert info["extension"] == ".pdf"

    def test_get_default_app_info_via_gio_fallback(self):
        xdg_miss = MagicMock(returncode=1, stdout="")
        gio_ok = MagicMock(returncode=0, stdout="Default application: Evince\n")
        with patch.object(
            system_utils_linux.subprocess, "run", side_effect=[xdg_miss, gio_ok]
        ):
            info = system_utils_linux.get_default_app_info("doc.pdf")
        assert info["display_name"] == "Evince"

    def test_find_executable_success_and_error(self):
        ok = MagicMock(returncode=0, stdout="/usr/bin/vlc\n")
        with patch.object(system_utils_linux.subprocess, "run", return_value=ok):
            assert system_utils_linux.find_executable("vlc") == "/usr/bin/vlc"
        with patch.object(
            system_utils_linux.subprocess, "run", side_effect=OSError("no which")
        ):
            assert system_utils_linux.find_executable("vlc") is None

    def test_get_app_from_mimeapps(self, tmp_path):
        mimeapps = tmp_path / "mimeapps.list"
        mimeapps.write_text(
            "[Default Applications]\napplication/pdf=reader.desktop;\n", encoding="utf-8"
        )
        with patch.object(system_utils_linux.Path, "home", return_value=tmp_path), patch.object(
            system_utils_linux, "find_desktop_file", return_value={"name": "reader"}
        ):
            # Cria caminho esperado ~/.config/mimeapps.list
            cfg_dir = tmp_path / ".config"
            cfg_dir.mkdir()
            (cfg_dir / "mimeapps.list").write_text(
                mimeapps.read_text(encoding="utf-8"), encoding="utf-8"
            )
            assert system_utils_linux.get_app_from_mimeapps("application/pdf") == {
                "name": "reader"
            }

    def test_parse_desktop_file_invalid_returns_none(self, tmp_path):
        bad = tmp_path / "bad.desktop"
        bad.write_text("not an ini file", encoding="utf-8")
        with patch.object(configparser.ConfigParser, "read", side_effect=OSError("bad")):
            assert system_utils_linux.parse_desktop_file(str(bad)) is None


class TestSystemUtilsWindowsMore:
    def test_get_app_display_name_fallback_formats_stem(self):
        with patch.object(
            system_utils_windows.winreg, "OpenKey", side_effect=FileNotFoundError
        ):
            assert (
                system_utils_windows.get_app_display_name_from_registry(
                    r"C:\apps\my_cool-reader.exe"
                )
                == "My Cool Reader"
            )

    def test_get_app_from_registry_missing_returns_none(self):
        with patch.object(
            system_utils_windows.winreg, "OpenKey", side_effect=FileNotFoundError
        ):
            assert system_utils_windows.get_app_from_registry(".nonexistent") is None

    def test_get_app_version_returns_none(self):
        assert system_utils_windows.get_app_version("app.exe") is None
