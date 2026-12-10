"""Explicit FastAPI routes and parameter validators for Studio runs, reader, editing, timelines, and voices."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, TypeGuard

import anyio
from fastapi import APIRouter, Depends, Request, Response

from ...json_types import is_list
from ..i18n import t
from ..requests import parse_path_digits_or_404, query_dict
from ..service import (
    WebServiceError,
    parse_optional_expected_run,
    parse_optional_media_language,
    parse_optional_media_pins,
)
from ..studio_editing import normalize_edition_language

if TYPE_CHECKING:
    from ..studio import WebStudioController

__all__ = [
    "build_studio_router",
    "parse_optional_query_language",
]

_MAX_READER_LIMIT = 100
_DEFAULT_READER_LIMIT = 50
_PREVIEW_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,96}$")
_FORBIDDEN_FOLDER_KEYS: frozenset[str] = frozenset({"path", "folder", "dir", "directory", "target"})


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_pos_int(value: object, *, field: str, message: str) -> int:
    if not _is_strict_int(value) or value <= 0:
        raise WebServiceError(message, status=400, code=f"invalid_{field}")
    return value


def _parse_path_pos_int(raw: str, *, code: str, message: str) -> int:
    if not raw.isascii() or not raw.isdigit() or int(raw) <= 0:
        raise WebServiceError(message, status=400, code=code)
    return int(raw)


def _parse_query_nonneg_int(raw: str, *, field: str, default: int) -> int:
    cleaned = raw.strip()
    if not cleaned:
        return default
    if not cleaned.isdigit():
        raise WebServiceError(
            t("Tham số {field} phải là số nguyên không âm.", field=field),
            status=400,
            code=f"invalid_{field}",
        )
    return int(cleaned)


def _parse_query_limit(raw: str) -> int:
    cleaned = raw.strip()
    if not cleaned:
        return _DEFAULT_READER_LIMIT
    if not cleaned.isdigit() or int(cleaned) <= 0:
        raise WebServiceError(t("Tham số limit phải là số nguyên dương."), status=400, code="invalid_limit")
    return min(_MAX_READER_LIMIT, int(cleaned))


def _parse_optional_query_pos_int(raw: str, *, field: str, code: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    if not cleaned.isdigit() or int(cleaned) <= 0:
        raise WebServiceError(
            t("Tham số {field} phải là số nguyên dương.", field=field),
            status=400,
            code=code,
        )
    return int(cleaned)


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


def _handle_sentence_preview(
    controller: WebStudioController,
    project_id: str,
    raw_chapter_id: str,
    raw_span_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    chapter_id = _parse_path_pos_int(
        raw_chapter_id,
        code="invalid_chapter_id",
        message=t("Mã chương không hợp lệ."),
    )
    span_id = _parse_path_pos_int(
        raw_span_id,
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
    return controller.preview_chapter_sentence(
        project_id,
        chapter_id,
        span_id,
        language=lang,
        text=preview_text,
        expected_run_number=expected_run,
        expected_revision=expected_rev,
        voice_revision=voice_rev,
    )


def _handle_single_voice(
    controller: WebStudioController,
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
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
    return controller.apply_single_voice(
        project_id,
        language=lang,
        voice_id=raw_voice.strip(),
        confirm=raw_confirm,
        expected_run_number=expected_run,
        expected_revision=expected_rev,
        volume_id=vol_id,
    )


def _handle_voice_refresh(
    controller: WebStudioController,
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    expected_run = _require_expected_run(body)
    vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
    lang = _parse_optional_body_language(body, allow_original=True)
    return controller.refresh_voice_catalog(
        project_id,
        expected_run_number=expected_run,
        volume_id=vol_id,
        language=lang,
    )


def _handle_voice_assign(
    controller: WebStudioController,
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    expected_run = _require_expected_run(body)
    vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
    lang = _parse_optional_body_language(body, allow_original=True)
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
    return controller.set_role_voice(
        project_id,
        role=raw_role,
        voice_id=raw_voice,
        locked=raw_locked,
        expected_run_number=expected_run,
        voice_revision=voice_rev,
        volume_id=vol_id,
        language=lang,
    )


def _handle_voice_preview(
    controller: WebStudioController,
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    expected_run = _require_expected_run(body)
    vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
    lang = _parse_optional_body_language(body, allow_original=True)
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
    return controller.prepare_voice_preview(
        project_id,
        role=raw_role,
        expected_run_number=expected_run,
        volume_id=vol_id,
        use_saved_volume=use_saved,
        voice_revision=voice_rev,
        expected_voice_id=expected_voice_id,
        language=lang,
    )


def _handle_voice_policy(
    controller: WebStudioController,
    project_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    expected_run = _require_expected_run(body)
    vol_id = _parse_volume_param(body.get("volume_id"))[0] if "volume_id" in body else None
    lang = _parse_optional_body_language(body, allow_original=True)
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
    return controller.update_voice_policy(
        project_id,
        allow_all=raw_allow_all,
        voice_ids=voice_ids,
        share=raw_share,
        expected_run_number=expected_run,
        voice_revision=voice_rev,
        volume_id=vol_id,
        language=lang,
    )


def _handle_sentence_patch(
    controller: WebStudioController,
    project_id: str,
    raw_chapter_id: str,
    raw_span_id: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    chapter_id = _parse_path_pos_int(
        raw_chapter_id,
        code="invalid_chapter_id",
        message=t("Mã chương không hợp lệ."),
    )
    span_id = _parse_path_pos_int(
        raw_span_id,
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
    return controller.edit_chapter_sentence(
        project_id,
        chapter_id,
        span_id,
        language=lang,
        action=action,
        text=text,
        expected_revision=expected_rev,
        expected_run_number=expected_run,
    )


def build_studio_router(
    *,
    controller: WebStudioController,
    require_mutation_guards: Callable[[Request], None | Awaitable[None]],
    require_same_origin_preview: Callable[[Request], None | Awaitable[None]],
    read_json_body: Callable[[Request], Awaitable[dict[str, Any]]],
    json_response: Callable[[int, dict[str, Any]], Response],
    serve_audio_bytes: Callable[[Request, bytes, str], Response],
    serve_audio_file: Callable[[Request, Path, str, str], Awaitable[Response]],
    decode_path_segment: Callable[[Request, str], str],
) -> APIRouter:
    """Create an explicit FastAPI APIRouter for all Studio endpoints."""
    router = APIRouter()
    mutation_deps = [Depends(require_mutation_guards)]
    preview_deps = [Depends(require_same_origin_preview)]

    @router.api_route(
        "/api/tts/voices/preview/{token}",
        methods=["GET", "HEAD"],
        dependencies=preview_deps,
    )
    async def get_global_voice_preview(request: Request, token: str) -> Response:
        raw_token = decode_path_segment(request, token)
        if _PREVIEW_TOKEN_RE.fullmatch(raw_token) is None:
            raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        stream = await anyio.to_thread.run_sync(
            controller.resolve_global_voice_preview_stream,
            raw_token,
        )
        if stream.data is not None:
            return serve_audio_bytes(request, stream.data, stream.content_type)
        if stream.file_path is not None:
            return await serve_audio_file(
                request,
                stream.file_path,
                stream.file_path.name,
                stream.content_type,
            )
        raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")

    @router.api_route(
        "/api/projects/{project_id}/voices/preview/{token}",
        methods=["GET", "HEAD"],
        dependencies=preview_deps,
    )
    async def get_project_voice_preview(request: Request, project_id: str, token: str) -> Response:
        pid = decode_path_segment(request, project_id)
        raw_token = decode_path_segment(request, token)
        if _PREVIEW_TOKEN_RE.fullmatch(raw_token) is None:
            raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        stream = await anyio.to_thread.run_sync(
            controller.resolve_voice_preview_stream,
            pid,
            raw_token,
        )
        if stream.data is not None:
            return serve_audio_bytes(request, stream.data, stream.content_type)
        if stream.file_path is not None:
            return await serve_audio_file(
                request,
                stream.file_path,
                stream.file_path.name,
                stream.content_type,
            )
        raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")

    @router.api_route("/api/projects/{project_id}/runs", methods=["GET", "HEAD"])
    def get_project_runs(request: Request, project_id: str) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, controller.list_project_runs(pid))

    @router.api_route("/api/projects/{project_id}/voices", methods=["GET", "HEAD"])
    def get_project_voices(request: Request, project_id: str) -> Response:
        pid = decode_path_segment(request, project_id)
        query = query_dict(request)
        vol_param = query.get("volume_id")
        if vol_param is not None:
            vol_id, use_saved = _parse_volume_param(vol_param[0])
        else:
            vol_id, use_saved = None, True
        lang = parse_optional_query_language(query, allow_original=True)
        return json_response(
            HTTPStatus.OK,
            controller.get_voices_panel(
                pid,
                volume_id=vol_id,
                use_saved_volume=use_saved,
                language=lang,
            ),
        )

    @router.api_route("/api/projects/{project_id}/chapters/{chapter_id}/reader", methods=["GET", "HEAD"])
    def get_chapter_reader(request: Request, project_id: str, chapter_id: str) -> Response:
        pid = decode_path_segment(request, project_id)
        cid = parse_path_digits_or_404(decode_path_segment(request, chapter_id))
        query = query_dict(request)
        offset_param = query.get("offset", ["0"])[0]
        limit_param = query.get("limit", [str(_DEFAULT_READER_LIMIT)])[0]
        rev_param = query.get("reader_revision", [""])[0].strip() or None
        lang_param = parse_optional_query_language(query, allow_original=True)
        offset = _parse_query_nonneg_int(offset_param, field="offset", default=0)
        limit = _parse_query_limit(limit_param)
        return json_response(
            HTTPStatus.OK,
            controller.get_chapter_reader(
                pid,
                cid,
                offset=offset,
                limit=limit,
                expected_reader_revision=rev_param,
                language=lang_param,
            ),
        )

    @router.api_route(
        "/api/projects/{project_id}/chapters/{chapter_id}/translation-compare",
        methods=["GET", "HEAD"],
    )
    def get_chapter_translation_compare(
        request: Request,
        project_id: str,
        chapter_id: str,
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        cid = parse_path_digits_or_404(decode_path_segment(request, chapter_id))
        query = query_dict(request)
        offset_param = query.get("offset", ["0"])[0]
        limit_param = query.get("limit", [str(_DEFAULT_READER_LIMIT)])[0]
        rev_param = query.get("reader_revision", [""])[0].strip() or None
        run_param = query.get("expected_run_number", [""])[0]
        vol_param = query.get("volume_id")
        lang_param = parse_optional_query_language(query, allow_original=True)
        offset = _parse_query_nonneg_int(offset_param, field="offset", default=0)
        limit = _parse_query_limit(limit_param)
        expected_run = _parse_optional_query_pos_int(
            run_param, field="expected_run_number", code="invalid_expected_run"
        )
        vol_id = _parse_volume_param(vol_param[0])[0] if vol_param is not None else None
        return json_response(
            HTTPStatus.OK,
            controller.get_chapter_translation_compare(
                pid,
                cid,
                offset=offset,
                limit=limit,
                expected_reader_revision=rev_param,
                expected_run_number=expected_run,
                volume_id=vol_id,
                language=lang_param,
            ),
        )

    @router.api_route(
        "/api/projects/{project_id}/chapters/{chapter_id}/audio/timeline",
        methods=["GET", "HEAD"],
    )
    def get_chapter_audio_timeline(
        request: Request,
        project_id: str,
        chapter_id: str,
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        cid = parse_path_digits_or_404(decode_path_segment(request, chapter_id))
        query = query_dict(request)
        expected_run, expected_rev = parse_optional_media_pins(query)
        language = parse_optional_media_language(query)
        return json_response(
            HTTPStatus.OK,
            controller.get_chapter_audio_timeline(
                pid,
                cid,
                language=language,
                expected_run_number=expected_run,
                expected_audio_revision=expected_rev,
            ),
        )

    @router.api_route("/api/projects/{project_id}/audio/merged/timeline", methods=["GET", "HEAD"])
    def get_merged_audio_timeline(request: Request, project_id: str) -> Response:
        pid = decode_path_segment(request, project_id)
        query = query_dict(request)
        vol_param = query.get("volume_id")
        vol_id = _parse_volume_param(vol_param[0])[0] if vol_param is not None else None
        expected_run, expected_rev = parse_optional_media_pins(query)
        language = parse_optional_media_language(query)
        return json_response(
            HTTPStatus.OK,
            controller.get_merged_audio_timeline(
                pid,
                volume_id=vol_id,
                language=language,
                expected_run_number=expected_run,
                expected_audio_revision=expected_rev,
            ),
        )

    @router.api_route(
        "/api/projects/{project_id}/audio/merged/previous/timeline",
        methods=["GET", "HEAD"],
    )
    def get_previous_merged_audio_timeline(request: Request, project_id: str) -> Response:
        pid = decode_path_segment(request, project_id)
        query = query_dict(request)
        vol_param = query.get("volume_id")
        vol_id = _parse_volume_param(vol_param[0])[0] if vol_param is not None else None
        expected_run, expected_rev = parse_optional_media_pins(query)
        language = parse_optional_media_language(query)
        return json_response(
            HTTPStatus.OK,
            controller.get_previous_merged_audio_timeline(
                pid,
                volume_id=vol_id,
                language=language,
                expected_run_number=expected_run,
                expected_audio_revision=expected_rev,
            ),
        )

    @router.post("/api/projects/{project_id}/runs/select", dependencies=mutation_deps)
    def post_select_project_run(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        run_num = _require_pos_int(
            body.get("run_number"),
            field="run_number",
            message=t("Số phiên bản phải là số nguyên dương."),
        )
        if "volume_id" in body:
            vol_id, use_saved = _parse_volume_param(body.get("volume_id"))
        else:
            vol_id, use_saved = None, True
        return json_response(
            HTTPStatus.OK,
            controller.select_project_run(
                pid,
                run_num,
                volume_id=vol_id,
                use_saved_volume=use_saved,
            ),
        )

    @router.post("/api/projects/{project_id}/audio/open-folder", dependencies=mutation_deps)
    def post_open_audio_folder(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        if any(key in body for key in _FORBIDDEN_FOLDER_KEYS):
            raise WebServiceError(
                t("Không cho phép chỉ định đường dẫn thư mục tuỳ ý từ trình duyệt."),
                status=400,
                code="arbitrary_path_forbidden",
            )
        optional_expected_run = parse_optional_expected_run(body)
        return json_response(
            HTTPStatus.OK,
            controller.open_audio_folder(
                pid,
                expected_run_number=optional_expected_run,
            ),
        )

    @router.post(
        "/api/projects/{project_id}/chapters/{chapter_id}/sentences/{span_id}/preview",
        dependencies=mutation_deps,
    )
    def post_sentence_preview(
        request: Request,
        project_id: str,
        chapter_id: str,
        span_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        raw_ch = decode_path_segment(request, chapter_id)
        raw_span = decode_path_segment(request, span_id)
        return json_response(
            HTTPStatus.OK,
            _handle_sentence_preview(controller, pid, raw_ch, raw_span, body),
        )

    @router.post("/api/projects/{project_id}/voices/single", dependencies=mutation_deps)
    def post_voices_single(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, _handle_single_voice(controller, pid, body))

    @router.post("/api/projects/{project_id}/voices/catalog/refresh", dependencies=mutation_deps)
    def post_voices_catalog_refresh(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, _handle_voice_refresh(controller, pid, body))

    @router.post("/api/projects/{project_id}/voices/assign", dependencies=mutation_deps)
    def post_voices_assign(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, _handle_voice_assign(controller, pid, body))

    @router.post("/api/projects/{project_id}/voices/preview", dependencies=mutation_deps)
    def post_voices_preview(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, _handle_voice_preview(controller, pid, body))

    @router.post("/api/projects/{project_id}/voices/policy", dependencies=mutation_deps)
    def post_voices_policy(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        return json_response(HTTPStatus.OK, _handle_voice_policy(controller, pid, body))

    @router.patch(
        "/api/projects/{project_id}/chapters/{chapter_id}/sentences/{span_id}",
        dependencies=mutation_deps,
    )
    def patch_sentence(
        request: Request,
        project_id: str,
        chapter_id: str,
        span_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        raw_ch = decode_path_segment(request, chapter_id)
        raw_span = decode_path_segment(request, span_id)
        return json_response(
            HTTPStatus.OK,
            _handle_sentence_patch(controller, pid, raw_ch, raw_span, body),
        )

    @router.patch(
        "/api/projects/{project_id}/chapters/{chapter_id}/inclusion",
        dependencies=mutation_deps,
    )
    def patch_chapter_inclusion(
        request: Request,
        project_id: str,
        chapter_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        raw_chapter_id = decode_path_segment(request, chapter_id)
        parsed_chapter_id = _parse_path_pos_int(
            raw_chapter_id,
            code="invalid_chapter_id",
            message=t("Mã chương không hợp lệ."),
        )
        raw_included = body.get("included")
        if not isinstance(raw_included, bool):
            raise WebServiceError(
                t("Trạng thái chọn chương (included) phải là boolean (true hoặc false)."),
                status=400,
                code="invalid_included",
            )
        expected_run = _require_expected_run(body)
        volume_id = _require_pos_int(
            body.get("volume_id"),
            field="volume",
            message=t("Mã tập (volume_id) phải là số nguyên dương."),
        )
        return json_response(
            HTTPStatus.OK,
            controller.set_chapter_inclusion(
                pid,
                parsed_chapter_id,
                included=raw_included,
                expected_run_number=expected_run,
                volume_id=volume_id,
            ),
        )

    @router.patch("/api/projects/{project_id}", dependencies=mutation_deps)
    def patch_project_rename(
        request: Request,
        project_id: str,
        body: dict[str, Any] = Depends(read_json_body),
    ) -> Response:
        pid = decode_path_segment(request, project_id)
        raw_title = body.get("title")
        if not isinstance(raw_title, str):
            raise WebServiceError(
                t("Tên dự án (title) phải là chuỗi văn bản hợp lệ."),
                status=400,
                code="invalid_title",
            )
        expected_title: str | None = None
        if "expected_title" in body and body.get("expected_title") is not None:
            raw_expected = body.get("expected_title")
            if not isinstance(raw_expected, str):
                raise WebServiceError(
                    t("Tên dự án kỳ vọng (expected_title) không hợp lệ."),
                    status=400,
                    code="invalid_expected_title",
                )
            expected_title = raw_expected
        return json_response(
            HTTPStatus.OK,
            controller.rename_project(
                pid,
                title=raw_title,
                expected_title=expected_title,
            ),
        )

    return router
