"""Range and HEAD audio streaming routes for chapter and merged audiobook files."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..dependencies import get_web_service
from ..middleware import decode_path_segment
from ..requests import parse_optional_volume_id, parse_path_digits_or_404, query_dict
from ..responses import serve_managed_audio_stream
from ..service import WebService, parse_optional_media_language, parse_optional_media_pins

__all__ = ["router"]

router = APIRouter()


@router.api_route("/api/projects/{project_id}/chapters/{chapter_id}/audio", methods=["GET", "HEAD"])
def get_chapter_audio(
    request: Request,
    project_id: str,
    chapter_id: str,
    service: WebService = Depends(get_web_service),
) -> Response:
    pid = decode_path_segment(request, project_id)
    cid = parse_path_digits_or_404(decode_path_segment(request, chapter_id))
    query = query_dict(request)
    download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
    expected_run, expected_rev = parse_optional_media_pins(query)
    language = parse_optional_media_language(query)
    return serve_managed_audio_stream(
        request,
        lambda: service.open_chapter_audio_stream(
            pid,
            cid,
            language=language,
            download=download,
            expected_run_number=expected_run,
            expected_audio_revision=expected_rev,
        ),
        download=download,
    )


@router.api_route("/api/projects/{project_id}/audio/merged", methods=["GET", "HEAD"])
def get_merged_audio(
    request: Request,
    project_id: str,
    service: WebService = Depends(get_web_service),
) -> Response:
    pid = decode_path_segment(request, project_id)
    query = query_dict(request)
    vol_param = query.get("volume_id")
    vol_id = parse_optional_volume_id(vol_param[0])[0] if vol_param is not None else None
    download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
    expected_run, expected_rev = parse_optional_media_pins(query)
    language = parse_optional_media_language(query)
    return serve_managed_audio_stream(
        request,
        lambda: service.open_merged_audio_stream(
            pid,
            volume_id=vol_id,
            language=language,
            download=download,
            expected_run_number=expected_run,
            expected_audio_revision=expected_rev,
        ),
        download=download,
    )


@router.api_route("/api/projects/{project_id}/audio/merged/previous", methods=["GET", "HEAD"])
def get_previous_merged_audio(
    request: Request,
    project_id: str,
    service: WebService = Depends(get_web_service),
) -> Response:
    pid = decode_path_segment(request, project_id)
    query = query_dict(request)
    vol_param = query.get("volume_id")
    vol_id = parse_optional_volume_id(vol_param[0])[0] if vol_param is not None else None
    download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
    expected_run, expected_rev = parse_optional_media_pins(query)
    language = parse_optional_media_language(query)
    return serve_managed_audio_stream(
        request,
        lambda: service.open_previous_merged_audio_stream(
            pid,
            volume_id=vol_id,
            language=language,
            download=download,
            expected_run_number=expected_run,
            expected_audio_revision=expected_rev,
        ),
        download=download,
    )
