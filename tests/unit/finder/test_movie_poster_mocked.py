"""Testes unitários com mock para MoviePosterFetcher (sem acesso à rede)."""

import io
from unittest.mock import MagicMock, patch

from PIL import Image

from media_management.finder.movie_poster import MoviePosterFetcher, get_poster_for_video


def _png_bytes():
    buf = io.BytesIO()
    Image.new("RGB", (10, 10), color="red").save(buf, format="PNG")
    return buf.getvalue()


class TestMoviePosterMocked:
    def test_search_movie_combines_languages_and_picks_best(self):
        fetcher = MoviePosterFetcher(api_key="fake-key")
        pt_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "results": [
                    {
                        "id": 1,
                        "title": "Matrix",
                        "original_title": "The Matrix",
                        "release_date": "1999-03-31",
                        "popularity": 80,
                        "vote_average": 8.7,
                        "vote_count": 20000,
                        "poster_path": "/matrix.jpg",
                    }
                ]
            },
        )
        en_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "results": [
                    {
                        "id": 1,
                        "title": "The Matrix",
                        "original_title": "The Matrix",
                        "release_date": "1999-03-31",
                        "popularity": 80,
                        "vote_average": 8.7,
                        "vote_count": 20000,
                        "poster_path": "/matrix.jpg",
                    },
                    {
                        "id": 2,
                        "title": "Other Matrix",
                        "original_title": "Other Matrix",
                        "release_date": "2005-01-01",
                        "popularity": 5,
                        "vote_average": 5.0,
                        "vote_count": 50,
                        "poster_path": "/other.jpg",
                    },
                ]
            },
        )

        with patch("media_management.finder.movie_poster.requests.get", side_effect=[pt_resp, en_resp]):
            movie = fetcher.search_movie("The Matrix", 1999)

        assert movie is not None
        assert movie["id"] == 1

    def test_download_poster_validates_path_and_size(self):
        fetcher = MoviePosterFetcher(api_key="fake-key")
        assert fetcher.download_poster("../evil.jpg") is None
        assert fetcher.download_poster("") is None

        ok_resp = MagicMock(status_code=200, content=_png_bytes())
        with patch("media_management.finder.movie_poster.requests.get", return_value=ok_resp):
            img = fetcher.download_poster("/matrix.jpg")
        assert isinstance(img, Image.Image)

        bad_status = MagicMock(status_code=404, content=b"")
        with patch("media_management.finder.movie_poster.requests.get", return_value=bad_status):
            assert fetcher.download_poster("/missing.jpg") is None

        big_resp = MagicMock(status_code=200, content=b"x" * 20)
        with patch("media_management.finder.movie_poster.MAX_POSTER_DOWNLOAD_BYTES", 10), patch(
            "media_management.finder.movie_poster.requests.get", return_value=big_resp
        ):
            assert fetcher.download_poster("/huge.jpg") is None

    def test_get_movie_poster_end_to_end_mocked(self):
        fetcher = MoviePosterFetcher(api_key="fake-key")
        with patch.object(
            fetcher, "search_movie", return_value={"poster_path": "/abc.jpg"}
        ), patch.object(fetcher, "download_poster", return_value=Image.new("RGB", (5, 5))):
            img = fetcher.get_movie_poster("Inception (2010) 1080p.mkv")
        assert img is not None

        with patch.object(fetcher, "search_movie", return_value={"poster_path": None}):
            assert fetcher.get_movie_poster("Inception (2010).mkv") is None

        assert get_poster_for_video("Inception (2010).mkv", api_key=None) is None

    def test_search_movie_no_results_and_disabled(self):
        disabled = MoviePosterFetcher(api_key="")
        assert disabled.search_movie("Anything") is None

        fetcher = MoviePosterFetcher(api_key="fake-key")
        empty_resp = MagicMock(status_code=200, json=lambda: {"results": []})
        with patch("media_management.finder.movie_poster.requests.get", return_value=empty_resp):
            assert fetcher.search_movie("Nonexistent Movie 9999") is None
