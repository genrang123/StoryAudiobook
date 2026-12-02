from enum import Enum
from typing import overload

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QWidget,
)


class Theme(Enum):
    LIGHT = "Light"
    DARK = "Dark"
    AUTO = "Auto"


class FluentIconBase:
    def path(self, theme: Theme = Theme.AUTO) -> str: ...
    def icon(
        self,
        theme: Theme = Theme.AUTO,
        color: QColor | Qt.GlobalColor | str | None = None,
    ) -> QIcon: ...


class FluentIcon(FluentIconBase, Enum):
    MORE = 'More'


def setFont(
    widget: QWidget,
    fontSize: int = 14,
    weight: QFont.Weight = QFont.Weight.Normal,
) -> None: ...
def setTheme(theme: Theme, save: bool = False, lazy: bool = False) -> None: ...
def setThemeColor(
    color: QColor | Qt.GlobalColor | str,
    save: bool = False,
    lazy: bool = False,
) -> None: ...
def themeColor() -> QColor: ...


class BodyLabel(QLabel): ...
class StrongBodyLabel(QLabel): ...
class CheckBox(QCheckBox): ...


class LineEdit(QLineEdit):
    def __init__(self, parent: QWidget | None = None) -> None: ...


class PlainTextEdit(QPlainTextEdit):
    def __init__(self, parent: QWidget | None = None) -> None: ...


class PushButton(QPushButton):
    @overload
    def __init__(self, parent: QWidget | None = None) -> None: ...
    @overload
    def __init__(
        self,
        text: str,
        parent: QWidget | None = None,
        icon: QIcon | str | FluentIconBase | None = None,
    ) -> None: ...
    @overload
    def __init__(
        self,
        icon: QIcon | FluentIconBase,
        text: str,
        parent: QWidget | None = None,
    ) -> None: ...


class PrimaryPushButton(PushButton): ...
class ToggleButton(PushButton): ...


class ToolButton(QToolButton):
    @overload
    def __init__(self, parent: QWidget | None = None) -> None: ...
    @overload
    def __init__(
        self,
        icon: QIcon | str | FluentIconBase,
        parent: QWidget | None = None,
    ) -> None: ...


class ListWidget(QListWidget):
    def setCurrentItem(
        self,
        item: QListWidgetItem,
        command: QItemSelectionModel.SelectionFlag | None = None,
    ) -> None: ...
    def setCurrentRow(
        self,
        row: int,
        command: QItemSelectionModel.SelectionFlag | None = None,
    ) -> None: ...


class TableWidget(QTableWidget):
    def __init__(self, parent: QWidget | None = None) -> None: ...
    def setCurrentCell(
        self,
        row: int,
        column: int,
        command: QItemSelectionModel.SelectionFlag | None = None,
    ) -> None: ...
    def setCurrentItem(
        self,
        item: QTableWidgetItem,
        command: QItemSelectionModel.SelectionFlag | None = None,
    ) -> None: ...
