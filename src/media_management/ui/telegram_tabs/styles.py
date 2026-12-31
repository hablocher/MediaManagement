"""Estilos visuais (QSS) da aplicação PyQt6."""

APP_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #1e2028;
    color: #e6e9ef;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QTabWidget::pane {
    border: 1px solid #313543;
    border-radius: 6px;
    background-color: #242732;
    top: -1px;
}

QTabBar::tab {
    background-color: #1a1c23;
    color: #a6adc8;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border: 1px solid #313543;
    border-bottom: none;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #242732;
    color: #89b4fa;
    border-bottom: 2px solid #89b4fa;
}

QTabBar::tab:hover:!selected {
    background-color: #2a2e3b;
    color: #e6e9ef;
}

QGroupBox {
    border: 1px solid #34394a;
    border-radius: 6px;
    margin-top: 10px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #89b4fa;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 6px;
}

QLineEdit, QSpinBox, QDateEdit, QComboBox {
    background-color: #1a1c23;
    border: 1px solid #3b4054;
    border-radius: 4px;
    padding: 6px 8px;
    color: #e6e9ef;
}

QLineEdit:focus, QSpinBox:focus, QDateEdit:focus, QComboBox:focus {
    border: 1px solid #89b4fa;
}

QPushButton {
    background-color: #34394a;
    color: #e6e9ef;
    border: 1px solid #454b60;
    border-radius: 5px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #3f465b;
}

QPushButton:pressed {
    background-color: #2b303f;
}

QPushButton:disabled {
    background-color: #252834;
    color: #6c7086;
    border-color: #313543;
}

QPushButton#primaryButton {
    background-color: #2b6cb0;
    border-color: #3182ce;
    color: #ffffff;
}

QPushButton#primaryButton:hover {
    background-color: #3182ce;
}

QPushButton#primaryButton:disabled {
    background-color: #263850;
    color: #7c8aa0;
    border-color: #2f435d;
}

QPushButton#dangerButton {
    background-color: #9b2c2c;
    border-color: #c53030;
    color: #ffffff;
}

QPushButton#dangerButton:hover {
    background-color: #c53030;
}

QPushButton#dangerButton:disabled {
    background-color: #3a2626;
    color: #8c6d6d;
    border-color: #493030;
}

QPushButton#successButton {
    background-color: #276749;
    border-color: #2f855a;
    color: #ffffff;
}

QPushButton#successButton:hover {
    background-color: #2f855a;
}

QPushButton#successButton:disabled {
    background-color: #23382e;
    color: #6d8578;
    border-color: #2c473a;
}

QTableWidget {
    background-color: #1a1c23;
    alternate-background-color: #20232c;
    gridline-color: #2f3342;
    border: 1px solid #34394a;
    border-radius: 5px;
    selection-background-color: #2d4263;
    selection-color: #ffffff;
}

QHeaderView::section {
    background-color: #2a2e3b;
    color: #cdd6f4;
    padding: 6px;
    border: 1px solid #34394a;
    font-weight: 600;
}

QPlainTextEdit#logOutput {
    background-color: #13151b;
    color: #cdd6f4;
    border: 1px solid #313543;
    border-radius: 5px;
    font-family: "Consolas", "Courier New", monospace;
    font-size: 12px;
    padding: 6px;
}

QProgressBar {
    background-color: #1a1c23;
    border: 1px solid #34394a;
    border-radius: 4px;
    text-align: center;
    height: 18px;
    color: #e6e9ef;
}

QProgressBar::chunk {
    background-color: #3182ce;
    border-radius: 3px;
}

QFrame#statCard {
    background-color: #1a1c23;
    border: 1px solid #34394a;
    border-radius: 6px;
    padding: 8px;
}

QLabel#statTitle {
    color: #9399b2;
    font-size: 11px;
}

QLabel#statValue {
    color: #e6e9ef;
    font-size: 18px;
    font-weight: 700;
}

QSplitter::handle {
    background-color: #313543;
    height: 5px;
    border-radius: 2px;
}
"""
