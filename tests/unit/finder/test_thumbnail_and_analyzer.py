"""Testes unitários para ThumbnailGenerator e FileAnalyzer."""

import zipfile
from unittest.mock import MagicMock, patch

from PIL import Image

from media_management.finder.file_analyzer import FileAnalyzer
from media_management.finder.thumbnail_generator import ThumbnailGenerator


class TestThumbnailGenerator:
    def test_create_thumbnail_mode(self):
        gen = ThumbnailGenerator(max_size=(100, 100))
        img = Image.new("RGB", (400, 200), color="red")
        thumb = gen.create_thumbnail(img, fit_mode="thumbnail")
        assert thumb.size == (100, 50)

    def test_create_contain_mode(self):
        gen = ThumbnailGenerator(max_size=(100, 200))
        img = Image.new("RGB", (50, 100), color="blue")
        thumb = gen.create_thumbnail(img, fit_mode="contain")
        assert thumb.size == (100, 200)

    def test_default_syncing_error_and_unsupported_thumbnails(self):
        gen = ThumbnailGenerator(max_size=(120, 160))
        for img in (
            gen.create_default_thumbnail("Teste\nLinha 2"),
            gen.create_syncing_thumbnail(),
            gen.create_error_thumbnail(),
            gen.create_format_not_supported_thumbnail("7-Zip"),
        ):
            assert isinstance(img, Image.Image)
            assert img.size == (120, 160)


class TestFileAnalyzer:
    def test_analyze_zip_and_format_table(self, tmp_path):
        zpath = tmp_path / "comic.cbz"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("page1.jpg", b"fakejpg")
            zf.writestr("page2.png", b"fakepng")
            zf.writestr("notes.txt", b"text")

        info = FileAnalyzer.analyze_file(str(zpath))
        assert info["format"] == "ZIP"
        assert info["page_count"] == 2
        table = FileAnalyzer.format_file_info_table(info)
        assert "comic.cbz" in table
        assert "Imagens" in table

    def test_analyze_7z_and_unknown(self, tmp_path):
        f7z = tmp_path / "arch.7z"
        f7z.write_bytes(b"7z\xbc\xaf\x27\x1c" + b"\x00" * 16)
        assert FileAnalyzer.analyze_file(str(f7z))["format"] == "7-Zip"

        unknown = tmp_path / "data.bin"
        unknown.write_bytes(b"1234567890abcdef")
        assert FileAnalyzer.analyze_file(str(unknown))["format"] == "Desconhecido"

    def test_analyze_pdf_mocked(self, tmp_path):
        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.7\n1 0 obj\n<<>>\nendobj")
        mock_doc = MagicMock()
        mock_doc.__enter__.return_value = mock_doc
        mock_doc.__len__.return_value = 7

        with patch("media_management.finder.file_analyzer.HAS_PYMUPDF", True), patch(
            "media_management.finder.file_analyzer.fitz.open", return_value=mock_doc
        ):
            info = FileAnalyzer.analyze_file(str(pdf))

        assert info["format"] == "PDF"
        assert info["page_count"] == 7
        assert "Páginas" in FileAnalyzer.format_file_info_table(info)

    def test_analyze_rar4_header_mocked(self, tmp_path):
        rar = tmp_path / "issue.bin"
        rar.write_bytes(b"Rar!\x1a\x07\x00" + b"\x00" * 10)
        mock_rar = MagicMock()
        mock_rar.__enter__.return_value = mock_rar
        mock_rar.namelist.return_value = ["01.jpg", "02.png", "readme.txt"]

        with patch("media_management.finder.file_analyzer.rarfile.RarFile", return_value=mock_rar):
            info = FileAnalyzer.analyze_file(str(rar))

        assert info["format"] == "RAR"
        assert info["page_count"] == 2

    def test_error_paths_return_zero(self, tmp_path):
        bad = tmp_path / "bad.zip"
        bad.write_bytes(b"PKnotazipdata")
        assert FileAnalyzer._count_zip_images(str(bad)) == 0
        assert FileAnalyzer._count_rar_images(str(bad)) == 0
        with patch("media_management.finder.file_analyzer.HAS_PYMUPDF", False):
            assert FileAnalyzer._count_pdf_pages(str(bad)) == 0
