"""Domínio Calibre isolado (CLI, metadados, duplicatas e sorteio/listagem de livros)."""

from .picker import list_calibre_books, pick_random_calibre_book
from .service import *  # noqa: F401, F403

__all__ = ["list_calibre_books", "pick_random_calibre_book"]
