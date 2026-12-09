"""Loopback-only HTTP server with CSRF/origin checks, bounded uploads, and Range streaming."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_default_policy
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
from typing import Any, BinaryIO
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..json_types import is_dict
from .i18n import (
    LOCALE_HEADER,
    Locale,
    current_locale,
    locale_context,
    normalize_locale,
    t,
)
from .omni_upload import (
    MAX_MULTIPART_REQUEST_BYTES,
    OmniPatchPayload,
    OmniUploadError,
    parse_omni_patch_multipart,
    parse_omni_upload_multipart,
)
from .studio import (
    WebStudioController,
    dispatch_studio_get,
    dispatch_studio_patch,
    dispatch_studio_post,
    dispatch_studio_voice_preview_get,
    is_studio_patch_path,
    is_studio_post_path,
)
from .service import (
    WebService,
    WebServiceError,
    parse_optional_expected_ai,
    parse_optional_expected_language,
    parse_optional_expected_purpose,
    parse_optional_expected_run,
    parse_optional_media_language,
    parse_optional_media_pins,
    sanitize_upload_filename,
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_STATIC_ASSETS: dict[str, str] = {
    "favicon.svg": "image/svg+xml",
    "fonts.css": "text/css; charset=utf-8",
    "fonts/nunito-wght-normal.woff2": "font/woff2",
    "fonts/nunito-wght-italic.woff2": "font/woff2",
    "fonts/ibm-plex-mono-400-normal.woff2": "font/woff2",
    "styles.css": "text/css; charset=utf-8",
    "omni-batch.css": "text/css; charset=utf-8",
    "sakuga-feedback.css": "text/css; charset=utf-8",
    "i18n.js": "text/javascript; charset=utf-8",
    "i18n-shell.js": "text/javascript; charset=utf-8",
    "i18n-workspace.js": "text/javascript; charset=utf-8",
    "i18n-settings.js": "text/javascript; charset=utf-8",
    "i18n-reader.js": "text/javascript; charset=utf-8",
    "omni-batch.js": "text/javascript; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "phase-translation.js": "text/javascript; charset=utf-8",
    "reader.js": "text/javascript; charset=utf-8",
    "player.js": "text/javascript; charset=utf-8",
    "phase-voices.js": "text/javascript; charset=utf-8",
    "sakuga-fx.js": "text/javascript; charset=utf-8",
    "sakuga-feedback.js": "text/javascript; charset=utf-8",
    "slider.js": "text/javascript; charset=utf-8",
    "button.js": "text/javascript; charset=utf-8",
    "toast.js": "text/javascript; charset=utf-8",
    "tabs.js": "text/javascript; charset=utf-8",
    "progress.js": "text/javascript; charset=utf-8",
    "components/sakuga-tokens.css": "text/css; charset=utf-8",
    "components/sakuga-controls.css": "text/css; charset=utf-8",
    "components/sakuga-core.js": "text/javascript; charset=utf-8",
    "components/sakuga-button.js": "text/javascript; charset=utf-8",
    "components/sakuga-action.js": "text/javascript; charset=utf-8",
    "components/sakuga-select.js": "text/javascript; charset=utf-8",
    "components/sakuga-choice-row.js": "text/javascript; charset=utf-8",
    "components/sakuga-toggle.js": "text/javascript; charset=utf-8",
    "components/sakuga-checkbox.js": "text/javascript; charset=utf-8",
    "components/sakuga-slider.js": "text/javascript; charset=utf-8",
    "components/sakuga-progress.js": "text/javascript; charset=utf-8",
    "components/sakuga-input.js": "text/javascript; charset=utf-8",
    "components/sakuga-toast.js": "text/javascript; charset=utf-8",
    "components/sakuga-tabs.js": "text/javascript; charset=utf-8",
    "components/demo.html": "text/html; charset=utf-8",
    "components/demo.css": "text/css; charset=utf-8",
    "components/demo.js": "text/javascript; charset=utf-8",
}
_CHUNK_BYTES = 64 * 1024
_MAX_JSON_BYTES = 1 * 1024 * 1024
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

_CHAPTER_AUDIO_RE = re.compile(r"^/api/projects/([^/]+)/chapters/(\d+)/audio$")
_PREVIOUS_MERGED_AUDIO_RE = re.compile(r"^/api/projects/([^/]+)/audio/merged/previous$")
_PROJECT_SUB_RE = re.compile(r"^/api/projects/([^/]+)(?:/(volumes|consent|run|pause|job|audio/merged))?$")
_PROJECT_EDITION_PATCH_RE = re.compile(r"^/api/projects/([^/]+)/edition$")
_PROJECT_DELETE_RE = re.compile(r"^/api/projects/([^/]+)$")
_OMNI_VOICE_ITEM_RE = re.compile(r"^/api/tts/omnivoice/voices/([^/]+)$")

_CSP = (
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
    if host not in _LOOPBACK_HOSTS:
        return False
    effective_port = port if port is not None else 80
    return effective_port == expected_port


def _parse_byte_range(header_value: str, file_size: int) -> tuple[int, int] | None:
    """Parse a single HTTP byte range; returns (start, end) inclusive, or None if invalid."""
    raw = header_value.strip()
    if "," in raw:
        return None
    match = _RANGE_RE.fullmatch(raw)
    if match is None or file_size <= 0:
        return None
    start_s, end_s = match.group(1), match.group(2)
    if not start_s and not end_s:
        return None
    if not start_s:
        suffix_len = int(end_s)
        if suffix_len <= 0:
            return None
        start = max(0, file_size - suffix_len)
        return start, file_size - 1
    start = int(start_s)
    if start >= file_size:
        return None
    if not end_s:
        return start, file_size - 1
    end = min(int(end_s), file_size - 1)
    if end < start:
        return None
    return start, end


def _parse_optional_volume_id(raw: object) -> tuple[int | None, bool]:
    """Return (volume_id, use_saved_volume). 'all' or explicit None disables saved fallback."""
    if raw is None:
        return None, False
    if isinstance(raw, int) and not isinstance(raw, bool):
        if raw <= 0:
            raise WebServiceError(t("Mã tập phải là số nguyên dương."), status=400, code="invalid_volume")
        return raw, False
    if isinstance(raw, str):
        cleaned = raw.strip().lower()
        if not cleaned or cleaned == "all":
            return None, False
        if cleaned.isdigit() and int(cleaned) > 0:
            return int(cleaned), False
    raise WebServiceError(t("Mã tập không hợp lệ."), status=400, code="invalid_volume")


def _parse_optional_query_expected_run(query: dict[str, list[str]]) -> int | None:
    raw_values = query.get("expected_run_number")
    if raw_values is None:
        return None
    if len(raw_values) != 1:
        raise WebServiceError(
            t("Mã phiên bản (expected_run_number) không hợp lệ."),
            status=400,
            code="invalid_expected_run",
        )
    cleaned = raw_values[0].strip()
    if not cleaned or not cleaned.isascii() or not cleaned.isdigit() or int(cleaned) <= 0:
        raise WebServiceError(
            t("Mã phiên bản (expected_run_number) không hợp lệ."),
            status=400,
            code="invalid_expected_run",
        )
    return int(cleaned)


def _parse_optional_header_expected_run(raw_header: str | None) -> int | None:
    if raw_header is None:
        return None
    cleaned = raw_header.strip()
    if not cleaned or not cleaned.isascii() or not cleaned.isdigit() or int(cleaned) <= 0:
        raise WebServiceError(
            t("Mã phiên bản (expected_run_number) không hợp lệ."),
            status=400,
            code="invalid_expected_run",
        )
    return int(cleaned)


def _parse_optional_query_expected_language(query: dict[str, list[str]]) -> str | None:
    raw_values = query.get("expected_language")
    if raw_values is None:
        return None
    if len(raw_values) != 1:
        raise WebServiceError(
            t("Mã ngôn ngữ kỳ vọng (expected_language) không hợp lệ."),
            status=400,
            code="invalid_expected_language",
        )
    cleaned = raw_values[0].strip()
    if not cleaned:
        raise WebServiceError(
            t("Mã ngôn ngữ kỳ vọng (expected_language) không hợp lệ."),
            status=400,
            code="invalid_expected_language",
        )
    return parse_optional_expected_language({"expected_language": cleaned})


def _parse_optional_header_expected_language(raw_header: str | None) -> str | None:
    if raw_header is None:
        return None
    cleaned = raw_header.strip()
    if not cleaned:
        raise WebServiceError(
            t("Mã ngôn ngữ kỳ vọng (expected_language) không hợp lệ."),
            status=400,
            code="invalid_expected_language",
        )
    return parse_optional_expected_language({"expected_language": cleaned})


def _content_disposition_attachment(filename: str) -> str:
    ascii_fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\"} else "_" for ch in filename)
    ascii_fallback = ascii_fallback.strip(" .") or "audiobook.mp3"
    encoded = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


class WebServer(ThreadingHTTPServer):
    """Loopback-bound multi-threaded HTTP server owning one WebService instance."""

    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = min(socket.SOMAXCONN, 128)

    def __init__(
        self,
        service: WebService,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        csrf_token: str | None = None,
        studio_controller: WebStudioController | None = None,
    ) -> None:
        if host != "127.0.0.1":
            raise ValueError("Bản web cục bộ chỉ cho phép lắng nghe trên 127.0.0.1.")
        if port < 0 or port > 65535:
            raise ValueError("Cổng HTTP phải nằm trong khoảng 0..65535.")
        self.service = service
        self.studio_controller = (
            studio_controller if studio_controller is not None else WebStudioController(service)
        )
        self.csrf_token = csrf_token or secrets.token_hex(32)
        super().__init__((host, port), StoryAudiobookRequestHandler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self.service.close()


class StoryAudiobookRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: WebServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    # ------------------------------------------------------------------
    # Security & response helpers
    # ------------------------------------------------------------------

    def _request_locale(self) -> Locale:
        return normalize_locale(self.headers.get(LOCALE_HEADER))

    def _check_loopback_host(self) -> bool:
        raw_host = self.headers.get("Host", "")
        parsed = _parse_host_header(raw_host)
        if parsed is None:
            return False
        host, port = parsed
        if host not in _LOOPBACK_HOSTS:
            return False
        effective_port = port if port is not None else 80
        return effective_port == self.server.server_port

    def _check_mutation_guards(self) -> None:
        port = self.server.server_port
        origin = self.headers.get("Origin")
        if origin is not None and not _is_allowed_origin(origin, port):
            raise WebServiceError(
                t("Yêu cầu thay đổi dữ liệu bị chặn do nguồn Origin không phải máy cục bộ."),
                status=403,
                code="forbidden_origin",
            )
        referer = self.headers.get("Referer")
        if referer is not None and not _is_allowed_origin(referer, port):
            raise WebServiceError(
                t("Yêu cầu thay đổi dữ liệu bị chặn do Referer không hợp lệ."),
                status=403,
                code="forbidden_referer",
            )
        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
            raise WebServiceError(
                t("Yêu cầu thay đổi dữ liệu từ trang bên ngoài bị chặn."),
                status=403,
                code="forbidden_fetch_site",
            )
        token = self.headers.get("X-CSRF-Token", "")
        if not token or not hmac.compare_digest(token, self.server.csrf_token):
            raise WebServiceError(
                t("Thiếu hoặc sai mã phiên bảo vệ CSRF cục bộ. Hãy tải lại trang."),
                status=403,
                code="invalid_csrf_token",
            )

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", _CSP)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Language", current_locale())
        self.send_header("Vary", LOCALE_HEADER)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_error_json(self, exc: WebServiceError) -> None:
        payload: dict[str, Any] = {
            "error": exc.message,
            "code": exc.code,
        }
        if exc.details:
            payload["details"] = exc.details
        self._send_json(exc.status, payload)

    def _send_bytes(
        self,
        status: int,
        content: bytes,
        content_type: str,
        *,
        cache_control: str = "no-store",
    ) -> None:
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def _read_content_length(self, max_bytes: int) -> int:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise WebServiceError(
                t("Thiếu thông tin kích thước dữ liệu (Content-Length)."),
                status=411,
                code="length_required",
            )
        try:
            length = int(raw_len.strip())
        except ValueError as exc:
            raise WebServiceError(t("Content-Length không hợp lệ."), status=400, code="bad_length") from exc
        if length < 0:
            raise WebServiceError(t("Content-Length không hợp lệ."), status=400, code="bad_length")
        if length > max_bytes:
            limit_mb = f"{max_bytes / (1024 * 1024):.0f}"
            raise WebServiceError(
                t("Kích thước dữ liệu vượt quá giới hạn cho phép ({limit_mb} MB).", limit_mb=limit_mb),
                status=413,
                code="payload_too_large",
            )
        return length

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "0":
            return {}
        length = self._read_content_length(_MAX_JSON_BYTES)
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            parsed: object = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise WebServiceError(t("Nội dung JSON không hợp lệ."), status=400, code="invalid_json") from exc
        if not is_dict(parsed):
            raise WebServiceError(t("Nội dung JSON phải là một đối tượng."), status=400, code="invalid_json")
        return dict(parsed)

    def _read_uploaded_file(self) -> tuple[str, Path, str | None]:
        """Stream an uploaded EPUB/PDF into the server's isolated temporary upload folder."""
        max_bytes = self.server.service.max_upload_bytes
        content_type = self.headers.get("Content-Type", "")
        content_type_lower = content_type.lower()

        if content_type_lower.startswith("multipart/form-data"):
            # Allow a small envelope overhead for multipart headers while enforcing file size strictly.
            length = self._read_content_length(max_bytes + 128 * 1024)
            raw_body = self.rfile.read(length)
            header_prefix = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8")
            message = BytesParser(policy=email_default_policy).parsebytes(header_prefix + raw_body)
            if not message.is_multipart():
                raise WebServiceError(t("Dữ liệu multipart không hợp lệ."), status=400, code="invalid_multipart")
            file_bytes: bytes | None = None
            raw_filename = ""
            title: str | None = None
            for part in message.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if name == "file":
                    raw_filename = str(part.get_filename() or "")
                    payload = part.get_payload(decode=True)
                    if not isinstance(payload, bytes):
                        raise WebServiceError(
                            t("Không đọc được nội dung tệp tải lên."),
                            status=400,
                            code="empty_upload",
                        )
                    if len(payload) > max_bytes:
                        raise WebServiceError(
                            t(
                                "Tệp tải lên vượt quá giới hạn {limit_mb} MB.",
                                limit_mb=f"{max_bytes / (1024 * 1024):.0f}",
                            ),
                            status=413,
                            code="payload_too_large",
                        )
                    file_bytes = payload
                elif name == "title":
                    payload = part.get_payload(decode=True)
                    if isinstance(payload, bytes):
                        candidate = payload.decode("utf-8", errors="replace").strip()
                        if candidate:
                            title = candidate
            if file_bytes is None or not raw_filename:
                raise WebServiceError(
                    t("Chưa chọn tệp EPUB hoặc PDF để tải lên."),
                    status=400,
                    code="missing_file",
                )
            if not file_bytes:
                raise WebServiceError(t("Tệp tải lên bị rỗng."), status=400, code="empty_upload")
            safe_filename, _ = sanitize_upload_filename(raw_filename)
            temp_path = self.server.service.create_temp_upload_path(safe_filename)
            try:
                temp_path.write_bytes(file_bytes)
            except BaseException:
                self.server.service.cleanup_temp_upload(temp_path)
                raise
            return safe_filename, temp_path, title

        # Direct binary upload (used by browser fetch for low-memory streaming)
        raw_filename = unquote(self.headers.get("X-File-Name", "")).strip()
        if not raw_filename:
            raise WebServiceError(
                t("Thiếu tên tệp tải lên (X-File-Name)."),
                status=400,
                code="missing_filename",
            )
        safe_filename, _ = sanitize_upload_filename(raw_filename)
        raw_title = unquote(self.headers.get("X-Project-Title", "")).strip()
        title = raw_title or None
        length = self._read_content_length(max_bytes)
        if length == 0:
            raise WebServiceError(t("Tệp tải lên bị rỗng."), status=400, code="empty_upload")

        temp_path = self.server.service.create_temp_upload_path(safe_filename)
        remaining = length
        written = 0
        try:
            with temp_path.open("wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(_CHUNK_BYTES, remaining))
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > max_bytes:
                        raise WebServiceError(
                            t(
                                "Tệp tải lên vượt quá giới hạn {limit_mb} MB.",
                                limit_mb=f"{max_bytes / (1024 * 1024):.0f}",
                            ),
                            status=413,
                            code="payload_too_large",
                        )
                    handle.write(chunk)
                    remaining -= len(chunk)
            if written != length:
                raise WebServiceError(
                    t("Kết nối tải lên bị ngắt giữa chừng trước khi nhận đủ dữ liệu."),
                    status=400,
                    code="incomplete_upload",
                )
        except BaseException:
            self.server.service.cleanup_temp_upload(temp_path)
            raise
        return safe_filename, temp_path, title

    def _read_omni_multipart_raw(self) -> tuple[str, bytes]:
        content_type = self.headers.get("Content-Type", "")
        if (
            "\r" in content_type
            or "\n" in content_type
            or not content_type.strip().lower().startswith("multipart/form-data")
        ):
            raise WebServiceError(
                t("Yêu cầu tải giọng OmniVoice phải dùng định dạng multipart/form-data."),
                status=400,
                code="invalid_multipart",
            )
        length = self._read_content_length(MAX_MULTIPART_REQUEST_BYTES)
        if length == 0:
            raise WebServiceError(
                t("Dữ liệu multipart không hợp lệ."),
                status=400,
                code="invalid_multipart",
            )
        raw_body = self.rfile.read(length)
        if len(raw_body) != length:
            raise WebServiceError(
                t("Kết nối tải lên bị ngắt giữa chừng trước khi nhận đủ dữ liệu."),
                status=400,
                code="incomplete_upload",
            )
        return content_type, raw_body

    def _read_omni_voice_upload(self) -> tuple[str, dict[str, bytes | list[bytes]]]:
        """Read and parse a bounded multipart/form-data OmniVoice preset creation payload."""
        content_type, raw_body = self._read_omni_multipart_raw()
        try:
            return parse_omni_upload_multipart(content_type, raw_body)
        except OmniUploadError as exc:
            raise WebServiceError(
                exc.message,
                status=exc.status,
                code=exc.code,
                details=exc.details,
            ) from exc

    def _read_omni_voice_patch(self) -> OmniPatchPayload:
        """Read and parse a bounded multipart/form-data OmniVoice preset update payload."""
        content_type, raw_body = self._read_omni_multipart_raw()
        try:
            return parse_omni_patch_multipart(content_type, raw_body)
        except OmniUploadError as exc:
            raise WebServiceError(
                exc.message,
                status=exc.status,
                code=exc.code,
                details=exc.details,
            ) from exc

    def _serve_audio_handle(
        self,
        handle: BinaryIO,
        download_name: str,
        *,
        download: bool,
        content_type: str = "audio/mpeg",
        file_size: int | None = None,
    ) -> None:
        actual_size = os.fstat(handle.fileno()).st_size if file_size is None else file_size
        range_header = self.headers.get("Range")
        start, length = 0, actual_size
        content_range = None
        status = HTTPStatus.OK
        if range_header:
            parsed_range = _parse_byte_range(range_header, actual_size)
            if parsed_range is None:
                status = HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
                content_range = f"bytes */{actual_size}"
                length = 0
            else:
                start, end = parsed_range
                status = HTTPStatus.PARTIAL_CONTENT
                content_range = f"bytes {start}-{end}/{actual_size}"
                length = end - start + 1

        try:
            self.send_response(status)
            self._send_security_headers()
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if content_range is not None:
                self.send_header("Content-Range", content_range)
            if status != HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE:
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                if download:
                    self.send_header("Content-Disposition", _content_disposition_attachment(download_name))
            self.end_headers()
            if self.command != "HEAD" and length:
                self._stream_file_slice(handle, start, length)
        except OSError:
            self.close_connection = True

    def _serve_audio_file(
        self,
        path: Path,
        download_name: str,
        *,
        download: bool,
        content_type: str = "audio/mpeg",
    ) -> None:
        try:
            handle = path.open("rb")
        except OSError as exc:
            raise WebServiceError(
                t("Tệp âm thanh không còn tồn tại trên đĩa."),
                status=404,
                code="audio_missing",
            ) from exc

        with handle:
            self._serve_audio_handle(
                handle,
                download_name,
                download=download,
                content_type=content_type,
            )

    def _serve_audio_bytes(self, content: bytes, content_type: str) -> None:
        total_size = len(content)
        range_header = self.headers.get("Range")
        start, length = 0, total_size
        content_range = None
        status = HTTPStatus.OK
        if range_header:
            parsed_range = _parse_byte_range(range_header, total_size)
            if parsed_range is None:
                status = HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE
                content_range = f"bytes */{total_size}"
                length = 0
            else:
                start, end = parsed_range
                status = HTTPStatus.PARTIAL_CONTENT
                content_range = f"bytes {start}-{end}/{total_size}"
                length = end - start + 1

        try:
            self.send_response(status)
            self._send_security_headers()
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            if content_range is not None:
                self.send_header("Content-Range", content_range)
            if status != HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE:
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD" and length:
                view = memoryview(content)[start : start + length]
                offset = 0
                while offset < length:
                    self.wfile.write(view[offset : offset + _CHUNK_BYTES])
                    offset += _CHUNK_BYTES
        except OSError:
            self.close_connection = True

    def _stream_file_slice(self, handle: BinaryIO, offset: int, length: int) -> None:
        handle.seek(offset)
        remaining = length
        while remaining > 0:
            chunk = handle.read(min(_CHUNK_BYTES, remaining))
            if not chunk:
                self.close_connection = True
                break
            self.wfile.write(chunk)
            remaining -= len(chunk)

    # ------------------------------------------------------------------
    # HTTP method dispatch
    # ------------------------------------------------------------------

    def do_HEAD(self) -> None:
        with locale_context(self._request_locale()):
            self._dispatch_read()

    def do_GET(self) -> None:
        with locale_context(self._request_locale()):
            self._dispatch_read()

    def do_POST(self) -> None:
        with locale_context(self._request_locale()):
            self._dispatch_write()

    def do_PUT(self) -> None:
        with locale_context(self._request_locale()):
            self._reject_method()

    def do_PATCH(self) -> None:
        with locale_context(self._request_locale()):
            self._dispatch_patch()

    def do_DELETE(self) -> None:
        with locale_context(self._request_locale()):
            self._dispatch_delete()

    def _reject_method(self) -> None:
        if not self._check_loopback_host():
            self._send_error_json(
                WebServiceError(t("Host không hợp lệ."), status=403, code="forbidden_host")
            )
            return
        self._send_error_json(
            WebServiceError(t("Phương thức HTTP không được hỗ trợ."), status=405, code="method_not_allowed")
        )

    def _dispatch_read(self) -> None:
        if not self._check_loopback_host():
            self._send_error_json(
                WebServiceError(
                    t("Chỉ cho phép truy cập qua địa chỉ cục bộ 127.0.0.1."),
                    status=403,
                    code="forbidden_host",
                )
            )
            return

        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)

        try:
            if path in {"/", "/index.html"}:
                html_path = _ASSETS_DIR / "index.html"
                html = html_path.read_text(encoding="utf-8").replace(
                    "{{CSRF_TOKEN}}", self.server.csrf_token
                )
                self._send_bytes(
                    HTTPStatus.OK,
                    html.encode("utf-8"),
                    "text/html; charset=utf-8",
                    cache_control="no-store",
                )
                return

            if path == "/favicon.ico":
                icon_path = _ASSETS_DIR / "favicon.svg"
                if icon_path.is_file():
                    self._send_bytes(
                        HTTPStatus.OK,
                        icon_path.read_bytes(),
                        "image/svg+xml",
                        cache_control="no-cache",
                    )
                else:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self._send_security_headers()
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return

            if path.startswith("/assets/"):
                asset_name = path[len("/assets/") :]
                content_type = _STATIC_ASSETS.get(asset_name)
                if content_type is None:
                    raise WebServiceError(t("Không tìm thấy tài nguyên tĩnh."), status=404, code="not_found")
                if asset_name == "sakuga-fx.js":
                    payload = (_ASSETS_DIR / "components" / "sakuga-core.js").read_bytes()
                elif asset_name == "slider.js":
                    core_bytes = (_ASSETS_DIR / "components" / "sakuga-core.js").read_bytes()
                    slider_bytes = (_ASSETS_DIR / "components" / "sakuga-slider.js").read_bytes()
                    payload = core_bytes + b"\n" + slider_bytes
                else:
                    payload = (_ASSETS_DIR / asset_name).read_bytes()
                self._send_bytes(
                    HTTPStatus.OK,
                    payload,
                    content_type,
                    cache_control="no-cache",
                )
                return

            if path == "/api/status":
                self._send_json(HTTPStatus.OK, self.server.service.get_status())
                return

            if path == "/api/settings":
                pid_param = query.get("project_id")
                project_id = pid_param[0].strip() if pid_param and pid_param[0].strip() else None
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.get_settings(project_id=project_id),
                )
                return

            if path == "/api/tts/install":
                eng_param = query.get("engine")
                engine = eng_param[0].strip() if eng_param and eng_param[0].strip() else None
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.get_tts_install_status(engine=engine),
                )
                return

            if path == "/api/tts/voices":
                eng_param = query.get("engine")
                engine = eng_param[0].strip() if eng_param and eng_param[0].strip() else None
                lang_param = query.get("language")
                language = lang_param[0].strip() if lang_param and lang_param[0].strip() else None
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.list_tts_voices(engine=engine, language=language),
                )
                return

            if path == "/api/tts/omnivoice/voices":
                lang_param = query.get("language")
                language = lang_param[0].strip() if lang_param and lang_param[0].strip() else None
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.list_omnivoice_voices(language=language),
                )
                return

            omni_voice_match = _OMNI_VOICE_ITEM_RE.fullmatch(path)
            if omni_voice_match is not None:
                voice_id = unquote(omni_voice_match.group(1))
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.get_omnivoice_voice(voice_id),
                )
                return

            if path == "/api/projects":
                self._send_json(
                    HTTPStatus.OK,
                    {"projects": self.server.service.list_projects()},
                )
                return

            chapter_match = _CHAPTER_AUDIO_RE.fullmatch(path)
            if chapter_match is not None:
                project_id = unquote(chapter_match.group(1))
                chapter_id = int(chapter_match.group(2))
                download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
                expected_run, expected_rev = parse_optional_media_pins(query)
                language = parse_optional_media_language(query)
                with self.server.service.open_chapter_audio_stream(
                    project_id,
                    chapter_id,
                    language=language,
                    download=download,
                    expected_run_number=expected_run,
                    expected_audio_revision=expected_rev,
                ) as stream:
                    self._serve_audio_handle(
                        stream.handle,
                        stream.download_name,
                        download=download,
                        file_size=stream.file_size,
                    )
                return

            prev_merged_match = _PREVIOUS_MERGED_AUDIO_RE.fullmatch(path)
            if prev_merged_match is not None:
                project_id = unquote(prev_merged_match.group(1))
                vol_param = query.get("volume_id")
                vol_id = _parse_optional_volume_id(vol_param[0])[0] if vol_param is not None else None
                download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
                expected_run, expected_rev = parse_optional_media_pins(query)
                language = parse_optional_media_language(query)
                with self.server.service.open_previous_merged_audio_stream(
                    project_id,
                    volume_id=vol_id,
                    language=language,
                    download=download,
                    expected_run_number=expected_run,
                    expected_audio_revision=expected_rev,
                ) as stream:
                    self._serve_audio_handle(
                        stream.handle,
                        stream.download_name,
                        download=download,
                        file_size=stream.file_size,
                    )
                return

            project_match = _PROJECT_SUB_RE.fullmatch(path)
            if project_match is not None:
                project_id = unquote(project_match.group(1))
                sub = project_match.group(2)
                if sub is None:
                    vol_param = query.get("volume_id")
                    if vol_param is not None:
                        vol_id, use_saved = _parse_optional_volume_id(vol_param[0])
                    else:
                        vol_id, use_saved = None, True
                    detail = self.server.service.get_project_detail(
                        project_id, volume_id=vol_id, use_saved_volume=use_saved
                    )
                    self._send_json(HTTPStatus.OK, detail)
                    return
                if sub == "job":
                    run_param = query.get("expected_run_number")
                    expected_job_run: int | None = None
                    if run_param is not None and run_param[0].strip():
                        raw_r = run_param[0].strip()
                        if not raw_r.isdigit() or int(raw_r) <= 0:
                            raise WebServiceError(
                                t("Mã phiên bản (expected_run_number) không hợp lệ."),
                                status=400,
                                code="invalid_expected_run",
                            )
                        expected_job_run = int(raw_r)
                    job_payload = self.server.service.get_project_job(
                        project_id, expected_run_number=expected_job_run
                    )
                    self._send_json(HTTPStatus.OK, job_payload)
                    return
                if sub == "audio/merged":
                    vol_param = query.get("volume_id")
                    vol_id = _parse_optional_volume_id(vol_param[0])[0] if vol_param is not None else None
                    download = query.get("download", ["0"])[0] in {"1", "true", "yes"}
                    expected_run, expected_rev = parse_optional_media_pins(query)
                    language = parse_optional_media_language(query)
                    with self.server.service.open_merged_audio_stream(
                        project_id,
                        volume_id=vol_id,
                        language=language,
                        download=download,
                        expected_run_number=expected_run,
                        expected_audio_revision=expected_rev,
                    ) as stream:
                        self._serve_audio_handle(
                            stream.handle,
                            stream.download_name,
                            download=download,
                            file_size=stream.file_size,
                        )
                    return

            preview_stream = dispatch_studio_voice_preview_get(self.server.studio_controller, path)
            if preview_stream is not None:
                sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
                if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
                    raise WebServiceError(
                        t("Yêu cầu nghe thử giọng từ trang bên ngoài bị chặn."),
                        status=403,
                        code="forbidden_fetch_site",
                    )
                if preview_stream.data is not None:
                    self._serve_audio_bytes(preview_stream.data, preview_stream.content_type)
                elif preview_stream.file_path is not None:
                    self._serve_audio_file(
                        preview_stream.file_path,
                        preview_stream.file_path.name,
                        download=False,
                        content_type=preview_stream.content_type,
                    )
                return

            studio_handled = dispatch_studio_get(self.server.studio_controller, path, query)
            if studio_handled is not None:
                self._send_json(studio_handled[0], studio_handled[1])
                return

            raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        except WebServiceError as exc:
            self._send_error_json(exc)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(
                WebServiceError(
                    t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
                    status=500,
                    code="internal_error",
                )
            )

    def _dispatch_write(self) -> None:
        if not self._check_loopback_host():
            self._send_error_json(
                WebServiceError(
                    t("Chỉ cho phép truy cập qua địa chỉ cục bộ 127.0.0.1."),
                    status=403,
                    code="forbidden_host",
                )
            )
            return

        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)

        try:
            self._check_mutation_guards()

            if path == "/api/settings":
                body = self._read_json_body()
                query_expected_run = _parse_optional_query_expected_run(query)
                if query_expected_run is not None:
                    if "expected_run_number" in body:
                        body_expected_run = parse_optional_expected_run(body)
                        if body_expected_run is not None and body_expected_run != query_expected_run:
                            raise WebServiceError(
                                t("Mã phiên bản (expected_run_number) không hợp lệ."),
                                status=400,
                                code="invalid_expected_run",
                            )
                    body["expected_run_number"] = query_expected_run
                self._send_json(HTTPStatus.OK, self.server.service.save_settings(body))
                return

            if path == "/api/settings/detect-bundle":
                body = self._read_json_body()
                self._send_json(HTTPStatus.OK, self.server.service.detect_voice_bundle(body))
                return

            if path == "/api/settings/probe/ai":
                body = self._read_json_body()
                self._send_json(HTTPStatus.OK, self.server.service.probe_ai_settings(body))
                return

            if path == "/api/settings/probe/tts":
                body = self._read_json_body()
                self._send_json(HTTPStatus.OK, self.server.service.probe_tts_settings(body))
                return

            if path == "/api/settings/probe/ffmpeg":
                body = self._read_json_body()
                raw_pid = body.get("project_id")
                project_id = raw_pid.strip() if isinstance(raw_pid, str) and raw_pid.strip() else None
                self._send_json(
                    HTTPStatus.OK,
                    self.server.service.probe_ffmpeg_settings(project_id=project_id),
                )
                return

            if path == "/api/tts/install":
                body = self._read_json_body()
                status_code, payload = self.server.service.start_tts_install(
                    engine=body.get("engine"),
                    device=body.get("device"),
                )
                self._send_json(status_code, payload)
                return

            if path == "/api/tts/voices/preview":
                body = self._read_json_body()
                payload = self.server.studio_controller.prepare_global_voice_preview(
                    engine=body.get("engine"),
                    voice_id=body.get("voice_id"),
                )
                self._send_json(HTTPStatus.OK, payload)
                return

            if path == "/api/tts/omnivoice/voices":
                name, raw_samples = self._read_omni_voice_upload()
                payload = self.server.service.upload_omnivoice_voice(
                    name=name,
                    raw_samples=raw_samples,
                )
                self._send_json(HTTPStatus.CREATED, payload)
                return

            if path == "/api/projects/import":
                safe_filename, temp_path, title = self._read_uploaded_file()
                try:
                    detail = self.server.service.create_project_from_upload(
                        safe_filename, temp_path, title=title
                    )
                finally:
                    self.server.service.cleanup_temp_upload(temp_path)
                self._send_json(HTTPStatus.CREATED, detail)
                return

            project_match = _PROJECT_SUB_RE.fullmatch(path)
            if project_match is not None:
                project_id = unquote(project_match.group(1))
                sub = project_match.group(2)

                if sub == "volumes":
                    safe_filename, temp_path, _ = self._read_uploaded_file()
                    try:
                        query_expected_run = _parse_optional_query_expected_run(query)
                        header_expected_run = _parse_optional_header_expected_run(
                            self.headers.get("X-Expected-Run-Number")
                        )
                        if (
                            query_expected_run is not None
                            and header_expected_run is not None
                            and query_expected_run != header_expected_run
                        ):
                            raise WebServiceError(
                                t("Mã phiên bản (expected_run_number) không hợp lệ."),
                                status=400,
                                code="invalid_expected_run",
                            )
                        expected_run = (
                            query_expected_run if query_expected_run is not None else header_expected_run
                        )
                        query_expected_lang = _parse_optional_query_expected_language(query)
                        header_expected_lang = _parse_optional_header_expected_language(
                            self.headers.get("X-Expected-Language")
                        )
                        if (
                            query_expected_lang is not None
                            and header_expected_lang is not None
                            and query_expected_lang != header_expected_lang
                        ):
                            raise WebServiceError(
                                t("Mã ngôn ngữ kỳ vọng (expected_language) không hợp lệ."),
                                status=400,
                                code="invalid_expected_language",
                            )
                        expected_lang = (
                            query_expected_lang if query_expected_lang is not None else header_expected_lang
                        )
                        detail = self.server.service.append_volume_from_upload(
                            project_id,
                            safe_filename,
                            temp_path,
                            expected_run_number=expected_run,
                            expected_language=expected_lang,
                        )
                    finally:
                        self.server.service.cleanup_temp_upload(temp_path)
                    self._send_json(HTTPStatus.CREATED, detail)
                    return

                if sub == "consent":
                    body = self._read_json_body()
                    endpoint = str(body.get("endpoint", "")).strip()
                    if "volume_id" in body:
                        vol_id, use_saved = _parse_optional_volume_id(body.get("volume_id"))
                    else:
                        vol_id, use_saved = None, True
                    expected_run = parse_optional_expected_run(body)
                    expected_lang = parse_optional_expected_language(body)
                    expected_purpose = parse_optional_expected_purpose(body)
                    raw_model = body.get("model") if "model" in body else body.get("expected_model")
                    expected_model = raw_model if isinstance(raw_model, str) else None
                    raw_scope_rev = (
                        body.get("scope_revision")
                        if "scope_revision" in body
                        else body.get("expected_scope_revision")
                    )
                    scope_rev = raw_scope_rev.strip() if isinstance(raw_scope_rev, str) and raw_scope_rev.strip() else None
                    detail = self.server.service.grant_consent(
                        project_id,
                        endpoint,
                        volume_id=vol_id,
                        use_saved_volume=use_saved,
                        expected_run_number=expected_run,
                        expected_model=expected_model,
                        expected_language=expected_lang,
                        expected_purpose=expected_purpose,
                        scope_revision=scope_rev,
                    )
                    self._send_json(HTTPStatus.OK, detail)
                    return

                if sub == "run":
                    body = self._read_json_body()
                    raw_mode = body.get("mode", "continue")
                    mode = str(raw_mode).strip() if isinstance(raw_mode, str) else ""
                    raw_phase = body.get("phase")
                    phase = raw_phase.strip() if isinstance(raw_phase, str) and raw_phase.strip() else None
                    raw_vol = body.get("volume_id")
                    vol_id = _parse_optional_volume_id(raw_vol)[0] if "volume_id" in body else None
                    raw_ch = body.get("chapter_id")
                    chapter_id: int | None = None
                    if raw_ch is not None:
                        if not isinstance(raw_ch, int) or isinstance(raw_ch, bool) or raw_ch <= 0:
                            raise WebServiceError(
                                t("Mã chương (chapter_id) không hợp lệ."),
                                status=400,
                                code="invalid_chapter",
                            )
                        chapter_id = raw_ch
                    expected_run = parse_optional_expected_run(body)
                    expected_lang = parse_optional_expected_language(body)
                    expected_purpose = parse_optional_expected_purpose(body)
                    raw_scope_rev = (
                        body.get("scope_revision")
                        if "scope_revision" in body
                        else body.get("expected_scope_revision")
                    )
                    if raw_scope_rev is not None and not isinstance(raw_scope_rev, str):
                        raise WebServiceError(
                            t("Mã phiên bản phạm vi (scope_revision) không hợp lệ."),
                            status=400,
                            code="invalid_revision",
                        )
                    scope_rev = raw_scope_rev.strip() if isinstance(raw_scope_rev, str) and raw_scope_rev.strip() else None
                    expected_endpoint, expected_model = parse_optional_expected_ai(body)
                    raw_strategy = body.get("voice_strategy", "ai")
                    voice_strategy = str(raw_strategy).strip() if isinstance(raw_strategy, str) else ""
                    repair_speakers = body.get("repair_speakers") is True
                    if "rerun" in body:
                        raw_rerun = body.get("rerun")
                        if not isinstance(raw_rerun, bool):
                            raise WebServiceError(
                                t("Tham số chạy lại (rerun) phải là giá trị boolean (true hoặc false)."),
                                status=400,
                                code="invalid_rerun",
                            )
                        rerun = raw_rerun
                    else:
                        rerun = False
                    raw_retry_token = body.get("retry_token")
                    if raw_retry_token is not None and not isinstance(raw_retry_token, str):
                        raise WebServiceError(
                            t("Mã xác nhận gửi lại (retry_token) không hợp lệ."),
                            status=400,
                            code="invalid_retry_token",
                        )
                    retry_token = (
                        raw_retry_token.strip()
                        if isinstance(raw_retry_token, str) and raw_retry_token.strip()
                        else None
                    )
                    status_code, payload = self.server.service.start_run(
                        project_id,
                        mode=mode,
                        phase=phase,
                        volume_id=vol_id,
                        chapter_id=chapter_id,
                        expected_run_number=expected_run,
                        expected_language=expected_lang,
                        expected_purpose=expected_purpose,
                        scope_revision=scope_rev,
                        expected_endpoint=expected_endpoint,
                        expected_model=expected_model,
                        voice_strategy=voice_strategy,
                        repair_speakers=repair_speakers,
                        rerun=rerun,
                        retry_token=retry_token,
                    )
                    self._send_json(status_code, payload)
                    return

                if sub == "pause":
                    body = self._read_json_body()
                    if "volume_id" in body:
                        vol_id, use_saved = _parse_optional_volume_id(body.get("volume_id"))
                    else:
                        vol_id, use_saved = None, True
                    expected_run = parse_optional_expected_run(body)
                    raw_job_id = body.get("job_id")
                    job_id = raw_job_id.strip() if isinstance(raw_job_id, str) and raw_job_id.strip() else None
                    detail = self.server.service.pause_run(
                        project_id,
                        expected_run_number=expected_run,
                        job_id=job_id,
                        volume_id=vol_id,
                        use_saved_volume=use_saved,
                    )
                    self._send_json(HTTPStatus.OK, detail)
                    return

            if is_studio_post_path(path):
                body = self._read_json_body()
                studio_handled = dispatch_studio_post(self.server.studio_controller, path, body)
                if studio_handled is not None:
                    self._send_json(studio_handled[0], studio_handled[1])
                    return

            raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        except WebServiceError as exc:
            self._send_error_json(exc)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(
                WebServiceError(
                    t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
                    status=500,
                    code="internal_error",
                )
            )

    def _dispatch_patch(self) -> None:
        if not self._check_loopback_host():
            self._send_error_json(
                WebServiceError(
                    t("Chỉ cho phép truy cập qua địa chỉ cục bộ 127.0.0.1."),
                    status=403,
                    code="forbidden_host",
                )
            )
            return

        parsed = urlsplit(self.path)
        path = parsed.path

        omni_voice_match = _OMNI_VOICE_ITEM_RE.fullmatch(path)
        edition_match = _PROJECT_EDITION_PATCH_RE.fullmatch(path)
        if omni_voice_match is None and edition_match is None and not is_studio_patch_path(path):
            self._send_error_json(
                WebServiceError(
                    t("Phương thức HTTP không được hỗ trợ cho đường dẫn này."),
                    status=405,
                    code="method_not_allowed",
                )
            )
            return

        try:
            self._check_mutation_guards()
            if omni_voice_match is not None:
                voice_id = unquote(omni_voice_match.group(1))
                patch_payload = self._read_omni_voice_patch()
                payload = self.server.service.update_omnivoice_voice(
                    voice_id,
                    patch=patch_payload,
                )
                self._send_json(HTTPStatus.OK, payload)
                return
            body = self._read_json_body()
            if edition_match is not None:
                project_id = unquote(edition_match.group(1))
                if "expected_run_number" not in body or body.get("expected_run_number") is None:
                    raise WebServiceError(
                        t("Thiếu mã phiên bản hiện hành (expected_run_number). Hãy tải lại dự án trước khi thao tác."),
                        status=400,
                        code="missing_expected_run",
                    )
                expected_run = parse_optional_expected_run(body)
                if "expected_language" not in body or body.get("expected_language") is None:
                    raise WebServiceError(
                        t("Thiếu mã ngôn ngữ kỳ vọng (expected_language). Hãy tải lại dự án trước khi thao tác."),
                        status=400,
                        code="missing_expected_language",
                    )
                raw_expected_lang = body.get("expected_language")
                if not isinstance(raw_expected_lang, str) or not raw_expected_lang.strip():
                    raise WebServiceError(
                        t("Mã ngôn ngữ kỳ vọng (expected_language) không hợp lệ."),
                        status=400,
                        code="invalid_expected_language",
                    )
                expected_lang = parse_optional_expected_language({"expected_language": raw_expected_lang})
                expected_purpose = (
                    parse_optional_expected_purpose({"expected_purpose": body.get("expected_purpose")})
                    if "expected_purpose" in body and body.get("expected_purpose") is not None
                    else None
                )
                raw_expected_source = body.get("expected_source_language")
                if raw_expected_source is not None and not isinstance(raw_expected_source, str):
                    raise WebServiceError(
                        t("Mã ngôn ngữ gốc kỳ vọng (expected_source_language) không hợp lệ."),
                        status=400,
                        code="invalid_expected_source_language",
                    )
                raw_expected_tts = body.get("expected_tts_engine")
                if raw_expected_tts is not None and not isinstance(raw_expected_tts, str):
                    raise WebServiceError(
                        t("Tên bộ đọc kỳ vọng (expected_tts_engine) không hợp lệ."),
                        status=400,
                        code="invalid_expected_tts_engine",
                    )
                if "volume_id" in body:
                    vol_id, use_saved = _parse_optional_volume_id(body.get("volume_id"))
                else:
                    vol_id, use_saved = None, True
                edition_kwargs: dict[str, Any] = {
                    "language": body.get("language"),
                    "purpose": body.get("purpose") if "purpose" in body else None,
                    "source_language": body.get("source_language") if "source_language" in body else None,
                    "source_confirmed": body.get("source_confirmed") if "source_confirmed" in body else None,
                    "volume_id": vol_id,
                    "use_saved_volume": use_saved,
                    "expected_run_number": expected_run,
                    "expected_language": expected_lang,
                    "expected_purpose": expected_purpose,
                    "expected_source_language": raw_expected_source,
                    "expected_tts_engine": raw_expected_tts,
                }
                if "tts_engine" in body:
                    edition_kwargs["tts_engine"] = body.get("tts_engine")
                detail = self.server.service.update_project_edition(
                    project_id,
                    **edition_kwargs,
                )
                self._send_json(HTTPStatus.OK, detail)
                return
            studio_handled = dispatch_studio_patch(self.server.studio_controller, path, body)
            if studio_handled is not None:
                self._send_json(studio_handled[0], studio_handled[1])
                return
            raise WebServiceError(t("Đường dẫn không tồn tại."), status=404, code="not_found")
        except WebServiceError as exc:
            self._send_error_json(exc)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(
                WebServiceError(
                    t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
                    status=500,
                    code="internal_error",
                )
            )

    def _dispatch_delete(self) -> None:
        if not self._check_loopback_host():
            self._send_error_json(
                WebServiceError(
                    t("Chỉ cho phép truy cập qua địa chỉ cục bộ 127.0.0.1."),
                    status=403,
                    code="forbidden_host",
                )
            )
            return

        parsed = urlsplit(self.path)
        path = parsed.path

        omni_voice_match = _OMNI_VOICE_ITEM_RE.fullmatch(path)
        match = _PROJECT_DELETE_RE.fullmatch(path)
        if omni_voice_match is None and (match is None or path == "/api/projects/import"):
            self._send_error_json(
                WebServiceError(
                    t("Phương thức HTTP không được hỗ trợ cho đường dẫn này."),
                    status=405,
                    code="method_not_allowed",
                )
            )
            return

        try:
            self._check_mutation_guards()
            if omni_voice_match is not None:
                voice_id = unquote(omni_voice_match.group(1))
                body = self._read_json_body()
                raw_revision = body.get("revision")
                if not isinstance(raw_revision, str) or not raw_revision.strip():
                    raise WebServiceError(
                        t("Thiếu mã phiên bản giọng OmniVoice (revision). Hãy tải lại rồi thử lại."),
                        status=400,
                        code="invalid_revision",
                    )
                payload = self.server.service.delete_omnivoice_voice(
                    voice_id,
                    expected_revision=raw_revision.strip(),
                )
                self._send_json(HTTPStatus.OK, payload)
                return
            assert match is not None
            project_id = unquote(match.group(1))
            status, payload = self.server.service.delete_project(project_id)
            self._send_json(status, payload)
        except WebServiceError as exc:
            self._send_error_json(exc)
        except Exception as exc:  # noqa: BLE001
            self._send_error_json(
                WebServiceError(
                    t("Lỗi máy chủ cục bộ: {detail}", detail=exc),
                    status=500,
                    code="internal_error",
                )
            )


def create_server(
    *,
    library_dir: Path,
    port: int = 8765,
    service: WebService | None = None,
    studio_controller: WebStudioController | None = None,
    max_upload_bytes: int | None = None,
) -> WebServer:
    """Create a loopback-bound WebServer ready to serve or run in tests."""
    svc = service
    if svc is None:
        if max_upload_bytes is not None:
            svc = WebService(library_dir, max_upload_bytes=max_upload_bytes)
        else:
            svc = WebService(library_dir)
    return WebServer(
        svc,
        host="127.0.0.1",
        port=port,
        studio_controller=studio_controller,
    )
