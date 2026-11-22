"""JarvisCore Qt teması — modern koyu cam (glass) görünüm.

Web arayüzündeki --bg/--accent paletine paralel ama daha derli toplu
tokcalar; tüm native sayfalar bu QSS'i paylaşır.
"""

from __future__ import annotations

ACCENT = "#7c6cff"
ACCENT_HOVER = "#9484ff"
BG = "#0f1117"
BG_ELEV = "#171a23"
BG_CARD = "#1d2130"
BORDER = "#2a2f3f"
TEXT = "#e6e8f0"
TEXT_DIM = "#8b91a7"
OK = "#4ec9a0"
WARN = "#e6b450"
ERR = "#e06c75"

QSS = f"""
* {{
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
    color: {TEXT};
    outline: none;
}}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget#central {{ background: {BG}; }}

/* --- navigasyon rayı --- */
QListWidget#nav {{
    background: {BG_ELEV};
    border: none;
    border-right: 1px solid {BORDER};
    padding: 8px 6px;
    icon-size: 18px;
}}
QListWidget#nav::item {{
    border-radius: 8px;
    padding: 9px 12px;
    margin: 2px 4px;
    color: {TEXT_DIM};
}}
QListWidget#nav::item:hover {{ background: {BG_CARD}; color: {TEXT}; }}
QListWidget#nav::item:selected {{
    background: {ACCENT};
    color: white;
    font-weight: 600;
}}

/* --- genel --- */
QPushButton {{
    background: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT_HOVER}; }}
QPushButton:pressed {{ background: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: {TEXT_DIM}; border-color: {BORDER}; }}
QPushButton#primary {{
    background: {ACCENT};
    border: none;
    color: white;
    font-weight: 600;
}}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#danger {{
    background: transparent;
    border: 1px solid {ERR};
    color: {ERR};
}}
QPushButton#danger:hover {{ background: {ERR}; color: white; }}
QPushButton#ghost {{
    background: transparent;
    border: none;
    color: {TEXT_DIM};
}}
QPushButton#ghost:hover {{ color: {TEXT}; }}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {{
    background: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 10px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: {ACCENT};
}}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {BG_ELEV};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
}}

QListWidget, QTreeWidget, QTableWidget, QTextBrowser {{
    background: {BG_ELEV};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 4px;
}}
QListWidget::item, QTreeWidget::item {{
    border-radius: 6px;
    padding: 6px 8px;
}}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {BG_CARD}; }}
QListWidget::item:selected, QTreeWidget::item:selected {{
    background: {ACCENT};
    color: white;
}}
QHeaderView::section {{
    background: {BG_CARD};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 6px;
    color: {TEXT_DIM};
}}

/* --- kartlar / paneller --- */
QFrame#card {{
    background: {BG_CARD};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QLabel#cardTitle {{
    font-size: 15px;
    font-weight: 700;
    color: {TEXT};
    padding: 4px 2px;
}}
QLabel#dim {{ color: {TEXT_DIM}; }}
QLabel#ok {{ color: {OK}; }}
QLabel#warn {{ color: {WARN}; }}
QLabel#err {{ color: {ERR}; }}
QLabel#accent {{ color: {ACCENT_HOVER}; font-weight: 600; }}

QProgressBar {{
    background: {BG_CARD};
    border: none;
    border-radius: 6px;
    height: 8px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: 6px;
}}

QToolTip {{
    background: {BG_ELEV};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px;
    color: {TEXT};
}}
QStatusBar {{ background: {BG_ELEV}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {TEXT_DIM}; }}
QMenu {{
    background: {BG_ELEV};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{ padding: 6px 20px; border-radius: 4px; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    border-radius: 5px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QSplitter::handle {{ background: {BORDER}; width: 3px; }}
QTabBar::tab {{
    background: transparent;
    padding: 8px 16px;
    color: {TEXT_DIM};
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
"""


def apply(app) -> None:
    """Uygulamaya temayı uygular."""
    app.setStyleSheet(QSS)
