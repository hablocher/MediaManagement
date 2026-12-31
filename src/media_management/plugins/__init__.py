"""Sistema de plugins pós-download do MediaManagement."""

from .base import PluginContext, PluginResult, PostDownloadPlugin, detect_media_type
from .manager import PluginManager

__all__ = [
    "PluginContext",
    "PluginManager",
    "PluginResult",
    "PostDownloadPlugin",
    "detect_media_type",
]
