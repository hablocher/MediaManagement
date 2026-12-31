"""Plugins integrados (built-in) do MediaManagement."""

from .calibre_importer import CalibreImporterPlugin
from .comic_renamer import ComicRenamerPlugin
from .integrity_checker import IntegrityCheckerPlugin
from .smart_organizer import SmartOrganizerPlugin

__all__ = [
    "CalibreImporterPlugin",
    "ComicRenamerPlugin",
    "IntegrityCheckerPlugin",
    "SmartOrganizerPlugin",
]
