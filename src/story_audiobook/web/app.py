"""FastAPI application factory assembling routers, exception handlers, and ASGI middleware."""

from __future__ import annotations

from collections.abc import Callable
from http import HTTPStatus
from typing import cast

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .i18n import t
from .middleware import (
    LocalSecurityAndLocaleMiddleware,
    check_mutation_guards,
    decode_path_segment,
    require_mutation_guards,
    require_same_origin_preview,
)
from .requests import read_json_body
from .responses import error_json_response, json_response, serve_audio_bytes, serve_audio_file
from .routers import media, projects, settings, static, studio, tts
from .service import WebService, WebServiceError
from .studio import WebStudioController

__all__ = ["create_app"]


async def _handle_web_service_error(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, WebServiceError)
    return error_json_response(exc)


async def _handle_starlette_http_exception(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code in {int(HTTPStatus.METHOD_NOT_ALLOWED), int(HTTPStatus.NOT_FOUND)}:
        if request.method in {"PATCH", "DELETE"}:
            return error_json_response(
                WebServiceError(
                    t("Phương thức HTTP không được hỗ trợ cho đường dẫn này."),
                    status=405,
                    code="method_not_allowed",
                )
            )
        if request.method == "POST":
            try:
                get_server_port = cast(Callable[[], int], request.app.state.get_server_port)
                csrf_token = cast(str, request.app.state.csrf_token)
                check_mutation_guards(request, get_server_port(), csrf_token)
            except WebServiceError as guard_exc:
                return error_json_response(guard_exc)
        return error_json_response(
            WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        )
    return error_json_response(
        WebServiceError(str(exc.detail), status=exc.status_code, code="http_error")
    )


async def _handle_request_validation_error(_request: Request, _exc: Exception) -> Response:
    return error_json_response(
        WebServiceError(t("Nội dung JSON không hợp lệ."), status=400, code="invalid_json")
    )


async def _handle_unexpected_exception(_request: Request, exc: Exception) -> Response:
    return error_json_response(
        WebServiceError(
            t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
            status=500,
            code="internal_error",
        )
    )


def create_app(
    *,
    service: WebService,
    studio_controller: WebStudioController,
    csrf_token: str,
    get_server_port: Callable[[], int],
) -> FastAPI:
    """Create the genuine FastAPI application for StoryAudiobook's local web server."""
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.service = service
    app.state.studio_controller = studio_controller
    app.state.csrf_token = csrf_token
    app.state.get_server_port = get_server_port

    app.add_exception_handler(WebServiceError, _handle_web_service_error)
    app.add_exception_handler(StarletteHTTPException, _handle_starlette_http_exception)
    app.add_exception_handler(RequestValidationError, _handle_request_validation_error)
    app.add_exception_handler(Exception, _handle_unexpected_exception)

    app.include_router(static.router)
    app.include_router(settings.router)
    app.include_router(tts.router)
    app.include_router(projects.router)
    app.include_router(media.router)
    app.include_router(
        studio.build_studio_router(
            controller=studio_controller,
            require_mutation_guards=require_mutation_guards,
            require_same_origin_preview=require_same_origin_preview,
            read_json_body=read_json_body,
            json_response=json_response,
            serve_audio_bytes=serve_audio_bytes,
            serve_audio_file=serve_audio_file,
            decode_path_segment=decode_path_segment,
        )
    )

    # Pure ASGI security + locale middleware wraps the entire FastAPI app (outermost).
    app.add_middleware(LocalSecurityAndLocaleMiddleware, get_port=get_server_port)
    return app
