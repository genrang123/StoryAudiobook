"""Focused HTTP, metadata, concurrency, and pipeline contract tests for project rename and chapter inclusion."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote

import pytest

from story_audiobook.chat.chat_client import ChatConfig
from story_audiobook.pipeline import backend
from story_audiobook.pipeline.workflow import (
    TARGET,
    analyze_book,
    assign_book_voices,
    merge_export,
    synthesize_chapters,
    translate_book,
    voice_roles,
)
from story_audiobook.projects import project_runs, volume_prescan, volume_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, resolve_id, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.config import installed_tts, resolve_tts_config


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _ready_machine(tmp_path: Path) -> _FakeMachine:
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    return _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "fixture-model",
            "quick/mode": "prompt",
            "tts/engine": "kokoro",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(model_dir),
            "tts/profiles/kokoro/device": "cpu",
        }
    )


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | dict[str, Any] | list[Any] | str | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    payload: bytes | None
    if isinstance(body, (dict, list)):
        payload = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    elif isinstance(body, str):
        payload = body.encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    else:
        payload = body
    if headers:
        req_headers.update(headers)
    host, port = server.server_address[0], int(server.server_address[1])
    conn = HTTPConnection(str(host), port, timeout=10)
    try:
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _wait_for(predicate: Callable[[], bool], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for condition")


def _make_dir_link(link_path: Path, target_dir: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        create_junction = getattr(_winapi, "CreateJunction", None)
        if callable(create_junction):
            create_junction(str(target_dir), str(link_path))
            return
    link_path.symlink_to(target_dir, target_is_directory=True)


def _seed_analyzed_translated_chapter(
    project: Project,
    chapter_id: int,
    *,
    speaker_role: str = "narrator",
    character_id: int | None = None,
    translation_text: str = "Bản dịch chương.",
    edited: bool = False,
    with_audio: bool = False,
    audio_fp: str = "fp-audio",
) -> int:
    chapter = next(c for c in project.chapters() if c.id == chapter_id)
    text = chapter.text
    with project.script_transaction():
        project.apply_analysis(
            chapter.id,
            0,
            len(text),
            [AnalysisSpan(0, len(text), speaker_role, f"id:{character_id}" if character_id else "")],
            [],
            {},
        )
        span = project.spans(chapter.id)[0]
        if speaker_role == "narrator":
            project.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (span.id,),
            )
        elif character_id is not None:
            pub = project.db.execute("SELECT public_id FROM characters WHERE id=?", (character_id,)).fetchone()[0]
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=?, character=? WHERE id=?",
                (pub, character_id, span.id),
            )
        project.db.execute(
            "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
            (chapter.id, "analyze", "", "done"),
        )
        if edited:
            project.set_translation(span.id, TARGET, translation_text)
        else:
            project.save_generated(chapter.id, TARGET, {span.id: translation_text})
        project.db.execute(
            "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
            (chapter.id, "translate", TARGET, "done"),
        )
        if with_audio:
            mp3_path = project.audio_path(chapter.id, TARGET)
            mp3_path.parent.mkdir(parents=True, exist_ok=True)
            mp3_path.write_bytes(b"ID3" + f"ch-{chapter.id}".encode("ascii") * 64)
            project.db.execute(
                "INSERT OR REPLACE INTO audio VALUES (?,?,?,1)",
                (chapter.id, TARGET, audio_fp),
            )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (chapter.id, "audio", TARGET, "done"),
            )
    return span.id


def _write_merged_export(
    project: Project,
    chapter_ids: list[int],
    *,
    scope: str,
    version: str = TARGET,
) -> Path:
    filename = "toan-bo.mp3" if scope == "all" else f"tap-{int(scope):04d}.mp3"
    merged_path = project.audio_path(chapter_ids[0], version).with_name(filename)
    merged_path.parent.mkdir(parents=True, exist_ok=True)
    merged_path.write_bytes(b"ID3" + f"merged-{scope}".encode("ascii") * 128)
    st = merged_path.stat()
    receipt_chapters: list[list[Any]] = []
    for cid in chapter_ids:
        row = project.db.execute(
            "SELECT fingerprint FROM audio WHERE chapter=? AND version=?",
            (cid, version),
        ).fetchone()
        assert row is not None
        receipt_chapters.append([cid, row[0]])
    project.set_setting(
        f"audio_export:{version}:{scope}",
        json.dumps({"chapters": receipt_chapters, "file": [st.st_size, st.st_mtime_ns]}),
    )
    return merged_path


# ======================================================================
# 1. PATCH /api/projects/{id} — HTTP guards, validation, global title across runs
# ======================================================================


def test_patch_project_rename_http_guards_validation_and_lost_update(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "project.db").write_bytes(b"not-a-real-db")

    src = tmp_path / "book.txt"
    src.write_text("Chapter one body.", encoding="utf-8")

    proj_dir = lib_dir / "bo-rename-guards"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Tên Ban Đầu")
        proj.import_book(src, [DraftChapter("Chương 1", "Chapter one body.", True)])

    _make_dir_link(lib_dir / "link-outside", outside)

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Unsupported PATCH paths -> 405
        for bad_path in (
            "/api/projects",
            "/api/projects/import",
            "/api/settings",
            f"/api/projects/{proj_dir.name}/run",
            f"/api/projects/{proj_dir.name}/chapters/1",
        ):
            st, _, raw = _http(server, "PATCH", bad_path, body={"title": "X"}, auth=True)
            assert st == 405, f"Expected 405 on PATCH {bad_path}, got {st}: {raw!r}"
            assert json.loads(raw)["code"] == "method_not_allowed"

        # Mutation guards: missing CSRF, wrong CSRF, wrong Origin, wrong Referer, cross-site, wrong Host
        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"Origin": server.url},
        )
        assert st == 403

        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"X-CSRF-Token": "wrong", "Origin": server.url},
        )
        assert st == 403

        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"X-CSRF-Token": server.csrf_token, "Origin": "http://evil.example:80"},
        )
        assert st == 403

        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"X-CSRF-Token": server.csrf_token, "Origin": server.url, "Referer": "http://127.0.0.1:1/x"},
        )
        assert st == 403

        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"X-CSRF-Token": server.csrf_token, "Origin": server.url, "Sec-Fetch-Site": "cross-site"},
        )
        assert st == 403

        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "X"},
            headers={"X-CSRF-Token": server.csrf_token, "Origin": server.url, "Host": "127.0.0.1:1"},
        )
        assert st == 403

        # Invalid JSON / non-object JSON
        st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_dir.name}", body="{bad", auth=True)
        assert st == 400 and json.loads(raw)["code"] == "invalid_json"

        st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_dir.name}", body=["not-obj"], auth=True)
        assert st == 400 and json.loads(raw)["code"] == "invalid_json"

        # Invalid title types / empty / whitespace / control chars / >160 chars
        for bad_body in (
            {},
            {"title": None},
            {"title": 123},
            {"title": True},
            {"title": ""},
            {"title": "   \t  "},
            {"title": "Dòng 1\nDòng 2"},
            {"title": "Có\x00NUL"},
            {"title": "A" * 161},
        ):
            st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_dir.name}", body=bad_body, auth=True)
            assert st == 400, f"Expected 400 for {bad_body!r}, got {st}: {raw!r}"
            assert json.loads(raw)["code"] == "invalid_title"

        # Invalid expected_title type
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "Tên Mới", "expected_title": 123},
            auth=True,
        )
        assert st == 400 and json.loads(raw)["code"] == "invalid_expected_title"

        # Invalid project_id / symlink / missing project
        for bad_id in ("..", ".hidden", "a%2Fb", "a%5Cb"):
            st, _, raw = _http(server, "PATCH", f"/api/projects/{bad_id}", body={"title": "Tên"}, auth=True)
            assert st == 400 and json.loads(raw)["code"] == "invalid_project_id"

        st, _, raw = _http(server, "PATCH", "/api/projects/link-outside", body={"title": "Tên"}, auth=True)
        assert st == 403 and json.loads(raw)["code"] == "forbidden_project"

        st, _, raw = _http(server, "PATCH", "/api/projects/missing-id", body={"title": "Tên"}, auth=True)
        assert st == 404 and json.loads(raw)["code"] == "project_not_found"

        # Stale no-op MUST reject with 409 (not silently 200!)
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "Tên Ban Đầu", "expected_title": "Tên Khác Cũ"},
            auth=True,
        )
        assert st == 409
        err = json.loads(raw)
        assert err["code"] == "stale_title"
        assert err["details"]["current_title"] == "Tên Ban Đầu"

        # Valid no-op with matching expected_title succeeds 200
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "  Tên Ban Đầu  ", "expected_title": "Tên Ban Đầu"},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {"id": proj_dir.name, "title": "Tên Ban Đầu"}

        # Trim + 160-char boundary succeeds
        max_title = "T" * 160
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": f"  {max_title}  ", "expected_title": "Tên Ban Đầu"},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {"id": proj_dir.name, "title": max_title}

        # Subsequent stale rename with previous title rejected 409
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}",
            body={"title": "Tên Khác", "expected_title": "Tên Ban Đầu"},
            auth=True,
        )
        assert st == 409 and json.loads(raw)["code"] == "stale_title"
    finally:
        server.shutdown()
        server.server_close()


def test_patch_project_rename_global_across_runs_export_legacy_and_nonselected(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src_a = tmp_path / "book_a.txt"
    src_a.write_text("Alpha chapter text.", encoding="utf-8")
    src_b = tmp_path / "book_b.txt"
    src_b.write_text("Beta chapter text.", encoding="utf-8")

    # Project A: 2 runs, with merged audio in run 2, and distinct old per-run settings titles
    proj_a = lib_dir / "bo-alpha"
    with Project(proj_a, create=True) as pa:
        pa.set_setting("project_title", "Alpha Run 1 Cũ")
        pa.import_book(src_a, [DraftChapter("Chương 1", "Alpha chapter text.", True)])
        project_runs.new_run(pa)
        pa.set_setting("project_title", "Alpha Run 2 Cũ")
        ch_a2 = pa.chapters()[0].id
        _seed_analyzed_translated_chapter(pa, ch_a2, with_audio=True, audio_fp="fp-a2")
        _write_merged_export(pa, [ch_a2], scope="1")
        run1_db_bytes_before = (proj_a / "project.db").read_bytes()

    # Project B: legacy project WITHOUT .project-runs/catalog.sqlite3 (read-only GET must not create it!)
    proj_b = lib_dir / "bo-legacy"
    with Project(proj_b, create=True) as pb:
        pb.set_setting("project_title", "Legacy Title")
        pb.import_book(src_b, [DraftChapter("Chương 1", "Beta chapter text.", True)])
    # Remove .project-runs to simulate a legacy project never touched by catalog.sqlite3
    runs_dir_b = proj_b / ".project-runs"
    if runs_dir_b.exists():
        import shutil

        shutil.rmtree(runs_dir_b)
    assert not runs_dir_b.exists()

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Read-only GET on legacy project B must NOT create .project-runs and must return fallback title
        st, _, raw = _http(server, "GET", "/api/projects")
        assert st == 200
        by_id = {item["id"]: item for item in json.loads(raw)["projects"]}
        assert by_id[proj_b.name]["title"] == "Legacy Title"
        assert not runs_dir_b.exists()

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_b.name}")
        assert st == 200
        assert json.loads(raw)["title"] == "Legacy Title"
        assert not runs_dir_b.exists()

        # Rename Project A while on Run 2 -> global canonical title, NO fan-out to historical run 1 DB
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_a.name}",
            body={"title": "  Alpha Toàn Cục  "},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {"id": proj_a.name, "title": "Alpha Toàn Cục"}

        # Stable project ID/folder path and historical run 1 project.db completely untouched (no partial fan-out)
        assert proj_a.is_dir()
        assert (proj_a / "project.db").read_bytes() == run1_db_bytes_before

        # Consistent across list, detail, settings, and merged audio export filename
        st, _, raw = _http(server, "GET", "/api/projects")
        assert st == 200
        by_id = {item["id"]: item for item in json.loads(raw)["projects"]}
        assert by_id[proj_a.name]["title"] == "Alpha Toàn Cục"

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_a.name}")
        assert st == 200
        assert json.loads(raw)["title"] == "Alpha Toàn Cục"
        assert json.loads(raw)["active_run_number"] == 2

        st, _, raw = _http(server, "GET", f"/api/settings?project_id={proj_a.name}")
        assert st == 200
        assert json.loads(raw)["project"]["title"] == "Alpha Toàn Cục"

        st, hdrs, _ = _http(server, "GET", f"/api/projects/{proj_a.name}/audio/merged?volume_id=1&download=1")
        assert st == 200
        cd = unquote(hdrs.get("content-disposition", ""))
        assert "Alpha Toàn Cục-tap-0001.mp3" in cd

        # Switch back to historical Run 1 -> title MUST remain "Alpha Toàn Cục"!
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{proj_a.name}/runs/select",
            body={"run_number": 1},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw)["active_run_number"] == 1
        assert json.loads(raw)["detail"]["title"] == "Alpha Toàn Cục"

        st, _, raw = _http(server, "GET", "/api/projects")
        assert st == 200
        assert {item["id"]: item["title"] for item in json.loads(raw)["projects"]}[proj_a.name] == "Alpha Toàn Cục"

        # Create future Run 3 -> title MUST STILL remain "Alpha Toàn Cục"!
        with Project(proj_a, create=False) as pa:
            project_runs.new_run(pa)
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_a.name}")
        assert st == 200
        detail_r3 = json.loads(raw)
        assert detail_r3["active_run_number"] == 3
        assert detail_r3["title"] == "Alpha Toàn Cục"

        # Rename non-selected legacy project B -> succeeds and leaves project A untouched
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_b.name}",
            body={"title": "Legacy Đã Đổi Tên", "expected_title": "Legacy Title"},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {"id": proj_b.name, "title": "Legacy Đã Đổi Tên"}

        st, _, raw = _http(server, "GET", "/api/projects")
        titles = {item["id"]: item["title"] for item in json.loads(raw)["projects"]}
        assert titles[proj_b.name] == "Legacy Đã Đổi Tên"
        assert titles[proj_a.name] == "Alpha Toàn Cục"

        # Existing DELETE /api/projects/{id} reports the globally renamed title
        st, _, raw = _http(server, "DELETE", f"/api/projects/{proj_b.name}", auth=True)
        assert st == 200
        del_payload = json.loads(raw)
        assert del_payload["deleted"] is True
        assert del_payload["title"] == "Legacy Đã Đổi Tên"
    finally:
        server.shutdown()
        server.server_close()


def test_patch_project_and_chapter_respect_interprocess_lock_and_inflight_job_per_project(
    tmp_path: Path,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src = tmp_path / "book.txt"
    src.write_text("Chapter text.", encoding="utf-8")

    proj_a = lib_dir / "bo-busy"
    proj_b = lib_dir / "bo-idle"
    with Project(proj_a, create=True) as pa:
        pa.set_setting("project_title", "Busy Book")
        pa.import_book(src, [DraftChapter("Ch 1", "Chapter text.", True), DraftChapter("Ch 2", "More text.", True)])
        pa.allow_endpoint("http://127.0.0.1:18080/v1")
        ch_a1 = pa.chapters()[0].id
    with Project(proj_b, create=True) as pb:
        pb.set_setting("project_title", "Idle Book")
        pb.import_book(src, [DraftChapter("Ch 1", "Chapter text.", True)])
        ch_b1 = pb.chapters()[0].id

    started = threading.Event()
    release = threading.Event()

    def slow_analyze(*args: Any, **kwargs: Any) -> None:
        started.set()
        release.wait(timeout=5.0)

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
        analyze_fn=slow_analyze,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # 1) Open interprocess lock on proj_b blocks rename and inclusion with 409 project_locked
        with Project(proj_b, create=False):
            st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_b.name}", body={"title": "Blocked"}, auth=True)
            assert st == 409 and json.loads(raw)["code"] == "project_locked"

            st, _, raw = _http(
                server,
                "PATCH",
                f"/api/projects/{proj_b.name}/chapters/{ch_b1}/inclusion",
                body={"included": False, "expected_run_number": 1, "volume_id": 1},
                auth=True,
            )
            assert st == 409 and json.loads(raw)["code"] == "project_locked"

        # 2) In-flight job on proj_a blocks rename & chapter inclusion on proj_a (409 project_busy),
        #    while idle proj_b STILL succeeds!
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{proj_a.name}/run",
            body={"mode": "single", "phase": "analyze"},
            auth=True,
        )
        assert st == 202, raw
        assert started.wait(timeout=3.0)

        st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_a.name}", body={"title": "During Job"}, auth=True)
        assert st == 409 and json.loads(raw)["code"] == "project_busy"

        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_a.name}/chapters/{ch_a1}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st == 409 and json.loads(raw)["code"] == "project_busy"

        # Even a busy no-op must return 409 project_busy
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_a.name}/chapters/{ch_a1}/inclusion",
            body={"included": True, "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st == 409 and json.loads(raw)["code"] == "project_busy"

        # Idle project B succeeds while A is busy!
        st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_b.name}", body={"title": "Idle Renamed"}, auth=True)
        assert st == 200 and json.loads(raw) == {"id": proj_b.name, "title": "Idle Renamed"}

        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_b.name}/chapters/{ch_b1}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st == 200 and json.loads(raw)["included"] is False

        release.set()
        _wait_for(lambda: not svc.get_project_job(proj_a.name)["job"]["active"])

        # After job completes, proj_a mutations work
        st, _, raw = _http(server, "PATCH", f"/api/projects/{proj_a.name}", body={"title": "After Job"}, auth=True)
        assert st == 200 and json.loads(raw) == {"id": proj_a.name, "title": "After Job"}
    finally:
        release.set()
        server.shutdown()
        server.server_close()


# ======================================================================
# 2. PATCH /api/projects/{id}/chapters/{chapter_id}/inclusion — HTTP, scope/run isolation
# ======================================================================


def test_patch_chapter_inclusion_validation_stale_vs_noop_and_run_volume_isolation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src1 = tmp_path / "vol1.txt"
    src1.write_text("Vol 1 content", encoding="utf-8")
    src2 = tmp_path / "vol2.txt"
    src2.write_text("Vol 2 content", encoding="utf-8")

    proj_dir = lib_dir / "bo-scope"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Multi Volume Scope")
        v1 = proj.append_volume(
            src1,
            [DraftChapter("T1C1", "Vol 1 ch 1", True), DraftChapter("T1C2", "Vol 1 ch 2", True)],
        )
        v2 = proj.append_volume(
            src2,
            [DraftChapter("T2C1", "Vol 2 ch 1", True)],
        )
        # Create a second volume_run for volume 1 so run 1's chapters become INACTIVE volume_run chapters
        old_v1_ch = proj.chapters()[0].id
        volume_runs.new_run(proj, v1)
        # Now create project_run 2 so we test project_runs isolation too
        project_runs.new_run(proj)
        r2_chapters = proj.chapters()
        r2_v1_ch1 = next(c.id for c in r2_chapters if c.volume_id == v1 and c.title == "T1C1")
        r2_v2_ch1 = next(c.id for c in r2_chapters if c.volume_id == v2)
        # Also get an inactive volume_run chapter inside run 2
        volume_runs.new_run(proj, v1)
        r2_active_v1 = [c for c in proj.chapters() if c.volume_id == v1]
        active_v1_ch1 = r2_active_v1[0].id
        assert r2_v1_ch1 not in {c.id for c in r2_active_v1}

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        url = f"/api/projects/{proj_dir.name}/chapters/{active_v1_ch1}/inclusion"

        # Mutation guards
        st, _, _ = _http(
            server,
            "PATCH",
            url,
            body={"included": False, "expected_run_number": 2, "volume_id": v1},
            headers={"Origin": server.url},
        )
        assert st == 403

        # Invalid chapter_id in path -> 400
        for bad_ch in ("0", "abc", "-5"):
            st, _, raw = _http(
                server,
                "PATCH",
                f"/api/projects/{proj_dir.name}/chapters/{bad_ch}/inclusion",
                body={"included": False, "expected_run_number": 2, "volume_id": v1},
                auth=True,
            )
            assert st == 400 and json.loads(raw)["code"] == "invalid_chapter_id"

        # Strict body/type validation -> 400
        for bad_body in (
            {},
            {"included": 0, "expected_run_number": 2, "volume_id": v1},
            {"included": 1, "expected_run_number": 2, "volume_id": v1},
            {"included": "false", "expected_run_number": 2, "volume_id": v1},
            {"included": None, "expected_run_number": 2, "volume_id": v1},
            {"included": False, "volume_id": v1},
            {"included": False, "expected_run_number": 0, "volume_id": v1},
            {"included": False, "expected_run_number": True, "volume_id": v1},
            {"included": False, "expected_run_number": "2", "volume_id": v1},
            {"included": False, "expected_run_number": 2},
            {"included": False, "expected_run_number": 2, "volume_id": None},
            {"included": False, "expected_run_number": 2, "volume_id": "1"},
            {"included": False, "expected_run_number": 2, "volume_id": "all"},
            {"included": False, "expected_run_number": 2, "volume_id": True},
            {"included": False, "expected_run_number": 2, "volume_id": 0},
            {"included": False, "expected_run_number": 2, "volume_id": -1},
        ):
            st, _, raw = _http(server, "PATCH", url, body=bad_body, auth=True)
            assert st == 400, f"Expected 400 for {bad_body!r}, got {st}: {raw!r}"

        # Stale project run (expected_run_number=1 while active=2) -> 409 stale_run EVEN ON NO-OP (included=True)!
        st, _, raw = _http(
            server,
            "PATCH",
            url,
            body={"included": True, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 409 and json.loads(raw)["code"] == "stale_run"

        # Cross-volume / stale scope (chapter belongs to v1, caller passes v2) -> 409 stale_scope EVEN ON NO-OP!
        st, _, raw = _http(
            server,
            "PATCH",
            url,
            body={"included": True, "expected_run_number": 2, "volume_id": v2},
            auth=True,
        )
        assert st == 409
        err = json.loads(raw)
        assert err["code"] == "stale_scope"
        assert err["details"]["chapter_volume_id"] == v1
        assert err["details"]["expected_volume_id"] == v2

        # Inactive volume_run chapter id -> 404 chapter_not_found (never modifies inactive volume_run!)
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{r2_v1_ch1}/inclusion",
            body={"included": False, "expected_run_number": 2, "volume_id": v1},
            auth=True,
        )
        assert st == 404 and json.loads(raw)["code"] == "chapter_not_found"

        # Valid idempotent no-op (already included=True) -> 200
        st, _, raw = _http(
            server,
            "PATCH",
            url,
            body={"included": True, "expected_run_number": 2, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {
            "id": proj_dir.name,
            "chapter_id": active_v1_ch1,
            "included": True,
            "active_run_number": 2,
            "volume_id": v1,
        }

        # Skip chapter on Run 2 -> 200
        st, _, raw = _http(
            server,
            "PATCH",
            url,
            body={"included": False, "expected_run_number": 2, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {
            "id": proj_dir.name,
            "chapter_id": active_v1_ch1,
            "included": False,
            "active_run_number": 2,
            "volume_id": v1,
        }

        # Idempotent second skip -> 200
        st, _, raw = _http(
            server,
            "PATCH",
            url,
            body={"included": False, "expected_run_number": 2, "volume_id": v1},
            auth=True,
        )
        assert st == 200 and json.loads(raw)["included"] is False

        # Verify run isolation: Run 1 chapters & inactive volume_run chapters & Vol 2 chapter are ALL untouched!
        with closing(sqlite3.connect((proj_dir / "project.db").as_uri() + "?mode=ro", uri=True)) as db1:
            r1_rows = db1.execute("SELECT id, included FROM chapters").fetchall()
            assert all(bool(inc) for _, inc in r1_rows)
            assert any(cid == old_v1_ch for cid, _ in r1_rows)

        run2_db = project_runs.run_paths(proj_dir, 2)[0]
        with closing(sqlite3.connect(run2_db.as_uri() + "?mode=ro", uri=True)) as db2:
            inactive_inc = db2.execute("SELECT included FROM chapters WHERE id=?", (r2_v1_ch1,)).fetchone()[0]
            v2_inc = db2.execute("SELECT included FROM chapters WHERE id=?", (r2_v2_ch1,)).fetchone()[0]
            assert bool(inactive_inc) is True
            assert bool(v2_inc) is True
    finally:
        server.shutdown()
        server.server_close()


# ======================================================================
# 3. Planner counters, prereqs, roles, merged CURRENT contract, physical preservation,
#    last remaining chapter, and restore!
# ======================================================================


def test_chapter_skip_and_restore_contracts_planner_roles_merged_and_last_chapter(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src = tmp_path / "book.epub"
    src.write_bytes(b"fake epub bytes for prescan eligibility")

    proj_dir = lib_dir / "bo-contracts"
    machine = _ready_machine(tmp_path)
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    tts_cfg = resolve_tts_config(svc.machine, installed_tts, omni_voice_dir=svc.omni_voice_dir)
    tts_id = model_identity(tts_cfg)
    save_cached_voices(
        svc.voice_cache_path,
        tts_cfg,
        TARGET,
        [Voice("v_alice", "Alice Voice", "vi", ""), Voice("v_bob", "Bob Voice", "vi", "")],
    )

    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Contract Book")
        v1 = proj.append_volume(
            src,
            [
                DraftChapter("Chương 1", "Alice nói xin chào.", True),
                DraftChapter("Chương 2", "Bob trả lời ngay.", True),
            ],
        )
        ch1, ch2 = proj.chapters()
        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice")
            bob_pub = register_character(proj, "Bob")
            alice_id = proj.db.execute("SELECT id FROM characters WHERE public_id=?", (alice_pub,)).fetchone()[0]
            bob_id = proj.db.execute("SELECT id FROM characters WHERE public_id=?", (bob_pub,)).fetchone()[0]

        # Assign voice ONLY for Alice before seeding audio (not Bob yet -> Phase 3 is partial before skipping ch2!)
        alice_role = voice_role(proj, alice_pub)
        bob_role = voice_role(proj, bob_pub)
        proj.set_voice(TARGET, alice_role, tts_id, "v_alice", True)

        span1_id = _seed_analyzed_translated_chapter(
            proj,
            ch1.id,
            speaker_role="character",
            character_id=alice_id,
            translation_text="Alice nói xin chào nhé.",
            edited=True,
            with_audio=True,
            audio_fp="fp-ch1",
        )
        span2_id = _seed_analyzed_translated_chapter(
            proj,
            ch2.id,
            speaker_role="character",
            character_id=bob_id,
            translation_text="Bob trả lời ngay (bản sửa tay).",
            edited=True,
            with_audio=True,
            audio_fp="fp-ch2",
        )
        # Save a completed volume prescan referencing Alice in ch1 and Bob ONLY in ch2
        prescan_result = {
            "new_or_updated_characters": [
                {
                    "id": alice_pub,
                    "canonical_name": "Alice",
                    "aliases": [],
                    "gender": "female",
                    "traits": "",
                    "evidence": [{"chapter": ch1.id, "quote": "Alice nói xin chào."}],
                },
                {
                    "id": bob_pub,
                    "canonical_name": "Bob",
                    "aliases": [],
                    "gender": "male",
                    "traits": "",
                    "evidence": [{"chapter": ch2.id, "quote": "Bob trả lời ngay."}],
                },
            ],
            "chapter_povs": [
                {"chapter": ch1.id, "pov_type": "third_person", "pov_character_id": None},
                {"chapter": ch2.id, "pov_type": "third_person", "pov_character_id": None},
            ],
            "_cache": {"config": ["http://127.0.0.1:18080/v1", "fixture-model", "prompt"]},
        }
        with proj.script_transaction():
            proj.db.execute(
                "INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result) VALUES (1,1,'fp','done',?)",
                (json.dumps(prescan_result, ensure_ascii=False),),
            )

        # Write merged MP3 covering [ch1, ch2]
        merged_path = _write_merged_export(proj, [ch1.id, ch2.id], scope="1")
        ch2_mp3 = proj.audio_path(ch2.id, TARGET)
        ch2_mp3_bytes = ch2_mp3.read_bytes()
        merged_bytes = merged_path.read_bytes()

    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Initial state: both included, Bob unassigned -> assign_voices partial (1/2), merged available
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d0 = json.loads(raw)
        rev0 = d0["scope_revision"]
        phases0 = {p["id"]: p for p in d0["phases"]}
        assert d0["stats"]["included_chapters"] == 2
        assert d0["stats"]["omitted_chapters"] == 0
        assert phases0["analyze"]["state"] == "done" and phases0["analyze"]["done_units"] == 2
        assert phases0["assign_voices"]["state"] == "partial"
        assert phases0["assign_voices"]["done_units"] == 1 and phases0["assign_voices"]["total_units"] == 2
        assert d0["merged_audio"]["available"] is True
        assert phases0["merge_export"]["state"] == "done"

        # GET /voices shows both Alice and Bob in_scope
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}/voices")
        assert st == 200
        v0 = {r["role"]: r for r in json.loads(raw)["roles"]}
        assert v0[alice_role]["in_scope"] is True and v0[alice_role]["affected_chapter_ids"] == [ch1.id]
        assert v0[bob_role]["in_scope"] is True and v0[bob_role]["affected_chapter_ids"] == [ch2.id]

        # 1) Skip Chapter 2!
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{ch2.id}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        assert json.loads(raw) == {
            "id": proj_dir.name,
            "chapter_id": ch2.id,
            "included": False,
            "active_run_number": 1,
            "volume_id": v1,
        }

        # Physical files and manual edits MUST remain intact on disk and in DB!
        assert ch2_mp3.is_file() and ch2_mp3.read_bytes() == ch2_mp3_bytes
        assert merged_path.is_file() and merged_path.read_bytes() == merged_bytes
        with Project(proj_dir, create=False) as check_p:
            c2 = next(c for c in check_p.chapters() if c.id == ch2.id)
            assert c2.text == "Bob trả lời ngay."
            assert c2.included is False
            s2 = next(s for s in check_p.spans(ch2.id, TARGET) if s.id == span2_id)
            assert s2.translation == "Bob trả lời ngay (bản sửa tay)."

        # GET detail reflects updated counters, roles, prereqs, scope_revision, and merged CURRENT contract!
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d1 = json.loads(raw)
        assert d1["scope_revision"] != rev0
        assert d1["stats"]["included_chapters"] == 1
        assert d1["stats"]["omitted_chapters"] == 1
        phases1 = {p["id"]: p for p in d1["phases"]}
        assert phases1["analyze"]["done_units"] == 1 and phases1["analyze"]["total_units"] == 1
        assert phases1["translate"]["done_units"] == 1 and phases1["translate"]["total_units"] == 1
        # Bob was only in skipped ch2 -> assign_voices is NOW DONE (1/1)!
        assert phases1["assign_voices"]["state"] == "done"
        assert phases1["assign_voices"]["done_units"] == 1 and phases1["assign_voices"]["total_units"] == 1
        assert phases1["synthesize_audio"]["state"] == "done"
        # Old merged MP3 contained skipped ch2 -> MUST NOT be served as CURRENT!
        assert d1["merged_audio"]["available"] is False
        assert d1["merged_audio"]["stream_url"] is None
        assert phases1["merge_export"]["state"] == "pending" and phases1["merge_export"]["can_run"] is True

        # Merged audio endpoints MUST reject serving stale merged file containing skipped chapter!
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}/audio/merged?volume_id=1")
        assert st == 404 and json.loads(raw)["code"] == "merged_audio_not_available"
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}/audio/merged/timeline?volume_id=1")
        assert st == 404 and json.loads(raw)["code"] == "merged_audio_not_available"

        # Voices panel drops Bob from in_scope (even though prescan had Bob!)
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}/voices")
        assert st == 200
        v1_roles = {r["role"]: r for r in json.loads(raw)["roles"]}
        assert alice_role in v1_roles and v1_roles[alice_role]["in_scope"] is True
        assert bob_role not in v1_roles or v1_roles[bob_role]["in_scope"] is False

        # Stale scope_revision from before skip is rejected on POST /run
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{proj_dir.name}/run",
            body={"mode": "single", "phase": "merge_export", "expected_run_number": 1, "scope_revision": rev0},
            auth=True,
        )
        assert st == 409 and json.loads(raw)["code"] == "stale_revision"

        # 2) Skip the LAST remaining chapter (Chapter 1)!
        st, _, raw = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{ch1.id}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200 and json.loads(raw)["included"] is False

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d_empty = json.loads(raw)
        assert d_empty["stats"]["included_chapters"] == 0
        assert d_empty["stats"]["omitted_chapters"] == 2
        assert d_empty["merged_audio"]["available"] is False
        for phase in d_empty["phases"]:
            assert phase["state"] == "blocked"
            assert phase["can_run"] is False
            assert phase["done_units"] == 0 and phase["total_units"] == 0
            assert phase["blockers"][0]["code"] == "no_chapters"

        # Starting any run with 0 included chapters returns 400 no_chapters
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{proj_dir.name}/run",
            body={"mode": "continue", "expected_run_number": 1},
            auth=True,
        )
        assert st == 400 and json.loads(raw)["code"] == "no_chapters"

        # 3) Restore both chapters (re-include Ch1 and Ch2) -> ALL prior outputs & merged CURRENT restored!
        for cid in (ch1.id, ch2.id):
            st, _, raw = _http(
                server,
                "PATCH",
                f"/api/projects/{proj_dir.name}/chapters/{cid}/inclusion",
                body={"included": True, "expected_run_number": 1, "volume_id": v1},
                auth=True,
            )
            assert st == 200 and json.loads(raw)["included"] is True

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d_restored = json.loads(raw)
        assert d_restored["stats"]["included_chapters"] == 2
        assert d_restored["stats"]["omitted_chapters"] == 0
        assert d_restored["merged_audio"]["available"] is True
        phases_restored = {p["id"]: p for p in d_restored["phases"]}
        assert phases_restored["analyze"]["state"] == "done" and phases_restored["analyze"]["done_units"] == 2
        assert phases_restored["translate"]["state"] == "done" and phases_restored["translate"]["done_units"] == 2
        assert phases_restored["assign_voices"]["state"] == "partial" and phases_restored["assign_voices"]["total_units"] == 2
        assert phases_restored["merge_export"]["state"] == "done"

        # Merged audio streams again after restore
        st, _, body = _http(server, "GET", f"/api/projects/{proj_dir.name}/audio/merged?volume_id=1")
        assert st == 200 and body == merged_bytes
        assert span1_id > 0
    finally:
        server.shutdown()
        server.server_close()


def test_legacy_merged_only_project_never_serves_skipped_content_as_current(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src = tmp_path / "book.txt"
    src.write_text("One", encoding="utf-8")

    proj_dir = lib_dir / "bo-merged-only"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Legacy Merged Only")
        v1 = proj.append_volume(
            src,
            [DraftChapter("Ch 1", "Body one.", True), DraftChapter("Ch 2", "Body two.", True)],
        )
        ch1, ch2 = proj.chapters()
        _seed_analyzed_translated_chapter(proj, ch1.id, with_audio=True, audio_fp="fp-1")
        _seed_analyzed_translated_chapter(proj, ch2.id, with_audio=True, audio_fp="fp-2")
        merged = _write_merged_export(proj, [ch1.id, ch2.id], scope="all")
        # Delete individual chapter MP3s to simulate legacy merged-only project
        proj.audio_path(ch1.id, TARGET).unlink()
        proj.audio_path(ch2.id, TARGET).unlink()

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Initially current via merged-only export
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d0 = json.loads(raw)
        assert d0["merged_audio"]["available"] is True
        assert {p["id"]: p["state"] for p in d0["phases"]}["merge_export"] == "done"

        # Skip Ch2 -> merged file stays on disk, MUST NOT be served as current, merge/synth no longer done!
        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{ch2.id}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        assert merged.is_file()

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200
        d1 = json.loads(raw)
        assert d1["merged_audio"]["available"] is False
        phases1 = {p["id"]: p for p in d1["phases"]}
        assert phases1["synthesize_audio"]["state"] != "done"
        assert phases1["merge_export"]["state"] != "done"

        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}/audio/merged?volume_id=all")
        assert st == 404 and json.loads(raw)["code"] == "merged_audio_not_available"

        # Re-include Ch2 -> restored!
        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{ch2.id}/inclusion",
            body={"included": True, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}")
        assert st == 200 and json.loads(raw)["merged_audio"]["available"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_prescan_and_execution_entrypoints_filter_skipped_chapters(
    tmp_path: Path,
) -> None:
    src = tmp_path / "book.epub"
    src.write_bytes(b"epub fixture bytes")
    proj_dir = tmp_path / "bo-exec"

    sent_prescan_payloads: list[dict[str, Any]] = []

    class _FakePrescanChat:
        config = ChatConfig("http://127.0.0.1:18080/v1", "fixture-model", "prompt")

        def complete(
            self,
            instruction: str,
            payload: dict[str, Any],
            schema: dict[str, Any],
            **_kw: Any,
        ) -> dict[str, Any]:
            sent_prescan_payloads.append(payload)
            ch_list = payload["chapters"]
            assert all(ch["id"] != skipped_ch_id for ch in ch_list), "Skipped chapter leaked into prescan!"
            return {
                "new_or_updated_characters": [
                    {
                        "id": "char_temp_1",
                        "canonical_name": "Alice",
                        "aliases": [],
                        "gender": "female",
                        "traits": "calm",
                        "evidence": [{"chapter": ch_list[0]["id"], "quote": "Alice waited."}],
                    }
                ],
                "chapter_povs": [
                    {"chapter": ch["id"], "pov_type": "third_person", "pov_character_id": None}
                    for ch in ch_list
                ],
            }

    with Project(proj_dir, create=True) as proj:
        v1 = proj.append_volume(
            src,
            [
                DraftChapter("Ch 1", "Skipped secret text.", True),
                DraftChapter("Ch 2", "Alice waited.", True),
            ],
        )
        proj.allow_endpoint("http://127.0.0.1:18080/v1")
        ch1, ch2 = proj.chapters()
        skipped_ch_id = ch1.id

        # Seed a stale uncertain prescan row anchored on ch1, then skip ch1!
        with proj.script_transaction():
            proj.db.execute(
                "INSERT INTO work(chapter,kind,version,unit,fingerprint,state) VALUES (?,'prescan','',0,'old','uncertain')",
                (ch1.id,),
            )
            proj.db.execute(
                "INSERT INTO volume_prescans(volume_id,run_number,fingerprint,state,result) VALUES (1,1,'old','uncertain','')",
            )
        assert proj.set_chapter_included(ch1.id, False, volume_id=v1) is True

        # Retry prescan with explicit retry on old anchor -> sends ONLY ch2 and clears old ch1 uncertain anchor!
        ok = volume_prescan.prescan_volume(
            proj,
            v1,
            _FakePrescanChat(),  # type: ignore[arg-type]
            retry_uncertain={(ch1.id, "prescan", "", 0)},
        )
        assert ok is True
        assert len(sent_prescan_payloads) == 1
        assert [c["id"] for c in sent_prescan_payloads[0]["chapters"]] == [ch2.id]
        # Old anchor on ch1 must no longer remain 'uncertain'
        old_state = proj.db.execute(
            "SELECT state FROM work WHERE chapter=? AND kind='prescan'", (ch1.id,)
        ).fetchone()[0]
        assert old_state == "done"

        # Prepare ch2 complete and verify merge_export only merges included ch2, never skipped ch1
        alice_pub = resolve_id(proj, "Alice")
        assert alice_pub is not None
        alice_id = proj.db.execute("SELECT id FROM characters WHERE public_id=?", (alice_pub,)).fetchone()[0]
        _seed_analyzed_translated_chapter(
            proj, ch1.id, with_audio=True, audio_fp="fp-skip-1"
        )
        _seed_analyzed_translated_chapter(
            proj, ch2.id, speaker_role="character", character_id=alice_id, with_audio=True, audio_fp="fp-inc-2"
        )
        assert list(voice_roles(proj, v1)) == [voice_role(proj, alice_pub)]

        merged_inputs: list[Path] = []

        def fake_merge(paths: list[Path], out: Path) -> None:
            merged_inputs.extend(paths)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"ID3" + b"merged" * 32)

        merge_export(proj, lambda _: None, lambda: False, volume_id=v1, merge=fake_merge)
        assert merged_inputs == [proj.audio_path(ch2.id, TARGET)]

        # Also check Runner._build_volume_context filters skipped chapters in earlier volume
        src2 = tmp_path / "vol2.txt"
        src2.write_text("Second volume.", encoding="utf-8")
        v2 = proj.append_volume(src2, [DraftChapter("V2C1", "Second volume.", True)])
        with proj.script_transaction():
            proj.db.execute(
                "INSERT INTO facts VALUES (?,0,0,7,'diễn biến','Skipped fact','explicit')",
                (ch1.id,),
            )
            proj.db.execute(
                "INSERT INTO facts VALUES (?,0,0,5,'diễn biến','Included fact','explicit')",
                (ch2.id,),
            )
        ctx = backend.Runner(proj)._build_volume_context(v2, TARGET)  # pyright: ignore[reportPrivateUsage]
        claims = [f["claim"] for f in ctx["facts"]]
        assert "Included fact" in claims
        assert "Skipped fact" not in claims

        # Execution entrypoints reject explicit skipped chapter_id
        model_dir = tmp_path / "tts-model"
        model_dir.mkdir(exist_ok=True)
        dummy_tts = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
        with pytest.raises(ValueError, match="chưa bật"):
            analyze_book(proj, None, lambda _: None, lambda: False, volume_id=v1, chapter_id=ch1.id)
        with pytest.raises(ValueError, match="chưa bật"):
            translate_book(proj, None, lambda _: None, lambda: False, volume_id=v1, chapter_id=ch1.id)
        with pytest.raises(ValueError, match="chưa bật"):
            assign_book_voices(
                proj,
                dummy_tts,
                lambda _: None,
                lambda: False,
                volume_id=v1,
                chapter_id=ch1.id,
            )
        with pytest.raises(ValueError, match="chưa bật"):
            synthesize_chapters(
                proj,
                dummy_tts,
                lambda _: None,
                lambda: False,
                volume_id=v1,
                chapter_id=ch1.id,
            )


def test_multivolume_merged_isolation_dialogue_blocker_and_old_catalog_readonly_fallback(
    tmp_path: Path,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src1 = tmp_path / "v1.txt"
    src1.write_text("Volume one text.", encoding="utf-8")
    src2 = tmp_path / "v2.txt"
    src2.write_text("Volume two text.", encoding="utf-8")

    proj_dir = lib_dir / "bo-multivol-iso"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Old Catalog Title")
        v1 = proj.append_volume(
            src1,
            [DraftChapter("V1C1", "One A", True), DraftChapter("V1C2", "One B", True)],
        )
        v2 = proj.append_volume(src2, [DraftChapter("V2C1", "Two A", True)])
        v1_c1, v1_c2, v2_c1 = proj.chapters()
        _seed_analyzed_translated_chapter(proj, v1_c1.id, with_audio=True, audio_fp="fp-1a")
        _seed_analyzed_translated_chapter(proj, v1_c2.id, with_audio=True, audio_fp="fp-1b")
        _seed_analyzed_translated_chapter(proj, v2_c1.id, with_audio=True, audio_fp="fp-2a")
        # Introduce a dialogue SYS_NARRATOR blocker on v1_c2
        with proj.script_transaction():
            s_bad = proj.spans(v1_c2.id)[0]
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id='SYS_NARRATOR', role='narrator' WHERE id=?",
                (s_bad.id,),
            )
        _write_merged_export(proj, [v1_c1.id, v1_c2.id], scope=str(v1))
        _write_merged_export(proj, [v2_c1.id], scope=str(v2))
        _write_merged_export(proj, [v1_c1.id, v1_c2.id, v2_c1.id], scope="all")

    # Simulate an older catalog.sqlite3 WITHOUT a metadata table: read-only GET must NOT write to it!
    catalog_path = proj_dir / ".project-runs" / "catalog.sqlite3"
    with closing(sqlite3.connect(catalog_path)) as cdb:
        with cdb:
            cdb.execute("DROP TABLE IF EXISTS metadata")
    catalog_bytes_before = catalog_path.read_bytes()

    svc = WebService(
        lib_dir,
        machine=_ready_machine(tmp_path),
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        which_fn=lambda _: "ffmpeg",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Read-only GET falls back to settings.project_title and does not touch catalog.sqlite3
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}?volume_id={v1}")
        assert st == 200
        d_before = json.loads(raw)
        assert d_before["title"] == "Old Catalog Title"
        assert catalog_path.read_bytes() == catalog_bytes_before
        assert len(d_before["dialogue_narrator_issues"]) == 1
        assert d_before["merged_audio"]["available"] is True

        # Skip v1_c2 (the chapter with the dialogue blocker in Vol 1)
        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{v1_c2.id}/inclusion",
            body={"included": False, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200

        # Vol 1: dialogue blocker cleared, merged_audio unavailable
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}?volume_id={v1}")
        assert st == 200
        d_v1 = json.loads(raw)
        assert d_v1["dialogue_narrator_issues"] == []
        assert d_v1["merged_audio"]["available"] is False

        # All-volumes scope: merged_audio unavailable (included set changed!)
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}?volume_id=all")
        assert st == 200
        assert json.loads(raw)["merged_audio"]["available"] is False

        # Vol 2 scope: completely isolated -> merged_audio STILL available!
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}?volume_id={v2}")
        assert st == 200
        assert json.loads(raw)["merged_audio"]["available"] is True

        # Re-include v1_c2 -> dialogue blocker and Vol 1 / All merged_audio restored!
        st, _, _ = _http(
            server,
            "PATCH",
            f"/api/projects/{proj_dir.name}/chapters/{v1_c2.id}/inclusion",
            body={"included": True, "expected_run_number": 1, "volume_id": v1},
            auth=True,
        )
        assert st == 200
        st, _, raw = _http(server, "GET", f"/api/projects/{proj_dir.name}?volume_id={v1}")
        assert st == 200
        d_v1_after = json.loads(raw)
        assert len(d_v1_after["dialogue_narrator_issues"]) == 1
        assert d_v1_after["merged_audio"]["available"] is True
    finally:
        server.shutdown()
        server.server_close()
