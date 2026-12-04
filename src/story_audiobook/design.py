"""Shared warm audiobook studio tokens and native Qt helpers."""

from __future__ import annotations
from collections.abc import Sequence
from typing import TypeVar

from PySide6.QtCore import Qt, QTranslator
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QSizePolicy,
    QTableView,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import LineEdit, Theme, setTheme, setThemeColor


class _VietnameseControls(QTranslator):
    def isEmpty(self) -> bool:
        return False

    def translate(self, context: str, sourceText: str, disambiguation: str | None = None, n: int = -1) -> str:
        if context in {'QDialogButtonBox', 'QPlatformTheme', 'QMessageBox', 'QInputDialog'}:
            return {'OK': 'Xác nhận', '&OK': 'Xác nhận', 'Cancel': 'Hủy', '&Cancel': 'Hủy',
                    'Yes': 'Đồng ý', '&Yes': 'Đồng ý', 'No': 'Không', '&No': 'Không',
                    'Close': 'Đóng', '&Close': 'Đóng'}.get(sourceText, '')
        return ''


_translator: _VietnameseControls | None = None

BG = "#142322"
SIDEBAR = "#192B29"
SURFACE = "#203430"
BORDER = "#425650"
TEXT = "#F1E9D8"
MUTED = "#B7C5B9"
ACCENT = "#D6AF6A"
ACCENT_HOVER = "#E8C88B"
WARNING = "#E5BC76"
SUCCESS = "#9BCDAA"
ERROR = "#F1A398"
DISABLED_TEXT = "#8A9C90"
DISABLED_BG = "#1B2B28"
DISABLED_BORDER = "#344640"
HOVER_BG = "#2C433B"
SELECTION_BG = "#3D5040"

FONT_FAMILY = "Segoe UI"
FONT_SIZE = 13
ROW_HEIGHT = 34
CONTROL_HEIGHT = 34

_APPLIED_PROP = "_story_audiobook_design_applied"
_TableT = TypeVar("_TableT", bound=QTableView)

_GLOBAL_QSS = f"""
QMainWindow, QDialog, QMessageBox {{
    background-color: {BG};
    color: {TEXT};
}}
QLabel {{
    color: {TEXT};
    background-color: transparent;
}}
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled, QGroupBox:disabled {{
    color: {DISABLED_TEXT};
}}
QCheckBox, QRadioButton {{
    color: {TEXT};
    background-color: transparent;
    spacing: 6px;
}}
QLabel#designHeadingTitle {{
    color: {TEXT};
    font-size: 20px;
    font-weight: 600;
}}
QLabel#designHeadingDescription {{
    color: {MUTED};
    font-size: {FONT_SIZE}px;
}}
QLabel#designMutedHint {{
    color: {MUTED};
}}
QLabel#designStatusError {{
    color: {ERROR};
}}
QWidget#studioSidebar {{
    background-color: {SIDEBAR};
    border: 1px solid {BORDER};
}}
QWidget#studioPipeline {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
}}
QListWidget#workspaceNav {{
    background-color: transparent;
    border: none;
    max-height: 164px;
    padding: 2px;
    outline: 0;
}}
QListWidget#workspaceNav::item {{
    min-height: 28px;
    padding: 4px 10px;
    border-radius: 6px;
    color: {MUTED};
}}
QListWidget#workspaceNav::item:hover {{
    background-color: {HOVER_BG};
    color: {TEXT};
}}
QListWidget#workspaceNav::item:selected {{
    background-color: {SELECTION_BG};
    color: {TEXT};
    border: 1px solid {ACCENT_HOVER};
}}
QStatusBar {{
    background-color: {SIDEBAR};
    color: {MUTED};
    border-top: 1px solid {BORDER};
    min-height: 30px;
}}
QStatusBar::item {{
    border: none;
}}
QStatusBar QToolButton, QStatusBar QPushButton {{
    min-height: 18px;
    max-height: 18px;
    padding: 2px 8px;
}}
QMenuBar {{
    background-color: {SIDEBAR};
    color: {TEXT};
    border-bottom: 1px solid {BORDER};
}}
QMenuBar::item {{
    padding: 6px 10px;
    background: transparent;
    border-radius: 4px;
}}
QMenuBar::item:selected {{
    background-color: {HOVER_BG};
}}
QMenu {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 14px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {SELECTION_BG};
    color: {TEXT};
}}
QMenu::item:disabled {{
    color: {DISABLED_TEXT};
}}
QMenu::separator {{
    height: 1px;
    background-color: {BORDER};
    margin: 4px 8px;
}}
QComboBox {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px 10px;
    min-height: 26px;
}}
QComboBox:hover {{
    border-color: {MUTED};
}}
QComboBox:focus {{
    border-color: {ACCENT_HOVER};
}}
QComboBox:disabled {{
    background-color: {DISABLED_BG};
    color: {DISABLED_TEXT};
    border-color: {DISABLED_BORDER};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {SELECTION_BG};
    selection-color: {TEXT};
    outline: 0;
}}
QComboBox QAbstractItemView::item {{
    min-height: 30px;
    padding: 4px 8px;
}}
QComboBox QAbstractItemView::item:hover {{
    background-color: {HOVER_BG};
}}
QComboBox QAbstractItemView::item:selected {{
    background-color: {SELECTION_BG};
    color: {TEXT};
}}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    selection-background-color: {SELECTION_BG};
    selection-color: {TEXT};
}}
QLineEdit, QSpinBox, QDoubleSpinBox {{
    min-height: 26px;
    padding: 3px 8px;
}}
QPlainTextEdit, QTextEdit {{
    padding: 6px 8px;
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {ACCENT_HOVER};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: {DISABLED_BG};
    color: {DISABLED_TEXT};
    border-color: {DISABLED_BORDER};
}}
QLineEdit[readOnly="true"], QPlainTextEdit[readOnly="true"], QTextEdit[readOnly="true"] {{
    background-color: {SIDEBAR};
    color: {TEXT};
}}
QPushButton, QToolButton {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 4px 12px;
    min-height: 26px;
}}
QPushButton:hover, QToolButton:hover {{
    background-color: {HOVER_BG};
    border-color: {MUTED};
}}
QPushButton:pressed, QToolButton:pressed {{
    background-color: {SIDEBAR};
}}
QPushButton:focus, QToolButton:focus {{
    border: 2px solid {ACCENT_HOVER};
    padding: 3px 11px;
}}
QPushButton:disabled, QToolButton:disabled {{
    background-color: {DISABLED_BG};
    color: {DISABLED_TEXT};
    border-color: {DISABLED_BORDER};
}}
QPushButton#dangerButton {{
    background-color: #342C27;
    color: {ERROR};
    border: 1px solid #906457;
}}
QPushButton#dangerButton:hover {{
    background-color: #46332C;
    border-color: {ERROR};
}}
QPushButton#dangerButton:focus {{
    border-color: {ERROR};
}}
QPushButton#dangerButton:disabled {{
    background-color: {DISABLED_BG};
    color: {DISABLED_TEXT};
    border-color: {DISABLED_BORDER};
}}
QDialogButtonBox QPushButton, QMessageBox QPushButton {{
    min-width: 78px;
    padding: 4px 14px;
}}
QTableView, QTreeView, QListView {{
    background-color: {SIDEBAR};
    alternate-background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    gridline-color: {BORDER};
    selection-background-color: {SELECTION_BG};
    selection-color: {TEXT};
    outline: 0;
}}
QTableView:focus, QTreeView:focus, QListView:focus {{
    border-color: {ACCENT_HOVER};
}}
QTableView:disabled, QTreeView:disabled, QListView:disabled {{
    background-color: {DISABLED_BG};
    color: {DISABLED_TEXT};
    border-color: {DISABLED_BORDER};
}}
QTableView::item, QTreeView::item, QListView::item {{
    padding: 4px 8px;
}}
QListView::item {{
    min-height: 28px;
}}
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover {{
    background-color: {HOVER_BG};
}}
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected {{
    background-color: {SELECTION_BG};
    color: {TEXT};
}}
QHeaderView {{
    background-color: {SURFACE};
    border: none;
}}
QHeaderView::section {{
    background-color: {SURFACE};
    color: {MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    border-right: 1px solid {BORDER};
    padding: 6px 8px;
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: {SURFACE};
    border: none;
    border-bottom: 1px solid {BORDER};
}}
QGroupBox {{
    background-color: {SIDEBAR};
    border: 1px solid {BORDER};
    border-radius: 8px;
    margin-top: 12px;
    padding: 14px 12px 12px 12px;
    color: {TEXT};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    color: {MUTED};
    font-weight: 600;
}}
QTabWidget::pane {{
    background-color: {BG};
    border: 1px solid {BORDER};
    border-radius: 6px;
    top: -1px;
}}
QTabBar::tab {{
    background-color: {SIDEBAR};
    color: {MUTED};
    border: 1px solid {BORDER};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 12px;
    margin-right: 2px;
}}
QTabBar::tab:hover {{
    background-color: {HOVER_BG};
    color: {TEXT};
}}
QTabBar::tab:selected {{
    background-color: {SELECTION_BG};
    color: {TEXT};
    border: 1px solid {ACCENT};
}}
QTabBar::tab:disabled {{
    color: {DISABLED_TEXT};
    background-color: {DISABLED_BG};
}}
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QSplitter::handle {{
    background-color: {BORDER};
}}
QSplitter::handle:horizontal {{
    width: 2px;
}}
QSplitter::handle:vertical {{
    height: 2px;
}}
QSplitter::handle:hover {{
    background-color: {ACCENT_HOVER};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background-color: {BORDER};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {MUTED};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background-color: {BORDER};
    border-radius: 4px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background-color: {MUTED};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    background: none;
    border: none;
    width: 0px;
    height: 0px;
}}

QScrollBar::add-page, QScrollBar::sub-page {{
    background: none;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QWidget#audioTransport {{
    background-color: {SIDEBAR};
    border-top: 1px solid {BORDER};
}}
QLabel#audioTitle {{
    font-size: 14px;
    font-weight: 600;
}}
QLabel#audioTime {{
    color: {MUTED};
}}
QSlider::groove:horizontal {{
    height: 4px;
    background-color: {BORDER};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background-color: {ACCENT};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background-color: {TEXT};
    border: 1px solid {TEXT};
    width: 12px;
    margin: -5px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}
QSlider::handle:horizontal:disabled, QSlider::sub-page:horizontal:disabled {{
    background-color: {DISABLED_TEXT};
    border-color: {DISABLED_TEXT};
}}
QToolTip {{
    background-color: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    padding: 5px 8px;
    border-radius: 4px;
}}
"""


def _dark_palette() -> QPalette:
    palette = QPalette()
    active_roles = {
        QPalette.ColorRole.Window: BG,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: SURFACE,
        QPalette.ColorRole.AlternateBase: SIDEBAR,
        QPalette.ColorRole.ToolTipBase: SURFACE,
        QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.Button: SURFACE,
        QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Highlight: ACCENT,
        QPalette.ColorRole.HighlightedText: BG,
        QPalette.ColorRole.Link: ACCENT_HOVER,
        QPalette.ColorRole.PlaceholderText: MUTED,
        QPalette.ColorRole.Mid: BORDER,
        QPalette.ColorRole.Dark: SIDEBAR,
        QPalette.ColorRole.Shadow: "#0B1715",
    }
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        for role, color in active_roles.items():
            palette.setColor(group, role, QColor(color))
    disabled_roles = {
        QPalette.ColorRole.Window: BG,
        QPalette.ColorRole.WindowText: DISABLED_TEXT,
        QPalette.ColorRole.Base: DISABLED_BG,
        QPalette.ColorRole.AlternateBase: DISABLED_BG,
        QPalette.ColorRole.Text: DISABLED_TEXT,
        QPalette.ColorRole.Button: DISABLED_BG,
        QPalette.ColorRole.ButtonText: DISABLED_TEXT,
        QPalette.ColorRole.PlaceholderText: DISABLED_TEXT,
        QPalette.ColorRole.Mid: DISABLED_BORDER,
        QPalette.ColorRole.Highlight: SELECTION_BG,
        QPalette.ColorRole.HighlightedText: DISABLED_TEXT,
    }
    for role, color in disabled_roles.items():
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(color))
    return palette


def apply_design(app: QApplication | None = None) -> None:
    """Apply the shared dark palette, tokens, and compact QSS once per QApplication."""
    target = app if app is not None else QApplication.instance()
    if not isinstance(target, QApplication):
        return
    if target.property(_APPLIED_PROP):
        return
    global _translator
    _translator = _VietnameseControls(target)
    target.installTranslator(_translator)
    target.setProperty(_APPLIED_PROP, True)
    setTheme(Theme.DARK)
    setThemeColor(ACCENT)
    font = QFont(FONT_FAMILY)
    font.setPixelSize(FONT_SIZE)
    target.setFont(font)
    target.setPalette(_dark_palette())
    target.setStyleSheet(_GLOBAL_QSS)


def style_table(table: _TableT, editable: bool = False) -> _TableT:
    """Apply compact row density and dark table defaults without altering resize policies."""
    table.setSortingEnabled(False)
    table.verticalHeader().hide()
    table.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
    table.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    table.horizontalHeader().setHighlightSections(False)
    table.setShowGrid(False)
    table.setAlternatingRowColors(False)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    if editable:
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
    return table


def search_field(placeholder: str, parent: QWidget | None = None) -> LineEdit:
    """Create a compact filter/search field with clear button and accessible name."""
    field = LineEdit(parent)
    field.setPlaceholderText(placeholder)
    field.setAccessibleName(placeholder)
    field.setClearButtonEnabled(True)
    field.setFixedHeight(CONTROL_HEIGHT)
    return field


def heading(title: str, description: str = "") -> QWidget:
    """Build a readable section heading with an optional wrapped description."""
    container = QWidget()
    container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)

    title_lbl = QLabel(title)
    title_lbl.setObjectName("designHeadingTitle")
    title_lbl.setTextFormat(Qt.TextFormat.PlainText)
    title_lbl.setWordWrap(True)
    layout.addWidget(title_lbl)

    if description:
        desc_lbl = QLabel(description)
        desc_lbl.setObjectName("designHeadingDescription")
        desc_lbl.setTextFormat(Qt.TextFormat.PlainText)
        desc_lbl.setWordWrap(True)
        layout.addWidget(desc_lbl)
    return container


def filter_table(table: QTableWidget, text: str, columns: Sequence[int] | None = None) -> int:
    """Filter table rows by casefolded item text via row hidden state without sorting."""
    needle = text.strip().casefold()
    col_count = table.columnCount()
    target_cols = (
        range(col_count)
        if columns is None
        else [col for col in columns if 0 <= col < col_count]
    )
    visible = 0
    for row in range(table.rowCount()):
        if not needle:
            match = True
        else:
            match = False
            for col in target_cols:
                item = table.item(row, col)
                if item is not None and needle in item.text().casefold():
                    match = True
                    break
        table.setRowHidden(row, not match)
        if match:
            visible += 1
    return visible
