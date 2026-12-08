"""Compatibility entry-point shim for `story_audiobook.app:main`."""

from __future__ import annotations

from story_audiobook.web.__main__ import main as main

__all__ = ["main"]
