"""Project settings dialog for StoryAudiobook."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Callable, Protocol, TypeVar
from urllib.parse import urlsplit

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import BodyLabel, CheckBox, LineEdit, ListWidget, PushButton, TableWidget

from .chat_client import (
    ChatClient,
    ChatConfig,
    ChatError,
    VALID_REASONING_EFFORTS,
    get_secret,
    set_secret,
)
from .design import apply_design, heading, style_table
from .local_tts import TtsConfig, TtsSession, Voice, list_omnivoice_voices, load_cached_voices, save_cached_voices
from .store import Project, language_code
from .tasks import Worker
from .ui_common import _info, _sample_text, _set_table_row, _table_item, _warn
from .voice_policy import save_voice_policy, voice_policy

_Progress = Callable[[str], None]
_Result = TypeVar('_Result')


class _SettingsSource(Protocol):
    def setting(self, name: str, default: str = '') -> str: ...
    def set_setting(self, name: str, value: str) -> None: ...


class _LanguageCombo(QComboBox):
    """Friendly choices with the existing line-edit language-code interface."""

    textChanged = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for label, code in (("Tiếng Việt", "vi"), ("Tiếng Anh", "en"), ("Tiếng Trung", "zh")):
            self.addItem(label, code)
        self.setAccessibleName("Ngôn ngữ đích")
        self.setToolTip("Chọn ngôn ngữ hoặc nhập mã khác, ví dụ ja hay en-US.")
        self.currentTextChanged.connect(self._text_changed)

    def _text_changed(self, _text: str) -> None:
        self.textChanged.emit(self.text())

    def text(self) -> str:
        if (self.currentIndex() >= 0 and self.currentText() == self.itemText(self.currentIndex())
                and isinstance(self.currentData(), str)):
            return self.currentData()
        return self.currentText()

    def setText(self, text: str) -> None:
        index = self.findData(text)
        if index >= 0:
            self.setCurrentIndex(index)
        else:
            self.setEditText(text)


class SettingsDialog(QDialog):
    """Per-project provider settings plus per-machine TTS paths."""

    usage_received = Signal(str, object, object, object)

    def __init__(
        self, project: _SettingsSource, machine: QSettings, parent: QWidget, *, log_root: Path,
        omni_voice_dir: Path | None = None,
        voice_cache_path: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self.machine = machine
        self._log_root = log_root
        self._omni_voice_dir = omni_voice_dir
        self._voice_cache_path = voice_cache_path
        self._tts_profiles: dict[str, dict[str, str]] = {}
        self._tts_engine = ""
        self._workers: list[Worker] = []
        self._active_cancel: Callable[[], object] | None = None
        self._closing_on_cancel = False
        self._voice_catalogs: dict[tuple[str, str], list[Voice]] = {}
        self._voice_configs: dict[tuple[str, str], TtsConfig] = {}
        self.voice_policy_drafts: dict[tuple[str, str], tuple[set[str], bool]] = {}
        self._voice_catalog_scope: tuple[str, str] | None = None
        self.setWindowTitle("Cài đặt")
        apply_design()
        self.resize(900, 640)
        self.setMinimumSize(720, 480)

        self.url = LineEdit()
        self.url.setText(project.setting("base_url"))
        self.url.setPlaceholderText("http://127.0.0.1:8080/v1")
        self.model = LineEdit()
        self.model.setText(project.setting("model"))
        self.reasoning_effort = QComboBox()
        self.reasoning_effort.addItems(VALID_REASONING_EFFORTS)
        self.reasoning_effort.setCurrentText(project.setting("reasoning_effort", "medium"))
        self.reasoning_effort.setAccessibleName("Mức suy luận của mô hình")
        self.reasoning_effort.setToolTip("Mức suy luận của mô hình. high có thể dùng nhiều token và lâu hơn low.")
        self.mode = QComboBox()
        self.mode.addItems(["prompt", "json_schema"])
        self.mode.setCurrentText(project.setting("mode", "prompt"))
        self.streaming = CheckBox("Nhận phản hồi từng phần")
        try:
            default_streaming = urlsplit(self.url.text()).hostname == '9router.sondoan.dev'
        except ValueError:
            default_streaming = False
        self.streaming.setChecked(project.setting("streaming", "1" if default_streaming else "0") == "1")
        self.streaming.setToolTip(
            "Nhận phản hồi từng phần qua SSE. Tắt nếu máy chủ không hỗ trợ streaming. "
            "App vẫn chờ đủ phản hồi và kiểm tra JSON trước khi lưu."
        )
        self.chapter_concurrency = QSpinBox()
        self.chapter_concurrency.setRange(1, 8)
        try:
            concurrency = int(project.setting("chapter_concurrency", "3"))
        except ValueError:
            concurrency = 3
        self.chapter_concurrency.setValue(concurrency)
        self.chapter_concurrency.setToolTip(
            "Chỉ dịch song song sau khi phân tích toàn tập hoàn tất. Mỗi chương vẫn xử lý từng đoạn tuần tự. "
            "Giảm xuống 1 nếu máy chủ giới hạn tốc độ."
        )
        self.key = LineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Nhập khóa mới; để trống giữ khóa đã lưu")
        self.clear_key = CheckBox("Xóa khóa đã lưu cho địa chỉ này")
        self.clear_key.toggled.connect(lambda: self.key.setEnabled(not self.clear_key.isChecked()))
        self.test_btn = PushButton("Thử kết nối")
        self.test_btn.clicked.connect(self._probe_chat)

        chat_form = QFormLayout()
        chat_form.addRow("Địa chỉ máy chủ", self.url)
        chat_form.addRow("Tên mô hình", self.model)
        chat_form.addRow("Khóa API", self.key)
        chat_form.addRow("", self.clear_key)
        chat_form.addRow("", self.test_btn)
        chat_advanced = QFormLayout()
        chat_advanced.addRow("Mức suy luận", self.reasoning_effort)
        chat_advanced.addRow("Định dạng phản hồi", self.mode)
        chat_advanced.addRow("", self.streaming)
        chat_advanced.addRow("Số chương đồng thời", self.chapter_concurrency)
        self.chat_advanced, chat_options = self._advanced("Nâng cao: phản hồi và xử lý song song", chat_advanced)
        chat_form.addRow(chat_options)
        chat_group = QWidget()
        chat_group.setLayout(chat_form)

        self.engine = QComboBox()
        self.engine.addItems(["vieneu", "kokoro", "omnivoice"])
        self.engine.setCurrentText(str(machine.value("tts/engine", "vieneu")))
        self.python = LineEdit()
        self.python.setPlaceholderText("Chưa tìm thấy Python; bấm Chọn…")
        self.model_dir = LineEdit()
        self.model_dir.setPlaceholderText("Chưa tìm thấy model; bấm Chọn…")
        self.hf_cache = LineEdit()
        self.device = QComboBox()
        self.device.addItems(["cpu", "cuda"])
        self.device.setToolTip("Cấu hình mới mặc định dùng CPU. Chọn CUDA nếu máy và runtime hỗ trợ.")
        self.tts_btn = PushButton("Kiểm tra bộ đọc")
        self.tts_btn.setToolTip("Nạp model, kiểm tra runtime/CUDA và cập nhật danh sách giọng.")
        self.tts_btn.clicked.connect(self._probe_tts)

        engine_row = QWidget()
        engine_layout = QHBoxLayout(engine_row)
        engine_layout.setContentsMargins(0, 0, 0, 0)
        engine_layout.addWidget(self.engine, 1)
        engine_layout.addWidget(self.tts_btn)

        tts_form = QFormLayout()
        tts_form.addRow("Bộ đọc", engine_row)
        self.tts_readiness = QLabel()
        self.tts_readiness.setWordWrap(True)
        self.tts_readiness.setTextFormat(Qt.TextFormat.PlainText)
        tts_form.addRow(self.tts_readiness)
        runtime_form = QFormLayout()
        runtime_form.addRow("Python của bộ đọc", self._path_row(self.python, False))
        runtime_form.addRow("Thư mục mô hình", self._path_row(self.model_dir, True))
        self.hf_cache_row = self._path_row(self.hf_cache, True)
        runtime_form.addRow("Bộ nhớ đệm VieNeu", self.hf_cache_row)
        runtime_form.addRow("Thiết bị", self.device)
        self.tts_setup_guidance = QLabel()
        self.tts_setup_guidance.setWordWrap(True)
        self.tts_setup_guidance.setTextFormat(Qt.TextFormat.PlainText)
        runtime_form.addRow(self.tts_setup_guidance)
        self.tts_advanced, runtime_options = self._advanced("Nâng cao: đường dẫn và thiết bị", runtime_form)
        tts_form.addRow(runtime_options)
        tts_hint = QLabel(
            "Chọn bộ đọc đã cài trên máy. Nếu thiếu Python hoặc mô hình, mở Nâng cao để chọn lại đường dẫn. "
            "Bạn cần chuẩn bị bộ đọc và tải mô hình theo hướng dẫn của bộ đọc; ứng dụng không tự cài đặt. "
            "Đường dẫn và thiết bị chỉ được lưu khi bấm Lưu."
        )
        tts_hint.setWordWrap(True)
        tts_form.addRow(tts_hint)
        self._switching_tts = False
        self.python.textChanged.connect(self._update_tts_readiness)
        self.model_dir.textChanged.connect(self._update_tts_readiness)
        self.python.textChanged.connect(self._invalidate_voice_catalog_cache)
        self.model_dir.textChanged.connect(self._invalidate_voice_catalog_cache)
        self.hf_cache.textChanged.connect(self._invalidate_voice_catalog_cache)
        self.device.currentTextChanged.connect(self._invalidate_voice_catalog_cache)
        self._switch_tts_engine(self.engine.currentText())
        self.engine.currentTextChanged.connect(self._switch_tts_engine)
        tts_group = QWidget()
        tts_layout = QVBoxLayout(tts_group)
        tts_layout.setContentsMargins(0, 0, 0, 0)
        tts_layout.setSpacing(12)
        tts_layout.addLayout(tts_form)

        self.source = QComboBox()
        self.source.setEditable(True)
        self.source.addItems(["en", "zh", "vi"])
        self.source.setCurrentText(project.setting("source_language", "en"))
        self.target = _LanguageCombo()
        self.target.setText(project.setting("target_language", "vi"))
        self.translation_style = QPlainTextEdit()
        self.translation_style.setPlainText(project.setting("translation_style"))
        self.translation_style.setPlaceholderText(
            "Ví dụ: Giữ giọng kể mộc mạc, tiết chế từ Hán Việt; đối thoại tự nhiên như văn nói..."
        )
        self.translation_style.setFixedHeight(88)
        self.translation_style.setAccessibleName("Ghi chú văn phong dịch")
        self.translation_style.setToolTip(
            "Tùy chọn gửi kèm khi dịch các chương mới hoặc khi dịch lại. Bỏ trống nếu dùng mặc định."
        )
        self.rate_in = self._rate(project.setting("input_rate", "0"))
        self.rate_out = self._rate(project.setting("output_rate", "0"))
        language_form = QFormLayout()
        language_form.addRow("Ngôn ngữ gốc", self.source)
        language_form.addRow("Ngôn ngữ đích", self.target)
        language_form.addRow("Ghi chú văn phong", self.translation_style)
        language_group = QWidget()
        language_group.setLayout(language_form)
        estimate_form = QFormLayout()
        estimate_form.addRow("Đơn giá vào / 1K token", self.rate_in)
        estimate_form.addRow("Đơn giá ra / 1K token", self.rate_out)
        estimate_group = QWidget()
        estimate_group.setLayout(estimate_form)
        whitelist_group = self._build_voice_whitelist()
        tts_layout.addWidget(heading("Giọng được phép dùng", "Lưu riêng theo bộ đọc và ngôn ngữ. Bấm Lưu để áp dụng."))
        tts_layout.addWidget(whitelist_group)
        self.engine.currentTextChanged.connect(self._refresh_voice_catalog)
        self.source.currentTextChanged.connect(self._refresh_voice_catalog)
        self.target.textChanged.connect(self._refresh_voice_catalog)
        self._refresh_voice_catalog()

        self.status = QLabel()
        self.status.setWordWrap(True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Lưu")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.section_nav = ListWidget()
        self.section_nav.setAccessibleName("Mục cài đặt")
        self.section_nav.setFixedWidth(180)
        self.sections = QStackedWidget()
        sections = (
            ("Kết nối AI", "Kết nối của dự án. Khóa được lưu theo địa chỉ máy chủ.", chat_group),
            ("Giọng đọc offline", "Chọn bộ đọc, kiểm tra mô hình và chọn giọng được phép dùng.", tts_group),
            ("Ngôn ngữ", "Chọn ngôn ngữ đọc hoặc nhập mã ngôn ngữ khác.", language_group),
            ("Chi phí", "Đơn giá cho 1.000 token, theo cùng đơn vị tiền bạn nhập.", estimate_group),
        )
        for title, description, content in sections:
            self.section_nav.addItem(title)
            page = QWidget()
            column = QVBoxLayout(page)
            column.setContentsMargins(20, 12, 20, 20)
            column.setSpacing(16)
            column.addWidget(heading(title, description))
            column.addWidget(content)
            column.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(page)
            self.sections.addWidget(scroll)
        self.section_nav.currentRowChanged.connect(self.sections.setCurrentIndex)
        self.section_nav.setCurrentRow(0)
        body = QHBoxLayout()
        body.addWidget(self.section_nav)
        body.addWidget(self.sections, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.addLayout(body, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)

    @staticmethod
    def _advanced(title: str, form: QFormLayout) -> tuple[QToolButton, QWidget]:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 8, 0, 0)
        toggle = QToolButton()
        toggle.setText(title)
        toggle.setCheckable(True)
        toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        toggle.setArrowType(Qt.ArrowType.RightArrow)
        body = QWidget()
        body.setLayout(form)
        body.hide()
        toggle.toggled.connect(body.setVisible)
        def set_arrow(expanded: bool) -> None:
            toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        toggle.toggled.connect(set_arrow)
        layout.addWidget(toggle)
        layout.addWidget(body)
        return toggle, section

    def _update_tts_readiness(self) -> None:
        python = self.python.text().strip()
        model = self.model_dir.text().strip()
        missing: list[str] = []
        if not python or not Path(python).expanduser().is_file():
            missing.append("Python của bộ đọc")
        if not model or not Path(model).expanduser().is_dir():
            missing.append("thư mục mô hình")
        if missing:
            self.tts_readiness.setText(
                "Chưa tìm thấy " + " và ".join(missing) + ". Mở Nâng cao để chọn đường dẫn đã cài trên máy.")
        else:
            self.tts_readiness.setText(
                "Đã tìm thấy Python và thư mục mô hình. Bấm Kiểm tra bộ đọc để xác nhận mô hình hoạt động.")

    def _build_voice_whitelist(self) -> QWidget:
        group = QWidget()
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.whitelist_engine = self.engine
        self.voice_reading = QComboBox()
        self.voice_reading.addItem("Bản dịch", "target")
        self.voice_reading.addItem("Bản gốc", "original")
        self.voice_reading.currentIndexChanged.connect(self._refresh_voice_catalog)
        form.addRow("Bản đọc", self.voice_reading)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.load_voices_btn = PushButton("Nạp danh mục giọng")
        self.load_voices_btn.clicked.connect(self._load_whitelist_voices)
        actions.addWidget(self.load_voices_btn)
        self.preview_catalog_voice_btn = PushButton("Nghe giọng đang chọn")
        self.preview_catalog_voice_btn.clicked.connect(self._preview_catalog_voice)
        actions.addWidget(self.preview_catalog_voice_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.voice_catalog_table = style_table(TableWidget())
        self.voice_catalog_table.setAccessibleName("Thư viện giọng và danh sách cho phép")
        self.voice_catalog_table.setColumnCount(4)
        self.voice_catalog_table.setHorizontalHeaderLabels(["Dùng", "Tên giọng", "Ngôn ngữ", "Mô tả"])
        self.voice_catalog_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.voice_catalog_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.voice_catalog_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.voice_catalog_table.setMinimumHeight(240)
        self.voice_catalog_table.setColumnWidth(0, 55)
        self.voice_catalog_table.setColumnWidth(2, 85)
        for column in (1, 3):
            self.voice_catalog_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.voice_catalog_table.itemChanged.connect(self._voice_catalog_changed)
        self.voice_catalog_table.currentCellChanged.connect(self._update_voice_catalog_controls)
        layout.addWidget(self.voice_catalog_table)
        self.share_voices_check = CheckBox("Cho phép dùng chung giọng")
        self.share_voices_check.setToolTip(
            "Cho phép gán cùng một giọng cho nhiều vai khi sửa tay, và cho phép tự động/AI dùng chung khi số giọng được chọn ít hơn số vai."
        )
        self.share_voices_check.toggled.connect(self._voice_catalog_changed)
        layout.addWidget(self.share_voices_check)
        self.voice_whitelist_status = BodyLabel()
        self.voice_whitelist_status.setWordWrap(True)
        layout.addWidget(self.voice_whitelist_status)
        return group

    def _refresh_voice_catalog(self, *_args: object) -> None:
        self._voice_catalog_scope = None
        try:
            language = language_code(self.source.currentText() if self.voice_reading.currentData() == "original"
                                     else self.target.text())
        except ValueError as exc:
            self.voice_catalog_table.setRowCount(0)
            self._update_voice_catalog_controls()
            self.voice_whitelist_status.setText(str(exc))
            return
        scope = (self.engine.currentText(), language)
        self._voice_catalog_scope = scope
        policy_warning = ""
        try:
            allowed, share = voice_policy(self.project, *scope)
        except ValueError as exc:
            allowed, share = None, False
            policy_warning = str(exc)
        allowed, share = self.voice_policy_drafts.get(scope, (allowed, share))
        if scope not in self._voice_catalogs:
            if scope[0] == "omnivoice" and self._omni_voice_dir is not None:
                omni_voices = [
                    voice for voice in list_omnivoice_voices(self._omni_voice_dir, scope[1])
                    if not voice.base_voice_id and not voice.emotion
                ]
                if omni_voices:
                    self._voice_catalogs[scope] = omni_voices
                    try:
                        self._voice_configs[scope] = self._tts()
                    except ValueError:
                        pass
        if scope not in self._voice_catalogs and self._voice_cache_path is not None:
            config: TtsConfig | None = None
            try:
                config = self._tts()
                cached = load_cached_voices(self._voice_cache_path, config, scope[1])
            except ValueError:
                cached = None
            if config is not None and cached is not None:
                self._voice_catalogs[scope] = [
                    voice for voice in cached if not voice.base_voice_id and not voice.emotion
                ]
                self._voice_configs[scope] = config
        voices = self._voice_catalogs.get(scope, [])
        table = self.voice_catalog_table
        selected = table.item(table.currentRow(), 0)
        selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected is not None else None
        with QSignalBlocker(table), QSignalBlocker(self.share_voices_check):
            table.setRowCount(len(voices))
            selected_row = 0
            for row, voice in enumerate(voices):
                _set_table_row(table, row, ("", voice.label, voice.language, voice.description))
                check = _table_item(table, row, 0)
                check.setData(Qt.ItemDataRole.UserRole, voice.id)
                check.setFlags(check.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                check.setCheckState(Qt.CheckState.Checked if allowed is None or voice.id in allowed
                                    else Qt.CheckState.Unchecked)
                for column in range(table.columnCount()):
                    _table_item(table, row, column).setToolTip(f"{voice.description}\n{voice.id}".strip())
                if voice.id == selected_id:
                    selected_row = row
            if voices:
                table.setCurrentCell(selected_row, 1)
            self.share_voices_check.setChecked(share)
        self._update_voice_catalog_controls()
        if policy_warning:
            self.voice_whitelist_status.setText(policy_warning)

    def _voice_catalog_changed(self, *_args: object) -> None:
        scope = self._voice_catalog_scope
        if scope is None or any(worker.isRunning() for worker in self._workers):
            return
        try:
            allowed, saved_share = voice_policy(self.project, *scope)
        except ValueError:
            allowed, saved_share = None, False
        table = self.voice_catalog_table
        catalog_ids = {_table_item(table, row, 0).data(Qt.ItemDataRole.UserRole) for row in range(table.rowCount())}
        selected = {_table_item(table, row, 0).data(Qt.ItemDataRole.UserRole) for row in range(table.rowCount())
                    if _table_item(table, row, 0).checkState() == Qt.CheckState.Checked}
        selected.update((allowed or set()) - catalog_ids)
        share = self.share_voices_check.isChecked()
        if selected == (catalog_ids if allowed is None else allowed) and share == saved_share:
            self.voice_policy_drafts.pop(scope, None)
        else:
            self.voice_policy_drafts[scope] = (selected, share)
        self._update_voice_catalog_controls()

    def _update_voice_catalog_controls(self, *_args: object) -> None:
        scope = self._voice_catalog_scope
        editable = isinstance(self.project, Project) and not any(worker.isRunning() for worker in self._workers)
        loaded = scope in self._voice_catalogs
        self.voice_reading.setEnabled(editable)
        self.load_voices_btn.setEnabled(editable and scope is not None)
        self.voice_catalog_table.setEnabled(editable and loaded)
        self.share_voices_check.setEnabled(editable and loaded)
        self.preview_catalog_voice_btn.setEnabled(editable and loaded and self.voice_catalog_table.currentRow() >= 0)
        selected = sum(_table_item(self.voice_catalog_table, row, 0).checkState() == Qt.CheckState.Checked
                       for row in range(self.voice_catalog_table.rowCount()))
        if not isinstance(self.project, Project):
            self.voice_whitelist_status.setText("Mở dự án để chọn giọng được phép dùng.")
        elif scope is not None and loaded:
            state = "Chưa lưu. Bấm Lưu để áp dụng, Hủy để bỏ thay đổi." if self.voice_policy_drafts else "Đang dùng danh sách đã lưu."
            self.voice_whitelist_status.setText(
                f"{scope[0]} · {scope[1]} · Đã chọn {selected}/{self.voice_catalog_table.rowCount()} giọng. {state} Giọng đã gán được giữ nguyên.")
        else:
            self.voice_whitelist_status.setText("Nạp danh mục để chọn giọng dùng cho phân vai.")

    def _load_whitelist_voices(self) -> None:
        if not isinstance(self.project, Project) or any(worker.isRunning() for worker in self._workers):
            return
        scope = self._voice_catalog_scope
        if scope is None:
            return
        try:
            config = self._tts()
        except ValueError as exc:
            _warn(self, str(exc))
            return

        active_sessions: list[TtsSession] = []

        def job(progress: _Progress) -> list[Voice]:
            with TtsSession(config) as session:
                active_sessions.append(session)
                try:
                    raw_voices = session.voices(scope[1])
                    save_cached_voices(self._voice_cache_path, config, scope[1], raw_voices)
                    return [voice for voice in raw_voices if not voice.base_voice_id and not voice.emotion]
                finally:
                    active_sessions.remove(session)

        def done(voices: list[Voice]) -> None:
            self._voice_catalogs[scope] = voices
            self._voice_configs[scope] = config
            self._refresh_voice_catalog()

        self._run_worker(
            job, done, self.load_voices_btn, "Đang nạp danh mục giọng…",
            cancel=lambda: [session.close() for session in list(active_sessions)],
        )

    def _preview_catalog_voice(self) -> None:
        if any(worker.isRunning() for worker in self._workers):
            return
        scope = self._voice_catalog_scope
        item = self.voice_catalog_table.item(self.voice_catalog_table.currentRow(), 0)
        if item is None or scope not in self._voice_catalogs:
            return
        voice = next(
            (voice for voice in self._voice_catalogs[scope] if voice.id == item.data(Qt.ItemDataRole.UserRole)),
            None,
        )
        if voice is None:
            return
        if scope[0] == "omnivoice":
            if voice.preview is None or not voice.preview.is_file():
                _warn(self, "Không tìm thấy WAV mẫu của giọng này. Nạp lại danh mục hoặc khôi phục thư mục giọng.")
            elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(voice.preview))):
                _warn(self, "Không mở được WAV mẫu. Kiểm tra ứng dụng phát WAV mặc định của Windows.")
            return
        config = self._voice_configs[scope]
        output = Path(tempfile.mkdtemp(prefix="story-preview-")) / "preview.wav"
        active_sessions: list[TtsSession] = []

        def job(progress: _Progress) -> str:
            with TtsSession(config) as session:
                active_sessions.append(session)
                try:
                    session.synthesize(_sample_text(scope[1]), voice.id, scope[1], output)
                finally:
                    active_sessions.remove(session)
            return str(output)

        self._run_worker(
            job, lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(path)),
            self.preview_catalog_voice_btn, "Đang tạo câu mẫu…",
            cancel=lambda: [session.close() for session in list(active_sessions)],
        )

    @staticmethod
    def _installed_tts(engine: str) -> dict[str, str]:
        if getattr(sys, "frozen", False):
            root = Path(sys.executable).resolve().parent
            if not (root / "runtime").is_dir():
                if root.name.lower() == "fluentui" and root.parent.name.lower() == "dist":
                    root = root.parent.parent
                elif root.name.lower() == "dist":
                    root = root.parent
        else:
            root = Path(__file__).resolve().parents[2]
        runtime = root / "runtime"
        environment = "venv" if engine == "vieneu" else engine
        python = runtime / environment / "Scripts" / "python.exe"
        models = runtime / "models"
        model: Path | None = models / ("OmniVoice" if engine == "omnivoice" else "Kokoro")
        if engine == "vieneu":
            repository = models / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
            try:
                revision = (repository / "refs" / "main").read_text(encoding="utf-8").strip()
            except (OSError, UnicodeError):
                revision = ""
            model = None
            if len(revision) == 40 and all(c in "0123456789abcdef" for c in revision):
                model = repository / "snapshots" / revision
        return {
            "python": str(python) if python.is_file() else "",
            "model": str(model) if model is not None and model.is_dir() else "",
            "device": "cpu",
            "hf_cache": str(models) if engine == "vieneu" and models.is_dir() else "",
        }

    def _remember_tts_profile(self) -> None:
        self._tts_profiles[self._tts_engine] = {
            "python": self.python.text().strip(),
            "model": self.model_dir.text().strip(),
            "device": self.device.currentText(),
            "hf_cache": self.hf_cache.text().strip(),
        }

    def _switch_tts_engine(self, engine: str) -> None:
        if self._tts_engine:
            self._remember_tts_profile()
        self._tts_engine = engine
        if engine not in self._tts_profiles:
            profile = self._installed_tts(engine)
            for name, default in profile.items():
                value = self.machine.value(f"tts/profiles/{engine}/{name}", default)
                if engine == self.machine.value("tts/engine", "vieneu"):
                    value = self.machine.value(f"tts/{name}", value)
                profile[name] = str(value)
            self._tts_profiles[engine] = profile
        profile = self._tts_profiles[engine]
        self._switching_tts = True
        try:
            self.python.setText(profile["python"])
            self.model_dir.setText(profile["model"])
            self.device.setCurrentText(profile["device"])
            self.hf_cache.setText(profile["hf_cache"])
        finally:
            self._switching_tts = False
        self.hf_cache_row.setEnabled(engine == "vieneu")
        self.tts_setup_guidance.setText({
            "vieneu": "Chuẩn bị môi trường Python đã cài vieneu, thư mục snapshot VieNeu và bộ nhớ đệm Hugging Face chứa snapshot đó.",
            "kokoro": "Chuẩn bị môi trường Python đã cài sherpa-onnx và bộ mô hình Kokoro ONNX có dữ liệu phát âm cho ngôn ngữ cần đọc.",
            "omnivoice": "Chuẩn bị môi trường Python đã cài omnivoice 0.2.1 và PyTorch; thư mục mô hình OmniVoice phải có audio_tokenizer. Không cần bộ nhớ đệm VieNeu.",
        }[engine])
        self._update_tts_readiness()

    def _invalidate_voice_catalog_cache(self, *_args: object) -> None:
        if getattr(self, "_switching_tts", False):
            return
        engine = self.engine.currentText()
        for key in [key for key in self._voice_catalogs if key[0] == engine]:
            del self._voice_catalogs[key]
        if hasattr(self, "voice_catalog_table"):
            self._refresh_voice_catalog()

    def _path_row(self, target: QLineEdit, directory: bool) -> QWidget:
        row = QWidget()
        box = QHBoxLayout(row)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(target, 1)
        button = PushButton("Chọn…")
        button.clicked.connect(lambda: self._pick(target, directory))
        box.addWidget(button)
        return row

    def _pick(self, target: QLineEdit, directory: bool) -> None:
        start = target.text().strip()
        if directory:
            path = QFileDialog.getExistingDirectory(self, "Chọn thư mục", start)
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Chọn tệp", start)
        if path:
            target.setText(path)

    @staticmethod
    def _rate(value: str) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setRange(0.0, 1000.0)
        box.setDecimals(4)
        box.setSuffix(" / 1K token")
        try:
            box.setValue(float(value))
        except (TypeError, ValueError):
            box.setValue(0.0)
        return box

    def _tts(self) -> TtsConfig:
        return TtsConfig(
            engine=self.engine.currentText(),
            python=Path(self.python.text().strip() or "."),
            model=Path(self.model_dir.text().strip() or "."),
            device=self.device.currentText(),
            hf_cache=Path(self.hf_cache.text().strip())
            if self.engine.currentText() != "omnivoice" and self.hf_cache.text().strip() else None,
            voice_dir=self._omni_voice_dir,
        )

    def _clean_api_key(self) -> str:
        raw = self.key.text().strip()
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
            raise ValueError("Khóa API không được chứa ký tự điều khiển hoặc xuống dòng.")
        return raw

    def _run_worker(self, job: Callable[[_Progress], _Result], done: Callable[[_Result], object],
                    button: PushButton, text: str, *, cancel: Callable[[], object] | None = None) -> None:
        if any(worker.isRunning() for worker in self._workers):
            return
        worker = Worker(job, self, log_root=self._log_root, stage="settings")
        self._closing_on_cancel = False
        self._active_cancel = cancel
        for widget in (button, self.test_btn, self.tts_btn, self.engine, self.source, self.target):
            widget.setEnabled(False)
        self.status.setText(text)

        def finish_ok(result: _Result) -> None:
            self.status.clear()
            if not self._closing_on_cancel:
                done(result)

        def finish_error(message: str, _uncertain: bool) -> None:
            if self._closing_on_cancel:
                return
            self.status.setText("Lỗi: " + message)
            _warn(self, message)

        worker.finished_ok.connect(finish_ok)
        worker.failed.connect(finish_error)

        def finished() -> None:
            self._workers.remove(worker)
            self._active_cancel = None
            for widget in (button, self.test_btn, self.tts_btn, self.engine, self.source, self.target):
                widget.setEnabled(True)
            self._update_voice_catalog_controls()
            if self._closing_on_cancel and not self._workers:
                self._closing_on_cancel = False
                super(SettingsDialog, self).reject()

        worker.finished.connect(finished)
        worker.finished.connect(worker.deleteLater)
        self._workers.append(worker)
        worker.start()
        self._update_voice_catalog_controls()

    def _probe_chat(self) -> None:
        if any(worker.isRunning() for worker in self._workers):
            return
        try:
            config = ChatConfig(
                self.url.text(), self.model.text(), self.mode.currentText(), streaming=self.streaming.isChecked(),
                reasoning_effort=self.reasoning_effort.currentText(),
            )
            secret = "" if self.clear_key.isChecked() else (self._clean_api_key() or get_secret(config.base_url))
            client = ChatClient(config, secret, on_usage=self.usage_received.emit)
        except (ValueError, ChatError) as exc:
            _warn(self, str(exc))
            return

        def done(_result: object) -> None:
            _info(self, "Kết nối thành công; máy chủ trả dữ liệu có cấu trúc.")

        self._run_worker(
            lambda progress: client.probe(), done, self.test_btn, "Đang thử kết nối…", cancel=client.cancel
        )

    def _probe_tts(self) -> None:
        if any(worker.isRunning() for worker in self._workers):
            return
        try:
            config = self._tts()
        except ValueError as exc:
            _warn(self, str(exc))
            return
        try:
            source = language_code(self.source.currentText())
            target = language_code(self.target.text())
        except ValueError as exc:
            _warn(self, str(exc))
            return

        active_sessions: list[TtsSession] = []

        def job(progress: _Progress) -> tuple[int, str, str, dict[str, list[Voice]]]:
            with TtsSession(config) as session:
                active_sessions.append(session)
                try:
                    voices = session.voices()
                    discovered: dict[str, list[Voice]] = {}
                    for lang in dict.fromkeys((source, target)):
                        matched = session.voices(lang)
                        if matched:
                            save_cached_voices(self._voice_cache_path, config, lang, matched)
                            discovered[lang] = [
                                voice for voice in matched if not voice.base_voice_id and not voice.emotion
                            ]
                    candidates = session.voices(source) or session.voices(target)
                    if not candidates:
                        if config.engine == "omnivoice":
                            return len(voices), "", "", discovered
                        raise ValueError(f"Model không có giọng phù hợp cho {source} hoặc {target}.")
                    voice = candidates[0]
                    folder = Path(tempfile.mkdtemp(prefix="story-tts-"))
                    output = folder / "mau.wav"
                    session.synthesize(
                        _sample_text(voice.language), voice.id, voice.language, output
                    )
                    return len(voices), str(output), f"{voice.label} ({voice.language})", discovered
                finally:
                    active_sessions.remove(session)

        def done(result: tuple[int, str, str, dict[str, list[Voice]]]) -> None:
            count, path, label, discovered = result
            for lang, base_voices in discovered.items():
                self._voice_catalogs[(config.engine, lang)] = base_voices
                self._voice_configs[(config.engine, lang)] = config
            self._refresh_voice_catalog()
            if not path:
                _info(self, f"Đã nạp OmniVoice. Chưa có giọng cho {source} hoặc {target}. "
                            "Lưu cài đặt rồi vào Phân vai → Thêm giọng OmniVoice.")
                return
            _info(self, f"Bộ đọc hoạt động tốt ({count} giọng). Mẫu: {label}.")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self._run_worker(
            job, done, self.tts_btn, "Đang kiểm tra bộ đọc…",
            cancel=lambda: [session.close() for session in list(active_sessions)],
        )

    def accept(self) -> None:
        if any(worker.isRunning() for worker in self._workers):
            _warn(self, "Đợi tác vụ kiểm tra kết thúc rồi lưu.")
            return
        url = self.url.text().strip()
        model = self.model.text().strip()
        base = ""
        if url or model:
            try:
                base = ChatConfig(url, model, self.mode.currentText(), streaming=self.streaming.isChecked(),
                                  reasoning_effort=self.reasoning_effort.currentText()).base_url
            except ValueError as exc:
                _warn(self, str(exc))
                return
        try:
            source = language_code(self.source.currentText())
            target = language_code(self.target.text())
            style = self.translation_style.toPlainText().strip()
            if len(style) > 2000:
                raise ValueError("Ghi chú văn phong tối đa 2000 ký tự.")
            api_key = "" if self.clear_key.isChecked() else self._clean_api_key()
        except ValueError as exc:
            _warn(self, str(exc))
            return
        if self.voice_policy_drafts and isinstance(self.project, Project):
            try:
                with self.project.script_transaction():
                    for (engine, language), (ids, share) in self.voice_policy_drafts.items():
                        save_voice_policy(self.project, engine, language, sorted(ids), share)
            except (ValueError, sqlite3.Error) as exc:
                _warn(self, str(exc))
                return
        if base:
            try:
                if self.clear_key.isChecked():
                    set_secret(base, "")
                elif api_key:
                    set_secret(base, api_key)
            except (ValueError, ChatError) as exc:
                _warn(self, str(exc))
                return
        self.project.set_setting("source_language", source)
        self.project.set_setting("target_language", target)
        self.project.set_setting("translation_style", style)
        self.project.set_setting("base_url", base)
        self.project.set_setting("model", model)
        self.project.set_setting("reasoning_effort", self.reasoning_effort.currentText())
        self.project.set_setting("mode", self.mode.currentText())
        self.project.set_setting("streaming", "1" if self.streaming.isChecked() else "0")
        self.project.set_setting("chapter_concurrency", str(self.chapter_concurrency.value()))
        self.project.set_setting("input_rate", str(self.rate_in.value()))
        self.project.set_setting("output_rate", str(self.rate_out.value()))
        self._remember_tts_profile()
        self.machine.setValue("tts/engine", self._tts_engine)
        for engine, profile in self._tts_profiles.items():
            for name, value in profile.items():
                self.machine.setValue(f"tts/profiles/{engine}/{name}", value)
        for name, value in self._tts_profiles[self._tts_engine].items():
            self.machine.setValue(f"tts/{name}", value)
        super().accept()

    def reject(self) -> None:
        if any(worker.isRunning() for worker in self._workers):
            self._closing_on_cancel = True
            self.status.setText("Đang hủy tác vụ kiểm tra…")
            if self._active_cancel is not None:
                self._active_cancel()
            return
        super().reject()
