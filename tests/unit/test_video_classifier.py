"""Testes do classificador de vídeos (Filme vs. Série)."""

from __future__ import annotations

from media_management.finder.video_classifier import classify_video, is_series_filename


def test_classify_sxxexx_and_txxeyy() -> None:
    c1 = classify_video("Breaking.Bad.S02E05.1080p.mkv")
    assert c1.kind == "series"
    assert (c1.season, c1.episode) == (2, 5)
    assert c1.badge == "Série (T02E05)"

    c2 = classify_video("Serie.Legal.T01EP03.mp4")
    assert c2.kind == "series"
    assert (c2.season, c2.episode) == (1, 3)


def test_classify_nxn_including_single_digit_and_ignores_resolutions() -> None:
    c1 = classify_video("1x3 Desenho Classico.mp4")
    assert c1.kind == "cartoon"
    assert (c1.season, c1.episode) == (1, 3)

    c2 = classify_video("Show 02x10 Dual Audio.mkv")
    assert c2.kind == "series"
    assert (c2.season, c2.episode) == (2, 10)

    # Resolução não deve ser confundida com temporada/episódio
    c3 = classify_video("Filme.Epico.2023.1920x1080.x264.mkv")
    assert c3.kind == "movie"
    assert c3.badge == "Filme"


def test_classify_ep_season_dash_and_caption() -> None:
    assert classify_video("Anime Ep. 12.mkv").kind == "cartoon"
    assert classify_video("Novela Episódio 45.mp4").kind == "series"
    assert classify_video("Show 2ª Temporada.mp4").kind == "series"
    assert classify_video("Serie - 04 [720p].mkv").kind == "series"
    assert classify_video("S01 Pack.mkv").kind == "series"
    assert is_series_filename("video.mp4", caption="Temporada 3 completa") is True


def test_classify_movies_default() -> None:
    assert classify_video("Viagem Estelar (2023) 1080p.mkv").kind == "movie"
    assert classify_video("O.Poderoso.Chefao.1972.720p.x265.mp4").kind == "movie"
    assert classify_video("Filme - 720p.mkv").kind == "movie"


def test_classify_cartoons_and_animations() -> None:
    from media_management.finder.video_classifier import is_cartoon_filename

    c1 = classify_video("Desenho Classico 1x3.mp4")
    assert c1.kind == "cartoon"
    assert (c1.season, c1.episode) == (1, 3)
    assert c1.badge == "Desenho (T01E03)"

    c2 = classify_video("Aventura Especial.mkv", channel_name="Cartoon Nostalgia")
    assert c2.kind == "cartoon"
    assert is_cartoon_filename("Anime Ep 05.mkv") is True
    assert is_cartoon_filename("O Poderoso Chefao.mkv") is False
