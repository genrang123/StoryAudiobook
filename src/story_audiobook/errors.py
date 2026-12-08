"""Shared pipeline control-flow exceptions."""
from __future__ import annotations

__all__ = ["PausedError"]


class PausedError(RuntimeError):
    """The user paused the pipeline; completed work is kept."""
