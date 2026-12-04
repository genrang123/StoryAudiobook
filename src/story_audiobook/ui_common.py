from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QTableWidget, QTableWidgetItem, QWidget

__all__ = ['_ask', '_info', '_sample_text', '_set_table_row', '_table_item', '_warn']


_SAMPLES = {
    "vi": "Xin chào, đây là câu mẫu để kiểm tra giọng đọc.",
    "zh": "你好，这是用于检查朗读声音的示例句子。",
}


def _set_table_row(table: QTableWidget, row: int, values: tuple[str, ...]) -> None:
    for col, value in enumerate(values):
        item = table.item(row, col)
        if item is None:
            table.setItem(row, col, QTableWidgetItem(value))
        elif item.text() != value:
            item.setText(value)


def _table_item(table: QTableWidget, row: int, column: int) -> QTableWidgetItem:
    item = table.item(row, column)
    assert item is not None
    return item


def _notice(parent: QWidget, text: str, icon: QMessageBox.Icon) -> None:
    box = QMessageBox(icon, "StoryAudiobook", text, QMessageBox.StandardButton.Ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.button(QMessageBox.StandardButton.Ok).setText("Đóng")
    box.exec()


def _info(parent: QWidget, text: str) -> None:
    _notice(parent, text, QMessageBox.Icon.Information)


def _warn(parent: QWidget, text: str) -> None:
    _notice(parent, text, QMessageBox.Icon.Warning)


def _ask(parent: QWidget, text: str) -> bool:
    box = QMessageBox(
        QMessageBox.Icon.Question, "StoryAudiobook", text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent,
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.button(QMessageBox.StandardButton.Yes).setText("Có")
    box.button(QMessageBox.StandardButton.No).setText("Không")
    box.setDefaultButton(QMessageBox.StandardButton.No)
    box.setEscapeButton(QMessageBox.StandardButton.No)
    return box.exec() == QMessageBox.StandardButton.Yes


def _sample_text(language: str) -> str:
    base = language.strip().lower().replace("_", "-").split("-")[0]
    return _SAMPLES.get(base, "Hello, this is a sample sentence for the voice.")
