"""Targeted RC-16 P1 regression tests for WebService, HTTP dispatch, and startup/delete integrity."""

from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
from typing import Any
from unittest.mock import patch
import zipfile

import pytest

from story_audiobook.chat.chat_client import ChatError
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web import service as service_module
from story_audiobook.web.service import WebServiceError


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _build_epub_bytes(title: str, chapters: list[tuple[str, str]]) -> bytes:
    from io import BytesIO

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        )
        manifest_items: list[str] = []
        spine_items: list[str] = []
        for idx, (ch_title, ch_body) in enumerate(chapters, 1):
            href = f"ch{idx}.xhtml"
            manifest_items.append(f'<item id="c{idx}" href="{href}" media-type="application/xhtml+xml"/>')
            spine_items.append(f'<itemref idref="c{idx}"/>')
            zf.writestr(
                f"OEBPS/{href}",
                f"""<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{ch_title}</title></head>
<body><h1>{ch_title}</h1><p>{ch_body}</p></body></html>""",
            )
        zf.writestr(
            "OEBPS/content.opf",
            f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:language>en</dc:language>
    <dc:identifier id="uid">urn:uuid:rc16-p1-test</dc:identifier>
  </metadata>
  <manifest>{''.join(manifest_items)}</manifest>
  <spine>{''.join(spine_items)}</spine>
</package>""",
        )
    return buf.getvalue()


def _create_project(root: Path, text: str = "Chapter one body.") -> Path:
    root.parent.mkdir(parents=True, exist_ok=True)
    src = root.parent / f"{root.name}.txt"
    src.write_text(text, encoding="utf-8")
    with Project(root, create=True) as proj:
        proj.import_book(src, [DraftChapter("Chương 1", text, True)])
    return src


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    payload: bytes | None
    if isinstance(body, dict):
        payload = json.dumps(body).encode("utf-8")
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


# ----------------------------------------------------------------------
# 1. Python 3.11 / 3.12+ _rmtree_staged compatibility
# ----------------------------------------------------------------------


def test_rmtree_staged_uses_onerror_on_python_311_including_readonly_files(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    first = lib / "delete-311"
    second = lib / "keep-311"
    _create_project(first)
    _create_project(second)

    readonly_file = first / "readonly-note.txt"
    readonly_file.write_text("locked readonly", encoding="utf-8")
    os.chmod(readonly_file, stat.S_IREAD)

    real_rmtree = shutil.rmtree
    seen_kwargs: list[set[str]] = []

    def py311_rmtree(path: Any, ignore_errors: bool = False, onerror: Any = None) -> None:
        # Strict Python 3.11 signature: passing onexc= must raise TypeError.
        seen_kwargs.append({"onerror"} if onerror is not None else set())
        if onerror is not None:
            def _adapt(func: Any, p: str, exc: BaseException) -> None:
                onerror(func, p, (type(exc), exc, exc.__traceback__))

            if sys.version_info >= (3, 12):
                real_rmtree(path, ignore_errors=ignore_errors, onexc=_adapt)
            else:
                real_rmtree(path, ignore_errors=ignore_errors, onerror=onerror)
            return
        real_rmtree(path, ignore_errors=ignore_errors)

    svc = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    restarted: WebService | None = None
    try:
        with (
            patch.object(service_module.sys, "version_info", (3, 11, 9, "final", 0)),
            patch.object(service_module.shutil, "rmtree", py311_rmtree),
        ):
            status, payload = svc.delete_project(first.name)
            assert status == 200
            assert payload["deleted"] is True
            assert payload["cleanup_pending"] is False
            assert not first.exists()
            assert (second / "project.db").is_file()
            assert not list(svc.trash_dir.glob("*")) if svc.trash_dir.exists() else True
            assert seen_kwargs and seen_kwargs[-1] == {"onerror"}

            # Pending trash left on disk must also sweep cleanly on list_projects() and fresh restart.
            svc.trash_dir.mkdir(exist_ok=True)
            leftover = svc.trash_dir / "leftover-311"
            leftover.mkdir()
            ro_leftover = leftover / "ro.txt"
            ro_leftover.write_text("ro", encoding="utf-8")
            os.chmod(ro_leftover, stat.S_IREAD)

            listed = svc.list_projects()
            assert [p["id"] for p in listed] == [second.name]
            assert not leftover.exists()

            svc.trash_dir.mkdir(exist_ok=True)
            leftover2 = svc.trash_dir / "leftover-restart-311"
            leftover2.mkdir()
            (leftover2 / "f.txt").write_text("x", encoding="utf-8")
            restarted = WebService(
                lib,
                machine=_FakeMachine(),
                get_secret_fn=lambda _: "",
                installed_tts_fn=lambda _: {},
            )
            assert not leftover2.exists()
            assert [p["id"] for p in restarted.list_projects()] == [second.name]
    finally:
        if restarted is not None:
            restarted.close()
        svc.close()


# ----------------------------------------------------------------------
# 2. Append volume run pinning & legacy unpinned compatibility
# ----------------------------------------------------------------------


def test_append_volume_run_pin_and_legacy_unpinned_http(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "series-book"
    _create_project(root)
    with Project(root) as proj:
        project_runs.new_run(proj)  # active run is now 2

    svc = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    _start_server(server)
    try:
        epub2 = _build_epub_bytes("Volume Two", [("Vol 2 Ch 1", "Second volume text.")])
        epub3 = _build_epub_bytes("Volume Three", [("Vol 3 Ch 1", "Third volume text.")])
        base_headers = {
            "Content-Type": "application/octet-stream",
            "X-File-Name": "vol2.epub",
        }

        # Stale query pin -> 409 stale_run, zero mutations on either run.
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{root.name}/volumes?expected_run_number=1",
            body=epub2,
            headers=base_headers,
            auth=True,
        )
        assert st == 409
        err = json.loads(raw)
        assert err["code"] == "stale_run"
        assert err["details"]["active_run_number"] == 2
        assert err["details"]["expected_run_number"] == 1

        # Stale header pin -> 409 stale_run.
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{root.name}/volumes",
            body=epub2,
            headers={**base_headers, "X-Expected-Run-Number": "1"},
            auth=True,
        )
        assert st == 409
        assert json.loads(raw)["code"] == "stale_run"

        # Invalid or conflicting expected_run_number -> 400 invalid_expected_run.
        for bad_path, extra_headers in (
            (f"/api/projects/{root.name}/volumes?expected_run_number=0", {}),
            (f"/api/projects/{root.name}/volumes?expected_run_number=abc", {}),
            (f"/api/projects/{root.name}/volumes?expected_run_number=2&expected_run_number=2", {}),
            (f"/api/projects/{root.name}/volumes?expected_run_number=2", {"X-Expected-Run-Number": "1"}),
        ):
            st, _, raw = _http(
                server,
                "POST",
                bad_path,
                body=epub2,
                headers={**base_headers, **extra_headers},
                auth=True,
            )
            assert st == 400, f"Expected 400 for {bad_path}, got {st}: {raw!r}"
            assert json.loads(raw)["code"] == "invalid_expected_run"

        with Project(root) as proj:
            assert len(proj.volumes()) == 1
            project_runs.select_run(proj, 1)
            assert len(proj.volumes()) == 1
            project_runs.select_run(proj, 2)

        # Matching pin -> 201 appends to run 2 only.
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{root.name}/volumes?expected_run_number=2",
            body=epub2,
            headers=base_headers,
            auth=True,
        )
        assert st == 201
        detail = json.loads(raw)
        assert detail["active_run_number"] == 2
        assert len(detail["volumes"]) == 2

        # Legacy unpinned caller still works -> 201 appends volume 3 to active run 2.
        st, _, raw = _http(
            server,
            "POST",
            f"/api/projects/{root.name}/volumes",
            body=epub3,
            headers={"Content-Type": "application/octet-stream", "X-File-Name": "vol3.epub"},
            auth=True,
        )
        assert st == 201
        detail3 = json.loads(raw)
        assert len(detail3["volumes"]) == 3

        with Project(root) as proj:
            assert len(proj.volumes()) == 3
            project_runs.select_run(proj, 1)
            assert len(proj.volumes()) == 1

        # No leaked temp upload folders.
        assert list(svc.upload_dir.iterdir()) == []
    finally:
        server.shutdown()
        server.server_close()


def test_append_volume_checks_run_under_writer_lock(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "locked-append"
    _create_project(root)
    with Project(root) as proj:
        project_runs.new_run(proj)
        project_runs.select_run(proj, 1)

    epub2 = tmp_path / "vol2.epub"
    epub2.write_bytes(_build_epub_bytes("Volume Two", [("Vol 2 Ch 1", "Body.")]))

    svc = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    real_open = svc._open_writable_project  # pyright: ignore[reportPrivateUsage]
    switched = False

    def switch_just_before_lock(project_root: Path) -> Project:
        nonlocal switched
        if not switched:
            switched = True
            with Project(project_root) as other:
                project_runs.select_run(other, 2)
        return real_open(project_root)

    try:
        with patch.object(svc, "_open_writable_project", side_effect=switch_just_before_lock):
            with pytest.raises(WebServiceError) as exc_info:
                svc.append_volume_from_upload(root.name, "vol2.epub", epub2, expected_run_number=1)
        assert exc_info.value.status == 409
        assert exc_info.value.code == "stale_run"
        assert exc_info.value.details["active_run_number"] == 2
        with Project(root) as proj:
            assert len(proj.volumes()) == 1
            project_runs.select_run(proj, 1)
            assert len(proj.volumes()) == 1
    finally:
        svc.close()


# ----------------------------------------------------------------------
# 3. Project AI settings save: run pin, atomic SQLite tx, no wrong-run secret
# ----------------------------------------------------------------------


def test_project_settings_run_pin_prevents_stale_writes_and_secret_association(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "settings-runs"
    _create_project(root)
    with Project(root) as proj:
        proj.set_setting("base_url", "http://127.0.0.1:18101/v1")
        proj.set_setting("model", "model-run-1")
        project_runs.new_run(proj)
        proj.set_setting("base_url", "http://127.0.0.1:18102/v1")
        proj.set_setting("model", "model-run-2")

    secrets_written: list[tuple[str, str]] = []
    machine = _FakeMachine({"quick/model": "global-initial"})
    svc = WebService(
        lib,
        machine=machine,
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda ep, val: secrets_written.append((ep, str(val))),
        installed_tts_fn=lambda _: {},
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    _start_server(server)
    try:
        # GET /api/settings?project_id=... exposes active_run_number bound to the project snapshot.
        st, _, raw = _http(server, "GET", f"/api/settings?project_id={root.name}")
        assert st == 200
        settings_resp = json.loads(raw)
        assert settings_resp["project"]["active_run_number"] == 2

        # Stale expected_run_number=1 must fail 409 BEFORE writing DB, credentials, or machine settings.
        st, _, raw = _http(
            server,
            "POST",
            "/api/settings",
            body={
                "scope": "project",
                "project_id": root.name,
                "expected_run_number": 1,
                "also_save_global": True,
                "ai": {
                    "base_url": "http://127.0.0.1:18999/v1",
                    "model": "stale-run-1-model",
                    "api_key": "sk-must-never-be-stored",
                },
            },
            auth=True,
        )
        assert st == 409
        err = json.loads(raw)
        assert err["code"] == "stale_run"
        assert err["details"] == {"active_run_number": 2, "expected_run_number": 1}
        assert secrets_written == []
        assert machine.value("quick/model") == "global-initial"

        with Project(root) as proj:
            assert proj.setting("base_url") == "http://127.0.0.1:18102/v1"
            assert proj.setting("model") == "model-run-2"
            project_runs.select_run(proj, 1)
            assert proj.setting("base_url") == "http://127.0.0.1:18101/v1"
            assert proj.setting("model") == "model-run-1"
            project_runs.select_run(proj, 2)

        # Conflicting query vs body expected_run_number -> 400.
        st, _, raw = _http(
            server,
            "POST",
            "/api/settings?expected_run_number=2",
            body={
                "scope": "project",
                "project_id": root.name,
                "expected_run_number": 1,
                "ai": {"base_url": "http://127.0.0.1:18102/v1", "model": "x"},
            },
            auth=True,
        )
        assert st == 400
        assert json.loads(raw)["code"] == "invalid_expected_run"

        # Matching expected_run_number=2 succeeds and writes credential + run 2 only.
        st, _, raw = _http(
            server,
            "POST",
            "/api/settings",
            body={
                "scope": "project",
                "project_id": root.name,
                "expected_run_number": 2,
                "ai": {
                    "base_url": "http://127.0.0.1:18200/v1",
                    "model": "updated-run-2",
                    "api_key": "sk-run-2-ok",
                },
            },
            auth=True,
        )
        assert st == 200
        saved = json.loads(raw)
        assert saved["saved"] is True
        assert saved["project"]["active_run_number"] == 2
        assert secrets_written == [("http://127.0.0.1:18200/v1", "sk-run-2-ok")]

        # Legacy unpinned caller (no expected_run_number) still works.
        st, _, raw = _http(
            server,
            "POST",
            "/api/settings",
            body={
                "scope": "project",
                "project_id": root.name,
                "ai": {
                    "base_url": "http://127.0.0.1:18201/v1",
                    "model": "legacy-unpinned-model",
                },
            },
            auth=True,
        )
        assert st == 200
        assert json.loads(raw)["saved"] is True

        with Project(root) as proj:
            assert proj.setting("base_url") == "http://127.0.0.1:18201/v1"
            assert proj.setting("model") == "legacy-unpinned-model"
            project_runs.select_run(proj, 1)
            assert proj.setting("model") == "model-run-1"
    finally:
        server.shutdown()
        server.server_close()


def test_project_settings_save_is_atomic_on_sqlite_and_credential_failures(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "atomic-settings"
    _create_project(root)
    with Project(root) as proj:
        proj.set_setting("base_url", "http://127.0.0.1:18101/v1")
        proj.set_setting("model", "model-original")
        with proj.db:
            proj.db.execute(
                "CREATE TRIGGER test_abort_second_setting "
                "BEFORE INSERT ON settings "
                "WHEN NEW.name='model' AND NEW.value='model-broken' "
                "BEGIN SELECT RAISE(ABORT, 'simulated disk/write failure'); END"
            )

    secrets_written: list[tuple[str, str]] = []
    machine = _FakeMachine({"quick/model": "global-before"})
    svc = WebService(
        lib,
        machine=machine,
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda ep, val: secrets_written.append((ep, str(val))),
        installed_tts_fn=lambda _: {},
    )
    try:
        # Trigger fails on second setting -> entire SQLite tx rolls back, secret & machine untouched.
        with pytest.raises(sqlite3.Error):
            svc.save_settings(
                {
                    "scope": "project",
                    "project_id": root.name,
                    "expected_run_number": 1,
                    "also_save_global": True,
                    "ai": {
                        "base_url": "http://127.0.0.1:18102/v1",
                        "model": "model-broken",
                        "api_key": "sk-should-not-write",
                    },
                }
            )
        assert secrets_written == []
        assert machine.value("quick/model") == "global-before"
        with Project(root) as proj:
            assert proj.setting("base_url") == "http://127.0.0.1:18101/v1"
            assert proj.setting("model") == "model-original"
    finally:
        svc.close()

    # Credential Manager failure must also roll back the SQLite settings transaction.
    def fail_secret(_ep: str, _val: object) -> None:
        raise ChatError("simulated credential store failure")

    svc2 = WebService(
        lib,
        machine=machine,
        get_secret_fn=lambda _: "",
        set_secret_fn=fail_secret,
        installed_tts_fn=lambda _: {},
    )
    try:
        with pytest.raises(WebServiceError) as exc_info:
            svc2.save_settings(
                {
                    "scope": "project",
                    "project_id": root.name,
                    "expected_run_number": 1,
                    "ai": {
                        "base_url": "http://127.0.0.1:18103/v1",
                        "model": "model-cred-fail",
                        "api_key": "sk-fail",
                    },
                }
            )
        assert exc_info.value.status == 500
        assert exc_info.value.code == "credential_error"
        with Project(root) as proj:
            assert proj.setting("base_url") == "http://127.0.0.1:18101/v1"
            assert proj.setting("model") == "model-original"
    finally:
        svc2.close()


# ----------------------------------------------------------------------
# 4. get_project_detail snapshot/root consistency across concurrent run switch
# ----------------------------------------------------------------------


def test_project_detail_binds_run_metadata_to_same_db_snapshot_on_concurrent_switch(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "snapshot-book"
    _create_project(root)
    src2 = tmp_path / "vol2.txt"
    src2.write_text("Volume two text.", encoding="utf-8")
    with Project(root) as proj:
        project_runs.new_run(proj)
        proj.append_volume(src2, [DraftChapter("Tập 2", "Volume two text.", True)])
        project_runs.select_run(proj, 1)

    svc = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    real_read_active = service_module._read_active_run_number  # pyright: ignore[reportPrivateUsage]
    read_calls = 0

    def switch_after_first_read(project_root: Path) -> int:
        nonlocal read_calls
        read_calls += 1
        active = real_read_active(project_root)
        if read_calls == 1:
            with Project(project_root) as other:
                project_runs.select_run(other, 2)
        return active

    try:
        with patch.object(service_module, "_read_active_run_number", side_effect=switch_after_first_read):
            detail = svc.get_project_detail(root.name)
        assert read_calls == 1
        assert detail["active_run_number"] == 1
        assert [v["id"] for v in detail["volumes"]] == [1]

        # Subsequent read sees run 2 consistently.
        detail2 = svc.get_project_detail(root.name)
        assert detail2["active_run_number"] == 2
        assert [v["id"] for v in detail2["volumes"]] == [1, 2]
    finally:
        svc.close()


# ----------------------------------------------------------------------
# 5. Startup job recovery status: stale vs read-only vs active external process
# ----------------------------------------------------------------------


def test_stale_interrupted_job_reported_paused_consistently_without_mutating_readonly_library(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "library"
    root = lib / "interrupted-book"
    _create_project(root)
    with Project(root) as proj:
        proj.save_studio_job(
            job_id="interrupted-1",
            intent={"mode": "single", "volume_id": 1},
            current_phase="analyze",
            state="running",
            updated_at="2026-01-01T00:00:00Z",
        )

    # Checkpoint to DELETE journal mode and remove .project.lock to simulate a clean archived/read-only library.
    db_path = root / "project.db"
    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.commit()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()
    lock_file = root / ".project.lock"
    if lock_file.exists():
        lock_file.unlink()

    before_bytes = db_path.read_bytes()
    before_mtime = db_path.stat().st_mtime_ns
    before_files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))

    restarted = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    try:
        poll = restarted.get_project_job(root.name)["job"]
        detail = restarted.get_project_detail(root.name)["job"]
        listed = restarted.list_projects()[0]

        assert poll["status"] == "paused"
        assert poll["active"] is False
        assert detail["status"] == "paused"
        assert detail["active"] is False
        assert listed["job_status"] == "paused"
        assert listed["job_active"] is False

        # Strictly zero mutations on the library!
        assert db_path.read_bytes() == before_bytes
        assert db_path.stat().st_mtime_ns == before_mtime
        assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before_files
        assert not lock_file.exists()

        # After writable open (which normalizes studio_job in DB), status stays identical.
        with Project(root):
            pass
        assert restarted.get_project_job(root.name)["job"]["status"] == "paused"
        assert restarted.get_project_detail(root.name)["job"]["status"] == "paused"
        assert restarted.list_projects()[0]["job_status"] == "paused"
    finally:
        restarted.close()


def test_externally_locked_running_job_not_misclassified_until_process_exits(tmp_path: Path) -> None:
    lib = tmp_path / "library"
    root = lib / "external-active-book"
    _create_project(root)

    env = dict(os.environ)
    env["PYTHONPATH"] = str((Path(__file__).resolve().parent.parent / "src"))
    helper_code = f"""
import sys, time
from pathlib import Path
from story_audiobook.projects.store import Project

with Project(Path({str(root)!r})) as proj:
    proj.save_studio_job(
        job_id="ext-active",
        intent={{"mode": "single"}},
        current_phase="analyze",
        state="running",
        updated_at="2026-01-01T00:00:00Z",
    )
    print("READY", flush=True)
    sys.stdin.readline()
    import os
    os._exit(0)
"""
    proc = subprocess.Popen(
        [sys.executable, "-c", helper_code],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdout is not None and proc.stdin is not None
    svc = WebService(
        lib,
        machine=_FakeMachine(),
        get_secret_fn=lambda _: "",
        installed_tts_fn=lambda _: {},
    )
    try:
        ready_line = proc.stdout.readline().strip()
        assert ready_line == "READY"

        # While the external process holds .project.lock, read endpoints observe running (inactive locally)
        # without racing or mutating the active process's DB.
        poll_live = svc.get_project_job(root.name)["job"]
        detail_live = svc.get_project_detail(root.name)["job"]
        listed_live = svc.list_projects()[0]
        assert poll_live["status"] == "running" and poll_live["active"] is False
        assert detail_live["status"] == "running" and detail_live["active"] is False
        assert listed_live["job_status"] == "running" and listed_live["job_active"] is False

        # Simulate abrupt crash of external worker (os._exit leaves studio_job='running', OS releases lock).
        proc.stdin.write("exit\n")
        proc.stdin.flush()
        proc.wait(timeout=10)

        # Now all three read endpoints consistently report paused/inactive!
        poll_dead = svc.get_project_job(root.name)["job"]
        detail_dead = svc.get_project_detail(root.name)["job"]
        listed_dead = svc.list_projects()[0]
        assert poll_dead["status"] == "paused" and poll_dead["active"] is False
        assert detail_dead["status"] == "paused" and detail_dead["active"] is False
        assert listed_dead["job_status"] == "paused" and listed_dead["job_active"] is False
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        svc.close()


# ----------------------------------------------------------------------
# 6. Frontend React studio modules run-pinning wiring check
# ----------------------------------------------------------------------


def test_app_js_pins_expected_run_number_for_append_and_project_settings() -> None:
    features_dir = Path(__file__).resolve().parent.parent / "frontend" / "src" / "features"
    workspace_loader_js = (features_dir / "studio" / "workspaceLoader.js").read_text(encoding="utf-8")
    settings_js = (features_dir / "settings" / "settings.js").read_text(encoding="utf-8")
    state_js = (features_dir / "studio" / "state.js").read_text(encoding="utf-8")

    assert "pendingAppendRunNumber" in state_js
    assert "pendingAppendRunNumber" in workspace_loader_js
    assert "?expected_run_number=${encodeURIComponent(String(appendRunNumber))}" in workspace_loader_js
    assert "makeProjectAiDraftKey" in settings_js
    assert "settingsFormTarget" in state_js
    assert "settingsFormTarget" in settings_js
    assert "state.settingsData.project.active_run_number" in settings_js
    assert "payload.expected_run_number = settingsRunNumber;" in settings_js


def test_two_tab_real_browser_settings_rejected_save_refresh_save_preserves_both_runs(
    tmp_path: Path,
) -> None:
    """Real two-tab Chromium/Edge CDP regression for RC-16 P0 settings draft/run-pin bypass."""
    from _web_e2e_support import (
        E2E_SCRIPTS_DIR,
        require_browser_prereqs,
        resolve_artifact_dir,
        run_node_cdp_script,
        running_web_server,
    )

    node_bin, chrome_bin = require_browser_prereqs()
    script_path = E2E_SCRIPTS_DIR / "settings_two_tab_run_pin_check.mjs"
    syntax_proc = subprocess.run(
        [node_bin, "--check", str(script_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert syntax_proc.returncode == 0, f"node --check failed:\n{syntax_proc.stderr}"

    lib = tmp_path / "library"
    root = lib / "two-tab-settings-book"
    _create_project(root)
    with Project(root) as proj:
        proj.set_setting("base_url", "http://127.0.0.1:18101/v1")
        proj.set_setting("model", "model-run-1")
        project_runs.new_run(proj)
        proj.set_setting("base_url", "http://127.0.0.1:18102/v1")
        proj.set_setting("model", "model-run-2")
        project_runs.select_run(proj, 1)

    secrets_store: dict[str, str] = {
        "http://127.0.0.1:18101/v1": "sk-initial-run-1",
        "http://127.0.0.1:18102/v1": "sk-initial-run-2",
    }
    secret_writes: list[tuple[str, str]] = []

    def get_secret_fn(endpoint: str) -> str:
        return secrets_store.get(endpoint, "")

    def set_secret_fn(endpoint: str, value: object) -> None:
        val = str(value)
        secret_writes.append((endpoint, val))
        if val:
            secrets_store[endpoint] = val
        else:
            secrets_store.pop(endpoint, None)

    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18100/v1",
            "quick/model": "global-initial-model",
        }
    )
    svc = WebService(
        lib,
        machine=machine,
        get_secret_fn=get_secret_fn,
        set_secret_fn=set_secret_fn,
        installed_tts_fn=lambda _: {},
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    artifact_dir = resolve_artifact_dir(tmp_path)
    with running_web_server(server) as live_server:
        cfg = {
            "chromeBin": chrome_bin,
            "baseUrl": live_server.url,
            "projectId": root.name,
            "artifactDir": artifact_dir,
        }
        proc = run_node_cdp_script(
            node_bin,
            script_path,
            [json.dumps(cfg, ensure_ascii=False)],
            timeout=90,
        )
        assert proc.returncode == 0 and "TWO_TAB_SETTINGS_RUN_PIN_E2E_OK" in proc.stdout, (
            f"Two-tab settings browser regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    # Assert backend state after all three two-tab scenarios: both runs' models, endpoints,
    # credentials, and global defaults are completely preserved.
    with Project(root) as proj:
        # Active run ended on Run 2 after Scenario 3.
        assert proj.setting("base_url") == "http://127.0.0.1:18102/v1"
        assert proj.setting("model") == "model-run-2"
        project_runs.select_run(proj, 1)
        assert proj.setting("base_url") == "http://127.0.0.1:18101/v1"
        assert proj.setting("model") == "model-run-1"

    assert secrets_store == {
        "http://127.0.0.1:18101/v1": "sk-initial-run-1",
        "http://127.0.0.1:18102/v1": "sk-initial-run-2",
    }
    assert secret_writes == []
    assert machine.value("quick/model") == "global-initial-model"
    assert machine.value("quick/base_url") == "http://127.0.0.1:18100/v1"
