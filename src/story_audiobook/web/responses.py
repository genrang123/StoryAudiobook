"""Shared response constructors and cancellable Range audio streaming."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from http import HTTPStatus
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, BinaryIO, cast
from urllib.parse import quote

import anyio
from fastapi import Request, Response
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from .headers import security_headers
from .i18n import LOCALE_HEADER, current_locale, t
from .service import OpenedAudioStream, WebServiceError

__all__ = [
    "_iter_file_slice",
    "bytes_response",
    "error_json_response",
    "json_response",
    "serve_audio_bytes",
    "serve_audio_file",
    "serve_audio_file_sync",
    "serve_managed_audio_stream",
]

_CHUNK_BYTES = 64 * 1024
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
_STREAM_EOF = object()


def json_response(status: int, payload: dict[str, Any]) -> Response:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = security_headers()
    headers["Content-Type"] = "application/json; charset=utf-8"
    headers["Content-Language"] = current_locale()
    headers["Vary"] = LOCALE_HEADER
    headers["Cache-Control"] = "no-store"
    headers["Content-Length"] = str(len(body))
    return Response(content=body, status_code=int(status), headers=headers)


def error_json_response(exc: WebServiceError) -> Response:
    payload: dict[str, Any] = {
        "error": exc.message,
        "code": exc.code,
    }
    if exc.details:
        payload["details"] = exc.details
    return json_response(exc.status, payload)


def bytes_response(
    status: int,
    content: bytes,
    content_type: str,
    *,
    cache_control: str = "no-store",
    head_only: bool = False,
) -> Response:
    headers = security_headers()
    headers["Content-Type"] = content_type
    headers["Cache-Control"] = cache_control
    headers["Content-Length"] = str(len(content))
    return Response(
        content=b"" if head_only else content,
        status_code=int(status),
        headers=headers,
    )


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


def _content_disposition_attachment(filename: str) -> str:
    ascii_fallback = "".join(ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\"} else "_" for ch in filename)
    ascii_fallback = ascii_fallback.strip(" .") or "audiobook.mp3"
    encoded = quote(filename, safe="")
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'


def _iter_file_slice(handle: BinaryIO, offset: int, length: int) -> Iterator[bytes]:
    """Yield bounded chunks from an already-open binary audio file handle."""
    handle.seek(offset)
    remaining = length
    while remaining > 0:
        chunk = handle.read(min(_CHUNK_BYTES, remaining))
        if not chunk:
            break
        yield chunk
        remaining -= len(chunk)


def _next_stream_chunk(iterator: Iterator[bytes]) -> bytes | object:
    try:
        return next(iterator)
    except StopIteration:
        return _STREAM_EOF


class _ManagedAudioStreamResponse(Response):
    """Cancellable ASGI Range audio response that always releases file handles and reader locks."""

    def __init__(
        self,
        *,
        handle: BinaryIO,
        offset: int,
        length: int,
        status_code: int,
        headers: dict[str, str],
        closer: Callable[[], None],
    ) -> None:
        super().__init__(content=b"", status_code=status_code, headers=headers)
        self._handle = handle
        self._offset = offset
        self._length = length
        self._closer = closer
        self._close_lock = threading.Lock()
        self._closed = False

    def close_stream(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self._closer()

    def __del__(self) -> None:
        try:
            self.close_stream()
        except Exception:  # noqa: BLE001
            pass

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        disconnected = False
        iterator: Iterator[bytes] | None = None
        try:
            async with anyio.create_task_group() as task_group:

                async def _listen_for_disconnect() -> None:
                    nonlocal disconnected
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            disconnected = True
                            task_group.cancel_scope.cancel()
                            return

                async def _stream_body() -> None:
                    nonlocal iterator
                    await send(
                        {
                            "type": "http.response.start",
                            "status": self.status_code,
                            "headers": self.raw_headers,
                        }
                    )
                    iterator = _iter_file_slice(self._handle, self._offset, self._length)
                    bytes_sent = 0
                    while not disconnected:
                        item = await anyio.to_thread.run_sync(_next_stream_chunk, iterator)
                        if item is _STREAM_EOF:
                            break
                        chunk = cast(bytes, item)
                        if disconnected:
                            break
                        bytes_sent += len(chunk)
                        await send(
                            {
                                "type": "http.response.body",
                                "body": chunk,
                                "more_body": bytes_sent < self._length,
                            }
                        )
                    if not disconnected and bytes_sent == 0:
                        await send({"type": "http.response.body", "body": b"", "more_body": False})
                    task_group.cancel_scope.cancel()

                task_group.start_soon(_listen_for_disconnect)
                await _stream_body()
        except (OSError, ClientDisconnect):
            pass
        finally:
            with anyio.CancelScope(shield=True):
                if iterator is not None:
                    close_iter = getattr(iterator, "close", None)
                    if callable(close_iter):
                        try:
                            close_iter()
                        except Exception:  # noqa: BLE001
                            pass
                self.close_stream()


def _build_range_response_headers(
    range_header: str | None,
    actual_size: int,
    *,
    download_name: str,
    download: bool,
    content_type: str,
) -> tuple[int, int, int, dict[str, str]]:
    start, length = 0, actual_size
    content_range: str | None = None
    status = int(HTTPStatus.OK)
    if range_header:
        parsed_range = _parse_byte_range(range_header, actual_size)
        if parsed_range is None:
            status = int(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            content_range = f"bytes */{actual_size}"
            length = 0
        else:
            start, end = parsed_range
            status = int(HTTPStatus.PARTIAL_CONTENT)
            content_range = f"bytes {start}-{end}/{actual_size}"
            length = end - start + 1

    headers = security_headers()
    headers["Accept-Ranges"] = "bytes"
    headers["Content-Length"] = str(length)
    if content_range is not None:
        headers["Content-Range"] = content_range
    if status != int(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE):
        headers["Content-Type"] = content_type
        headers["Cache-Control"] = "no-store"
        if download:
            headers["Content-Disposition"] = _content_disposition_attachment(download_name)
    return status, start, length, headers


def serve_managed_audio_stream(
    request: Request,
    cm_factory: Callable[[], AbstractContextManager[OpenedAudioStream]],
    *,
    download: bool,
    content_type: str = "audio/mpeg",
) -> Response:
    cm = cm_factory()
    stream = cm.__enter__()
    close_lock = threading.Lock()
    closed = False

    def _close_cm() -> None:
        nonlocal closed
        with close_lock:
            if closed:
                return
            closed = True
        cm.__exit__(None, None, None)

    try:
        status, start, length, headers = _build_range_response_headers(
            request.headers.get("range"),
            stream.file_size,
            download_name=stream.download_name,
            download=download,
            content_type=content_type,
        )
        if request.method == "HEAD" or length == 0:
            _close_cm()
            return Response(content=b"", status_code=status, headers=headers)
        return _ManagedAudioStreamResponse(
            handle=stream.handle,
            offset=start,
            length=length,
            status_code=status,
            headers=headers,
            closer=_close_cm,
        )
    except BaseException:
        _close_cm()
        raise


def serve_audio_file_sync(
    request: Request,
    path: Path,
    download_name: str,
    *,
    download: bool,
    content_type: str = "audio/mpeg",
) -> Response:
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise WebServiceError(
            t("Tệp âm thanh không còn tồn tại trên đĩa."),
            status=404,
            code="audio_missing",
        ) from exc

    close_lock = threading.Lock()
    closed = False

    def _close_handle() -> None:
        nonlocal closed
        with close_lock:
            if closed:
                return
            closed = True
        try:
            handle.close()
        except OSError:
            pass

    try:
        actual_size = os.fstat(handle.fileno()).st_size
        status, start, length, headers = _build_range_response_headers(
            request.headers.get("range"),
            actual_size,
            download_name=download_name,
            download=download,
            content_type=content_type,
        )
        if request.method == "HEAD" or length == 0:
            _close_handle()
            return Response(content=b"", status_code=status, headers=headers)
        return _ManagedAudioStreamResponse(
            handle=handle,
            offset=start,
            length=length,
            status_code=status,
            headers=headers,
            closer=_close_handle,
        )
    except BaseException:
        _close_handle()
        raise


async def serve_audio_file(
    request: Request,
    path: Path,
    download_name: str,
    content_type: str,
) -> Response:
    return await anyio.to_thread.run_sync(
        lambda: serve_audio_file_sync(
            request,
            path,
            download_name,
            download=False,
            content_type=content_type,
        )
    )


def serve_audio_bytes(request: Request, content: bytes, content_type: str) -> Response:
    status, start, length, headers = _build_range_response_headers(
        request.headers.get("range"),
        len(content),
        download_name="",
        download=False,
        content_type=content_type,
    )
    if request.method == "HEAD" or length == 0:
        return Response(content=b"", status_code=status, headers=headers)
    return Response(
        content=content[start : start + length],
        status_code=status,
        headers=headers,
    )
