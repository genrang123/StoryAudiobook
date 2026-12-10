"""Shared HTTP security headers and Content-Security-Policy for the local web server."""

from __future__ import annotations

__all__ = [
    "CSP",
    "SECURITY_HEADER_PAIRS",
    "security_headers",
]

CSP = (
    "default-src 'self'; "
    "font-src 'self'; "
    "media-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self'; "
    "script-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'"
)

SECURITY_HEADER_PAIRS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", CSP.encode("ascii")),
)


def security_headers() -> dict[str, str]:
    return {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "same-origin",
        "X-Frame-Options": "DENY",
        "Content-Security-Policy": CSP,
    }
