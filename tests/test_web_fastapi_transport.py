"""Focused HTTP transport tests for the FastAPI/Uvicorn WebServer migration."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from typing import Any, cast

from fastapi import FastAPI, Request, Response
import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook import web as web_pkg
from story_audiobook.web import (
    WebServer,
    WebService,
    WebStudioController,
    create_app,
    create_server,
    studio_routes,
)
from story_audiobook.web import http_server as web_http_server
from story_audiobook.web import responses as web_responses
from story_audiobook.web.routers import static as web_static_router
from story_audiobook.web.routers import studio as web_studio_router
from story_audiobook.web.service import WebServiceError

from _web_e2e_support import running_web_server


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return thread


def _http_request(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=15)
    req_headers: dict[str, str] = {"Host": f"127.0.0.1:{server.server_port}"}
    if headers:
        req_headers.update(headers)
    try:
        conn.request(method, path, body=body, headers=req_headers)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def _seed_project_with_audio(lib_dir: Path, pid: str, mp3_bytes: bytes) -> Path:
    pdir = lib_dir / pid
    src = lib_dir / f"{pid}.txt"
    src.write_text("Chapter one body.", encoding="utf-8")
    with Project(pdir, create=True) as proj:
        proj.set_setting("project_title", "Transport Audio Book")
        proj.append_volume(src, [DraftChapter("Chương 1", "Chapter one body.")])
        mp3_path = proj.audio_path(1, TARGET)
        mp3_path.parent.mkdir(parents=True, exist_ok=True)
        mp3_path.write_bytes(mp3_bytes)
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (1,?,'fp-1',1)",
                (TARGET,),
            )
    return pdir


def test_fastapi_app_structure_and_new_static_assets_allowlist(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """WebServer hosts a genuine FastAPI app with no docs/openapi exposure and allows React/Tailwind assets."""
    svc = WebService(tmp_path / "lib", machine=_FakeMachine(), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=tmp_path / "lib", port=0, service=svc)
    assert isinstance(server.app, FastAPI)
    assert not hasattr(web_http_server, "StoryAudiobookRequestHandler")
    assert web_static_router.STATIC_ASSETS.get("studio-react.js") == "text/javascript; charset=utf-8"
    assert web_static_router.STATIC_ASSETS.get("tailwind.css") == "text/css; charset=utf-8"

    fake_assets = tmp_path / "static"
    fake_assets.mkdir()
    (fake_assets / "index.html").write_text(
        '<!doctype html><meta name="csrf-token" content="{{CSRF_TOKEN}}">',
        encoding="utf-8",
    )
    (fake_assets / "studio-react.js").write_text("window.__STUDIO_REACT__ = true;\n", encoding="utf-8")
    (fake_assets / "tailwind.css").write_text(".studio-shell { display: grid; }\n", encoding="utf-8")
    monkeypatch.setattr(web_static_router, "ASSETS_DIR", fake_assets)

    _start_server(server)
    try:
        st_docs, _, _ = _http_request(server, "GET", "/docs")
        st_openapi, _, _ = _http_request(server, "GET", "/openapi.json")
        assert st_docs == 404
        assert st_openapi == 404

        st_js, h_js, body_js = _http_request(server, "GET", "/assets/studio-react.js")
        assert st_js == 200
        assert "javascript" in h_js["content-type"]
        assert b"__STUDIO_REACT__" in body_js

        st_css, h_css, body_css = _http_request(server, "GET", "/assets/tailwind.css")
        assert st_css == 200
        assert "text/css" in h_css["content-type"]
        assert b".studio-shell" in body_css

        st_head, h_head, body_head = _http_request(server, "HEAD", "/assets/studio-react.js")
        assert st_head == 200
        assert body_head == b""
        assert int(h_head["content-length"]) == len(body_js)
    finally:
        server.shutdown()
        server.server_close()


def test_parallel_blocking_requests_do_not_starve_each_other(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two blocking route handlers execute concurrently in AnyIO's threadpool without stalling the event loop."""
    svc = WebService(tmp_path / "lib", machine=_FakeMachine(), which_fn=lambda _: "ffmpeg")
    first_entered = threading.Event()
    release_first = threading.Event()
    orig_get_status = svc.get_status

    def slow_status() -> dict[str, Any]:
        first_entered.set()
        release_first.wait(timeout=10.0)
        return orig_get_status()

    monkeypatch.setattr(svc, "get_status", slow_status)
    server = create_server(library_dir=tmp_path / "lib", port=0, service=svc)
    _start_server(server)
    try:
        first_result: list[int] = []

        def call_slow() -> None:
            st, _, _ = _http_request(server, "GET", "/api/status")
            first_result.append(st)

        t = threading.Thread(target=call_slow, daemon=True)
        t.start()
        assert first_entered.wait(timeout=5.0)

        # While /api/status is blocked inside the worker thread, /api/projects must respond promptly.
        started = time.monotonic()
        st_fast, _, raw_fast = _http_request(server, "GET", "/api/projects")
        elapsed = time.monotonic() - started
        assert st_fast == 200
        assert json.loads(raw_fast.decode("utf-8")) == {"projects": []}
        assert elapsed < 3.0

        release_first.set()
        t.join(timeout=5.0)
        assert first_result == [200]
    finally:
        release_first.set()
        server.shutdown()
        server.server_close()


def test_audio_range_stream_disconnect_cancels_and_releases_reader_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Abrupt client disconnect mid-stream cancels Range streaming and releases the project reader lock."""
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    svc = WebService(lib_dir, machine=_FakeMachine(), which_fn=lambda _: "ffmpeg")
    pid = "bo-disconnect-stream"
    payload = b"ID3" + (b"X" * (256 * 1024))
    pdir = _seed_project_with_audio(lib_dir, pid, payload)

    chunk_sent = threading.Event()
    allow_second_chunk = threading.Event()
    orig_iter = web_responses._iter_file_slice  # pyright: ignore[reportPrivateUsage]

    def paced_iter(handle: Any, offset: int, length: int) -> Iterator[bytes]:
        it = orig_iter(handle, offset, length)
        first = next(it)
        yield first
        chunk_sent.set()
        allow_second_chunk.wait(timeout=10.0)
        yield from it

    monkeypatch.setattr(web_responses, "_iter_file_slice", paced_iter)
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        auth = {"X-CSRF-Token": server.csrf_token, "Origin": server.url}

        # HEAD must return full Content-Length with empty body and release the reader lock immediately.
        st_head, h_head, body_head = _http_request(server, "HEAD", f"/api/projects/{pid}/chapters/1/audio")
        assert st_head == 200
        assert body_head == b""
        assert int(h_head["content-length"]) == len(payload)
        assert h_head["accept-ranges"] == "bytes"

        # Open raw TCP socket, request Range stream, read headers + first chunk, then drop TCP abruptly.
        raw_sock = socket.create_connection(("127.0.0.1", server.server_port), timeout=5.0)
        try:
            req = (
                f"GET /api/projects/{pid}/chapters/1/audio HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                f"Range: bytes=0-{len(payload) - 1}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            raw_sock.sendall(req)
            assert chunk_sent.wait(timeout=5.0)
            received = raw_sock.recv(4096)
            assert b"206 Partial Content" in received

            # While stream is active, DELETE must return 409 project_busy.
            st_busy, _, raw_busy = _http_request(server, "DELETE", f"/api/projects/{pid}", headers=auth)
            assert st_busy == 409
            assert json.loads(raw_busy.decode("utf-8"))["code"] == "project_busy"
        finally:
            raw_sock.close()

        # Unblock worker read; disconnect handler cancels remaining chunks and closes the reader lease.
        allow_second_chunk.set()
        deadline = time.monotonic() + 5.0
        deleted = False
        while time.monotonic() < deadline:
            st_del, _, raw_del = _http_request(server, "DELETE", f"/api/projects/{pid}", headers=auth)
            if st_del == 200:
                assert json.loads(raw_del.decode("utf-8"))["deleted"] is True
                deleted = True
                break
            time.sleep(0.05)
        assert deleted, "Reader lock was not released after client disconnect"
        assert not pdir.exists()
    finally:
        allow_second_chunk.set()
        server.shutdown()
        server.server_close()


def test_per_server_csrf_isolation_and_cli_port_zero_startup(tmp_path: Path) -> None:
    """Two servers have distinct CSRF tokens and CLI `--port 0` binds an ephemeral loopback port."""
    svc1 = WebService(tmp_path / "lib1", machine=_FakeMachine(), which_fn=lambda _: "ffmpeg")
    svc2 = WebService(tmp_path / "lib2", machine=_FakeMachine(), which_fn=lambda _: "ffmpeg")
    s1 = create_server(library_dir=tmp_path / "lib1", port=0, service=svc1)
    s2 = create_server(library_dir=tmp_path / "lib2", port=0, service=svc2)
    assert s1.csrf_token != s2.csrf_token
    assert s1.server_port > 0 and s2.server_port > 0 and s1.server_port != s2.server_port

    _start_server(s1)
    _start_server(s2)
    try:
        st_cross, _, raw_cross = _http_request(
            s1,
            "POST",
            "/api/settings",
            body=b"{}",
            headers={"X-CSRF-Token": s2.csrf_token, "Origin": s1.url},
        )
        assert st_cross == 403
        assert json.loads(raw_cross.decode("utf-8"))["code"] == "invalid_csrf_token"
    finally:
        s1.shutdown()
        s1.server_close()
        s2.shutdown()
        s2.server_close()

    # Real CLI subprocess smoke check with --port 0
    cli_lib = tmp_path / "cli-lib"
    cli_lib.mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-m", "story_audiobook.web", "--port", "0", "--library", str(cli_lib)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        assert proc.stdout is not None
        url_line = ""
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if not line and proc.poll() is not None:
                break
            if "http://127.0.0.1:" in line:
                url_line = line.strip()
                break
        assert "http://127.0.0.1:" in url_line, f"CLI did not print bound URL; got {url_line!r}"
        port = int(url_line.rsplit(":", 1)[1])
        assert port > 0
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request("GET", "/api/status", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            assert resp.status == 200
            resp.read()
        finally:
            conn.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@dataclass(frozen=True)
class _FakePreviewStream:
    data: bytes | None
    file_path: Path | None
    content_type: str


def test_studio_routes_compat_factory_and_parse_alias(tmp_path: Path) -> None:
    """Old-path studio_routes re-exports canonical factory/parser and preserves all 8 injected callbacks."""
    assert studio_routes.__all__ == ["build_studio_router", "parse_optional_query_language"]
    assert studio_routes.build_studio_router is web_studio_router.build_studio_router
    assert studio_routes.parse_optional_query_language is web_studio_router.parse_optional_query_language
    assert set(web_pkg.__all__) >= {
        "WebServer",
        "WebService",
        "WebStudioController",
        "create_app",
        "create_server",
    }
    assert callable(create_app)

    # parse_optional_query_language alias semantics
    assert studio_routes.parse_optional_query_language({}) is None
    assert studio_routes.parse_optional_query_language({"language": ["  "]}) is None
    assert studio_routes.parse_optional_query_language({"language": ["original"]}) == "original"
    assert studio_routes.parse_optional_query_language({"edition": ["en"]}) == "en"
    with pytest.raises(WebServiceError):
        studio_routes.parse_optional_query_language({"language": ["original"]}, allow_original=False)

    preview_file = tmp_path / "preview.mp3"
    preview_file.write_bytes(b"MP3FILE")

    class _FakeStudioController:
        def list_project_runs(self, project_id: str) -> dict[str, Any]:
            return {"project_id": project_id, "runs": [1, 2]}

        def select_project_run(
            self,
            project_id: str,
            run_number: int,
            *,
            volume_id: int | None,
            use_saved_volume: bool,
        ) -> dict[str, Any]:
            return {
                "project_id": project_id,
                "selected_run": run_number,
                "volume_id": volume_id,
                "use_saved_volume": use_saved_volume,
            }

        def resolve_global_voice_preview_stream(self, token: str) -> _FakePreviewStream:
            if token == "bytes_preview_0001":
                return _FakePreviewStream(data=b"RIFFdemo", file_path=None, content_type="audio/wav")
            return _FakePreviewStream(data=None, file_path=preview_file, content_type="audio/mpeg")

    calls: dict[str, int] = {
        "mutation_guard": 0,
        "preview_guard": 0,
        "read_json_body": 0,
        "json_response": 0,
        "serve_audio_bytes": 0,
        "serve_audio_file": 0,
        "decode_path_segment": 0,
    }

    def fake_mutation_guard(request: Request) -> None:
        calls["mutation_guard"] += 1
        if request.headers.get("x-test-auth") != "ok":
            raise WebServiceError("auth required", status=403, code="test_auth_required")

    def fake_preview_guard(request: Request) -> None:
        calls["preview_guard"] += 1
        if request.headers.get("x-test-preview") != "same":
            raise WebServiceError("preview blocked", status=403, code="test_preview_blocked")

    async def fake_read_json_body(request: Request) -> dict[str, Any]:
        calls["read_json_body"] += 1
        raw = await request.body()
        return dict(json.loads(raw.decode("utf-8"))) if raw else {}

    def fake_json_response(status: int, payload: dict[str, Any]) -> Response:
        calls["json_response"] += 1
        return Response(
            content=json.dumps(payload).encode("utf-8"),
            status_code=int(status),
            media_type="application/json",
            headers={"X-Test-Json-Builder": "custom"},
        )

    def fake_serve_audio_bytes(_request: Request, data: bytes, content_type: str) -> Response:
        calls["serve_audio_bytes"] += 1
        return Response(
            content=data,
            status_code=200,
            media_type=content_type,
            headers={"X-Test-Audio-Source": "bytes"},
        )

    async def fake_serve_audio_file(
        _request: Request,
        path: Path,
        download_name: str,
        content_type: str,
    ) -> Response:
        calls["serve_audio_file"] += 1
        return Response(
            content=path.read_bytes(),
            status_code=200,
            media_type=content_type,
            headers={"X-Test-Audio-Source": "file", "X-Test-Filename": download_name},
        )

    def fake_decode_path_segment(_request: Request, value: str) -> str:
        calls["decode_path_segment"] += 1
        return value.replace("__SLASH__", "/")

    app = FastAPI()

    async def _handle_err(_request: Request, exc: Exception) -> Response:
        assert isinstance(exc, WebServiceError)
        return Response(
            content=json.dumps({"error": exc.message, "code": exc.code}).encode("utf-8"),
            status_code=exc.status,
            media_type="application/json",
        )

    app.add_exception_handler(WebServiceError, _handle_err)
    app.include_router(
        studio_routes.build_studio_router(
            controller=cast(WebStudioController, _FakeStudioController()),
            require_mutation_guards=fake_mutation_guard,
            require_same_origin_preview=fake_preview_guard,
            read_json_body=fake_read_json_body,
            json_response=fake_json_response,
            serve_audio_bytes=fake_serve_audio_bytes,
            serve_audio_file=fake_serve_audio_file,
            decode_path_segment=fake_decode_path_segment,
        )
    )

    server = create_server(library_dir=tmp_path / "lib", port=0)
    server.app = app
    with running_web_server(server):
        st_runs, h_runs, body_runs = _http_request(server, "GET", "/api/projects/book__SLASH__1/runs")
        assert st_runs == 200
        assert h_runs["x-test-json-builder"] == "custom"
        assert json.loads(body_runs.decode("utf-8")) == {"project_id": "book/1", "runs": [1, 2]}

        st_denied, _, body_denied = _http_request(
            server,
            "POST",
            "/api/projects/book__SLASH__1/runs/select",
            body=b'{"run_number": 3}',
        )
        assert st_denied == 403
        assert json.loads(body_denied.decode("utf-8"))["code"] == "test_auth_required"

        st_sel, h_sel, body_sel = _http_request(
            server,
            "POST",
            "/api/projects/book__SLASH__1/runs/select",
            headers={"X-Test-Auth": "ok"},
            body=b'{"run_number": 3, "volume_id": 2}',
        )
        assert st_sel == 200
        assert h_sel["x-test-json-builder"] == "custom"
        assert json.loads(body_sel.decode("utf-8")) == {
            "project_id": "book/1",
            "selected_run": 3,
            "volume_id": 2,
            "use_saved_volume": False,
        }

        st_prev_denied, _, body_prev_denied = _http_request(
            server,
            "GET",
            "/api/tts/voices/preview/bytes_preview_0001",
        )
        assert st_prev_denied == 403
        assert json.loads(body_prev_denied.decode("utf-8"))["code"] == "test_preview_blocked"

        st_bytes, h_bytes, body_bytes = _http_request(
            server,
            "GET",
            "/api/tts/voices/preview/bytes_preview_0001",
            headers={"X-Test-Preview": "same"},
        )
        assert st_bytes == 200
        assert h_bytes["x-test-audio-source"] == "bytes"
        assert body_bytes == b"RIFFdemo"

        st_file, h_file, body_file = _http_request(
            server,
            "GET",
            "/api/tts/voices/preview/file_preview_00002",
            headers={"X-Test-Preview": "same"},
        )
        assert st_file == 200
        assert h_file["x-test-audio-source"] == "file"
        assert h_file["x-test-filename"] == "preview.mp3"
        assert body_file == b"MP3FILE"

    assert all(count >= 1 for count in calls.values()), calls
