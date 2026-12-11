"""TTS installation, voice catalog, global preview, and OmniVoice CRUD routes."""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Request, Response

from ..dependencies import get_studio_controller, get_web_service
from ..i18n import t
from ..middleware import decode_path_segment, require_mutation_guards
from ..requests import (
    query_dict,
    read_json_body,
    read_omni_voice_patch,
    read_omni_voice_upload,
)
from ..responses import json_response
from ..service import WebService, WebServiceError
from ..studio import WebStudioController

__all__ = ["router"]

router = APIRouter()
_MUTATION_DEPS = [Depends(require_mutation_guards)]


@router.api_route("/api/tts/install", methods=["GET", "HEAD"])
def get_tts_install(
    request: Request,
    service: WebService = Depends(get_web_service),
) -> Response:
    query = query_dict(request)
    eng_param = query.get("engine")
    engine = eng_param[0].strip() if eng_param and eng_param[0].strip() else None
    return json_response(HTTPStatus.OK, service.get_tts_install_status(engine=engine))


@router.post("/api/tts/install", dependencies=_MUTATION_DEPS)
def post_tts_install(
    body: dict[str, Any] = Depends(read_json_body),
    service: WebService = Depends(get_web_service),
) -> Response:
    status_code, payload = service.start_tts_install(
        engine=body.get("engine"),
        device=body.get("device"),
    )
    return json_response(status_code, payload)


@router.api_route("/api/tts/voices", methods=["GET", "HEAD"])
def get_tts_voices(
    request: Request,
    service: WebService = Depends(get_web_service),
) -> Response:
    query = query_dict(request)
    eng_param = query.get("engine")
    engine = eng_param[0].strip() if eng_param and eng_param[0].strip() else None
    lang_param = query.get("language")
    language = lang_param[0].strip() if lang_param and lang_param[0].strip() else None
    return json_response(HTTPStatus.OK, service.list_tts_voices(engine=engine, language=language))


@router.post("/api/tts/voices/preview", dependencies=_MUTATION_DEPS)
def post_global_voice_preview(
    body: dict[str, Any] = Depends(read_json_body),
    studio_controller: WebStudioController = Depends(get_studio_controller),
) -> Response:
    payload = studio_controller.prepare_global_voice_preview(
        engine=body.get("engine"),
        voice_id=body.get("voice_id"),
    )
    return json_response(HTTPStatus.OK, payload)


@router.api_route("/api/tts/omnivoice/voices", methods=["GET", "HEAD"])
def get_omnivoice_voices(
    request: Request,
    service: WebService = Depends(get_web_service),
) -> Response:
    query = query_dict(request)
    lang_param = query.get("language")
    language = lang_param[0].strip() if lang_param and lang_param[0].strip() else None
    return json_response(HTTPStatus.OK, service.list_omnivoice_voices(language=language))


@router.post("/api/tts/omnivoice/voices", dependencies=_MUTATION_DEPS)
async def post_omnivoice_voices(
    request: Request,
    service: WebService = Depends(get_web_service),
) -> Response:
    create_payload = await read_omni_voice_upload(request)
    payload = await anyio.to_thread.run_sync(
        lambda: service.upload_omnivoice_voice(
            name=create_payload.name,
            raw_samples=create_payload.samples,
            supported_languages=create_payload.supported_languages,
        )
    )
    return json_response(HTTPStatus.CREATED, payload)


@router.api_route("/api/tts/omnivoice/voices/{voice_id}", methods=["GET", "HEAD"])
def get_omnivoice_voice(
    request: Request,
    voice_id: str,
    service: WebService = Depends(get_web_service),
) -> Response:
    vid = decode_path_segment(request, voice_id)
    return json_response(HTTPStatus.OK, service.get_omnivoice_voice(vid))


@router.patch("/api/tts/omnivoice/voices/{voice_id}", dependencies=_MUTATION_DEPS)
async def patch_omnivoice_voice(
    request: Request,
    voice_id: str,
    service: WebService = Depends(get_web_service),
) -> Response:
    vid = decode_path_segment(request, voice_id)
    patch_payload = await read_omni_voice_patch(request)
    payload = await anyio.to_thread.run_sync(
        lambda: service.update_omnivoice_voice(vid, patch=patch_payload)
    )
    return json_response(HTTPStatus.OK, payload)


@router.delete("/api/tts/omnivoice/voices/{voice_id}", dependencies=_MUTATION_DEPS)
def delete_omnivoice_voice(
    request: Request,
    voice_id: str,
    body: dict[str, Any] = Depends(read_json_body),
    service: WebService = Depends(get_web_service),
) -> Response:
    vid = decode_path_segment(request, voice_id)
    raw_revision = body.get("revision")
    if not isinstance(raw_revision, str) or not raw_revision.strip():
        raise WebServiceError(
            t("Thiếu mã phiên bản giọng OmniVoice (revision). Hãy tải lại rồi thử lại."),
            status=400,
            code="invalid_revision",
        )
    payload = service.delete_omnivoice_voice(vid, expected_revision=raw_revision.strip())
    return json_response(HTTPStatus.OK, payload)
