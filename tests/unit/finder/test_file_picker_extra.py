"""Testes extras para file_picker (extração segura, filtros e open_folder)."""

import zipfile
from unittest.mock import patch

import pytest

from media_management.finder.file_picker import (
    cleanup_temp_dir,
    collect_files,
    extract_file_from_zip,
    list_files_in_zip,
    open_folder,
    pick_random_file_with_zip_support,
)


def test_list_files_in_zip_ignored_folders_and_extensions(tmp_path):
    zpath = tmp_path / "pack.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("keep/01.cbz", b"a")
        zf.writestr("Cache/02.cbz", b"b")
        zf.writestr(".hidden/03.cbz", b"c")
        zf.writestr("keep/notes.srt", b"d")
        zf.writestr("keep/_L_read.cbz", b"e")
        zf.writestr("keep/.dotfile", b"f")

    files = list_files_in_zip(
        str(zpath),
        exclude_prefix="_L_",
        ignored_extensions=["srt"],
        ignored_folders=["cache"],
    )
    assert files == ["keep/01.cbz"]


def test_extract_file_from_zip_safe_and_cleanup(tmp_path):
    zpath = tmp_path / "pack.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("dir/hello.txt", "world")
        zf.writestr("../evil.txt", "nope")

    extracted = extract_file_from_zip(str(zpath), "dir/hello.txt")
    try:
        assert extracted.endswith("hello.txt")
        with pytest.raises(Exception, match="Zip Slip"):
            extract_file_from_zip(str(zpath), "../evil.txt")
    finally:
        cleanup_temp_dir(str(tmp_path / "nope"))
        import pathlib

        cleanup_temp_dir(str(pathlib.Path(extracted).parents[1]))


def test_pick_random_file_from_zip_uses_safe_extract(tmp_path):
    folder = tmp_path / "zips"
    folder.mkdir()
    zpath = folder / "bundle.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("page_01.jpg", b"img1")

    res = pick_random_file_with_zip_support(
        [str(folder)], process_zip=True, use_cache=False
    )
    try:
        assert res["is_from_zip"] is True
        assert res["zip_path"] == str(zpath)
        assert res["file_in_zip"] == "page_01.jpg"
    finally:
        if res["temp_dir"]:
            cleanup_temp_dir(res["temp_dir"])


def test_collect_files_cache_hit_and_ignored_folders(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "lib"
    folder.mkdir()
    (folder / "keep.cbz").touch()
    (folder / "sub.srt").touch()
    ignored_dir = folder / "Trash"
    ignored_dir.mkdir()
    (ignored_dir / "old.cbz").touch()

    first = collect_files(
        [str(folder)], use_cache=True, process_zip=True, ignored_folders=["Trash"]
    )
    assert len(first) == 2

    second = collect_files(
        [str(folder)],
        use_cache=True,
        process_zip=True,
        ignored_extensions=["srt"],
        ignored_folders=["Trash"],
    )
    assert len(second) == 1
    assert second[0].endswith("keep.cbz")


def test_open_folder_cross_platform(tmp_path):
    target = tmp_path / "file.txt"
    target.touch()
    for system_name in ("Windows", "Darwin", "Linux", "Other"):
        with patch("platform.system", return_value=system_name), patch(
            "media_management.finder.file_picker.subprocess.run"
        ) as mock_run:
            open_folder(str(target))
            if system_name == "Other":
                mock_run.assert_not_called()
            else:
                mock_run.assert_called_once()
