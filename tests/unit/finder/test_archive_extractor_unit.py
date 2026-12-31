"""Testes unitários para ArchiveExtractor e validações de buffer."""

import io
import zipfile
from unittest.mock import MagicMock, patch

import pytest
import rarfile
from PIL import Image

from media_management.finder.archive_extractor import (
    ArchiveExtractor,
    validate_rar_buffer,
    validate_zip_buffer,
)


def _make_jpeg_bytes(size=(40, 40), color="green") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _make_zip_bytes(entries: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestDetectFormat:
    @pytest.mark.parametrize(
        "header,expected",
        [
            (b"PK\x03\x04" + b"\x00" * 10, "zip"),
            (b"Rar!\x1a\x07\x01\x00\x00\x00", "rar5"),
            (b"Rar!\x1a\x07\x00\x00\x00\x00", "rar4"),
            (b"Rar!\x1a\x07\x02\x00\x00\x00", "rar"),
            (b"7z\xbc\xaf\x27\x1c" + b"\x00" * 6, "7z"),
            (b"%PDF-1.7\x00\x00\x00", "pdf"),
            (b"\x00\x00\x00\x20ftypmp42", "mp4"),
            (b"RIFF\x00\x00\x00\x00AVI ", "avi"),
            (b"\x1a\x45\xdf\xa3" + b"\x00" * 10 + b"webm", "webm"),
            (b"\x1a\x45\xdf\xa3" + b"\x00" * 10, "mkv"),
            (b"FLV\x01" + b"\x00" * 10, "flv"),
            (b"\x00\x00\x00\x08moov\x00\x00\x00\x00", "mov"),
            (b"\x30\x26\xb2\x75" + b"\x00" * 10, "wmv"),
            (b"ID3\x03" + b"\x00" * 10, "mp3"),
            (b"fLaC" + b"\x00" * 10, "flac"),
            (b"OggS" + b"\x00" * 10, "ogg"),
            (b"RIFF\x00\x00\x00\x00WAVE", "wav"),
            (b"short", None),
            (b"UNKNOWN_MAGIC_BYTES", None),
        ],
    )
    def test_detect_format(self, header, expected):
        assert ArchiveExtractor.detect_format(header) == expected


class TestBufferValidators:
    def test_validate_zip_buffer_valid(self):
        img = _make_jpeg_bytes((100, 100))
        data = _make_zip_bytes({"01.jpg": img})
        logs = []
        assert validate_zip_buffer(data, log_callback=logs.append) is True
        assert any("válido" in m for m in logs)

    def test_validate_zip_buffer_placeholder(self):
        data = _make_zip_bytes({"01.jpg": b"x" * 20})
        assert validate_zip_buffer(data) is False

    def test_validate_zip_buffer_no_images_and_bad_zip(self):
        data = _make_zip_bytes({"readme.txt": b"hi"})
        assert validate_zip_buffer(data) is True
        assert validate_zip_buffer(b"not a zip") is False

    def test_validate_rar_buffer_mocked(self):
        mock_rar = MagicMock()
        mock_rar.__enter__.return_value = mock_rar
        mock_rar.namelist.return_value = ["01.jpg"]

        img_stream = MagicMock()
        img_stream.__enter__.return_value = img_stream
        img_stream.read.return_value = b"x" * 500
        mock_rar.open.return_value = img_stream

        with patch("rarfile.RarFile", return_value=mock_rar):
            assert validate_rar_buffer(b"rar-data") is True

        img_stream.read.return_value = b"x" * 10
        with patch("rarfile.RarFile", return_value=mock_rar):
            assert validate_rar_buffer(b"rar-data") is False

        mock_rar.open.side_effect = rarfile.BadRarFile("bad")
        with patch("rarfile.RarFile", return_value=mock_rar):
            assert validate_rar_buffer(b"rar-data") is False


class TestArchiveExtractor:
    def test_extract_from_zip_success_and_empty_and_corrupt(self):
        extractor = ArchiveExtractor()
        zip_data = _make_zip_bytes(
            {"__MACOSX/._01.jpg": b"junk", "01.jpg": _make_jpeg_bytes(), "02.jpg": _make_jpeg_bytes()}
        )
        img, count = extractor.extract_from_zip(zip_data)
        assert img is not None
        assert count == 2

        empty_zip = _make_zip_bytes({"note.txt": b"hello"})
        assert extractor.extract_from_zip(empty_zip) == (None, 0)
        assert extractor.extract_from_zip(b"corrupt") == (None, 0)

    def test_extract_from_rar_mocked(self):
        extractor = ArchiveExtractor()
        mock_rar = MagicMock()
        mock_rar.namelist.return_value = ["01.jpg", "02.png"]
        stream = MagicMock()
        stream.__enter__.return_value = stream
        stream.read.return_value = _make_jpeg_bytes()
        mock_rar.open.return_value = stream

        with patch("rarfile.RarFile", return_value=mock_rar):
            img, count, status = extractor.extract_from_rar(b"data")
        assert img is not None
        assert count == 2
        assert status is None

        with patch("rarfile.RarFile", side_effect=rarfile.BadRarFile("sync")):
            assert extractor.extract_from_rar(b"data") == (None, 0, "SYNCING")

    def test_extract_from_pdf_mocked(self):
        extractor = ArchiveExtractor()
        mock_doc = MagicMock()
        mock_doc.__len__.return_value = 3
        pix = MagicMock()
        buf = io.BytesIO()
        Image.new("RGB", (20, 20), color="white").save(buf, format="PNG")
        pix.tobytes.return_value = buf.getvalue()
        mock_doc.__getitem__.return_value.get_pixmap.return_value = pix

        with patch("media_management.finder.archive_extractor.HAS_PYMUPDF", True), patch(
            "media_management.finder.archive_extractor.fitz.open", return_value=mock_doc
        ):
            img, count = extractor.extract_from_pdf(b"%PDF-1.4")
        assert img is not None
        assert count == 3

        with patch("media_management.finder.archive_extractor.HAS_PYMUPDF", False):
            assert extractor.extract_from_pdf(b"%PDF") == (None, 0)

    def test_extract_first_image_dispatches_rar4_7z_zip_unknown(self):
        extractor = ArchiveExtractor()
        zip_data = _make_zip_bytes({"01.jpg": _make_jpeg_bytes()})
        img, count, status = extractor.extract_first_image("comic.cbz", zip_data)
        assert img is not None and count == 1 and status is None

        assert extractor.extract_first_image("a.bin", b"7z\xbc\xaf\x27\x1c" + b"\x00" * 10) == (
            None,
            0,
            "7Z_NOT_SUPPORTED",
        )
        assert extractor.extract_first_image("a.bin", b"UNKNOWN_MAGIC_BYTES") == (
            None,
            0,
            "UNKNOWN_FORMAT",
        )

        with patch.object(extractor, "extract_from_rar", return_value=(None, 0, "SYNCING")) as m:
            res = extractor.extract_first_image("noext", b"Rar!\x1a\x07\x00" + b"\x00" * 10)
            assert res == (None, 0, "SYNCING")
            m.assert_called_once()

    def test_extract_from_video_without_ffmpeg(self):
        extractor = ArchiveExtractor()
        with patch("shutil.which", return_value=None):
            assert extractor.extract_from_video("movie.mp4") == (None, 0)

    def test_extract_first_image_from_file_audio_and_zip(self, tmp_path):
        extractor = ArchiveExtractor()
        mp3 = tmp_path / "song.mp3"
        mp3.write_bytes(b"ID3\x03" + b"\x00" * 40)
        assert extractor.extract_first_image_from_file(str(mp3)) == (None, 0, "AUDIO_FILE")

        cbz = tmp_path / "issue.cbz"
        cbz.write_bytes(_make_zip_bytes({"01.jpg": _make_jpeg_bytes()}))
        img, count, status = extractor.extract_first_image_from_file(str(cbz))
        assert img is not None and count == 1 and status is None
