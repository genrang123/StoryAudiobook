"""Mapped HTTP route patterns and dispatchers for Studio sentence editing, sentence preview, and voices."""

from __future__ import annotations

from http import HTTPStatus
import re
from typing import TYPE_CHECKING, Any, TypeGuard
from urllib.parse import unquote

from ..json_types import is_list
from .i18n import t
from .service import WebServiceError
from .studio_editing import normalize_edition_language

if TYPE_CHECKING:
    from .studio import WebStudioController

__all__ = [
    "dispatch_studio_sentence_and_voice_post",
    "dispatch_studio_sentence_patch",
    "dispatch_studio_voice_get",
    "is_studio_sentence_or_voice_post_path",
    "is_studio_sentence_patch_path",
    "parse_optional_query_language",
]

_PROJECT_VOICES_GET_RE = re.compile(r"^/api/projects/([^/]+)/voices$")
_VOICES_SINGLE_POST_RE = re.compile(r"^/api/projects/([^/]+)/voices/single$")
_VOICE_ACTION_POST_RE = re.compile(
    r"^/api/projects/([^/]+)/voices/(assign|policy|catalog/refresh|preview)$"
)
_SENTENCE_PATCH_RE = re.compile(
    r"^/api/projects/([^/]+)/chapters/([^/]+)/sentences/([^/]+)$"
)
_SENTENCE_PREVIEW_POST_RE = re.compile(
    r"^/api/projects/([^/]+)/chapters/([^/]+)/sentences/([^/]+)/preview$"
)


def is_studio_sentence_or_voice_post_path(path: str) -> bool:
    return (
        _VOICES_SINGLE_POST_RE.fullmatch(path) is not None
        or _VOICE_ACTION_POST_RE.fullmatch(path) is not None
        or _SENTENCE_PREVIEW_POST_RE.fullmatch(path) is not None
    )


def is_studio_sentence_patch_path(path: str) -> bool:
    return _SENTENCE_PATCH_RE.fullmatch(path) is not None


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_path_pos_int(raw: str, *, code: str, message: str) -> int:
    if not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
        raise WebServiceError(message, status=400, code=code)
    return int(raw)


def _require_expected_run(body: dict[str, Any]) -> int:
    raw: object = body.get("expected_run_number")
    if not _is_strict_int(raw) or raw <= 0:
        raise WebServiceError(
            t("Thiếu mã phiên bản hiện hành (expected_run_number). Hãy tải lại dự án trước khi thao tác."),
            status=400,
            code="missing_expected_run",
        )
    return raw


def _parse_optional_revision(body: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        if key in body and body.get(key) is not None:
            raw = body.get(key)
            if not isinstance(raw, str) or not raw.strip():
                raise WebServiceError(
                    t("Mã phiên bản dữ liệu ({key}) không hợp lệ.", key=key),
                    status=400,
                    code="invalid_revision",
                )
            return raw.strip()
    return None


def _require_revision(body: dict[str, Any], *keys: str) -> str:
    rev = _parse_optional_revision(body, *keys)
    if rev is None:
        raise WebServiceError(
            t("Thiếu mã phiên bản nội dung (expected_revision). Hãy tải lại câu trước khi lưu."),
            status=400,
            code="missing_revision",
        )
    return rev


def _parse_volume_param(raw: object) -> tuple[int | None, bool]:
    if raw is None:
        return None, False
    if _is_strict_int(raw):
        if raw <= 0:
            raise WebServiceError(t("Mã tập phải là số nguyên dương."), status=400, code="invalid_volume")
        return raw, False
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if not cleaned or cleaned == "all":
            return None, False
        if cleaned.isascii() and cleaned.isdigit() and int(cleaned) > 0:
            return int(cleaned), False
    raise WebServiceError(t("Mã tập không hợp lệ."), status=400, code="invalid_volume")


def parse_optional_query_language(
    query: dict[str, list[str]],
    *,
    allow_original: bool = True,
) -> str | None:
    """Parse optional `?language=` (or `?edition=`) query parameter."""
    raw_list = query.get("language")
    if raw_list is None:
        raw_list = query.get("edition")
    if raw_list is None:
        return None
    raw = raw_list[0].strip() if raw_list else ""
    if not raw:
        return None
    return normalize_edition_language(raw, allow_original=allow_original)


def _parse_optional_body_language(
    body: dict[str, Any],
    *,
    allow_original: bool = True,
) -> str | None:
    if "language" not in body or body.get("language") is None:
        return None
    return normalize_edition_language(body.get("language"), allow_original=allow_original)


def dispatch_studio_voice_get(
    controller: WebStudioController,
    path: str,
    query: dict[str, list[str]],
) -> tuple[int, dict[str, Any]] | None:
    match = _PROJECT_VOICES_GET_RE.fullmatch(path)
    if match is None:
        return None
    project_id = unquote(match.group(1))
    vol_param = query.get("volume_id")
    if vol_param is not None:
        vol_id, use_saved = _parse_volume_param(vol_param[0])
    else:
        vol_id, use_saved = None, True
    lang = parse_optional_query_language(query, allow_original=True)
    return HTTPStatus.OK, controller.get_voices_panel(
        project_id,
        volume_id=vol_id,
        use_saved_volume=use_saved,
        language=lang,
    )


def dispatch_studio_sentence_and_voice_post(
    controller: WebStudioController,
    path: str,
    body: dict[str, Any],
) -> tuple[int, dict[str, Any]] | None:
    sent_preview_match = _SENTENCE_PREVIEW_POST_RE.fullmatch(path)
    if sent_preview_match is not None:
        project_id = unquote(sent_preview_match.group(1))
        chapter_id = _parse_path_pos_int(
            sent_preview_match.group(2),
            code="invalid_chapter_id",
            message=t("Mã chương không hợp lệ."),
        )
        span_id = _parse_path_pos_int(
            sent_preview_match.group(3),
            code="invalid_span_id",
            message=t("Mã câu (span) không hợp lệ."),
        )
        expected_run = _require_expected_run(body)
        lang = _parse_optional_body_language(body, allow_original=True)
        raw_text: object = body.get("text") if "text" in body else body.get("preview_text")
        preview_text: str | None = None
        if raw_text is not None:
            if not isinstance(raw_text, str):
                raise WebServiceError(
                    t("Nội dung câu nghe thử (text) phải là chuỗi văn bản."),
                    status=400,
                    code="invalid_text",
                )
            if not raw_text.strip():
                raise WebServiceError(
                    t("Nội dung câu nghe thử không được để trống."),
                    status=400,
                    code="empty_text",
                )
            preview_text = raw_text
        expected_rev = _parse_optional_revision(body, "expected_revision", "expected_edit_revision")
        voice_rev = _parse_optional_revision(body, "voice_revision", "expected_voice_revision")
        return HTTPStatus.OK, controller.preview_chapter_sentence(
            project_id,
            chapter_id,
            span_id,
            language=lang,
            text=preview_text,
            expected_run_number=expected_run,
            expected_revision=expected_rev,
            voice_revision=voice_rev,
        )

    single_match = _VOICES_SINGLE_POST_RE.fullmatch(path)
    if single_match is not None:
        project_id = unquote(single_match.group(1))
        lang = normalize_edition_language(body.get("language"), allow_original=True, allow_none=False)
        assert lang is not None
        raw_voice = body.get("voice_id")
        if not isinstance(raw_voice, str) or not raw_voice.strip():
            raise WebServiceError(
                t("Chọn một giọng đọc hợp lệ để áp dụng cho cả cuốn."),
                status=400,
                code="invalid_voice",
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_voice):
            raise WebServiceError(t("Mã giọng đọc không hợp lệ."), status=400, code="invalid_voice")
        raw_confirm: object = body.get("confirm", False)
        if not isinstance(raw_confirm, bool):
            raise WebServiceError(
                t("Tham số xác nhận (confirm) phải là giá trị boolean."),
                status=400,
                code="invalid_confirm",
            )
        expected_run = _require_expected_run(body)
        expected_rev = _parse_optional_revision(
            body, "expected_revision", "voice_revision", "expected_voice_revision"
        )
        vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
        return HTTPStatus.OK, controller.apply_single_voice(
            project_id,
            language=lang,
            voice_id=raw_voice.strip(),
            confirm=raw_confirm,
            expected_run_number=expected_run,
            expected_revision=expected_rev,
            volume_id=vol_id,
        )

    voice_match = _VOICE_ACTION_POST_RE.fullmatch(path)
    if voice_match is not None:
        project_id = unquote(voice_match.group(1))
        action = voice_match.group(2)
        expected_run = _require_expected_run(body)
        vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
        lang = _parse_optional_body_language(body, allow_original=True)
        if action == "catalog/refresh":
            return HTTPStatus.OK, controller.refresh_voice_catalog(
                project_id,
                expected_run_number=expected_run,
                volume_id=vol_id,
                language=lang,
            )
        if action == "assign":
            raw_role = body.get("role")
            raw_voice = body.get("voice_id")
            raw_locked = body.get("locked", False)
            if not isinstance(raw_role, str) or not isinstance(raw_voice, str):
                raise WebServiceError(t("Thiếu vai hoặc mã giọng hợp lệ."), status=400, code="invalid_voice")
            if not isinstance(raw_locked, bool):
                raise WebServiceError(
                    t("Trạng thái khóa giọng (locked) phải là boolean."),
                    status=400,
                    code="invalid_locked",
                )
            voice_rev = _parse_optional_revision(
                body, "voice_revision", "expected_voice_revision", "expected_revision"
            )
            return HTTPStatus.OK, controller.set_role_voice(
                project_id,
                role=raw_role,
                voice_id=raw_voice,
                locked=raw_locked,
                expected_run_number=expected_run,
                voice_revision=voice_rev,
                volume_id=vol_id,
                language=lang,
            )
        if action == "preview":
            raw_role = body.get("role")
            if not isinstance(raw_role, str) or not raw_role.strip():
                raise WebServiceError(t("Thiếu vai đọc cần nghe thử."), status=400, code="invalid_role")
            raw_expected_voice = body.get("expected_voice_id")
            if raw_expected_voice is not None and (
                not isinstance(raw_expected_voice, str) or not raw_expected_voice.strip()
            ):
                raise WebServiceError(
                    t("Mã giọng kỳ vọng (expected_voice_id) không hợp lệ."),
                    status=400,
                    code="invalid_voice",
                )
            expected_voice_id = (
                raw_expected_voice.strip() if isinstance(raw_expected_voice, str) else None
            )
            voice_rev = _parse_optional_revision(
                body, "voice_revision", "expected_voice_revision", "expected_revision"
            )
            use_saved = "volume_id" not in body
            return HTTPStatus.OK, controller.prepare_voice_preview(
                project_id,
                role=raw_role,
                expected_run_number=expected_run,
                volume_id=vol_id,
                use_saved_volume=use_saved,
                voice_revision=voice_rev,
                expected_voice_id=expected_voice_id,
                language=lang,
            )
        if action == "policy":
            raw_allow_all = body.get("allow_all", True)
            raw_share = body.get("share", False)
            raw_ids = body.get("voice_ids")
            if not isinstance(raw_allow_all, bool) or not isinstance(raw_share, bool):
                raise WebServiceError(
                    t("Tham số chính sách giọng phải là boolean."),
                    status=400,
                    code="invalid_voice_policy",
                )
            voice_ids: list[str] | None = None
            if raw_ids is not None:
                if not is_list(raw_ids) or any(not isinstance(item, str) for item in raw_ids):
                    raise WebServiceError(
                        t("Danh sách voice_ids không hợp lệ."),
                        status=400,
                        code="invalid_voice_policy",
                    )
                voice_ids = list(raw_ids)
            voice_rev = _parse_optional_revision(
                body, "voice_revision", "expected_voice_revision", "expected_revision"
            )
            return HTTPStatus.OK, controller.update_voice_policy(
                project_id,
                allow_all=raw_allow_all,
                voice_ids=voice_ids,
                share=raw_share,
                expected_run_number=expected_run,
                voice_revision=voice_rev,
                volume_id=vol_id,
                language=lang,
            )

    return None


def dispatch_studio_sentence_patch(
    controller: WebStudioController,
    path: str,
    body: dict[str, Any],
) -> tuple[int, dict[str, Any]] | None:
    match = _SENTENCE_PATCH_RE.fullmatch(path)
    if match is None:
        return None
    project_id = unquote(match.group(1))
    chapter_id = _parse_path_pos_int(
        match.group(2),
        code="invalid_chapter_id",
        message=t("Mã chương không hợp lệ."),
    )
    span_id = _parse_path_pos_int(
        match.group(3),
        code="invalid_span_id",
        message=t("Mã câu (span) không hợp lệ."),
    )
    lang = normalize_edition_language(body.get("language"), allow_original=False, allow_none=False)
    assert lang is not None
    raw_action: object = body.get("action")
    if raw_action is None:
        if "text" in body and body.get("text") is not None:
            action = "save"
        else:
            raise WebServiceError(
                t("Thiếu thao tác chỉnh sửa câu (action: 'save', 'keep' hoặc 'generated')."),
                status=400,
                code="invalid_action",
            )
    elif isinstance(raw_action, str) and raw_action.strip() in {"save", "keep", "generated"}:
        action = raw_action.strip()
    else:
        raise WebServiceError(
            t("Thao tác chỉnh sửa câu chỉ chấp nhận 'save', 'keep' hoặc 'generated'."),
            status=400,
            code="invalid_action",
        )

    raw_text: object = body.get("text")
    text: str | None = None
    if action == "save":
        if not isinstance(raw_text, str):
            raise WebServiceError(
                t("Thiếu nội dung câu dịch (text) khi lưu chỉnh sửa."),
                status=400,
                code="invalid_text",
            )
        if not raw_text.strip():
            raise WebServiceError(
                t("Bản dịch của câu không được để trống."),
                status=400,
                code="empty_text",
            )
        text = raw_text
    elif raw_text is not None:
        if not isinstance(raw_text, str):
            raise WebServiceError(
                t("Nội dung văn bản (text) không hợp lệ."),
                status=400,
                code="invalid_text",
            )
        text = raw_text

    expected_run = _require_expected_run(body)
    expected_rev = _require_revision(body, "expected_revision", "expected_edit_revision")
    return HTTPStatus.OK, controller.edit_chapter_sentence(
        project_id,
        chapter_id,
        span_id,
        language=lang,
        action=action,
        text=text,
        expected_revision=expected_rev,
        expected_run_number=expected_run,
    )
