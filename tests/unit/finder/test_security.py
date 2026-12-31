"""Testes de segurança para extração de arquivos compactados e validação de entrada."""

import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from media_management.finder.security import (
    is_safe_extension,
    resolve_safe_member_path,
    safe_extract_rar,
    safe_extract_zip,
    safe_extract_zip_member,
    sanitize_filename,
    validate_poster_path,
)


class TestResolveSafeMemberPath:
    def test_valid_nested_path(self, tmp_path):
        result = resolve_safe_member_path(str(tmp_path), "folder/page_01.jpg")
        assert result == (tmp_path / "folder" / "page_01.jpg").resolve()

    def test_blocks_parent_traversal(self, tmp_path):
        with pytest.raises(ValueError, match="Zip Slip"):
            resolve_safe_member_path(str(tmp_path), "../evil.exe")

    def test_blocks_deep_parent_traversal(self, tmp_path):
        with pytest.raises(ValueError, match="Zip Slip"):
            resolve_safe_member_path(str(tmp_path), "a/b/../../../evil.exe")

    def test_blocks_absolute_path(self, tmp_path):
        abs_evil = str(Path(tmp_path).anchor) + "evil.txt"
        with pytest.raises(ValueError, match="Zip Slip"):
            resolve_safe_member_path(str(tmp_path), abs_evil)


class TestSafeExtractZip:
    def test_extracts_valid_zip_with_dirs(self, tmp_path):
        zip_path = tmp_path / "ok.zip"
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("sub/", "")
            zf.writestr("sub/a.txt", "hello")

        safe_extract_zip(str(zip_path), str(dest))
        assert (dest / "sub" / "a.txt").read_text(encoding="utf-8") == "hello"

    def test_blocks_zip_slip_member(self, tmp_path):
        zip_path = tmp_path / "evil.zip"
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("../escape.txt", "pwned")

        with pytest.raises(ValueError, match="Zip Slip"):
            safe_extract_zip(str(zip_path), str(dest))
        assert not (tmp_path / "escape.txt").exists()

    def test_blocks_too_many_members(self, tmp_path):
        zip_path = tmp_path / "many.zip"
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("1.txt", "a")
            zf.writestr("2.txt", "b")
            zf.writestr("3.txt", "c")

        with pytest.raises(ValueError, match="número máximo"):
            safe_extract_zip(str(zip_path), str(dest), max_members=2)

    def test_blocks_total_size_bomb(self, tmp_path):
        zip_path = tmp_path / "big.zip"
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("a.txt", "x" * 100)

        with pytest.raises(ValueError, match="tamanho máximo descompactado"):
            safe_extract_zip(str(zip_path), str(dest), max_total_bytes=50)

    def test_blocks_single_member_size_limit(self, tmp_path):
        zip_path = tmp_path / "member.zip"
        dest = tmp_path / "out"
        dest.mkdir()
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("a.txt", "x" * 100)

        with zipfile.ZipFile(zip_path, "r") as zf:
            with pytest.raises(ValueError, match="tamanho máximo permitido"):
                safe_extract_zip_member(zf, "a.txt", str(dest), max_member_bytes=50)


class TestSafeExtractRar:
    def test_blocks_rar_path_traversal(self, tmp_path):
        dest = tmp_path / "out"
        dest.mkdir()
        mock_member = MagicMock()
        mock_member.filename = "../evil.txt"
        mock_member.file_size = 10
        mock_member.isdir.return_value = False

        mock_rar = MagicMock()
        mock_rar.__enter__.return_value = mock_rar
        mock_rar.infolist.return_value = [mock_member]

        with patch("rarfile.RarFile", return_value=mock_rar):
            with pytest.raises(ValueError, match="Zip Slip"):
                safe_extract_rar("fake.rar", str(dest))

    def test_extracts_valid_rar_mocked(self, tmp_path):
        dest = tmp_path / "out"
        dest.mkdir()
        dir_member = MagicMock(filename="folder/", file_size=0)
        dir_member.isdir.return_value = True
        file_member = MagicMock(filename="folder/page1.txt", file_size=5)
        file_member.isdir.return_value = False

        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.read.side_effect = [b"hello", b""]

        mock_rar = MagicMock()
        mock_rar.__enter__.return_value = mock_rar
        mock_rar.infolist.return_value = [dir_member, file_member]
        mock_rar.open.return_value = stream

        with patch("rarfile.RarFile", return_value=mock_rar):
            safe_extract_rar("ok.rar", str(dest))

        assert (dest / "folder" / "page1.txt").read_bytes() == b"hello"

    def test_blocks_rar_limits(self, tmp_path):
        dest = tmp_path / "out"
        dest.mkdir()
        m1 = MagicMock(filename="a.txt", file_size=100)
        m2 = MagicMock(filename="b.txt", file_size=100)
        mock_rar = MagicMock()
        mock_rar.__enter__.return_value = mock_rar
        mock_rar.infolist.return_value = [m1, m2]

        with patch("rarfile.RarFile", return_value=mock_rar):
            with pytest.raises(ValueError, match="número máximo"):
                safe_extract_rar("many.rar", str(dest), max_members=1)
            with pytest.raises(ValueError, match="tamanho máximo descompactado"):
                safe_extract_rar("big.rar", str(dest), max_total_bytes=150)
            with pytest.raises(ValueError, match="tamanho máximo permitido"):
                safe_extract_rar("mem.rar", str(dest), max_member_bytes=50)


class TestValidators:
    @pytest.mark.parametrize(
        "path,expected",
        [
            ("/abc123.jpg", True),
            ("/folder/img_01-a.png", True),
            ("", False),
            (None, False),
            ("abc123.jpg", False),
            ("/../secret.jpg", False),
            ("/img\\evil.jpg", False),
            ("https://evil.com/x.jpg", False),
        ],
    )
    def test_validate_poster_path(self, path, expected):
        assert validate_poster_path(path) is expected

    @pytest.mark.parametrize(
        "ext,expected",
        [
            (".mp4", True),
            (".cbz", True),
            (".tar_gz", True),
            ("", False),
            ("mp4", False),
            (".a&calc", False),
            (".a;whoami", False),
            (".a" + "b" * 30, False),
        ],
    )
    def test_is_safe_extension(self, ext, expected):
        assert is_safe_extension(ext) is expected

    def test_sanitize_filename(self):
        assert sanitize_filename("dir/sub/file.txt") == "file.txt"
        assert sanitize_filename("simple.cbz") == "simple.cbz"
