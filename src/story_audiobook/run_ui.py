"""Manage whole-project versions separately from processing one EPUB."""
from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout, QWidget,
)
from qfluentwidgets import ListWidget, PrimaryPushButton, PushButton

from . import project_runs
from .design import apply_design, heading
from .store import Chapter, Project




class RunDialog(QDialog):
    requested = Signal(str, int)

    def __init__(self, label: str, runs: list[project_runs.Run], can_continue: bool, parent: QWidget,
                 *, volume_label: str | None = None, can_restart: bool = True) -> None:
        super().__init__(parent)
        apply_design()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f'Phiên bản dự án · {label}')
        self.resize(720, 460)
        self.setMinimumSize(640, 400)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(heading(
            label,
            'Mỗi phiên bản chứa toàn bộ các tập. Muốn xóa bản chính, hãy đặt phiên bản khác làm bản chính trước.',
        ))

        self.rows = ListWidget()
        self.rows.setAccessibleName('Các phiên bản của toàn dự án')
        self.rows.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.rows.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.rows.setMinimumHeight(140)
        layout.addWidget(self.rows, 1)

        self.selection_hint = QLabel()
        self.selection_hint.setObjectName('designMutedHint')
        self.selection_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_hint.setWordWrap(True)
        layout.addWidget(self.selection_hint)

        self.new = PushButton('Tạo phiên bản mới…')
        self.new.setToolTip('Giữ nguyên các phiên bản cũ, bắt đầu xử lý mới cho toàn bộ tập')
        self.switch = PushButton('Mở phiên bản này…')
        self.switch.setToolTip('Mở toàn dự án ở phiên bản đang chọn, không bắt đầu xử lý')
        self.promote = PushButton('Đặt làm bản chính…')
        self.promote.setToolTip('Đặt phiên bản toàn dự án đang chọn làm bản chính')
        self.resume = PrimaryPushButton('Tiếp tục tập đang xem…')
        self.resume.setToolTip('Giữ kết quả đã có và tiếp tục riêng tập đang xem trong phiên bản đang mở')
        self.restart = PushButton('Chạy lại từ đầu tập đang xem…')
        self.restart.setObjectName('dangerButton')
        self.restart.setToolTip('Xóa kết quả của riêng tập đang xem trong phiên bản đang mở rồi chạy phase 1')
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in (self.new, self.switch, self.promote):
            actions.addWidget(button)
            button.setAutoDefault(False)
        actions.addStretch(1)
        layout.addLayout(actions)

        scope_actions = QHBoxLayout()
        for button in (self.resume, self.restart):
            scope_actions.addWidget(button)
            button.setAutoDefault(False)
        scope_actions.addStretch(1)
        layout.addLayout(scope_actions)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.remove = close.addButton('Xóa phiên bản này…', QDialogButtonBox.ButtonRole.ActionRole)
        self.remove.setObjectName('dangerButton')
        self.remove.setToolTip('Xóa vĩnh viễn toàn bộ kết quả trong phiên bản đang chọn, trừ bản chính')
        self.remove.setAutoDefault(False)
        close_btn = close.button(QDialogButtonBox.StandardButton.Close)
        close_btn.setText('Đóng')
        close_btn.setAutoDefault(False)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

        for run in runs:
            state = [s for flag, s in ((run.active, 'đang mở'), (run.main, 'bản chính')) if flag]
            self.rows.addItem(' · '.join([f'Phiên bản {run.number}', f'{run.created} UTC', *state]))
        self.resume.setVisible(can_continue and volume_label is not None)
        self.restart.setVisible(can_restart and volume_label is not None)

        def selection(row: int) -> None:
            run = runs[row] if 0 <= row < len(runs) else None
            self.switch.setEnabled(run is not None and not run.active)
            self.promote.setEnabled(run is not None and not run.main)
            self.resume.setEnabled(run is not None and run.active)
            self.restart.setEnabled(run is not None and run.active)
            self.remove.setEnabled(run is not None and len(runs) > 1 and not run.main)
            if run is None:
                self.selection_hint.setText('Chưa chọn phiên bản nào.')
                return
            parts = [f'Đang chọn phiên bản {run.number}']
            parts.append('đang mở' if run.active else 'chưa mở, cần mở trước khi tiếp tục')
            parts.append('bản chính (không thể xóa trực tiếp)' if run.main else 'bản thử')
            self.selection_hint.setText(' · '.join(parts))
            if volume_label is not None:
                self.selection_hint.setText(self.selection_hint.text() + f'\nTiếp tục / chạy lại chỉ áp dụng cho {volume_label}.')

        self.rows.currentRowChanged.connect(selection)
        if runs:
            self.rows.setCurrentRow(next((i for i, run in enumerate(runs) if run.active), 0))
        else:
            selection(-1)

        def confirm(action: str) -> None:
            row = self.rows.currentRow()
            if not (0 <= row < len(runs)):
                return
            run = runs[row]
            if action == 'switch':
                self.accept()
                self.requested.emit(action, run.number)
                return
            prompt = {
                'new': (f'Tạo và mở phiên bản mới của toàn dự án {label}?\n\n'
                        'Giữ tất cả EPUB/PDF và bản nguồn đã sửa, cấu hình và quyền máy chủ. '
                        'Mọi tập bắt đầu lại, không mang theo phân tích, bản dịch, registry nhân vật hay giọng từ phiên bản cũ. '
                        'Các phiên bản cũ và bản chính được giữ nguyên. Không gọi API hay tự chạy xử lý.'),
                'main': f'Đặt phiên bản {run.number} làm bản chính của toàn dự án {label}? Phiên bản đang mở không đổi.',
                'resume': (f'Tiếp tục {volume_label} trong phiên bản {run.number}? '
                           'Giữ kết quả đã có, chỉ xử lý tập này. Yêu cầu API có thể tính phí.'),
                'restart': (f'Chạy lại từ đầu {volume_label} trong phiên bản {run.number}?\n\n'
                            'Xóa toàn bộ kết quả xử lý của tập này, kể cả bản dịch và phân vai sửa tay, MP3, '
                            'trạng thái duyệt và các mục registry phát sinh từ tập này. Giữ nguồn EPUB/PDF và bản nguồn đã sửa. '
                            'Kết quả các tập khác và các phiên bản khác được giữ nguyên. '
                            'Sau khi xác nhận, app chạy phase 1 cho riêng tập này. Yêu cầu API có thể tính phí lại.'),
                'delete': ((f'Xóa vĩnh viễn phiên bản {run.number} của toàn dự án {label}?\n\n'
                            'Bản dịch kể cả sửa tay, phân tích, registry và MP3 của mọi tập trong phiên bản này sẽ bị xóa. '
                            'Các bản sao nguồn EPUB/PDF riêng của phiên bản này cũng bị xóa. '
                            if run.number > 1 else
                            f'Ẩn phiên bản gốc của toàn dự án {label} khỏi danh sách?\n\n'
                            'Cơ sở dữ liệu, nguồn và tệp xuất cũ vẫn được giữ để bảo toàn dữ liệu. ')
                           + 'Nguồn và kết quả của các phiên bản khác được giữ nguyên.'
                           + ('\n\nApp sẽ mở lại bản chính, không bắt đầu xử lý.' if run.active else '')),
            }[action]
            icon = QMessageBox.Icon.Warning if action in {'delete', 'restart'} else QMessageBox.Icon.Question
            box = QMessageBox(icon, self.windowTitle(), prompt,
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.button(QMessageBox.StandardButton.Yes).setText({
                'new': 'Tạo phiên bản mới', 'switch': 'Mở phiên bản', 'main': 'Đặt làm bản chính',
                'resume': 'Tiếp tục tập này', 'restart': 'Xóa kết quả và chạy lại', 'delete': 'Xóa phiên bản',
            }[action])
            box.button(QMessageBox.StandardButton.No).setText('Hủy')
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

            def answered(result: int) -> None:
                if result == QMessageBox.StandardButton.Yes:
                    self.accept()
                    self.requested.emit(action, run.number)

            box.finished.connect(answered)
            box.open()

        for button, action in ((self.new, 'new'), (self.switch, 'switch'),
                               (self.promote, 'main'), (self.resume, 'resume'),
                               (self.restart, 'restart'), (self.remove, 'delete')):
            button.clicked.connect(lambda _checked=False, key=action: confirm(key))


class RunControlsMixin:
    _run_volume: int | None = None

    if TYPE_CHECKING:
        project: Project | None
        _chapters: list[Chapter]
        _volume_titles: dict[int, str]
        _quick_project: bool
        _closing: bool

        def _busy(self) -> bool: ...
        def _current_chapter(self) -> Chapter | None: ...
        def _set_progress(self, message: str) -> None: ...
        def _refresh_all(self) -> None: ...
        def _start_epub_prepare(self, *, retry_uncertain: bool = False, restart: bool = False) -> None: ...
        def _advance_epub(self) -> None: ...
        def _stop_browsing(self) -> None: ...
        def _set_project(self, opened: Project | None) -> None: ...
        def _prepare_project_change(self) -> bool: ...
        def _select_chapter(self, chapter: Chapter) -> None: ...

    def _manage_project_runs(self) -> None:
        assert isinstance(self, QWidget)
        project = self.project
        if project is None or self._busy():
            return
        chapter = self._current_chapter()
        volume = chapter.volume_id if chapter is not None else None
        volume_label = f'Tập {volume}: {self._volume_titles.get(volume, "")}' if volume is not None else None
        ordinal = [c for c in self._chapters if c.volume_id == volume].index(chapter) if chapter is not None else 0
        label = project.setting('project_title', project.root.name)
        try:
            runs = project_runs.list_runs(project)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self._set_progress(f'Không đọc được các phiên bản của dự án {label}: {exc}')
            return
        dialog = RunDialog(label, runs, self._quick_project, self,
                           volume_label=volume_label, can_restart=self._quick_project)

        def requested(action: str, number: int) -> None:
            if self.project is not project or self._busy() or self._closing:
                return
            if action in {'resume', 'restart'}:
                if volume is None:
                    return
                try:
                    project.set_setting('quick_run_volume', str(volume))
                except sqlite3.Error as exc:
                    self._set_progress(f'Không lưu được tập cần xử lý: {exc}')
                    return
                self._run_volume = volume
                self._refresh_all()
                if action == 'restart':
                    self._start_epub_prepare(retry_uncertain=True, restart=True)
                else:
                    self._advance_epub()
                return

            self._stop_browsing()
            if not self._prepare_project_change():
                return
            before_db = project.database_path
            try:
                if action == 'new':
                    project_runs.new_run(project)
                elif action == 'switch':
                    project_runs.select_run(project, number)
                elif action == 'delete':
                    project_runs.delete_run(project, number)
                else:
                    project_runs.set_main(project, number)
            except (ValueError, OSError, sqlite3.Error) as exc:
                if project.database_path != before_db:
                    self._set_project(project)
                self._set_progress(f'Không thay đổi được phiên bản dự án: {exc}')
                return
            self._set_project(project)
            chapters = [c for c in self._chapters if c.volume_id == volume]
            if chapters:
                self._select_chapter(chapters[min(ordinal, len(chapters) - 1)])
            self._set_progress({
                'new': 'Đã mở phiên bản mới cho toàn dự án. Chưa bắt đầu xử lý.',
                'switch': f'Đã mở phiên bản {number} cho toàn dự án. Chưa bắt đầu xử lý.',
                'delete': f'Đã xóa phiên bản {number} của toàn dự án.',
                'main': f'Phiên bản {number} là bản chính của toàn dự án.',
            }[action])

        dialog.requested.connect(requested)
        dialog.open()
