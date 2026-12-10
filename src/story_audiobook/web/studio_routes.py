"""Compatibility re-export of Studio router helpers from ``story_audiobook.web.routers.studio``."""

from __future__ import annotations

from .routers.studio import build_studio_router, parse_optional_query_language

__all__ = [
    "build_studio_router",
    "parse_optional_query_language",
]
