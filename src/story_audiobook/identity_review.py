"""Review proposed character merges on demand."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import PlainTextEdit, PushButton

from .store import Project
from .ui_common import _warn
from .workflow import requeue_stale_translations


def _character_context_lines(project: Project, character_id: int, limit: int = 8) -> tuple[int, list[str]]:
    where = (
        "FROM spans s JOIN active_chapters c ON c.id=s.chapter "
        "WHERE c.included AND trim(c.text, char(9,10,13,32))<>'' "
        "AND s.character=? AND trim(substr(c.text, s.start+1, s.end-s.start), char(9,10,13,32))<>''"
    )
    total, = project.db.execute(f"SELECT COUNT(*) {where}", (character_id,)).fetchone()
    lines: list[str] = []
    if limit > 0 and total > 0:
        for title, text, start, end in project.db.execute(
            f"SELECT c.title, c.text, s.start, s.end {where} ORDER BY c.volume_id, c.id, s.start LIMIT ?",
            (character_id, limit),
        ):
            lo = text.rfind("\n", 0, start) + 1
            hi = text.find("\n", end)
            if hi < 0:
                hi = len(text)
            excerpt = " ".join(text[lo:hi].split())
            if len(excerpt) > 220:
                clip_lo = max(lo, start - 80)
                clip_hi = min(hi, end + 80)
                excerpt = ("…" if clip_lo > lo else "") + " ".join(text[clip_lo:clip_hi].split()) + (
                    "…" if clip_hi < hi else ""
                )
            lines.append(f"[{title}] {excerpt}")
    return total, lines


class IdentityReviewDialog(QDialog):
    """Review proposed character merges on demand."""

    def __init__(
        self,
        project: Project,
        *,
        on_open_address: Callable[[], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.project = project
        self._on_open_address = on_open_address
        self._current_pair: tuple[int, int] | None = None
        self.setWindowTitle("Xem gợi ý gộp nhân vật")
        self.resize(860, 520)

        layout = QVBoxLayout(self)
        self.pair_status_lbl = QLabel()
        self.pair_status_lbl.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.pair_status_lbl)

        split = QHBoxLayout()
        left_box = QVBoxLayout()
        self.source_title = QLabel()
        self.source_title.setTextFormat(Qt.TextFormat.PlainText)
        self.source_title.setWordWrap(True)
        self.source_context = PlainTextEdit()
        self.source_context.setReadOnly(True)
        left_box.addWidget(self.source_title)
        left_box.addWidget(self.source_context, 1)

        right_box = QVBoxLayout()
        self.target_title = QLabel()
        self.target_title.setTextFormat(Qt.TextFormat.PlainText)
        self.target_title.setWordWrap(True)
        self.target_context = PlainTextEdit()
        self.target_context.setReadOnly(True)
        right_box.addWidget(self.target_title)
        right_box.addWidget(self.target_context, 1)

        split.addLayout(left_box, 1)
        split.addLayout(right_box, 1)
        layout.addLayout(split, 1)

        buttons = QHBoxLayout()
        self.merge_btn = PushButton("Gộp thành một nhân vật")
        self.separate_btn = PushButton("Giữ riêng")
        self.address_btn = PushButton("Xưng hô theo người nghe…")
        self.cancel_btn = PushButton("Đóng")
        self.merge_btn.clicked.connect(self._merge_current)
        self.separate_btn.clicked.connect(self._keep_separate)
        self.address_btn.clicked.connect(self._open_address)
        self.cancel_btn.clicked.connect(self.reject)
        self.address_btn.setVisible(on_open_address is not None)
        buttons.addWidget(self.merge_btn)
        buttons.addWidget(self.separate_btn)
        buttons.addStretch(1)
        buttons.addWidget(self.address_btn)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)
        self._show_current_pair()

    def _show_current_pair(self) -> None:
        pairs = self.project.pending_identity_pairs()
        if not pairs:
            self._current_pair = None
            self.accept()
            return
        source, target = pairs[0]
        self._current_pair = (source, target)
        chars = {cid: (name, aliases) for cid, name, aliases in self.project.characters()}
        src_name, src_aliases = chars.get(source, (f"#{source}", ""))
        dst_name, dst_aliases = chars.get(target, (f"#{target}", ""))
        src_count, src_lines = _character_context_lines(self.project, source)
        dst_count, dst_lines = _character_context_lines(self.project, target)
        self.pair_status_lbl.setText(f"Còn {len(pairs)} cặp được đề xuất.")
        self.source_title.setText(
            f"ID {source}: {src_name}"
            + (f" (bí danh: {src_aliases})" if src_aliases else "")
            + f" · {src_count} đoạn"
        )
        self.target_title.setText(
            f"ID {target}: {dst_name}"
            + (f" (bí danh: {dst_aliases})" if dst_aliases else "")
            + f" · {dst_count} đoạn"
        )
        self.source_context.setPlainText("\n\n".join(src_lines) if src_lines else "(Không có đoạn thoại mẫu)")
        self.target_context.setPlainText("\n\n".join(dst_lines) if dst_lines else "(Không có đoạn thoại mẫu)")

    def _merge_current(self) -> None:
        if self._current_pair is None:
            return
        source, target = self._current_pair
        try:
            self.project.merge_characters(source, target)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        requeue_stale_translations(self.project)
        self._show_current_pair()

    def _keep_separate(self) -> None:
        if self._current_pair is None:
            return
        source, target = self._current_pair
        try:
            self.project.reject_merge_suggestion(source, target)
        except ValueError as exc:
            _warn(self, str(exc))
            return
        self._show_current_pair()

    def _open_address(self) -> None:
        if self._on_open_address is not None:
            self._on_open_address()
            self._show_current_pair()
