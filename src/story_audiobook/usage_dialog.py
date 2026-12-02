from pathlib import Path
import sqlite3

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)
from qfluentwidgets import TableWidget

from .design import apply_design, filter_table, heading, search_field, style_table
from .token_usage import RequestUsageRow, request_usage_rows, usage_rows


_LABELS = {'analyze': 'Phân tích cũ', 'scene': 'Xét người nói theo cảnh cũ', 'translate': 'Dịch cũ',
           'prescan': 'Pre-scan toàn tập',
           'script': 'Phân đoạn / kịch bản cũ', 'script_translation': 'Dịch theo phân đoạn',
           'reconcile': 'Đối chiếu nhân vật',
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
        self.resize(1060, 620)
        self.setMinimumSize(700, 420)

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
        self.filter_edit = search_field('Lọc loại yêu cầu, chương, model hoặc mã request…', self)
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
        self.tabs = QTabWidget()
        self.tabs.addTab(self.table, 'Theo loại yêu cầu')
        self.requests = TableWidget()
        self.requests.setColumnCount(10)
        self.requests.setAccessibleName('Các request tốn token nhất')
        self.requests.setHorizontalHeaderLabels([
            'Thời gian UTC', 'Loại yêu cầu', 'Chương', 'Lượt', 'Model',
            'Vào', 'Ra', 'Tổng', 'Thời gian (s)', 'Request ID',
        ])
        self.requests.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.requests.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.requests.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        style_table(self.requests)
        self.requests.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.requests.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.requests.itemSelectionChanged.connect(self._request_details)
        self.tabs.addTab(self.requests, '100 request tốn token nhất')
        self.tabs.currentChanged.connect(lambda: self._apply_filter(self.filter_edit.text()))
        layout.addWidget(self.tabs, 1)
        self.details = QLabel()
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setWordWrap(True)
        self.details.hide()
        layout.addWidget(self.details)
        self._requests: list[RequestUsageRow] = []

        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText('Đóng')
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def _apply_filter(self, query: str) -> None:
        table = self.requests if self.tabs.currentIndex() == 1 else self.table
        self.details.setVisible(table is self.requests and bool(self.requests.selectedItems()))
        if table.rowCount() == 0:
            self.status.setText('Chưa có số liệu từng request.' if table is self.requests else 'Chưa có số liệu token.')
            self.status.show()
            return
        visible = filter_table(table, query)
        if table is self.requests:
            row = self.requests.currentRow()
            self.details.setVisible(row >= 0 and not self.requests.isRowHidden(row))
        self.status.setText('Không có yêu cầu nào khớp bộ lọc.' if not visible else '')
        self.status.setVisible(not visible)

    def _request_details(self) -> None:
        index = self.requests.currentRow()
        if not 0 <= index < len(self._requests):
            self.details.hide()
            return
        row = self._requests[index]
        labels = {'prepare': 'Chuẩn bị', 'connect': 'Kết nối / TLS', 'send': 'Gửi',
                  'headers': 'Chờ header', 'first_token': 'Token đầu từ lúc bắt đầu',
                  'receive': 'Nhận', 'decode': 'Đọc JSON / schema', 'total': 'Tổng request'}
        steps = ' · '.join(f'{label}: {row.timings[key] / 1000:.3f}s'
                           for key, label in labels.items() if key in row.timings)
        reasoning = '—' if row.reasoning_tokens is None else _number(row.reasoning_tokens)
        cached = '—' if row.cached_tokens is None else _number(row.cached_tokens)
        sent = 'Đã bắt đầu gửi' if row.sent is True else 'Chưa gửi' if row.sent is False else 'Không có số liệu gửi'
        self.details.setText(
            f'Request: {row.request_id or "—"} · Máy chủ: {row.host or "—"} · Vị trí: {row.unit if row.unit is not None else "—"}\n'
            f'{sent}. Trạng thái này không xác nhận máy chủ đã xử lý hoặc tính phí.\n'
            f'Token suy luận: {reasoning} · Token đầu vào cache: {cached}. '
            'Đây là phần nằm trong token vào/ra, không cộng thêm.\n'
            f'{steps or "Chưa có số đo thời gian cho request này."}\n'
            'Token đầu tính từ lúc bắt đầu, có thể gồm suy luận. Các mốc không cộng trực tiếp với nhau. '
            'Dấu — là máy chủ không báo hoặc bản cũ chưa đo.'
        )
        self.details.setVisible(self.tabs.currentIndex() == 1)

    def _refresh_requests(self, rows: list[RequestUsageRow]) -> None:
        self.requests.clearSelection()
        self._requests = rows
        self.requests.setRowCount(len(rows))
        operations = {'generate': 'Tạo mới', 'json_repair': 'Sửa JSON', 'field_repair': 'Sửa trường / ID'}
        for index, row in enumerate(rows):
            known_total = (row.incoming or 0) + (row.outgoing or 0)
            total = _number(known_total) + (' + ?' if row.missing else '')
            operation = row.operation or '—'
            values = (row.recorded_at, _LABELS.get(row.kind, row.kind),
                      '—' if row.chapter is None else str(row.chapter),
                      operations.get(operation, operation), row.model or '—',
                      '—' if row.incoming is None else _number(row.incoming),
                      '—' if row.outgoing is None else _number(row.outgoing), total,
                      '—' if 'total' not in row.timings else f'{row.timings["total"] / 1000:.3f}',
                      row.request_id or '—')
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                if 5 <= col <= 8:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.requests.setItem(index, col, item)
        if rows:
            self.requests.selectRow(0)
        else:
            self.details.hide()

    def refresh(self) -> None:
        try:
            rows = usage_rows(self.path)
            requests = request_usage_rows(self.path)
        except (OSError, sqlite3.Error):
            self.table.setRowCount(0)
            self.requests.setRowCount(0)
            self._requests = []
            self.details.hide()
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
        self._refresh_requests(requests)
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
