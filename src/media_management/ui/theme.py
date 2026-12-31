"""Sistema visual unificado (QSS) para o MediaManagement (temas Escuro e Claro)."""

from __future__ import annotations

from media_management.ui.telegram_tabs.styles import APP_STYLESHEET as _BASE_DARK

DARK_STYLESHEET = (
    _BASE_DARK
    + """
/* ===== Shell / Barra Lateral ===== */
QFrame#sidebar {
    background-color: #161820;
    border-right: 1px solid #2b2f3d;
}

QLabel#brandTitle {
    color: #e6e9ef;
    font-size: 16px;
    font-weight: 700;
}

QLabel#brandSubtitle {
    color: #7f849c;
    font-size: 11px;
}

QPushButton#navButton {
    background-color: transparent;
    color: #a6adc8;
    border: none;
    border-radius: 6px;
    padding: 10px 14px;
    text-align: left;
    font-weight: 600;
    font-size: 13px;
}

QPushButton#navButton:hover {
    background-color: #232633;
    color: #e6e9ef;
}

QPushButton#navButton:checked {
    background-color: #26354d;
    color: #89b4fa;
    border-left: 3px solid #89b4fa;
}

QLabel#pageTitle {
    color: #e6e9ef;
    font-size: 16px;
    font-weight: 700;
}

QLabel#pageSubtitle {
    color: #9399b2;
    font-size: 12px;
}

/* ===== Listas, Logs, Menus e Scroll ===== */
QListWidget, QTextEdit, QPlainTextEdit, QScrollArea {
    background-color: #1a1c23;
    border: 1px solid #313543;
    border-radius: 6px;
    color: #e6e9ef;
}

QTextEdit#logOutput, QPlainTextEdit#logOutput {
    background-color: #13151b;
    color: #cdd6f4;
    border: 1px solid #313543;
    border-radius: 6px;
    font-family: "Consolas", "Courier New", monospace;
    padding: 6px;
}

QListWidget::item {
    padding: 5px 8px;
    border-radius: 4px;
}

QListWidget::item:selected {
    background-color: #2d4263;
    color: #ffffff;
}

QListWidget::item:hover:!selected {
    background-color: #262a36;
}

QToolButton {
    background-color: #34394a;
    color: #e6e9ef;
    border: 1px solid #454b60;
    border-radius: 5px;
    padding: 5px 8px;
    font-weight: 600;
}

QToolButton:hover {
    background-color: #3f465b;
}

QMenu {
    background-color: #242732;
    color: #e6e9ef;
    border: 1px solid #3b4054;
    border-radius: 6px;
    padding: 4px;
}

QMenu::item {
    padding: 6px 14px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #2d4263;
    color: #ffffff;
}

QLabel#originBadge {
    color: #89b4fa;
    font-size: 11px;
}

QLabel#sectionHeader {
    color: #89b4fa;
    font-weight: 700;
    font-size: 12px;
    padding: 6px 2px 2px 2px;
}

QPushButton#miniButton {
    padding: 2px 6px;
    min-width: 24px;
    font-weight: 700;
}

QPushButton#rouletteButton {
    background-color: #242732;
    border: 2px solid #3b4054;
    border-radius: 14px;
    padding: 6px;
}

QPushButton#rouletteButton:hover {
    background-color: #2b3040;
    border-color: #89b4fa;
}

QStatusBar {
    background-color: #161820;
    color: #a6adc8;
    border-top: 1px solid #2b2f3d;
    padding: 2px 8px;
}

QSplitter::handle:horizontal {
    width: 5px;
}
"""
)

LIGHT_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #f4f6fa;
    color: #1f2430;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QFrame#sidebar {
    background-color: #e9edf5;
    border-right: 1px solid #cfd6e4;
}

QLabel#brandTitle {
    color: #1f2430;
    font-size: 16px;
    font-weight: 700;
}

QLabel#brandSubtitle {
    color: #5b6478;
    font-size: 11px;
}

QPushButton#navButton {
    background-color: transparent;
    color: #424b5f;
    border: none;
    border-radius: 6px;
    padding: 10px 14px;
    text-align: left;
    font-weight: 600;
    font-size: 13px;
}

QPushButton#navButton:hover {
    background-color: #dce2ee;
    color: #1f2430;
}

QPushButton#navButton:checked {
    background-color: #d0e1fa;
    color: #1d4ed8;
    border-left: 3px solid #2563eb;
}

QLabel#pageTitle {
    color: #1f2430;
    font-size: 16px;
    font-weight: 700;
}

QLabel#pageSubtitle {
    color: #5b6478;
    font-size: 12px;
}

QTabWidget::pane {
    border: 1px solid #cfd6e4;
    border-radius: 6px;
    background-color: #ffffff;
    top: -1px;
}

QTabBar::tab {
    background-color: #e9edf5;
    color: #4a5568;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid #cfd6e4;
    border-bottom: none;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #ffffff;
    color: #1d4ed8;
    border-bottom: 2px solid #2563eb;
}

QGroupBox {
    border: 1px solid #cfd6e4;
    border-radius: 6px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #1d4ed8;
    background-color: #ffffff;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}

QLineEdit, QSpinBox, QDateEdit, QComboBox, QListWidget, QTextEdit, QPlainTextEdit, QScrollArea {
    background-color: #ffffff;
    border: 1px solid #c5cddc;
    border-radius: 5px;
    padding: 5px 8px;
    color: #1f2430;
}

QLineEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus {
    border: 1px solid #2563eb;
}

QTextEdit#logOutput, QPlainTextEdit#logOutput {
    background-color: #f8fafc;
    color: #1f2430;
    border: 1px solid #cfd6e4;
    border-radius: 6px;
    font-family: "Consolas", "Courier New", monospace;
    padding: 6px;
}

QPushButton, QToolButton {
    background-color: #e9edf5;
    color: #1f2430;
    border: 1px solid #c5cddc;
    border-radius: 5px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton:hover, QToolButton:hover {
    background-color: #dce2ee;
}

QPushButton:disabled {
    background-color: #f1f3f8;
    color: #94a3b8;
    border-color: #e2e8f0;
}

QPushButton#primaryButton {
    background-color: #2563eb;
    border-color: #1d4ed8;
    color: #ffffff;
}

QPushButton#primaryButton:hover {
    background-color: #1d4ed8;
}

QPushButton#dangerButton {
    background-color: #dc2626;
    border-color: #b91c1c;
    color: #ffffff;
}

QPushButton#successButton {
    background-color: #16a34a;
    border-color: #15803d;
    color: #ffffff;
}

QLabel#originBadge {
    color: #89b4fa;
    font-size: 11px;
}

QLabel#sectionHeader {
    color: #89b4fa;
    font-weight: 700;
    font-size: 12px;
    padding: 6px 2px 2px 2px;
}

QPushButton#miniButton {
    padding: 2px 6px;
    min-width: 24px;
    font-weight: 700;
}

QPushButton#rouletteButton {
    background-color: #ffffff;
    border: 2px solid #cfd6e4;
    border-radius: 14px;
    padding: 6px;
}

QPushButton#rouletteButton:hover {
    border-color: #2563eb;
}

QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f4f6fa;
    gridline-color: #dce2ee;
    border: 1px solid #cfd6e4;
    border-radius: 5px;
    selection-background-color: #dbeafe;
    selection-color: #1e3a8a;
}

QHeaderView::section {
    background-color: #e9edf5;
    color: #1f2430;
    padding: 6px;
    border: 1px solid #cfd6e4;
    font-weight: 600;
}

QStatusBar {
    background-color: #e9edf5;
    color: #424b5f;
    border-top: 1px solid #cfd6e4;
    padding: 2px 8px;
}

QSplitter::handle {
    background-color: #cfd6e4;
    height: 5px;
    width: 5px;
    border-radius: 2px;
}
"""


def get_stylesheet(dark: bool = True) -> str:
    """Retorna o stylesheet completo para o tema escuro ou claro."""
    return DARK_STYLESHEET if dark else LIGHT_STYLESHEET


__all__ = ["DARK_STYLESHEET", "LIGHT_STYLESHEET", "get_stylesheet"]
