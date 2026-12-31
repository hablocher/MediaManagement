"""Abas e diálogos PyQt6 do módulo Media Finder."""

from .dialogs import (
    AdvancedSettingsDialog,
    FavoritesDialog,
    InstantSearchDialog,
    PresetsDialog,
    ProgressDialog,
    StatsDialog,
)
from .library_tab import FinderLibraryTab
from .picker_tab import FinderPickerTab

__all__ = [
    "AdvancedSettingsDialog",
    "FavoritesDialog",
    "FinderLibraryTab",
    "FinderPickerTab",
    "InstantSearchDialog",
    "PresetsDialog",
    "ProgressDialog",
    "StatsDialog",
]
