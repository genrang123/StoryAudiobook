"""Chapter split/merge editor shown before analysis starts."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import PlainTextEdit, PushButton

from .importers import DraftChapter
from .ui_common import _warn


class ChapterDialog(QDialog):
    """Edit chapter titles and inclusion before analysis starts."""

    def __init__(self, chapters: list[DraftChapter], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Chia chương")
        self.resize(780, 560)
        self.table = QTableWidget(len(chapters), 3)
        self.table.setHorizontalHeaderLabels(["Giữ", "Tiêu đề", "Ký tự"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.preview = PlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText("Chọn một dòng để xem nguyên văn.")
        edit_row = QHBoxLayout()
        self.split_btn = PushButton("Tách tại vị trí con trỏ")
        self.merge_next_btn = PushButton("Gộp với phần dưới")
        self.split_btn.clicked.connect(self._split_at_cursor)
        self.merge_next_btn.clicked.connect(self._merge_next)
        edit_row.addWidget(self.split_btn)
        edit_row.addWidget(self.merge_next_btn)
        edit_row.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Bỏ chọn phần không đọc. Sửa tiêu đề, tách hoặc gộp trước khi phân tích."))
        layout.addLayout(edit_row)
        layout.addWidget(splitter, 1)
        layout.addWidget(buttons)
        self._rebuild_rows(chapters)
        self.table.currentCellChanged.connect(self._show_preview)

    def _rebuild_rows(self, chapters: list[DraftChapter], select_row: int = 0) -> None:
        self._texts = [chapter.text for chapter in chapters]
        self.table.setRowCount(len(chapters))
        for row, chapter in enumerate(chapters):
            keep = QTableWidgetItem()
            keep.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                          | Qt.ItemFlag.ItemIsSelectable)
            keep.setCheckState(Qt.CheckState.Checked if chapter.included else Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, keep)
            self.table.setItem(row, 1, QTableWidgetItem(chapter.title))
            count = QTableWidgetItem(f"{len(chapter.text):,}".replace(",", "."))
            count.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.table.setItem(row, 2, count)
        if chapters:
            row = max(0, min(select_row, len(chapters) - 1))
            self.table.setCurrentCell(row, 1)
            self._show_preview(row)

    def _split_at_cursor(self) -> None:
        row = self.table.currentRow()
        if not (0 <= row < len(self._texts)):
            return
        full = self._texts[row]
        preview_text = self.preview.toPlainText()
        u16_pos = self.preview.textCursor().position()
        if len(full) > len(preview_text) and u16_pos >= len(preview_text.encode("utf-16-le")) // 2:
            _warn(self, "Đoạn quá dài so với khung xem trước; chỉ tách được trong phần đang hiển thị.")
            return
        pos = len(preview_text.encode("utf-16-le")[: u16_pos * 2].decode("utf-16-le"))
        first, second = full[:pos].rstrip(), full[pos:].lstrip()
        if not first or not second:
            _warn(self, "Đặt con trỏ vào giữa nội dung chương để tách.")
            return
        chapters = self.values()
        cur = chapters[row]
        chapters[row : row + 1] = [
            DraftChapter(f"{cur.title} (1)", first, cur.included),
            DraftChapter(f"{cur.title} (2)", second, cur.included),
        ]
        self._rebuild_rows(chapters, row + 1)

    def _merge_next(self) -> None:
        row = self.table.currentRow()
        chapters = self.values()
        if not (0 <= row < len(chapters) - 1):
            return
        cur, nxt = chapters[row], chapters[row + 1]
        chapters[row : row + 2] = [
            DraftChapter(cur.title, f"{cur.text}\n\n{nxt.text}", cur.included or nxt.included)
        ]
        self._rebuild_rows(chapters, row)

    def _show_preview(self, row: int, *_args: int) -> None:
        if 0 <= row < len(self._texts):
            self.preview.setPlainText(self._texts[row][:20000])

    def values(self) -> list[DraftChapter]:
        chapters: list[DraftChapter] = []
        for row, text in enumerate(self._texts):
            keep = self.table.item(row, 0)
            title = self.table.item(row, 1)
            if keep is None or title is None:
                continue
            chapters.append(DraftChapter(
                title=title.text().strip() or f"Phần {row + 1}", text=text,
                included=keep.checkState() == Qt.CheckState.Checked,
            ))
        return chapters

    def accept(self) -> None:
        chapters = self.values()
        if not any(chapter.included and chapter.text.strip() for chapter in chapters):
            _warn(self, "Cần ít nhất một phần có nội dung được chọn.")
            return
        super().accept()
