"""Plugins integrados (built-in) do MediaManagement."""

from .calibre_importer import CalibreImporterPlugin
from .smart_organizer import SmartOrganizerPlugin

__all__ = ["CalibreImporterPlugin", "SmartOrganizerPlugin"]
