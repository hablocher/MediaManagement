"""Testes para CalibreCatalog e classificação de arquivos na varredura."""

from media_management.telegram.calibre_service import CalibreCatalog, normalize_text
from media_management.telegram.state import ImportedRecord
from media_management.telegram.telegram_service import TelegramService


def test_normalize_text_and_catalog_match():
    assert normalize_text("Táquion: A Arma!") == "taquion a arma"

    catalog = CalibreCatalog(
        [
            {
                "id": 10,
                "title": "Os crimes ABC",
                "authors": "Agatha Christie",
                "size": 2_000_000,
            },
            {
                "id": 20,
                "title": "Duna",
                "authors": "Frank Herbert",
                "size": 3_500_000,
            },
        ]
    )

    hit = catalog.find_match_by_filename(
        "Os crimes ABC - Agatha Christie.epub", file_size=2_050_000
    )
    assert hit is not None
    assert hit["id"] == 10

    miss_size = catalog.find_match_by_filename(
        "Os crimes ABC - Agatha Christie.epub", file_size=500_000
    )
    assert miss_size is None


def test_classify_scanned_file_statuses():
    allowed = {".epub", ".pdf"}
    history = {
        1: ImportedRecord(
            message_id=1,
            filename="livro1.epub",
            file_size=1000,
            message_date="",
            status="imported",
        ),
        2: ImportedRecord(
            message_id=2,
            filename="livro2.epub",
            file_size=1000,
            message_date="",
            status="duplicate",
        ),
    }
    dups = {"livro3.epub"}
    local_files = {"livro4.pdf"}
    catalog = CalibreCatalog(
        [{"id": 99, "title": "Livro Cinco", "authors": "Autor", "size": 500_000}]
    )

    assert (
        TelegramService._classify_scanned_file(
            10, "sticker.webp", ".webp", 100, allowed, history, dups, local_files, catalog
        )[0]
        == "ignored"
    )
    assert (
        TelegramService._classify_scanned_file(
            1, "livro1.epub", ".epub", 1000, allowed, history, dups, local_files, catalog
        )[0]
        == "imported"
    )
    assert (
        TelegramService._classify_scanned_file(
            2, "livro2.epub", ".epub", 1000, allowed, history, dups, local_files, catalog
        )[0]
        == "duplicate"
    )
    assert (
        TelegramService._classify_scanned_file(
            3, "livro3.epub", ".epub", 1000, allowed, history, dups, local_files, catalog
        )[0]
        == "duplicate"
    )
    assert (
        TelegramService._classify_scanned_file(
            4, "livro4.pdf", ".pdf", 1000, allowed, history, dups, local_files, catalog
        )[0]
        == "downloaded_local"
    )
    assert (
        TelegramService._classify_scanned_file(
            5,
            "Livro Cinco - Autor.epub",
            ".epub",
            510_000,
            allowed,
            history,
            dups,
            local_files,
            catalog,
        )[0]
        == "duplicate"
    )
    status, _, selected = TelegramService._classify_scanned_file(
        6, "Novo Livro.epub", ".epub", 1000, allowed, history, dups, local_files, catalog
    )
    assert status == "pending"
    assert selected is True

    status_norm, _, selected_norm = TelegramService._classify_scanned_file(
        7,
        "Duna - Frank Herbert.epub",
        ".epub",
        1000,
        allowed,
        history,
        dups,
        local_files,
        catalog,
        imported_norms={"duna frank herbert epub"},
    )
    assert status_norm == "imported"
    assert selected_norm is False


def test_catalog_matches_subtitles_and_underscores():
    catalog = CalibreCatalog(
        [
            {
                "id": 2700,
                "title": "Deus, eternamente jovem e surpreendente : textos escolhidos sobre Trindade e cristologia",
                "authors": "Hans Urs von Balthasar",
                "size": 1_800_000,
            },
            {
                "id": 2705,
                "title": "A grande esperança: textos escolhidos sobre escatologia",
                "authors": "Joseph Ratzinger",
                "size": 2_100_000,
            },
            {
                "id": 2707,
                "title": "Deus no espaço público: escritos sobre Europa, política, economia e cultura",
                "authors": "Joseph Ratzinger",
                "size": 1_500_000,
            },
            {
                "id": 2708,
                "title": "No princípio está a communio: textos selecionados sobre Eucaristia, eclesiologia e mariologia",
                "authors": "Joseph Ratzinger",
                "size": 1_950_000,
            },
        ]
    )

    m1 = catalog.find_match_by_filename(
        "Deus,_eternamente_jovem_e_surpreendente_Hans_Urs_von_Balthasar.epub",
        file_size=1_820_000,
    )
    assert m1 is not None and m1["id"] == 2700

    m2 = catalog.find_match_by_filename(
        "A grande esperança - Joseph Ratzinger.epub",
        file_size=2_110_000,
    )
    assert m2 is not None and m2["id"] == 2705

    m3 = catalog.find_match_by_filename(
        "Deus no espaço público - Joseph Ratzinger.epub",
        file_size=1_510_000,
    )
    assert m3 is not None and m3["id"] == 2707

    m4 = catalog.find_match_by_filename(
        "No princípio está a communio - Joseph Ratzinger.epub",
        file_size=1_940_000,
    )
    assert m4 is not None and m4["id"] == 2708

    # Não deve dar falso positivo para livro inexistente mesmo com tamanho parecido
    miss = catalog.find_match_by_filename(
        "Teologia visual - Tim Challies e Josh Byers.epub",
        file_size=1_950_000,
    )
    assert miss is None
