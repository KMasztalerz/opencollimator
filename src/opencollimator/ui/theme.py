"""Colour themes.

Three built-in palettes: Navy (default), Night (red light only, keeps dark
adaptation at the telescope) and Light (daytime, bright rooms). The accent
colour of Navy and Light can be changed. Widgets read the module-level colours
at paint time, so ``apply()`` changes everything at once.
"""
from __future__ import annotations

PALETTES: dict[str, dict[str, str]] = {
    "Navy": {
        "BG": "#0d1b2e", "PANEL": "#12243b", "PANEL_2": "#183050", "BORDER": "#24405f", "FIELD": "#0a1626",
        "TEXT": "#dbe6f2", "MUTED": "#8ea3bb", "ACCENT": "#6cc3e8", "ON_ACCENT": "#0d1b2e", "GOOD": "#5fd38d",
        "WARN": "#e8b04a", "BAD": "#e5534b", "DANGER_BG": "#b3261e", "DANGER_TEXT": "#ffffff", "HOVER": "#21406a",
    },
    "Night (red)": {
        "BG": "#0a0000", "PANEL": "#140202", "PANEL_2": "#1e0404", "BORDER": "#3a0808", "FIELD": "#0d0000",
        "TEXT": "#c83232", "MUTED": "#7a1e1e", "ACCENT": "#e03c3c", "ON_ACCENT": "#0a0000", "GOOD": "#d23232",
        "WARN": "#b02828", "BAD": "#ff3030", "DANGER_BG": "#5a0000", "DANGER_TEXT": "#ff5050", "HOVER": "#2a0606",
    },
    "Light": {
        "BG": "#eef2f7", "PANEL": "#ffffff", "PANEL_2": "#e3e9f1", "BORDER": "#c5d0dd", "FIELD": "#f6f8fb",
        "TEXT": "#16263a", "MUTED": "#5d6f84", "ACCENT": "#1f6fb2", "ON_ACCENT": "#ffffff", "GOOD": "#1e8a4c",
        "WARN": "#b26a00", "BAD": "#c62828", "DANGER_BG": "#c62828", "DANGER_TEXT": "#ffffff", "HOVER": "#d5dfeb",
    },
}

DEFAULT = "Navy"

# current colours (filled by apply)
BG = PANEL = PANEL_2 = BORDER = FIELD = TEXT = MUTED = ACCENT = ON_ACCENT = GOOD = WARN = BAD = DANGER_BG = DANGER_TEXT = HOVER = ""
NAME = DEFAULT
RED_ONLY = False  # Night mode: images are drawn in red too
STYLESHEET = ""


def _stylesheet(c: dict[str, str]) -> str:
    return f"""
QWidget {{ background: {c['BG']}; color: {c['TEXT']}; font-size: 14px; }}
QLabel, QCheckBox, QRadioButton, QWidget#plain {{ background: transparent; }}
QLabel#section {{ color: {c['TEXT']}; font-size: 15px; font-weight: 600; border-left: 3px solid {c['ACCENT']};
    padding: 0 0 0 7px; margin: 2px 0; }}
QLabel#muted {{ color: {c['MUTED']}; }}
QLabel#bigvalue {{ color: {c['TEXT']}; font-size: 40px; font-weight: 300; }}
QLabel#metricname {{ color: {c['MUTED']}; font-weight: 500; font-size: 12px; }}
QLabel[tone="good"] {{ color: {c['GOOD']}; }}
QLabel[tone="warn"] {{ color: {c['WARN']}; }}
QLabel[tone="bad"] {{ color: {c['BAD']}; }}
QFrame#panel {{ background: {c['PANEL']}; border: 0; border-radius: 10px; }}
QWidget#separator {{ background: {c['BORDER']}; }}
QPushButton {{ background: {c['PANEL_2']}; border: 0; border-radius: 8px; padding: 5px 12px; }}
QPushButton:hover {{ background: {c['HOVER']}; }}
QPushButton:checked {{ background: {c['ACCENT']}; color: {c['ON_ACCENT']}; }}
QPushButton:disabled {{ color: {c['MUTED']}; }}
QPushButton::menu-indicator {{ width: 0; }}
QWidget#segmented {{ background: {c['FIELD']}; border-radius: 9px; }}
QWidget#segmented QPushButton {{ background: transparent; border-radius: 7px; padding: 4px 8px; }}
QWidget#segmented QPushButton:hover {{ background: {c['HOVER']}; }}
QWidget#segmented QPushButton:checked {{ background: {c['ACCENT']}; color: {c['ON_ACCENT']}; font-weight: 600; }}
QPushButton#danger {{ background: {c['DANGER_BG']}; color: {c['DANGER_TEXT']}; font-weight: 600;
    border-radius: 15px; padding: 5px 16px; }}
QPushButton#danger:checked {{ background: {c['BG']}; color: {c['BAD']}; border: 2px solid {c['BAD']}; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {c['FIELD']}; border: 1px solid {c['BORDER']};
    border-radius: 6px; padding: 3px 6px; }}
QComboBox QAbstractItemView {{ background: {c['PANEL']}; selection-background-color: {c['HOVER']}; }}
QCheckBox {{ spacing: 6px; }}
QCheckBox::indicator {{ width: 24px; height: 12px; border-radius: 7px; border: 1px solid {c['MUTED']};
    background: {c['FIELD']}; }}
QCheckBox::indicator:checked {{ background: {c['ACCENT']}; border-color: {c['ACCENT']}; }}
QRadioButton::indicator {{ width: 12px; height: 12px; border-radius: 7px; border: 1px solid {c['MUTED']};
    background: {c['FIELD']}; }}
QRadioButton::indicator:checked {{ background: {c['ACCENT']}; border-color: {c['ACCENT']}; }}
QPlainTextEdit, QTextBrowser {{ background: {c['FIELD']}; border: 0; border-radius: 8px; }}
QPlainTextEdit {{ font-family: "Consolas", "DejaVu Sans Mono", monospace; font-size: 12px; }}
QToolTip {{ background: {c['PANEL_2']}; color: {c['TEXT']}; border: 0; padding: 4px; }}
QMenu {{ background: {c['PANEL']}; border: 1px solid {c['BORDER']}; border-radius: 6px; padding: 4px; }}
QMenu::item {{ padding: 4px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['HOVER']}; }}
QTableWidget {{ background: {c['FIELD']}; gridline-color: {c['BORDER']}; }}
QHeaderView::section {{ background: {c['PANEL_2']}; border: 0; padding: 3px; }}
QSplitter::handle {{ background: {c['BG']}; }}
QToolButton#cardhead {{ background: transparent; border: 0; border-left: 3px solid {c['ACCENT']}; color: {c['TEXT']};
    font-size: 15px; font-weight: 600; padding: 0 0 0 5px; }}
QScrollArea {{ border: 0; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['PANEL_2']}; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QSlider::groove:horizontal {{ height: 6px; background: {c['FIELD']}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {c['ACCENT']}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {c['ACCENT']}; width: 10px; height: 16px; margin: -5px 0;
    border-radius: 4px; }}
"""


def apply(name: str = DEFAULT, accent: str | None = None) -> str:
    """Switch the current theme; returns the Qt stylesheet to set on the window."""
    global NAME, RED_ONLY, STYLESHEET
    if name not in PALETTES:
        name = DEFAULT
    c = dict(PALETTES[name])
    if accent and name != "Night (red)":
        c["ACCENT"] = accent
    globals().update(c)
    NAME = name
    RED_ONLY = name == "Night (red)"
    STYLESHEET = _stylesheet(c)
    _link_colour(c["ACCENT"])
    return STYLESHEET


def _link_colour(colour: str) -> None:
    """Links in rich text use the palette, not the stylesheet: the default dark blue is unreadable on navy."""
    try:
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    app = QApplication.instance()
    if app is None:
        return
    pal = app.palette()
    for role in (QPalette.Link, QPalette.LinkVisited):
        pal.setColor(role, QColor(colour))
    app.setPalette(pal)


def set_tone(widget, tone: str = "") -> None:
    """Colour a label good / warn / bad (or plain with an empty tone) in the current theme."""
    if (widget.property("tone") or "") == tone:
        return
    widget.setProperty("tone", tone)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


apply(DEFAULT)
