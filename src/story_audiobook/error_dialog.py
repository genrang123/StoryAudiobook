"""Readable failures with the original diagnostic text available on demand."""
from __future__ import annotations

import json
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from .design import apply_design
from .json_types import is_dict


def _explanation(text: str) -> tuple[str, str, bool]:
    reason = text.strip().splitlines()[0] if text.strip() else ""
    uncertain = False
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        try:
            payload = json.loads(text.rstrip().rsplit('\n', 1)[-1])
        except (ValueError, RecursionError):
            payload = None
    if is_dict(payload):
        uncertain = payload.get("uncertain") is True
        error = payload.get("error")
        if is_dict(error):
            error = error.get("message")
        reason = next((value for key in ("reason", "message")
                       if isinstance(value := payload.get(key), str)),
                      error if isinstance(error, str) else "")
    if uncertain or reason in {
        "Chat request timed out after sending", "Connection interrupted while awaiting chat response",
        "Chat stream ended before completion", "Chat stream did not finish normally",
    }:
        return (
            "Chưa xác định được kết quả yêu cầu AI.",
            "Máy chủ có thể đã xử lý và tính phí. Kiểm tra trạng thái và nhật ký trước khi quyết định gửi lại. "
            "Hộp thoại này không gửi lại yêu cầu.", False,
        )
    status = re.fullmatch(r"Chat server returned HTTP ([1-9][0-9]{2})", reason)
    if status:
        code = int(status.group(1))
        if code in (401, 403):
            return ("Máy chủ từ chối quyền truy cập.",
                    "Kiểm tra khóa API và quyền sử dụng mô hình trong Cài đặt.", True)
        if code == 429:
            return ("Máy chủ đang giới hạn yêu cầu.",
                    "Kiểm tra hạn mức hoặc số dư với nhà cung cấp. Giảm số chương đồng thời trong Cài đặt trước lần chạy tiếp theo.", True)
        return (f"Máy chủ trả lỗi HTTP {code}.",
                "Kiểm tra trạng thái máy chủ và xem chi tiết kỹ thuật trước khi chạy tiếp.", False)
    if reason == "Failed to connect to chat server":
        return ("Không kết nối được với máy chủ AI.",
                "Kiểm tra kết nối mạng và địa chỉ máy chủ trong Cài đặt, rồi dùng Thử kết nối.", True)
    if reason.startswith(("python interpreter does not exist:", "model directory does not exist:",
                          "hf_cache directory does not exist:")) or reason == "hf_cache is required for VieNeu":
        return ("Chưa tìm thấy đầy đủ bộ đọc trên máy.",
                "Chuẩn bị Python và mô hình của bộ đọc, rồi chọn đường dẫn trong Giọng đọc offline → Nâng cao. "
                "Ứng dụng không tự cài đặt bộ đọc.", True)
    if reason in {"Chat response content was not valid JSON", "Chat response JSON did not match schema",
                  "Chat server refused structured response", "Probe response did not confirm structured output",
                  "Chat server response was not valid UTF-8 JSON", "Chat response reached output token limit"}:
        return ("Phản hồi AI chưa đạt yêu cầu để tiếp tục.",
                "Xem chi tiết và kiểm tra mô hình hoặc định dạng phản hồi trong Cài đặt. "
                "Yêu cầu đã gửi có thể tính phí; chỉ gửi lại khi bạn quyết định.", True)
    return ("Không thể hoàn tất thao tác.",
            "Chưa xác định được nguyên nhân từ thông báo này. Mở Chi tiết kỹ thuật để xem lỗi đầy đủ và nhật ký nếu có. "
            "Nếu thao tác đã gửi tới máy chủ, hãy kiểm tra trạng thái trước khi gửi lại.", False)


class ErrorDialog(QDialog):
    requested_settings = Signal()

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_design()
        self.setWindowTitle("Không thể hoàn tất")
        self.setMinimumWidth(480)
        self.resize(660, 280)
        summary, guidance, settings = _explanation(text)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(16)
        self.summary = QLabel(summary)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        font = self.summary.font()
        font.setPointSize(14)
        font.setBold(True)
        self.summary.setFont(font)
        layout.addWidget(self.summary)
        self.guidance = QLabel(guidance)
        self.guidance.setTextFormat(Qt.TextFormat.PlainText)
        self.guidance.setWordWrap(True)
        self.guidance.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.guidance)
        self.details_toggle = QToolButton()
        self.details_toggle.setText("Chi tiết kỹ thuật")
        self.details_toggle.setCheckable(True)
        self.details_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.details_toggle.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.details_toggle)
        self.details = QPlainTextEdit()
        self.details.setAccessibleName("Chi tiết lỗi đầy đủ")
        self.details.setReadOnly(True)
        self.details.setPlainText(text)
        self.details.setMinimumHeight(220)
        self.details.hide()
        self.details_toggle.toggled.connect(self.details.setVisible)
        self.details_toggle.toggled.connect(self._toggle_details)
        layout.addWidget(self.details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        close_button.setText("Đóng")
        close_button.setDefault(True)
        buttons.rejected.connect(self.reject)
        self.settings_button = buttons.addButton("Mở cài đặt", QDialogButtonBox.ButtonRole.ActionRole)
        self.settings_button.setVisible(settings)
        self.settings_button.clicked.connect(self._open_settings)
        layout.addWidget(buttons)

    def _toggle_details(self, expanded: bool) -> None:
        self.details_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _open_settings(self) -> None:
        self.accept()
        self.requested_settings.emit()
