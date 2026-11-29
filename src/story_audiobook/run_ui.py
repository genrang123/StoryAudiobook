"""Manage the runs of one EPUB without starting the book pipeline."""
from __future__ import annotations

import sqlite3

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QVBoxLayout,
)
from qfluentwidgets import ListWidget, PrimaryPushButton, PushButton

from . import volume_runs
from .design import apply_design, heading


class RunDialog(QDialog):
    requested = Signal(str, int)

    def __init__(self, label, runs, can_continue, parent):
        super().__init__(parent)
        apply_design()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f'Lần chạy · {label}')
        self.resize(660, 420)
        self.setMinimumSize(580, 340)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(heading(
            label,
            'Chọn lần chạy cần quản lý. Muốn xóa bản chính, hãy đặt lần khác làm bản chính trước.',
        ))

        self.rows = ListWidget()
        self.rows.setAccessibleName('Các lần chạy của tập')
        self.rows.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.rows.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.rows.setMinimumHeight(140)
        layout.addWidget(self.rows, 1)

        self.selection_hint = QLabel()
        self.selection_hint.setObjectName('designMutedHint')
        self.selection_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.selection_hint.setWordWrap(True)
        layout.addWidget(self.selection_hint)

        self.new = PushButton('Tạo lần mới…')
        self.new.setToolTip('Tạo lần chạy mới cho tập này mà không mất các lần trước')
        self.switch = PushButton('Mở lần này…')
        self.switch.setToolTip('Chuyển sang xem và làm việc trên lần chạy đang chọn')
        self.promote = PushButton('Đặt làm bản chính…')
        self.promote.setToolTip('Đặt lần đang chọn làm bản chính để xuất tập')
        self.resume = PrimaryPushButton('Tiếp tục tập này…')
        self.resume.setToolTip('Tiếp tục chạy pipeline cho tập đang chọn')
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in (self.new, self.switch, self.promote, self.resume):
            actions.addWidget(button)
            button.setAutoDefault(False)
        actions.addStretch(1)
        layout.addLayout(actions)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.remove = close.addButton('Xóa lần này…', QDialogButtonBox.ButtonRole.ActionRole)
        self.remove.setObjectName('dangerButton')
        self.remove.setToolTip('Xóa vĩnh viễn dữ liệu của lần chạy đang chọn (trừ bản chính)')
        self.remove.setAutoDefault(False)
        close_btn = close.button(QDialogButtonBox.StandardButton.Close)
        close_btn.setText('Đóng')
        close_btn.setAutoDefault(False)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

        for run in runs:
            state = [s for flag, s in ((run.active, 'đang mở'), (run.main, 'bản chính')) if flag]
            self.rows.addItem(' · '.join([f'Lần {run.number}', f'{run.created} UTC', *state]))
        self.resume.setVisible(can_continue)

        def selection(row):
            valid = 0 <= row < len(runs)
            run = runs[row] if valid else None
            self.switch.setEnabled(valid and not run.active)
            self.promote.setEnabled(valid and not run.main)
            self.resume.setEnabled(valid and run.active)
            self.remove.setEnabled(valid and len(runs) > 1 and not run.main)
            if run is None:
                self.selection_hint.setText('Chưa chọn lần chạy nào.')
                return
            parts = [f'Đang chọn Lần {run.number}']
            parts.append('đang mở' if run.active else 'chưa mở (cần Mở lần này trước khi tiếp tục)')
            parts.append('bản chính (không thể xóa trực tiếp)' if run.main else 'bản thử')
            self.selection_hint.setText(' · '.join(parts))

        self.rows.currentRowChanged.connect(selection)
        if runs:
            self.rows.setCurrentRow(next((i for i, run in enumerate(runs) if run.active), 0))
        else:
            selection(-1)

        def confirm(action):
            row = self.rows.currentRow()
            if not (0 <= row < len(runs)):
                return
            run = runs[row]
            prompt = {
                'new': f'Tạo và mở lần chạy mới cho {label}? Các lần cũ và bản chính được giữ lại. Chưa gọi API.',
                'switch': f'Mở lần {run.number} của {label}? Không đổi bản chính và không bắt đầu xử lý.',
                'main': f'Đặt lần {run.number} làm bản chính của {label}? Lần đang mở không đổi.',
                'resume': f'Tiếp tục lần {run.number} của {label}? Chỉ xử lý tập này. Yêu cầu API có thể tính phí.',
                'delete': (f'Xóa vĩnh viễn lần {run.number} của {label}?\n\n'
                           'Bản dịch (kể cả phần sửa tay), kết quả phân tích và MP3 trong dự án của lần này sẽ bị xóa. '
                           'EPUB và các lần khác vẫn được giữ.'
                           + ('\n\nApp sẽ mở lại bản chính, không bắt đầu xử lý.' if run.active else '')),
            }[action]
            icon = QMessageBox.Icon.Warning if action == 'delete' else QMessageBox.Icon.Question
            box = QMessageBox(icon, self.windowTitle(), prompt,
                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
            box.setDefaultButton(QMessageBox.StandardButton.No)
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

            def answered(result):
                if result == QMessageBox.StandardButton.Yes:
                    self.accept()
                    self.requested.emit(action, run.number)

            box.finished.connect(answered)
            box.open()

        for button, action in ((self.new, 'new'), (self.switch, 'switch'),
                               (self.promote, 'main'), (self.resume, 'resume'), (self.remove, 'delete')):
            button.clicked.connect(lambda _checked=False, key=action: confirm(key))


class RunControlsMixin:
    _run_volume: int | None = None

    def _restart_epub(self):
        project = self.project
        chapter = self._current_chapter()
        if project is None or chapter is None or self._busy():
            return
        volume = chapter.volume_id
        label = f'Tập {volume}: {self._volume_titles[volume]}'
        ordinal = [c for c in self._chapters if c.volume_id == volume].index(chapter)
        try:
            runs = volume_runs.list_runs(project, volume)
        except (ValueError, OSError, sqlite3.Error) as exc:
            self._set_progress(f'Không đọc được các lần chạy của {label}: {exc}')
            return
        dialog = RunDialog(label, runs, self._quick_project or project.setting('goal_mode') == '1', self)

        def requested(action, number):
            if self.project is not project or self._busy() or self._closing:
                return
            if action == 'resume':
                try:
                    project.set_setting('quick_run_volume', str(volume))
                except sqlite3.Error as exc:
                    self._set_progress(f'Không lưu được tập cần xử lý: {exc}')
                    return
                self._run_volume = volume
                self._refresh_all()
                if self._quick_project:
                    self._advance_epub()
                else:
                    self._schedule_goal()
                return

            self._run_volume = volume
            self._voices_cache.clear()

            def change(_progress):
                # Persist the billing scope first so a crash cannot reopen in whole-book GOAL.
                project.set_setting('quick_run_volume', str(volume))
                if action == 'new':
                    volume_runs.new_run(project, volume)
                elif action == 'switch':
                    volume_runs.select_run(project, volume, number)
                elif action == 'delete':
                    volume_runs.delete_run(project, volume, number)
                else:
                    volume_runs.set_main(project, volume, number)

            def changed(_result):
                chapters = [c for c in self._chapters if c.volume_id == volume]
                self._select_chapter(chapters[min(ordinal, len(chapters) - 1)])
                self._set_progress({'new': f'Đã mở lần mới của {label}. Chưa bắt đầu xử lý.',
                                    'switch': f'Đã mở lần {number} của {label}. Chưa bắt đầu xử lý.',
                                    'delete': f'Đã xóa lần {number} của {label}.',
                                    'main': f'Lần {number} là bản chính của {label}.'}[action])

            self._start_worker(change, changed, stage='volume_run')

        dialog.requested.connect(requested)
        dialog.open()
