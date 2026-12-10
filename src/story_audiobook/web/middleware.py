"""Pure ASGI security/locale middleware and mutation/preview guards for the local web server."""

from __future__ import annotations

from collections.abc import Callable
import hmac
import re
from typing import Any, cast
from urllib.parse import unquote, urlsplit

from fastapi import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .headers import CSP, SECURITY_HEADER_PAIRS, security_headers
from .i18n import LOCALE_HEADER, Locale, locale_context, normalize_locale, t
from .responses import error_json_response
from .service import WebServiceError

__all__ = [
    "CSP",
    "ENCODED_SLASH_SENTINEL",
    "LOOPBACK_HOSTS",
    "SECURITY_HEADER_PAIRS",
    "SUPPORTED_METHODS",
    "LocalSecurityAndLocaleMiddleware",
    "check_mutation_guards",
    "check_same_origin_preview",
    "decode_path_segment",
    "require_mutation_guards",
    "require_same_origin_preview",
    "security_headers",
]

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
SUPPORTED_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "POST", "PATCH", "DELETE"})

_ENCODED_SLASH_RE = re.compile(rb"%2[fF]")
ENCODED_SLASH_SENTINEL = "\ufdd0"
_ENCODED_SLASH_SENTINEL_PERCENT = b"%EF%B7%90"


def decode_path_segment(request: Request, value: str) -> str:
    if getattr(request.state, "_has_encoded_slash", False):
        return value.replace(ENCODED_SLASH_SENTINEL, "/")
    return value


def _parse_host_header(raw_host: str) -> tuple[str, int | None] | None:
    cleaned = raw_host.strip()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    try:
        parsed = urlsplit(f"http://{cleaned}")
        port = parsed.port
    except ValueError:
        return None
    if parsed.username is not None or parsed.password is not None or parsed.path or parsed.query:
        return None
    if not parsed.hostname:
        return None
    return parsed.hostname.lower(), port


def _is_allowed_origin(raw_origin: str, expected_port: int) -> bool:
    cleaned = raw_origin.strip()
    if not cleaned:
        return False
    try:
        parsed = urlsplit(cleaned)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() != "http":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        return False
    effective_port = port if port is not None else 80
    return effective_port == expected_port


def check_mutation_guards(request: Request, expected_port: int, csrf_token: str) -> None:
    origin = request.headers.get("origin")
    if origin is not None and not _is_allowed_origin(origin, expected_port):
        raise WebServiceError(
            t("Yêu cầu thay đổi dữ liệu bị chặn do nguồn Origin không phải máy cục bộ."),
            status=403,
            code="forbidden_origin",
        )
    referer = request.headers.get("referer")
    if referer is not None and not _is_allowed_origin(referer, expected_port):
        raise WebServiceError(
            t("Yêu cầu thay đổi dữ liệu bị chặn do Referer không hợp lệ."),
            status=403,
            code="forbidden_referer",
        )
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        raise WebServiceError(
            t("Yêu cầu thay đổi dữ liệu từ trang bên ngoài bị chặn."),
            status=403,
            code="forbidden_fetch_site",
        )
    token = request.headers.get("x-csrf-token", "")
    if not token or not hmac.compare_digest(token, csrf_token):
        raise WebServiceError(
            t("Thiếu hoặc sai mã phiên bảo vệ CSRF cục bộ. Hãy tải lại trang."),
            status=403,
            code="invalid_csrf_token",
        )


def check_same_origin_preview(request: Request) -> None:
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
        raise WebServiceError(
            t("Yêu cầu nghe thử giọng từ trang bên ngoài bị chặn."),
            status=403,
            code="forbidden_fetch_site",
        )


async def require_mutation_guards(request: Request) -> None:
    get_server_port = cast(Callable[[], int], request.app.state.get_server_port)
    csrf_token = cast(str, request.app.state.csrf_token)
    check_mutation_guards(request, get_server_port(), csrf_token)


async def require_same_origin_preview(request: Request) -> None:
    check_same_origin_preview(request)


def _header_value_from_scope(scope: Scope, name_lower: bytes) -> str | None:
    raw_headers = cast(list[tuple[bytes, bytes]], scope.get("headers") or [])
    for key, value in raw_headers:
        if key.lower() == name_lower:
            return value.decode("latin-1")
    return None


class LocalSecurityAndLocaleMiddleware:
    """Pure ASGI middleware for per-request locale, loopback Host guard, security headers, and %2F preservation."""

    def __init__(self, app: ASGIApp, *, get_port: Callable[[], int]) -> None:
        self.app = app
        self._get_port = get_port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_locale = _header_value_from_scope(scope, LOCALE_HEADER.lower().encode("ascii"))
        locale: Locale = normalize_locale(raw_locale)
        response_started = False

        async def _send_with_security_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                raw_headers = list(cast(list[tuple[bytes, bytes]], message.get("headers", [])))
                existing = {k.lower() for k, _ in raw_headers}
                for hdr_name, hdr_value in SECURITY_HEADER_PAIRS:
                    if hdr_name not in existing:
                        raw_headers.append((hdr_name, hdr_value))
                message = {**message, "headers": raw_headers}
            await send(message)

        with locale_context(locale):
            method = str(scope.get("method", "")).upper()
            raw_host = _header_value_from_scope(scope, b"host") or ""
            parsed_host = _parse_host_header(raw_host)
            expected_port = self._get_port()
            host_ok = (
                parsed_host is not None
                and parsed_host[0] in LOOPBACK_HOSTS
                and (parsed_host[1] if parsed_host[1] is not None else 80) == expected_port
            )
            if not host_ok:
                msg = (
                    t("Chỉ cho phép truy cập qua địa chỉ cục bộ 127.0.0.1.")
                    if method in SUPPORTED_METHODS
                    else t("Host không hợp lệ.")
                )
                resp = error_json_response(WebServiceError(msg, status=403, code="forbidden_host"))
                await resp(scope, receive, _send_with_security_headers)
                return

            if method not in SUPPORTED_METHODS:
                resp = error_json_response(
                    WebServiceError(
                        t("Phương thức HTTP không được hỗ trợ."),
                        status=405,
                        code="method_not_allowed",
                    )
                )
                await resp(scope, receive, _send_with_security_headers)
                return

            raw_path = cast(bytes | None, scope.get("raw_path"))
            if raw_path is not None and _ENCODED_SLASH_RE.search(raw_path) is not None:
                replaced_bytes = _ENCODED_SLASH_RE.sub(_ENCODED_SLASH_SENTINEL_PERCENT, raw_path)
                new_path = unquote(replaced_bytes.decode("latin-1"))
                state = dict(cast(dict[str, Any], scope.get("state") or {}))
                state["_has_encoded_slash"] = True
                scope = {**scope, "path": new_path, "state": state}

            try:
                await self.app(scope, receive, _send_with_security_headers)
            except WebServiceError as exc:
                if not response_started:
                    resp = error_json_response(exc)
                    await resp(scope, receive, _send_with_security_headers)
            except Exception as exc:  # noqa: BLE001
                if not response_started:
                    resp = error_json_response(
                        WebServiceError(
                            t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
                            status=500,
                            code="internal_error",
                        )
                    )
                    await resp(scope, receive, _send_with_security_headers)
