"""FastAPI dependency accessors for application-scoped web state."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from fastapi import Request

from .service import WebService

if TYPE_CHECKING:
    from .studio import WebStudioController

__all__ = [
    "get_csrf_token",
    "get_studio_controller",
    "get_web_service",
]


async def get_web_service(request: Request) -> WebService:
    return cast(WebService, request.app.state.service)


async def get_studio_controller(request: Request) -> WebStudioController:
    return cast("WebStudioController", request.app.state.studio_controller)


async def get_csrf_token(request: Request) -> str:
    return cast(str, request.app.state.csrf_token)
