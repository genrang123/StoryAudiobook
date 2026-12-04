"""PySide6 dialog for editing listeners, directional address rules, drift review, and cross-volume defaults."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CheckBox, FluentIcon, LineEdit, PlainTextEdit, PrimaryPushButton, PushButton,
    TableWidget, ToggleButton, ToolButton,
)

from .address_rules import (
    AddressRule,
    DriftItem,
    ImportRulesResult,
    chapter_order,
    delete_address_rule,
    export_default_rules,
    import_default_rules,
    list_address_rules,
    resolve_address_rule,
    resolve_rule_from_index,
    review_address_drift,
    set_listener,
    set_rule_approved,
    upsert_address_rule,
)
from .design import (
    CONTROL_HEIGHT,
    MUTED,
    SUCCESS,
    WARNING,
    apply_design,
    filter_table,
    heading,
    search_field,
    style_table,
)
from .json_types import is_dict, is_list
from .store import Chapter, Project, Span, language_code
from .ui_common import _info, _warn
_SCENE_BREAK = re.compile(r'(?m)^[^\S\n]*(?:\*(?:[^\S\n]*\*){2,}|(?:[-=_~•·◆◇—][^\S\n]*){3,}|⁂)[^\S\n]*$')
_LISTENER_LABELS = (
    ("character", "Nhân vật cụ thể"),
    ("group", "Nhóm / nhiều người"),
    ("self", "Tự nói với chính mình"),
    ("unknown", "Chưa rõ"),
)

_SCOPE_LABELS = (
    ("default", "Mặc định toàn truyện"),
    ("scene", "Trong cảnh"),
    ("from_marker", "Từ mốc trở đi"),
)

_DRIFT_REASONS = {
    "stale": "Cần rà lại (quy tắc/người nghe đổi)",
    "term_conflict": "Từ xưng hô xung đột quy tắc",
    "stale_and_conflict": "Cần rà lại & từ xung đột",
}

_SKIP_REASONS = {
    "invalid": "dữ liệu không hợp lệ",
    "missing_speaker": "không tìm thấy người nói theo tên chuẩn",
    "ambiguous_speaker": "trùng tên chuẩn người nói",
    "missing_target": "không tìm thấy người nghe theo tên chuẩn",
    "ambiguous_target": "trùng tên chuẩn người nghe",
    "self_target": "người nói và người nghe trùng nhau",
    "existing_manual": "đã có quy tắc thủ công",
}

_EXPORT_FORMAT = "story-audiobook-address-defaults"


def _excerpt(text: str, limit: int = 56) -> str:
    single = " ".join(text.split())
    if len(single) <= limit:
        return single
    return single[: limit - 1] + "…"


def chapter_scenes(text: str) -> list[tuple[int, int, str]]:
    """Split chapter text on scene breaks into non-empty [start, end) ranges."""
    if not text:
        return []
    breaks = [(m.start(), m.end()) for m in _SCENE_BREAK.finditer(text)]
    if not breaks:
        return [(0, len(text), f"Cả chương (0–{len(text)})")]
    ranges: list[tuple[int, int]] = []
    cursor = 0
    for br_start, br_end in breaks:
        if text[cursor:br_start].strip():
            ranges.append((cursor, br_start))
        cursor = br_end
    if text[cursor:].strip():
        ranges.append((cursor, len(text)))
    if not ranges:
        return [(0, len(text), f"Cả chương (0–{len(text)})")]
    return [
        (lo, hi, f"Cảnh {idx} ({lo}–{hi})")
        for idx, (lo, hi) in enumerate(ranges, 1)
    ]


def export_approved_defaults_file(project: Project, version: str, path: Path) -> int:
    """Write approved default-scope rules for ``version`` as UTF-8 JSON."""
    lang = language_code(version)
    rules = export_default_rules(project, lang)
    payload = {
        "format": _EXPORT_FORMAT,
        "schema": 1,
        "version": lang,
        "rules": rules,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(rules)


def import_approved_defaults_file(
    project: Project,
    version: str,
    path: Path,
    *,
    overwrite_manual: bool = False,
) -> ImportRulesResult:
    """Read exported default rules JSON and import exact canonical-name matches."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if is_dict(raw):
        items = raw.get("rules")
    elif is_list(raw):
        items = raw
    else:
        raise ValueError("Tệp quy tắc xưng hô không đúng định dạng JSON.")
    if not is_list(items) or any(not isinstance(item, Mapping) for item in items):
        raise ValueError("Danh sách quy tắc trong tệp không hợp lệ.")
    return import_default_rules(project, language_code(version), items, overwrite_manual=overwrite_manual)


class AddressEditorDialog(QDialog):
    """Dialog for inspecting dialogue neighbors, fixing listeners, setting rules, and reviewing drift."""

    turns_table: TableWidget
    drift_table: TableWidget
    rules_table: TableWidget

    def __init__(self, project: Project, version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_design(app)

        self.project = project
        self.version = language_code(version)
        self.setWindowTitle(f"Xưng hô & Người nghe ({self.version})")
        self.setAccessibleName(f"Không gian rà soát xưng hô và người nghe ({self.version})")
        self.resize(1240, 700)
        self.setMinimumSize(960, 600)

        self._characters: list[tuple[int, str, str]] = []
        self._char_names: dict[int, str] = {}
        self._chapters: list[Chapter] = []
        self._chapter_map: dict[int, Chapter] = {}
        self._all_spans: list[Span] = []
        self._visible_spans: list[Span] = []
        self._span_by_id: dict[int, Span] = {}
        self._drift_items: list[DriftItem] = []
        self._visible_drift_items: list[DriftItem] = []
        self._drift_by_span_id: dict[int, DriftItem] = {}
        self._drift_spans_by_chapter: dict[int, list[Span]] = {}
        self._rules: list[AddressRule] = []
        self._visible_rules: list[AddressRule] = []
        self._rules_by_id: dict[int, AddressRule] = {}
        self._scenes: list[tuple[int, int, str]] = []
        self._editing_rule_id: int | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        header_col = QVBoxLayout()
        header_col.setContentsMargins(0, 0, 0, 0)
        header_col.setSpacing(6)
        title_widget = heading(f"Xưng hô & Người nghe ({self.version})")
        self.summary_lbl = QLabel()
        self.summary_lbl.setObjectName("designMutedHint")
        self.summary_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_lbl.setWordWrap(True)
        header_col.addWidget(title_widget)
        header_col.addWidget(self.summary_lbl)

        header = QHBoxLayout()
        header.addLayout(header_col, 1)
        self.rules_menu_btn = ToolButton(FluentIcon.MORE)
        self.rules_menu_btn.setObjectName("addressRulesMenu")
        self.rules_menu_btn.setText("Quy tắc")
        self.rules_menu_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.rules_menu_btn.setAccessibleName("Nhập, xuất và tùy chọn quy tắc mặc định")
        self.rules_menu_btn.setToolTip("Nhập hoặc xuất quy tắc mặc định đã duyệt cho tập khác.")
        self.rules_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.rules_menu = QMenu(self.rules_menu_btn)
        self.rules_menu.setToolTipsVisible(True)
        self.export_defaults_action = self.rules_menu.addAction(
            "Xuất quy tắc mặc định đã duyệt…", self._export_defaults
        )
        self.export_defaults_action.setToolTip("Lưu các quy tắc mặc định đã duyệt ra tệp JSON để dùng cho tập khác.")
        self.import_defaults_action = self.rules_menu.addAction("Nhập quy tắc mặc định…", self._import_defaults)
        self.import_defaults_action.setToolTip("Chỉ ghép nhân vật có tên chuẩn trùng khớp hoàn toàn.")
        self.rules_menu.addSeparator()
        self.overwrite_import_action = self.rules_menu.addAction("Ghi đè quy tắc thủ công khi nhập")
        self.overwrite_import_action.setCheckable(True)
        self.overwrite_import_action.setToolTip(
            "Mặc định tắt để giữ quy tắc thủ công. Khi bật, nhập sẽ ghi đè quy tắc thủ công của cùng cặp nhân vật."
        )
        self.rules_menu_btn.setMenu(self.rules_menu)
        header.addWidget(self.rules_menu_btn, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(header)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setAccessibleName("Điều hướng rà soát ngôn ngữ")
        self.tabs.addTab(self._build_dialogue_tab(), "Hội thoại")
        self.tabs.addTab(self._build_drift_tab(), "Rà soát lệch xưng hô (0)")
        self.tabs.addTab(self._build_rules_tab(), "Quy tắc (0)")
        root.addWidget(self.tabs, 1)

        for seq, delta in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(
                lambda d=delta: self.tabs.setCurrentIndex((self.tabs.currentIndex() + d) % self.tabs.count())
            )

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        footer_hint = QLabel(
            "Các thao tác người nghe, quy tắc và bản dịch lưu trực tiếp; không bắt buộc xử lý hết trước khi hoàn tất."
        )
        footer_hint.setObjectName("designMutedHint")
        footer_hint.setTextFormat(Qt.TextFormat.PlainText)
        footer_hint.setWordWrap(True)
        bottom.addWidget(footer_hint, 1)
        self.cancel_btn = PushButton("Để sau")
        self.cancel_btn.setAccessibleName("Để sau")
        self.finish_btn = PrimaryPushButton("Hoàn tất")
        self.finish_btn.setAccessibleName("Hoàn tất rà soát xưng hô")
        self.finish_btn.setDefault(True)
        self.cancel_btn.clicked.connect(self.reject)
        self.finish_btn.clicked.connect(self.accept)
        bottom.addWidget(self.cancel_btn)
        bottom.addWidget(self.finish_btn)
        root.addLayout(bottom)

        self._reload_all()
        for combo in (
            self.chapter_combo, self.drift_chapter_combo, self.drift_reason_combo,
            self.turns_filter_combo, self.rules_filter_combo, self.listener_kind_combo,
            self.listener_char_combo, self.rule_speaker_combo, self.rule_target_kind_combo,
            self.rule_target_char_combo, self.rule_scope_combo, self.scene_combo,
        ):
            combo.setMinimumContentsLength(12)
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.setToolTip(combo.currentText())
            combo.currentTextChanged.connect(combo.setToolTip)

    def _build_dialogue_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.dialogue_splitter = splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("addressWorkspace")
        splitter.setChildrenCollapsible(False)
        table_pane = QWidget()
        table_pane.setMinimumWidth(380)
        table_layout = QVBoxLayout(table_pane)
        table_layout.setContentsMargins(0, 0, 0, 0)
        table_layout.setSpacing(8)
        filters = QHBoxLayout()
        filters.setSpacing(8)
        chap_lbl = QLabel("Chương:")
        chap_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.chapter_combo = QComboBox()
        self.chapter_combo.setAccessibleName("Chọn chương trong hội thoại")
        self.chapter_combo.setMinimumWidth(190)
        self.chapter_combo.setFixedHeight(CONTROL_HEIGHT)
        self.chapter_combo.currentIndexChanged.connect(self._on_chapter_changed)

        self.turns_search_edit = search_field("Tìm người nói, nghe, xưng hô, nội dung…")
        self.turns_search_edit.setToolTip("Lọc nhanh các lượt trong chương hiện tại theo văn bản hiển thị.")
        self.turns_search_edit.textChanged.connect(self._on_turns_search_changed)

        self.turns_filter_combo = QComboBox()
        self.turns_filter_combo.setAccessibleName("Lọc trạng thái lượt")
        self.turns_filter_combo.setFixedHeight(CONTROL_HEIGHT)
        for key, label in (
            ("all", "Tất cả lượt"),
            ("unknown_listener", "Chưa rõ người nghe"),
            ("inferred_listener", "Người nghe suy luận"),
            ("manual_listener", "Người nghe gán tay"),
            ("stale", "Cần rà lại (cũ)"),
            ("untranslated", "Chưa dịch"),
        ):
            self.turns_filter_combo.addItem(label, key)
        self.turns_filter_combo.currentIndexChanged.connect(self._refresh_turns)

        self.dialogue_only_chk = CheckBox("Chỉ hiện lời thoại")
        self.dialogue_only_chk.setAccessibleName("Chỉ hiện lời thoại")
        self.dialogue_only_chk.setChecked(True)
        self.dialogue_only_chk.toggled.connect(self._refresh_turns)

        self.prev_turn_btn = PushButton("← Trước")
        self.prev_turn_btn.setAccessibleName("Lượt trước")
        self.prev_turn_btn.setToolTip("Chuyển tới lượt hiển thị phía trước.")
        self.prev_turn_btn.setFixedHeight(CONTROL_HEIGHT)
        self.turn_position_lbl = QLabel("0 / 0")
        self.turn_position_lbl.setObjectName("designMutedHint")
        self.turn_position_lbl.setAccessibleName("Vị trí lượt hiện tại")
        self.turn_position_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.next_turn_btn = PushButton("Sau →")
        self.next_turn_btn.setAccessibleName("Lượt sau")
        self.next_turn_btn.setToolTip("Chuyển tới lượt hiển thị tiếp theo.")
        self.next_turn_btn.setFixedHeight(CONTROL_HEIGHT)
        self.prev_turn_btn.clicked.connect(lambda: self._step_table(self.turns_table, -1))
        self.next_turn_btn.clicked.connect(lambda: self._step_table(self.turns_table, 1))

        filters.addWidget(chap_lbl)
        filters.addWidget(self.chapter_combo, 1)
        table_layout.addLayout(filters)
        table_layout.addWidget(self.turns_search_edit)
        status_filters = QHBoxLayout()
        status_filters.setSpacing(8)
        status_filters.addWidget(self.turns_filter_combo, 1)
        status_filters.addWidget(self.dialogue_only_chk)
        table_layout.addLayout(status_filters)

        self.turns_table = TableWidget()
        self.turns_table.setAccessibleName("Danh sách lượt thoại trong chương")
        self.turns_table.setColumnCount(8)
        self.turns_table.setHorizontalHeaderLabels(
            ["#", "Vị trí", "Người nói", "Người nghe", "Trạng thái", "Xưng hô áp dụng", "Nguyên văn", "Bản dịch"]
        )
        self.turns_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.turns_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.turns_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        style_table(self.turns_table)
        header = self.turns_table.horizontalHeader()
        header.setMinimumSectionSize(36)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for column, width in ((0, 42), (1, 80), (2, 95), (3, 95), (4, 85), (5, 120), (6, 150), (7, 150)):
            header.resizeSection(column, width)
        self.turns_table.currentCellChanged.connect(self._on_turn_selected)
        table_layout.addWidget(self.turns_table, 1)
        turn_nav = QHBoxLayout()
        turn_nav.addWidget(self.prev_turn_btn)
        turn_nav.addStretch(1)
        turn_nav.addWidget(self.turn_position_lbl)
        turn_nav.addStretch(1)
        turn_nav.addWidget(self.next_turn_btn)
        table_layout.addLayout(turn_nav)
        splitter.addWidget(table_pane)

        self.inspector = QWidget()
        self.inspector.setMinimumWidth(440)
        inspector_layout = QVBoxLayout(self.inspector)
        inspector_layout.setContentsMargins(0, 0, 0, 0)
        inspector_layout.setSpacing(8)
        self.inspector_scroll = inspector_scroll = QScrollArea()
        inspector_scroll.setObjectName("addressInspectorFields")
        inspector_scroll.setWidgetResizable(True)
        inspector_scroll.setFrameShape(QFrame.Shape.NoFrame)
        inspector_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inspector_scroll.setAccessibleName("Chi tiết lượt đang chọn, cuộn để chỉnh sửa")

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 0, 6, 4)
        right_layout.setSpacing(8)

        context_box = QGroupBox("Ngữ cảnh lượt đang chọn")
        context_layout = QVBoxLayout(context_box)
        context_layout.setSpacing(6)
        self.turn_pair_lbl = QLabel("Chưa chọn lượt nào.")
        self.turn_pair_lbl.setWordWrap(True)
        self.turn_pair_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.turn_pair_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.listener_state_lbl = QLabel("")
        self.listener_state_lbl.setWordWrap(True)
        self.listener_state_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_turn_preview = QLabel("")
        self.selected_turn_preview.setWordWrap(True)
        self.selected_turn_preview.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_turn_preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.neighbors_view = PlainTextEdit()
        self.neighbors_view.setAccessibleName("Ngữ cảnh lân cận của lượt đang chọn")
        self.neighbors_view.setReadOnly(True)
        self.neighbors_view.setMinimumHeight(110)
        self.neighbors_view.setMaximumHeight(165)
        context_layout.addWidget(self.turn_pair_lbl)
        context_layout.addWidget(self.listener_state_lbl)
        context_layout.addWidget(self.selected_turn_preview)
        context_layout.addWidget(self.neighbors_view)
        right_layout.addWidget(context_box)

        listener_box = QGroupBox("Người nghe của lượt đang chọn")
        self.listener_form = listener_form = QFormLayout(listener_box)
        listener_form.setSpacing(6)
        listener_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        listener_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.listener_origin_lbl = QLabel("—")
        self.listener_origin_lbl.setWordWrap(True)
        self.listener_origin_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.listener_kind_combo = QComboBox()
        self.listener_kind_combo.setAccessibleName("Loại người nghe")
        self.listener_kind_combo.setFixedHeight(CONTROL_HEIGHT)
        for kind, label in _LISTENER_LABELS:
            self.listener_kind_combo.addItem(label, kind)
        self.listener_kind_combo.currentIndexChanged.connect(self._sync_listener_controls)
        self.listener_char_combo = QComboBox()
        self.listener_char_combo.setAccessibleName("Nhân vật nghe")
        self.listener_char_combo.setFixedHeight(CONTROL_HEIGHT)
        self.save_listener_btn = PushButton("Lưu người nghe")
        self.save_listener_btn.setAccessibleName("Lưu người nghe")
        self.save_listener_btn.setToolTip("Lưu người nghe thủ công cho lượt đang chọn và đánh dấu cần rà lại nếu đổi xưng hô.")
        self.save_listener_btn.clicked.connect(self._save_listener)
        listener_form.addRow("Trạng thái:", self.listener_origin_lbl)
        listener_form.addRow("Loại người nghe:", self.listener_kind_combo)
        listener_form.addRow("Nhân vật nghe:", self.listener_char_combo)
        right_layout.addWidget(listener_box)

        rule_box = QGroupBox("Quy tắc xưng hô thủ công")
        self.rule_form = rule_form = QFormLayout(rule_box)
        rule_form.setSpacing(6)
        rule_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        rule_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.resolved_rule_lbl = QLabel("Chưa có quy tắc áp dụng.")
        self.resolved_rule_lbl.setWordWrap(True)
        self.resolved_rule_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.rule_speaker_combo = QComboBox()
        self.rule_speaker_combo.setAccessibleName("Người nói trong quy tắc")
        self.rule_speaker_combo.setFixedHeight(CONTROL_HEIGHT)
        self.rule_target_kind_combo = QComboBox()
        self.rule_target_kind_combo.setAccessibleName("Loại người nghe trong quy tắc")
        self.rule_target_kind_combo.setFixedHeight(CONTROL_HEIGHT)
        for kind, label in _LISTENER_LABELS:
            self.rule_target_kind_combo.addItem(label, kind)
        self.rule_target_kind_combo.currentIndexChanged.connect(self._sync_rule_controls)
        self.rule_target_char_combo = QComboBox()
        self.rule_target_char_combo.setAccessibleName("Nhân vật nghe trong quy tắc")
        self.rule_target_char_combo.setFixedHeight(CONTROL_HEIGHT)
        self.rule_scope_combo = QComboBox()
        self.rule_scope_combo.setAccessibleName("Phạm vi quy tắc")
        self.rule_scope_combo.setFixedHeight(CONTROL_HEIGHT)
        for scope, label in _SCOPE_LABELS:
            self.rule_scope_combo.addItem(label, scope)
        self.rule_scope_combo.currentIndexChanged.connect(self._on_rule_scope_changed)
        self.scene_combo = QComboBox()
        self.scene_combo.setAccessibleName("Cảnh trong chương")
        self.scene_combo.setFixedHeight(CONTROL_HEIGHT)
        self.scene_combo.currentIndexChanged.connect(self._on_scene_selected)
        self.rule_start_spin = QSpinBox()
        self.rule_start_spin.setAccessibleName("Vị trí bắt đầu quy tắc")
        self.rule_start_spin.setFixedHeight(CONTROL_HEIGHT)
        self.rule_start_spin.setRange(0, 10_000_000)
        self.rule_end_spin = QSpinBox()
        self.rule_end_spin.setAccessibleName("Vị trí kết thúc quy tắc")
        self.rule_end_spin.setFixedHeight(CONTROL_HEIGHT)
        self.rule_end_spin.setRange(1, 10_000_000)
        self.rule_bounds_row = bounds_row = QHBoxLayout()
        bounds_row.setSpacing(6)
        bounds_row.addWidget(QLabel("Từ:"))
        bounds_row.addWidget(self.rule_start_spin)
        bounds_row.addWidget(QLabel("Đến:"))
        bounds_row.addWidget(self.rule_end_spin)
        self.self_term_edit = LineEdit()
        self.self_term_edit.setAccessibleName("Từ tự xưng")
        self.self_term_edit.setFixedHeight(CONTROL_HEIGHT)
        self.self_term_edit.setPlaceholderText("Ví dụ: tôi, em, mình")
        self.address_term_edit = LineEdit()
        self.address_term_edit.setAccessibleName("Từ gọi đối phương")
        self.address_term_edit.setFixedHeight(CONTROL_HEIGHT)
        self.address_term_edit.setPlaceholderText("Ví dụ: cậu, cô, anh")
        self.rule_note_edit = LineEdit()
        self.rule_note_edit.setAccessibleName("Ghi chú quy tắc")
        self.rule_note_edit.setFixedHeight(CONTROL_HEIGHT)
        self.rule_note_edit.setPlaceholderText("Ghi chú ngữ cảnh (tuỳ chọn)")
        self.rule_approved_chk = CheckBox("Đã duyệt (áp dụng khi dịch)")
        self.rule_approved_chk.setAccessibleName("Đã duyệt quy tắc")
        self.rule_approved_chk.setChecked(True)
        self.save_rule_btn = PrimaryPushButton("Lưu quy tắc")
        self.save_rule_btn.setAccessibleName("Lưu quy tắc xưng hô")
        self.save_rule_btn.setToolTip("Lưu các trường quy tắc đang sửa; chỉ quy tắc đã duyệt mới được áp dụng khi dịch.")
        self.clear_rule_btn = PushButton("Xóa khung nhập")
        self.clear_rule_btn.setAccessibleName("Xóa khung nhập quy tắc")
        self.clear_rule_btn.setToolTip("Xóa từ tự xưng, từ gọi và ghi chú trong khung nhập; giữ nguyên quy tắc đã lưu.")
        self.save_rule_btn.clicked.connect(self._save_rule)
        self.clear_rule_btn.clicked.connect(self._clear_rule_inputs)

        rule_form.addRow("Người nói:", self.rule_speaker_combo)
        rule_form.addRow("Loại người nghe:", self.rule_target_kind_combo)
        rule_form.addRow("Nhân vật nghe:", self.rule_target_char_combo)
        rule_form.addRow("Phạm vi:", self.rule_scope_combo)
        rule_form.addRow("Cảnh trong chương:", self.scene_combo)
        rule_form.addRow("Khoảng ký tự:", bounds_row)
        rule_form.addRow("Tự xưng:", self.self_term_edit)
        rule_form.addRow("Gọi đối phương:", self.address_term_edit)
        rule_form.addRow("Ghi chú:", self.rule_note_edit)
        rule_form.addRow(self.rule_approved_chk)
        rule_form.addRow(self.clear_rule_btn)
        right_layout.addWidget(self.resolved_rule_lbl)
        self.rule_box = rule_box
        self.rule_editor_btn = ToggleButton("Sửa hoặc tạo quy tắc…")
        self.rule_editor_btn.setAccessibleName("Mở hoặc đóng các trường quy tắc xưng hô")
        self.rule_editor_btn.setToolTip("Chỉnh cặp nhân vật, phạm vi và từ xưng hô, rồi chọn Lưu quy tắc ở dưới.")
        self.rule_editor_btn.toggled.connect(self._show_rule_editor)
        right_layout.addWidget(self.rule_editor_btn)
        right_layout.addWidget(rule_box)
        rule_box.hide()
        self.save_rule_btn.hide()

        trans_box = QGroupBox("Bản dịch tay của lượt đang chọn")
        trans_layout = QVBoxLayout(trans_box)
        trans_layout.setSpacing(6)
        self.translation_status_lbl = QLabel("")
        self.translation_status_lbl.setWordWrap(True)
        self.translation_status_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.translation_edit = PlainTextEdit()
        self.translation_edit.setAccessibleName("Nội dung bản dịch lượt đang chọn")
        self.translation_edit.setMinimumHeight(72)
        self.translation_edit.setMaximumHeight(105)
        trans_btns = QHBoxLayout()
        trans_btns.setSpacing(8)
        self.save_translation_btn = PushButton("Lưu bản dịch tay")
        self.save_translation_btn.setAccessibleName("Lưu bản dịch tay")
        self.save_translation_btn.setToolTip("Lưu nguyên văn nội dung đang nhập làm bản dịch thủ công cho lượt đang chọn.")
        self.confirm_translation_btn = PushButton("Xác nhận giữ bản dịch")
        self.confirm_translation_btn.setAccessibleName("Xác nhận giữ bản dịch hiện tại")
        self.confirm_translation_btn.setToolTip("Giữ bản dịch đã lưu và xác nhận đã rà lại; không lưu nội dung đang nhập.")
        self.save_translation_btn.clicked.connect(self._save_translation)
        self.confirm_translation_btn.clicked.connect(self._confirm_selected_translation)
        trans_btns.addWidget(self.save_translation_btn)
        trans_btns.addWidget(self.confirm_translation_btn)
        trans_layout.addWidget(self.translation_status_lbl)
        trans_layout.addWidget(self.translation_edit)
        right_layout.addWidget(trans_box)
        right_layout.addStretch(1)

        inspector_scroll.setWidget(right)
        inspector_layout.addWidget(inspector_scroll, 1)
        self.inspector_footer = QFrame()
        self.inspector_footer.setObjectName("addressInspectorFooter")
        self.inspector_footer.setAccessibleName("Lưu người nghe, quy tắc và bản dịch của lượt đang chọn")
        footer_layout = QVBoxLayout(self.inspector_footer)
        footer_layout.setContentsMargins(4, 6, 6, 0)
        footer_layout.setSpacing(8)
        edit_actions = QHBoxLayout()
        edit_actions.setSpacing(8)
        edit_actions.addWidget(self.save_listener_btn)
        edit_actions.addWidget(self.save_rule_btn)
        edit_actions.addStretch(1)
        footer_layout.addLayout(edit_actions)
        footer_layout.addLayout(trans_btns)
        inspector_layout.addWidget(self.inspector_footer)
        splitter.addWidget(self.inspector)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([680, 520])
        layout.addWidget(splitter, 1)
        return tab

    def _show_rule_editor(self, visible: bool) -> None:
        self.rule_box.setVisible(visible)
        self.save_rule_btn.setVisible(visible)
        if visible:
            self.rule_form.activate()
            self.inspector_scroll.ensureWidgetVisible(self.rule_speaker_combo)

    def _new_rule(self) -> None:
        self._editing_rule_id = None
        self.tabs.setCurrentIndex(0)
        self.rule_editor_btn.setChecked(True)
        self._clear_rule_inputs()
        self.self_term_edit.setFocus()
        self.inspector_scroll.ensureWidgetVisible(self.rule_speaker_combo)

    def _build_drift_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        note = QLabel(
            "Chỉ rà soát các lượt bị đánh dấu cũ hoặc dùng từ xưng hô xung đột với quy tắc đang áp dụng; "
            "không báo lỗi khi câu lược bỏ đại từ và không tự động thay thế bản dịch."
        )
        note.setObjectName("designMutedHint")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(note)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("Chương:"))
        self.drift_chapter_combo = QComboBox()
        self.drift_chapter_combo.setAccessibleName("Lọc lệch xưng hô theo chương")
        self.drift_chapter_combo.setFixedHeight(CONTROL_HEIGHT)
        self.drift_chapter_combo.currentIndexChanged.connect(self._refresh_drift)

        bar.addWidget(QLabel("Lý do:"))
        self.drift_reason_combo = QComboBox()
        self.drift_reason_combo.setAccessibleName("Lọc theo lý do lệch xưng hô")
        self.drift_reason_combo.setFixedHeight(CONTROL_HEIGHT)
        self.drift_reason_combo.addItem("Tất cả lý do", "all")
        for reason_key, reason_label in _DRIFT_REASONS.items():
            self.drift_reason_combo.addItem(reason_label, reason_key)
        self.drift_reason_combo.currentIndexChanged.connect(self._refresh_drift)

        self.drift_search_edit = search_field("Tìm cặp xưng hô, từ xung đột, bản dịch…")
        self.drift_search_edit.setToolTip("Lọc danh sách lệch xưng hô trong phạm vi chương và lý do đã chọn.")
        self.drift_search_edit.textChanged.connect(self._on_drift_search_changed)

        self.prev_drift_btn = PushButton("← Trước")
        self.prev_drift_btn.setAccessibleName("Mục lệch trước")
        self.prev_drift_btn.setFixedHeight(CONTROL_HEIGHT)
        self.drift_position_lbl = QLabel("0 / 0")
        self.drift_position_lbl.setObjectName("designMutedHint")
        self.drift_position_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.next_drift_btn = PushButton("Sau →")
        self.next_drift_btn.setAccessibleName("Mục lệch sau")
        self.next_drift_btn.setFixedHeight(CONTROL_HEIGHT)
        self.prev_drift_btn.clicked.connect(lambda: self._step_table(self.drift_table, -1))
        self.next_drift_btn.clicked.connect(lambda: self._step_table(self.drift_table, 1))

        self.refresh_drift_btn = PushButton("Làm mới")
        self.refresh_drift_btn.setAccessibleName("Làm mới danh sách lệch xưng hô")
        self.refresh_drift_btn.setFixedHeight(CONTROL_HEIGHT)
        self.refresh_drift_btn.clicked.connect(self._refresh_drift)

        bar.addWidget(self.drift_chapter_combo, 1)
        bar.addWidget(self.drift_reason_combo)
        bar.addWidget(self.drift_search_edit, 2)
        bar.addWidget(self.prev_drift_btn)
        bar.addWidget(self.drift_position_lbl)
        bar.addWidget(self.next_drift_btn)
        bar.addWidget(self.refresh_drift_btn)
        layout.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)

        self.drift_table = TableWidget()
        self.drift_table.setAccessibleName("Danh sách lượt nghi lệch xưng hô")
        self.drift_table.setColumnCount(7)
        self.drift_table.setHorizontalHeaderLabels(
            ["Chương", "Vị trí", "Cặp xưng hô", "Lý do", "Kỳ vọng", "Từ xung đột", "Bản dịch hiện tại"]
        )
        self.drift_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.drift_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.drift_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        style_table(self.drift_table)
        header = self.drift_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.drift_table.currentCellChanged.connect(self._on_drift_selected)
        self.drift_table.setMinimumHeight(100)
        self.drift_table.cellDoubleClicked.connect(self._jump_to_drift)
        splitter.addWidget(self.drift_table)

        bottom_pane = QWidget()
        bottom_layout = QVBoxLayout(bottom_pane)
        bottom_layout.setContentsMargins(0, 4, 0, 0)
        bottom_layout.setSpacing(8)

        self.drift_context_view = PlainTextEdit()
        self.drift_context_view.setAccessibleName("Ngữ cảnh lượt lệch xưng hô đang chọn")
        self.drift_context_view.setReadOnly(True)
        self.drift_context_view.setMinimumHeight(105)
        bottom_layout.addWidget(self.drift_context_view, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.drift_jump_btn = PushButton("Đi tới lượt trong Hội thoại")
        self.drift_jump_btn.setAccessibleName("Đi tới lượt trong Hội thoại")
        self.drift_confirm_btn = PushButton("Xác nhận giữ nguyên bản dịch")
        self.drift_confirm_btn.setAccessibleName("Xác nhận giữ nguyên bản dịch")
        self.drift_confirm_btn.setToolTip("Giữ bản dịch đã lưu và xác nhận đã rà soát; không tự thay từ xưng hô.")
        self.drift_rule_btn = PushButton("Tạo quy tắc từ mốc này")
        self.drift_rule_btn.setAccessibleName("Tạo quy tắc từ mốc này")
        self.drift_rule_btn.setToolTip("Mở lượt trong Hội thoại và tạo quy tắc áp dụng từ vị trí lượt này trở đi.")
        self.drift_jump_btn.clicked.connect(self._jump_to_drift)
        self.drift_confirm_btn.clicked.connect(self._confirm_drift_translation)
        self.drift_rule_btn.clicked.connect(self._rule_from_drift)
        actions.addWidget(self.drift_jump_btn)
        actions.addWidget(self.drift_confirm_btn)
        actions.addWidget(self.drift_rule_btn)
        actions.addStretch(1)
        self.drift_continue_btn = PushButton("Tiếp tục trong Hội thoại")
        self.drift_continue_btn.setAccessibleName("Mở Hội thoại để kiểm tra người nghe hoặc quy tắc")
        self.drift_continue_btn.clicked.connect(lambda: self.tabs.setCurrentIndex(0))
        actions.addWidget(self.drift_continue_btn)
        bottom_layout.addLayout(actions)

        splitter.addWidget(bottom_pane)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([340, 175])
        layout.addWidget(splitter, 1)
        return tab

    def _build_rules_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("Lọc:"))
        self.rules_filter_combo = QComboBox()
        self.rules_filter_combo.setAccessibleName("Lọc danh sách quy tắc")
        self.rules_filter_combo.setFixedHeight(CONTROL_HEIGHT)
        for key, label in (
            ("all", "Tất cả quy tắc"),
            ("approved", "Đã duyệt"),
            ("pending", "Chờ duyệt"),
            ("default", "Phạm vi: Mặc định"),
            ("scene", "Phạm vi: Trong cảnh"),
            ("from_marker", "Phạm vi: Từ mốc"),
            ("manual", "Nguồn: Thủ công"),
            ("suggested", "Nguồn: Đề xuất"),
        ):
            self.rules_filter_combo.addItem(label, key)
        self.rules_filter_combo.currentIndexChanged.connect(self._refresh_rules)

        self.rules_search_edit = search_field("Tìm theo người nói, người nghe, từ xưng hô, ghi chú…")
        self.rules_search_edit.setToolTip("Lọc riêng danh sách quy tắc theo nhân vật, từ xưng hô hoặc ghi chú.")
        self.rules_search_edit.textChanged.connect(self._on_rules_search_changed)

        self.prev_rule_btn = PushButton("← Trước")
        self.prev_rule_btn.setAccessibleName("Quy tắc trước")
        self.prev_rule_btn.setFixedHeight(CONTROL_HEIGHT)
        self.rule_position_lbl = QLabel("0 / 0")
        self.rule_position_lbl.setObjectName("designMutedHint")
        self.rule_position_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.next_rule_btn = PushButton("Sau →")
        self.next_rule_btn.setAccessibleName("Quy tắc sau")
        self.next_rule_btn.setFixedHeight(CONTROL_HEIGHT)
        self.prev_rule_btn.clicked.connect(lambda: self._step_table(self.rules_table, -1))
        self.next_rule_btn.clicked.connect(lambda: self._step_table(self.rules_table, 1))

        bar.addWidget(self.rules_filter_combo)
        bar.addWidget(self.rules_search_edit, 1)
        bar.addWidget(self.prev_rule_btn)
        bar.addWidget(self.rule_position_lbl)
        bar.addWidget(self.next_rule_btn)
        layout.addLayout(bar)

        self.rules_table = TableWidget()
        self.rules_table.setAccessibleName("Danh sách quy tắc xưng hô")
        self.rules_table.setColumnCount(9)
        self.rules_table.setHorizontalHeaderLabels(
            ["Người nói", "Người nghe", "Phạm vi", "Vị trí", "Tự xưng", "Gọi đối phương", "Ghi chú", "Nguồn", "Duyệt"]
        )
        self.rules_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rules_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        style_table(self.rules_table)
        header = self.rules_table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.rules_table.currentCellChanged.connect(self._sync_rules_buttons)
        layout.addWidget(self.rules_table, 1)

        self.rule_detail_lbl = QLabel("Chọn một quy tắc để xem phạm vi và trạng thái duyệt.")
        self.rule_detail_lbl.setObjectName("designMutedHint")
        self.rule_detail_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.rule_detail_lbl.setWordWrap(True)
        layout.addWidget(self.rule_detail_lbl)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.new_rule_btn = PushButton("Tạo quy tắc…")
        self.new_rule_btn.setAccessibleName("Tạo quy tắc xưng hô trong Hội thoại")
        self.new_rule_btn.setToolTip("Mở khung quy tắc cho cặp nhân vật đang chọn trong Hội thoại.")
        self.new_rule_btn.clicked.connect(self._new_rule)
        actions.addWidget(self.new_rule_btn)
        self.toggle_approve_btn = PushButton("Duyệt / Bỏ duyệt")
        self.toggle_approve_btn.setAccessibleName("Duyệt hoặc bỏ duyệt quy tắc đang chọn")
        self.load_rule_btn = PushButton("Sửa trong khung quy tắc")
        self.load_rule_btn.setAccessibleName("Mở quy tắc đang chọn trong khung chỉnh sửa")
        self.delete_rule_btn = PushButton("Xóa quy tắc")
        self.delete_rule_btn.setObjectName("dangerButton")
        self.delete_rule_btn.setAccessibleName("Xóa quy tắc đang chọn")
        self.toggle_approve_btn.clicked.connect(self._toggle_rule_approved)
        self.load_rule_btn.clicked.connect(self._load_selected_rule)
        self.delete_rule_btn.clicked.connect(self._delete_selected_rule)
        actions.addWidget(self.toggle_approve_btn)
        actions.addWidget(self.load_rule_btn)
        actions.addWidget(self.delete_rule_btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        return tab

    def _reload_all(self, *, keep_chapter_id: int | None = None, keep_span_id: int | None = None) -> None:
        chapter = self._current_chapter()
        if keep_chapter_id is None and chapter is not None:
            keep_chapter_id = chapter.id
        span = self._current_span()
        if keep_span_id is None and span is not None:
            keep_span_id = span.id

        self._characters = self.project.characters()
        self._char_names = {char_id: name for char_id, name, _ in self._characters}
        self._chapters = self.project.chapters()
        self._chapter_map = {ch.id: ch for ch in self._chapters}

        self._populate_character_combos()
        self._populate_chapter_combos(keep_chapter_id)
        self._refresh_rules()
        self._refresh_turns(keep_span_id=keep_span_id)
        self._refresh_drift()
        self._update_summary()

    def _populate_character_combos(self) -> None:
        for combo in (self.listener_char_combo, self.rule_speaker_combo, self.rule_target_char_combo):
            current = combo.currentData()
            with QSignalBlocker(combo):
                combo.clear()
                for char_id, name, _ in self._characters:
                    combo.addItem(name, char_id)
                if current is not None:
                    idx = combo.findData(current)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)

    def _populate_chapter_combos(self, keep_chapter_id: int | None) -> None:
        with QSignalBlocker(self.chapter_combo):
            self.chapter_combo.clear()
            for ch in self._chapters:
                prefix = "" if ch.included else "[Bỏ qua] "
                self.chapter_combo.addItem(f"{ch.id}. {prefix}{ch.title}", ch.id)
            if keep_chapter_id is not None:
                idx = self.chapter_combo.findData(keep_chapter_id)
                if idx >= 0:
                    self.chapter_combo.setCurrentIndex(idx)

        drift_current = self.drift_chapter_combo.currentData()
        with QSignalBlocker(self.drift_chapter_combo):
            self.drift_chapter_combo.clear()
            self.drift_chapter_combo.addItem("Tất cả chương", None)
            for ch in self._chapters:
                self.drift_chapter_combo.addItem(f"{ch.id}. {ch.title}", ch.id)
            if drift_current is not None:
                idx = self.drift_chapter_combo.findData(drift_current)
                if idx >= 0:
                    self.drift_chapter_combo.setCurrentIndex(idx)

    def _current_chapter(self) -> Chapter | None:
        chap_id = self.chapter_combo.currentData()
        return self._chapter_map.get(chap_id) if isinstance(chap_id, int) else None

    def _current_span(self) -> Span | None:
        row = self.turns_table.currentRow()
        if row < 0 or row >= self.turns_table.rowCount() or self.turns_table.isRowHidden(row):
            return None
        item = self.turns_table.item(row, 0)
        if item is not None:
            span_id = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(span_id, int) and span_id in self._span_by_id:
                return self._span_by_id[span_id]
        if 0 <= row < len(self._visible_spans):
            return self._visible_spans[row]
        return None

    def _visible_rows(self, table: TableWidget) -> list[int]:
        return [row for row in range(table.rowCount()) if not table.isRowHidden(row)]

    def _step_table(self, table: TableWidget, delta: int) -> None:
        visible = self._visible_rows(table)
        if not visible:
            return
        cur = table.currentRow()
        if cur not in visible:
            target = visible[0] if delta >= 0 else visible[-1]
        else:
            pos = visible.index(cur) + delta
            if not 0 <= pos < len(visible):
                return
            target = visible[pos]
        table.setCurrentCell(target, 0)
        item = table.item(target, 0)
        if item is not None:
            table.scrollToItem(item)

    def _sync_table_nav(
        self,
        table: TableWidget,
        prev_btn: PushButton,
        next_btn: PushButton,
        pos_lbl: QLabel,
    ) -> None:
        visible = self._visible_rows(table)
        total = len(visible)
        cur = table.currentRow()
        if cur in visible:
            idx = visible.index(cur)
            pos_lbl.setText(f"{idx + 1} / {total}")
            prev_btn.setEnabled(idx > 0)
            next_btn.setEnabled(idx + 1 < total)
        else:
            pos_lbl.setText(f"0 / {total}")
            prev_btn.setEnabled(False)
            next_btn.setEnabled(total > 0)

    def _apply_search_filter(
        self,
        table: TableWidget,
        query: str,
        *,
        keep_row: int | None = None,
        fallback_row: int | None = None,
    ) -> int:
        filter_table(table, query)
        visible = self._visible_rows(table)
        if keep_row is not None and keep_row in visible:
            target = keep_row
        else:
            cur = table.currentRow()
            if cur in visible:
                target = cur
            elif fallback_row is not None and visible:
                after = [r for r in visible if r >= fallback_row]
                target = after[0] if after else visible[-1]
            elif visible:
                target = visible[0]
            else:
                target = -1
        with QSignalBlocker(table):
            if target >= 0:
                table.setCurrentCell(target, 0)
            else:
                table.setCurrentCell(-1, -1)
        return target

    def _on_turns_search_changed(self, text: str) -> None:
        self._apply_search_filter(self.turns_table, text)
        self._on_turn_selected()

    def _on_drift_search_changed(self, text: str) -> None:
        self._apply_search_filter(self.drift_table, text)
        self._on_drift_selected()

    def _on_rules_search_changed(self, text: str) -> None:
        self._apply_search_filter(self.rules_table, text)
        self._sync_rules_buttons()

    def _speaker_label(self, span: Span) -> str:
        if span.role == "narrator":
            if span.character_id is not None:
                return f"[Người dẫn chuyện: {self._char_names.get(span.character_id, f'#{span.character_id}')}]"
            return "[Người dẫn chuyện]"
        if span.role in {"crowd", "extra_male", "extra_female"}:
            return {"crowd": "[Đám đông]", "extra_male": "[Vai phụ nam]", "extra_female": "[Vai phụ nữ]"}[span.role]
        if span.role == "character" and span.character_id is not None:
            return self._char_names.get(span.character_id, f"#{span.character_id}")
        if span.role == "review":
            return "[Cần xét vai]"
        return "[Chưa rõ]"

    def _target_label(self, kind: str, target_id: int | None) -> str:
        if kind == "character":
            return self._char_names.get(target_id, f"#{target_id}") if target_id is not None else "[Chưa rõ]"
        if kind == "group":
            return "Nhóm / nhiều người"
        if kind == "self":
            return "Tự nói với mình"
        return "Chưa rõ"

    def _rule_location_label(self, rule: AddressRule) -> str:
        if rule.scope == "default":
            return "Toàn truyện"
        if rule.scope == "scene":
            return f"Ch.{rule.chapter_id} ({rule.start_offset}–{rule.end_offset})"
        return f"Từ Ch.{rule.chapter_id} @{rule.start_offset}"

    def _format_rule_brief(self, rule: AddressRule | None) -> str:
        if rule is None:
            return "—"
        terms = f"{rule.self_term or '∅'} → {rule.address_term or '∅'}"
        scope_tag = {"default": "mặc định", "scene": "cảnh", "from_marker": "từ mốc"}.get(rule.scope, rule.scope)
        return f"{terms} [{scope_tag}]"

    def _format_rule_detail(self, rule: AddressRule) -> str:
        scope_label = {"default": "Mặc định toàn truyện", "scene": "Trong cảnh", "from_marker": "Từ mốc"}.get(
            rule.scope, rule.scope
        )
        loc = self._rule_location_label(rule)
        origin = "Thủ công" if rule.manual else "Đề xuất"
        approval = "Đã duyệt" if rule.approved else "Chờ duyệt"
        base = f"{rule.self_term or '∅'} → {rule.address_term or '∅'} · {scope_label} ({loc}) · {origin} · {approval}"
        return f"{base} · {rule.note}" if rule.note else base

    def _on_chapter_changed(self) -> None:
        self._refresh_turns()

    def _refresh_scenes(self, chapter: Chapter | None) -> None:
        self._scenes = chapter_scenes(chapter.text) if chapter is not None else []
        with QSignalBlocker(self.scene_combo):
            self.scene_combo.clear()
            for lo, hi, label in self._scenes:
                self.scene_combo.addItem(label, (lo, hi))
        if chapter is not None:
            max_len = max(1, len(chapter.text))
            self.rule_start_spin.setMaximum(max_len)
            self.rule_end_spin.setMaximum(max_len)
            if self._scenes:
                lo, hi, _ = self._scenes[0]
                self.rule_start_spin.setValue(lo)
                self.rule_end_spin.setValue(max(lo + 1, hi))

    def _refresh_turns(
        self,
        _checked: bool = False,
        *,
        keep_span_id: int | None = None,
        fallback_row: int | None = None,
    ) -> None:
        chapter = self._current_chapter()
        prev_row = self.turns_table.currentRow()
        if fallback_row is None and prev_row >= 0:
            fallback_row = prev_row
        span = self._current_span()
        if keep_span_id is None and span is not None:
            keep_span_id = span.id
        self._refresh_scenes(chapter)
        if chapter is None:
            self._all_spans = []
            self._visible_spans = []
        else:
            self._all_spans = self.project.spans(chapter.id, self.version)
            spans = (
                [s for s in self._all_spans if s.role != "narrator" and s.text.strip()]
                if self.dialogue_only_chk.isChecked()
                else [s for s in self._all_spans if s.text.strip()]
            )
            kind_filter = self.turns_filter_combo.currentData()
            if kind_filter == "unknown_listener":
                spans = [s for s in spans if s.role != "narrator" and s.addressee_kind == "unknown"]
            elif kind_filter == "inferred_listener":
                spans = [s for s in spans if s.role != "narrator" and not s.addressee_manual]
            elif kind_filter == "manual_listener":
                spans = [s for s in spans if s.role != "narrator" and s.addressee_manual]
            elif kind_filter == "stale":
                spans = [s for s in spans if s.stale]
            elif kind_filter == "untranslated":
                spans = [s for s in spans if not (s.translation or "").strip()]
            self._visible_spans = spans
        self._span_by_id = {sp.id: sp for sp in self._visible_spans}

        keep_row: int | None = None
        rules_by_pair: dict[tuple[int, str, int | None], list[AddressRule]] = defaultdict(list)
        for r in self._rules:
            if r.approved:
                rules_by_pair[(r.speaker_id, r.target_kind, r.target_id)].append(r)
        order = chapter_order(self.project) if chapter is not None else {}
        self.turns_table.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self.turns_table):
                self.turns_table.setRowCount(len(self._visible_spans))
                for row, span in enumerate(self._visible_spans):
                    if keep_span_id is not None and span.id == keep_span_id:
                        keep_row = row
                    rule = (
                        resolve_rule_from_index(
                            order,
                            rules_by_pair,
                            span.character_id,
                            span.addressee_kind,
                            span.addressee_id,
                            chapter.id,
                            span.start,
                            span.end,
                        )
                        if chapter is not None and span.role != "narrator"
                        else None
                    )
                    trans_preview = _excerpt(span.translation) if span.translation else "(chưa dịch)"
                    if span.stale:
                        trans_preview = f"[Cũ] {trans_preview}"
                    listener_state = "—" if span.role == "narrator" else ("Gán tay" if span.addressee_manual else "Suy luận")
                    cells = (
                        str(span.id),
                        f"{span.start}–{span.end}",
                        self._speaker_label(span),
                        "—" if span.role == "narrator" else self._target_label(span.addressee_kind, span.addressee_id),
                        listener_state,
                        self._format_rule_brief(rule),
                        _excerpt(span.text),
                        trans_preview,
                    )
                    for col, text in enumerate(cells):
                        item = QTableWidgetItem(text)
                        if col == 0:
                            item.setData(Qt.ItemDataRole.UserRole, span.id)
                        self.turns_table.setItem(row, col, item)
        finally:
            self.turns_table.setUpdatesEnabled(True)
        self._apply_search_filter(
            self.turns_table,
            self.turns_search_edit.text(),
            keep_row=keep_row,
            fallback_row=fallback_row,
        )
        self._on_turn_selected()

    def _format_neighbors(self, span: Span) -> str:
        idx = next((i for i, item in enumerate(self._all_spans) if item.id == span.id), -1)
        if idx < 0:
            return ""
        lo = max(0, idx - 2)
        hi = min(len(self._all_spans), idx + 3)
        blocks: list[str] = []
        for pos in range(lo, hi):
            item = self._all_spans[pos]
            rel = "ĐANG CHỌN" if item.id == span.id else ("Trước" if pos < idx else "Sau")
            speaker = self._speaker_label(item)
            if item.role == "narrator":
                who = speaker
            else:
                mode = "gán tay" if item.addressee_manual else "suy luận"
                who = f"{speaker} → {self._target_label(item.addressee_kind, item.addressee_id)} ({mode})"
            orig = item.text.strip() or "(trống)"
            trans = (item.translation or "").strip() or "(chưa dịch)"
            blocks.append(f"[{rel} · {who} · {item.start}–{item.end}]\nNguyên văn: {orig}\nBản dịch: {trans}")
        return "\n\n".join(blocks)

    def _on_turn_selected(self) -> None:
        self._sync_table_nav(self.turns_table, self.prev_turn_btn, self.next_turn_btn, self.turn_position_lbl)
        span = self._current_span()
        chapter = self._current_chapter()
        has_chars = bool(self._characters)
        if span is None or chapter is None:
            self.turn_pair_lbl.setText("Chưa chọn lượt nào.")
            self.listener_state_lbl.setText("")
            self.listener_state_lbl.setStyleSheet("")
            self.selected_turn_preview.setText("")
            self.listener_origin_lbl.setText("—")
            self.listener_origin_lbl.setStyleSheet("")
            self.translation_status_lbl.setText("")
            self.translation_status_lbl.setStyleSheet("")
            if chapter is None:
                self.neighbors_view.setPlainText("Chưa có chương nào trong dự án.")
            elif not self._all_spans:
                self.neighbors_view.setPlainText(
                    "Chương này chưa được phân tích đoạn. Hãy chạy phân tích chương trước, "
                    "hoặc tạo quy tắc thủ công nếu đã có danh sách nhân vật."
                )
            elif self.turns_search_edit.text().strip() or self.turns_filter_combo.currentData() != "all":
                self.neighbors_view.setPlainText(
                    "Không có lượt nào khớp bộ lọc tìm kiếm hoặc trạng thái hiện tại."
                )
            else:
                self.neighbors_view.setPlainText(
                    "Không có lượt thoại nào theo bộ lọc hiện tại. Bỏ chọn 'Chỉ hiện lời thoại' để xem toàn chương."
                )
            self.listener_kind_combo.setEnabled(False)
            self.listener_char_combo.setEnabled(False)
            self.save_listener_btn.setEnabled(False)
            self.translation_edit.setPlainText("")
            self.translation_edit.setEnabled(False)
            self.save_translation_btn.setEnabled(False)
            self.confirm_translation_btn.setEnabled(False)
            self.resolved_rule_lbl.setText(
                "Chưa có nhân vật nào." if not has_chars else "Chọn cặp nhân vật bên dưới để đặt quy tắc."
            )
            self._sync_rule_controls()
            return

        is_dialogue = span.role != "narrator"
        if is_dialogue:
            pair_text = (
                f"Đoạn #{span.id} · Vị trí {span.start}–{span.end} · "
                f"{self._speaker_label(span)} → {self._target_label(span.addressee_kind, span.addressee_id)}"
            )
            if span.addressee_manual:
                state_text = "Người nghe: Đã gán thủ công"
                state_style = f"color: {SUCCESS}; font-weight: 600;"
                origin_text = "Đã gán thủ công"
            else:
                state_text = "Người nghe: Suy luận tự động (chưa gán tay)"
                state_style = f"color: {WARNING}; font-weight: 600;"
                origin_text = "Suy luận tự động (chưa gán tay)"
        else:
            pair_text = f"Đoạn #{span.id} · Vị trí {span.start}–{span.end} · Người dẫn chuyện"
            state_text = "Người nghe: Không áp dụng cho đoạn người kể"
            state_style = f"color: {MUTED};"
            origin_text = "Không áp dụng (người kể)"

        self.turn_pair_lbl.setText(pair_text)
        self.listener_state_lbl.setText(state_text)
        self.listener_state_lbl.setStyleSheet(state_style)
        self.listener_origin_lbl.setText(origin_text)
        self.listener_origin_lbl.setStyleSheet(state_style)

        orig_line = span.text.strip() or "(trống)"
        trans_line = (span.translation or "").strip() or "(chưa dịch)"
        self.selected_turn_preview.setText(f"Nguyên văn: {orig_line}\nBản dịch hiện tại: {trans_line}")
        self.neighbors_view.setPlainText(self._format_neighbors(span))

        self.listener_kind_combo.setEnabled(is_dialogue)
        self.save_listener_btn.setEnabled(is_dialogue)
        with QSignalBlocker(self.listener_kind_combo):
            idx = self.listener_kind_combo.findData(span.addressee_kind if is_dialogue else "unknown")
            if idx >= 0:
                self.listener_kind_combo.setCurrentIndex(idx)
        with QSignalBlocker(self.listener_char_combo):
            if span.addressee_id is not None:
                cidx = self.listener_char_combo.findData(span.addressee_id)
                if cidx >= 0:
                    self.listener_char_combo.setCurrentIndex(cidx)
        self._sync_listener_controls()

        self.translation_edit.setEnabled(True)
        self.translation_edit.setPlainText(span.translation or "")
        self.save_translation_btn.setEnabled(True)
        self.confirm_translation_btn.setEnabled(bool(span.translation))
        if not span.translation:
            self.translation_status_lbl.setText("Trạng thái: Chưa có bản dịch.")
            self.translation_status_lbl.setStyleSheet(f"color: {MUTED};")
        elif span.stale:
            self.translation_status_lbl.setText("Trạng thái: Cần rà lại (bản dịch cũ sau khi đổi người nghe hoặc quy tắc).")
            self.translation_status_lbl.setStyleSheet(f"color: {WARNING};")
        else:
            self.translation_status_lbl.setText("Trạng thái: Bản dịch hiện tại đang khớp (chỉnh tay hoặc xác nhận giữ nguyên).")
            self.translation_status_lbl.setStyleSheet(f"color: {SUCCESS};")

        if not is_dialogue:
            self._editing_rule_id = None
            with QSignalBlocker(self.rule_scope_combo):
                didx = self.rule_scope_combo.findData("default")
                if didx >= 0:
                    self.rule_scope_combo.setCurrentIndex(didx)
            self._clear_rule_inputs()
            self.resolved_rule_lbl.setText("Đoạn người kể không dùng quy tắc xưng hô.")
        elif span.character_id is None:
            self._editing_rule_id = None
            with QSignalBlocker(self.rule_scope_combo):
                didx = self.rule_scope_combo.findData("default")
                if didx >= 0:
                    self.rule_scope_combo.setCurrentIndex(didx)
            self._clear_rule_inputs()
            self.resolved_rule_lbl.setText("Chưa xác định người nói nên chưa áp dụng quy tắc xưng hô.")
        else:
            active = resolve_address_rule(
                self.project,
                self.version,
                span.character_id,
                span.addressee_kind,
                span.addressee_id,
                chapter.id,
                span.start,
                span.end,
            )
            if active is None:
                has_pending = any(
                    (not r.approved)
                    and r.speaker_id == span.character_id
                    and r.target_kind == span.addressee_kind
                    and r.target_id == span.addressee_id
                    for r in self._rules
                )
                if has_pending:
                    self.resolved_rule_lbl.setText(
                        "Chưa có quy tắc đã duyệt cho cặp này (có quy tắc chờ duyệt ở tab Quy tắc)."
                    )
                else:
                    self.resolved_rule_lbl.setText("Chưa có quy tắc đã duyệt cho cặp nhân vật này.")
            else:
                self.resolved_rule_lbl.setText(self._format_rule_detail(active))
            self._prefill_rule_from_span(span, active)
        self._sync_rule_controls()

    def _prefill_rule_from_span(self, span: Span, active: AddressRule | None) -> None:
        self._editing_rule_id = None
        if span.character_id is not None:
            with QSignalBlocker(self.rule_speaker_combo):
                sidx = self.rule_speaker_combo.findData(span.character_id)
                if sidx >= 0:
                    self.rule_speaker_combo.setCurrentIndex(sidx)
        with QSignalBlocker(self.rule_target_kind_combo):
            kidx = self.rule_target_kind_combo.findData(span.addressee_kind)
            if kidx >= 0:
                self.rule_target_kind_combo.setCurrentIndex(kidx)
        if span.addressee_kind == "character" and span.addressee_id is not None:
            with QSignalBlocker(self.rule_target_char_combo):
                tidx = self.rule_target_char_combo.findData(span.addressee_id)
                if tidx >= 0:
                    self.rule_target_char_combo.setCurrentIndex(tidx)

        target_scope = active.scope if active is not None else "default"
        with QSignalBlocker(self.rule_scope_combo):
            scidx = self.rule_scope_combo.findData(target_scope)
            if scidx >= 0:
                self.rule_scope_combo.setCurrentIndex(scidx)

        scope = self.rule_scope_combo.currentData()
        if scope == "scene":
            scene_lo = active.start_offset if active is not None and active.scope == "scene" else None
            scene_hi = active.end_offset if active is not None and active.scope == "scene" else None
            matched_scene = False
            for idx, (lo, hi, _) in enumerate(self._scenes):
                if (scene_lo == lo and scene_hi == hi) or (scene_lo is None and lo <= span.start < hi):
                    with QSignalBlocker(self.scene_combo):
                        self.scene_combo.setCurrentIndex(idx)
                    self.rule_start_spin.setValue(lo)
                    self.rule_end_spin.setValue(max(lo + 1, hi))
                    matched_scene = True
                    break
            if not matched_scene and scene_lo is not None and scene_hi is not None:
                self.rule_start_spin.setValue(scene_lo)
                self.rule_end_spin.setValue(max(scene_lo + 1, scene_hi))
        elif scope == "from_marker":
            start = (
                active.start_offset
                if active is not None and active.scope == "from_marker" and active.start_offset is not None
                else span.start
            )
            self.rule_start_spin.setValue(start)

        if active is not None:
            self.self_term_edit.setText(active.self_term)
            self.address_term_edit.setText(active.address_term)
            self.rule_note_edit.setText(active.note)
            self.rule_approved_chk.setChecked(active.approved)
        else:
            self.self_term_edit.clear()
            self.address_term_edit.clear()
            self.rule_note_edit.clear()
            self.rule_approved_chk.setChecked(True)

    def _sync_listener_controls(self) -> None:
        span = self._current_span()
        is_dialogue = span is not None and span.role != "narrator"
        kind = self.listener_kind_combo.currentData()
        self.listener_char_combo.setEnabled(is_dialogue and kind == "character" and bool(self._characters))
        self.listener_form.setRowVisible(self.listener_char_combo, kind == "character")

    def _on_rule_scope_changed(self) -> None:
        span = self._current_span()
        scope = self.rule_scope_combo.currentData()
        if span is not None:
            if scope == "scene":
                for idx, (lo, hi, _) in enumerate(self._scenes):
                    if lo <= span.start < hi:
                        with QSignalBlocker(self.scene_combo):
                            self.scene_combo.setCurrentIndex(idx)
                        self.rule_start_spin.setValue(lo)
                        self.rule_end_spin.setValue(max(lo + 1, hi))
                        break
            elif scope == "from_marker":
                self.rule_start_spin.setValue(span.start)
        self._sync_rule_controls()

    def _sync_rule_controls(self) -> None:
        has_chars = bool(self._characters)
        has_chapter = self._current_chapter() is not None
        kind = self.rule_target_kind_combo.currentData()
        scope = self.rule_scope_combo.currentData()
        self.rule_speaker_combo.setEnabled(has_chars)
        self.rule_target_kind_combo.setEnabled(has_chars)
        self.rule_target_char_combo.setEnabled(has_chars and kind == "character")
        self.rule_scope_combo.setEnabled(has_chars)
        self.scene_combo.setEnabled(has_chars and has_chapter and scope == "scene" and bool(self._scenes))
        self.rule_start_spin.setEnabled(has_chars and has_chapter and scope in {"scene", "from_marker"})
        self.rule_end_spin.setEnabled(has_chars and has_chapter and scope == "scene")
        self.rule_form.setRowVisible(self.rule_target_char_combo, kind == "character")
        self.rule_form.setRowVisible(self.scene_combo, scope == "scene")
        self.rule_form.setRowVisible(self.rule_bounds_row, scope in {"scene", "from_marker"})
        self.save_rule_btn.setEnabled(has_chars and (scope == "default" or has_chapter))

    def _on_scene_selected(self) -> None:
        bounds: tuple[int, int] | None = self.scene_combo.currentData()
        if isinstance(bounds, tuple) and len(bounds) == 2:
            lo, hi = bounds
            self.rule_start_spin.setValue(lo)
            self.rule_end_spin.setValue(max(lo + 1, hi))

    def _clear_rule_inputs(self) -> None:
        self.self_term_edit.clear()
        self.address_term_edit.clear()
        self.rule_note_edit.clear()
        self.rule_approved_chk.setChecked(True)

    def _save_listener(self) -> None:
        span = self._current_span()
        if span is None:
            return
        kind = str(self.listener_kind_combo.currentData())
        target_id = self.listener_char_combo.currentData() if kind == "character" else None
        try:
            set_listener(self.project, span.id, kind, target_id)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_turns(keep_span_id=span.id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _save_rule(self) -> None:
        speaker_id = self.rule_speaker_combo.currentData()
        if not isinstance(speaker_id, int):
            _warn(self, "Cần chọn nhân vật nói trước khi lưu quy tắc.")
            return
        target_kind = str(self.rule_target_kind_combo.currentData())
        target_id = self.rule_target_char_combo.currentData() if target_kind == "character" else None
        scope = str(self.rule_scope_combo.currentData())
        chapter = self._current_chapter()
        chapter_id: int | None = None
        start_offset: int | None = None
        end_offset: int | None = None
        if scope != "default":
            if chapter is None:
                _warn(self, "Cần chọn chương cho quy tắc theo cảnh hoặc từ mốc.")
                return
            chapter_id = chapter.id
            start_offset = self.rule_start_spin.value()
            if scope == "scene":
                end_offset = self.rule_end_spin.value()
        editing_id = self._editing_rule_id
        self._editing_rule_id = None
        try:
            with self.project.script_transaction():
                saved = upsert_address_rule(
                    self.project,
                    self.version,
                    speaker_id,
                    target_kind,
                    target_id,
                    scope,
                    chapter_id=chapter_id,
                    start_offset=start_offset,
                    end_offset=end_offset,
                    self_term=self.self_term_edit.text(),
                    address_term=self.address_term_edit.text(),
                    note=self.rule_note_edit.text(),
                    manual=True,
                    approved=self.rule_approved_chk.isChecked(),
                    overwrite_manual=True,
                    overwrite_existing=True,
                )
                if editing_id is not None and saved.id != editing_id:
                    delete_address_rule(self.project, editing_id)
        except ValueError as exc:
            self._editing_rule_id = editing_id
            _warn(self, str(exc))
            return
        span = self._current_span()
        keep_id = span.id if span is not None else None
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_rules(keep_rule_id=saved.id)
        self._refresh_turns(keep_span_id=keep_id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _save_translation(self) -> None:
        span = self._current_span()
        if span is None:
            return
        try:
            self.project.set_translation(span.id, self.version, self.translation_edit.toPlainText())
        except ValueError as exc:
            _warn(self, str(exc))
            return
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_turns(keep_span_id=span.id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _confirm_selected_translation(self) -> None:
        span = self._current_span()
        if span is None or not span.translation:
            return
        self.project.confirm_translation(span.id, self.version)
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_turns(keep_span_id=span.id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _refresh_rules(
        self,
        *,
        keep_rule_id: int | None = None,
        fallback_row: int | None = None,
    ) -> None:
        prev_row = self.rules_table.currentRow()
        if fallback_row is None and prev_row >= 0:
            fallback_row = prev_row
        rule = self._selected_rule()
        if keep_rule_id is None and rule is not None:
            keep_rule_id = rule.id

        self._rules = list_address_rules(self.project, self.version)
        mode = self.rules_filter_combo.currentData()
        if mode == "approved":
            visible = [r for r in self._rules if r.approved]
        elif mode == "pending":
            visible = [r for r in self._rules if not r.approved]
        elif mode in {"default", "scene", "from_marker"}:
            visible = [r for r in self._rules if r.scope == mode]
        elif mode == "manual":
            visible = [r for r in self._rules if r.manual]
        elif mode == "suggested":
            visible = [r for r in self._rules if not r.manual]
        else:
            visible = list(self._rules)
        self._visible_rules = visible
        self._rules_by_id = {rule.id: rule for rule in visible}

        keep_row: int | None = None
        with QSignalBlocker(self.rules_table):
            self.rules_table.setRowCount(len(visible))
            for row, rule in enumerate(visible):
                if keep_rule_id is not None and rule.id == keep_rule_id:
                    keep_row = row
                speaker = self._char_names.get(rule.speaker_id, f"#{rule.speaker_id}")
                target = self._target_label(rule.target_kind, rule.target_id)
                scope_label = {"default": "Mặc định", "scene": "Trong cảnh", "from_marker": "Từ mốc"}.get(
                    rule.scope, rule.scope
                )
                loc = self._rule_location_label(rule)
                cells = (
                    speaker,
                    target,
                    scope_label,
                    loc,
                    rule.self_term or "—",
                    rule.address_term or "—",
                    rule.note or "",
                    "Thủ công" if rule.manual else "Đề xuất",
                    "Đã duyệt" if rule.approved else "Chờ duyệt",
                )
                for col, text in enumerate(cells):
                    item = QTableWidgetItem(text)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, rule.id)
                    self.rules_table.setItem(row, col, item)
        self._apply_search_filter(
            self.rules_table,
            self.rules_search_edit.text(),
            keep_row=keep_row,
            fallback_row=fallback_row,
        )
        self.tabs.setTabText(2, f"Quy tắc ({len(self._rules)})")
        self._sync_rules_buttons()

    def _selected_rule(self) -> AddressRule | None:
        row = self.rules_table.currentRow()
        if row < 0 or row >= self.rules_table.rowCount() or self.rules_table.isRowHidden(row):
            return None
        item = self.rules_table.item(row, 0)
        if item is not None:
            rule_id = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(rule_id, int) and rule_id in self._rules_by_id:
                return self._rules_by_id[rule_id]
        if 0 <= row < len(self._visible_rules):
            return self._visible_rules[row]
        return None

    def _sync_rules_buttons(self) -> None:
        self._sync_table_nav(self.rules_table, self.prev_rule_btn, self.next_rule_btn, self.rule_position_lbl)
        rule = self._selected_rule()
        has_sel = rule is not None
        self.toggle_approve_btn.setEnabled(has_sel)
        self.load_rule_btn.setEnabled(has_sel)
        self.delete_rule_btn.setEnabled(has_sel)
        if rule is None:
            self.rule_detail_lbl.setText(
                "Không có quy tắc khớp. Xóa từ tìm kiếm hoặc chọn Tất cả quy tắc để xem lại."
                if self._rules
                else "Chưa có quy tắc. Chọn Tạo quy tắc để đặt cặp xưng hô, hoặc nhập tệp JSON trong menu Quy tắc."
            )
        else:
            speaker = self._char_names.get(rule.speaker_id, f"#{rule.speaker_id}")
            target = self._target_label(rule.target_kind, rule.target_id)
            self.rule_detail_lbl.setText(f"{speaker} → {target} · {self._format_rule_detail(rule)}")

    def _toggle_rule_approved(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        prev_row = self.rules_table.currentRow()
        set_rule_approved(self.project, rule.id, not rule.approved)
        span = self._current_span()
        keep_id = span.id if span is not None else None
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_rules(keep_rule_id=rule.id, fallback_row=prev_row)
        self._refresh_turns(keep_span_id=keep_id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _delete_selected_rule(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        prev_row = self.rules_table.currentRow()
        delete_address_rule(self.project, rule.id)
        span = self._current_span()
        keep_id = span.id if span is not None else None
        drift = self._current_drift()
        keep_drift = drift.span_id if drift is not None else None
        drift_row = self.drift_table.currentRow()
        self._refresh_rules(fallback_row=prev_row)
        self._refresh_turns(keep_span_id=keep_id)
        self._refresh_drift(keep_span_id=keep_drift, fallback_row=drift_row)
        self._update_summary()

    def _load_selected_rule(self) -> None:
        rule = self._selected_rule()
        if rule is None:
            return
        self.tabs.setCurrentIndex(0)
        self.rule_editor_btn.setChecked(True)
        if rule.chapter_id is not None:
            idx = self.chapter_combo.findData(rule.chapter_id)
            if idx >= 0:
                self.chapter_combo.setCurrentIndex(idx)
        self._editing_rule_id = rule.id
        with QSignalBlocker(self.rule_speaker_combo):
            sidx = self.rule_speaker_combo.findData(rule.speaker_id)
            if sidx >= 0:
                self.rule_speaker_combo.setCurrentIndex(sidx)
        with QSignalBlocker(self.rule_target_kind_combo):
            kidx = self.rule_target_kind_combo.findData(rule.target_kind)
            if kidx >= 0:
                self.rule_target_kind_combo.setCurrentIndex(kidx)
        if rule.target_id is not None:
            with QSignalBlocker(self.rule_target_char_combo):
                tidx = self.rule_target_char_combo.findData(rule.target_id)
                if tidx >= 0:
                    self.rule_target_char_combo.setCurrentIndex(tidx)
        with QSignalBlocker(self.rule_scope_combo):
            scidx = self.rule_scope_combo.findData(rule.scope)
            if scidx >= 0:
                self.rule_scope_combo.setCurrentIndex(scidx)
        if rule.scope == "scene" and rule.start_offset is not None and rule.end_offset is not None:
            for idx, (lo, hi, _) in enumerate(self._scenes):
                if lo == rule.start_offset and hi == rule.end_offset:
                    with QSignalBlocker(self.scene_combo):
                        self.scene_combo.setCurrentIndex(idx)
                    break
        if rule.start_offset is not None:
            self.rule_start_spin.setValue(rule.start_offset)
        if rule.end_offset is not None:
            self.rule_end_spin.setValue(rule.end_offset)
        self.self_term_edit.setText(rule.self_term)
        self.address_term_edit.setText(rule.address_term)
        self.rule_note_edit.setText(rule.note)
        self.rule_approved_chk.setChecked(rule.approved)
        self._sync_rule_controls()
        self.inspector_scroll.ensureWidgetVisible(self.rule_speaker_combo)

    def _refresh_drift(
        self,
        *,
        keep_span_id: int | None = None,
        fallback_row: int | None = None,
    ) -> None:
        prev_row = self.drift_table.currentRow()
        if fallback_row is None and prev_row >= 0:
            fallback_row = prev_row
        drift = self._current_drift()
        if keep_span_id is None and drift is not None:
            keep_span_id = drift.span_id

        chap_filter = self.drift_chapter_combo.currentData()
        self._drift_items = review_address_drift(
            self.project,
            self.version,
            chap_filter if isinstance(chap_filter, int) else None,
        )
        reason_filter = self.drift_reason_combo.currentData()
        if isinstance(reason_filter, str) and reason_filter != "all":
            visible = [item for item in self._drift_items if item.reason == reason_filter]
        else:
            visible = list(self._drift_items)
        self._visible_drift_items = visible
        self._drift_by_span_id = {item.span_id: item for item in visible}

        span_lookup: dict[tuple[int, int], Span] = {}
        chap_ids = {item.chapter_id for item in visible}
        self._drift_spans_by_chapter = {cid: self.project.spans(cid, self.version) for cid in chap_ids}
        for cid, chapter_spans in self._drift_spans_by_chapter.items():
            for sp in chapter_spans:
                span_lookup[(cid, sp.id)] = sp

        keep_row: int | None = None
        self.drift_table.setUpdatesEnabled(False)
        try:
            with QSignalBlocker(self.drift_table):
                self.drift_table.setRowCount(len(visible))
                for row, item in enumerate(visible):
                    if keep_span_id is not None and item.span_id == keep_span_id:
                        keep_row = row
                    span = span_lookup.get((item.chapter_id, item.span_id))
                    pair = "—"
                    trans = ""
                    pos = f"#{item.span_id}"
                    if span is not None:
                        pair = f"{self._speaker_label(span)} → {self._target_label(span.addressee_kind, span.addressee_id)}"
                        trans = _excerpt(span.translation or "")
                        pos = f"{span.start}–{span.end}"
                    chap = self._chapter_map.get(item.chapter_id)
                    chap_label = f"{item.chapter_id}. {chap.title}" if chap is not None else str(item.chapter_id)
                    expected = f"{item.expected_self or '∅'} / {item.expected_address or '∅'}"
                    conflicts = ", ".join(item.conflicting_terms) or "—"
                    manual_tag = "[Sửa tay] " if item.manual_translation else ""
                    cells = (
                        chap_label,
                        pos,
                        pair,
                        _DRIFT_REASONS.get(item.reason, item.reason),
                        expected,
                        conflicts,
                        manual_tag + trans,
                    )
                    for col, text in enumerate(cells):
                        cell = QTableWidgetItem(text)
                        if col == 0:
                            cell.setData(Qt.ItemDataRole.UserRole, item.span_id)
                        self.drift_table.setItem(row, col, cell)
        finally:
            self.drift_table.setUpdatesEnabled(True)
        self._apply_search_filter(
            self.drift_table,
            self.drift_search_edit.text(),
            keep_row=keep_row,
            fallback_row=fallback_row,
        )
        self.tabs.setTabText(1, f"Rà soát lệch xưng hô ({len(self._drift_items)})")
        self._on_drift_selected()
        self._update_summary()

    def _current_drift(self) -> DriftItem | None:
        row = self.drift_table.currentRow()
        if row < 0 or row >= self.drift_table.rowCount() or self.drift_table.isRowHidden(row):
            return None
        item = self.drift_table.item(row, 0)
        if item is not None:
            span_id = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(span_id, int) and span_id in self._drift_by_span_id:
                return self._drift_by_span_id[span_id]
        if 0 <= row < len(self._visible_drift_items):
            return self._visible_drift_items[row]
        return None

    def _on_drift_selected(self) -> None:
        self._sync_table_nav(self.drift_table, self.prev_drift_btn, self.next_drift_btn, self.drift_position_lbl)
        item = self._current_drift()
        has_sel = item is not None
        self.drift_jump_btn.setEnabled(has_sel)
        self.drift_confirm_btn.setEnabled(has_sel)
        self.drift_rule_btn.setEnabled(has_sel)
        self.drift_continue_btn.setVisible(not has_sel)
        for button in (self.drift_jump_btn, self.drift_confirm_btn, self.drift_rule_btn):
            button.setVisible(has_sel)
        if item is None:
            self.drift_context_view.setPlainText(
                "Không có lượt khớp. Xóa từ tìm kiếm, chọn Tất cả lý do hoặc Tất cả chương để xem lại."
                if self._drift_items or self.drift_chapter_combo.currentData() is not None
                or self.drift_reason_combo.currentData() != "all" or self.drift_search_edit.text().strip()
                else "Không có lượt cần rà soát lệch xưng hô. Tiếp tục trong Hội thoại để kiểm tra người nghe hoặc tạo quy tắc."
            )
            return
        spans = (
            self._drift_spans_by_chapter[item.chapter_id]
            if item.chapter_id in self._drift_spans_by_chapter
            else self.project.spans(item.chapter_id, self.version)
        )
        idx = next((i for i, sp in enumerate(spans) if sp.id == item.span_id), -1)
        if idx < 0:
            self.drift_context_view.setPlainText("")
            return
        lines: list[str] = [
            f"Lý do: {_DRIFT_REASONS.get(item.reason, item.reason)} · "
            f"Kỳ vọng: {item.expected_self or '∅'} / {item.expected_address or '∅'}"
            + (f" · Từ xung đột: {', '.join(item.conflicting_terms)}" if item.conflicting_terms else "")
            + (" · Bản sửa tay (giữ nguyên trừ khi bạn sửa)" if item.manual_translation else "")
        ]
        for pos in range(max(0, idx - 1), min(len(spans), idx + 2)):
            sp = spans[pos]
            tag = "LƯỢT NÀY" if pos == idx else ("Trước" if pos < idx else "Sau")
            who = self._speaker_label(sp)
            if sp.role != "narrator":
                mode = "gán tay" if sp.addressee_manual else "suy luận"
                who = f"{who} → {self._target_label(sp.addressee_kind, sp.addressee_id)} ({mode})"
            lines.append(f"[{tag} · {who}] {sp.text.strip()} => {(sp.translation or '').strip()}")
        self.drift_context_view.setPlainText("\n".join(lines))

    def _select_span(self, chapter_id: int, span_id: int) -> None:
        self.tabs.setCurrentIndex(0)
        cidx = self.chapter_combo.findData(chapter_id)
        if cidx >= 0 and self.chapter_combo.currentIndex() != cidx:
            self.chapter_combo.setCurrentIndex(cidx)
        row = next((i for i, sp in enumerate(self._visible_spans) if sp.id == span_id), -1)
        if row < 0 and self.turns_filter_combo.currentData() != "all":
            self.turns_filter_combo.setCurrentIndex(0)
            row = next((i for i, sp in enumerate(self._visible_spans) if sp.id == span_id), -1)
        if row < 0 and self.dialogue_only_chk.isChecked():
            self.dialogue_only_chk.setChecked(False)
            row = next((i for i, sp in enumerate(self._visible_spans) if sp.id == span_id), -1)
        if row >= 0:
            if self.turns_table.isRowHidden(row) and self.turns_search_edit.text():
                self.turns_search_edit.clear()
            self.turns_table.setCurrentCell(row, 0)
            item = self.turns_table.item(row, 0)
            if item is not None:
                self.turns_table.scrollToItem(item)

    def _jump_to_drift(self) -> None:
        item = self._current_drift()
        if item is not None:
            self._select_span(item.chapter_id, item.span_id)

    def _confirm_drift_translation(self) -> None:
        item = self._current_drift()
        if item is None:
            return
        prev_row = self.drift_table.currentRow()
        span = self._current_span()
        keep_turn = span.id if span is not None else None
        self.project.confirm_translation(item.span_id, self.version)
        self._refresh_turns(keep_span_id=keep_turn)
        self._refresh_drift(keep_span_id=item.span_id, fallback_row=prev_row)

    def _rule_from_drift(self) -> None:
        item = self._current_drift()
        if item is None:
            return
        self._select_span(item.chapter_id, item.span_id)
        self._editing_rule_id = None
        self.rule_editor_btn.setChecked(True)
        idx = self.rule_scope_combo.findData("from_marker")
        if idx >= 0:
            self.rule_scope_combo.setCurrentIndex(idx)
        span = self._current_span()
        if span is not None:
            self.rule_start_spin.setValue(span.start)
        self.self_term_edit.setFocus()

    def _update_summary(self) -> None:
        approved_defaults = sum(1 for r in self._rules if r.scope == "default" and r.approved)
        pending_rules = sum(1 for r in self._rules if not r.approved)
        self.summary_lbl.setText(
            f"Nhân vật: {len(self._characters)} · Quy tắc: {len(self._rules)} "
            f"(mặc định đã duyệt: {approved_defaults}, chờ duyệt: {pending_rules}) · "
            f"Cần rà soát lệch xưng hô: {len(self._drift_items)}"
        )

    def _export_defaults(self) -> None:
        rules = export_default_rules(self.project, self.version)
        if not rules:
            _warn(self, "Chưa có quy tắc mặc định nào được duyệt để xuất.")
            return
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất quy tắc xưng hô mặc định đã duyệt",
            str(self.project.root / f"address-defaults.{self.version}.json"),
            "JSON (*.json)",
        )
        if not selected:
            return
        try:
            count = export_approved_defaults_file(self.project, self.version, Path(selected))
        except OSError as exc:
            _warn(self, str(exc))
            return
        _info(self, f"Đã xuất {count} quy tắc mặc định đã duyệt sang:\n{selected}")

    def _import_defaults(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Nhập quy tắc xưng hô mặc định",
            str(self.project.root),
            "JSON (*.json)",
        )
        if not selected:
            return
        try:
            result = import_approved_defaults_file(
                self.project,
                self.version,
                Path(selected),
                overwrite_manual=self.overwrite_import_action.isChecked(),
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            _warn(self, str(exc))
            return
        chapter = self._current_chapter()
        keep_chap = chapter.id if chapter is not None else None
        span = self._current_span()
        keep_span = span.id if span is not None else None
        self._reload_all(keep_chapter_id=keep_chap, keep_span_id=keep_span)
        lines = [f"Đã nhập {result.imported} quy tắc mặc định theo đúng tên nhân vật chuẩn."]
        if result.skipped:
            lines.append(f"Bỏ qua {len(result.skipped)} mục:")
            for speaker, target, reason in result.skipped[:10]:
                label = _SKIP_REASONS.get(reason, reason)
                lines.append(f"- {speaker or '?'} → {target or '?'}: {label}")
            if len(result.skipped) > 10:
                lines.append(f"… và {len(result.skipped) - 10} mục khác.")
        _info(self, "\n".join(lines))


def open_address_editor(project: Project, version: str, parent: QWidget | None = None) -> bool:
    """Open the modal address & listener editor; return True when accepted, False when cancelled."""
    dialog = AddressEditorDialog(project, version, parent)
    return dialog.exec() == int(QDialog.DialogCode.Accepted)
