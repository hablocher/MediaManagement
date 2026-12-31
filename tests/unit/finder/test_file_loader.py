"""Testes unitários para FileLoader e is_cloud_placeholder."""

import os
from unittest.mock import patch

from media_management.finder.file_loader import FileLoader, is_cloud_placeholder


class TestFileLoader:
    def test_load_file_success_and_progress(self, tmp_path):
        f = tmp_path / "sample.bin"
        payload = os.urandom(2048)
        f.write_bytes(payload)

        calls = []
        loader = FileLoader(chunk_size=512)
        assert loader.get_elapsed_time() == 0.0

        data, ok = loader.load_file(str(f), progress_callback=lambda p, b, t: calls.append((p, b)))
        assert ok is True
        assert data == payload
        assert calls[-1] == (100.0, len(payload))
        assert loader.get_elapsed_time() >= 0.0

    def test_load_file_cancel_callback(self, tmp_path):
        f = tmp_path / "sample.bin"
        f.write_bytes(b"a" * 2048)
        loader = FileLoader(chunk_size=512)
        data, ok = loader.load_file(str(f), cancel_check_callback=lambda: True)
        assert (data, ok) == (None, False)

    def test_load_file_cancel_method(self, tmp_path):
        f = tmp_path / "sample.bin"
        f.write_bytes(b"a" * 2048)
        loader = FileLoader(chunk_size=512)
        loader.cancel()
        assert loader.cancel_requested is True

    def test_load_file_missing_returns_false(self, tmp_path):
        loader = FileLoader()
        data, ok = loader.load_file(str(tmp_path / "does_not_exist.bin"))
        assert (data, ok) == (None, False)


class TestIsCloudPlaceholder:
    def test_nonexistent_file(self, tmp_path):
        assert is_cloud_placeholder(str(tmp_path / "missing.bin")) == (False, "")

    def test_normal_file_not_placeholder(self, tmp_path):
        f = tmp_path / "normal.bin"
        f.write_bytes(os.urandom(20_000))
        with patch("sys.platform", "linux"):
            assert is_cloud_placeholder(str(f)) == (False, "")

    def test_repeated_bytes_in_onedrive_path_flagged(self, tmp_path):
        od = tmp_path / "OneDrive"
        od.mkdir()
        f = od / "stub.bin"
        f.write_bytes(b"\x00" * 20_000)
        with patch("sys.platform", "linux"):
            is_ph, service = is_cloud_placeholder(str(f))
        assert is_ph is True
        assert service == "OneDrive"

    def test_repeated_bytes_in_gdrive_path_flagged(self, tmp_path):
        gd = tmp_path / "GoogleDrive"
        gd.mkdir()
        f = gd / "stub.bin"
        f.write_bytes(b"\x00" * 20_000)
        with patch("sys.platform", "linux"):
            is_ph, service = is_cloud_placeholder(str(f))
        assert is_ph is True
        assert service == "GoogleDrive"
