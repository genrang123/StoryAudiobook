"""Cửa sổ Windows cho StoryAudiobook."""

from __future__ import annotations

import os
import shutil
import sqlite3
import stat
import tempfile
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Callable, NoReturn, Sequence, TypeGuard, TypeVar, cast
from uuid import uuid4

from PySide6.QtCore import QPoint, QSettings, QSignalBlocker, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QDragEnterEvent, QDropEvent, QKeySequence, QResizeEvent, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTreeWidget,
    QTreeWidgetItem,
    QStyleFactory,
    QTableWidgetItem,
    QTextEdit,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel, CheckBox, FluentIcon, LineEdit, ListWidget, PlainTextEdit, PrimaryPushButton,
    PushButton, StrongBodyLabel, TableWidget, ToggleButton, ToolButton,
    setFont, themeColor,
)

from . import workflow as _workflow
from .backend import Runner
from .chat_client import (
    ChatClient,
    ChatConfig,
    ChatError,
    get_secret,
)
from . import legacy_runs, project_library, project_runs
from .audio_player import AudioPlayer
from .error_dialog import ErrorDialog
from .design import apply_design, filter_table, heading, search_field, style_table
from .importers import DraftChapter, load_epub, load_story
from .local_tts import (
    TtsConfig, TtsSession, Voice, list_omnivoice_voices, load_cached_voices, model_identity, save_cached_voices,
)
from .run_ui import RunControlsMixin
from .series_context import volume_summary
from .script_pipeline import voice_role_for_span
from .store import Chapter, Project, Span, language_code
from .token_usage import UsageContext, record_usage, usage_totals
from .usage_dialog import UsageDialog
from .voice_policy import voice_policy
from .chapter_dialog import ChapterDialog
from .identity_review import IdentityReviewDialog
from .settings_dialog import SettingsDialog
from .tasks import TaskController, TaskOutcome
from .ui_common import _ask, _info, _sample_text, _set_table_row, _table_item, _warn
from .voice_selection import has_uncertain_voice
from .workflow import (
    EXPORT_NAME as EXPORT_NAME,
    TARGET,
    PausedError,
    needs_scene,
    prepare_book,
    quick_export_name,
    render_book,
    review_count,
    voice_roles,
)


_ROLE_LABELS = {
    "narrator": "Người kể",
    "character": "Nhân vật",
    "crowd": "Đám đông",
    "extra_male": "Vai phụ nam",
    "extra_female": "Vai phụ nữ",
    "unknown": "Chưa xác định",
    "review": "Cần duyệt",
}
_STATUS_LABELS = {
    "pending": "chờ",
    "running": "đang chạy",
    "done": "xong",
    "failed": "lỗi",
    "uncertain": "chưa rõ",
}
_KINDS = {"analyze": "Dịch và phân vai", "translate": "Cập nhật bản dịch", "audio": "Tạo audio"}

_Progress = Callable[[str], None]
_Result = TypeVar('_Result')


def _is_string_list(value: object) -> TypeGuard[list[str]]:
    if not isinstance(value, list):
        return False
    items = cast(Sequence[object], value)
    return all(isinstance(item, str) for item in items)


def _set_combo_items(combo: QComboBox, entries: Sequence[tuple[str, object]]) -> None:
    if entries == [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]:
        return
    selected = combo.currentData()
    with QSignalBlocker(combo):
        combo.clear()
        for label, value in entries:
            combo.addItem(label, value)
        combo.setCurrentIndex(max(0, combo.findData(selected)))


def _set_list_items(widget: QListWidget, entries: list[tuple[object, str, str]]) -> None:
    role = Qt.ItemDataRole.UserRole
    selected = widget.currentItem()
    key = selected.data(role) if selected else None
    scroll = widget.verticalScrollBar().value()
    selected_row = -1
    with QSignalBlocker(widget):
        for row, (identity, text, tooltip) in enumerate(entries):
            item = widget.item(row)
            if not item:
                item = QListWidgetItem()
                widget.addItem(item)
            if item.data(role) != identity:
                item.setData(role, identity)
            if item.text() != text:
                item.setText(text)
            if item.toolTip() != tooltip:
                item.setToolTip(tooltip)
            if identity == key:
                selected_row = row
        while widget.count() > len(entries):
            widget.takeItem(widget.count() - 1)
        if widget.currentRow() != selected_row:
            widget.setCurrentRow(selected_row)
    widget.verticalScrollBar().setValue(scroll)


def _is_address_review(exc: object) -> bool:
    cls = getattr(_workflow, "AddressReviewRequired", None)
    return isinstance(exc, PausedError) and cls is not None and isinstance(exc, cls)



class MainWindow(RunControlsMixin, QMainWindow):
    """Native Windows editor workspace for StoryAudiobook."""

    usage_received = Signal(str, object, object, object)

    _QUICK_DEFAULTS = (
        "base_url",
        "model",
        "reasoning_effort",
        "mode",
        "streaming",
        "chapter_concurrency",
        "input_rate",
        "output_rate",
    )

    class _MachineDefaults:
        def __init__(self, machine: QSettings) -> None:
            self.machine = machine

        def setting(self, name: str, default: str = "") -> str:
            return str(self.machine.value(f"quick/{name}", default))

        def set_setting(self, name: str, value: str) -> None:
            if name in MainWindow._QUICK_DEFAULTS:
                self.machine.setValue(f"quick/{name}", value)

    def __init__(self, *, library_dir: Path | None = None) -> None:
        super().__init__()
        apply_design()
        self.setWindowTitle("StoryAudiobook")
        self.resize(1380, 860)
        self.setMinimumSize(960, 600)
        self.project: Project | None = None
        self.machine = QSettings("StoryAudiobook", "StoryAudiobook")
        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        self._library_dir = library_dir if library_dir is not None else (
            Path(docs) if docs else Path.home() / "Documents"
        ) / "StoryAudiobook"
        self._quick_project = False
        self._quick_action = ""
        self._reader: Project | None = None
        self._reader_version: int | None = None
        self._read_timer = QTimer(self)
        self._read_timer.setInterval(300)
        self._read_timer.timeout.connect(self._refresh_committed)
        self._elapsed_start: float | None = None
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(250)
        self._elapsed_timer.timeout.connect(self._update_elapsed)
        self._quick_roles: dict[str, str] = {}
        self._closing = False
        self._tasks = TaskController(self)
        self._tasks.progress.connect(self._worker_progress)
        self._tasks.finished.connect(self._finish_worker)
        self._previews: list[Path] = []
        self._execution_phase: int | None = None
        self._pipeline_error = False
        self._manual_translations: set[int] = set()
        self._translation_drafts: dict[int, str] = {}
        self._editing_span_id: int | None = None
        self._translation_save_timer = QTimer(self)
        self._translation_save_timer.setSingleShot(True)
        self._translation_save_timer.setInterval(700)
        self._translation_save_timer.timeout.connect(self._save_translation)
        self._auto_running = False
        self._spans: list[Span] = []
        self._chapters: list[Chapter] = []
        self._chapters_by_id: dict[int, Chapter] = {}
        self._spans_by_id: dict[int, Span] = {}
        self._visible_chapters: list[Chapter] = []
        self._audio_rows: dict[tuple[int, int], int] = {}
        self._volume_titles: dict[int, str] = {}
        self._voices_cache: dict[str, list[Voice]] = {}
        self._catalog_engine = str(self.machine.value("tts/engine", "vieneu"))
        self._catalog_state: dict[str, str] = {}
        self._voice_cache_path = self._library_dir / "voice-catalog-cache.json"
        self._catalog_auto_attempted: set[tuple[str, str]] = set()
        self._output_available: dict[int, bool] = {}
        self._facts_points: list[tuple[int, int]] = []
        self._usage_path = self._library_dir / 'token-usage.db'
        self._usage_dialog: UsageDialog | None = None
        self._build_ui()
        self.usage_received.connect(self._record_usage)
        self._show_usage()
        self._update_controls()
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if (not self._busy() and len(urls) == 1 and urls[0].isLocalFile()
                and Path(urls[0].toLocalFile()).suffix.lower() in {'.epub', '.pdf'}):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if not self._busy() and len(urls) == 1 and urls[0].isLocalFile():
            self._import_book(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()

    def _choose_book(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, 'Chuyển sách thành audio', '', 'Sách điện tử (*.epub *.pdf)')
        if filename:
            self._import_book(Path(filename))

    def _import_book(self, path: Path) -> None:
        if self._busy() or not self._save_translation_drafts():
            return
        if not path.is_file() or path.suffix.lower() not in {'.epub', '.pdf'}:
            _warn(self, 'Chọn một tệp EPUB hoặc PDF có trên máy.')
            return
        try:
            project = project_library.create_named(self._library_dir, path.stem[:160])
            project.set_setting('conversion_mode', str(self.library_mode.currentData()))
        except (OSError, ValueError, sqlite3.Error) as exc:
            _warn(self, f'Không tạo được dự án: {exc}')
            return
        self._set_project(project)
        self.import_epub(path)

    def _quick_mode(self) -> bool:
        project = self._read_project()
        return bool(project is not None and project.setting('conversion_mode', 'edit') == 'quick')

    def _change_conversion_mode(self) -> None:
        if self.project is None or self._busy():
            return
        self._auto_running = False
        self.project.set_setting('conversion_mode', str(self.conversion_mode.currentData()))
        self._update_controls()

    def _update_readiness(self) -> None:
        if self.project is not None and self._busy() and self._reader is None:
            return
        reader = self._read_project()
        source = reader if reader is not None else self._MachineDefaults(self.machine)
        missing: list[str] = []
        try:
            ChatConfig(source.setting('base_url'), source.setting('model'), source.setting('mode', 'prompt'))
        except ValueError:
            missing.append('kết nối AI')
        try:
            self._render_config()
        except ValueError:
            missing.append('giọng đọc / FFmpeg')
        self.readiness_label.setText('Cần thiết lập: ' + ', '.join(missing) if missing else
                                     'Đã có cấu hình AI và giọng đọc. Kết nối và model được kiểm tra khi chạy.')
        self.setup_btn.setText('Thiết lập để bắt đầu' if missing else 'Cài đặt giọng và AI')

    def _prepare_project_change(self) -> bool:
        if not self._save_translation_drafts():
            return False
        self._auto_running = False
        self.audio_player.clear()
        return True

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, 'section_picker'):
            self._adapt_workspace()

    def _adapt_workspace(self) -> None:
        compact = self.height() < 740
        self.section_nav.setVisible(not compact)
        self.section_picker.setVisible(compact)
        self.restart_btn.setVisible(not compact)
        self.project_lbl.setVisible(not compact)
        self.chapter_heading.setVisible(not compact)
        self.address_btn.setVisible(not compact)
        self.sidebar_layout.setSpacing(4 if compact else 8)

    def _build_ui(self) -> None:
        self.pages = QStackedWidget()
        self.setCentralWidget(self.pages)
        welcome = QWidget()
        landing = QVBoxLayout(welcome)
        landing.setContentsMargins(32, 28, 32, 24)
        landing.setSpacing(16)
        library_header = QHBoxLayout()
        library_header.addWidget(heading('Thư viện sách nói', 'Chọn sách để chuyển thành audio hoặc tiếp tục biên tập.'), 1)
        self.new_btn = PushButton('Tạo bộ truyện trống…')
        self.new_btn.clicked.connect(lambda: self._open_project(True))
        library_header.addWidget(self.new_btn)
        self.library_menu_btn = ToolButton(FluentIcon.MORE)
        self.library_menu_btn.setAccessibleName("Thao tác với dự án đã chọn")
        self.library_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        library_actions = QMenu(self)
        self.delete_recent_action = library_actions.addAction("Xóa dự án đã chọn…", self._delete_project)
        self.library_menu_btn.setMenu(library_actions)
        library_header.addWidget(self.library_menu_btn)
        landing.addLayout(library_header)
        import_panel = QGroupBox('Chuyển sách thành audio')
        import_layout = QVBoxLayout(import_panel)
        import_layout.setContentsMargins(20, 16, 20, 16)
        import_layout.setSpacing(12)
        import_layout.addWidget(StrongBodyLabel('Thả một tệp EPUB hoặc PDF vào cửa sổ'))
        self.library_mode = QComboBox()
        self.library_mode.setAccessibleName('Cách chuyển sách mới')
        self.library_mode.addItem('Nhanh · Tự động đến MP3', 'quick')
        self.library_mode.addItem('Chuyên nghiệp · Duyệt giọng và bản dịch', 'edit')
        import_actions = QHBoxLayout()
        import_actions.addWidget(self.library_mode)
        self.import_book_btn = PrimaryPushButton('Chọn EPUB / PDF…')
        self.import_book_btn.clicked.connect(self._choose_book)
        import_actions.addWidget(self.import_book_btn)
        self.setup_btn = PushButton('Thiết lập để bắt đầu')
        self.setup_btn.clicked.connect(self._open_settings)
        import_actions.addWidget(self.setup_btn)
        import_actions.addStretch(1)
        import_layout.addLayout(import_actions)
        self.readiness_label = BodyLabel()
        self.readiness_label.setWordWrap(True)
        import_layout.addWidget(self.readiness_label)
        import_hint = BodyLabel('Nhanh tự đi tiếp đến MP3 sau khi kiểm tra từng bước. Chuyên nghiệp dừng sau từng bước để bạn duyệt và chỉnh sửa. Bản đọc mặc định: tiếng Việt.')
        import_hint.setWordWrap(True)
        import_layout.addWidget(import_hint)
        landing.addWidget(import_panel)
        self.library_search = search_field("Tìm dự án theo tên hoặc đường dẫn…")
        self.library_search.textChanged.connect(self._filter_library)
        landing.addWidget(self.library_search)
        self.recent_hint = BodyLabel()
        self.recent_hint.setWordWrap(True)
        landing.addWidget(self.recent_hint)
        self.recent_list = ListWidget()
        self.recent_list.setAccessibleName("Danh sách dự án")
        self.recent_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.recent_list.setSpacing(4)
        def open_recent(item: QListWidgetItem) -> None:
            self._open_project(False, folder=item.data(Qt.ItemDataRole.UserRole))
        self.recent_list.itemActivated.connect(open_recent)
        self.recent_list.currentRowChanged.connect(self._update_library_menu)
        self.recent_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        def show_library_menu(point: QPoint) -> None:
            if self.recent_list.currentItem():
                library_actions.exec(self.recent_list.viewport().mapToGlobal(point))
        self.recent_list.customContextMenuRequested.connect(show_library_menu)
        landing.addWidget(self.recent_list, 1)
        open_row = QHBoxLayout()
        self.open_recent_btn = PushButton("Mở dự án đã chọn")
        self.open_recent_btn.clicked.connect(self._open_selected_project)
        open_row.addWidget(self.open_recent_btn)
        open_row.addStretch(1)
        landing.insertLayout(4, open_row)
        self.pages.addWidget(welcome)
        root = QWidget()
        self.pages.addWidget(root)
        self.project_menu = self.menuBar().addMenu("Dự án")
        self.project_menu.addAction("Về thư viện", lambda: self._set_project(None))
        self.switch_menu = self.project_menu.addMenu("Chuyển dự án")
        self.project_menu.addAction("Tạo dự án…", self.new_btn.click)
        self.project_menu.addAction("Đổi tên bộ truyện…", self._rename_project)
        self.project_menu.addSeparator()
        self.project_menu.addAction("Xóa dự án đang mở…", self._delete_project)
        self.tools_menu = self.menuBar().addMenu("Công cụ")
        self.tools_menu.setToolTipsVisible(True)
        self.settings_action = self.tools_menu.addAction("Cài đặt…", self._open_settings)
        self.tools_menu.addSeparator()
        self.import_action = self.tools_menu.addAction("Nhập truyện…", self._import_story)
        self.split_action = self.tools_menu.addAction("Chia chương…", self._edit_chapters)
        self.address_action = self.tools_menu.addAction('Xưng hô và người nghe…', self._open_address_editor)
        self.continue_series_action = self.tools_menu.addAction('Tiếp tục cả bộ…', lambda: self._run_header_action(all_volumes=True))
        self.tools_menu.addSeparator()
        self.stats_action = self.tools_menu.addAction("Thống kê token…", self._open_usage)
        self.log_action = self.tools_menu.addAction("Nhật ký tiến trình")
        self.log_action.setCheckable(True)
        self.error_log_action = self.tools_menu.addAction("Xem tệp log lỗi…", self._view_error_log)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        self.workspace = QSplitter(Qt.Orientation.Horizontal)
        sidebar = QWidget()
        sidebar.setObjectName("studioSidebar")
        sidebar.setMinimumWidth(225)
        side = QVBoxLayout(sidebar)
        self.sidebar_layout = side
        side.setContentsMargins(12, 12, 12, 12)
        side.setSpacing(8)
        self.library_btn = PushButton("Tất cả dự án")
        self.library_btn.clicked.connect(lambda: self._set_project(None))
        side.addWidget(self.library_btn)
        self.project_lbl = StrongBodyLabel()
        self.project_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.project_lbl.setWordWrap(True)
        side.addWidget(self.project_lbl)
        volume_row = QHBoxLayout()
        self.volume_combo = QComboBox()
        self.volume_combo.setAccessibleName("Chọn tập")
        self.volume_combo.setMinimumContentsLength(10)
        self.volume_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.volume_combo.currentIndexChanged.connect(self._on_volume_changed)
        volume_row.addWidget(self.volume_combo, 1)
        self.volume_menu_btn = ToolButton(FluentIcon.MORE)
        self.volume_menu_btn.setAccessibleName("Thao tác với tập đang chọn")
        self.volume_menu_btn.setToolTip("Thêm, xem tóm tắt hoặc xóa tập")
        self.volume_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        volume_menu = QMenu(self.volume_menu_btn)
        self.append_epub_action = volume_menu.addAction("Thêm tập EPUB/PDF…", self._append_epub)
        self.recap_action = volume_menu.addAction("Xem tóm tắt tập…", self._show_volume_summary)
        volume_menu.addSeparator()
        self.delete_volume_action = volume_menu.addAction("Xóa tập khỏi dự án…", self._delete_volume)
        volume_menu.addAction('Phiên bản dự án…', self._manage_project_runs)
        self.volume_menu_btn.setMenu(volume_menu)
        volume_row.addWidget(self.volume_menu_btn)
        side.addLayout(volume_row)
        self.restart_btn = PushButton("Các phiên bản dự án…")
        self.restart_btn.setToolTip("Quản lý phiên bản của toàn dự án; tiếp tục hoặc chạy lại riêng tập đang xem.")
        self.restart_btn.clicked.connect(self._manage_project_runs)
        side.addWidget(self.restart_btn)
        self.section_nav = QListWidget()
        self.section_nav.setObjectName("workspaceNav")
        self.section_nav.setAccessibleName("Không gian làm việc")
        self.section_nav.addItems(["Đọc và sửa", "Hồ sơ", "Phân vai", "Xuất và nghe"])
        self.section_nav.setFixedHeight(164)
        side.addWidget(self.section_nav)
        self.section_picker = QComboBox()
        self.section_picker.setAccessibleName('Khu vực làm việc')
        self.section_picker.addItems([self.section_nav.item(i).text() for i in range(self.section_nav.count())])
        self.section_picker.currentIndexChanged.connect(self.section_nav.setCurrentRow)
        self.section_nav.currentRowChanged.connect(self.section_picker.setCurrentIndex)
        self.section_picker.hide()
        side.addWidget(self.section_picker)
        self.chapter_heading = StrongBodyLabel('Chương')
        side.addWidget(self.chapter_heading)
        self.chapter_search = search_field("Tìm chương…")
        self.chapter_search.textChanged.connect(self._filter_chapters)
        side.addWidget(self.chapter_search)
        self.chapters_list = ListWidget()
        self.chapters_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.chapters_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chapters_list.setAccessibleName("Danh sách chương")
        self.chapters_list.setMinimumHeight(70)
        self.chapters_list.currentRowChanged.connect(self._on_chapter_changed)
        side.addWidget(self.chapters_list, 1)
        self.chapter_count = BodyLabel()
        self.chapter_count.setObjectName("designMutedHint")
        side.addWidget(self.chapter_count)
        self.skip_chapter_btn = PushButton('Bỏ qua chương')
        self.skip_chapter_btn.setToolTip('Giữ nguồn và kết quả cũ; không xử lý chương này trong lần chạy tới.')
        self.skip_chapter_btn.clicked.connect(self._toggle_chapter_included)
        self.chapters_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        def chapter_menu(point: QPoint) -> None:
            item = self.chapters_list.itemAt(point)
            if item is not None:
                self.chapters_list.setCurrentItem(item)
                menu = QMenu(self)
                try:
                    menu.addAction(self.skip_chapter_btn.text(), self.skip_chapter_btn.click)
                    menu.exec(self.chapters_list.viewport().mapToGlobal(point))
                finally:
                    menu.deleteLater()
        self.chapters_list.customContextMenuRequested.connect(chapter_menu)
        self.address_btn = PushButton('Xưng hô và người nghe…')
        self.address_btn.clicked.connect(self.address_action.trigger)
        side.addWidget(self.address_btn)
        self.sidebar_settings = PushButton("Cài đặt…")
        self.sidebar_settings.clicked.connect(self.settings_action.trigger)
        side.addWidget(self.sidebar_settings)
        self.workspace.addWidget(sidebar)

        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(16, 12, 16, 12)
        column.setSpacing(10)
        top = QHBoxLayout()
        self.workspace_title = StrongBodyLabel("Đọc và sửa")
        top.addWidget(self.workspace_title)
        self.workspace_scope = BodyLabel()
        self.workspace_scope.setObjectName("designMutedHint")
        self.workspace_scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.workspace_scope, 1)
        self.conversion_mode = QComboBox()
        self.conversion_mode.setAccessibleName('Chế độ làm sách')
        self.conversion_mode.addItem('Nhanh', 'quick')
        self.conversion_mode.addItem('Chuyên nghiệp', 'edit')
        self.conversion_mode.currentIndexChanged.connect(self._change_conversion_mode)
        top.addWidget(self.conversion_mode)
        self.append_epub_btn = PrimaryPushButton("Thêm tập EPUB/PDF…")
        self.append_epub_btn.clicked.connect(self._append_epub)
        self.resume_btn = PrimaryPushButton()
        self.resume_btn.clicked.connect(self._run_header_action)
        self.listen_btn = PushButton("Nghe sách nói")
        self.listen_btn.clicked.connect(self._listen_to_volume)
        self.pause_btn = PushButton("Tạm dừng")
        self.pause_btn.clicked.connect(self._request_pause)
        for button in (self.append_epub_btn, self.resume_btn, self.listen_btn, self.pause_btn):
            top.addWidget(button)
        column.addLayout(top)
        self.phase_controls = QWidget()
        self.phase_controls.setObjectName("studioPipeline")
        pipeline = QVBoxLayout(self.phase_controls)
        pipeline.setContentsMargins(12, 8, 12, 8)
        pipeline.setSpacing(6)
        self.phase_nav = QTabBar()
        self.phase_nav.setAccessibleName('Các bước làm sách nói')
        self.phase_nav.setExpanding(False)
        self.phase_nav.setDrawBase(False)
        self.phase_nav.setElideMode(Qt.TextElideMode.ElideRight)
        for title in ('1. Giọng', '2. Bản dịch', '3. Audio'):
            self.phase_nav.addTab(title)
        steps = QHBoxLayout()
        steps.addWidget(self.phase_nav, 1)
        pipeline.addLayout(steps)
        self.phase_status = BodyLabel()
        self.phase_status.setWordWrap(True)
        pipeline.addWidget(self.phase_status)
        self.phase_nav.currentChanged.connect(self._view_phase)
        self.phase_nav.tabBarClicked.connect(self._on_phase_tab_clicked)
        phase_actions = steps
        self.retry_chapter_btn = PushButton('Chương…')
        self.retry_chapter_btn.clicked.connect(lambda: self._restart_phase(chapter_only=True))
        self.retry_phase_btn = PushButton('Cả bước…')
        self.retry_phase_btn.clicked.connect(self._restart_phase)
        phase_actions.addWidget(self.retry_chapter_btn)
        phase_actions.addWidget(self.retry_phase_btn)
        column.addWidget(self.phase_controls)
        self.empty_project = BodyLabel("Thêm tập EPUB/PDF từ menu của tập để bắt đầu làm sách nói.")
        self.empty_project.setWordWrap(True)
        column.addWidget(self.empty_project)
        self.tabs = QStackedWidget()
        self.tabs.addWidget(self._build_editor_tab())
        self.tabs.addWidget(self._build_profile_tab())
        self.cast_tab = self._build_cast_tab()
        self.export_tab = self._build_export_tab()
        self.tabs.addWidget(self.cast_tab)
        self.tabs.addWidget(self.export_tab)
        column.addWidget(self.tabs, 1)
        self.section_nav.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.section_nav.setCurrentRow)
        self.tabs.currentChanged.connect(self._update_workspace_context)
        self.section_nav.setCurrentRow(0)
        for key, step in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            shortcut = QShortcut(QKeySequence(key), content)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(
                lambda step=step: self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count()))
        self.workspace.addWidget(content)
        self.workspace.setChildrenCollapsible(False)
        self.workspace.setSizes([255, 1100])
        self.workspace.setStretchFactor(1, 1)
        self.progress_log = PlainTextEdit()
        self.progress_log.setReadOnly(True)
        self.progress_log.setAccessibleName("Nhật ký tiến trình")
        self.progress_log.setMinimumHeight(70)
        self.activity_split = QSplitter(Qt.Orientation.Vertical)
        self.activity_split.addWidget(self.workspace)
        self.activity_split.addWidget(self.progress_log)
        self.activity_split.setStretchFactor(0, 1)
        self.activity_split.setSizes([640, 160])
        self.progress_log.hide()
        self.log_action.toggled.connect(self.progress_log.setVisible)
        self.audio_player = AudioPlayer(self)
        outer.addWidget(self.activity_split, 1)
        outer.addWidget(self.audio_player)
        status = QStatusBar()
        status.setSizeGripEnabled(True)
        self.setStatusBar(status)
        self.progress_lbl = BodyLabel()
        self.progress_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.progress_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status.addWidget(self.progress_lbl, 1)
        self.recovery_btn = PushButton()
        self._recovery_action: QAction | None = None
        self.recovery_btn.clicked.connect(self._run_recovery)
        self.recovery_btn.hide()
        status.addPermanentWidget(self.recovery_btn)
        self.elapsed_lbl = BodyLabel()
        self.elapsed_lbl.setAccessibleName('Thời gian xử lý')
        self.elapsed_lbl.setToolTip('Thời gian của lần xử lý hiện tại, gồm nạp model và xuất file. Chạy lại sẽ tính từ đầu.')
        self.elapsed_lbl.hide()
        status.addPermanentWidget(self.elapsed_lbl)
        self.activity_btn = QToolButton()
        self.activity_btn.setDefaultAction(self.log_action)
        status.addPermanentWidget(self.activity_btn)
        save_shortcut = QShortcut(QKeySequence.StandardKey.Save, self)
        save_shortcut.activated.connect(self._save_translation)
        for index in range(4):
            shortcut = QShortcut(QKeySequence(f'Ctrl+{index + 1}'), self)
            shortcut.activated.connect(lambda index=index: self.tabs.setCurrentIndex(index))
        for sequence, delta in (('Alt+Up', -1), ('Alt+Down', 1)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(lambda delta=delta: self._move_span(delta))
        self._refresh_recent_projects()
        self._on_span_changed(-1)

    def _build_editor_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        texts = QSplitter(Qt.Orientation.Horizontal)
        self.source_edit = PlainTextEdit()
        self.source_edit.setReadOnly(True)
        self.source_edit.setAccessibleName('Nguyên văn chương')
        self.source_edit.setPlaceholderText('Chọn chương ở danh sách bên trái.')
        source = QWidget()
        source_layout = QVBoxLayout(source)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(StrongBodyLabel('Nguyên văn'))
        source_layout.addWidget(self.source_edit, 1)
        texts.addWidget(source)
        translated = QWidget()
        editing = QVBoxLayout(translated)
        editing.setContentsMargins(0, 0, 0, 0)
        title = QHBoxLayout()
        title.addWidget(StrongBodyLabel('Bản dịch · sửa trực tiếp'), 1)
        self.preview_span_btn = PushButton('Nghe đoạn này')
        self.preview_span_btn.clicked.connect(self._preview_selected_span)
        title.addWidget(self.preview_span_btn)
        editing.addLayout(title)
        self.translation_input = PlainTextEdit()
        self.translation_input.setAccessibleName('Bản dịch đoạn đang chọn, tự lưu hoặc Ctrl+S')
        self.translation_input.setPlaceholderText('Bản dịch sẽ xuất hiện sau khi chuẩn bị sách.')
        self.translation_input.textChanged.connect(self._translation_changed)
        editing.addWidget(self.translation_input, 1)
        edit_actions = QHBoxLayout()
        self.translation_save_status = BodyLabel('Tự lưu · Ctrl+S lưu ngay · Ctrl+Z hoàn tác')
        edit_actions.addWidget(self.translation_save_status, 1)
        self.confirm_tr_btn = PushButton('Giữ bản dịch đã kiểm tra')
        self.confirm_tr_btn.clicked.connect(self._confirm_translation)
        edit_actions.addWidget(self.confirm_tr_btn)
        self.save_tr_btn = PushButton('Lưu')
        self.save_tr_btn.clicked.connect(self._save_translation)
        edit_actions.addWidget(self.save_tr_btn)
        editing.addLayout(edit_actions)
        texts.addWidget(translated)
        for editor in (self.source_edit, self.translation_input):
            setFont(editor, 16)
            editor.document().setDocumentMargin(16)
        texts.setChildrenCollapsible(False)
        texts.setSizes([500, 500])
        split.addWidget(texts)
        inspector = QWidget()
        form = QVBoxLayout(inspector)
        form.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        self.span_search = search_field('Tìm nguyên văn, bản dịch hoặc người nói…')
        self.span_search.textChanged.connect(self._filter_spans)
        filters.addWidget(self.span_search, 1)
        self.span_filter = QComboBox()
        for label, value in (('Mọi đoạn', 'all'), ('Cần xem lại', 'review'), ('Chưa có bản dịch', 'missing'), ('Dịch tay', 'manual')):
            self.span_filter.addItem(label, value)
        self.span_filter.currentIndexChanged.connect(self._filter_spans)
        filters.addWidget(self.span_filter)
        self.span_count = BodyLabel()
        filters.addWidget(self.span_count)
        form.addLayout(filters)
        self.spans_table = style_table(TableWidget())
        self.spans_table.setColumnCount(5)
        self.spans_table.setAccessibleName('Các đoạn trong chương')
        self.spans_table.setHorizontalHeaderLabels(['Vị trí', 'Nguyên văn', 'Người nói', 'Bản dịch', 'Trạng thái'])
        self.spans_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.spans_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.spans_table.horizontalHeader()
        for col in (0, 2, 4):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
        for col in (1, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.spans_table.currentCellChanged.connect(self._on_span_changed)
        form.addWidget(self.spans_table, 1)
        role_row = QHBoxLayout()
        self.role_combo = QComboBox()
        self.role_combo.setAccessibleName('Vai người nói')
        self.role_combo.setMaximumWidth(300)
        self.role_combo.setMinimumContentsLength(12)
        self.role_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.save_role_btn = PushButton('Lưu người nói')
        self.save_role_btn.clicked.connect(self._save_speaker)
        role_row.addWidget(QLabel('Người nói'))
        role_row.addWidget(self.role_combo)
        role_row.addWidget(self.save_role_btn)
        role_row.addStretch(1)
        form.addLayout(role_row)
        split.addWidget(inspector)
        self.segments_btn = ToggleButton('Danh sách đoạn và người nói')
        self.segments_btn.toggled.connect(inspector.setVisible)
        inspector.hide()
        split.setSizes([520, 180])
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        footer = QHBoxLayout()
        self.previous_span_btn = PushButton('Đoạn trước')
        self.previous_span_btn.clicked.connect(lambda: self._move_span(-1))
        self.next_span_btn = PushButton('Đoạn sau')
        self.next_span_btn.clicked.connect(lambda: self._move_span(1))
        footer.addWidget(self.previous_span_btn)
        footer.addWidget(self.next_span_btn)
        self.span_context = BodyLabel('Chưa chọn đoạn')
        footer.addWidget(self.span_context, 1)
        footer.addWidget(self.segments_btn)
        footer.addWidget(self.skip_chapter_btn)
        layout.addLayout(footer)
        return tab

    def _build_profile_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        self.profile_nav = QListWidget()
        self.profile_nav.setAccessibleName("Mục hồ sơ của cả bộ")
        self.profile_nav.setFlow(QListWidget.Flow.LeftToRight)
        self.profile_nav.setWrapping(False)
        self.profile_nav.setFixedHeight(40)
        self.profile_nav.addItems(["Nhân vật", "Thuật ngữ", "Dữ kiện"])
        layout.addWidget(self.profile_nav)
        self.profile_pages = QStackedWidget()
        layout.addWidget(self.profile_pages, 1)
        characters = QSplitter(Qt.Orientation.Horizontal)
        characters.setChildrenCollapsible(False)
        registry = QWidget()
        left = QVBoxLayout(registry)
        left.setContentsMargins(0, 0, 0, 0)
        self.character_search = search_field("Tìm tên, biệt danh hoặc ID…")
        left.addWidget(self.character_search)
        self.chars_table = style_table(TableWidget())
        self.chars_table.setColumnCount(3)
        self.chars_table.setHorizontalHeaderLabels(["ID", "Nhân vật", "Biệt danh"])
        self.chars_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.chars_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.chars_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.chars_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.chars_table.setColumnWidth(0, 55)
        self.character_search.textChanged.connect(partial(filter_table, self.chars_table))
        self.chars_table.currentCellChanged.connect(self._select_character)
        left.addWidget(self.chars_table, 1)
        characters.addWidget(registry)
        detail = QWidget()
        right = QVBoxLayout(detail)
        right.setContentsMargins(12, 0, 0, 0)
        self.character_details = BodyLabel("Chọn nhân vật để xem biệt danh và lời thoại.")
        self.character_details.setTextFormat(Qt.TextFormat.PlainText)
        self.character_details.setWordWrap(True)
        right.addWidget(self.character_details)
        right.addWidget(StrongBodyLabel("Gộp định danh · nguồn vào đích"))
        self.merge_src = QComboBox()
        self.merge_dst = QComboBox()
        for combo in (self.merge_src, self.merge_dst):
            combo.setMinimumContentsLength(12)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        merges = QFormLayout()
        merges.addRow("Nguồn", self.merge_src)
        merges.addRow("Đích nhận", self.merge_dst)
        right.addLayout(merges)
        self.merge_btn = PushButton("Gộp nguồn vào đích…")
        self.merge_btn.clicked.connect(self._merge_characters)
        right.addWidget(self.merge_btn)
        self.suggest_list = ListWidget()
        self.suggest_list.setMaximumHeight(100)
        self.suggest_list.itemDoubleClicked.connect(self._apply_suggestion)
        right.addWidget(StrongBodyLabel("Gợi ý chưa xác nhận · nhấp đúp để chọn cặp"))
        right.addWidget(self.suggest_list)
        self.review_identity_btn = PushButton("Xem gợi ý gộp…")
        self.review_identity_btn.clicked.connect(self._review_identity)
        right.addWidget(self.review_identity_btn)
        self.dialogue_character = QComboBox()
        self.dialogue_character.setAccessibleName("Nhân vật có lời thoại")
        self.dialogue_character.currentIndexChanged.connect(self._refresh_dialogue)
        right.addWidget(StrongBodyLabel("Lời thoại trong cả bộ · Enter để mở nguyên văn"))
        right.addWidget(self.dialogue_character)
        self.dialogue_list = ListWidget()
        self.dialogue_list.setAccessibleName("Lời thoại theo nhân vật")
        self.dialogue_list.itemActivated.connect(self._jump_dialogue)
        right.addWidget(self.dialogue_list, 1)
        characters.addWidget(detail)
        characters.setSizes([520, 380])
        self.profile_pages.addWidget(characters)
        glossary = QWidget()
        terms = QVBoxLayout(glossary)
        terms.setContentsMargins(0, 0, 0, 0)
        self.glossary_search = search_field("Tìm từ gốc hoặc bản dịch khóa…")
        self.glossary_search.textChanged.connect(self._filter_glossary)
        terms.addWidget(self.glossary_search)
        self.glossary_table = style_table(TableWidget(), editable=True)
        self.glossary_table.setColumnCount(2)
        self.glossary_table.setHorizontalHeaderLabels(["Từ gốc", "Bản dịch khóa"])
        self.glossary_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        terms.addWidget(self.glossary_table, 1)
        self.glossary_hint = BodyLabel("Bảng dùng cho cả bộ và ngôn ngữ đích. Sửa ô rồi bấm Lưu thuật ngữ.")
        terms.addWidget(self.glossary_hint)
        actions = QHBoxLayout()
        self.glossary_add = PushButton("Thêm dòng")
        self.glossary_del = PushButton("Xóa dòng")
        self.glossary_save = PrimaryPushButton("Lưu thuật ngữ")
        self.glossary_add.clicked.connect(self._add_glossary_row)
        self.glossary_del.clicked.connect(self._del_glossary_row)
        self.glossary_save.clicked.connect(self._save_glossary)
        actions.addWidget(self.glossary_add)
        actions.addWidget(self.glossary_del)
        actions.addStretch(1)
        actions.addWidget(self.glossary_save)
        terms.addLayout(actions)
        self.profile_pages.addWidget(glossary)
        facts = QWidget()
        evidence = QVBoxLayout(facts)
        evidence.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        self.fact_search = search_field("Tìm nhận định hoặc trích dẫn…")
        self.fact_search.textChanged.connect(self._filter_facts)
        filters.addWidget(self.fact_search, 1)
        self.fact_chapter = QComboBox()
        self.fact_category = QComboBox()
        self.fact_source = QComboBox()
        for combo in (self.fact_chapter, self.fact_category, self.fact_source):
            combo.setMinimumContentsLength(8)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.currentIndexChanged.connect(self._filter_facts)
            filters.addWidget(combo)
        evidence.addLayout(filters)
        self.facts_table = style_table(TableWidget())
        self.facts_table.setColumnCount(5)
        self.facts_table.setHorizontalHeaderLabels(["Chương", "Loại", "Nhận định", "Trích dẫn", "Nguồn"])
        self.facts_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.facts_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for col in (2, 3):
            self.facts_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        self.facts_table.cellDoubleClicked.connect(self._jump_fact)
        self.facts_table.currentCellChanged.connect(self._show_fact)
        evidence.addWidget(self.facts_table, 1)
        self.fact_details = PlainTextEdit()
        self.fact_details.setReadOnly(True)
        self.fact_details.setMaximumHeight(120)
        self.fact_details.setPlaceholderText("Chọn dữ kiện để đọc đủ trích dẫn. Nhấp đúp dòng để tới nguyên văn.")
        evidence.addWidget(self.fact_details)
        self.profile_pages.addWidget(facts)
        self.profile_nav.currentRowChanged.connect(self.profile_pages.setCurrentIndex)
        self.profile_nav.setCurrentRow(0)
        return tab

    def _build_cast_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.cast_ver = QComboBox()
        self.cast_ver.addItem("Bản dịch", "target")
        self.cast_ver.addItem("Bản gốc", "original")
        self.cast_ver.currentIndexChanged.connect(self._refresh_cast)
        self.cast_ver.setAccessibleName("Bản đọc để phân vai")
        self.load_voices_btn = PushButton("Nạp danh mục giọng")
        self.propose_btn = PushButton("Tự gán giọng")
        self.propose_ai_btn = PushButton("AI đề xuất giọng")
        self.load_voices_btn.clicked.connect(self._load_voices)
        self.propose_btn.clicked.connect(lambda: self._propose_voices(False))
        self.propose_ai_btn.clicked.connect(lambda: self._propose_voices(True))
        bar.addWidget(QLabel("Bản đọc"))
        bar.addWidget(self.cast_ver)
        self.cast_controls = QWidget()
        controls = QHBoxLayout(self.cast_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        controls.addWidget(self.propose_btn)
        controls.addWidget(self.propose_ai_btn)
        bar.addWidget(self.load_voices_btn)
        self.voice_whitelist_btn = PushButton('Giọng được phép dùng…')
        self.voice_whitelist_btn.clicked.connect(lambda: self._open_settings(section='Giọng đọc offline'))
        controls.addWidget(self.voice_whitelist_btn)
        controls.addStretch(1)
        bar.addStretch(1)
        self.review_voices_btn = PushButton("Xem lại giọng đọc")
        self.review_voices_btn.clicked.connect(self._show_epub_review)
        bar.addWidget(self.review_voices_btn)
        layout.addLayout(bar)
        layout.addWidget(self.cast_controls)
        self.catalog_status = BodyLabel("Chưa nạp danh mục. Giữ nguyên giọng đã lưu.")
        layout.addWidget(self.catalog_status)
        self.omni_cast_controls = QWidget()
        omni = QHBoxLayout(self.omni_cast_controls)
        omni.setContentsMargins(0, 0, 0, 0)
        self.add_omni_voice_btn = PushButton("Thêm giọng OmniVoice…")
        self.add_omni_voice_btn.setToolTip("Chuẩn bị và lưu giọng vào thư viện trước khi xử lý sách; không tự gán vai.")
        self.add_omni_voice_btn.clicked.connect(self._add_omni_voice)
        self.add_emotion_sample_btn = PushButton("Thêm mẫu cảm xúc…")
        self.add_emotion_sample_btn.setToolTip("Nhập WAV cùng người nói cho giọng gốc đang chọn; không đổi phân vai.")
        self.add_emotion_sample_btn.clicked.connect(lambda: self._add_omni_voice(emotion_sample=True))
        self.add_emotion_sample_btn.setEnabled(False)
        omni.addWidget(self.add_omni_voice_btn)
        omni.addWidget(self.add_emotion_sample_btn)
        omni.addStretch(1)
        layout.addWidget(self.omni_cast_controls)
        filters = QHBoxLayout()
        self.cast_search = search_field("Tìm vai hoặc giọng đã lưu…")
        self.cast_search.textChanged.connect(self._filter_cast)
        filters.addWidget(self.cast_search, 1)
        self.cast_view = QComboBox()
        self.cast_view.addItems(["Theo nhân vật", "Theo giọng đọc"])
        filters.addWidget(self.cast_view)
        layout.addLayout(filters)
        self.cast_banner = BodyLabel()
        self.cast_banner.setTextFormat(Qt.TextFormat.PlainText)
        self.cast_banner.setWordWrap(True)
        layout.addWidget(self.cast_banner)
        self.cast_stack = QStackedWidget()
        self.cast_stack.setMinimumHeight(80)
        self.cast_table = style_table(TableWidget())
        self.cast_table.setColumnCount(5)
        self.cast_table.setHorizontalHeaderLabels(["Vai", "Model đã lưu", "Giọng đọc", "Khóa", "Trạng thái"])
        self.cast_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cast_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.cast_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.cast_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.cast_table.currentCellChanged.connect(self._refresh_voice_details)
        self.cast_stack.addWidget(self.cast_table)
        self.voice_groups = QTreeWidget()
        self.voice_groups.setHeaderLabels(["Giọng đã lưu / Vai", "Số vai"])
        self.voice_groups.setAccessibleName("Nhóm vai theo giọng đã lưu")
        self.voice_groups.setUniformRowHeights(True)
        self.voice_groups.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.voice_groups.currentItemChanged.connect(self._select_voice_member)
        self.cast_stack.addWidget(self.voice_groups)
        self.cast_view.currentIndexChanged.connect(self.cast_stack.setCurrentIndex)
        layout.addWidget(self.cast_stack, 1)
        actions = QHBoxLayout()
        self.voice_picker = QComboBox()
        self.voice_picker.setAccessibleName("Giọng cho vai đang chọn")
        self.voice_picker.setEditable(True)
        self.voice_picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.voice_picker.setMinimumContentsLength(15)
        self.voice_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        completer = self.voice_picker.completer()
        assert completer is not None
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.voice_picker.currentIndexChanged.connect(self._change_cast_voice)
        actions.addWidget(self.voice_picker, 1)
        self.cast_lock = CheckBox("Khóa")
        self.cast_lock.toggled.connect(self._change_cast_lock)
        actions.addWidget(self.cast_lock)
        self.save_cast_btn = PushButton("Lưu vai")
        self.save_cast_btn.clicked.connect(lambda: self._save_cast_row(self.cast_table.currentRow()))
        actions.addWidget(self.save_cast_btn)
        self.preview_voice_btn = PushButton("Nghe câu mẫu")
        self.preview_voice_btn.clicked.connect(self._preview_voice)
        actions.addWidget(self.preview_voice_btn)
        layout.addLayout(actions)
        self.omni_voice_details = QGroupBox("Giọng OmniVoice đang chọn")
        details = QFormLayout(self.omni_voice_details)
        self.omni_voice_description = QLabel()
        self.omni_voice_description.setWordWrap(True)
        self.omni_voice_description.setTextFormat(Qt.TextFormat.PlainText)
        self.omni_voice_description.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.omni_voice_description.setAccessibleName("Mô tả giọng OmniVoice")
        self.omni_voice_sample = PlainTextEdit()
        self.omni_voice_sample.setReadOnly(True)
        self.omni_voice_sample.setMaximumHeight(50)
        self.omni_voice_sample.setAccessibleName("Lời câu mẫu OmniVoice")
        details.addRow("Mô tả giọng", self.omni_voice_description)
        details.addRow("Lời câu mẫu", self.omni_voice_sample)
        layout.addWidget(self.omni_voice_details)
        return tab

    def _build_export_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.export_ver = QComboBox()
        self.export_ver.addItem("Bản dịch", "target")
        self.export_ver.addItem("Bản gốc", "original")
        self.export_ver.currentIndexChanged.connect(self._refresh_exports)
        row.addWidget(QLabel("Phiên bản audio"))
        row.addWidget(self.export_ver)
        self.play_audio_btn = PushButton("Phát MP3 chương")
        self.play_audio_btn.clicked.connect(lambda: self._play_selected_audio())
        self.open_audio_btn = PushButton("Mở thư mục audio")
        self.open_audio_btn.clicked.connect(self._open_audio_folder)
        self.open_txt_btn = PushButton("Mở bản dịch .txt")
        self.open_txt_btn.clicked.connect(self._open_epub_translation)
        for button in (self.play_audio_btn, self.open_audio_btn, self.open_txt_btn):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        self.production_summary = BodyLabel()
        layout.addWidget(self.production_summary)
        self.audio_table = style_table(TableWidget())
        self.audio_table.setColumnCount(5)
        self.audio_table.setHorizontalHeaderLabels(["Chương", "Phân tích", "Dịch", "Audio", "Tệp MP3"])
        self.audio_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.audio_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        def play_chapter(row: int, _column: int) -> None:
            self._play_selected_audio(row)
        self.audio_table.cellDoubleClicked.connect(play_chapter)
        self.audio_table.currentCellChanged.connect(self._update_playback_target)
        self.audio_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.audio_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.audio_table, 1)
        self.playback_target = BodyLabel('Chọn chương rồi bấm Phát MP3 chương để nghe ngay bên dưới.')
        self.playback_target.setTextFormat(Qt.TextFormat.PlainText)
        self.playback_target.setWordWrap(True)
        layout.addWidget(self.playback_target)
        exports = QHBoxLayout()
        exports.addWidget(QLabel("Xuất toàn bộ dữ liệu hiện hành của bộ truyện"), 1)
        self.export_profile_btn = PushButton("Xuất hồ sơ .md…")
        self.export_profile_btn.clicked.connect(self._export_profile)
        self.export_txt_btn = PushButton("Xuất bản dịch .txt…")
        self.export_txt_btn.clicked.connect(self._export_translation)
        exports.addWidget(self.export_profile_btn)
        exports.addWidget(self.export_txt_btn)
        layout.addLayout(exports)
        return tab

    def _open_selected_project(self) -> None:
        item = self.recent_list.currentItem()
        if item and not item.isHidden():
            self._open_project(False, folder=item.data(Qt.ItemDataRole.UserRole))

    def _filter_library(self) -> None:
        query = self.library_search.text().strip().casefold()
        visible = 0
        for row in range(self.recent_list.count()):
            item = self.recent_list.item(row)
            item.setHidden(query not in (item.text() + " " + item.toolTip()).casefold())
            visible += not item.isHidden()
        if self.recent_list.count():
            self.recent_hint.setText(f"{visible} / {self.recent_list.count()} dự án · Nhấp đúp hoặc Enter để mở."
                                     if visible else "Không có dự án khớp tìm kiếm.")
        self._update_library_menu()

    def _filter_chapters(self) -> None:
        query = self.chapter_search.text().strip().casefold()
        visible = 0
        for row in range(self.chapters_list.count()):
            item = self.chapters_list.item(row)
            item.setHidden(query not in item.text().casefold())
            visible += not item.isHidden()
        self.chapter_count.setText(f"{visible} / {self.chapters_list.count()} chương")

    def _filter_spans(self) -> None:
        query = self.span_search.text().strip().casefold()
        mode = self.span_filter.currentData()
        visible = 0
        for row, span in enumerate(self._spans):
            speaker = self.spans_table.item(row, 2)
            matches = query in (span.text + " " + (span.translation or "") + " "
                                + (speaker.text() if speaker else "")).casefold()
            matches = matches and (mode == "all" or mode == "review" and (span.stale or span.role == "review")
                                   or mode == "missing" and not span.translation
                                   or mode == "manual" and span.id in self._manual_translations)
            self.spans_table.setRowHidden(row, not matches)
            visible += bool(matches)
        self.span_count.setText(f"{visible} / {len(self._spans)} đoạn")
        if self.spans_table.currentRow() < 0 or self.spans_table.isRowHidden(self.spans_table.currentRow()):
            row = next((i for i in range(len(self._spans)) if not self.spans_table.isRowHidden(i)), -1)
            self.spans_table.setCurrentCell(row, 0)

    def _filter_glossary(self) -> None:
        count = filter_table(self.glossary_table, self.glossary_search.text())
        self.glossary_hint.setText(f"{count} / {self.glossary_table.rowCount()} thuật ngữ · Cả bộ, ngôn ngữ đích. Sửa ô rồi bấm Lưu.")

    def _filter_facts(self) -> None:
        query = self.fact_search.text().strip().casefold()
        for row in range(self.facts_table.rowCount()):
            values = [_table_item(self.facts_table, row, col).text() for col in range(5)]
            matches = query in " ".join(values).casefold()
            for combo, col in ((self.fact_chapter, 0), (self.fact_category, 1), (self.fact_source, 4)):
                selected = combo.currentData()
                matches = matches and (selected is None or selected == values[col])
            self.facts_table.setRowHidden(row, not matches)

    def _show_fact(self, row: int, *_args: object) -> None:
        if row < 0:
            self.fact_details.clear()
            return
        values = [self.facts_table.item(row, col) for col in range(5)]
        if all(item is not None for item in values):
            self.fact_details.setPlainText("\n\n".join(item.text() for item in values if item is not None))

    def _select_character(self, row: int, *_args: object) -> None:
        item = self.chars_table.item(row, 0)
        if item is None:
            return
        char_id = int(item.text())
        name = _table_item(self.chars_table, row, 1).text()
        aliases = _table_item(self.chars_table, row, 2).text()
        self.character_details.setText(f"{name} · ID {char_id}\nBiệt danh: {aliases or 'Chưa có'}")
        self.dialogue_character.setCurrentIndex(self.dialogue_character.findData(char_id))

    def _filter_cast(self) -> None:
        text = self.cast_search.text()
        filter_table(self.cast_table, text)
        query = text.strip().casefold()
        for index in range(self.voice_groups.topLevelItemCount()):
            group = self.voice_groups.topLevelItem(index)
            assert group is not None
            any_visible = False
            for child_index in range(group.childCount()):
                child = group.child(child_index)
                assert child is not None
                match = query in (group.text(0) + " " + child.text(0)).casefold()
                child.setHidden(not match)
                any_visible = any_visible or match
            group.setHidden(not any_visible)
        if self.cast_table.currentRow() < 0 or self.cast_table.isRowHidden(self.cast_table.currentRow()):
            row = next((i for i in range(self.cast_table.rowCount()) if not self.cast_table.isRowHidden(i)), -1)
            self.cast_table.setCurrentCell(row, 0)

    def _select_voice_member(self, item: QTreeWidgetItem | None, _previous: QTreeWidgetItem | None = None) -> None:
        if item is None:
            return
        role = item.data(0, Qt.ItemDataRole.UserRole)
        for row in range(self.cast_table.rowCount()):
            if _table_item(self.cast_table, row, 0).data(Qt.ItemDataRole.UserRole) == role:
                self.cast_table.setCurrentCell(row, 0)
                return

    def _change_cast_voice(self) -> None:
        row = self.cast_table.currentRow()
        item = self.cast_table.item(row, 2)
        if item is not None and not self._busy():
            voice_id = self.voice_picker.currentData() or ""
            item.setData(Qt.ItemDataRole.UserRole, voice_id)
            item.setText(self.voice_picker.currentText())
            _table_item(self.cast_table, row, 4).setText("Chưa lưu")
            self._refresh_voice_metadata()

    def _change_cast_lock(self, checked: bool) -> None:
        item = self.cast_table.item(self.cast_table.currentRow(), 3)
        if item is not None and not self._busy():
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            _table_item(self.cast_table, self.cast_table.currentRow(), 4).setText("Chưa lưu")

    def _update_playback_target(self, *_args: object) -> None:
        row = self.audio_table.currentRow()
        item = self.audio_table.item(row, 0)
        available = item is not None and self._output_available.get(item.data(Qt.ItemDataRole.UserRole), False)
        self.play_audio_btn.setEnabled(bool(available))
        label = item.text() if item is not None else "Chưa chọn chương trong bảng"
        self.playback_target.setText(f'Nghe trong ứng dụng: {label} · {self.export_ver.currentText()}')
        self.play_audio_btn.setToolTip(label if available else "Chương trong bảng chưa có tệp MP3.")

    def _update_workspace_context(self, *_args: object) -> None:
        index = self.tabs.currentIndex()
        self.workspace_title.setText(self.section_nav.item(index).text())
        chapter = self._current_chapter()
        scope = chapter.title if index == 0 and chapter is not None else {
            0: "Chọn chương", 1: "Hồ sơ của cả bộ", 2: "Vai của bản đọc đã chọn", 3: "Tất cả tập và lần chạy đang mở"
        }[index]
        self.workspace_scope.setText(scope)
        self.workspace_scope.setToolTip(scope)
        if self._quick_project and self.project is not None:
            self._update_header()

    def _read_project(self) -> Project | None:
        return self._reader if self._busy() else self.project

    def _target_lang(self) -> str:
        project = self._read_project()
        assert project is not None
        return project.setting("target_language", "vi")

    def _source_lang(self) -> str:
        project = self._read_project()
        assert project is not None
        return project.setting("source_language", "en")

    def _version_for(self, kind: str, combo_value: str = "target") -> str:
        if kind == "analyze":
            return ""
        if kind == "audio" and combo_value == "original":
            return "original"
        return self._target_lang()

    def _open_address_editor(self) -> bool:
        if self.project is None or self._busy() or not self._save_translation_drafts():
            return False
        from .address_editor import open_address_editor

        accepted = bool(open_address_editor(self.project, self._target_lang(), self))
        self._refresh_all(refresh_glossary=False)
        return accepted

    def _review_identity(self) -> None:
        project = self.project
        if self._busy() or project is None or not project.pending_identity_pairs():
            return
        dialog = IdentityReviewDialog(project, on_open_address=self._open_address_editor, parent=self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
        self._refresh_all(refresh_glossary=False)

    def _review_address(self, *, auto_continue: bool = False) -> None:
        project = self.project
        if self._busy() or not self._quick_project or project is None or self._quick_mode():
            return
        if self._open_address_editor():
            project.set_setting("quick_address_reviewed", "1")
            self._refresh_all(refresh_glossary=False)
            if auto_continue and not self._closing and self._quick_action in {"address", "prepare", "translate"}:
                self._advance_epub()
        else:
            self._set_progress("Đã tạm dừng xem quy tắc xưng hô. Nhấn Tiếp tục để chạy phần còn lại.")


    def import_epub(self, path: Path | str) -> None:
        project = self.project
        if project is None:
            _warn(self, "Mở hoặc tạo dự án trước khi thêm EPUB/PDF.")
            return
        if self._busy():
            _warn(self, "Đợi tác vụ đang chạy kết thúc hoặc tạm dừng trước.")
            return
        epub = Path(path)
        if not epub.is_file() or epub.suffix.lower() not in {'.epub', '.pdf'}:
            _warn(self, f"Tệp EPUB/PDF không hợp lệ hoặc không tồn tại: {epub}")
            return
        first = not self._volume_titles
        defaults = self._MachineDefaults(self.machine)
        initial = {k: defaults.setting(k) for k in self._QUICK_DEFAULTS} if first else {}

        def import_volume(_progress: _Progress) -> int:
            if epub.suffix.lower() == '.epub':
                drafts, source = load_epub(epub)
            else:
                drafts, source = load_story(epub), None
            volume = project.append_volume(epub, drafts)
            if first:
                for key, value in initial.items():
                    if value and not project.setting(key):
                        project.set_setting(key, value)
                if source and not project.setting('source_language'):
                    try:
                        code = language_code(source)
                    except ValueError:
                        pass
                    else:
                        project.set_setting('source_language', code)
                if not project.setting('target_language'):
                    project.set_setting('target_language', TARGET)
                if project.setting('target_language') == TARGET:
                    project.set_setting('quick_import_state', 'ready')
            return volume

        def select_volume(volume_id: int) -> None:
            if self._run_volume is not None:
                self._run_volume = volume_id
                project.set_setting('quick_run_volume', str(volume_id))
                self._refresh_all()
            if first:
                self._quick_project = self._target_lang() == TARGET
                self._refresh_all()
            self._select_chapter(next(c for c in self._chapters if c.volume_id == volume_id))
            self.tabs.setCurrentIndex(0)
            self._set_progress(f"Đã thêm tập {volume_id}: {self._volume_titles[volume_id]}. Nhấn Tiếp tục khi sẵn sàng.")

        self._set_progress(f"Đang thêm tập: {epub.name}")
        self._start_worker(import_volume, select_volume, stage="append")

    def _append_epub(self) -> None:
        if self.project is None or self._busy():
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Thêm tập vào dự án", "", "Sách điện tử (*.epub *.pdf)")
        if filename:
            self.import_epub(filename)

    def _delete_volume(self) -> None:
        project = self.project
        chapter = self._current_chapter()
        if project is None or self._busy() or chapter is None or not self._save_translation_drafts():
            return
        volume = chapter.volume_id
        label = f'Tập {volume}: {self._volume_titles[volume]}'
        count = sum(c.volume_id == volume for c in self._chapters)
        if not _ask(self, f'Xóa vĩnh viễn «{label}» khỏi dự án?\n\n'
                    f'App sẽ xóa bản nguồn đã nhập, {count} chương đang mở và tất cả các lần chạy của tập này, gồm bản dịch và MP3. '
                    'Tệp TXT tự động có chứa tập này cũng sẽ bị xóa nếu chưa sửa tay.\n\n'
                    'Giữ lại dự án, các tập khác, giọng đã gán và tệp gốc bên ngoài dự án.'):
            return
        try:
            self.audio_player.clear()
            project.delete_volume(volume)
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            _warn(self, str(exc))
        else:
            if self._run_volume == volume:
                self._run_volume = None
                project.set_setting('quick_run_volume', '')
            self._set_progress(f'Đã xóa {label}.')
        self._quick_project = self._target_lang() == TARGET
        self._quick_action = ''
        self._quick_roles = {}
        self._refresh_all()
        if not self._chapters:
            self.append_epub_btn.setFocus()

    def _show_volume_summary(self) -> None:
        chapter = self._current_chapter()
        if self.project is None or self._busy() or chapter is None:
            return
        try:
            text = volume_summary(self.project, chapter.volume_id)
        except (OSError, sqlite3.Error, ValueError) as exc:
            _warn(self, f"Không đọc được tóm tắt: {exc}")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Tóm tắt tập {chapter.volume_id}: {self._volume_titles[chapter.volume_id]}")
        layout = QVBoxLayout(dialog)
        view = PlainTextEdit()
        view.setAccessibleName("Tóm tắt tập đang chọn")
        view.setReadOnly(True)
        view.setPlainText(text or "Chưa có tóm tắt. Hãy phân tích chương của tập này trước.")
        layout.addWidget(view)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Đóng")
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(640, 420)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()


    def _refresh_recent_projects(self, opened: Path | None = None) -> None:
        paths = self.machine.value('projects/recent', [], type=list)
        assert _is_string_list(paths)
        if opened is not None:
            paths = [str(opened), *(p for p in paths if Path(p) != opened)]
            self.machine.setValue('projects/recent', paths)
        recent = (Path(path) / 'project.db' for path in paths)
        roots = list(dict.fromkeys([
            *(db.parent for db in recent if os.path.isfile(db)),
            *(db.parent for db in sorted(self._library_dir.glob('*/project.db'))
              if not db.parent.name.startswith('.') and db.is_file()),
        ]))
        adopted = legacy_runs.adopted_paths(roots)
        roots = [p for p in roots if p not in adopted]
        groups = legacy_runs.discover_legacy(roots)
        self._legacy_groups = {str(g.paths[0]): g for g in groups}
        grouped = {p for g in groups for p in g.paths[1:]}
        self.switch_menu.clear()
        self.recent_list.clear()
        for root in roots:
            if root in grouped:
                continue
            path = str(root)
            group = self._legacy_groups.get(path)
            label = (f'{group.title} · Nhập {len(group.paths)} lần chạy cũ…' if group
                     else project_library.display_title(root))
            summary = '' if group else '\n' + project_library.progress_summary(root)
            item = QListWidgetItem(label + summary, self.recent_list)
            item.setSizeHint(QSize(0, 76))
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            if opened is None or Path(path) != opened:
                action = self.switch_menu.addAction(label.replace('&', '&&'))
                action.setToolTip(path)
                action.triggered.connect(lambda checked=False, p=path: self._open_project(False, folder=p))
        self.switch_menu.setEnabled(bool(self.switch_menu.actions()))
        has_recent = bool(self.recent_list.count())
        self.recent_list.setVisible(has_recent)
        self.recent_hint.setText('Nhấp đúp hoặc nhấn Enter để mở một bộ truyện.' if has_recent else
                                 'Chưa có sách nào. Thả EPUB/PDF vào cửa sổ hoặc bấm Chọn EPUB / PDF.')
        self._filter_library()

    def _update_library_menu(self) -> None:
        item = self.recent_list.currentItem()
        selected = bool(item and not item.isHidden())
        self.open_recent_btn.setEnabled(selected and not self._busy())
        can_delete = selected and item.data(Qt.ItemDataRole.UserRole) not in self._legacy_groups
        self.library_menu_btn.setVisible(can_delete)
        self.library_menu_btn.setEnabled(not self._busy())

    def _rename_project(self) -> None:
        project = self.project
        if project is None or self._busy():
            return
        title, ok = QInputDialog.getText(self, 'Đổi tên dự án', 'Tên bộ truyện:',
            text=project.setting('project_title', project.root.name))
        if not ok:
            return
        try:
            title = project_library.checked_title(title)
            project.set_setting('project_title', title)
        except (ValueError, sqlite3.Error) as exc:
            _warn(self, str(exc))
            return
        self.project_lbl.setText(title)
        self._refresh_recent_projects(project.root)

    def _import_legacy_group(self, group: legacy_runs.LegacyGroup) -> None:
        title, ok = QInputDialog.getText(self, 'Nhập các lần chạy cũ', 'Tên bộ truyện:', text=group.title)
        if not ok:
            return
        title = project_library.checked_title(title)
        choices = ['Chọn bản chính…', *(str(p) for p in group.paths)]
        selected, ok = QInputDialog.getItem(self, 'Chọn bản chính cho EPUB',
            'Bản nào chứa kết quả bạn muốn giữ làm bản chính?', choices, 0, False)
        if not ok or selected not in choices[1:]:
            return
        if not _ask(self, f'Nhập {len(group.paths)} lần chạy của EPUB vào «{title}»?\n\n'
                    f'Bản chính: {selected}\n\nApp tạo bản sao trên máy, không xóa thư mục cũ và không gọi API.'):
            return
        dest = project_library.destination(self._library_dir)
        def copy(progress: _Progress) -> Project:
            progress('Đang sao chép các lần chạy cũ…')
            legacy_runs.import_legacy(group, Path(selected), dest, title)
            return Project(dest)
        def imported(project: Project) -> None:
            self._set_project(project)
            notes = legacy_runs.import_warnings(dest)
            if notes:
                _info(self, '\n'.join(notes[:4]) + f'\n\nChi tiết: {dest / "legacy-import.json"}')
        self._start_worker(copy, imported, stage='import')

    def _delete_project(self) -> None:
        if self._busy() or not self._save_translation_drafts():
            return
        item = self.recent_list.currentItem()
        if self.project is None and not item:
            return
        root = self.project.root if self.project else Path(item.data(Qt.ItemDataRole.UserRole))
        if self.project is None and str(root) in self._legacy_groups:
            return
        db = root / 'project.db'
        try:
            if (not root.is_absolute() or root.resolve(strict=True) != root or root == root.parent
                    or any(p.resolve().is_relative_to(root) for p in (self._library_dir, Path.home(), Path.cwd()))
                    or not db.is_file() or db.resolve() != db):
                raise ValueError('Không thể xóa: đây không phải thư mục dự án riêng biệt.')
            identity = db.stat()
            title = project_library.display_title(root)
            typed, confirmed = QInputDialog.getText(self, 'Xóa vĩnh viễn dự án',
                f'Toàn bộ thư mục sau sẽ bị xóa, không qua Thùng rác:\n{root}\n\n'
                'Bao gồm các tập đã nhập, bản dịch, MP3 và mọi tệp khác trong thư mục.\n'
                f'Nhập đúng tên bộ truyện «{title}» để xác nhận:')
            if not confirmed:
                return
            if typed != title:
                raise ValueError('Tên bộ truyện không khớp. Chưa xóa dự án.')
            if root.resolve(strict=True) != root or db.resolve() != db or not os.path.samestat(identity, db.stat()):
                raise ValueError('Thư mục dự án đã thay đổi. Chưa xóa dữ liệu.')
            def raise_error(exc: OSError) -> NoReturn:
                raise exc
            for parent, dirs, files in os.walk(root, onerror=raise_error):
                parent_path = Path(parent)
                if (parent_path != root
                        and not project_runs.is_internal_run_dir(root, parent_path)
                        and any(f.casefold() == 'project.db' for f in files)):
                    raise ValueError(f'Thư mục chứa dự án khác: {parent}. Hãy chuyển dự án đó ra ngoài trước.')
                for dirname in dirs:
                    child = Path(parent, dirname)
                    attrs = getattr(child.lstat(), 'st_file_attributes', 0)
                    if child.is_symlink() or attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT or child.is_mount():
                        raise ValueError(f'Hãy chuyển liên kết thư mục ra ngoài trước khi xóa: {child}')
            if self.project is None:
                with Project(root) as selected:
                    selected.volumes()
            else:
                self._set_project(None)
            staged = root.with_name(f'.storyaudiobook-delete-{uuid4().hex}')
            root.rename(staged)
        except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
            _warn(self, str(exc))
            return
        paths = self.machine.value('projects/recent', [], type=list)
        assert _is_string_list(paths)
        self.machine.setValue('projects/recent', [p for p in paths if Path(p) != root])
        self._refresh_recent_projects()
        try:
            shutil.rmtree(staged)
        except OSError as exc:
            _warn(self, f'Chưa xóa hết dữ liệu. Kiểm tra tệp còn lại tại:\n{staged}\n\n{exc}')

    def _set_project(self, opened: Project | None, name: str = '') -> None:
        if self._busy():
            if opened is not None and opened is not self.project:
                opened.close()
            return
        if not self._prepare_project_change():
            if opened is not None and opened is not self.project:
                opened.close()
            return
        if self.project is not None and self.project is not opened:
            self.project.close()
        self.project = opened
        saved_volume = opened.setting('quick_run_volume') if opened is not None else ''
        self._run_volume = next((v.id for v in opened.volumes() if str(v.id) == saved_volume), None) if opened else None
        if opened is not None:
            self._refresh_recent_projects(opened.root)
        self._quick_project = bool(opened and self._target_lang() == TARGET)
        self._quick_roles = {}
        self._voices_cache.clear()
        self._catalog_engine = str(self.machine.value("tts/engine", "vieneu"))
        self._catalog_state.clear()
        self._output_available.clear()
        self._execution_phase = None
        self._pipeline_error = False
        self._chapters_by_id.clear()
        self._spans_by_id.clear()
        self._manual_translations.clear()
        self.cast_table.setRowCount(0)
        self._quick_action = ""
        self._translation_drafts.clear()
        self._editing_span_id = None
        with QSignalBlocker(self.conversion_mode):
            self.conversion_mode.setCurrentIndex(self.conversion_mode.findData(
                opened.setting('conversion_mode', 'edit') if opened else 'edit'))
        self._set_progress("")
        self.progress_log.clear()
        self.project_lbl.setText(opened.setting('project_title', name or opened.root.name) if opened else '')
        self.project_lbl.setToolTip(str(opened.root) if opened else '')
        with QSignalBlocker(self.chapters_list), QSignalBlocker(self.spans_table):
            self.chapters_list.clear()
            self.spans_table.setRowCount(0)
        self._chapters = []
        self._visible_chapters = []
        self._volume_titles.clear()
        self._audio_rows.clear()
        with QSignalBlocker(self.volume_combo):
            self.volume_combo.clear()
        self._spans = []
        self.source_edit.clear()
        self.translation_input.clear()
        self.segments_btn.setChecked(False)
        self.dialogue_character.clear()
        self.audio_table.setRowCount(0)
        self.tabs.setCurrentIndex(0)
        self._refresh_all()
        if self._run_volume is not None:
            chapter = next((c for c in self._chapters if c.volume_id == self._run_volume), None)
            if chapter is not None:
                self._select_chapter(chapter)

    def _run_header_action(self, *, all_volumes: bool = False) -> None:
        if not self._save_translation_drafts():
            return
        self._auto_running = False
        if self._quick_mode() and self._quick_action != 'uncertain':
            try:
                self._render_config()
            except ValueError as exc:
                self._set_progress(f'Thiết lập giọng đọc trước khi chạy: {exc}', recovery=self.settings_action)
                return
            self._auto_running = True
        self._continue_epub(None if all_volumes else self._header_volume())

    def _header_volume(self) -> int | None:
        return self.volume_combo.currentData() if len(self._volume_titles) > 1 else self._run_volume

    def _continue_epub(self, volume: int | None) -> None:
        project = self.project
        if project is None or self._busy() or not self._quick_project:
            return
        if volume != self._run_volume:
            try:
                project.set_setting('quick_run_volume', '' if volume is None else str(volume))
            except sqlite3.Error as exc:
                self._set_progress(f"Không lưu được phạm vi xử lý: {exc}")
                return
            self._run_volume = volume
            self._refresh_all()
        if self._quick_action == "uncertain":
            self._retry_epub()
        else:
            self._advance_epub()

    def _refresh_epub_action(self) -> None:
        if not self._quick_project or self._busy():
            return
        project = self.project
        assert project is not None
        self._quick_action = self._epub_action(project, self._run_volume)

    def _epub_action(self, project: Project, volume: int | None) -> str:
        chapters = _workflow.included_chapters(self._chapters, volume)
        if not chapters:
            return ""
        legacy = not any(project.db.execute(
            "SELECT 1 FROM chapter_runs WHERE chapter=? AND kind='phase' LIMIT 1", (c.id,)
        ).fetchone() for c in chapters)
        if (legacy and all(project.status(c.id, "analyze", "") == "done"
                           and not needs_scene(project, c.id)
                           and project.status(c.id, "translate", TARGET) == "done"
                           and project.audio_current(c.id, TARGET) for c in chapters)
                and (volume is not None and len(self._volume_titles) > 1
                     or (project.output_root / quick_export_name(project)).is_file())):
            return "finished"
        phase = self._pending_phase(project, volume)
        phase_kinds: dict[int, tuple[tuple[str, str], ...]] = {
            1: (("analyze", ""), ("scene", ""), ("script", TARGET), ("script_translation", TARGET),
                ("reconcile", TARGET), ("translate", TARGET), ("address", TARGET), ("voice", TARGET)),
            2: (("translate", TARGET), ("script", TARGET), ("script_translation", TARGET),
                ("reconcile", TARGET), ("address", TARGET)),
            3: (),
        }
        kinds = phase_kinds[phase]
        uncertain = bool(_workflow.uncertain_work(project, chapters, (("prescan", ""),))) or any(
            project.status(c.id, kind, version) == "uncertain" for c in chapters for kind, version in kinds)
        if uncertain or (phase == 1 and has_uncertain_voice(project, TARGET, volume)):
            return "uncertain"
        state = _workflow.phase_state(project, phase, volume, engine=str(self.machine.value("tts/engine", "vieneu")))
        if state == "approved":
            return "finished"
        if state == "done":
            return {1: "review", 2: "translation_review", 3: "audio_review"}[phase]
        if phase in {1, 2} and (project.setting('conversion_mode') != 'quick' and project.setting('goal_mode') != '1'
                           and project.setting("quick_manual_address") == "1"
                           and project.setting("quick_address_reviewed") != "1"):
            return "address"
        return {1: "prepare", 2: "translate", 3: "render"}[phase]

    def _pending_phase(self, project: Project, volume: int | None) -> int:
        return next((phase for phase in (1, 2, 3)
                     if _workflow.phase_state(project, phase, volume,
                                              engine=str(self.machine.value("tts/engine", "vieneu"))) != "approved"), 3)

    def _advance_epub(self) -> None:
        if self._busy() or not self._quick_project:
            return
        if self.project is None:
            return
        self._refresh_epub_action()
        self._update_controls()
        if not self._quick_action:
            return
        if self._quick_action == "finished":
            self._show_epub_exports()
        elif self._quick_action == "uncertain":
            self._set_progress("Máy chủ có thể đã xử lý và tính phí. Chưa tự động gửi lại.")
        elif self._quick_action == "address":
            self._review_address(auto_continue=True)
        elif self._quick_action == "translate":
            self._start_epub_translation()
        elif self._quick_action == "render":
            self._start_epub_render()
        elif self._quick_action in {'review', 'translation_review', 'audio_review'}:
            phase = self._pending_phase(self.project, self._run_volume)
            if self._auto_running:
                self._after_phase(phase)
            elif (phase == 1 and self.tabs.currentWidget() is self.cast_tab and self._voices_cache.get(TARGET)
                  or phase == 2 and self.tabs.currentIndex() == 0
                  or phase == 3 and self.tabs.currentWidget() is self.export_tab):
                self.phase_nav.setCurrentIndex(phase - 1)
                self._approve_phase()
            else:
                self._show_phase_review(phase)
        else:
            self._start_epub_prepare()

    def _after_phase(self, phase: int) -> None:
        if self.project is None or self._closing:
            return
        if not self._auto_running or not self._quick_mode() or self._tasks.is_paused():
            self._auto_running = False
            self._show_phase_review(phase)
            return
        try:
            _workflow.approve_phase(self.project, phase, self._run_volume,
                                    engine=str(self.machine.value('tts/engine', 'vieneu')))
        except (ValueError, sqlite3.Error) as exc:
            self._auto_running = False
            self._show_phase_review(phase)
            self._set_progress(f'Cần kiểm tra bước {phase}: {exc}', recovery=self.error_log_action)
            return
        self._refresh_all(refresh_glossary=False)
        if phase == 3:
            self._auto_running = False
            self._show_epub_exports()
        else:
            QTimer.singleShot(0, self._continue_automatic)

    def _continue_automatic(self) -> None:
        if self._auto_running and self._quick_mode() and not self._busy() and not self._closing:
            self._advance_epub()

    def _retry_epub(self) -> None:
        if self._busy() or self._quick_action != "uncertain":
            return
        if _ask(self, "Máy chủ có thể đã xử lý và tính phí. Xác nhận gửi lại phần chưa rõ?"):
            self._auto_running = self._quick_mode()
            assert self.project is not None
            phase = self._pending_phase(self.project, self._run_volume)
            if phase == 1:
                self._start_epub_prepare(retry_uncertain=True)
            elif phase == 2:
                self._start_epub_translation(retry_uncertain=True)

    def _start_epub_prepare(self, *, retry_uncertain: bool = False,
                            chapter_id: int | None = None, restart: bool = False) -> None:
        project = self.project
        if not self._quick_project or project is None or self._busy():
            return
        if self._quick_action == "uncertain" and not retry_uncertain:
            return
        try:
            tts = self._tts_config()
            chapters = _workflow.included_chapters(self._chapters, self._run_volume)
            needs_chat = restart or any(project.status(c.id, "analyze", "") != "done"
                                        or needs_scene(project, c.id) for c in chapters) or (
                not voice_roles(project, self._run_volume).keys() <= project.voice_assignments(TARGET, tts.engine).keys()
            )
            client = self._chat_client() if needs_chat else None
        except (ValueError, ChatError) as exc:
            self._set_progress(f"Mở Cài đặt để tiếp tục: {exc}", recovery=self.settings_action)
            return
        if client is not None and not self._require_consent(client):
            self._auto_running = False
            self._set_progress("Chưa cấp quyền gửi truyện đến máy chủ. Nhấn Tiếp tục khi sẵn sàng.")
            return

        self._voices_cache.pop(TARGET, None)

        def done(voices: list[Voice]) -> None:
            self._voices_cache[TARGET] = voices
            self._refresh_epub_action()
            self._after_phase(1)

        volume_id = self._run_volume
        if restart:
            self.audio_player.clear()
        self.phase_nav.setCurrentIndex(0)
        self._set_progress('Bước 1/3 · Đang chuẩn bị bản dịch, nhân vật và giọng đọc…')
        self._start_worker(
            lambda progress: prepare_book(project, client, tts, progress, self._tasks.is_paused,
                                          retry_uncertain=retry_uncertain, volume_id=volume_id,
                                          chapter_id=chapter_id, restart=restart,
                                          voice_cache_path=self._voice_cache_path),
            done, stage="prepare", chat=client,
        )

    def _start_epub_translation(self, *, retry_uncertain: bool = False,
                                chapter_id: int | None = None, restart: bool = False) -> None:
        project = self.project
        if not self._quick_project or project is None or self._busy() or self._closing:
            return
        needs_chat = restart or any(project.status(c.id, "translate", TARGET) != "done"
                                   for c in _workflow.included_chapters(self._chapters, self._run_volume))
        try:
            client = self._chat_client() if needs_chat else None
        except (ValueError, ChatError) as exc:
            self._set_progress(f"Mở Cài đặt để tiếp tục: {exc}", recovery=self.settings_action)
            return
        if client is not None and not self._require_consent(client):
            self._auto_running = False
            self._set_progress("Chưa cấp quyền gửi truyện đến máy chủ. Phase 2 chưa chạy.")
            return
        volume_id = self._run_volume
        engine = str(self.machine.value("tts/engine", "vieneu"))
        self.phase_nav.setCurrentIndex(1)
        self._set_progress('Bước 2/3 · Đang kiểm tra bản dịch…')
        self._start_worker(
            lambda progress: _workflow.translate_book(
                project, client, progress, self._tasks.is_paused, retry_uncertain=retry_uncertain,
                engine=engine, volume_id=volume_id, chapter_id=chapter_id, restart=restart,
            ),
            lambda _result: self._after_phase(2), stage='prepare', chat=client,
        )

    def _show_epub_review(self) -> None:
        self.cast_ver.setCurrentIndex(0)
        self._refresh_cast()
        self.tabs.setCurrentWidget(self.cast_tab)
        self._set_progress('Bước 1/3 · Kiểm tra nhân vật và giọng đọc, rồi bấm Duyệt giọng và bản dịch.')
        self._update_header()
        if not self._voices_cache.get(TARGET) and not self._busy():
            self._load_voices()

    def _show_phase_review(self, phase: int) -> None:
        self.phase_nav.setCurrentIndex(phase - 1)
        if phase == 1:
            self._show_epub_review()
        elif phase == 2:
            self.tabs.setCurrentIndex(0)
            self._set_progress('Bước 2/3 · Đã dịch xong. Đọc và sửa nếu cần, rồi bấm Duyệt và tạo MP3.')
            self._update_controls()
        else:
            self._show_epub_exports()

    def _update_phase_controls(self) -> None:
        project = self._read_project()
        visible = self._quick_project and project is not None and bool(self._chapters)
        self.phase_controls.setVisible(visible)
        if not visible or project is None:
            return
        phase = self.phase_nav.currentIndex() + 1
        volume = self._run_volume
        chapters = _workflow.included_chapters(self._chapters, volume)
        scope = [c for c in self._chapters if volume is None or c.volume_id == volume]
        omitted = len(scope) - len(chapters)
        states = {number: _workflow.phase_state(project, number, volume,
                                               engine=str(self.machine.value('tts/engine', 'vieneu')))
                  for number in (1, 2, 3)}
        names = ('Giọng', 'Bản dịch', 'Audio')
        labels = {'pending': 'chưa xong', 'done': 'chờ duyệt', 'approved': 'đã duyệt'}
        active = self._execution_phase if self._busy() else None
        for number, name in enumerate(names, 1):
            state = 'đang chạy' if number == active else labels[states[number]]
            self.phase_nav.setTabText(number - 1, f'{number}. {name} · {state}')
        current_audio = sum(project.audio_current(c.id, TARGET) for c in chapters)
        progress = f'{current_audio}/{len(chapters)} chương chọn có audio hiện hành'
        if omitted:
            progress += f' · {omitted} chương bỏ qua hoặc không có nội dung'
        if self._pipeline_error:
            progress += ' · Đã dừng do lỗi, mở hướng dẫn xử lý để tiếp tục'
        elif current_audio and states[3] == 'pending':
            progress += ' · Cần kiểm tra quy trình hiện tại; tệp đã có vẫn nghe được'
        self.phase_status.setText(progress)
        ready = bool(chapters) and not self._busy() and all(states[n] == 'approved' for n in range(1, phase))
        current = self._current_chapter()
        editing = not self._quick_mode()
        self.phase_nav.setEnabled(not self._busy())
        self.retry_phase_btn.setVisible(editing)
        self.retry_phase_btn.setEnabled(ready)
        self.retry_phase_btn.setToolTip(f'Chạy lại bước {phase}. Có xác nhận trước khi xóa kết quả hoặc gọi AI.')
        self.retry_chapter_btn.setVisible(editing and phase in {1, 2})
        self.retry_chapter_btn.setEnabled(ready and current is not None and current in chapters)

    def _hydrate_voices_from_cache(self, language: str) -> bool:
        if self.machine.value("tts/engine", "vieneu") == "omnivoice":
            omni_voices = list_omnivoice_voices(self._omni_voice_dir(), language)
            if omni_voices:
                self._voices_cache[language] = omni_voices
                base_count = sum(1 for v in omni_voices if not v.base_voice_id and not v.emotion)
                emotion_count = len(omni_voices) - base_count
                self._catalog_state[language] = (
                    f"Đã nạp {base_count} giọng gốc và {emotion_count} mẫu cảm xúc cho {language} từ thư mục giọng."
                    if emotion_count else f"Đã nạp {base_count} giọng cho {language} từ thư mục giọng."
                )
                return True
        if self._voices_cache.get(language):
            return True
        if not self._voice_cache_path.is_file():
            return False
        try:
            cached = load_cached_voices(self._voice_cache_path, self._tts_config(), language)
        except (OSError, ValueError):
            return False
        if not cached:
            return False
        self._voices_cache[language] = cached
        self._catalog_state[language] = f"Đã nạp {len(cached)} giọng cho {language} (từ bộ nhớ đệm)."
        return True

    def _on_phase_tab_clicked(self, index: int) -> None:
        if index != 0 or self._busy() or self.project is None:
            return
        if self._hydrate_voices_from_cache(TARGET):
            self._refresh_cast()
            return
        engine = str(self.machine.value("tts/engine", "vieneu"))
        if (engine, TARGET) in self._catalog_auto_attempted:
            return
        self._catalog_auto_attempted.add((engine, TARGET))
        self.tabs.setCurrentWidget(self.cast_tab)
        self._load_voices(silent_config_error=True)

    def _view_phase(self, index: int) -> None:
        if self._busy() or self.project is None:
            return
        if index == 0 and self._hydrate_voices_from_cache(TARGET):
            self._refresh_cast()
        self.tabs.setCurrentIndex({0: 2, 1: 0, 2: 3}[index])
        self._update_phase_controls()

    def _approve_phase(self) -> None:
        project = self.project
        if project is None or self._busy():
            return
        phase = self.phase_nav.currentIndex() + 1
        if phase == 1:
            self._hydrate_voices_from_cache(TARGET)
            if not self._reviewing_epub() or not self._voices_cache.get(TARGET):
                self._show_epub_review()
                return
            self._approve_and_render()
            return
        try:
            _workflow.approve_phase(project, phase, self._run_volume,
                                    engine=str(self.machine.value("tts/engine", "vieneu")))
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_all(refresh_glossary=False)
        if phase == 2:
            self._start_epub_render()
        else:
            self._show_epub_exports()

    def _restart_phase(self, *, chapter_only: bool = False) -> None:
        project = self.project
        if project is None or self._busy() or not self._quick_project:
            return
        self._auto_running = False
        phase = self.phase_nav.currentIndex() + 1
        volume = self._run_volume
        chapter = self._current_chapter() if chapter_only else None
        chapters = _workflow.included_chapters(self._chapters, volume)
        if not chapters or (chapter_only and (phase == 3 or chapter not in chapters)):
            return
        if any(_workflow.phase_state(project, previous, volume,
                                     engine=str(self.machine.value("tts/engine", "vieneu"))) != "approved"
               for previous in range(1, phase)):
            return
        scope = chapter.title if chapter is not None else (f"toàn tập {volume}" if volume else "cả bộ")
        reset_notice = (
            "Xóa toàn bộ kết quả xử lý trong phạm vi này, kể cả bản dịch và phân vai sửa tay, MP3, "
            "trạng thái duyệt và registry phát sinh từ các tập này. Giữ nguồn và bản nguồn đã sửa. "
            "Các tập ngoài phạm vi và các phiên bản khác được giữ nguyên. "
            "Phân tích lại toàn bộ EPUB/PDF trong phạm vi trước khi dịch.\n\n"
            if phase == 1 and chapter is None else
            "Kết quả tự động và trạng thái duyệt phía sau cần cập nhật. Giữ sửa tay và giọng đã lưu.\n\n"
        )
        if not _ask(self, f'Chạy lại bước {phase} cho {scope}?\n\n{reset_notice}'
                    "Yêu cầu AI có thể tính phí lại."):
            return
        self._run_volume = volume
        project.set_setting("quick_run_volume", "" if volume is None else str(volume))
        chapter_id = chapter.id if chapter is not None else None
        if phase == 1:
            self._start_epub_prepare(retry_uncertain=True, chapter_id=chapter_id, restart=True)
        elif phase == 2:
            self._start_epub_translation(retry_uncertain=True, chapter_id=chapter_id, restart=True)
        else:
            self._start_epub_render(restart=True)

    def _approve_and_render(self) -> None:
        project = self.project
        if project is None or self._busy() or not self._reviewing_epub():
            return
        try:
            tts = self._tts_config()
            identity = model_identity(tts)
        except (OSError, ValueError) as exc:
            self._set_progress(f"Kiểm tra Cài đặt, rồi duyệt lại: {exc}", recovery=self.settings_action)
            return
        valid_ids = {voice.id for voice in self._voices_cache.get(TARGET, [])
                     if not voice.base_voice_id and not voice.emotion}
        allowed, share = voice_policy(project, tts.engine, TARGET)
        saved = project.voice_assignments(TARGET, tts.engine)
        choices: dict[str, str] = {}
        for row in range(self.cast_table.rowCount()):
            role = _table_item(self.cast_table, row, 0).data(Qt.ItemDataRole.UserRole)
            voice = _table_item(self.cast_table, row, 2).data(Qt.ItemDataRole.UserRole)
            if voice not in valid_ids:
                _warn(self, f"Chọn giọng hợp lệ cho vai '{self._quick_roles[role]}'.")
                return
            if voice != saved.get(role, ("", "", False))[1] and allowed is not None and voice not in allowed:
                _warn(self, "Giọng mới không có trong whitelist đã lưu. Chọn lại giọng cho vai này.")
                return
            choices[role] = voice
        assert choices.keys() == self._quick_roles.keys()
        if not share:
            assignments = {role: value[1] for role, value in saved.items()}
            assignments.update(choices)
            for role, voice in choices.items():
                if voice != saved.get(role, ("", "", False))[1] and any(
                        other != role and assigned == voice for other, assigned in assignments.items()):
                    _warn(self, "Giọng mới đã dùng cho vai khác. Bật tùy chọn Cho phép dùng chung giọng trong Cài đặt để dùng chung.")
                    return
        for role, voice in choices.items():
            project.set_voice(TARGET, role, identity, voice, True)
        for row in range(self.cast_table.rowCount()):
            _table_item(self.cast_table, row, 4).setText("Đã lưu")
        try:
            _workflow.approve_phase(project, 1, self._run_volume, engine=tts.engine)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_all(refresh_glossary=False)
        self._start_epub_translation()

    def _render_config(self) -> TtsConfig:
        if shutil.which("ffmpeg") is None:
            raise ValueError("Không tìm thấy FFmpeg trong PATH. Cài FFmpeg có libmp3lame.")
        return self._tts_config()

    def _start_epub_render(self, tts: TtsConfig | None = None, *, restart: bool = False) -> None:
        project = self.project
        if not self._quick_project or project is None or self._busy():
            return
        try:
            config = tts if tts is not None else self._render_config()
        except ValueError as exc:
            self._set_progress(f"Kiểm tra Cài đặt và FFmpeg để tiếp tục: {exc}", recovery=self.settings_action)
            return
        volume_id = self._run_volume
        if restart:
            self.audio_player.clear()
        self.phase_nav.setCurrentIndex(2)
        self._set_progress('Bước 3/3 · Đang tạo MP3 từng chương…')
        self._start_worker(
            lambda progress: render_book(project, config, progress, self._tasks.is_paused,
                                         volume_id=volume_id, restart=restart),
            lambda _result: self._after_phase(3), stage='render',
        )

    def _show_epub_exports(self) -> None:
        self.export_ver.setCurrentIndex(0)
        self._refresh_exports()
        self.tabs.setCurrentWidget(self.export_tab)
        if self._run_volume is not None and len(self._volume_titles) > 1:
            row = self._audio_rows.get((self._run_volume, self.export_ver.currentIndex()))
            if row is not None:
                self.audio_table.selectRow(row)
                self.audio_table.scrollToItem(_table_item(self.audio_table, row, 0))
            self._set_progress(f'Đã tạo MP3 cho tập {self._run_volume}. Chưa xuất TXT của cả bộ.')
        else:
            self._set_progress('Đã tạo MP3 và bản dịch TXT.')
        if self._quick_action == "audio_review":
            self._set_progress('Bước 3/3 · Đã tạo MP3. Nghe kiểm tra rồi bấm Hoàn tất bản audio.')
        self._update_controls()

    def _audio_lang(self, version: str) -> str:
        return self._source_lang() if version == "original" else version

    def _current_chapter(self) -> Chapter | None:
        item = self.chapters_list.currentItem()
        return self._chapters_by_id.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _busy(self) -> bool:
        return self._tasks.busy

    def _toggle_chapter_included(self) -> None:
        chapter = self._current_chapter()
        project = self.project
        if project is None or chapter is None or self._busy():
            return
        try:
            with project.script_transaction():
                project.db.execute('UPDATE chapters SET included=? WHERE id=?',
                                   (not chapter.included, chapter.id))
                _workflow.invalidate_phases(project, 1, [c for c in self._chapters
                                                        if c.volume_id == chapter.volume_id])
        except (sqlite3.Error, ValueError) as exc:
            _warn(self, str(exc))
            return
        self._refresh_all()
        self._set_progress(f"{'Đã bỏ qua' if chapter.included else 'Đã chọn lại'} chương: {chapter.title}. "
                           "Giữ nguyên nguồn và kết quả cũ. Bấm Tiếp tục khi sẵn sàng.")

    def _omni_voice_dir(self) -> Path:
        return self._library_dir / "omnivoice-voices"

    def _tts_config(self) -> TtsConfig:
        engine = str(self.machine.value("tts/engine", "vieneu"))
        python = str(self.machine.value("tts/python", "")).strip()
        model = str(self.machine.value("tts/model", "")).strip()
        device = str(self.machine.value("tts/device", "cpu"))
        hf_cache = str(self.machine.value("tts/hf_cache", "")).strip()
        return TtsConfig(
            engine=engine,
            python=Path(python or "."),
            model=Path(model or "."),
            device=device,
            hf_cache=Path(hf_cache) if engine != "omnivoice" and hf_cache else None,
            voice_dir=self._omni_voice_dir() if engine == "omnivoice" else None,
        )

    def _open_usage(self) -> None:
        if self._usage_dialog is None:
            self._usage_dialog = UsageDialog(self._usage_path, self)
        self._usage_dialog.refresh()
        self._usage_dialog.show()
        self._usage_dialog.raise_()
        self._usage_dialog.activateWindow()

    @Slot(str, object, object, object)
    def _record_usage(self, kind: str, incoming: int | None, outgoing: int | None, context: UsageContext) -> None:
        try:
            totals = record_usage(self._usage_path, kind, incoming, outgoing, **context)
        except (OSError, sqlite3.Error):
            self.stats_action.setToolTip('Không lưu được số token của yêu cầu này.')
            return
        self._show_usage(totals)
        if self._usage_dialog is not None and self._usage_dialog.isVisible():
            self._usage_dialog.refresh()

    def _show_usage(self, totals: tuple[int, int, int] | None = None) -> None:
        try:
            incoming, outgoing, missing = usage_totals(self._usage_path) if totals is None else totals
        except (OSError, sqlite3.Error):
            self.stats_action.setToolTip("Không đọc hoặc lưu được bộ đếm token.")
            return
        text = f"Token đã ghi nhận: vào {incoming:,} · ra {outgoing:,} · tổng {incoming + outgoing:,}"
        if missing:
            text += f" · {missing:,} yêu cầu thiếu số liệu"
        self.stats_action.setToolTip(text.replace(",", "."))

    def _chat_client(self) -> ChatClient:
        assert self.project is not None
        config = ChatConfig(
            self.project.setting("base_url"),
            self.project.setting("model"),
            self.project.setting("mode", "prompt"),
            streaming={"1": True, "0": False}.get(self.project.setting("streaming")),
            reasoning_effort=self.project.setting("reasoning_effort", "medium"),
        )
        return ChatClient(config, get_secret(config.base_url), on_usage=self.usage_received.emit)

    def _require_consent(self, client: ChatClient) -> bool:
        assert self.project is not None
        base = client.config.base_url
        if self.project.has_consent(base):
            return True
        if not _ask(
            self,
            "Cho phép gửi toàn bộ văn bản tập EPUB/PDF để pre-scan nhân vật và POV, "
            "sau đó gửi các chương và ngữ cảnh cần thiết khi dịch? "
            "Với bộ nhiều tập, ngữ cảnh gồm registry và có thể gồm tóm tắt các tập trước. "
            "Khi phân vai, AI nhận tên vai, mẫu lời đọc và danh mục giọng nếu chọn từ danh mục. "
            "OmniVoice tạo WAV trên máy và không gửi WAV đi.\n\n"
            f"Đích nhận cho dự án này: {base}",
        ):
            return False
        self.project.allow_endpoint(base)
        return True

    def _open_project(self, create: bool, *, folder: str | None = None) -> None:
        if self._busy():
            _warn(self, "Đợi tác vụ đang chạy kết thúc hoặc tạm dừng trước.")
            return
        if not self._save_translation_drafts():
            return
        try:
            if create:
                title, ok = QInputDialog.getText(self, 'Tạo dự án', 'Tên bộ truyện:')
                if not ok:
                    return
                opened = project_library.create_named(self._library_dir, title)
            elif folder in self._legacy_groups:
                self._import_legacy_group(self._legacy_groups[folder])
                return
            elif folder and (Path(folder) / 'project.db').is_file():
                opened = Project(Path(folder))
            else:
                _warn(self, f'Không tìm thấy dự án tại {folder}. Hãy đưa thư mục dự án về vị trí này.')
                return
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            _warn(self, str(exc))
            return
        self._set_project(opened)
        if not self._chapters:
            self._set_progress("Chưa có tập nào. Chọn Thêm tập EPUB/PDF để bắt đầu.")
            self.append_epub_btn.setFocus()
        if not self._busy():
            if self._quick_action == "finished":
                self._show_epub_exports()
            elif self._quick_action == "uncertain":
                self._set_progress("Máy chủ có thể đã xử lý và tính phí. Chưa tự động gửi lại.")

    def _import_story(self) -> None:
        if self.project is None or self._busy():
            return
        if self.project.chapters():
            _warn(self, "Dự án đã có truyện. Tạo dự án khác để nhập truyện mới.")
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self, "Chọn tệp truyện", "", "Truyện (*.txt *.epub *.pdf)"
        )
        if not path_str:
            return
        path = Path(path_str)
        encoding: str | None = None
        while True:
            try:
                drafts = load_story(path, encoding=encoding)
                break
            except ValueError as exc:
                if path.suffix.lower() != ".txt":
                    _warn(self, str(exc))
                    return
                choices = ["utf-8", "utf-16", "cp1252", "gb18030", "big5"]
                picked, ok = QInputDialog.getText(
                    self,
                    "Bảng mã TXT",
                    f"{exc}\n\nNhập bảng mã để thử lại (gợi ý: {', '.join(choices)}):",
                    text=encoding or "cp1252",
                )
                if not ok or not picked.strip():
                    return
                encoding = picked.strip()
        dialog = ChapterDialog(drafts, self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            values = dialog.values()
        finally:
            dialog.deleteLater()
        try:
            self.project.import_book(path, values)
        except (OSError, ValueError) as exc:
            _warn(self, str(exc))
            return
        defaults = self._MachineDefaults(self.machine)
        for key in self._QUICK_DEFAULTS:
            val = defaults.setting(key)
            if val and not self.project.setting(key):
                self.project.set_setting(key, val)
        if not self.project.setting('target_language'):
            self.project.set_setting('target_language', TARGET)
        if self.project.setting('target_language') == TARGET:
            self.project.set_setting('quick_import_state', 'ready')
        self._quick_project = self._target_lang() == TARGET
        self._refresh_all()

    def _edit_chapters(self) -> None:
        if self.project is None or self._busy() or not self._save_translation_drafts():
            return
        chapters = self.project.chapters()
        if not chapters:
            return
        drafts = [DraftChapter(c.title, c.text, c.included) for c in chapters]
        dialog = ChapterDialog(drafts, self)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            values = dialog.values()
        finally:
            dialog.deleteLater()
        try:
            self.project.edit_chapters(values)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_all()

    def _open_settings(self, *, section: str = "") -> None:
        if self._busy():
            return
        project = self.project
        defaults = self._MachineDefaults(self.machine)
        tts_keys = ("tts/engine", "tts/python", "tts/model", "tts/device", "tts/hf_cache")
        old_tts = [self.machine.value(key) for key in tts_keys]
        dialog = SettingsDialog(project if project is not None else defaults, self.machine, self,
                                log_root=project.root if project else self._library_dir,
                                omni_voice_dir=self._omni_voice_dir(),
                                voice_cache_path=self._voice_cache_path)
        dialog.usage_received.connect(self._record_usage)
        if section:
            target_section = "Giọng đọc offline" if section == "Giọng được phép dùng" else section
            matches = dialog.section_nav.findItems(target_section, Qt.MatchFlag.MatchExactly)
            if matches:
                dialog.section_nav.setCurrentItem(matches[0])
        if project is None or self._quick_project:
            dialog.target.setText(TARGET)
            dialog.target.setEnabled(False)
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            has_voice_policy_drafts = bool(dialog.voice_policy_drafts)
        finally:
            dialog.key.clear()
            dialog.deleteLater()
        tts_changed = old_tts != [self.machine.value(key) for key in tts_keys]
        if project is not None:
            for key in self._QUICK_DEFAULTS:
                defaults.set_setting(key, project.setting(key))
            if self._quick_project and tts_changed:
                project.set_setting(_workflow.voice_approval_key(project, self._run_volume), '0')
                _workflow.invalidate_phases(project, 1, _workflow.included_chapters(self._chapters, self._run_volume))
        if tts_changed:
            self._voices_cache.clear()
            self._catalog_state.clear()
            self._catalog_auto_attempted.clear()
        if tts_changed or not self._quick_project:
            self._refresh_all()
        elif has_voice_policy_drafts:
            self._refresh_cast()
        self._set_progress("Đã cập nhật cài đặt.")
        self._update_readiness()

    def _refresh_all(self, *, refresh_glossary: bool = True) -> None:
        self._refresh_chapters()
        self._refresh_epub_action()
        self._refresh_profile(refresh_glossary=refresh_glossary)
        self._refresh_cast()
        self._refresh_exports()
        self._update_controls()

    def _refresh_epub_after_edit(self, phase: int = 1, *, all_chapters: bool = False,
                                chapter_ids: set[int] | None = None) -> None:
        if self._quick_project and self.project is not None:
            current = self._current_chapter()
            chapters = self._chapters if all_chapters else ([current] if current is not None else [])
            if chapter_ids is not None:
                chapters = [chapter for chapter in self._chapters if chapter.id in chapter_ids]
            with self.project.db:
                self.project.db.executemany(
                    "UPDATE chapter_runs SET state='done' WHERE chapter=? AND kind='phase' AND version=? AND state='approved'",
                    ((c.id, str(phase)) for c in chapters),
                )
            _workflow.invalidate_phases(self.project, phase + 1, chapters)
        previous = self._quick_action
        self._refresh_epub_action()
        if self._quick_action != previous:
            self._refresh_cast()

    def _refresh_chapters(self, *, reload: bool = True, chapter_id: int | None = None) -> None:
        project = self._read_project()
        previous = self._current_chapter()
        volume_id = self.volume_combo.currentData()
        if reload:
            self._chapters = project.chapters() if project is not None else []
            self._chapters_by_id = {chapter.id: chapter for chapter in self._chapters}
            volumes = {v.id: v.title for v in project.volumes()} if project is not None else {}
            if self._volume_titles != volumes:
                self._volume_titles = volumes
                with QSignalBlocker(self.volume_combo):
                    self.volume_combo.clear()
                    for number, title in self._volume_titles.items():
                        label = f"Tập {number} · {title}"
                        self.volume_combo.addItem(label, number)
                        self.volume_combo.setItemData(self.volume_combo.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
                    self.volume_combo.setCurrentIndex(max(0, self.volume_combo.findData(volume_id)))
                volume_id = self.volume_combo.currentData()
        self.volume_combo.setToolTip(self.volume_combo.currentText())
        self._visible_chapters = [c for c in self._chapters if c.volume_id == volume_id]
        entries: list[tuple[object, str, str]] = []
        if project is not None:
            target = self._target_lang()
            for ordinal, chapter in enumerate(self._visible_chapters, 1):
                statuses = [(kind, _STATUS_LABELS.get(project.status(chapter.id, kind, version),
                                                    project.status(chapter.id, kind, version)))
                            for kind, version in (("analyze", ""), ("translate", target), ("audio", target))]
                prefix = "[Bỏ qua] " if not chapter.included else ""
                label = f"{ordinal}. {prefix}{chapter.title}"
                detail = " · ".join(f"{_KINDS[kind]}: {state}" for kind, state in statuses)
                entries.append((chapter.id, label, f"{label}\n{detail}"))
        _set_list_items(self.chapters_list, entries)
        self._filter_chapters()
        row = self.chapters_list.currentRow()
        if chapter_id is not None:
            row = next((i for i, c in enumerate(self._visible_chapters) if c.id == chapter_id), row)
        if row < 0 and entries:
            row = 0
        if row != self.chapters_list.currentRow():
            with QSignalBlocker(self.chapters_list):
                self.chapters_list.setCurrentRow(row)
        current_item = self.chapters_list.currentItem()
        changed = self._current_chapter() != previous
        if current_item and (changed or chapter_id is not None):
            self.chapters_list.scrollToItem(current_item)
        if changed:
            self._on_chapter_changed(row)
        else:
            self._refresh_spans()

    def _select_chapter(self, chapter: Chapter) -> None:
        with QSignalBlocker(self.volume_combo):
            self.volume_combo.setCurrentIndex(self.volume_combo.findData(chapter.volume_id))
        self._refresh_chapters(reload=False, chapter_id=chapter.id)

    def _on_volume_changed(self, _index: int) -> None:
        self._refresh_chapters(reload=False)

    def _on_chapter_changed(self, _row: int) -> None:
        chapter = self._current_chapter()
        self.source_edit.setPlainText(chapter.text if chapter is not None else "")
        self._refresh_spans(chapter_changed=True)
        self._update_workspace_context()
        self._update_controls()

    def _refresh_spans(self, *, chapter_changed: bool = False) -> None:
        project = self._read_project()
        chapter = self._current_chapter()
        previous = None if chapter_changed else self._current_span()
        self._spans = project.spans(chapter.id, self._target_lang()) if project and chapter else []
        self._spans_by_id = {span.id: span for span in self._spans}
        self._manual_translations = {row[0] for row in project.db.execute(
            "SELECT t.span FROM translations t JOIN spans s ON s.id=t.span "
            "WHERE s.chapter=? AND t.language=? AND t.edited IS NOT NULL", (chapter.id, self._target_lang())
        )} if project is not None and chapter is not None else set()
        chars = {i: name for i, name, _ in project.characters()} if project else {}
        edit_role = self.role_combo.currentData()
        roles: list[tuple[str, tuple[str, int | None]]] = [("Người kể", ("narrator", None)),
                 ("Đám đông", ("crowd", None)),
                 ("Vai phụ nam", ("extra_male", None)),
                 ("Vai phụ nữ", ("extra_female", None))]
        roles.extend((f"Nhân vật: {name}", ("character", char_id)) for char_id, name in chars.items())
        roles.extend((f"Người kể: {name}", ("narrator", char_id)) for char_id, name in chars.items())
        if roles != [(self.role_combo.itemText(i), self.role_combo.itemData(i))
                     for i in range(self.role_combo.count())]:
            self.role_combo.clear()
            for label, role in roles:
                self.role_combo.addItem(label, role)

        table = self.spans_table
        scroll = table.verticalScrollBar().value()
        selected_row = next((row for row, span in enumerate(self._spans)
                             if previous is not None and span.id == previous.id), -1)
        if selected_row < 0 and self._spans:
            selected_row = 0
        chapter_warnings = (
            project.db.execute(
                'SELECT start, end, message FROM script_warnings WHERE chapter=? ORDER BY code',
                (chapter.id,),
            ).fetchall()
            if project and chapter
            else []
        )
        with QSignalBlocker(table):
            table.setRowCount(len(self._spans))
            for row, span in enumerate(self._spans):
                speaker = _ROLE_LABELS.get(span.role, span.role)
                if span.role in {"character", "narrator"} and span.character_id is not None:
                    name = chars.get(span.character_id, f"#{span.character_id}")
                    speaker = f"Người kể: {name}" if span.role == "narrator" else name
                if span.segment_type in {"narration", "inner_thought"} and project is not None:
                    bound = voice_role_for_span(project, span)
                    if bound.startswith("character:"):
                        speaker = f"Người kể: {chars.get(int(bound.partition(':')[2]), bound)}"
                if span.segment_type == "inner_thought":
                    speaker = f"Nội tâm: {speaker}"
                flags: list[str] = []
                if span.manual:
                    flags.append("tay")
                if span.stale:
                    flags.append("cần xem lại")
                warnings = [
                    message
                    for w_start, w_end, message in chapter_warnings
                    if w_start < span.end and w_end > span.start
                ]
                if warnings:
                    flags.append("kiểm tra danh tính")
                _set_table_row(table, row, (
                    f"{span.start}–{span.end}", span.text.strip().replace("\n", " ")[:120], speaker,
                    (span.translation or "").replace("\n", " ")[:120], ", ".join(flags),
                ))
                _table_item(table, row, 0).setData(Qt.ItemDataRole.UserRole, span.id)
                _table_item(table, row, 1).setToolTip(span.text)
                _table_item(table, row, 3).setToolTip(span.translation or "Chưa có bản dịch")
                _table_item(table, row, 2).setToolTip(
                    f"ID: {span.speaker_id}\nPOV: {span.pov_type} · {span.pov_character_id or 'không gắn nhân vật'}"
                    + (f"\nCảm xúc: {span.emotion}" if span.emotion else "")
                )
                _table_item(table, row, 4).setToolTip("\n".join(warnings))
            if selected_row >= 0 and table.currentRow() != selected_row:
                table.setCurrentCell(selected_row, max(0, table.currentColumn()))
        for column in (0, 2, 4):
            table.resizeColumnToContents(column)

        selected_span = self._current_span()
        if previous is not None and selected_span is not None and previous.id == selected_span.id:
            self._show_span(selected_span, reveal=False, reset_translation=previous.translation != selected_span.translation)
            if previous.role == selected_span.role and previous.character_id == selected_span.character_id:
                edit_index = self.role_combo.findData(edit_role)
                if edit_index >= 0:
                    self.role_combo.setCurrentIndex(edit_index)
        else:
            self._show_span(selected_span, reveal=chapter_changed or previous is not None, reset_translation=True)
        table.verticalScrollBar().setValue(0 if chapter_changed else scroll)
        self._filter_spans()

    def _current_span(self) -> Span | None:
        item = self.spans_table.item(self.spans_table.currentRow(), 0)
        return self._spans_by_id.get(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _update_span_controls(self, span: Span | None) -> None:
        editable = span is not None and not self._busy()
        self.segments_btn.setEnabled(bool(self._spans))
        if not self._spans:
            self.segments_btn.setChecked(False)
        self.role_combo.setEnabled(editable)
        self.save_role_btn.setEnabled(editable)
        self.translation_input.setReadOnly(not editable)
        self.preview_span_btn.setEnabled(editable and bool(span and span.translation))
        self.save_tr_btn.setEnabled(editable)
        needs_confirmation = bool(span and span.stale and span.translation)
        self.confirm_tr_btn.setVisible(needs_confirmation)
        self.confirm_tr_btn.setEnabled(editable and needs_confirmation)
        row = self.spans_table.currentRow()
        self.previous_span_btn.setEnabled(row > 0)
        self.next_span_btn.setEnabled(0 <= row < self.spans_table.rowCount() - 1)
        self.span_context.setText(f'Đoạn {row + 1}/{len(self._spans)} · Alt+↑ / Alt+↓' if span else 'Chưa chọn đoạn')

    def _on_span_changed(self, row: int, _col: int = -1, previous_row: int = -1, _previous_col: int = -1) -> None:
        if row == previous_row and row >= 0:
            return
        span = self._current_span()
        self._show_span(span)

    def _move_span(self, delta: int) -> None:
        row = self.spans_table.currentRow() + delta
        while 0 <= row < self.spans_table.rowCount() and self.spans_table.isRowHidden(row):
            row += delta
        if 0 <= row < self.spans_table.rowCount():
            self.spans_table.setCurrentCell(row, 0)

    def _translation_changed(self) -> None:
        if self._editing_span_id is not None and not self._busy():
            self._translation_drafts[self._editing_span_id] = self.translation_input.toPlainText()
            self.translation_save_status.setText('Đang chờ lưu… · Ctrl+S lưu ngay')
            self._translation_save_timer.start()

    def _save_translation_drafts(self) -> bool:
        self._translation_save_timer.stop()
        if not self._translation_drafts:
            return True
        if self.project is None or self._busy():
            return False
        try:
            chapter_ids = {chapter for span_id in self._translation_drafts for chapter, in self.project.db.execute(
                'SELECT chapter FROM spans WHERE id=?', (span_id,))}
            with self.project.script_transaction():
                for span_id, text in self._translation_drafts.items():
                    self.project.set_translation(span_id, self._target_lang(), text)
        except (ValueError, sqlite3.Error) as exc:
            self.translation_save_status.setText('Chưa lưu được · Bản nháp vẫn giữ trong cửa sổ')
            self._set_progress(f'Không lưu được bản dịch: {exc}')
            return False
        self._translation_drafts.clear()
        self.translation_save_status.setText('Đã lưu · Ctrl+Z hoàn tác')
        self._refresh_epub_after_edit(2, chapter_ids=chapter_ids)
        return True

    def _show_span(self, span: Span | None, *, reveal: bool = True, reset_translation: bool = True) -> None:
        self._update_span_controls(span)
        self._editing_span_id = span.id if span else None
        project = self._read_project()
        evidence = project.scene_evidence(span.id) if span and project else ""
        self.role_combo.setToolTip(f"Căn cứ gán vai theo cảnh: {evidence}" if evidence else "")
        if span is None:
            with QSignalBlocker(self.translation_input):
                self.translation_input.clear()
            self.source_edit.setExtraSelections([])
            return
        self.translation_input.setPlaceholderText('Đoạn đang chọn chưa có bản dịch.')
        target_data = (span.role, span.character_id)
        if span.role == "narrator" and span.pov_type == "first_person" and project is not None:
            bound = voice_role_for_span(project, span)
            if bound.startswith("character:"):
                target_data = ("narrator", int(bound.partition(':')[2]))
        index = next((i for i in range(self.role_combo.count())
                      if self.role_combo.itemData(i) == target_data), -1)
        if index < 0:
            index = next(i for i in range(self.role_combo.count())
                         if self.role_combo.itemData(i) == ("extra_male", None))
        self.role_combo.setCurrentIndex(index)
        translation = self._translation_drafts.get(span.id, span.translation or '')
        if reset_translation and self.translation_input.toPlainText() != translation:
            scroll = self.translation_input.verticalScrollBar().value()
            with QSignalBlocker(self.translation_input):
                self.translation_input.setPlainText(translation)
            if not reveal:
                self.translation_input.verticalScrollBar().setValue(scroll)
        if not reveal:
            return
        cursor = self.source_edit.textCursor()
        start_u16 = len(self.source_edit.toPlainText()[: span.start].encode("utf-16-le")) // 2
        end_u16 = len(self.source_edit.toPlainText()[: span.end].encode("utf-16-le")) // 2
        cursor.setPosition(start_u16)
        cursor.setPosition(end_u16, cursor.MoveMode.KeepAnchor)
        marker = QTextEdit.ExtraSelection()
        marker.cursor = QTextCursor(cursor)
        marker.cursor.clearSelection()
        marker.cursor.select(QTextCursor.SelectionType.LineUnderCursor)
        tint = themeColor()
        tint.setAlpha(24)
        marker.format.setBackground(tint)
        self.source_edit.setExtraSelections([marker])
        cursor.setPosition(start_u16)
        self.source_edit.setTextCursor(cursor)
        self.source_edit.ensureCursorVisible()

    def _save_speaker(self) -> None:
        span = self._current_span()
        if self.project is None or span is None or self._busy():
            return
        data: tuple[str, int | None] | None = self.role_combo.currentData()
        if not isinstance(data, tuple):
            return
        role, char_id = data
        try:
            self.project.set_speaker(span.id, role, char_id)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_spans()
        self._refresh_dialogue()
        self._refresh_epub_after_edit()
        self._refresh_exports()
        self._update_controls()

    def _save_translation(self) -> None:
        if not self._translation_drafts or not self._save_translation_drafts():
            return
        self._refresh_spans()
        self._refresh_exports()
        self._update_controls()

    def _confirm_translation(self) -> None:
        span = self._current_span()
        if self.project is None or span is None or self._busy():
            return
        try:
            self.project.confirm_translation(span.id, self._target_lang())
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_spans()
        self._refresh_epub_after_edit(2)
        self._refresh_exports()
        self._update_controls()

    def _refresh_profile(self, *, refresh_glossary: bool = True) -> None:
        project = self._read_project()
        chars = project.characters() if project else []
        by_id = {char_id: name for char_id, name, _ in chars}
        self.chars_table.setRowCount(len(chars))
        for row, (char_id, name, aliases) in enumerate(chars):
            _set_table_row(self.chars_table, row, (str(char_id), name, aliases))

        for combo in (self.dialogue_character, self.merge_src, self.merge_dst):
            character_entries: list[tuple[str, int | None]] = [(f"{i}: {name}", i) for i, name, _ in chars]
            if combo is self.dialogue_character:
                character_entries.insert(0, ("Chọn nhân vật…", None))
            _set_combo_items(combo, character_entries)

        self._refresh_dialogue()
        suggestions = project.merge_suggestions() if project else []
        _set_list_items(self.suggest_list, [
            ((src, dst), f"{src}: {by_id.get(src, '?')} → {dst}: {by_id.get(dst, '?')}", "")
            for src, dst in suggestions
        ])
        self.review_identity_btn.setVisible(bool(project and project.pending_identity_pairs()))
        if refresh_glossary:
            glossary = project.glossary(self._target_lang()) if project else {}
            self.glossary_table.setRowCount(len(glossary))
            for row, pair in enumerate(glossary.items()):
                _set_table_row(self.glossary_table, row, pair)

        table = self.facts_table
        role = Qt.ItemDataRole.UserRole
        item = table.item(table.currentRow(), 0)
        key = item.data(role) if item is not None else None
        scroll = table.verticalScrollBar().value()
        facts = project.facts() if project else []
        self._facts_points = project.fact_locations() if project else []
        table.setRowCount(len(facts))
        selected_row = -1
        for row, (fact, point) in enumerate(zip(facts, self._facts_points)):
            _set_table_row(table, row, fact)
            identity = (*point, *fact[1:])
            item = _table_item(table, row, 0)
            if item.data(role) != identity:
                item.setData(role, identity)
            if identity == key:
                selected_row = row
        if selected_row != table.currentRow():
            table.setCurrentCell(selected_row, max(0, table.currentColumn()))
        table.verticalScrollBar().setValue(scroll)
        for combo, column, title in ((self.fact_chapter, 0, "Mọi chương"),
                                     (self.fact_category, 1, "Mọi loại"), (self.fact_source, 4, "Mọi nguồn")):
            entries: list[tuple[str, str | None]] = [(title, None), *((value, value) for value in dict.fromkeys(fact[column] for fact in facts))]
            _set_combo_items(combo, entries)
        filter_table(self.chars_table, self.character_search.text())
        self._filter_glossary()
        self._filter_facts()
        self._select_character(self.chars_table.currentRow())
        self._show_fact(self.facts_table.currentRow())

    def _refresh_dialogue(self) -> None:
        project = self._read_project()
        char_id = self.dialogue_character.currentData()
        entries: list[tuple[object, str, str]] = []
        if project is not None and char_id is not None:
            for chapter_id, title, span_id, text in project.db.execute(
                '''SELECT c.id, c.title, s.id, substr(c.text, s.start + 1, s.end - s.start)
                   FROM spans s JOIN active_chapters c ON c.id = s.chapter
                   WHERE s.character = ?
                   ORDER BY c.volume_id, c.id, s.start''',
                (char_id,),
            ):
                if text.strip():
                    quote = " ".join(text.split())
                    entries.append(((chapter_id, span_id), f"{title}: {quote[:120]}", quote))
        _set_list_items(self.dialogue_list, entries)

    def _jump_dialogue(self, item: QListWidgetItem) -> None:
        chapter_id, span_id = item.data(Qt.ItemDataRole.UserRole)
        for chapter in self._chapters:
            if chapter.id == chapter_id:
                self._select_chapter(chapter)
                self.tabs.setCurrentIndex(0)
                for span_row, span in enumerate(self._spans):
                    if span.id == span_id:
                        self.segments_btn.setChecked(True)
                        if self.spans_table.currentRow() == span_row:
                            self._show_span(span, reset_translation=False)
                        self.spans_table.setCurrentCell(span_row, 0)
                        self.spans_table.setFocus()
                        return

    def _apply_suggestion(self, item: QListWidgetItem) -> None:
        if self._busy():
            return
        pair: tuple[int, int] | list[int] | None = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            return
        src, dst = pair
        for combo, val in ((self.merge_src, src), (self.merge_dst, dst)):
            idx = combo.findData(val)
            if idx >= 0:
                combo.setCurrentIndex(idx)

    def _merge_characters(self) -> None:
        if self.project is None or self._busy():
            return
        src = self.merge_src.currentData()
        dst = self.merge_dst.currentData()
        if src is None or dst is None:
            return
        if not _ask(
            self,
            f"Gộp nhân vật {self.merge_src.currentText()} vào {self.merge_dst.currentText()}?",
        ):
            return
        try:
            self.project.merge_characters(int(src), int(dst))
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_all()

    def _add_glossary_row(self) -> None:
        if self._busy():
            return
        row = self.glossary_table.rowCount()
        self.glossary_table.insertRow(row)
        self.glossary_table.setItem(row, 0, QTableWidgetItem(""))
        self.glossary_table.setItem(row, 1, QTableWidgetItem(""))
        self.glossary_table.setCurrentCell(row, 0)
        self.glossary_table.setRowHidden(row, False)

    def _del_glossary_row(self) -> None:
        if self._busy():
            return
        row = self.glossary_table.currentRow()
        if row >= 0:
            self.glossary_table.removeRow(row)

    def _save_glossary(self) -> None:
        if self.project is None or self._busy():
            return
        entries: dict[str, str] = {}
        for row in range(self.glossary_table.rowCount()):
            src_item = self.glossary_table.item(row, 0)
            dst_item = self.glossary_table.item(row, 1)
            src = src_item.text().strip() if src_item else ""
            dst = dst_item.text().strip() if dst_item else ""
            if src or dst:
                entries[src] = dst
        try:
            self.project.replace_glossary(self._target_lang(), entries)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._refresh_spans()
        self._refresh_epub_after_edit(2, all_chapters=True)
        self._refresh_exports()
        self._update_controls()
        _info(self, "Đã lưu bảng thuật ngữ.")

    def _jump_fact(self, row: int, _col: int) -> None:
        if not (0 <= row < len(self._facts_points)):
            return
        chapter_id, codepoint = self._facts_points[row]
        for chapter in self._chapters:
            if chapter.id == chapter_id:
                self._select_chapter(chapter)
                self.tabs.setCurrentIndex(0)
                text = self.source_edit.toPlainText()
                u16 = len(text[:codepoint].encode("utf-16-le")) // 2
                cursor = self.source_edit.textCursor()
                cursor.setPosition(u16)
                self.source_edit.setTextCursor(cursor)
                self.source_edit.ensureCursorVisible()
                self.source_edit.setFocus()
                return

    def _reviewing_epub(self) -> bool:
        return self._quick_action == "review" and self.cast_ver.currentData() == "target"

    def _update_cast_controls(self) -> None:
        review = self._reviewing_epub()
        pro = not self._quick_mode()
        self.cast_controls.setVisible(True)
        omni = self.machine.value("tts/engine") == "omnivoice"
        self.omni_cast_controls.setVisible(omni)
        self.omni_voice_details.setVisible(omni)
        self.preview_voice_btn.setText("Nghe WAV mẫu" if omni else "Nghe câu mẫu")
        self.preview_voice_btn.setToolTip("Phát WAV mẫu đã lưu, không tạo lại giọng." if omni else "")
        for column in (1, 3, 4):
            self.cast_table.setColumnHidden(column, not pro)
        self.review_voices_btn.setVisible(
            self._quick_project and not review and not self._busy()
        )

    def _refresh_cast(self) -> None:
        table = self.cast_table
        role_data = Qt.ItemDataRole.UserRole
        item = table.item(table.currentRow(), 0)
        selected = item.data(role_data) if item is not None else None
        scroll = table.verticalScrollBar().value()
        pending = {_table_item(table, row, 0).data(role_data): (_table_item(table, row, 2).data(role_data),
                   _table_item(table, row, 3).checkState() == Qt.CheckState.Checked)
                   for row in range(table.rowCount()) if _table_item(table, row, 4).text() == "Chưa lưu"}
        self.cast_banner.clear()
        self._quick_roles = {}
        project = self._read_project()
        if project is None:
            table.setRowCount(0)
            self.voice_groups.clear()
            return
        engine = str(self.machine.value("tts/engine", "vieneu"))
        if self._catalog_engine != engine:
            self._voices_cache.clear()
            self._catalog_state.clear()
            self._catalog_auto_attempted.clear()
            self._catalog_engine = engine
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        if getattr(self, "_cast_version", None) != (engine, version):
            pending = {}
        self._cast_version = (engine, version)
        language = self._audio_lang(version)
        self._hydrate_voices_from_cache(language)
        review = self._reviewing_epub()
        if review:
            self._quick_roles = voice_roles(project, self._run_volume)
            roles = list(self._quick_roles.items())
        else:
            roles = list(voice_roles(project).items())
        saved = project.voice_assignments(version, engine)
        voices = {voice.id: voice for voice in self._voices_cache.get(language, [])}
        missing_saved: list[str] = []
        selected_row = -1
        groups: dict[tuple[str, str], list[tuple[str, str]]] = {}
        with QSignalBlocker(table), QSignalBlocker(self.voice_groups):
            table.setRowCount(len(roles))
            self.voice_groups.clear()
            for row, (role_key, label) in enumerate(roles):
                model, saved_voice, locked = saved.get(role_key, ("", "", False))
                voice_id, locked = pending.get(role_key, (saved_voice, locked))
                voice = voices.get(voice_id)
                voice_label = f'{voice.label} ({voice.language})' if voice else f'Giọng đã lưu · {voice_id[:6]}' if voice_id else 'Chưa gán'
                if saved_voice and voices and saved_voice not in voices:
                    missing_saved.append(f"{label}: {saved_voice}")
                status = "Chưa lưu" if role_key in pending else "Đã lưu" if saved_voice else "Chưa gán"
                _set_table_row(table, row, (label, model or "Chưa gán", voice_label, "", status))
                _table_item(table, row, 0).setData(role_data, role_key)
                _table_item(table, row, 1).setToolTip(model)
                _table_item(table, row, 2).setData(role_data, voice_id)
                _table_item(table, row, 2).setToolTip(voice_id)
                lock = _table_item(table, row, 3)
                lock.setFlags(lock.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                lock.setCheckState(Qt.CheckState.Checked if locked else Qt.CheckState.Unchecked)
                if role_key == selected:
                    selected_row = row
                groups.setdefault((model, saved_voice), []).append((role_key, label))
            for (model, voice_id), members in groups.items():
                voice = voices.get(voice_id)
                title = voice.label if voice else voice_id or "Chưa gán giọng"
                group = QTreeWidgetItem(self.voice_groups, [title, str(len(members))])
                group.setToolTip(0, f"{model}\n{voice_id}")
                for role_key, label in members:
                    child = QTreeWidgetItem(group, [label, ""])
                    child.setData(0, role_data, role_key)
                group.setExpanded(True)
            if roles:
                table.setCurrentCell(selected_row if selected_row >= 0 else 0, 0)
        table.verticalScrollBar().setValue(scroll)
        state = self._catalog_state.get(language, "")
        catalog = state or (f"Đã nạp {len(voices)} giọng cho {language}." if voices else
                            f"Chưa nạp danh mục {language}. Giữ nguyên giọng đã lưu.")
        self.catalog_status.setText(f"{engine} · Phân vai riêng theo engine. {catalog}")
        warnings: list[str] = []
        if missing_saved:
            warnings.append("Không có trong danh mục đang nạp: " + ", ".join(missing_saved))
        if review:
            count = review_count(project, self._run_volume)
            if count:
                warnings.append(f"{count} đoạn chưa rõ người nói. Xem Đọc và sửa trước khi duyệt.")
        self.cast_banner.setText("\n".join(warnings))
        self.cast_banner.setVisible(bool(warnings))
        self._filter_cast()
        self._refresh_voice_details()
        self._update_cast_controls()

    def _refresh_voice_details(self, *_args: object) -> None:
        row = self.cast_table.currentRow()
        item = self.cast_table.item(row, 2)
        voice_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        project = self._read_project()
        language = self._audio_lang(self._version_for("audio", str(self.cast_ver.currentData()))) if project else ""
        engine = str(self.machine.value("tts/engine", "vieneu"))
        allowed, _ = voice_policy(project, engine, language) if project else (None, False)
        with QSignalBlocker(self.voice_picker), QSignalBlocker(self.cast_lock):
            self.voice_picker.clear()
            self.voice_picker.addItem("Chọn giọng…", "")
            for voice in self._voices_cache.get(language, []):
                if voice.base_voice_id or voice.emotion:
                    continue
                if allowed is not None and voice.id not in allowed:
                    continue
                self.voice_picker.addItem(f"{voice.label} ({voice.language})", voice.id)
            index = self.voice_picker.findData(voice_id)
            if index < 0 and voice_id:
                saved_voice = next((v for v in self._voices_cache.get(language, []) if v.id == voice_id), None)
                label = saved_voice.label if saved_voice else voice_id
                self.voice_picker.addItem(f"Đã lưu, ngoài danh sách: {label}", voice_id)
                index = self.voice_picker.count() - 1
            self.voice_picker.setCurrentIndex(max(0, index))
            lock = self.cast_table.item(row, 3)
            self.cast_lock.setChecked(lock is not None and lock.checkState() == Qt.CheckState.Checked)
        self._refresh_voice_metadata()

    def _refresh_voice_metadata(self) -> None:
        row = self.cast_table.currentRow()
        item = self.cast_table.item(row, 2)
        voice_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        project = self._read_project()
        language = self._audio_lang(self._version_for("audio", str(self.cast_ver.currentData()))) if project else ""
        voice = next((v for v in self._voices_cache.get(language, []) if v.id == voice_id), None)
        self.omni_voice_details.setTitle(f"Giọng OmniVoice: {voice.label}" if voice else "Giọng OmniVoice đang chọn")
        self.omni_voice_description.setText(
            voice.description or "Giọng này chưa lưu mô tả, có thể là giọng cũ hoặc được nhập từ WAV."
            if voice else "Chọn một vai và nạp danh mục giọng để xem mô tả."
        )
        self.omni_voice_sample.setPlainText(voice.sample_text if voice else "")
        if voice:
            mappings = [f"{v.emotion}: {v.label}" for v in self._voices_cache.get(language, [])
                        if v.base_voice_id == voice.id]
            if mappings:
                self.omni_voice_description.setText(
                    self.omni_voice_description.text() + "\nMẫu cảm xúc đã lưu: " + "; ".join(mappings)
                    + ". Hội thoại tự chọn theo cảm xúc; thiếu mẫu dùng mẫu neutral rồi giọng gốc. Giọng kể không đổi."
                )
        self.add_emotion_sample_btn.setEnabled(
            self.project is not None and not self._busy() and item is not None
            and self.machine.value("tts/engine") == "omnivoice" and voice is not None
            and voice.language == language and not voice.base_voice_id and not voice.emotion
        )
        editable = project is not None and item is not None and not self._busy()
        self.voice_picker.setEnabled(editable)
        self.cast_lock.setEnabled(editable)
        self.save_cast_btn.setEnabled(editable)
        self.preview_voice_btn.setEnabled(editable and bool(voice_id))

    def _save_cast_row(self, row: int) -> None:
        if self.project is None or self._busy():
            return
        role_item = self.cast_table.item(row, 0)
        voice_item = self.cast_table.item(row, 2)
        lock_item = self.cast_table.item(row, 3)
        if role_item is None or voice_item is None or lock_item is None:
            return
        role_key = role_item.data(Qt.ItemDataRole.UserRole)
        voice_id = voice_item.data(Qt.ItemDataRole.UserRole)
        if not voice_id:
            _warn(self, "Chọn một giọng thật từ danh mục trước khi lưu.")
            return
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        language = self._audio_lang(version)
        voices = self._voices_cache.get(language, [])
        if not voices:
            _warn(self, "Nạp danh mục giọng trước khi lưu vai.")
            return
        valid_ids = {v.id for v in voices if not v.base_voice_id and not v.emotion}
        if voice_id not in valid_ids:
            _warn(self, "Không thể lưu mã giọng không có trong danh mục đang nạp.")
            return
        engine = str(self.machine.value("tts/engine", "vieneu"))
        allowed, share = voice_policy(self.project, engine, language)
        saved = self.project.voice_assignments(version, engine)
        previous_voice = saved.get(role_key, ("", "", False))[1]
        if voice_id != previous_voice:
            if allowed is not None and voice_id not in allowed:
                _warn(self, "Giọng này không có trong danh sách cho phép đã lưu.")
                return
            duplicate = any(key != role_key and value[1] == voice_id for key, value in saved.items())
            if duplicate and not share:
                _warn(self, "Giọng này đã được gán cho vai khác. Bật tùy chọn Cho phép dùng chung giọng trong Cài đặt để dùng chung.")
                return
        try:
            identity = model_identity(self._tts_config())
        except ValueError as exc:
            _warn(self, str(exc))
            return
        try:
            self.project.set_voice(version, role_key, identity, voice_id, lock_item.checkState() == Qt.CheckState.Checked)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        _table_item(self.cast_table, row, 4).setText("Đã lưu")
        self._refresh_epub_after_edit(1, all_chapters=True)
        self._refresh_cast()
        self._refresh_exports()
        self._update_controls()

    def _load_voices(self, *, silent_config_error: bool = False) -> None:
        if self.project is None or self._busy():
            return
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        language = self._audio_lang(version)
        try:
            tts = self._tts_config()
        except ValueError as exc:
            if silent_config_error:
                self._catalog_state[language] = f"Chưa thể tự nạp danh mục ({exc}). Kiểm tra Cài đặt."
                self._refresh_cast()
            else:
                _warn(self, str(exc))
            return
        self._catalog_state[language] = f"Đang nạp danh mục {language}…"
        self.catalog_status.setText(self._catalog_state[language])

        def job(progress: _Progress) -> tuple[str, list[Voice]]:
            progress("Đang nạp danh mục giọng…")
            with TtsSession(tts) as session:
                matched = session.voices(language)
            save_cached_voices(self._voice_cache_path, tts, language, matched)
            return language, matched

        def done(result: tuple[str, list[Voice]]) -> None:
            lang, matched = result
            self._voices_cache[lang] = matched
            self._catalog_state[lang] = f"Đã nạp {len(matched)} giọng cho {lang}." if matched else f"Danh mục {lang} không có giọng phù hợp."
            self._refresh_cast()
            if not matched:
                _warn(self, f"Model không có giọng phù hợp ngôn ngữ '{lang}'.")
        self._start_worker(job, done, stage="catalog")

    def _propose_voices(self, use_ai: bool, *, retry_uncertain: bool = False) -> None:
        if self.project is None or self._busy():
            return
        try:
            tts = self._tts_config()
        except ValueError as exc:
            _warn(self, str(exc))
            return
        project = self.project
        assert project is not None
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        language = self._audio_lang(version)
        client: ChatClient | None = None
        if use_ai:
            if not retry_uncertain and has_uncertain_voice(project, version):
                if not _ask(self, "Yêu cầu đề xuất giọng trước có thể đã tính phí. Xác nhận gửi lại?"):
                    return
                retry_uncertain = True
            try:
                client = self._chat_client()
            except (ValueError, ChatError) as exc:
                _warn(self, str(exc))
                return
            if not self._require_consent(client):
                return

        def job(progress: _Progress) -> list[Voice]:
            progress("Đang đề xuất phân vai…")
            return Runner(project).propose_voices(
                version,
                tts,
                language,
                chat=client,
                retry_uncertain=retry_uncertain,
                pause=self._tasks.is_paused,
                progress=progress,
                voice_cache_path=self._voice_cache_path,
            )

        def done(voices: list[Voice]) -> None:
            if voices:
                self._voices_cache[language] = voices
                self._catalog_state[language] = f"Đã nạp {len(voices)} giọng cho {language}."
            self._refresh_epub_after_edit(1, all_chapters=True)
            self._refresh_cast()
            self._refresh_exports()
            _info(self, "Đã cập nhật đề xuất giọng cho các vai chưa khóa.")

        def retry(message: str) -> None:
            if _ask(self, f"{message}\n\nGửi lại đề xuất giọng chưa rõ ngay bây giờ?"):
                self._propose_voices(True, retry_uncertain=True)

        self._start_worker(job, done, chat=client, retry=retry if use_ai else None)

    def _add_omni_voice(self, *, emotion_sample: bool = False) -> None:
        if self.project is None or self._busy():
            return
        try:
            tts = self._tts_config()
        except ValueError as exc:
            _warn(self, str(exc))
            return
        if tts.engine != "omnivoice":
            return
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        language = self._audio_lang(version)
        base_voice = next((v for v in self._voices_cache.get(language, [])
                           if v.id == self.voice_picker.currentData() and v.language == language
                           and not v.base_voice_id and not v.emotion), None) if emotion_sample else None
        if emotion_sample and base_voice is None:
            return
        mappings = {v.emotion: v.label for v in self._voices_cache.get(language, [])
                    if base_voice is not None and v.base_voice_id == base_voice.id}
        dialog = QDialog(self)
        dialog.setWindowTitle("Thêm mẫu cảm xúc" if emotion_sample else "Thêm giọng OmniVoice")
        dialog.setMinimumWidth(510)
        form = QFormLayout(dialog)
        label = LineEdit()
        label.setMaxLength(80)
        instruct = LineEdit()
        instruct.setPlaceholderText("female, middle-aged, low pitch")
        reference = LineEdit()
        reference.setReadOnly(True)
        pick = PushButton("Chọn WAV…")
        method = QComboBox()
        method.addItems(["Thiết kế giọng", "Dùng WAV mẫu"])
        emotion = QComboBox()
        for title, value in (("Trung tính (neutral)", "neutral"), ("Giận (angry)", "angry"),
                             ("Buồn (sad)", "sad"), ("Vui (happy)", "happy")):
            emotion.addItem(title, value)
        emotion.setAccessibleName("Cảm xúc của bản thu")
        reference.setAccessibleName("Tệp WAV mẫu")
        text_name = "Lời chính xác trong bản thu" if emotion_sample else "Lời câu mẫu"
        text = LineEdit()
        text.setAccessibleName(text_name)
        text.setMaxLength(300)
        base = language.split("-", 1)[0]
        sample = _sample_text(language) if base in {"en", "vi", "zh"} else ""
        text.setText("" if emotion_sample else sample)
        note = QLabel()
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu và nghe mẫu" if emotion_sample else "Tạo và nghe thử")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")

        def pick_wav() -> None:
            path, _ = QFileDialog.getOpenFileName(dialog, "Chọn giọng mẫu", "", "WAV (*.wav)")
            if path:
                reference.setText(path)

        def sync_method(index: int) -> None:
            designing = index == 0
            form.setRowVisible(instruct, designing)
            form.setRowVisible(reference, not designing)
            form.setRowVisible(pick, not designing)
            if not emotion_sample:
                text.setText(sample if designing else "")
            note.setText("Dùng các nhãn giới tính, tuổi và cao độ như ví dụ, ngăn bằng dấu phẩy."
                         if designing else "Chỉ dùng bản thu bạn có quyền sử dụng, dài 1–20 giây. "
                         "Nhập đúng lời trong bản thu; app không tự chép lời.")
            if emotion_sample:
                text.setPlaceholderText("Nhập nguyên văn lời nói trong WAV, app không tự chép lời.")
                note.setText("Dùng đúng người nói của giọng gốc và chỉ dùng bản thu bạn có quyền sử dụng. "
                             "WAV dài 1–20 giây; nên dùng 5–10 giây sạch, không nhạc. "
                             "Mẫu mới không thay tệp cũ, không đổi phân vai hay giọng kể. "
                             "Hội thoại tự chọn mẫu theo cảm xúc; thiếu mẫu dùng mẫu neutral rồi giọng gốc.")
                existing = mappings.get(str(emotion.currentData()))
                if existing:
                    note.setText(note.text() + f"\nCảm xúc này đã có mẫu: {existing}. "
                                 "Không ghi đè; hãy chọn cảm xúc khác.")
                buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not bool(existing))

        def accept() -> None:
            description = instruct.text() if method.currentIndex() == 0 else reference.text()
            if emotion_sample and str(emotion.currentData()) in mappings:
                return
            if not (text.text().strip() and description.strip() and (emotion_sample or label.text().strip())):
                note.setText("Chọn tệp WAV và nhập đúng lời trong bản thu." if emotion_sample else
                             "Nhập tên giọng, câu mẫu và nhãn giọng hoặc tệp WAV.")
                return
            dialog.accept()

        form.addRow("Ngôn ngữ bản đọc", QLabel(language))
        if base_voice is not None:
            base_label = QLabel(base_voice.label)
            base_label.setTextFormat(Qt.TextFormat.PlainText)
            base_label.setWordWrap(True)
            form.addRow("Giọng gốc", base_label)
            form.addRow("Cảm xúc", emotion)
            if mappings:
                saved = QLabel("; ".join(f"{key}: {value}" for key, value in mappings.items()))
                saved.setTextFormat(Qt.TextFormat.PlainText)
                saved.setWordWrap(True)
                form.addRow("Mẫu đã lưu", saved)
        else:
            form.addRow("Tên giọng", label)
            form.addRow("Cách tạo", method)
        form.addRow("Nhãn giọng", instruct)
        form.addRow("Tệp mẫu", reference)
        form.addRow("", pick)
        form.addRow(text_name, text)
        form.addRow(note)
        form.addRow(buttons)
        pick.clicked.connect(pick_wav)
        method.currentIndexChanged.connect(sync_method)
        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        if emotion_sample:
            method.setCurrentIndex(1)
            def refresh_emotion(_index: int) -> None:
                sync_method(1)
            emotion.currentIndexChanged.connect(refresh_emotion)
        sync_method(method.currentIndex())
        try:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            selected_emotion = str(emotion.currentData()) if emotion_sample else ""
            name = (f"{base_voice.label[:77 - len(selected_emotion)]} ({selected_emotion})"
                    if base_voice is not None else label.text())
            transcript = text.text()
            instruction = instruct.text() if method.currentIndex() == 0 else ""
            wav = reference.text() if method.currentIndex() == 1 else ""
        finally:
            dialog.deleteLater()

        def job(progress: _Progress) -> tuple[list[Voice], Path]:
            progress("Đang nạp OmniVoice và chuẩn bị giọng mẫu…")
            with TtsSession(tts) as session:
                if base_voice is not None:
                    _, preview = session.create_voice(name, language, transcript, reference=wav,
                                                      base_voice_id=base_voice.id, emotion=selected_emotion)
                else:
                    _, preview = session.create_voice(name, language, transcript, instruct=instruction, reference=wav)
                voices = session.voices(language)
            save_cached_voices(self._voice_cache_path, tts, language, voices)
            return voices, preview

        def done(result: tuple[list[Voice], Path]) -> None:
            self._voices_cache[language], preview = result
            self._refresh_cast()
            self._set_progress(f"Đã lưu mẫu {selected_emotion} cho {base_voice.label}. Phân vai và giọng kể giữ nguyên."
                               if base_voice is not None else
                               f"Đã lưu giọng {name.strip()}. Chọn giọng này cho vai muốn dùng.")
            self.audio_player.play(preview, f'Mẫu giọng · {name.strip()}')

        self._set_progress("Đang chuẩn bị giọng OmniVoice…")
        self._start_worker(job, done, stage="preview")

    def _preview_voice(self) -> None:
        if self._busy():
            return
        row = self.cast_table.currentRow()
        item = self.cast_table.item(row, 2)
        voice_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        if not voice_id:
            _warn(self, "Chọn một dòng vai có giọng hợp lệ trước.")
            return
        version = self._version_for("audio", str(self.cast_ver.currentData()))
        language = self._audio_lang(version)
        if self.machine.value("tts/engine") == "omnivoice":
            voice = next((v for v in self._voices_cache.get(language, []) if v.id == voice_id), None)
            if voice is None or voice.preview is None or not voice.preview.is_file():
                _warn(self, "Không tìm thấy WAV mẫu của giọng này. Nạp lại danh mục hoặc khôi phục thư mục giọng.")
                return
            self.audio_player.play(voice.preview, voice.label)
            return
        try:
            tts = self._tts_config()
        except ValueError as exc:
            _warn(self, str(exc))
            return
        folder = Path(tempfile.mkdtemp(prefix="story-preview-"))
        self._previews.append(folder)
        output = folder / "preview.wav"

        def job(progress: _Progress) -> str:
            progress("Đang tạo câu mẫu…")
            with TtsSession(tts) as session:
                session.synthesize(_sample_text(language), voice_id, language, output)
            return str(output)

        def done(path: str) -> None:
            self.audio_player.play(Path(path), 'Câu mẫu giọng đọc')

        self._start_worker(job, done, stage="preview")

    def _preview_selected_span(self) -> None:
        if not self._save_translation_drafts() or self.project is None or self._busy():
            return
        span = self._current_span()
        if span is None:
            return
        text = self.translation_input.toPlainText().strip()
        if not text:
            self._set_progress('Đoạn này chưa có bản dịch để nghe.')
            return
        try:
            config = self._tts_config()
            role = voice_role_for_span(self.project, span)
            saved = self.project.voice_assignments(self._target_lang(), config.engine).get(role)
            if saved is None:
                raise ValueError('Chọn giọng cho người nói trong Phân vai trước khi nghe.')
        except ValueError as exc:
            self._set_progress(str(exc), recovery=self.settings_action)
            return
        folder = Path(tempfile.mkdtemp(prefix='story-passage-'))
        self._previews.append(folder)
        output = folder / 'preview.wav'
        language = self._target_lang()
        def job(progress: _Progress) -> Path:
            progress('Đang tạo audio cho đoạn đang chọn…')
            with TtsSession(config) as session:
                session.synthesize(text, saved[1], language, output)
            return output
        self._start_worker(job, lambda path: self.audio_player.play(path, 'Đoạn đang chọn'), stage='preview')

    def _audio_choice(self) -> tuple[int, int] | None:
        volume = self.volume_combo.currentData()
        preferred = self.export_ver.currentIndex()
        for index in (preferred, 1 - preferred):
            row = self._audio_rows.get((volume, index))
            if row is not None:
                return index, row
        return None

    def _listen_to_volume(self) -> None:
        choice = self._audio_choice()
        if choice is None or self._busy():
            return
        index, row = choice
        self.export_ver.setCurrentIndex(index)
        self.tabs.setCurrentWidget(self.export_tab)
        self.audio_table.selectRow(row)
        self.audio_table.scrollToItem(_table_item(self.audio_table, row, 0))
        self._play_selected_audio(row)

    def _refresh_exports(self) -> None:
        self._audio_rows.clear()
        self._output_available.clear()
        project = self._read_project()
        self.open_txt_btn.setVisible(bool(project and self._quick_project and (project.output_root / quick_export_name(project)).is_file()))
        if project is None:
            self.audio_table.setRowCount(0)
            self.production_summary.setText("Chưa mở dự án.")
            self._update_playback_target()
            return
        target = self._target_lang()
        audio_ver = self._version_for("audio", str(self.export_ver.currentData()))
        index = self.export_ver.currentIndex()
        other = "original" if audio_ver != "original" else target
        first_audio = -1
        totals = [0, 0, 0]
        with QSignalBlocker(self.audio_table):
            self.audio_table.setRowCount(len(self._chapters))
            for row, chapter in enumerate(self._chapters):
                states = [project.status(chapter.id, "analyze", ""), project.status(chapter.id, "translate", target),
                          project.status(chapter.id, "audio", audio_ver)]
                current = project.audio_current(chapter.id, audio_ver)
                mp3 = project.audio_playback_path(chapter.id, audio_ver)
                available = mp3.is_file()
                self._output_available[chapter.id] = available
                if current:
                    states[2] = "done"
                labels = [_STATUS_LABELS.get(state, f"Chưa rõ: {state}") for state in states]
                if available and not current:
                    labels[2] = "Cần tạo lại · Có tệp cũ"
                elif not available and states[2] == "done":
                    labels[2] = "Thiếu tệp MP3"
                for column, complete in enumerate((states[0] == "done", states[1] == "done", current and available)):
                    totals[column] += int(complete and chapter.included and bool(chapter.text.strip()))
                if available and first_audio < 0:
                    first_audio = row
                if not self._busy():
                    if available:
                        self._audio_rows.setdefault((chapter.volume_id, index), row)
                    other_key = (chapter.volume_id, 1 - index)
                    if other_key not in self._audio_rows and project.audio_playback_path(chapter.id, other).is_file():
                        self._audio_rows[other_key] = row
                _set_table_row(self.audio_table, row, (
                    f"Tập {chapter.volume_id} · {chapter.title}" + (' · Bỏ qua' if not chapter.included else ''),
                    *labels, mp3.name if available else 'Chưa có tệp',
                ))
                _table_item(self.audio_table, row, 0).setData(Qt.ItemDataRole.UserRole, chapter.id)
                _table_item(self.audio_table, row, 4).setToolTip(str(mp3))
            if first_audio >= 0 and self.audio_table.currentRow() < 0 and not self._busy():
                self.audio_table.selectRow(first_audio)
        total = len(_workflow.included_chapters(self._chapters, None))
        omitted = len(self._chapters) - total
        self.production_summary.setText(
            f'{total} chương chọn · {omitted} chương bỏ qua hoặc trống · '
            f'Phân tích {totals[0]}/{total} · Dịch {totals[1]}/{total} · Audio hiện hành {totals[2]}/{total}'
        )
        self._update_playback_target()
        self._update_header()

    def _open_epub_translation(self) -> None:
        if self.project is not None and not self._busy():
            txt = self.project.output_root / quick_export_name(self.project)
            if txt.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(txt)))
            else:
                _warn(self, "Chưa có tệp bản dịch tiếng Việt.")

    def _play_selected_audio(self, row: int | None = None) -> None:
        project = self._read_project()
        if project is None:
            return
        if row is None:
            row = self.audio_table.currentRow()
        item = self.audio_table.item(row, 0)
        if item is None:
            _warn(self, "Chọn một chương trong bảng xuất để phát.")
            return
        audio_ver = self._version_for("audio", str(self.export_ver.currentData()))
        chapter_id = item.data(Qt.ItemDataRole.UserRole)
        mp3 = project.audio_playback_path(chapter_id, audio_ver)
        if not mp3.is_file():
            _warn(self, "Chương này chưa có tệp MP3.")
            return
        self.audio_player.play(mp3, item.text())

    def _open_audio_folder(self) -> None:
        if self.project is None or self._busy():
            return
        audio_ver = self._version_for("audio", str(self.export_ver.currentData()))
        folder = self.project.audio_path(1, audio_ver).parent
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _export_profile(self) -> None:
        if self.project is None or self._busy():
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Xuất hồ sơ truyện", "ho-so-truyen.md", "Markdown (*.md)")
        if not path_str:
            return
        try:
            Runner(self.project).export_profile(Path(path_str))
        except (OSError, ValueError) as exc:
            _warn(self, str(exc))
            return
        _info(self, f"Đã xuất hồ sơ: {path_str}")

    def _export_translation(self) -> None:
        if self.project is None or self._busy():
            return
        path_str, _ = QFileDialog.getSaveFileName(self, "Xuất bản dịch", "ban-dich.txt", "Text (*.txt)")
        if not path_str:
            return
        target = self._target_lang()
        runner = Runner(self.project)
        try:
            runner.export_translation(target, Path(path_str), allow_partial=False)
        except ValueError as exc:
            if "Chưa nhập chương" in str(exc):
                _warn(self, str(exc))
                return
            if not _ask(self, f"{exc}\n\nVẫn xuất bản dịch chưa hoàn tất?"):
                return
            try:
                runner.export_translation(target, Path(path_str), allow_partial=True)
            except (OSError, ValueError) as inner:
                _warn(self, str(inner))
                return
        except OSError as exc:
            _warn(self, str(exc))
            return
        _info(self, f"Đã xuất bản dịch: {path_str}")

    def _view_error_log(self) -> None:
        root = self.project.root if self.project else self._library_dir
        path = root / 'chat-errors.jsonl'
        if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
            _info(self, f"Chưa có tệp log lỗi tại {root}.")
            return
        text = ''
        try:
            with path.open('rb') as log:
                size = log.seek(0, 2)
                if size > 128 * 1024:
                    log.seek(size - 128 * 1024)
                    log.readline()
                else:
                    log.seek(0)
                text = log.read().decode('utf-8', errors='replace')
        except OSError as exc:
            _warn(self, f"Không đọc được tệp log: {exc}")
            return
        dialog = ErrorDialog(text, self)
        try:
            dialog.requested_settings.connect(self._open_settings)
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _set_progress(self, message: str, *, recovery: QAction | None = None) -> None:
        self.progress_lbl.setText(message)
        self.progress_lbl.setToolTip(message)
        self.progress_lbl.setVisible(bool(message))
        self._recovery_action = recovery
        if recovery is not None:
            self.recovery_btn.setText(recovery.text())
        self.recovery_btn.setVisible(recovery is not None)
        if message:
            self.progress_log.appendPlainText(" ".join(message.splitlines()))

    def _run_recovery(self) -> None:
        if self._recovery_action is not None and not self._busy():
            self._recovery_action.trigger()

    @Slot(str)
    def _worker_progress(self, message: str) -> None:
        if not self._tasks.is_paused():
            self._set_progress(message)
        else:
            self.progress_log.appendPlainText(" ".join(message.splitlines()))

    @Slot()
    def _refresh_committed(self) -> None:
        reader = self._reader
        if reader is None:
            return
        try:
            version = reader.db.execute("PRAGMA data_version").fetchone()[0]
            if version == self._reader_version:
                return
            # Facts and their jump locations must come from the same committed snapshot.
            reader.db.execute("BEGIN")
            try:
                self._refresh_chapters(reload=False)
                self._refresh_profile(refresh_glossary=False)
                self._refresh_exports()
            finally:
                reader.db.rollback()
        except sqlite3.OperationalError as exc:
            if (getattr(exc, "sqlite_errorcode", 0) & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
        else:
            self._reader_version = version

    def _stop_browsing(self) -> None:
        self._read_timer.stop()
        if self._reader is not None:
            self._reader.close()
            self._reader = None

    def _update_elapsed(self) -> None:
        if self._elapsed_start is not None:
            seconds = int(monotonic() - self._elapsed_start)
            hours, remainder = divmod(seconds, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.elapsed_lbl.setText(f'Thời gian: {hours:02d}:{minutes:02d}:{seconds:02d}')

    def _start_worker(self, job: Callable[[_Progress], _Result], done: Callable[[_Result], None], *,
                      stage: str = "manual", chat: ChatClient | None = None,
                      retry: Callable[[str], None] | None = None) -> None:
        assert not self._busy()
        if not self._save_translation_drafts():
            return
        if self.project is not None:
            try:
                self._reader = self.project.open_read_only()
                self._reader.db.execute("PRAGMA data_version").fetchone()
                self._reader_version = None
            except sqlite3.Error as exc:
                self._stop_browsing()
                self._set_progress(f"Không thể mở dữ liệu để xem trong khi chạy: {exc}")
                return
            self._read_timer.start()
        if stage in {"prepare", "render"}:
            self._execution_phase = self.phase_nav.currentIndex() + 1
            self._pipeline_error = False
        self.recovery_btn.hide()
        if stage == "catalog":
            self.catalog_status.setText("Đang nạp danh mục giọng…")

        self._tasks.start(job, done, log_root=self.project.root if self.project else self._library_dir,
                          stage=stage, chat=chat, retry=retry)
        self._update_controls()
        self._elapsed_start = monotonic()
        self._update_elapsed()
        self.elapsed_lbl.show()
        self._elapsed_timer.start()

    @Slot(object)
    def _finish_worker(self, outcome: TaskOutcome) -> None:
        self._elapsed_timer.stop()
        self._update_elapsed()
        self._elapsed_start = None
        self.progress_log.appendPlainText(self.elapsed_lbl.text())
        done, result, error = outcome.done, outcome.result, outcome.error
        retry, stage = outcome.retry, outcome.stage
        self._stop_browsing()
        if self._closing:
            if isinstance(result, Project):
                result.close()
            self.close()
            return
        if stage in {"preview", "import"}:
            self._update_controls()
        else:
            self._refresh_all(refresh_glossary=False)
        if error is not None:
            self._auto_running = False
            message, uncertain = error
            self._set_progress(message, recovery=None if uncertain else self.error_log_action)
            if stage in {"prepare", "render"}:
                self._pipeline_error = True
                self._update_phase_controls()
            elif stage == "catalog":
                language = self._audio_lang(self._version_for("audio", str(self.cast_ver.currentData())))
                self._catalog_state[language] = "Nạp danh mục thất bại. Giữ nguyên giọng đã lưu; nạp lại để thử."
                self.catalog_status.setText(self._catalog_state[language])
            if uncertain and stage == "prepare":
                self._quick_action = "uncertain"
                self._update_controls()
            elif uncertain and retry is not None:
                retry(message)
            else:
                _warn(self, message)
            return
        if _is_address_review(result):
            if (self._quick_project and self.project is not None
                    and not self._quick_mode()
                    and self._quick_action in {"address", "prepare", "translate"}):
                self._set_progress("Cần xem quy tắc xưng hô đã lưu trước khi dịch và phân đoạn.")
                self._review_address(auto_continue=True)
            else:
                self._set_progress("Đã tạm dừng. Nhấn Tiếp tục để chạy phần còn lại.")
            self._auto_running = False
        elif isinstance(result, PausedError):
            self._set_progress("Đã tạm dừng. Nhấn Tiếp tục để chạy phần còn lại.")
        elif done is not None:
            if stage == "preview":
                self._set_progress("Đã tạo câu mẫu.")
            done()

    def _request_pause(self) -> None:
        self._auto_running = False
        if self._busy():
            self._tasks.request_pause()
            self.pause_btn.setEnabled(False)
            self._set_progress("Đang tạm dừng sau bước hiện tại…")

    def _update_header(self) -> None:
        busy = self._busy()
        has_project = self.project is not None
        can_pause = busy and self._tasks.stage in {"prepare", "render"}
        self.pause_btn.setVisible(can_pause)
        self.pause_btn.setEnabled(can_pause and not self._tasks.is_paused())
        has_chapters = bool(self._chapters)
        self.append_epub_btn.setVisible(has_project and not has_chapters and not busy)
        self.append_epub_btn.setEnabled(not busy)
        volume = self._header_volume()
        scope = f"tập {volume}" if volume is not None else ""
        action = self._quick_action
        if self.project is not None and self._quick_project and not busy and volume != self._run_volume:
            action = self._epub_action(self.project, volume)
        series = len(self._volume_titles) > 1 and self._quick_project
        self.continue_series_action.setVisible(series)
        self.continue_series_action.setEnabled(series and not busy)
        review_labels = {'review': ('Duyệt giọng và bản dịch', self.cast_tab),
                         'translation_review': ('Duyệt và tạo MP3', self.tabs.widget(0)),
                         'audio_review': ('Hoàn tất bản audio', self.export_tab)}
        label = {'prepare': 'Bắt đầu tạo audio', 'translate': 'Tiếp tục bản dịch',
                 'render': 'Tạo MP3', 'address': 'Kiểm tra xưng hô',
                 'uncertain': 'Xác nhận gửi lại'}.get(action, '')
        if action in review_labels:
            title, page = review_labels[action]
            label = ('Tiếp tục tự động' if self._quick_mode() else
                     title if self.tabs.currentWidget() is page else 'Mở bước cần duyệt')
        self.resume_btn.setText(f'{label} · {scope}' if label and scope else label)
        self.resume_btn.setToolTip('Tiếp tục từ kết quả đã lưu. Yêu cầu chưa rõ kết quả luôn cần xác nhận riêng.')
        self.resume_btn.setVisible(has_chapters and not busy and bool(label))
        self.listen_btn.setVisible(has_chapters and not busy and self._audio_choice() is not None)
        reader = self._read_project()
        phase_view = (id(self.project), self._run_volume, self._quick_action)
        if self._quick_project and reader is not None and getattr(self, "_phase_view", None) != phase_view:
            self._phase_view = phase_view
            with QSignalBlocker(self.phase_nav):
                self.phase_nav.setCurrentIndex(self._pending_phase(reader, self._run_volume) - 1)
        self._update_phase_controls()

    def _update_controls(self) -> None:
        has_project = self.project is not None
        busy = self._busy()
        has_chapters = has_project and bool(self._chapters)
        current = self._current_chapter()
        self.skip_chapter_btn.setEnabled(has_project and current is not None and not busy)
        self.skip_chapter_btn.setText("Chọn lại chương" if current is not None and not current.included
                                      else "Bỏ qua chương")

        self.pages.setCurrentIndex(1 if has_project else 0)
        self.project_menu.menuAction().setVisible(has_project)
        self.project_menu.setEnabled(not busy)
        self.workspace.setVisible(has_project)
        self.audio_player.setVisible(has_project)
        self.conversion_mode.setEnabled(has_project and not busy)
        self.conversion_mode.setVisible(has_project)
        self.library_btn.setEnabled(not busy)
        self.sidebar_settings.setEnabled(not busy)
        self.address_btn.setEnabled(has_project and not busy)
        self.import_book_btn.setEnabled(not busy)
        self.library_mode.setEnabled(not busy)
        self.setup_btn.setEnabled(not busy)
        self._update_readiness()
        self.tabs.setVisible(has_chapters)
        self.empty_project.setVisible(has_project and not has_chapters)
        series = len(self._volume_titles) > 1
        self.append_epub_action.setEnabled(not busy)
        self.recap_action.setEnabled(not busy and current is not None)
        self.delete_volume_action.setEnabled(not busy and current is not None)
        self.volume_menu_btn.setEnabled(not busy)
        self.settings_action.setEnabled(not busy)
        self.address_action.setEnabled(has_project and not busy)
        self.log_action.setEnabled(has_project)
        reader = self._read_project()
        self.restart_btn.setEnabled(not busy and has_project)
        if reader is not None:
            active = next((r for r in project_runs.list_runs(reader) if r.active), None)
            if active is not None:
                kind_label = "Bản chính" if active.main else "Bản thử"
                self.restart_btn.setText(f"Phiên bản {active.number} · {kind_label}")
        self._update_header()
        self._update_cast_controls()
        self.new_btn.setEnabled(not busy)
        self.recent_list.setEnabled(not busy)
        self._update_library_menu()
        self.import_action.setEnabled(has_project and not busy and not has_chapters)
        self.split_action.setEnabled(has_chapters and not busy and not series)
        self.split_action.setToolTip("Không thể chia lại chương của dự án nhiều tập." if series else "")
        browse = has_project and not self._closing and (not busy or self._reader is not None)
        self.workspace.setEnabled(browse)
        editable = has_project and not busy
        self._update_span_controls(self._current_span())
        for control in (self.merge_src, self.merge_dst, self.merge_btn, self.review_identity_btn,
                        self.glossary_table, self.glossary_add, self.glossary_del, self.glossary_save,
                        self.cast_controls, self.cast_table, self.preview_voice_btn, self.add_omni_voice_btn,
                        self.voice_whitelist_btn,
                        self.load_voices_btn, self.voice_picker, self.cast_lock, self.save_cast_btn,
                        self.open_audio_btn, self.open_txt_btn, self.export_profile_btn, self.export_txt_btn):
            control.setEnabled(editable)
        self._refresh_voice_metadata()
        self._update_workspace_context()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._busy():
            if self._closing:
                event.ignore()
                return
            was_auto = self._auto_running
            self._auto_running = False
            question = ("Đóng và ngắt chờ phản hồi AI? Yêu cầu đã gửi có thể đã tính phí. "
                        "App không tự gửi lại." if self._tasks.chat is not None else
                        "Tạm dừng sau bước hiện tại rồi đóng?")
            if not _ask(self, question):
                self._auto_running = was_auto
                event.ignore()
                return
            if self._busy():  # The worker can finish while the confirmation dialog is open.
                self._closing = True
                self._stop_browsing()
                self._update_controls()
                self._request_pause()
                self._tasks.cancel()
                self._set_progress("Đang đóng sau khi lưu tiến độ…")
                event.ignore()
                return
        if not self._prepare_project_change():
            if self._translation_drafts and _ask(
                self,
                "Không lưu được bản nháp dịch hiện tại (ví dụ còn ô trống). Bỏ bản nháp chưa lưu và vẫn đóng ứng dụng?",
            ):
                self._translation_drafts.clear()
                self._auto_running = False
                self.audio_player.clear()
            else:
                self._closing = False
                self._update_controls()
                event.ignore()
                return
        self._stop_browsing()
        self.audio_player.shutdown()
        if self.project is not None:
            self.project.close()
            self.project = None
        for folder in self._previews:
            try:
                for child in folder.glob("*"):
                    child.unlink(missing_ok=True)
                folder.rmdir()
            except OSError:
                pass
        super().closeEvent(event)


def main() -> int:
    app = QApplication([])
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setApplicationName("StoryAudiobook")
    apply_design(app)
    window = MainWindow()
    window.show()
    return app.exec()

if __name__ == "__main__":
    raise SystemExit(main())
