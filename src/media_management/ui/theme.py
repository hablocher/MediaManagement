"""Sistema visual unificado (QSS) com temas Escuro, Claro e Pastéis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class ThemePalette:
    bg: str
    surface: str
    sidebar: str
    sidebar_border: str
    input_bg: str
    border: str
    text: str
    muted: str
    accent: str
    accent_bg: str
    primary_btn: str
    primary_btn_hover: str
    btn_bg: str
    btn_hover: str
    danger: str
    success: str
    log_bg: str
    select_bg: str
    select_text: str


def _build_qss(p: ThemePalette) -> str:
    return f"""
QMainWindow, QWidget {{
    background-color: {p.bg};
    color: {p.text};
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}}

QFrame#sidebar {{
    background-color: {p.sidebar};
    border-right: 1px solid {p.sidebar_border};
}}

QLabel#brandTitle {{
    color: {p.text};
    font-size: 16px;
    font-weight: 700;
}}

QLabel#brandSubtitle, QLabel#pageSubtitle, QLabel#statTitle {{
    color: {p.muted};
    font-size: 11px;
}}

QLabel#pageTitle {{
    color: {p.text};
    font-size: 16px;
    font-weight: 700;
}}

QLabel#originBadge {{
    color: {p.accent};
    font-size: 11px;
}}

QLabel#sectionHeader {{
    color: {p.accent};
    font-weight: 700;
    font-size: 12px;
    padding: 6px 2px 2px 2px;
}}

QLabel#statValue {{
    color: {p.text};
    font-size: 18px;
    font-weight: 700;
}}

QPushButton#navButton {{
    background-color: transparent;
    color: {p.muted};
    border: none;
    border-radius: 6px;
    padding: 10px 14px;
    text-align: left;
    font-weight: 600;
    font-size: 13px;
}}

QPushButton#navButton:hover {{
    background-color: {p.btn_bg};
    color: {p.text};
}}

QPushButton#navButton:checked {{
    background-color: {p.accent_bg};
    color: {p.accent};
    border-left: 3px solid {p.accent};
}}

QTabWidget::pane {{
    border: 1px solid {p.border};
    border-radius: 6px;
    background-color: {p.surface};
    top: -1px;
}}

QTabBar::tab {{
    background-color: {p.sidebar};
    color: {p.muted};
    padding: 9px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid {p.border};
    border-bottom: none;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {p.surface};
    color: {p.accent};
    border-bottom: 2px solid {p.accent};
}}

QTabBar::tab:hover:!selected {{
    background-color: {p.btn_bg};
    color: {p.text};
}}

QGroupBox {{
    border: 1px solid {p.border};
    border-radius: 6px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: {p.accent};
    background-color: {p.surface};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}}

QLineEdit, QSpinBox, QDateEdit, QComboBox, QListWidget, QTextEdit, QPlainTextEdit, QScrollArea {{
    background-color: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 5px 8px;
    color: {p.text};
}}

QLineEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus {{
    border: 1px solid {p.accent};
}}

QTextEdit#logOutput, QPlainTextEdit#logOutput {{
    background-color: {p.log_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    font-family: "Consolas", "Courier New", monospace;
    padding: 6px;
}}

QListWidget::item {{
    padding: 5px 8px;
    border-radius: 4px;
}}

QListWidget::item:selected {{
    background-color: {p.select_bg};
    color: {p.select_text};
}}

QPushButton, QToolButton {{
    background-color: {p.btn_bg};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 5px;
    padding: 7px 14px;
    font-weight: 600;
}}

QPushButton:hover, QToolButton:hover {{
    background-color: {p.btn_hover};
}}

QPushButton:disabled {{
    opacity: 0.55;
    color: {p.muted};
}}

QPushButton#primaryButton {{
    background-color: {p.primary_btn};
    border-color: {p.primary_btn};
    color: #ffffff;
}}

QPushButton#primaryButton:hover {{
    background-color: {p.primary_btn_hover};
}}

QPushButton#dangerButton {{
    background-color: {p.danger};
    border-color: {p.danger};
    color: #ffffff;
}}

QPushButton#primaryButton:disabled,
QPushButton#dangerButton:disabled,
QPushButton#successButton:disabled {{
    background-color: {p.btn_bg};
    border-color: {p.border};
    color: {p.muted};
}}

QPushButton#successButton {{
    background-color: {p.success};
    border-color: {p.success};
    color: #ffffff;
}}

QPushButton#miniButton {{
    padding: 2px 6px;
    min-width: 24px;
    font-weight: 700;
}}

QPushButton#rouletteButton {{
    background-color: {p.surface};
    border: 2px solid {p.border};
    border-radius: 14px;
    padding: 6px;
}}

QPushButton#rouletteButton:hover {{
    border-color: {p.accent};
}}

QFrame#statCard {{
    background-color: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 8px;
}}

QTableWidget {{
    background-color: {p.input_bg};
    alternate-background-color: {p.bg};
    gridline-color: {p.border};
    border: 1px solid {p.border};
    border-radius: 5px;
    selection-background-color: {p.select_bg};
    selection-color: {p.select_text};
}}

QHeaderView::section {{
    background-color: {p.btn_bg};
    color: {p.text};
    padding: 6px;
    border: 1px solid {p.border};
    font-weight: 600;
}}

QMenu {{
    background-color: {p.surface};
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 14px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: {p.select_bg};
    color: {p.select_text};
}}

QProgressBar {{
    background-color: {p.input_bg};
    border: 1px solid {p.border};
    border-radius: 4px;
    text-align: center;
    height: 18px;
    color: {p.text};
}}

QProgressBar::chunk {{
    background-color: {p.primary_btn};
    border-radius: 3px;
}}

QStatusBar {{
    background-color: {p.sidebar};
    color: {p.muted};
    border-top: 1px solid {p.sidebar_border};
    padding: 2px 8px;
}}

QSplitter::handle {{
    background-color: {p.border};
    height: 5px;
    width: 5px;
    border-radius: 2px;
}}
"""


THEMES: Dict[str, Tuple[str, ThemePalette]] = {
    "dark": (
        "Escuro (Padrão)",
        ThemePalette(
            bg="#1e2028", surface="#242732", sidebar="#161820", sidebar_border="#2b2f3d",
            input_bg="#1a1c23", border="#34394a", text="#e6e9ef", muted="#9399b2",
            accent="#89b4fa", accent_bg="#26354d", primary_btn="#2b6cb0", primary_btn_hover="#3182ce",
            btn_bg="#34394a", btn_hover="#3f465b", danger="#9b2c2c", success="#276749",
            log_bg="#13151b", select_bg="#2d4263", select_text="#ffffff",
        ),
    ),
    "light": (
        "Claro",
        ThemePalette(
            bg="#f4f6fa", surface="#ffffff", sidebar="#e9edf5", sidebar_border="#cfd6e4",
            input_bg="#ffffff", border="#c5cddc", text="#1f2430", muted="#5b6478",
            accent="#1d4ed8", accent_bg="#d0e1fa", primary_btn="#2563eb", primary_btn_hover="#1d4ed8",
            btn_bg="#e9edf5", btn_hover="#dce2ee", danger="#dc2626", success="#16a34a",
            log_bg="#f8fafc", select_bg="#dbeafe", select_text="#1e3a8a",
        ),
    ),
    "pastel_lavender": (
        "Pastel Lavanda",
        ThemePalette(
            bg="#f4f0fa", surface="#fcfaff", sidebar="#e9e1f5", sidebar_border="#d4c7eb",
            input_bg="#ffffff", border="#d4c7eb", text="#312747", muted="#6e608a",
            accent="#6d4fb3", accent_bg="#dfd2f7", primary_btn="#7c5cc4", primary_btn_hover="#6d4fb3",
            btn_bg="#ece5f7", btn_hover="#e0d5f2", danger="#c96b7e", success="#4f9b7f",
            log_bg="#f7f4fc", select_bg="#dfd2f7", select_text="#2c2042",
        ),
    ),
    "pastel_mint": (
        "Pastel Menta",
        ThemePalette(
            bg="#eff7f4", surface="#f9fdfb", sidebar="#dfefe8", sidebar_border="#c2ded3",
            input_bg="#ffffff", border="#c2ded3", text="#1f3b33", muted="#55776c",
            accent="#2f7d64", accent_bg="#cde8dd", primary_btn="#3a8f74", primary_btn_hover="#2f7d64",
            btn_bg="#e3f1eb", btn_hover="#d3e8df", danger="#c96d6d", success="#2f855a",
            log_bg="#f3faf7", select_bg="#cde8dd", select_text="#163029",
        ),
    ),
    "pastel_peach": (
        "Pastel Pêssego",
        ThemePalette(
            bg="#fbf3ed", surface="#fffaf6", sidebar="#f3e4d8", sidebar_border="#e3cbb8",
            input_bg="#ffffff", border="#e3cbb8", text="#432c20", muted="#7f6152",
            accent="#b85f3c", accent_bg="#f2d6c3", primary_btn="#c76d49", primary_btn_hover="#b85f3c",
            btn_bg="#f5e7dc", btn_hover="#ebd6c6", danger="#c45c5c", success="#5b9167",
            log_bg="#fcf6f1", select_bg="#f2d6c3", select_text="#382217",
        ),
    ),
    "soft_slate": (
        "Ardósia Suave",
        ThemePalette(
            bg="#383e4c", surface="#414858", sidebar="#2f3440", sidebar_border="#4c5568",
            input_bg="#323845", border="#525b70", text="#e4e8f0", muted="#a8b1c4",
            accent="#8cb4f5", accent_bg="#495770", primary_btn="#4f7cc4", primary_btn_hover="#5f8bd1",
            btn_bg="#4a5264", btn_hover="#565f73", danger="#b8545a", success="#499170",
            log_bg="#2b303b", select_bg="#495770", select_text="#ffffff",
        ),
    ),
    "warm_sand": (
        "Sépia / Areia",
        ThemePalette(
            bg="#e2d7c5", surface="#ede4d6", sidebar="#d5c8b2", sidebar_border="#bfb096",
            input_bg="#f5eee3", border="#c4b59c", text="#3a2f25", muted="#6e5e4e",
            accent="#8c5a3c", accent_bg="#d8c3a5", primary_btn="#9c6644", primary_btn_hover="#8c5a3c",
            btn_bg="#dfd2bd", btn_hover="#d2c3aa", danger="#b05252", success="#557d5b",
            log_bg="#e8decb", select_bg="#d8c3a5", select_text="#2c221a",
        ),
    ),
    "nord_mid": (
        "Nord Suave",
        ThemePalette(
            bg="#3b4252", surface="#434c5e", sidebar="#2e3440", sidebar_border="#4c566a",
            input_bg="#353b49", border="#4c566a", text="#eceff4", muted="#b0b8c9",
            accent="#88c0d0", accent_bg="#4c5b70", primary_btn="#5e81ac", primary_btn_hover="#6e92bd",
            btn_bg="#4c566a", btn_hover="#576278", danger="#bf616a", success="#6a996e",
            log_bg="#2e3440", select_bg="#4c5b70", select_text="#eceff4",
        ),
    ),
}

DARK_STYLESHEET = _build_qss(THEMES["dark"][1])
LIGHT_STYLESHEET = _build_qss(THEMES["light"][1])


def list_themes() -> List[Tuple[str, str]]:
    """Retorna lista de ``(theme_id, label)``."""
    return [(tid, label) for tid, (label, _pal) in THEMES.items()]


def is_dark_theme(theme_id: str) -> bool:
    """Determina se o tema é escuro com base na luminância relativa da cor de fundo."""
    entry = THEMES.get(theme_id) or THEMES["dark"]
    hex_bg = entry[1].bg.lstrip("#")
    if len(hex_bg) != 6:
        return True
    r, g, b = int(hex_bg[0:2], 16), int(hex_bg[2:4], 16), int(hex_bg[4:6], 16)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    return luminance < 0.5


def get_theme_stylesheet(theme_id: str) -> str:
    """Retorna o QSS completo para o ``theme_id`` informado."""
    entry = THEMES.get(theme_id) or THEMES["dark"]
    return _build_qss(entry[1])


def get_stylesheet(dark: bool = True) -> str:
    """Helper compatível para tema escuro ou claro."""
    return get_theme_stylesheet("dark" if dark else "light")


__all__ = [
    "DARK_STYLESHEET",
    "LIGHT_STYLESHEET",
    "THEMES",
    "get_stylesheet",
    "get_theme_stylesheet",
    "is_dark_theme",
    "list_themes",
]
