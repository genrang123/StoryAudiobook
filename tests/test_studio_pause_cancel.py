"""Focused deterministic tests for fast Studio AI pause/cancel, uncertainty safety, and parallel receipts."""

from __future__ import annotations

from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
from time import monotonic, sleep
from typing import Any

import pytest

from story_audiobook.chat import chat_client as chat_module
from story_audiobook.chat.chat_client import (
    ChatClient,
    ChatConfig,
    ChatError,
    _InterruptibleRead,  # pyright: ignore[reportPrivateUsage]
    is_clean_cancel,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.web import WebServer, WebService, create_server
from test_phase_rerun import (
    _create_two_volume_project,  # pyright: ignore[reportPrivateUsage]
    _http,  # pyright: ignore[reportPrivateUsage]
    _ready_machine,  # pyright: ignore[reportPrivateUsage]
    _start_server,  # pyright: ignore[reportPrivateUsage]
)


def _wait_until(predicate: Callable[[], bool], *, timeout: float = 5.0) -> None:
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        if predicate():
            return
        sleep(0.01)
    raise AssertionError("Timed out waiting for condition")


def _envelope(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        {
            "choices": [
                {
                    "message": {"content": json.dumps(payload, ensure_ascii=False)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        },
        ensure_ascii=False,
    ).encode("utf-8")


def _make_prescan_response(user_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "new_or_updated_characters": [],
        "chapter_povs": [
            {
                "chapter": ch["id"],
                "pov_type": "third_person",
                "pov_character_id": None,
            }
            for ch in user_payload["chapters"]
        ],
    }


def _make_script_response(user_payload: dict[str, Any]) -> dict[str, Any]:
    sentences = user_payload["sentences"]
    return {
        "segments": [
            {
                "first": 1,
                "last": len(sentences),
                "type": "narration",
                "speaker_id": "n",
            }
        ],
        "temp_entities": [],
        "facts": [],
        "aliases": [],
        "pauses": [],
    }


class _LoopbackAI:
    def __init__(
        self,
        handler_fn: Callable[[BaseHTTPRequestHandler, dict[str, Any]], tuple[int, bytes] | None],
    ) -> None:
        self._handler_fn = handler_fn

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                del format, args
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                req_json = json.loads(raw.decode("utf-8"))
                user_payload = json.loads(req_json["messages"][1]["content"])
                reply = handler_fn(self, user_payload)
                if reply is None:
                    return
                status, body = reply
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}/v1"

    def __enter__(self) -> _LoopbackAI:
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3.0)


def _create_multi_chapter_project(
    lib_dir: Path,
    name: str,
    chapter_texts: list[tuple[str, str]],
    *,
    endpoint: str,
    concurrency: int = 2,
) -> Path:
    root = lib_dir / name
    epub = lib_dir.parent / f"{name}.epub"
    epub.write_bytes(b"EPUB-FIXTURE")
    with Project(root, create=True) as proj:
        proj.import_book(epub, [DraftChapter(title, text) for title, text in chapter_texts])
        proj.set_setting("project_title", name)
        proj.set_setting("target_language", "vi")
        proj.set_setting("base_url", endpoint)
        proj.set_setting("model", "pause-model")
        proj.set_setting("chapter_concurrency", str(concurrency))
        proj.allow_endpoint(endpoint)
    return root


def _noop_set_secret(_account: str, _value: object) -> None:
    return


def _start_web_service(
    tmp_path: Path,
    lib_dir: Path,
    *,
    endpoint: str,
    chat_factory: Callable[..., Any] | None = None,
) -> tuple[WebService, WebServer, threading.Thread]:
    machine = _ready_machine(tmp_path, endpoint=endpoint, model="pause-model")
    svc = WebService(
        lib_dir,
        machine=machine,
        which_fn=lambda _: "ffmpeg",
        chat_factory=chat_factory,
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    return svc, server, thread


def _wait_job_settled(server: WebServer, project_id: str, *, timeout: float = 5.0) -> tuple[dict[str, Any], list[str]]:
    statuses: list[str] = []
    last: dict[str, Any] = {}
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        st, body = _http(server, "GET", f"/api/projects/{project_id}/job")
        assert st == 200
        job = body["job"]
        last = job
        if not statuses or statuses[-1] != job["status"]:
            statuses.append(job["status"])
        if not job["active"]:
            return last, statuses
        sleep(0.01)
    raise AssertionError(f"Job did not settle within {timeout}s; last={last}")


def test_studio_pause_interrupts_held_loopback_ai_quickly_and_requires_explicit_retry(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    received = threading.Event()
    release_stall = threading.Event()
    stall_first = True
    requests: list[str] = []
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        nonlocal stall_first
        kind = "prescan" if "chapters" in payload else "script"
        with lock:
            requests.append(kind)
            should_stall = stall_first
            stall_first = False
        if should_stall:
            received.set()
            release_stall.wait(4.0)
            return 503, b""
        if kind == "prescan":
            return 200, _envelope(_make_prescan_response(payload))
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle) as ai:
        root = _create_two_volume_project(lib, "pause-held")
        with Project(root, create=False) as proj:
            proj.set_setting("base_url", ai.url)
            proj.set_setting("model", "pause-model")
            proj.allow_endpoint(ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-held"
        try:
            st, started = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze", "volume_id": 1}, auth=True
            )
            assert st == 202
            assert received.wait(5.0)

            t0 = monotonic()
            st_pause, pause_body = _http(
                server,
                "POST",
                ep + "/pause",
                body={"job_id": started["job_id"], "expected_run_number": 1, "volume_id": 1},
                auth=True,
            )
            ack_ms = (monotonic() - t0) * 1000
            assert st_pause == 200, pause_body

            final_job, _statuses = _wait_job_settled(server, "pause-held", timeout=3.0)
            settled_ms = (monotonic() - t0) * 1000

            assert ack_ms < 1000
            assert settled_ms < 1500, f"Pause waited too long for held AI: {settled_ms:.0f}ms"
            assert final_job["status"] == "uncertain"
            assert final_job["uncertain"] is True
            assert final_job["active"] is False
            assert requests == ["prescan"]
            assert svc._jobs["pause-held"].chat_client is None  # pyright: ignore[reportPrivateUsage]

            st_det, detail = _http(server, "GET", ep + "?volume_id=1")
            assert st_det == 200
            assert detail["phases"][0]["state"] == "uncertain"

            # Never auto-resend without explicit retry_token.
            st_block, block_body = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze", "volume_id": 1}, auth=True
            )
            assert st_block == 409
            assert block_body["code"] == "uncertain_confirmation_required"
            retry_token = block_body["details"]["retry_token"]
            assert retry_token
            assert requests == ["prescan"]

            # Explicit retry with retry_token succeeds and completes phase 1.
            release_stall.set()
            st_retry, _ = _http(
                server,
                "POST",
                ep + "/run",
                body={
                    "mode": "single",
                    "phase": "analyze",
                    "volume_id": 1,
                    "retry_token": retry_token,
                },
                auth=True,
            )
            assert st_retry == 202
            done_job, _ = _wait_job_settled(server, "pause-held", timeout=5.0)
            assert done_job["status"] == "completed"
            assert done_job["uncertain"] is False
            st_after, detail_after = _http(server, "GET", ep + "?volume_id=1")
            assert st_after == 200
            assert detail_after["phases"][0]["state"] == "done"
            assert requests == ["prescan", "prescan", "script"]
        finally:
            release_stall.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_studio_pause_clean_unsent_cancellation_lands_paused_without_error_or_uncertain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    connect_entered = threading.Event()

    def failing_connect(_self: ChatClient, _conn: Any, _hosts: tuple[str, ...]) -> Any:
        connect_entered.set()
        raise ConnectionRefusedError("simulated offline endpoint")

    monkeypatch.setattr(ChatClient, "_connect", failing_connect)
    monkeypatch.setattr(chat_module, "_CONNECTION_RETRY_DELAY", 4.0)

    url = "http://127.0.0.1:19999/v1"
    root = _create_multi_chapter_project(lib, "pause-unsent", [("Ch 1", "Alice waited.")], endpoint=url)
    svc, server, thread = _start_web_service(tmp_path, lib, endpoint=url)
    ep = "/api/projects/pause-unsent"
    try:
        st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
        assert st == 202
        assert connect_entered.wait(5.0)

        t0 = monotonic()
        st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
        assert st_pause == 200
        final_job, _ = _wait_job_settled(server, "pause-unsent", timeout=3.0)
        settled_ms = (monotonic() - t0) * 1000

        assert settled_ms < 1000, f"Unsent retry-wait pause took {settled_ms:.0f}ms"
        assert final_job["status"] == "paused"
        assert final_job["uncertain"] is False
        assert final_job["error"] == ""
        assert svc._jobs["pause-unsent"].chat_client is None  # pyright: ignore[reportPrivateUsage]

        _, detail = _http(server, "GET", ep)
        assert detail["phases"][0]["state"] == "pending"
        assert detail["phases"][0]["can_run"] is True
        assert not (root / "chat-errors.jsonl").exists()
        with Project(root, create=False) as proj:
            assert proj.db.execute("SELECT COUNT(*) FROM work WHERE state='uncertain'").fetchone()[0] == 0
            assert proj.db.execute("SELECT COUNT(*) FROM work WHERE state='failed'").fetchone()[0] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)
        svc.close()


def test_studio_pause_bind_after_pause_and_cancel_invoked_outside_locks(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    url = "http://127.0.0.1:19998/v1"
    _create_multi_chapter_project(lib, "pause-bind-race", [("Ch 1", "Alice waited.")], endpoint=url)

    factory_entered = threading.Event()
    allow_factory_return = threading.Event()
    cancel_called = threading.Event()
    complete_calls = 0
    cancel_count = 0
    svc_ref: list[WebService] = []

    class _TrackedClient:
        def __init__(self, config: ChatConfig) -> None:
            self.config = config

        def cancel(self) -> None:
            nonlocal cancel_count
            cancel_count += 1
            # Reading project job re-acquires WebService._lock; would deadlock if cancel ran under locks.
            job_info = svc_ref[0].get_project_job("pause-bind-race")
            assert job_info["job"]["status"] == "pausing"
            cancel_called.set()

        def complete(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            nonlocal complete_calls
            complete_calls += 1
            raise AssertionError("complete() must not run after bind-after-pause cancellation")

    def factory(cfg: ChatConfig, _secret: str | None, _on_usage: Any) -> Any:
        factory_entered.set()
        assert allow_factory_return.wait(5.0)
        return _TrackedClient(cfg)

    svc, server, thread = _start_web_service(tmp_path, lib, endpoint=url, chat_factory=factory)
    svc_ref.append(svc)
    ep = "/api/projects/pause-bind-race"
    try:
        st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
        assert st == 202
        assert factory_entered.wait(5.0)

        st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
        assert st_pause == 200
        # Second pause while pausing must remain idempotent.
        st_pause2, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
        assert st_pause2 == 200

        allow_factory_return.set()
        final_job, _ = _wait_job_settled(server, "pause-bind-race", timeout=5.0)

        assert cancel_called.wait(2.0)
        assert cancel_count == 1
        assert complete_calls == 0
        assert final_job["status"] == "paused"
        assert final_job["uncertain"] is False
        assert final_job["error"] == ""
        assert svc._jobs["pause-bind-race"].chat_client is None  # pyright: ignore[reportPrivateUsage]
    finally:
        allow_factory_return.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)
        svc.close()


def test_studio_pause_with_injected_client_without_cancel_stays_cooperative(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    url = "http://127.0.0.1:19997/v1"
    _create_multi_chapter_project(lib, "pause-no-cancel", [("Ch 1", "Alice waited.")], endpoint=url)

    in_call = threading.Event()
    release_call = threading.Event()
    calls: list[str] = []

    class _NoCancelClient:
        def __init__(self, config: ChatConfig) -> None:
            self.config = config

        def complete(self, _instruction: str, payload: dict[str, Any], _schema: Any = None, *, kind: str) -> dict[str, Any]:
            calls.append(kind)
            if kind == "prescan":
                in_call.set()
                release_call.wait(5.0)
                return _make_prescan_response(payload)
            raise AssertionError("No subsequent paid request should start after cooperative pause")

    def _no_cancel_factory(cfg: ChatConfig, _secret: str | None, _usage: Any) -> Any:
        return _NoCancelClient(cfg)

    svc, server, thread = _start_web_service(
        tmp_path, lib, endpoint=url, chat_factory=_no_cancel_factory
    )
    ep = "/api/projects/pause-no-cancel"
    try:
        st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
        assert st == 202
        assert in_call.wait(5.0)

        st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
        assert st_pause == 200
        release_call.set()

        final_job, _ = _wait_job_settled(server, "pause-no-cancel", timeout=5.0)
        assert final_job["status"] == "paused"
        assert final_job["uncertain"] is False
        assert final_job["error"] == ""
        assert calls == ["prescan"]
        assert svc._jobs["pause-no-cancel"].chat_client is None  # pyright: ignore[reportPrivateUsage]
    finally:
        release_call.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)
        svc.close()


def test_studio_pause_completed_prescan_preserves_paid_work_and_resumes_without_resending(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    prescan_sending = threading.Event()
    release_prescan = threading.Event()
    requests: list[str] = []
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        kind = "prescan" if "chapters" in payload else "script"
        with lock:
            requests.append(kind)
        if kind == "prescan":
            prescan_sending.set()
            release_prescan.wait(5.0)
            return 200, _envelope(_make_prescan_response(payload))
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle) as ai:
        _create_multi_chapter_project(lib, "pause-preserve", [("Ch 1", "Alice waited.")], endpoint=ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-preserve"
        try:
            st, _started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            assert prescan_sending.wait(5.0)
            # Mark pause_event directly (simulating a pause racing right as the 200 OK response arrives).
            svc._jobs["pause-preserve"].pause_event.set()  # pyright: ignore[reportPrivateUsage]
            release_prescan.set()

            final_job, _ = _wait_job_settled(server, "pause-preserve", timeout=5.0)
            assert final_job["status"] == "paused"
            assert final_job["uncertain"] is False
            assert requests == ["prescan"]

            # Resuming reuses the saved prescan (0 duplicate prescan call) and runs only chapter script.
            st_resume, _ = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st_resume == 202
            done_job, _ = _wait_job_settled(server, "pause-preserve", timeout=5.0)
            assert done_job["status"] == "completed"
            assert requests == ["prescan", "script"]
        finally:
            release_prescan.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_studio_pause_parallel_chapters_preserves_completed_receipt_and_uncertain_without_extra_requests(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    ch1_held = threading.Event()
    ch2_served = threading.Event()
    release_ch1 = threading.Event()
    stall_ch1 = True
    requests: list[tuple[str, str]] = []
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        nonlocal stall_ch1
        if "chapters" in payload:
            with lock:
                requests.append(("prescan", "vol1"))
            return 200, _envelope(_make_prescan_response(payload))
        title = str(payload["chapter"])
        with lock:
            requests.append(("script", title))
            should_stall = title == "Ch 1" and stall_ch1
            if should_stall:
                stall_ch1 = False
        if should_stall:
            ch1_held.set()
            release_ch1.wait(4.0)
            return 503, b""
        if title == "Ch 2":
            ch2_served.set()
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle) as ai:
        root = _create_multi_chapter_project(
            lib,
            "pause-parallel-mixed",
            [("Ch 1", "First chapter."), ("Ch 2", "Second chapter.")],
            endpoint=ai.url,
            concurrency=2,
        )
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-parallel-mixed"
        try:
            st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            assert ch1_held.wait(5.0)
            assert ch2_served.wait(5.0)

            # Wait until Ch 2 has persisted its completed receipt before pausing Ch 1.
            def _ch2_persisted() -> bool:
                with svc._readonly_project("pause-parallel-mixed", root) as ro:  # pyright: ignore[reportPrivateUsage]
                    row = ro.db.execute(
                        "SELECT state FROM script_chunks WHERE chapter=2 AND unit=-2"
                    ).fetchone()
                    return row is not None and row[0] == "done"

            _wait_until(_ch2_persisted, timeout=5.0)

            t0 = monotonic()
            st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
            assert st_pause == 200
            final_job, _ = _wait_job_settled(server, "pause-parallel-mixed", timeout=3.0)
            settled_ms = (monotonic() - t0) * 1000

            assert settled_ms < 1500, f"Parallel pause waited too long: {settled_ms:.0f}ms"
            assert final_job["status"] == "uncertain"
            assert final_job["uncertain"] is True

            # Only Ch 1 is uncertain; Ch 2's completed receipt is preserved.
            st_block, block_body = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            assert st_block == 409
            assert block_body["code"] == "uncertain_confirmation_required"
            uncertain_chapters = [item["chapter_id"] for item in block_body["details"]["items"]]
            assert uncertain_chapters == [1]
            retry_token = block_body["details"]["retry_token"]

            # Resume with retry_token: Ch 1 retried, Ch 2 reused (0 new calls!).
            release_ch1.set()
            before_count = len(requests)
            st_resume, _ = _http(
                server,
                "POST",
                ep + "/run",
                body={"mode": "single", "phase": "analyze", "retry_token": retry_token},
                auth=True,
            )
            assert st_resume == 202
            done_job, _ = _wait_job_settled(server, "pause-parallel-mixed", timeout=5.0)
            assert done_job["status"] == "completed"
            resumed_requests = requests[before_count:]
            assert resumed_requests == [("script", "Ch 1")]
        finally:
            release_ch1.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_studio_pause_parallel_reconcile_preserves_script_receipt_and_blocks_chapter3(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    both_held = threading.Barrier(3, timeout=5.0)
    release_all = threading.Event()
    stall_round = True
    requests: list[tuple[str, str]] = []
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        if "chapters" in payload:
            with lock:
                requests.append(("prescan", "vol1"))
            return 200, _envelope(_make_prescan_response(payload))
        title = str(payload["chapter"])
        if "source_text" in payload:
            with lock:
                requests.append(("reconcile", title))
                should_stall = stall_round
            if should_stall:
                both_held.wait()
                release_all.wait(4.0)
                return 503, b""
            return 200, _envelope(
                {
                    "mappings": [
                        {
                            "temp_id": "TEMP_BOB",
                            "action": "fallback",
                            "speaker_id": "m",
                            "canonical_name": None,
                            "gender": "male",
                            "aliases": [],
                            "evidence": [{"quote": "Bob spoke."}],
                        }
                    ]
                }
            )
        with lock:
            requests.append(("script", title))
            should_stall = title == "Ch 1" and stall_round
        if should_stall:
            both_held.wait()
            release_all.wait(4.0)
            return 503, b""
        if title == "Ch 2":
            return 200, _envelope(
                {
                    "segments": [
                        {
                            "first": 1,
                            "last": len(payload["sentences"]),
                            "type": "dialogue",
                            "speaker_id": "TEMP_BOB",
                        }
                    ],
                    "temp_entities": [
                        {
                            "temp_id": "TEMP_BOB",
                            "description": "Bob",
                            "sample_context": "Bob spoke.",
                            "gender": "male",
                            "canonical_name": "",
                        }
                    ],
                    "facts": [],
                    "aliases": [],
                    "pauses": [],
                }
            )
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle) as ai:
        _create_multi_chapter_project(
            lib,
            "pause-parallel-rec",
            [("Ch 1", "First chapter."), ("Ch 2", "Bob spoke."), ("Ch 3", "Third chapter.")],
            endpoint=ai.url,
            concurrency=2,
        )
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-parallel-rec"
        try:
            st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            # Wait until Ch 1 is held in script AND Ch 2 already saved script and is held in reconcile.
            both_held.wait()

            t0 = monotonic()
            st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
            assert st_pause == 200
            final_job, _ = _wait_job_settled(server, "pause-parallel-rec", timeout=3.0)
            settled_ms = (monotonic() - t0) * 1000

            assert settled_ms < 1500, f"Parallel reconcile pause took {settled_ms:.0f}ms"
            assert final_job["status"] == "uncertain"
            assert ("script", "Ch 3") not in requests

            st_block, block_body = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            assert st_block == 409
            assert block_body["code"] == "uncertain_confirmation_required"
            uncertain_pairs = sorted(
                (item["chapter_id"], item["kind"]) for item in block_body["details"]["items"]
            )
            assert uncertain_pairs == [(1, "script"), (2, "reconcile")]

            # Resume: Ch 2 MUST reuse its paid script receipt (0 second Ch 2 script call) and only run reconcile.
            stall_round = False
            release_all.set()
            before_count = len(requests)
            st_resume, _ = _http(
                server,
                "POST",
                ep + "/run",
                body={
                    "mode": "single",
                    "phase": "analyze",
                    "retry_token": block_body["details"]["retry_token"],
                },
                auth=True,
            )
            assert st_resume == 202
            done_job, _ = _wait_job_settled(server, "pause-parallel-rec", timeout=5.0)
            assert done_job["status"] == "completed"
            resumed_requests = sorted(requests[before_count:])
            assert resumed_requests == [("reconcile", "Ch 2"), ("script", "Ch 1"), ("script", "Ch 3")]
        finally:
            release_all.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_studio_pause_parallel_both_held_preserves_both_uncertain_receipts(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    both_held = threading.Barrier(3, timeout=5.0)
    release_all = threading.Event()
    requests: list[tuple[str, str]] = []
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        if "chapters" in payload:
            with lock:
                requests.append(("prescan", "vol1"))
            return 200, _envelope(_make_prescan_response(payload))
        title = str(payload["chapter"])
        with lock:
            requests.append(("script", title))
        both_held.wait()
        release_all.wait(4.0)
        return 503, b""

    with _LoopbackAI(handle) as ai:
        _create_multi_chapter_project(
            lib,
            "pause-parallel-both",
            [("Ch 1", "First."), ("Ch 2", "Second."), ("Ch 3", "Third.")],
            endpoint=ai.url,
            concurrency=2,
        )
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-parallel-both"
        try:
            st, started = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            both_held.wait()

            t0 = monotonic()
            st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
            assert st_pause == 200
            final_job, _ = _wait_job_settled(server, "pause-parallel-both", timeout=3.0)
            settled_ms = (monotonic() - t0) * 1000

            assert settled_ms < 1500, f"Parallel both-held pause took {settled_ms:.0f}ms"
            assert final_job["status"] == "uncertain"
            assert ("script", "Ch 3") not in requests

            st_block, block_body = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            assert st_block == 409
            assert block_body["code"] == "uncertain_confirmation_required"
            assert sorted(item["chapter_id"] for item in block_body["details"]["items"]) == [1, 2]
        finally:
            release_all.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_studio_pause_independent_jobs_only_cancels_target_project(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    a_held = threading.Event()
    release_a = threading.Event()
    b_entered = threading.Event()
    release_b = threading.Event()

    def handle_a(_handler: BaseHTTPRequestHandler, _payload: dict[str, Any]) -> tuple[int, bytes]:
        a_held.set()
        release_a.wait(4.0)
        return 503, b""

    def handle_b(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        if "chapters" in payload:
            b_entered.set()
            release_b.wait(5.0)
            return 200, _envelope(_make_prescan_response(payload))
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle_a) as ai_a, _LoopbackAI(handle_b) as ai_b:
        _create_multi_chapter_project(lib, "proj-a", [("Ch 1", "Alpha.")], endpoint=ai_a.url)
        _create_multi_chapter_project(lib, "proj-b", [("Ch 1", "Beta.")], endpoint=ai_b.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai_a.url)
        try:
            st_a, start_a = _http(
                server, "POST", "/api/projects/proj-a/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            st_b, _start_b = _http(
                server, "POST", "/api/projects/proj-b/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            assert st_a == 202 and st_b == 202
            assert a_held.wait(5.0)
            assert b_entered.wait(5.0)

            t0 = monotonic()
            st_pause, _ = _http(
                server, "POST", "/api/projects/proj-a/pause", body={"job_id": start_a["job_id"]}, auth=True
            )
            assert st_pause == 200
            job_a, _ = _wait_job_settled(server, "proj-a", timeout=3.0)
            assert (monotonic() - t0) * 1000 < 1500
            assert job_a["status"] == "uncertain"

            # Project B must still be running and finish cleanly when released.
            _, job_b_mid = _http(server, "GET", "/api/projects/proj-b/job")
            assert job_b_mid["job"]["active"] is True
            release_b.set()
            job_b, _ = _wait_job_settled(server, "proj-b", timeout=5.0)
            assert job_b["status"] == "completed"
        finally:
            release_a.set()
            release_b.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_web_service_close_cancels_inflight_ai_and_releases_project_lock_quickly(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    held = threading.Event()
    release = threading.Event()

    def handle(_handler: BaseHTTPRequestHandler, _payload: dict[str, Any]) -> tuple[int, bytes]:
        held.set()
        release.wait(4.0)
        return 503, b""

    with _LoopbackAI(handle) as ai:
        root = _create_multi_chapter_project(lib, "pause-shutdown", [("Ch 1", "Shutdown test.")], endpoint=ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        try:
            st, _ = _http(
                server, "POST", "/api/projects/pause-shutdown/run", body={"mode": "single", "phase": "analyze"}, auth=True
            )
            assert st == 202
            assert held.wait(5.0)

            worker_thread = svc._jobs["pause-shutdown"].thread  # pyright: ignore[reportPrivateUsage]
            assert worker_thread is not None

            t0 = monotonic()
            svc.close(wait_seconds=5.0)
            elapsed_ms = (monotonic() - t0) * 1000

            assert elapsed_ms < 1500, f"Service shutdown waited for held AI: {elapsed_ms:.0f}ms"
            assert not worker_thread.is_alive()
            assert svc._jobs["pause-shutdown"].chat_client is None  # pyright: ignore[reportPrivateUsage]

            # Project lock must be cleanly released and durable uncertain receipt preserved on disk.
            with Project(root, create=False) as reopened:
                rows = reopened.db.execute("SELECT kind, state FROM work WHERE state='uncertain'").fetchall()
                assert rows == [("prescan", "uncertain")]
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)


def test_unrelated_http_error_unchanged_and_no_client_leak(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    lib.mkdir()

    def handle(_handler: BaseHTTPRequestHandler, _payload: dict[str, Any]) -> tuple[int, bytes]:
        return 500, b'{"error":"server exploded"}'

    with _LoopbackAI(handle) as ai:
        root = _create_multi_chapter_project(lib, "clean-error", [("Ch 1", "Error test.")], endpoint=ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/clean-error"
        try:
            st, _ = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            final_job, _ = _wait_job_settled(server, "clean-error", timeout=5.0)
            assert final_job["status"] == "error"
            assert final_job["uncertain"] is False
            assert "500" in final_job["error"]
            assert svc._jobs["clean-error"].chat_client is None  # pyright: ignore[reportPrivateUsage]
            assert (root / "chat-errors.jsonl").is_file()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_staged_rerun_unsent_cancel_preserves_prior_usable_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib = tmp_path / "library"
    lib.mkdir()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        if "chapters" in payload:
            return 200, _envelope(_make_prescan_response(payload))
        return 200, _envelope(_make_script_response(payload))

    with _LoopbackAI(handle) as ai:
        root = _create_multi_chapter_project(lib, "rerun-unsent", [("Ch 1", "Original text.")], endpoint=ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/rerun-unsent"
        try:
            # First complete Phase 1 cleanly.
            st, _ = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            done_job, _ = _wait_job_settled(server, "rerun-unsent", timeout=5.0)
            assert done_job["status"] == "completed"
            with Project(root, create=False) as proj:
                before_spans = [(s.id, s.start, s.end, s.speaker_id) for s in proj.spans(1)]
                assert before_spans

            # Now simulate unsent connect retry stall during rerun=True and pause immediately.
            connect_entered = threading.Event()

            def failing_connect(_self: ChatClient, _conn: Any, _hosts: tuple[str, ...]) -> Any:
                connect_entered.set()
                raise ConnectionRefusedError("offline")

            monkeypatch.setattr(ChatClient, "_connect", failing_connect)
            monkeypatch.setattr(chat_module, "_CONNECTION_RETRY_DELAY", 4.0)

            st_rerun, started = _http(
                server,
                "POST",
                ep + "/run",
                body={"mode": "single", "phase": "analyze", "rerun": True},
                auth=True,
            )
            assert st_rerun == 202
            assert connect_entered.wait(5.0)

            st_pause, _ = _http(server, "POST", ep + "/pause", body={"job_id": started["job_id"]}, auth=True)
            assert st_pause == 200
            paused_job, _ = _wait_job_settled(server, "rerun-unsent", timeout=3.0)
            assert paused_job["status"] == "paused"
            assert paused_job["uncertain"] is False
            assert paused_job["error"] == ""

            _, detail = _http(server, "GET", ep)
            assert detail["phases"][0]["state"] == "done"
            with Project(root, create=False) as proj:
                after_spans = [(s.id, s.start, s.end, s.speaker_id) for s in proj.spans(1)]
                assert after_spans == before_spans
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()


def test_chat_client_clean_cancel_vs_sent_cancel_and_eof_and_decode_race(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) Pre-dispatch cancel -> uncertain=False, cancelled=True, is_clean_cancel=True
    client_pre = ChatClient(ChatConfig("http://127.0.0.1:8080/v1", "m"))
    client_pre.cancel()
    with pytest.raises(ChatError) as pre_err:
        client_pre.complete("Analyze", {"k": "v"}, kind="analyze")
    assert pre_err.value.uncertain is False
    assert pre_err.value.cancelled is True
    assert is_clean_cancel(pre_err.value) is True

    # 2) Shutdown-induced EOF (recv_into returns 0 while cancelled) -> uncertain=True, NOT clean cancel
    class _EofTransport:
        def gettimeout(self) -> float:
            return 10.0

        def settimeout(self, _timeout: float | None) -> None:
            return

        def recv_into(self, _buf: bytearray) -> int:
            self.cancelled.set()
            return 0

        cancelled: threading.Event

    class _EofSock(_InterruptibleRead, _EofTransport):
        pass

    sock = _EofSock()
    sock.cancelled = threading.Event()
    with pytest.raises(ChatError) as eof_err:
        sock.recv_into(bytearray(16))
    assert eof_err.value.uncertain is True
    assert eof_err.value.cancelled is True
    assert is_clean_cancel(eof_err.value) is False

    # 3) Cancel racing after full 200 OK body already read -> decodes & returns paid payload
    body = _envelope({"ok": True})
    client_race = ChatClient(ChatConfig("http://127.0.0.1:8080/v1", "m", streaming=False))

    class _FakeHeaders:
        def get_content_type(self) -> str:
            return "application/json"

    class _FakeResponse:
        status = 200
        headers = _FakeHeaders()

        def __enter__(self) -> _FakeResponse:
            return self

        def __exit__(self, *_args: object) -> None:
            return

        def getheader(self, _name: str) -> None:
            return None

        def read(self, _limit: int) -> bytes:
            # Cancel arrives right as full body completes reading.
            client_race.cancel()
            return body

    class _FakeConn:
        def request(self, *_args: Any, **_kwargs: Any) -> None:
            return

        def getresponse(self) -> _FakeResponse:
            return _FakeResponse()

        def close(self) -> None:
            return

    monkeypatch.setattr(client_race, "_open_connection", lambda: (_FakeConn(), "/v1/chat/completions"))
    assert client_race.complete("Probe", {"k": "v"}, {"type": "object", "required": ["ok"]}, kind="probe") == {
        "ok": True
    }
    # And any subsequent call on the cancelled client immediately fails cleanly without sending.
    with pytest.raises(ChatError) as next_err:
        client_race.complete("Probe", {"k": "v"}, {"type": "object", "required": ["ok"]}, kind="probe")
    assert is_clean_cancel(next_err.value) is True


def test_chat_client_tls_handshake_stall_is_interruptible() -> None:
    # Accept TCP on loopback and stay silent during TLS handshake; cancel must interrupt quickly as unsent.
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    accepted = threading.Event()
    release = threading.Event()
    peer_sockets: list[socket.socket] = []

    def accept_silent() -> None:
        try:
            conn, _ = listener.accept()
            peer_sockets.append(conn)
            accepted.set()
            release.wait(4.0)
        except OSError:
            pass

    t = threading.Thread(target=accept_silent, daemon=True)
    t.start()
    client = ChatClient(ChatConfig(f"https://127.0.0.1:{port}/v1", "m"))
    result_err: list[BaseException] = []

    def call_client() -> None:
        try:
            client.complete("Analyze", {"k": "v"}, kind="analyze")
        except BaseException as exc:  # noqa: BLE001
            result_err.append(exc)

    worker = threading.Thread(target=call_client, daemon=True)
    try:
        worker.start()
        assert accepted.wait(3.0)
        t0 = monotonic()
        client.cancel()
        worker.join(timeout=2.0)
        elapsed_ms = (monotonic() - t0) * 1000
        assert not worker.is_alive()
        assert elapsed_ms < 1000, f"TLS handshake cancel took {elapsed_ms:.0f}ms"
        assert len(result_err) == 1
        assert is_clean_cancel(result_err[0]) is True
    finally:
        release.set()
        for s in peer_sockets:
            s.close()
        listener.close()
        t.join(timeout=2.0)


def test_studio_pause_interrupts_phase2_translate_and_phase3_ai_voices_quickly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from story_audiobook.speech.local_tts import Voice

    lib = tmp_path / "library"
    lib.mkdir()
    translate_held = threading.Event()
    release_translate = threading.Event()
    voice_held = threading.Event()
    release_voice = threading.Event()
    stall_translate = True
    stall_voice = True
    lock = threading.Lock()

    def handle(_handler: BaseHTTPRequestHandler, payload: dict[str, Any]) -> tuple[int, bytes]:
        nonlocal stall_translate, stall_voice
        if "chapters" in payload:
            return 200, _envelope(_make_prescan_response(payload))
        if "segments" in payload:
            with lock:
                should_stall = stall_translate
                stall_translate = False
            if should_stall:
                translate_held.set()
                release_translate.wait(4.0)
                return 503, b""
            return 200, _envelope(
                {
                    "translations": [
                        {"id": seg["id"], "text_vi": "Bản dịch tiếng Việt."} for seg in payload["segments"]
                    ]
                }
            )
        if "roles" in payload:
            with lock:
                should_stall = stall_voice
                stall_voice = False
            if should_stall:
                voice_held.set()
                release_voice.wait(4.0)
                return 503, b""
            voices = list(payload["voices"])
            return 200, _envelope(
                {
                    "assignments": [
                        {"role": role, "voice": voices[idx % len(voices)]}
                        for idx, role in enumerate(payload["roles"])
                    ]
                }
            )
        return 200, _envelope(_make_script_response(payload))

    catalog = [Voice("v-narrator", "Narrator", "vi"), Voice("v-char", "Character", "vi")]

    def _fake_catalog(*_args: Any, **_kwargs: Any) -> list[Voice]:
        return catalog

    monkeypatch.setattr("story_audiobook.pipeline.workflow.fast_voice_catalog", _fake_catalog)
    monkeypatch.setattr("story_audiobook.web.service.fast_voice_catalog", _fake_catalog)

    with _LoopbackAI(handle) as ai:
        _create_multi_chapter_project(lib, "pause-p2-p3", [("Ch 1", "Alice waited.")], endpoint=ai.url)
        svc, server, thread = _start_web_service(tmp_path, lib, endpoint=ai.url)
        ep = "/api/projects/pause-p2-p3"
        try:
            # Complete Phase 1 first.
            st, _ = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "analyze"}, auth=True)
            assert st == 202
            assert _wait_job_settled(server, "pause-p2-p3", timeout=5.0)[0]["status"] == "completed"

            # Phase 2 (translate) held -> fast pause -> uncertain -> explicit retry completes.
            st_t, start_t = _http(server, "POST", ep + "/run", body={"mode": "single", "phase": "translate"}, auth=True)
            assert st_t == 202
            assert translate_held.wait(5.0)
            t0 = monotonic()
            st_pt, _ = _http(server, "POST", ep + "/pause", body={"job_id": start_t["job_id"]}, auth=True)
            assert st_pt == 200
            job_t, _ = _wait_job_settled(server, "pause-p2-p3", timeout=3.0)
            assert (monotonic() - t0) * 1000 < 1500
            assert job_t["status"] == "uncertain"
            st_bt, bt_body = _http(
                server, "POST", ep + "/run", body={"mode": "single", "phase": "translate"}, auth=True
            )
            assert st_bt == 409 and bt_body["code"] == "uncertain_confirmation_required"
            release_translate.set()
            st_rt, _ = _http(
                server,
                "POST",
                ep + "/run",
                body={"mode": "single", "phase": "translate", "retry_token": bt_body["details"]["retry_token"]},
                auth=True,
            )
            assert st_rt == 202
            assert _wait_job_settled(server, "pause-p2-p3", timeout=5.0)[0]["status"] == "completed"

            # Phase 3 (assign_voices with AI) held -> fast pause -> uncertain -> explicit retry completes.
            st_v, start_v = _http(
                server,
                "POST",
                ep + "/run",
                body={"mode": "single", "phase": "assign_voices", "voice_strategy": "ai"},
                auth=True,
            )
            assert st_v == 202
            assert voice_held.wait(5.0)
            t1 = monotonic()
            st_pv, _ = _http(server, "POST", ep + "/pause", body={"job_id": start_v["job_id"]}, auth=True)
            assert st_pv == 200
            job_v, _ = _wait_job_settled(server, "pause-p2-p3", timeout=3.0)
            assert (monotonic() - t1) * 1000 < 1500
            assert job_v["status"] == "uncertain"
            st_bv, bv_body = _http(
                server,
                "POST",
                ep + "/run",
                body={"mode": "single", "phase": "assign_voices", "voice_strategy": "ai"},
                auth=True,
            )
            assert st_bv == 409 and bv_body["code"] == "uncertain_confirmation_required"
            release_voice.set()
            st_rv, _ = _http(
                server,
                "POST",
                ep + "/run",
                body={
                    "mode": "single",
                    "phase": "assign_voices",
                    "voice_strategy": "ai",
                    "retry_token": bv_body["details"]["retry_token"],
                },
                auth=True,
            )
            assert st_rv == 202
            assert _wait_job_settled(server, "pause-p2-p3", timeout=5.0)[0]["status"] == "completed"
        finally:
            release_translate.set()
            release_voice.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3.0)
            svc.close()

