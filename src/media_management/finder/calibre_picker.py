"""Shim de compatibilidade: use ``media_management.calibre.picker``."""

from media_management.calibre.picker import list_calibre_books, pick_random_calibre_book

__all__ = ["list_calibre_books", "pick_random_calibre_book"]
