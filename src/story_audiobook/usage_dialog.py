from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QTableWidgetItem, QVBoxLayout, QWidget,
)
from qfluentwidgets import TableWidget

from .design import apply_design, filter_table, heading, search_field, style_table
from .token_usage import usage_rows


_LABELS = {'analyze': 'Phân tích cũ', 'scene': 'Xét người nói theo cảnh cũ', 'translate': 'Dịch cũ',
           'script': 'Dịch và phân đoạn', 'reconcile': 'Đối chiếu nhân vật',
           'voice': 'AI chọn giọng', 'voice_design': 'AI thiết kế giọng OmniVoice', 'address': 'Đề xuất xưng hô',
           'probe': 'Thử kết nối', 'other': 'Khác', 'legacy': 'Chưa phân loại (bản cũ)'}


def _number(value: int) -> str:
    return f'{value:,}'.replace(',', '.')


class UsageDialog(QDialog):
    def __init__(self, path: Path, parent: QWidget):
        super().__init__(parent)
        apply_design()
        self.path = path
        self.setWindowTitle('Thống kê token')
        self.resize(780, 460)
        self.setMinimumSize(600, 340)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(heading(
            'Thống kê token',
            'Toàn thư viện · Xếp theo tổng token vào và ra mà máy chủ đã báo. '
            'Mỗi lần gửi lại tính là một yêu cầu. Không tính TTS cục bộ.',
        ))

        toolbar = QHBoxLayout()
        toolbar.setSpacing(12)
        self.filter_edit = search_field('Lọc theo loại yêu cầu…', self)
        self.filter_edit.setAccessibleName('Lọc thống kê token')
        self.filter_edit.textChanged.connect(self._apply_filter)
        toolbar.addWidget(self.filter_edit, 1)

        self.summary = QLabel()
        self.summary.setObjectName('designMutedHint')
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.summary.hide()
        toolbar.addWidget(self.summary)
        layout.addLayout(toolbar)

        self.table = TableWidget()
        self.table.setColumnCount(6)
        self.table.setAccessibleName('Token theo loại yêu cầu')
        self.table.setHorizontalHeaderLabels(['Loại yêu cầu', 'Yêu cầu', 'Vào', 'Ra', 'Tổng', 'Lượt thiếu số liệu'])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        style_table(self.table)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(180)
        layout.addWidget(self.table, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('Đóng')
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def _apply_filter(self, query: str) -> None:
        if self.table.rowCount() == 0:
            return
        visible = filter_table(self.table, query)
        if visible == 0:
            self.status.setText('Không có loại yêu cầu nào khớp bộ lọc.')
            self.status.setVisible(True)
        else:
            self.status.setText('')
            self.status.setVisible(False)

    def refresh(self) -> None:
        try:
            rows = usage_rows(self.path)
        except (OSError, sqlite3.Error):
            self.table.setRowCount(0)
            self.summary.setText('')
            self.summary.hide()
            self.status.setText('Không đọc được thống kê token. Hãy đóng rồi mở lại bảng này.')
            self.status.show()
            return
        self.table.setRowCount(len(rows))
        total_in = 0
        total_out = 0
        total_missing = 0
        for index, row in enumerate(rows):
            total_in += row.incoming
            total_out += row.outgoing
            total_missing += row.missing
            values = (_LABELS.get(row.kind, row.kind), '—' if row.requests is None else _number(row.requests),
                      _number(row.incoming), _number(row.outgoing), _number(row.incoming + row.outgoing),
                      _number(row.missing))
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if col:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(index, col, item)
        if rows:
            summary = f'Tổng: {_number(total_in + total_out)} token (vào {_number(total_in)} · ra {_number(total_out)})'
            if total_missing:
                summary += f' · thiếu {_number(total_missing)}'
            self.summary.setText(summary)
            self.summary.show()
            self.status.setText('')
            self.status.setVisible(False)
            self._apply_filter(self.filter_edit.text())
        else:
            self.summary.setText('')
            self.summary.hide()
            self.status.setText('Chưa có số liệu token.')
            self.status.setVisible(True)
