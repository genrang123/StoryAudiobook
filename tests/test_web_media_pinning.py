"""Regression tests for run/revision pinning and whole-book fallback on Web Studio media endpoints."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import threading
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from story_audiobook.pipeline import backend, workflow
from story_audiobook.projects import audio_integrity, project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import audio
from story_audiobook.speech.local_tts import Voice
from story_audiobook.web import service as web_service_mod
from story_audiobook.web.http_server import WebServer, create_server
from story_audiobook.web.service import OpenedAudioStream, WebService, WebServiceError
from story_audiobook.web.studio import WebStudioController

import test_phase_rerun as phase


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
    req_headers: dict[str, str] = {"Host": f"127.0.0.1:{server.server_port}"}
    if headers:
        req_headers.update(headers)
    if auth:
        req_headers["Origin"] = server.url
        req_headers["X-CSRF-Token"] = server.csrf_token
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req_headers["Content-Length"] = str(len(payload))
    try:
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _query_params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


def _write_fake_mp3(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ID3" + payload)


def _seed_multivolume_project(root: Path, tmp_path: Path) -> tuple[list[int], dict[int, Path]]:
    src1 = tmp_path / "vol1.txt"
    src2 = tmp_path / "vol2.txt"
    src1.write_text("Ch1 line.\nCh2 line.", encoding="utf-8")
    src2.write_text("Ch3 line.", encoding="utf-8")
    ch_ids: list[int] = []
    ch_paths: dict[int, Path] = {}
    with Project(root, create=True) as proj:
        proj.set_setting("project_title", "Multi Volume Book")
        proj.append_volume(src1, [DraftChapter("Ch 1", "Ch1 line."), DraftChapter("Ch 2", "Ch2 line.")])
        proj.append_volume(src2, [DraftChapter("Ch 3", "Ch3 line.")])
        for idx, ch in enumerate(proj.chapters(), 1):
            ch_ids.append(ch.id)
            with proj.script_transaction():
                proj.apply_analysis(ch.id, 0, len(ch.text), [AnalysisSpan(0, len(ch.text), "narrator", "")], [], {})
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' WHERE chapter=?",
                    (ch.id,),
                )
                spans = proj.spans(ch.id)
                proj.save_generated(ch.id, workflow.TARGET, {s.id: f"Dich {idx}" for s in spans})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "analyze", "", "done"))
                proj.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "translate", workflow.TARGET, "done"),
                )
                fp = f"fp-ch-{idx}"
                proj.db.execute(
                    "INSERT OR REPLACE INTO audio VALUES (?,?,?,1)",
                    (ch.id, workflow.TARGET, fp),
                )
            p = proj.audio_path(ch.id, workflow.TARGET)
            _write_fake_mp3(p, (f"chapter-{idx}-audio-bytes-" * 16).encode("ascii"))
            ch_paths[ch.id] = p
    return ch_ids, ch_paths


def _record_merged_export(
    root: Path,
    *,
    scope: str,
    filename: str,
    chapter_ids: list[int],
    payload: bytes,
) -> Path:
    with Project(root, create=False) as proj:
        out_path = proj.audio_path(chapter_ids[0], workflow.TARGET).with_name(filename)
        _write_fake_mp3(out_path, payload)
        st = out_path.stat()
        rows: list[list[Any]] = []
        for cid in chapter_ids:
            row = proj.db.execute(
                "SELECT fingerprint FROM audio WHERE chapter=? AND version=?",
                (cid, workflow.TARGET),
            ).fetchone()
            assert row is not None
            rows.append([cid, str(row[0])])
        proj.set_setting(
            f"audio_export:{workflow.TARGET}:{scope}",
            json.dumps({"chapters": rows, "file": [st.st_size, st.st_mtime_ns]}),
        )
        return out_path


def test_cross_run_and_same_run_rebuild_pin_enforcement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pinned stream, download, HEAD, Range, and timeline URLs reject run switches and same-run rebuilds."""
    svc, srv, th, state, root = phase._build_service_and_server(tmp_path, monkeypatch)  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(backend, "encode_chapter", audio.encode_chapter)
    monkeypatch.setattr(workflow, "merge_chapters", audio.merge_chapters)
    api = f"/api/projects/{root.name}"

    def run_job(**body: Any) -> tuple[int, dict[str, Any], dict[str, Any]]:
        return phase._run_and_wait(svc, srv, root.name, body)  # pyright: ignore[reportPrivateUsage]

    def get_detail() -> dict[str, Any]:
        st, _, raw = _http(srv, "GET", f"{api}?volume_id=1")
        assert st == 200
        return json.loads(raw.decode("utf-8"))

    def select_run(run_number: int) -> None:
        st, _, raw = _http(
            srv,
            "POST",
            f"{api}/runs/select",
            body={"run_number": run_number, "volume_id": 1},
            auth=True,
        )
        assert st == 200, (st, raw)

    try:
        # Complete Volume 1 (2-volume fixture -> tap-0001.mp3 exists, whole_book is None until all-scope merges)
        assert run_job(mode="continue", volume_id=1)[2]["status"] == "completed"
        d1_v1_only = get_detail()
        assert d1_v1_only["merged_audio"]["available"] is True
        assert d1_v1_only["merged_audio"]["all_scope_available"] is False
        assert d1_v1_only["merged_audio"]["whole_book"] is None

        # Complete whole book so both volume-1 and whole_book exports exist on Run 1
        assert run_job(mode="continue", volume_id="all")[2]["status"] == "completed"
        d1 = get_detail()
        c1: dict[str, Any] = d1["chapters"][0]
        v1: dict[str, Any] = d1["merged_audio"]
        wb1: dict[str, Any] | None = v1["whole_book"]
        assert wb1 is not None and v1["all_scope_available"] is True

        run1_media_urls: list[str] = [
            str(c1["audio_url"]),
            str(c1["download_url"]),
            str(v1["stream_url"]),
            str(v1["download_url"]),
            str(wb1["stream_url"]),
            str(wb1["download_url"]),
        ]
        run1_timeline_urls: list[str] = [
            str(c1["timeline_url"]),
            str(v1["timeline_url"]),
            str(wb1["timeline_url"]),
        ]
        for url in run1_media_urls + run1_timeline_urls:
            q = _query_params(url)
            assert q.get("run") == ["1"]
            assert q.get("rev") and q["rev"][0]

        run1_bytes: list[bytes] = []
        for url in run1_media_urls:
            st, _, blob = _http(srv, "GET", url)
            assert st == 200 and len(blob) > 1060
            run1_bytes.append(blob)
        for url in run1_timeline_urls:
            st, _, raw = _http(srv, "GET", url)
            assert st == 200
            assert json.loads(raw.decode("utf-8"))["active_run_number"] == 1

        # Create Run 2 with distinct audio content for Vol 1 and whole book
        with Project(root, create=False) as proj:
            project_runs.new_run(proj)
        state["tts_gen"] = 8
        st_r2, _, job_r2 = run_job(mode="continue", volume_id=1)
        assert st_r2 == 202 and job_r2["status"] == "completed"
        st_r2_all, _, job_r2_all = run_job(mode="continue", volume_id="all")
        assert st_r2_all == 202 and job_r2_all["status"] == "completed"

        d2 = get_detail()
        assert d2["active_run_number"] == 2
        c2: dict[str, Any] = d2["chapters"][0]
        v2: dict[str, Any] = d2["merged_audio"]
        wb2: dict[str, Any] | None = v2["whole_book"]
        assert wb2 is not None
        run2_media_urls: list[str] = [
            str(c2["audio_url"]),
            str(c2["download_url"]),
            str(v2["stream_url"]),
            str(v2["download_url"]),
            str(wb2["stream_url"]),
            str(wb2["download_url"]),
        ]
        run2_bytes: list[bytes] = []
        for url in run2_media_urls:
            st, _, blob = _http(srv, "GET", url)
            assert st == 200
            run2_bytes.append(blob)
        assert run1_bytes[0] != run2_bytes[0]
        assert run1_bytes[2] != run2_bytes[2]
        assert run1_bytes[4] != run2_bytes[4]

        # Switching back to Run 1 restores Run 1 pin validity
        select_run(1)
        st_r1_back, _, body_r1_back = _http(srv, "GET", run1_media_urls[0])
        assert st_r1_back == 200 and body_r1_back == run1_bytes[0]

        # Switching back to Run 2 MUST reject every Run 1 pinned URL with 409 stale_run
        select_run(2)
        for url, r2_blob in zip(run1_media_urls, run2_bytes):
            st_get, _, raw_get = _http(srv, "GET", url)
            assert st_get == 409, (url, st_get)
            err = json.loads(raw_get.decode("utf-8"))
            assert err["code"] == "stale_run"
            assert err["details"]["active_run_number"] == 2
            assert err["details"]["expected_run_number"] == 1
            assert raw_get != r2_blob

            st_head, _, raw_head = _http(srv, "HEAD", url)
            assert st_head == 409 and raw_head == b""

            st_head_rng, _, raw_head_rng = _http(srv, "HEAD", url, headers={"Range": "bytes=1024-1055"})
            assert st_head_rng == 409 and raw_head_rng == b""

            st_rng, _, raw_rng = _http(srv, "GET", url, headers={"Range": "bytes=1024-1055"})
            assert st_rng == 409
            assert json.loads(raw_rng.decode("utf-8"))["code"] == "stale_run"
            assert raw_rng != r2_blob[1024:1056]

        for url in run1_timeline_urls:
            st_tl, _, raw_tl = _http(srv, "GET", url)
            assert st_tl == 409
            err_tl = json.loads(raw_tl.decode("utf-8"))
            assert err_tl["code"] == "stale_run"
            assert err_tl["details"]["active_run_number"] == 2
            assert err_tl["details"]["expected_run_number"] == 1
            st_tl_head, _, raw_tl_head = _http(srv, "HEAD", url)
            assert st_tl_head == 409 and raw_tl_head == b""

        # Rev-only pin from Run 1 while Run 2 is active -> 409 stale_revision
        c1_id = int(c1["id"])
        rev1_ch = str(c1["audio_revision"])
        rev1_mg = str(v1["audio_revision"])
        for url in (
            f"{api}/chapters/{c1_id}/audio?rev={rev1_ch}",
            f"{api}/chapters/{c1_id}/audio/timeline?rev={rev1_ch}",
            f"{api}/audio/merged?volume_id=1&rev={rev1_mg}",
            f"{api}/audio/merged/timeline?volume_id=1&rev={rev1_mg}",
        ):
            st_ro, _, raw_ro = _http(srv, "GET", url)
            assert st_ro == 409
            assert json.loads(raw_ro.decode("utf-8"))["code"] == "stale_revision"

        # Run-only pin without rev -> 409 stale_run
        st_run_only, _, raw_run_only = _http(srv, "GET", f"{api}/chapters/{c1_id}/audio?run=1")
        assert st_run_only == 409
        assert json.loads(raw_run_only.decode("utf-8"))["code"] == "stale_run"

        # Same-run rebuild in Run 2 -> old Run 2 pins fail with 409 stale_revision
        state["tts_gen"] = 19
        st_re_ch, _, job_re_ch = run_job(mode="single", phase="synthesize_audio", volume_id=1, rerun=True)
        assert st_re_ch == 202 and job_re_ch["status"] == "completed"
        st_re_mg, _, job_re_mg = run_job(mode="single", phase="merge_export", volume_id=1, rerun=True)
        assert st_re_mg == 202 and job_re_mg["status"] == "completed"

        d2_rebuilt = get_detail()
        c2_new: dict[str, Any] = d2_rebuilt["chapters"][0]
        v2_new: dict[str, Any] = d2_rebuilt["merged_audio"]
        assert c2_new["audio_revision"] != c2["audio_revision"]
        assert v2_new["audio_revision"] != v2["audio_revision"]

        for stale_url in (
            str(c2["audio_url"]),
            str(c2["download_url"]),
            str(c2["timeline_url"]),
            str(v2["stream_url"]),
            str(v2["download_url"]),
            str(v2["timeline_url"]),
        ):
            st_sr, _, raw_sr = _http(srv, "GET", stale_url)
            assert st_sr == 409, (stale_url, st_sr)
            err_sr = json.loads(raw_sr.decode("utf-8"))
            assert err_sr["code"] == "stale_revision"
            assert err_sr["details"]["active_run_number"] == 2

        st_sr_rng, _, raw_sr_rng = _http(srv, "GET", str(c2["audio_url"]), headers={"Range": "bytes=0-63"})
        assert st_sr_rng == 409 and json.loads(raw_sr_rng.decode("utf-8"))["code"] == "stale_revision"

        # Fresh Run 2 pins succeed for stream, HEAD, Range, HEAD+Range, and timeline
        c2_new_id = int(c2_new["id"])
        st_ok_ch, _, body_ok_ch = _http(srv, "GET", str(c2_new["audio_url"]))
        assert st_ok_ch == 200 and body_ok_ch != run2_bytes[0]
        st_ok_head, hdr_ok_head, body_ok_head = _http(srv, "HEAD", str(c2_new["audio_url"]))
        assert st_ok_head == 200 and body_ok_head == b"" and int(hdr_ok_head["content-length"]) == len(body_ok_ch)
        st_ok_hrng, hdr_ok_hrng, body_ok_hrng = _http(
            srv, "HEAD", str(c2_new["audio_url"]), headers={"Range": "bytes=0-63"}
        )
        assert st_ok_hrng == 206 and body_ok_hrng == b"" and hdr_ok_hrng["content-length"] == "64"
        assert hdr_ok_hrng["content-range"] == f"bytes 0-63/{len(body_ok_ch)}"
        st_ok_rng, _, chunk_ok = _http(srv, "GET", str(c2_new["audio_url"]), headers={"Range": "bytes=0-63"})
        assert st_ok_rng == 206 and chunk_ok == body_ok_ch[:64]
        st_ok_tl, _, raw_ok_tl = _http(srv, "GET", str(c2_new["timeline_url"]))
        assert st_ok_tl == 200 and json.loads(raw_ok_tl.decode("utf-8"))["audio_revision"] == c2_new["audio_revision"]
        st_ok_tl_head, _, raw_ok_tl_head = _http(srv, "HEAD", str(c2_new["timeline_url"]))
        assert st_ok_tl_head == 200 and raw_ok_tl_head == b""

        # Unpinned callers remain compatible (200 / 206 / resolve_*)
        st_unp, _, body_unp = _http(srv, "GET", f"{api}/chapters/{c2_new_id}/audio")
        assert st_unp == 200 and body_unp == body_ok_ch
        st_unp_m, _, _ = _http(srv, "GET", f"{api}/audio/merged?volume_id=1", headers={"Range": "bytes=0-31"})
        assert st_unp_m == 206
        st_unp_tl, _, _ = _http(srv, "GET", f"{api}/chapters/{c2_new_id}/audio/timeline")
        assert st_unp_tl == 200
        resolved_ch_path, _ = svc.resolve_chapter_audio(root.name, c2_new_id)
        assert resolved_ch_path.is_file()
        resolved_mg_path, _ = svc.resolve_merged_audio(root.name, volume_id=1)
        assert resolved_mg_path.is_file()

        # Legacy untimed chapter timeline (no index row) also enforces rev pin
        with Project(root, create=False) as proj:
            with proj.script_transaction():
                proj.db.execute("DELETE FROM chapter_audio_index WHERE chapter=?", (c2_new_id,))
                proj.db.execute("DELETE FROM chapter_audio_cues WHERE chapter=?", (c2_new_id,))
        st_ut_stale, _, raw_ut_stale = _http(srv, "GET", str(c2["timeline_url"]))
        assert st_ut_stale == 409 and json.loads(raw_ut_stale.decode("utf-8"))["code"] == "stale_revision"
        st_ut_ok, _, raw_ut_ok = _http(srv, "GET", str(c2_new["timeline_url"]))
        assert st_ut_ok == 200
        ut_payload = json.loads(raw_ut_ok.decode("utf-8"))
        assert ut_payload["timing_available"] is False and ut_payload["audio_revision"] == c2_new["audio_revision"]
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(3)
        svc.close()


def test_whole_book_fallback_descriptor_and_all_scope_available(tmp_path: Path) -> None:
    """merged_audio.whole_book advertises pinned whole-book URLs and reflects valid fallback accurately."""
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "multi-fallback"
    ch_ids, _ = _seed_multivolume_project(proj_dir, tmp_path)

    svc = WebService(lib_dir, installed_tts_fn=lambda _e: {}, which_fn=lambda _c: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: [Voice("v1", "V1", lang)],
        decode_waveform_fn=lambda _p: (24000, 48000, bytes([20, 80, 140, 200])),
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # 1) Only Vol 1 merged -> no whole-book fallback
        tap1 = _record_merged_export(
            proj_dir,
            scope="1",
            filename="tap-0001.mp3",
            chapter_ids=ch_ids[:2],
            payload=b"VOL1-ONLY-BYTES" * 16,
        )
        d_v1_only = svc.get_project_detail("multi-fallback", volume_id=1, use_saved_volume=False)
        m_v1_only: dict[str, Any] = d_v1_only["merged_audio"]
        assert m_v1_only["available"] is True
        assert m_v1_only["all_scope_available"] is False
        assert m_v1_only["whole_book"] is None

        d_v2_only = svc.get_project_detail("multi-fallback", volume_id=2, use_saved_volume=False)
        assert d_v2_only["merged_audio"]["available"] is False
        assert d_v2_only["merged_audio"]["all_scope_available"] is False
        assert d_v2_only["merged_audio"]["whole_book"] is None

        # 2) Add valid whole-book toan-bo.mp3 while removing tap-0001.mp3 -> volume scope advertises valid fallback
        tap1.unlink()
        with Project(proj_dir, create=False) as proj:
            proj.set_setting(f"audio_export:{workflow.TARGET}:1", "")
        all_mp3 = _record_merged_export(
            proj_dir,
            scope="all",
            filename="toan-bo.mp3",
            chapter_ids=ch_ids,
            payload=b"WHOLE-BOOK-FALLBACK-BYTES" * 20,
        )
        all_bytes = all_mp3.read_bytes()

        st_det, _, raw_det = _http(
            server,
            "GET",
            "/api/projects/multi-fallback?volume_id=1",
            headers={"X-Studio-Locale": "en"},
        )
        assert st_det == 200
        det_en: dict[str, Any] = json.loads(raw_det.decode("utf-8"))
        merged_en: dict[str, Any] = det_en["merged_audio"]
        assert merged_en["available"] is False
        assert merged_en["stream_url"] is None
        assert merged_en["download_url"] is None
        assert merged_en["timeline_url"] is None
        assert merged_en["all_scope_available"] is True

        wb: dict[str, Any] = merged_en["whole_book"]
        assert isinstance(wb, dict)
        assert wb["filename"] == "toan-bo.mp3"
        assert wb["scope_label"] == "Entire book"
        wb_rev = str(wb["audio_revision"])
        assert wb_rev
        wb_stream = str(wb["stream_url"])
        wb_download = str(wb["download_url"])
        wb_timeline = str(wb["timeline_url"])
        for url in (wb_stream, wb_download, wb_timeline):
            q = _query_params(url)
            assert q["volume_id"] == ["all"]
            assert q["run"] == ["1"]
            assert q["rev"] == [wb_rev]
        assert _query_params(wb_download)["download"] == ["1"]

        # Pinned whole_book URLs stream, Range-serve, download, and return timeline cleanly
        st_ws, _, body_ws = _http(server, "GET", wb_stream)
        assert st_ws == 200 and body_ws == all_bytes
        st_wr, _, chunk_wr = _http(server, "GET", wb_stream, headers={"Range": "bytes=0-31"})
        assert st_wr == 206 and chunk_wr == all_bytes[:32]
        st_wd, hdr_wd, body_wd = _http(server, "GET", wb_download)
        assert st_wd == 200 and body_wd == all_bytes and "attachment" in hdr_wd["content-disposition"]
        st_wt, _, raw_wt = _http(server, "GET", wb_timeline)
        assert st_wt == 200 and json.loads(raw_wt.decode("utf-8"))["audio_revision"] == wb_rev

        # 3) Truncate toan-bo.mp3 to 0 bytes -> invalid fallback must NOT be advertised
        all_mp3.write_bytes(b"")
        d_broken = svc.get_project_detail("multi-fallback", volume_id=1, use_saved_volume=False)
        assert d_broken["merged_audio"]["available"] is False
        assert d_broken["merged_audio"]["all_scope_available"] is False
        assert d_broken["merged_audio"]["whole_book"] is None
        # Saved whole_book URL must not serve empty/mismatched bytes
        st_empty, _, _ = _http(server, "GET", wb_stream)
        assert st_empty in {404, 409}

        # 4) Rebuild toan-bo.mp3 with new bytes -> old whole_book URLs reject with 409 stale_revision
        _record_merged_export(
            proj_dir,
            scope="all",
            filename="toan-bo.mp3",
            chapter_ids=ch_ids,
            payload=b"WHOLE-BOOK-REBUILT-NEW-GENERATION" * 24,
        )
        st_old_wb, _, raw_old_wb = _http(server, "GET", wb_stream)
        assert st_old_wb == 409 and json.loads(raw_old_wb.decode("utf-8"))["code"] == "stale_revision"
        st_old_wb_tl, _, raw_old_wb_tl = _http(server, "GET", wb_timeline)
        assert st_old_wb_tl == 409 and json.loads(raw_old_wb_tl.decode("utf-8"))["code"] == "stale_revision"

        # 5) Both Vol 1 and whole-book present -> both descriptors have distinct pinned revisions
        _record_merged_export(
            proj_dir,
            scope="1",
            filename="tap-0001.mp3",
            chapter_ids=ch_ids[:2],
            payload=b"VOL1-COEXIST" * 16,
        )
        d_both = svc.get_project_detail("multi-fallback", volume_id=1, use_saved_volume=False)
        m_both: dict[str, Any] = d_both["merged_audio"]
        assert m_both["available"] is True
        assert m_both["all_scope_available"] is True
        assert m_both["whole_book"] is not None
        assert m_both["audio_revision"] != m_both["whole_book"]["audio_revision"]
        assert _http(server, "GET", str(m_both["stream_url"]))[0] == 200
        assert _http(server, "GET", str(m_both["whole_book"]["stream_url"]))[0] == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_atomic_handle_swap_malformed_pins_and_scoped_permissions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Atomic open/fstat validation catches concurrent swaps; malformed pins return 400; symlinks return 403."""
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "atomic-pin"
    ch_ids, ch_paths = _seed_multivolume_project(proj_dir, tmp_path)
    merged_path = _record_merged_export(
        proj_dir,
        scope="all",
        filename="toan-bo.mp3",
        chapter_ids=ch_ids,
        payload=b"MERGED-ATOMIC-BYTES" * 20,
    )

    decode_hook: list[Callable[[Path], None]] = []

    def guarded_decode(path: Path) -> tuple[int, int, bytes]:
        if decode_hook:
            fn = decode_hook.pop(0)
            fn(path)
        return (24000, 48000, bytes([10, 40, 90, 180]))

    svc = WebService(lib_dir, installed_tts_fn=lambda _e: {}, which_fn=lambda _c: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: [Voice("v1", "V1", lang)],
        decode_waveform_fn=guarded_decode,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # 1) open_*_stream yields OpenedAudioStream with open handle matching fstat and closes on exit
        with svc.open_chapter_audio_stream("atomic-pin", ch_ids[0]) as stream:
            assert isinstance(stream, OpenedAudioStream)
            assert not stream.handle.closed
            fst = os.fstat(stream.handle.fileno())
            assert fst.st_size == stream.file_size
            assert fst.st_mtime_ns == stream.file_mtime_ns
            assert stream.active_run_number == 1
            assert stream.audio_revision
            saved_handle = stream.handle
        assert saved_handle.closed

        # 2) Concurrent file replacement detected atomically via samestat mismatch in open_chapter_audio_stream
        orig_samestat = os.path.samestat

        def fake_samestat(_a: os.stat_result, _b: os.stat_result) -> bool:
            return False

        monkeypatch.setattr(os.path, "samestat", fake_samestat)
        with pytest.raises(WebServiceError) as exc_swap:
            with svc.open_chapter_audio_stream("atomic-pin", ch_ids[0]):
                pass
        assert exc_swap.value.status == 409 and exc_swap.value.code == "stale_revision"
        with pytest.raises(WebServiceError) as exc_tl_swap:
            controller.get_chapter_audio_timeline("atomic-pin", ch_ids[0])
        assert exc_tl_swap.value.status == 409 and exc_tl_swap.value.code == "stale_revision"
        monkeypatch.setattr(os.path, "samestat", orig_samestat)

        # 3) Concurrent mutation during timeline waveform decode -> 409 stale_revision and cache NOT poisoned
        def mutate_during_decode(path: Path) -> None:
            path.write_bytes(b"ID3" + b"MUTATED-DURING-DECODE" * 30)

        decode_hook.append(mutate_during_decode)
        st_race, _, raw_race = _http(server, "GET", "/api/projects/atomic-pin/audio/merged/timeline?volume_id=all")
        assert st_race == 409
        assert json.loads(raw_race.decode("utf-8"))["code"] == "stale_revision"
        assert len(controller._waveform_cache) == 0  # pyright: ignore[reportPrivateUsage]

        # Re-record valid receipt for updated file -> subsequent request succeeds cleanly
        _record_merged_export(
            proj_dir,
            scope="all",
            filename="toan-bo.mp3",
            chapter_ids=ch_ids,
            payload=b"MERGED-POST-RACE-BYTES" * 24,
        )
        st_after, _, raw_after = _http(server, "GET", "/api/projects/atomic-pin/audio/merged/timeline?volume_id=all")
        assert st_after == 200 and json.loads(raw_after.decode("utf-8"))["audio_revision"]

        # 4) Malformed run/rev query parameters return 400
        for bad_run in ("0", "-2", "abc", "", "1&run=2"):
            for base in (
                f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio",
                f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio/timeline",
                "/api/projects/atomic-pin/audio/merged?volume_id=all",
                "/api/projects/atomic-pin/audio/merged/timeline?volume_id=all",
            ):
                sep = "&" if "?" in base else "?"
                st_br, _, raw_br = _http(server, "GET", f"{base}{sep}run={bad_run}")
                assert st_br == 400, (base, bad_run, st_br)
                assert json.loads(raw_br.decode("utf-8"))["code"] == "invalid_expected_run"

        for bad_rev in ("", "%20", "bad%20rev", "a&rev=b"):
            for base in (
                f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio",
                f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio/timeline",
                "/api/projects/atomic-pin/audio/merged?volume_id=all",
                "/api/projects/atomic-pin/audio/merged/timeline?volume_id=all",
            ):
                sep = "&" if "?" in base else "?"
                st_bv, _, raw_bv = _http(server, "GET", f"{base}{sep}rev={bad_rev}")
                assert st_bv == 400, (base, bad_rev, st_bv)
                assert json.loads(raw_bv.decode("utf-8"))["code"] == "invalid_revision"

        # 5) Scoped permission checks: single consolidated policy in web.service rejects symlinks across streams & timelines
        ch1_path = ch_paths[ch_ids[0]].resolve()
        merged_resolved = merged_path.resolve()
        orig_svc_reparse = web_service_mod._is_reparse_or_symlink  # pyright: ignore[reportPrivateUsage]

        def fake_svc_reparse(p: Path) -> bool:
            return True if p.resolve() in {ch1_path, merged_resolved} else orig_svc_reparse(p)

        monkeypatch.setattr(web_service_mod, "_is_reparse_or_symlink", fake_svc_reparse)
        for endpoint in (
            f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio",
            f"/api/projects/atomic-pin/chapters/{ch_ids[0]}/audio/timeline",
            "/api/projects/atomic-pin/audio/merged?volume_id=all",
            "/api/projects/atomic-pin/audio/merged/timeline?volume_id=all",
        ):
            st_sym, _, raw_sym = _http(server, "GET", endpoint)
            assert st_sym == 403, (endpoint, st_sym)
            assert json.loads(raw_sym.decode("utf-8"))["code"] == "forbidden_path"
        monkeypatch.setattr(web_service_mod, "_is_reparse_or_symlink", orig_svc_reparse)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_equal_size_mtime_post_commit_backup_replacement_and_digest_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real FFmpeg: equal-size+mtime overwrite is rejected across all pinned media routes without re-hashing cached polls/ranges."""
    audio_integrity.clear_digest_cache()
    svc, srv, th, state, root = phase._build_service_and_server(tmp_path, monkeypatch)  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(backend, "encode_chapter", audio.encode_chapter)
    monkeypatch.setattr(workflow, "merge_chapters", audio.merge_chapters)
    api = f"/api/projects/{root.name}"

    def run_job(**body: Any) -> tuple[int, dict[str, Any], dict[str, Any]]:
        return phase._run_and_wait(svc, srv, root.name, body)  # pyright: ignore[reportPrivateUsage]

    def get_detail(volume_id: int) -> dict[str, Any]:
        st, _, raw = _http(srv, "GET", f"{api}?volume_id={volume_id}")
        assert st == 200
        return json.loads(raw.decode("utf-8"))

    try:
        # Produce real FFmpeg Volume 1 and Volume 2 merged MP3s with distinct content.
        assert run_job(mode="continue", volume_id=1)[2]["status"] == "completed"
        state["tts_gen"] = 5
        assert run_job(mode="continue", volume_id=2)[2]["status"] == "completed"

        with Project(root, create=False) as proj:
            vol1_path = proj.audio_path(1, workflow.TARGET).with_name("tap-0001.mp3")
            vol2_path = proj.audio_path(1, workflow.TARGET).with_name("tap-0002.mp3")
            vol1_bytes = vol1_path.read_bytes()
            vol2_bytes = vol2_path.read_bytes()
            orig_st = vol1_path.stat()
            vol1_sha = hashlib.sha256(vol1_bytes).hexdigest()
            vol2_sha = hashlib.sha256(vol2_bytes).hexdigest()
            assert vol1_sha != vol2_sha
            assert proj.merged_export_digest(workflow.TARGET, "1") == vol1_sha
            assert proj.merged_export_digest(workflow.TARGET, "2") == vol2_sha
            # Construct an equal-size backup derived from Volume 2 bytes (matching real equal-length MP3s).
            if len(vol2_bytes) == len(vol1_bytes):
                equal_size_replacement = vol2_bytes
            elif len(vol2_bytes) > len(vol1_bytes):
                equal_size_replacement = vol2_bytes[: len(vol1_bytes)]
            else:
                equal_size_replacement = vol2_bytes + b"\x00" * (len(vol1_bytes) - len(vol2_bytes))
            assert len(equal_size_replacement) == len(vol1_bytes)
            assert hashlib.sha256(equal_size_replacement).hexdigest() != vol1_sha

        d1_before = get_detail(1)
        m1 = d1_before["merged_audio"]
        assert m1["available"] is True
        stream_url = str(m1["stream_url"])
        download_url = str(m1["download_url"])
        timeline_url = str(m1["timeline_url"])

        # Prime the digest cache once, then assert repeated polls, HEADs, and 206 Range chunks do NOT re-hash.
        st_s0, _, body_s0 = _http(srv, "GET", stream_url)
        assert st_s0 == 200 and body_s0 == vol1_bytes

        hash_calls = 0
        orig_file_digest = hashlib.file_digest

        def counting_file_digest(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hash_calls
            hash_calls += 1
            return orig_file_digest(fileobj, digest, *args, **kwargs)

        monkeypatch.setattr(hashlib, "file_digest", counting_file_digest)
        for offset in (0, 64, 128, 256, 512):
            st_r, _, chunk = _http(srv, "GET", stream_url, headers={"Range": f"bytes={offset}-{offset + 63}"})
            assert st_r == 206 and chunk == vol1_bytes[offset : offset + 64]
            st_hr, _, body_hr = _http(srv, "HEAD", stream_url, headers={"Range": f"bytes={offset}-{offset + 63}"})
            assert st_hr == 206 and body_hr == b""
        st_dl, hdr_dl, body_dl = _http(srv, "GET", download_url)
        assert st_dl == 200 and body_dl == vol1_bytes and "attachment" in hdr_dl["content-disposition"]
        st_dl_h, _, body_dl_h = _http(srv, "HEAD", download_url)
        assert st_dl_h == 200 and body_dl_h == b""
        st_tl, _, raw_tl = _http(srv, "GET", timeline_url)
        assert st_tl == 200 and json.loads(raw_tl.decode("utf-8"))["audio_revision"] == m1["audio_revision"]
        st_tl_h, _, body_tl_h = _http(srv, "HEAD", timeline_url)
        assert st_tl_h == 200 and body_tl_h == b""
        assert get_detail(1)["merged_audio"]["available"] is True
        assert hash_calls == 0

        # Post-commit in-place replacement with equal size AND restored original mtime_ns!
        vol1_path.write_bytes(equal_size_replacement)
        os.utime(vol1_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        replaced_st = vol1_path.stat()
        assert replaced_st.st_size == orig_st.st_size
        assert replaced_st.st_mtime_ns == orig_st.st_mtime_ns

        # Detail and ALL pinned stream/download/Range/HEAD/timeline routes MUST reject and NEVER serve replaced bytes.
        d1_after = get_detail(1)
        assert d1_after["merged_audio"]["available"] is False
        assert d1_after["merged_audio"]["audio_revision"] == ""
        assert get_detail(2)["merged_audio"]["available"] is True
        assert hash_calls >= 1

        for url in (stream_url, download_url):
            st_g, _, body_g = _http(srv, "GET", url)
            assert st_g == 404 and json.loads(body_g.decode("utf-8"))["code"] == "merged_audio_not_available"
            assert body_g != equal_size_replacement
            st_h, _, body_h = _http(srv, "HEAD", url)
            assert st_h == 404 and body_h == b""
            st_gr, _, body_gr = _http(srv, "GET", url, headers={"Range": "bytes=0-63"})
            assert st_gr == 404 and body_gr != equal_size_replacement[:64]
            st_hr, _, body_hr = _http(srv, "HEAD", url, headers={"Range": "bytes=0-63"})
            assert st_hr == 404 and body_hr == b""

        st_tla, _, raw_tla = _http(srv, "GET", timeline_url)
        assert st_tla == 404 and json.loads(raw_tla.decode("utf-8"))["code"] == "merged_audio_not_available"
        st_tlah, _, body_tlah = _http(srv, "HEAD", timeline_url)
        assert st_tlah == 404 and body_tlah == b""

        # Same-stat rebuild with a fresh valid receipt changes rev so old pinned URL fails with 409 stale_revision!
        with Project(root, create=False) as proj:
            raw_r = json.loads(proj.setting(f"audio_export:{workflow.TARGET}:1"))
            raw_r["sha256"] = hashlib.sha256(equal_size_replacement).hexdigest()
            proj.set_setting(f"audio_export:{workflow.TARGET}:1", json.dumps(raw_r))
        d1_rebuilt = get_detail(1)
        assert d1_rebuilt["merged_audio"]["available"] is True
        assert d1_rebuilt["merged_audio"]["audio_revision"] != m1["audio_revision"]
        st_old_rev, _, raw_old_rev = _http(srv, "GET", stream_url)
        assert st_old_rev == 409 and json.loads(raw_old_rev.decode("utf-8"))["code"] == "stale_revision"
        st_old_rev_tl, _, raw_old_rev_tl = _http(srv, "GET", timeline_url)
        assert st_old_rev_tl == 409 and json.loads(raw_old_rev_tl.decode("utf-8"))["code"] == "stale_revision"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(3)
        svc.close()


def test_concurrent_equal_stat_swap_malformed_digest_and_legacy_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify opened-fd digest check on concurrent equal-stat swaps, fail-closed malformed digests, and legacy receipts."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "digest-edge"
    ch_ids, _ = _seed_multivolume_project(proj_dir, tmp_path)

    orig_payload = b"EQUAL-SIZE-ORIGINAL-CONTENT-A" * 20
    alt_payload = b"EQUAL-SIZE-REPLACED-CONTENT-B" * 20
    assert len(orig_payload) == len(alt_payload)

    merged_path = _record_merged_export(
        proj_dir,
        scope="all",
        filename="toan-bo.mp3",
        chapter_ids=ch_ids,
        payload=orig_payload,
    )
    orig_bytes = merged_path.read_bytes()
    orig_sha = hashlib.sha256(orig_bytes).hexdigest()
    orig_st = merged_path.stat()

    # Attach valid sha256 to receipt
    with Project(proj_dir, create=False) as proj:
        rec = json.loads(proj.setting(f"audio_export:{workflow.TARGET}:all"))
        rec["sha256"] = orig_sha
        proj.set_setting(f"audio_export:{workflow.TARGET}:all", json.dumps(rec))

    decode_hook: list[Callable[[Path], None]] = []

    def guarded_decode(path: Path) -> tuple[int, int, bytes]:
        if decode_hook:
            decode_hook.pop(0)(path)
        return (24000, 48000, bytes([15, 60, 120, 210]))

    svc = WebService(lib_dir, installed_tts_fn=lambda _e: {}, which_fn=lambda _c: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: [Voice("v1", "V1", lang)],
        decode_waveform_fn=guarded_decode,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        detail = svc.get_project_detail("digest-edge", volume_id=None, use_saved_volume=False)
        stream_url = str(detail["merged_audio"]["stream_url"])
        timeline_url = str(detail["merged_audio"]["timeline_url"])

        # 1) Concurrent equal-size + equal-mtime overwrite right during timeline waveform decode -> 409 stale_revision!
        def overwrite_same_stat(path: Path) -> None:
            st0 = path.stat()
            path.write_bytes(b"ID3" + alt_payload)
            os.utime(path, ns=(st0.st_atime_ns, st0.st_mtime_ns))

        decode_hook.append(overwrite_same_stat)
        st_tl_race, _, raw_tl_race = _http(server, "GET", timeline_url)
        assert st_tl_race == 409
        assert json.loads(raw_tl_race.decode("utf-8"))["code"] == "stale_revision"
        assert len(controller._waveform_cache) == 0  # pyright: ignore[reportPrivateUsage]

        # Restore original bytes & mtime
        merged_path.write_bytes(orig_bytes)
        os.utime(merged_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        assert _http(server, "GET", stream_url)[0] == 200

        # 2) Concurrent equal-size + equal-mtime swap AFTER scope resolution and BEFORE open_merged_audio_stream opens fd!
        orig_resolve = svc._resolve_current_merged_audio  # pyright: ignore[reportPrivateUsage]

        def swap_after_resolve(*args: Any, **kwargs: Any) -> Path | None:
            res = orig_resolve(*args, **kwargs)
            if res is not None:
                overwrite_same_stat(res)
            return res

        monkeypatch.setattr(svc, "_resolve_current_merged_audio", swap_after_resolve)
        st_toctou, _, raw_toctou = _http(server, "GET", stream_url)
        assert st_toctou == 409
        assert json.loads(raw_toctou.decode("utf-8"))["code"] == "stale_revision"
        monkeypatch.setattr(svc, "_resolve_current_merged_audio", orig_resolve)

        # Restore original bytes & mtime
        merged_path.write_bytes(orig_bytes)
        os.utime(merged_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

        # 3) Malformed sha256 in receipt MUST fail closed (never treated as legacy absence)
        with Project(proj_dir, create=False) as proj:
            rec_bad = json.loads(proj.setting(f"audio_export:{workflow.TARGET}:all"))
            rec_bad["sha256"] = "not-a-valid-sha256"
            proj.set_setting(f"audio_export:{workflow.TARGET}:all", json.dumps(rec_bad))
        d_bad = svc.get_project_detail("digest-edge", volume_id=None, use_saved_volume=False)
        assert d_bad["merged_audio"]["available"] is False
        assert d_bad["merged_audio"]["all_scope_available"] is False
        assert d_bad["merged_audio"]["whole_book"] is None

        # Even if scope resolution is bypassed, opened-fd validation fails closed with 409 stale_revision!
        def return_merged(*_a: Any, **_kw: Any) -> Path:
            return merged_path

        monkeypatch.setattr(svc, "_resolve_current_merged_audio", return_merged)
        st_bad_fd, _, raw_bad_fd = _http(server, "GET", "/api/projects/digest-edge/audio/merged?volume_id=all")
        assert st_bad_fd == 409 and json.loads(raw_bad_fd.decode("utf-8"))["code"] == "stale_revision"
        st_bad_tl, _, raw_bad_tl = _http(server, "GET", "/api/projects/digest-edge/audio/merged/timeline?volume_id=all")
        assert st_bad_tl == 409 and json.loads(raw_bad_tl.decode("utf-8"))["code"] == "stale_revision"
        monkeypatch.setattr(svc, "_resolve_current_merged_audio", orig_resolve)

        # 4) Legacy metadata-only receipt omitting 'sha256' remains fully playable and pinnable
        with Project(proj_dir, create=False) as proj:
            rec_leg = json.loads(proj.setting(f"audio_export:{workflow.TARGET}:all"))
            rec_leg.pop("sha256", None)
            proj.set_setting(f"audio_export:{workflow.TARGET}:all", json.dumps(rec_leg))
            assert proj.merged_export_digest(workflow.TARGET, "all") is None
        d_leg = svc.get_project_detail("digest-edge", volume_id=None, use_saved_volume=False)
        m_leg = d_leg["merged_audio"]
        assert m_leg["available"] is True
        assert m_leg["all_scope_available"] is True
        st_ls, _, body_ls = _http(server, "GET", str(m_leg["stream_url"]))
        assert st_ls == 200 and body_ls == orig_bytes
        st_lr, _, chunk_lr = _http(server, "GET", str(m_leg["stream_url"]), headers={"Range": "bytes=0-31"})
        assert st_lr == 206 and chunk_lr == orig_bytes[:32]
        st_lt, _, raw_lt = _http(server, "GET", str(m_leg["timeline_url"]))
        assert st_lt == 200 and json.loads(raw_lt.decode("utf-8"))["audio_revision"] == m_leg["audio_revision"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_real_ffmpeg_chapter_same_stat_restore_persisted_and_legacy_pinning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real FFmpeg: persisted & legacy chapter/merged same-stat restore rejects old pins with zero writes on unchanged legacy reads."""
    audio_integrity.clear_digest_cache()
    svc, srv, th, state, root = phase._build_service_and_server(tmp_path, monkeypatch)  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(backend, "encode_chapter", audio.encode_chapter)
    monkeypatch.setattr(workflow, "merge_chapters", audio.merge_chapters)
    api = f"/api/projects/{root.name}"

    def run_job(**body: Any) -> tuple[int, dict[str, Any], dict[str, Any]]:
        return phase._run_and_wait(svc, srv, root.name, body)  # pyright: ignore[reportPrivateUsage]

    def get_detail(volume_id: int) -> dict[str, Any]:
        st, _, raw = _http(srv, "GET", f"{api}?volume_id={volume_id}")
        assert st == 200
        return json.loads(raw.decode("utf-8"))

    def make_equal_size(source: bytes, target_len: int) -> bytes:
        if len(source) == target_len:
            return source
        if len(source) > target_len:
            return source[:target_len]
        return source + b"\x00" * (target_len - len(source))

    try:
        # 1) Generate real FFmpeg Vol 1 (ch1) and Vol 2 (ch2) chapters + merged MP3s.
        assert run_job(mode="continue", volume_id=1)[2]["status"] == "completed"
        state["tts_gen"] = 9
        assert run_job(mode="continue", volume_id=2)[2]["status"] == "completed"

        with Project(root, create=False) as proj:
            vol1_chs = [c for c in proj.chapters() if c.volume_id == 1]
            vol2_chs = [c for c in proj.chapters() if c.volume_id == 2]
            ch1_id = vol1_chs[0].id
            ch2_id = vol2_chs[0].id
            ch1_path = proj.audio_path(ch1_id, workflow.TARGET)
            ch2_path = proj.audio_path(ch2_id, workflow.TARGET)
            vol1_merged_path = ch1_path.with_name("tap-0001.mp3")
            vol2_merged_path = ch1_path.with_name("tap-0002.mp3")

            ch1_bytes = ch1_path.read_bytes()
            ch2_bytes = ch2_path.read_bytes()
            ch1_st = ch1_path.stat()
            ch1_sha = hashlib.sha256(ch1_bytes).hexdigest()
            assert proj.chapter_audio_digest(ch1_id, workflow.TARGET) == ch1_sha

            alt_ch_bytes = make_equal_size(ch2_bytes, len(ch1_bytes))
            assert len(alt_ch_bytes) == len(ch1_bytes)
            assert hashlib.sha256(alt_ch_bytes).hexdigest() != ch1_sha

            vol1_merged_bytes = vol1_merged_path.read_bytes()
            vol2_merged_bytes = vol2_merged_path.read_bytes()
            alt_merged_bytes = make_equal_size(vol2_merged_bytes, len(vol1_merged_bytes))
            assert hashlib.sha256(alt_merged_bytes).hexdigest() != hashlib.sha256(vol1_merged_bytes).hexdigest()

        # Part A: Persisted chapter receipt -> cached Range/HEAD/timeline hit 0 re-hashes; same-stat overwrite rejects all old pins.
        d_persisted = get_detail(1)
        c1_p: dict[str, Any] = next(c for c in d_persisted["chapters"] if c["id"] == ch1_id)
        assert c1_p["audio_ready"] is True
        ch_audio_url = str(c1_p["audio_url"])
        ch_dl_url = str(c1_p["download_url"])
        ch_tl_url = str(c1_p["timeline_url"])

        # Prime digest cache, then assert 0 file_digest calls on repeated Range/HEAD/download/timeline/detail requests.
        st_p0, _, body_p0 = _http(srv, "GET", ch_audio_url)
        assert st_p0 == 200 and body_p0 == ch1_bytes

        hash_calls = 0
        orig_file_digest = hashlib.file_digest

        def counting_file_digest(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hash_calls
            hash_calls += 1
            return orig_file_digest(fileobj, digest, *args, **kwargs)

        monkeypatch.setattr(hashlib, "file_digest", counting_file_digest)
        for rng in ("bytes=0-63", "bytes=192-255", "bytes=512-575"):
            st_r, _, chunk = _http(srv, "GET", ch_audio_url, headers={"Range": rng})
            lo, hi = (int(x) for x in rng.removeprefix("bytes=").split("-"))
            assert st_r == 206 and chunk == ch1_bytes[lo : hi + 1]
            st_hr, _, body_hr = _http(srv, "HEAD", ch_audio_url, headers={"Range": rng})
            assert st_hr == 206 and body_hr == b""
        assert _http(srv, "GET", ch_dl_url)[2] == ch1_bytes
        assert _http(srv, "HEAD", ch_dl_url)[0] == 200
        st_ptl, _, raw_ptl = _http(srv, "GET", ch_tl_url)
        assert st_ptl == 200 and json.loads(raw_ptl.decode("utf-8"))["audio_revision"] == c1_p["audio_revision"]
        assert _http(srv, "HEAD", ch_tl_url)[0] == 200
        assert get_detail(1)["chapters"][0]["audio_ready"] is True
        assert hash_calls == 0

        # Replace ch1 MP3 in-place with equal-size alt_ch_bytes preserving exact original mtime_ns!
        ch1_path.write_bytes(alt_ch_bytes)
        os.utime(ch1_path, ns=(ch1_st.st_atime_ns, ch1_st.st_mtime_ns))
        assert ch1_path.stat().st_size == ch1_st.st_size
        assert ch1_path.stat().st_mtime_ns == ch1_st.st_mtime_ns

        d_after_ch_tamper = get_detail(1)
        c1_after: dict[str, Any] = next(c for c in d_after_ch_tamper["chapters"] if c["id"] == ch1_id)
        assert c1_after["audio_ready"] is False
        assert c1_after["audio_revision"] == ""
        assert c1_after["audio_url"] is None
        assert hash_calls >= 1

        for url in (ch_audio_url, ch_dl_url):
            st_g, _, body_g = _http(srv, "GET", url)
            assert st_g == 404 and json.loads(body_g.decode("utf-8"))["code"] == "audio_not_available"
            assert body_g != alt_ch_bytes
            assert _http(srv, "HEAD", url)[0] == 404
            st_gr, _, body_gr = _http(srv, "GET", url, headers={"Range": "bytes=192-255"})
            assert st_gr == 404 and body_gr != alt_ch_bytes[192:256]
            assert _http(srv, "HEAD", url, headers={"Range": "bytes=192-255"})[0] == 404
        st_tl_t, _, raw_tl_t = _http(srv, "GET", ch_tl_url)
        assert st_tl_t == 404 and json.loads(raw_tl_t.decode("utf-8"))["code"] == "audio_not_available"
        assert _http(srv, "HEAD", ch_tl_url)[0] == 404

        # Normal synthesize_audio retry repairs the tampered same-stat chapter!
        state["tts_gen"] = 14
        st_retry, _, job_retry = run_job(mode="single", phase="synthesize_audio", volume_id=1)
        assert st_retry == 202 and job_retry["status"] == "completed"
        st_remerge, _, job_remerge = run_job(mode="single", phase="merge_export", volume_id=1)
        assert st_remerge == 202 and job_remerge["status"] == "completed"

        d_repaired = get_detail(1)
        c1_rep: dict[str, Any] = next(c for c in d_repaired["chapters"] if c["id"] == ch1_id)
        assert c1_rep["audio_ready"] is True
        assert c1_rep["audio_revision"] != c1_p["audio_revision"]
        # Old pinned URLs from before repair fail with 409 stale_revision
        assert _http(srv, "GET", ch_audio_url)[0] == 409
        assert _http(srv, "GET", ch_tl_url)[0] == 409
        # Fresh repaired URLs succeed
        repaired_ch1_bytes = ch1_path.read_bytes()
        assert _http(srv, "GET", str(c1_rep["audio_url"]))[2] == repaired_ch1_bytes

        # Part B: Legacy unreceipted chapter AND legacy merged (no persisted digests) -> zero writes on read,
        # pinned URLs capture observed content digest, and equal-stat overwrite fails old pins with 409 stale_revision!
        with Project(root, create=False) as proj:
            proj.set_setting(f"chapter_audio_receipt:{workflow.TARGET}:{ch1_id}", "")
            raw_m = json.loads(proj.setting(f"audio_export:{workflow.TARGET}:1"))
            raw_m.pop("sha256", None)
            proj.set_setting(f"audio_export:{workflow.TARGET}:1", json.dumps(raw_m))
            assert proj.chapter_audio_digest(ch1_id, workflow.TARGET) is None
            assert proj.merged_export_digest(workflow.TARGET, "1") is None

        db_path = root / "project.db"
        db_before_st = db_path.stat()
        ch1_leg_bytes = ch1_path.read_bytes()
        ch1_leg_st = ch1_path.stat()
        m1_leg_bytes = vol1_merged_path.read_bytes()
        m1_leg_st = vol1_merged_path.stat()
        alt_leg_ch = make_equal_size(ch2_bytes, len(ch1_leg_bytes))
        alt_leg_m1 = make_equal_size(vol2_merged_bytes, len(m1_leg_bytes))
        assert hashlib.sha256(alt_leg_ch).hexdigest() != hashlib.sha256(ch1_leg_bytes).hexdigest()
        assert hashlib.sha256(alt_leg_m1).hexdigest() != hashlib.sha256(m1_leg_bytes).hexdigest()

        d_leg = get_detail(1)
        c1_leg: dict[str, Any] = next(c for c in d_leg["chapters"] if c["id"] == ch1_id)
        m1_leg: dict[str, Any] = d_leg["merged_audio"]
        assert c1_leg["audio_ready"] is True and m1_leg["available"] is True
        leg_ch_url = str(c1_leg["audio_url"])
        leg_ch_dl = str(c1_leg["download_url"])
        leg_ch_tl = str(c1_leg["timeline_url"])
        leg_m_url = str(m1_leg["stream_url"])
        leg_m_dl = str(m1_leg["download_url"])
        leg_m_tl = str(m1_leg["timeline_url"])

        # Prime & verify zero re-hashing + zero DB writes on unchanged legacy reads!
        assert _http(srv, "GET", leg_ch_url)[2] == ch1_leg_bytes
        assert _http(srv, "GET", leg_m_url)[2] == m1_leg_bytes
        hash_calls = 0
        for rng in ("bytes=0-63", "bytes=192-255"):
            lo, hi = (int(x) for x in rng.removeprefix("bytes=").split("-"))
            st_lc, _, b_lc = _http(srv, "GET", leg_ch_url, headers={"Range": rng})
            assert st_lc == 206 and b_lc == ch1_leg_bytes[lo : hi + 1]
            st_lm, _, b_lm = _http(srv, "GET", leg_m_url, headers={"Range": rng})
            assert st_lm == 206 and b_lm == m1_leg_bytes[lo : hi + 1]
        assert _http(srv, "GET", leg_ch_tl)[0] == 200
        assert _http(srv, "GET", leg_m_tl)[0] == 200
        assert get_detail(1)["chapters"][0]["audio_revision"] == c1_leg["audio_revision"]
        assert hash_calls == 0
        assert db_path.stat().st_mtime_ns == db_before_st.st_mtime_ns
        assert db_path.stat().st_size == db_before_st.st_size

        # Overwrite BOTH legacy chapter and legacy merged MP3 in-place with equal size & restored mtime_ns!
        ch1_path.write_bytes(alt_leg_ch)
        os.utime(ch1_path, ns=(ch1_leg_st.st_atime_ns, ch1_leg_st.st_mtime_ns))
        vol1_merged_path.write_bytes(alt_leg_m1)
        os.utime(vol1_merged_path, ns=(m1_leg_st.st_atime_ns, m1_leg_st.st_mtime_ns))
        assert ch1_path.stat().st_size == ch1_leg_st.st_size
        assert ch1_path.stat().st_mtime_ns == ch1_leg_st.st_mtime_ns
        assert vol1_merged_path.stat().st_size == m1_leg_st.st_size
        assert vol1_merged_path.stat().st_mtime_ns == m1_leg_st.st_mtime_ns

        # Every previously issued legacy pinned URL MUST reject with 409 stale_revision (GET/HEAD/Range/download/timeline)!
        for url in (leg_ch_url, leg_ch_dl, leg_m_url, leg_m_dl):
            st_g, _, body_g = _http(srv, "GET", url)
            assert st_g == 409 and json.loads(body_g.decode("utf-8"))["code"] == "stale_revision"
            assert body_g not in {alt_leg_ch, alt_leg_m1}
            assert _http(srv, "HEAD", url)[0] == 409
            st_r, _, body_r = _http(srv, "GET", url, headers={"Range": "bytes=192-255"})
            assert st_r == 409 and json.loads(body_r.decode("utf-8"))["code"] == "stale_revision"
            assert _http(srv, "HEAD", url, headers={"Range": "bytes=192-255"})[0] == 409
        for url in (leg_ch_tl, leg_m_tl):
            st_tl_l, _, raw_tl_l = _http(srv, "GET", url)
            assert st_tl_l == 409 and json.loads(raw_tl_l.decode("utf-8"))["code"] == "stale_revision"
            assert _http(srv, "HEAD", url)[0] == 409

        # Reloading detail on unreceipted legacy archive issues NEW revisions bound to current bytes (zero DB writes).
        d_leg_fresh = get_detail(1)
        c1_leg_fresh: dict[str, Any] = next(c for c in d_leg_fresh["chapters"] if c["id"] == ch1_id)
        m1_leg_fresh: dict[str, Any] = d_leg_fresh["merged_audio"]
        assert c1_leg_fresh["audio_ready"] is True
        assert c1_leg_fresh["audio_revision"] != c1_leg["audio_revision"]
        assert m1_leg_fresh["available"] is True
        assert m1_leg_fresh["audio_revision"] != m1_leg["audio_revision"]
        assert _http(srv, "GET", str(c1_leg_fresh["audio_url"]))[2] == alt_leg_ch
        assert _http(srv, "GET", str(m1_leg_fresh["stream_url"]))[2] == alt_leg_m1
        assert db_path.stat().st_mtime_ns == db_before_st.st_mtime_ns

        # Part C: Malformed chapter receipt fails closed (never falls back to legacy absence).
        with Project(root, create=False) as proj:
            proj.set_setting(f"chapter_audio_receipt:{workflow.TARGET}:{ch1_id}", "{not-valid-json")
            assert proj.chapter_audio_digest(ch1_id, workflow.TARGET) == audio_integrity.INVALID_AUDIO_DIGEST
        d_bad_ch = get_detail(1)
        c1_bad: dict[str, Any] = next(c for c in d_bad_ch["chapters"] if c["id"] == ch1_id)
        assert c1_bad["audio_ready"] is False and c1_bad["audio_url"] is None
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(3)
        svc.close()
