"""Windows 11 (Fluent) look for the app, in plain PySide6.

Follows the system light/dark setting and accent colour, and switches live
when the user changes them. Uses the Fusion style plus a style sheet, so the
app looks the same on Windows 10 and 11.
"""

import os
import sys
import tempfile
from dataclasses import dataclass

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication, QStyleFactory


@dataclass(frozen=True)
class Tokens:
    dark: bool
    window: str      # app background
    surface: str     # cards, table
    surface_alt: str  # hover, inputs
    border: str
    text: str
    muted: str
    accent: str
    on_accent: str
    accent_hover: str
    danger: str
    on_danger: str
    danger_hover: str
    selection: str


def _luminance(c: QColor) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor(
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )


def system_is_dark(app: QApplication) -> bool:
    hints = app.styleHints()
    if hasattr(hints, "colorScheme"):
        scheme = hints.colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    return _luminance(app.palette().color(QPalette.Window)) < 0.2


def system_accent(app: QApplication, dark: bool) -> QColor:
    accent = None
    role = getattr(QPalette, "Accent", None)  # Qt 6.6+: the Windows accent colour
    if role is not None:
        accent = app.palette().color(role)
    if accent is None or not accent.isValid() or accent.saturation() < 40:
        accent = QColor("#0067c0")
    # Windows 11 uses a light shade of the accent on dark backgrounds and a
    # dark shade on light ones, so text on it stays readable.
    if dark and _luminance(accent) < 0.25:
        accent = _mix(accent, QColor("white"), 0.45)
    elif not dark and _luminance(accent) > 0.3:
        accent = _mix(accent, QColor("black"), 0.3)
    return accent


def make_tokens(app: QApplication, dark=None) -> Tokens:
    if dark is None:
        dark = system_is_dark(app)
    accent = system_accent(app, dark)
    on_accent = "#000000" if _luminance(accent) > 0.35 else "#ffffff"
    hover = _mix(accent, QColor("black" if not dark else "white"), 0.1).name()
    if dark:
        return Tokens(True, "#202020", "#2b2b2b", "#323232", "#3d3d3d", "#ffffff",
                      "#a8a8a8", accent.name(), on_accent, hover,
                      "#e0525e", "#ffffff", "#ec6b75", _mix(accent, QColor("#2b2b2b"), 0.7).name())
    return Tokens(False, "#f3f3f3", "#ffffff", "#f7f7f7", "#e3e3e3", "#1b1b1b",
                  "#616161", accent.name(), on_accent, hover,
                  "#c42b1c", "#ffffff", "#b02418", _mix(accent, QColor("white"), 0.82).name())


def _ui_font() -> QFont:
    families = set(QFontDatabase.families())
    for name in ("Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI"):
        if name in families:
            f = QFont(name)
            break
    else:
        f = QApplication.font()
    f.setPointSizeF(10)
    return f


def _glyph_folder() -> str:
    """Where the glyph files live: outside Temp, so cleaning Temp (with this
    app or Windows) never takes the ticks away from a running app."""
    root = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    for folder in (os.path.join(root, "AppDataCleaner", "ui"),
                   os.path.join(tempfile.gettempdir(), "appdata-cleaner-ui")):
        try:
            os.makedirs(folder, exist_ok=True)
            return folder
        except OSError:
            continue
    return tempfile.gettempdir()


def _icon(name: str, color: str, points, stroke=1.3) -> str:
    """Draw a tiny line glyph to a PNG and return its path for the style sheet.

    Drawn with QPainter and saved as PNG, which Qt reads without any image
    plugin, so the glyph shows in the packaged exe too. Points are in a
    10 x 10 box; the file is drawn at 2x and 3x so it stays sharp on scaled
    displays (Qt picks the @2x/@3x file by itself).
    """
    folder = _glyph_folder()
    base = os.path.join(folder, f"{name}-v2-{color.lstrip('#')}")
    for scale, suffix in ((1, ""), (2, "@2x"), (3, "@3x")):
        path = f"{base}{suffix}.png"
        if os.path.exists(path):
            continue
        image = QImage(10 * scale, 10 * scale, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(scale, scale)
        pen = QPen(QColor(color), stroke)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(x, y) for x, y in points])
        p.end()
        image.save(path, "PNG")
    return f"{base}.png".replace(os.sep, "/")


def _arrow_icon(color: str) -> str:
    return _icon("chevron", color, [(1.5, 3.5), (5, 7), (8.5, 3.5)])


def _check_icon(color: str) -> str:
    return _icon("check", color, [(2, 5.2), (4.2, 7.3), (8, 2.8)], 1.6)


def style_sheet(t: Tokens) -> str:
    arrow = _arrow_icon(t.muted)
    check = _check_icon(t.on_accent)
    return f"""
QWidget {{ color: {t.text}; }}
QMainWindow, QDialog, QMessageBox {{ background: {t.window}; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border};
           padding: 4px 6px; border-radius: 4px; }}

QLabel#title {{ font-size: 20pt; font-weight: 600; }}
QLabel#subtitle, QLabel#muted, QLabel#cardCaption, QLabel#status {{ color: {t.muted}; }}
QLabel#cardCaption {{ font-size: 9pt; }}
QLabel#cardValue {{ font-size: 18pt; font-weight: 600; }}
QLabel#cardValueAccent {{ font-size: 18pt; font-weight: 600; color: {t.accent}; }}
QLabel#emptyTitle {{ font-size: 15pt; font-weight: 600; }}
QLabel#emptyGlyph {{ font-size: 40pt; color: {t.accent}; }}

QFrame#card, QFrame#tableCard {{
    background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; }}

QPushButton {{
    background: {t.surface}; border: 1px solid {t.border}; border-bottom-color: {t.border};
    border-radius: 6px; padding: 6px 14px; min-height: 20px; }}
QPushButton:hover {{ background: {t.surface_alt}; }}
QPushButton:pressed {{ color: {t.muted}; }}
QPushButton:disabled {{ color: {t.muted}; background: {t.surface_alt}; }}
QPushButton:focus {{ outline: none; }}
QPushButton#primary {{ background: {t.accent}; color: {t.on_accent}; border: 1px solid {t.accent};
    font-weight: 600; padding: 7px 22px; }}
QPushButton#primary:hover {{ background: {t.accent_hover}; border-color: {t.accent_hover}; }}
QPushButton#danger {{ background: {t.danger}; color: {t.on_danger}; border: 1px solid {t.danger};
    font-weight: 600; padding: 7px 18px; }}
QPushButton#danger:hover {{ background: {t.danger_hover}; border-color: {t.danger_hover}; }}
QPushButton#primary:disabled, QPushButton#danger:disabled {{
    background: {t.surface_alt}; color: {t.muted}; border-color: {t.border}; }}
QPushButton#flat {{ background: transparent; border: none; color: {t.accent}; padding: 6px 8px; }}
QPushButton#flat:hover {{ background: {t.surface_alt}; }}
QPushButton#flat:disabled {{ color: {t.muted}; }}
QPushButton#update {{ background: {t.accent}; color: {t.on_accent}; border: none; padding: 6px 12px; }}
QPushButton#update:hover {{ background: {t.accent_hover}; }}
QPushButton#segment {{ border-radius: 0; padding: 5px 14px; margin: 0; }}
QPushButton#segment[first="true"] {{ border-top-left-radius: 6px; border-bottom-left-radius: 6px; }}
QPushButton#segment[last="true"] {{ border-top-right-radius: 6px; border-bottom-right-radius: 6px; }}
QPushButton#segment:checked {{ background: {t.accent}; color: {t.on_accent}; border-color: {t.accent}; }}

QLineEdit, QComboBox {{
    background: {t.surface}; border: 1px solid {t.border}; border-bottom: 2px solid {t.border};
    border-radius: 6px; padding: 5px 8px; selection-background-color: {t.accent};
    selection-color: {t.on_accent}; }}
QLineEdit:focus, QComboBox:focus {{ border-bottom: 2px solid {t.accent}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{arrow}"); width: 10px; height: 10px; }}
QComboBox QAbstractItemView {{ background: {t.surface}; border: 1px solid {t.border};
    selection-background-color: {t.selection}; selection-color: {t.text}; outline: none; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator, QTableView::indicator {{ width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid {t.muted}; background: {t.surface_alt}; }}
QCheckBox::indicator:hover, QTableView::indicator:hover {{ border-color: {t.text}; }}
QCheckBox::indicator:checked, QTableView::indicator:checked {{
    background: {t.accent}; border-color: {t.accent}; image: url("{check}"); }}

QTableView {{ background: {t.surface}; border: none; border-radius: 8px;
    selection-background-color: {t.selection}; selection-color: {t.text};
    gridline-color: transparent; outline: none; }}
QTableView::item {{ border-bottom: 1px solid {t.surface_alt}; padding-left: 4px; }}
QTableView::item:hover {{ background: {t.surface_alt}; }}
QTableView::item:selected {{ background: {t.selection}; }}
QHeaderView {{ background: {t.surface}; border: none; border-top-left-radius: 8px;
    border-top-right-radius: 8px; }}
QHeaderView::section {{ background: {t.surface}; color: {t.muted}; border: none;
    border-bottom: 1px solid {t.border}; padding: 8px 18px 8px 6px; font-weight: 600; }}
QTableCornerButton::section {{ background: {t.surface}; border: none; }}

QProgressBar {{ background: {t.surface_alt}; border: none; border-radius: 2px; max-height: 4px; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 2px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.border}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {t.muted}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t.border}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.surface_alt}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 8px; }}
"""


def _palette(t: Tokens) -> QPalette:
    p = QPalette()
    p.setColor(QPalette.Window, QColor(t.window))
    p.setColor(QPalette.WindowText, QColor(t.text))
    p.setColor(QPalette.Base, QColor(t.surface))
    p.setColor(QPalette.AlternateBase, QColor(t.surface_alt))
    p.setColor(QPalette.Text, QColor(t.text))
    p.setColor(QPalette.Button, QColor(t.surface))
    p.setColor(QPalette.ButtonText, QColor(t.text))
    p.setColor(QPalette.Highlight, QColor(t.accent))
    p.setColor(QPalette.HighlightedText, QColor(t.on_accent))
    p.setColor(QPalette.PlaceholderText, QColor(t.muted))
    p.setColor(QPalette.ToolTipBase, QColor(t.surface))
    p.setColor(QPalette.ToolTipText, QColor(t.text))
    p.setColor(QPalette.Link, QColor(t.accent))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(t.muted))
    return p


def apply(app: QApplication, dark=None) -> Tokens:
    """Style the whole app for the system theme (or the given one); returns the tokens."""
    # Drop our earlier palette so the system accent can be read again.
    app.setPalette(QPalette())
    tokens = make_tokens(app, dark)
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setFont(_ui_font())
    app.setPalette(_palette(tokens))
    app.setStyleSheet(style_sheet(tokens))
    return tokens


def set_dark_title_bar(widget, dark: bool) -> None:
    """Match the Windows title bar to the theme (Windows 10 2004+ / 11)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        value = ctypes.c_int(1 if dark else 0)
        hwnd = int(widget.winId())
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old id)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass
