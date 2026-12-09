"""Focused tests for language-pinned media URLs, retained 'previous' merged exports, reset/delete cleanup, and commercial download provenance."""

from __future__ import annotations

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
from story_audiobook.projects import (
    audio_integrity,
    commercial_provenance,
    edition_exports,
    editions,
    project_runs,
    volume_delete,
    volume_runs,
    volume_state,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import commercial_voices
from story_audiobook.speech.local_tts import Voice
from story_audiobook.web import service as web_service_mod
from story_audiobook.web.http_server import WebServer, create_server
from story_audiobook.web.service import WebService
from story_audiobook.web.studio import WebStudioController


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
    req_headers: dict[str, str] = {"Host": f"127.0.0.1:{server.server_port}"}
    if headers:
        req_headers.update(headers)
    try:
        conn.request(method, path, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _query_params(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query, keep_blank_values=True)


def _write_fake_mp3(path: Path, payload: bytes) -> tuple[bytes, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"ID3" + payload
    path.write_bytes(data)
    return data, hashlib.sha256(data).hexdigest()


def _seed_multilingual_project(
    root: Path,
    tmp_path: Path,
    *,
    volumes: int = 1,
) -> tuple[list[int], dict[int, Path]]:
    src1 = tmp_path / "vol1.txt"
    src1.write_text("Chapter 1 original English text.\nChapter 2 original English text.", encoding="utf-8")
    src2 = tmp_path / "vol2.txt"
    src2.write_text("Chapter 3 original English text.", encoding="utf-8")

    ch_ids: list[int] = []
    source_paths: dict[int, Path] = {}
    with Project(root, create=True) as proj:
        proj.set_setting("project_title", "Multilingual Archive Test")
        proj.set_setting("source_language", "en")
        editions.set_selected_edition_language(proj, "en")
        editions.record_volume_source_language(proj, 1, "en", origin="manual")
        proj.append_volume(
            src1,
            [
                DraftChapter("Chapter 1", "Chapter 1 original English text."),
                DraftChapter("Chapter 2", "Chapter 2 original English text."),
            ],
        )
        if volumes >= 2:
            editions.record_volume_source_language(proj, 2, "en", origin="manual")
            proj.append_volume(
                src2,
                [DraftChapter("Chapter 3", "Chapter 3 original English text.")],
            )
        for ch in proj.chapters():
            ch_ids.append(ch.id)
            with proj.script_transaction():
                proj.apply_analysis(
                    ch.id,
                    0,
                    len(ch.text),
                    [AnalysisSpan(0, len(ch.text), "narrator", "")],
                    [],
                    {},
                )
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' "
                    "WHERE chapter=?",
                    (ch.id,),
                )
                proj.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "analyze", "", "done"),
                )
        for vol_id, rel in proj.db.execute("SELECT id, source_path FROM volumes ORDER BY id").fetchall():
            if rel:
                source_paths[int(vol_id)] = proj.root / str(rel)
    return ch_ids, source_paths


def _populate_edition_audio(
    root: Path,
    *,
    language: str,
    chapter_ids: list[int],
    tag: str,
    scope: str = "all",
) -> tuple[dict[int, tuple[Path, bytes, str]], Path, bytes, str]:
    ch_info: dict[int, tuple[Path, bytes, str]] = {}
    with Project(root, create=False) as proj:
        rows: list[list[Any]] = []
        for cid in chapter_ids:
            spans = proj.spans(cid)
            with proj.script_transaction():
                proj.save_generated(
                    cid,
                    language,
                    {s.id: f"[{language}:{tag}] chapter {cid} span {s.id}" for s in spans},
                )
                proj.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (cid, "translate", language, "done"),
                )
                fp = f"fp-{language}-{tag}-ch{cid}"
                proj.db.execute(
                    "INSERT OR REPLACE INTO audio VALUES (?,?,?,1)",
                    (cid, language, fp),
                )
            p = proj.audio_path(cid, language)
            raw_bytes, sha = _write_fake_mp3(
                p,
                (f"{language}-{tag}-ch{cid}-payload-" * 20).encode("ascii"),
            )
            st = p.stat()
            proj.set_setting(
                f"chapter_audio_receipt:{language}:{cid}",
                json.dumps(
                    {
                        "fingerprint": fp,
                        "file": [st.st_size, st.st_mtime_ns],
                        "sha256": sha,
                        "stale": False,
                    }
                ),
            )
            ch_info[cid] = (p, raw_bytes, sha)
            rows.append([cid, fp])

        merged_name = edition_exports.merged_filename_for_scope(scope)
        merged_path = proj.audio_path(chapter_ids[0], language).with_name(merged_name)
        merged_bytes, merged_sha = _write_fake_mp3(
            merged_path,
            (f"{language}-{tag}-merged-{scope}-" * 32).encode("ascii"),
        )
        mst = merged_path.stat()
        proj.set_setting(
            f"audio_export:{language}:{scope}",
            json.dumps(
                {
                    "chapters": rows,
                    "file": [mst.st_size, mst.st_mtime_ns],
                    "sha256": merged_sha,
                }
            ),
        )
    return ch_info, merged_path, merged_bytes, merged_sha


def _make_server(lib_dir: Path) -> tuple[WebService, WebStudioController, WebServer, threading.Thread]:
    svc = WebService(lib_dir, installed_tts_fn=lambda _e: {}, which_fn=lambda _c: None)
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, lang: [Voice("v1", "V1", lang)],
        decode_waveform_fn=lambda _p: (24000, 48000, bytes([15, 60, 120, 210])),
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    return svc, controller, server, thread


def _teardown_server(svc: WebService, server: WebServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(3)
    svc.close()


def test_language_pinned_urls_survive_edition_switch_and_preserve_stale_validation(tmp_path: Path) -> None:
    """Explicit ?language=en/zh links stay pinned across edition switches, preserve Range/legacy compat, and reject replaced bytes."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "cross-lang-pin"
    ch_ids, source_paths = _seed_multilingual_project(proj_dir, tmp_path, volumes=1)
    orig_source_sha = hashlib.sha256(source_paths[1].read_bytes()).hexdigest()

    en_chs, en_merged_path, en_merged_bytes, _ = _populate_edition_audio(
        proj_dir, language="en", chapter_ids=ch_ids, tag="en-v1", scope="all"
    )
    zh_chs, _, zh_merged_bytes, _ = _populate_edition_audio(
        proj_dir, language="zh", chapter_ids=ch_ids, tag="zh-v1", scope="all"
    )
    assert en_merged_bytes != zh_merged_bytes
    assert en_chs[ch_ids[0]][1] != zh_chs[ch_ids[0]][1]

    svc, _, server, thread = _make_server(lib_dir)
    try:
        # 1) Detail while active edition is English emits ?language=en&run=1&rev=... on every media & timeline URL
        st, _, raw_en = _http(server, "GET", "/api/projects/cross-lang-pin?volume_id=all")
        assert st == 200
        det_en = json.loads(raw_en.decode("utf-8"))
        assert det_en["previous_export"] is None
        assert det_en["edition"]["previous_export"] is None
        assert det_en["merged_audio"]["available"] is True

        en_ch_url = str(det_en["chapters"][0]["audio_url"])
        en_ch_dl = str(det_en["chapters"][0]["download_url"])
        en_ch_tl = str(det_en["chapters"][0]["timeline_url"])
        en_mg_url = str(det_en["merged_audio"]["stream_url"])
        en_mg_dl = str(det_en["merged_audio"]["download_url"])
        en_mg_tl = str(det_en["merged_audio"]["timeline_url"])

        for url in (en_ch_url, en_ch_dl, en_ch_tl, en_mg_url, en_mg_dl, en_mg_tl):
            q = _query_params(url)
            assert q.get("language") == ["en"], (url, q)
            assert q.get("run") == ["1"], (url, q)
            assert q.get("rev") and q["rev"][0], (url, q)

        assert _http(server, "GET", en_ch_url)[2] == en_chs[ch_ids[0]][1]
        assert _http(server, "GET", en_mg_url)[2] == en_merged_bytes

        # 2) Switch active edition to Mandarin ('zh') and mutate Mandarin audio
        with Project(proj_dir, create=False) as proj:
            editions.set_selected_edition_language(proj, "zh")

        st_zh, _, raw_zh = _http(server, "GET", "/api/projects/cross-lang-pin?volume_id=all")
        assert st_zh == 200
        det_zh = json.loads(raw_zh.decode("utf-8"))
        zh_mg_url = str(det_zh["merged_audio"]["stream_url"])
        assert _query_params(zh_mg_url).get("language") == ["zh"]
        assert _http(server, "GET", zh_mg_url)[2] == zh_merged_bytes

        # 3) Already-issued English language-pinned URLs MUST STILL serve the exact English bytes & Range!
        st_en_ch, _, body_en_ch = _http(server, "GET", en_ch_url)
        assert st_en_ch == 200 and body_en_ch == en_chs[ch_ids[0]][1]
        st_en_mg, _, body_en_mg = _http(server, "GET", en_mg_url)
        assert st_en_mg == 200 and body_en_mg == en_merged_bytes
        st_en_rng, hdr_en_rng, chunk_en = _http(
            server, "GET", en_mg_url, headers={"Range": "bytes=16-63"}
        )
        assert st_en_rng == 206 and chunk_en == en_merged_bytes[16:64]
        assert hdr_en_rng["content-range"] == f"bytes 16-63/{len(en_merged_bytes)}"
        st_en_dl, hdr_en_dl, body_en_dl = _http(server, "GET", en_mg_dl)
        assert st_en_dl == 200 and body_en_dl == en_merged_bytes
        assert "attachment" in hdr_en_dl["content-disposition"]
        assert "-en-" in hdr_en_dl["content-disposition"]
        st_en_tl, _, raw_en_tl = _http(server, "GET", en_mg_tl)
        assert st_en_tl == 200 and json.loads(raw_en_tl)["language"] == "en"
        st_en_ch_tl, _, raw_en_ch_tl = _http(server, "GET", en_ch_tl)
        assert st_en_ch_tl == 200 and json.loads(raw_en_ch_tl)["language"] == "en"

        # 4) Legacy unqualified URLs (without ?language=) retain compatibility and serve active edition ('zh')
        st_leg, _, body_leg = _http(server, "GET", "/api/projects/cross-lang-pin/audio/merged?volume_id=all")
        assert st_leg == 200 and body_leg == zh_merged_bytes
        st_leg_ch, _, body_leg_ch = _http(
            server, "GET", f"/api/projects/cross-lang-pin/chapters/{ch_ids[0]}/audio"
        )
        assert st_leg_ch == 200 and body_leg_ch == zh_chs[ch_ids[0]][1]

        # 5) Malformed language parameters reject with 400 invalid_language across all routes
        for bad_lang in ("", "original", "../en", "en/zh", "en&language=zh"):
            for base in (
                f"/api/projects/cross-lang-pin/chapters/{ch_ids[0]}/audio",
                f"/api/projects/cross-lang-pin/chapters/{ch_ids[0]}/audio/timeline",
                "/api/projects/cross-lang-pin/audio/merged?volume_id=all",
                "/api/projects/cross-lang-pin/audio/merged/timeline?volume_id=all",
                "/api/projects/cross-lang-pin/audio/merged/previous?volume_id=all",
                "/api/projects/cross-lang-pin/audio/merged/previous/timeline?volume_id=all",
            ):
                sep = "&" if "?" in base else "?"
                st_bad, _, raw_bad = _http(server, "GET", f"{base}{sep}language={bad_lang}")
                assert st_bad == 400, (base, bad_lang, st_bad)
                assert json.loads(raw_bad.decode("utf-8"))["code"] == "invalid_language"

        # 6) Equal-size + restored-mtime replacement on English merged MP3 is still rejected fail-closed!
        orig_st = en_merged_path.stat()
        tampered = b"ID3" + (b"X" * (len(en_merged_bytes) - 3))
        assert len(tampered) == len(en_merged_bytes)
        en_merged_path.write_bytes(tampered)
        os.utime(en_merged_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

        st_tamper, _, raw_tamper = _http(server, "GET", en_mg_url)
        assert st_tamper == 404
        assert json.loads(raw_tamper)["code"] == "merged_audio_not_available"
        assert raw_tamper != tampered

        # Original source file untouched throughout
        assert hashlib.sha256(source_paths[1].read_bytes()).hexdigest() == orig_source_sha
    finally:
        _teardown_server(svc, server, thread)


def test_previous_export_retained_across_edits_failed_and_cancelled_regen_until_verified_publish(
    tmp_path: Path,
) -> None:
    """Last successful merged export survives edits, invalidation, failed/cancelled merge, and retires only on new verified publication."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "prev-lifecycle"
    ch_ids, source_paths = _seed_multilingual_project(proj_dir, tmp_path, volumes=1)
    orig_source_sha = hashlib.sha256(source_paths[1].read_bytes()).hexdigest()

    _, en_merged_path, m1_bytes, m1_sha = _populate_edition_audio(
        proj_dir, language="en", chapter_ids=ch_ids, tag="gen1", scope="all"
    )
    _, zh_merged_path, zh_bytes, _ = _populate_edition_audio(
        proj_dir, language="zh", chapter_ids=ch_ids, tag="zh-keep", scope="all"
    )

    svc, _, server, thread = _make_server(lib_dir)
    try:
        # 1) When current export is live, previous_export is NOT exposed
        st0, _, raw0 = _http(server, "GET", "/api/projects/prev-lifecycle?volume_id=all")
        assert st0 == 200
        d0 = json.loads(raw0)
        assert d0["merged_audio"]["available"] is True
        assert d0["previous_export"] is None
        assert d0["edition"]["previous_export"] is None
        assert _http(server, "GET", "/api/projects/prev-lifecycle/audio/merged/previous?volume_id=all&language=en")[0] == 404

        # 2) Edit a sentence -> audio.current=0 -> previous_export immediately exposed (read-only)
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.invalidate_audio(ch_ids[0], "en")

        st1, _, raw1 = _http(server, "GET", "/api/projects/prev-lifecycle?volume_id=all")
        assert st1 == 200
        d1 = json.loads(raw1)
        assert d1["merged_audio"]["available"] is False
        prev1 = d1["previous_export"]
        assert prev1 is not None
        assert d1["edition"]["previous_export"] == prev1
        assert prev1["language"] == "en"
        assert prev1["sha256"] == m1_sha
        assert prev1["must_rebuild"] is True
        prev_url = str(prev1["url"])
        prev_dl = str(prev1["download_url"])
        prev_tl = str(prev1["timeline_url"])
        assert _query_params(prev_url).get("language") == ["en"]
        assert _query_params(prev_url).get("run") == ["1"]
        assert _query_params(prev_url).get("rev") == [prev1["audio_revision"]]

        # Serve, HEAD, Range, download, and timeline all return M1
        assert _http(server, "GET", prev_url)[2] == m1_bytes
        st_h, hdr_h, body_h = _http(server, "HEAD", prev_url)
        assert st_h == 200 and body_h == b"" and int(hdr_h["content-length"]) == len(m1_bytes)
        st_r, hdr_r, chunk_r = _http(server, "GET", prev_url, headers={"Range": "bytes=10-49"})
        assert st_r == 206 and chunk_r == m1_bytes[10:50] and hdr_r["content-range"] == f"bytes 10-49/{len(m1_bytes)}"
        st_dl, hdr_dl, body_dl = _http(server, "GET", prev_dl)
        assert st_dl == 200 and body_dl == m1_bytes and "previous" in hdr_dl["content-disposition"]
        st_tl, _, raw_tl = _http(server, "GET", prev_tl)
        assert st_tl == 200
        tl_json = json.loads(raw_tl)
        assert tl_json["previous_export"] is True and tl_json["language"] == "en"
        assert tl_json["audio_revision"] == prev1["audio_revision"]

        # 3) Invalidate audio exports (as during chapter re-synthesis) -> archives M1 into .previous/
        with Project(proj_dir, create=False) as proj:
            proj.invalidate_audio_exports(ch_ids[0], "en")
            archived_receipt = edition_exports.parse_previous_export_receipt(
                proj.setting(edition_exports.previous_setting_key("en", "all")),
                version="en",
                scope="all",
            )
            assert archived_receipt is not None and archived_receipt.sha256 == m1_sha
            archive_file = proj.output_root / "audio" / "en" / ".previous" / archived_receipt.archive_name
            assert archive_file.is_file() and archive_file.read_bytes() == m1_bytes

        # Already-issued previous_export URL STILL works identically after archival!
        assert _http(server, "GET", prev_url)[2] == m1_bytes

        # 4) Failed regeneration in workflow.merge_export (corrupting live toan-bo.mp3 before raising)
        with Project(proj_dir, create=False) as proj:
            for cid in ch_ids:
                proj.db.execute("UPDATE audio SET current=1 WHERE chapter=? AND version='en'", (cid,))
            proj.db.commit()

            def failing_merge(_paths: list[Path], out: Path) -> Any:
                out.write_bytes(b"ID3CORRUPT-PARTIAL-FAILED-MERGE")
                raise RuntimeError("Simulated FFmpeg merge failure")

            with pytest.raises(RuntimeError, match="Simulated FFmpeg merge failure"):
                workflow.merge_export(
                    proj,
                    lambda _m: None,
                    lambda: False,
                    version="en",
                    volume_id=None,
                    rerun=True,
                    export_txt=False,
                    merge=failing_merge,
                )

        # Previous export M1 is STILL retained and served; failed garbage is never served!
        st_after_fail, _, raw_after_fail = _http(server, "GET", "/api/projects/prev-lifecycle?volume_id=all")
        assert st_after_fail == 200
        d_fail = json.loads(raw_after_fail)
        assert d_fail["merged_audio"]["available"] is False
        assert d_fail["previous_export"] is not None
        assert d_fail["previous_export"]["sha256"] == m1_sha
        assert _http(server, "GET", prev_url)[2] == m1_bytes

        # 5) Cancelled/paused merge after write also keeps M1 retained!
        with Project(proj_dir, create=False) as proj:
            pause_calls = [False, False, True]

            def cancel_after_merge() -> bool:
                return pause_calls.pop(0) if pause_calls else True

            def cancelled_merge(_paths: list[Path], out: Path) -> Any:
                _write_fake_mp3(out, b"CANCELLED-M2-SHOULD-NOT-RETIRE-PREVIOUS" * 16)
                return None

            with pytest.raises(backend.PausedError):
                workflow.merge_export(
                    proj,
                    lambda _m: None,
                    cancel_after_merge,
                    version="en",
                    volume_id=None,
                    rerun=True,
                    export_txt=False,
                    merge=cancelled_merge,
                )
            # Notice commit_published_export was NOT reached, so archived M1 receipt stays!
            assert proj.setting(edition_exports.previous_setting_key("en", "all")) != ""

        # 6) New VERIFIED publication M2 retires M1 previous archive cleanly!
        m2_payload = b"VERIFIED-GEN2-ENGLISH-MERGED-BYTES" * 32
        with Project(proj_dir, create=False) as proj:
            def verified_merge(_paths: list[Path], out: Path) -> Any:
                _write_fake_mp3(out, m2_payload)
                return None

            published_path = workflow.merge_export(
                proj,
                lambda _m: None,
                lambda: False,
                version="en",
                volume_id=None,
                rerun=True,
                export_txt=False,
                merge=verified_merge,
            )
            assert published_path == en_merged_path
            assert proj.setting(edition_exports.previous_setting_key("en", "all")) == ""

        st_pub, _, raw_pub = _http(server, "GET", "/api/projects/prev-lifecycle?volume_id=all")
        assert st_pub == 200
        d_pub = json.loads(raw_pub)
        assert d_pub["merged_audio"]["available"] is True
        assert d_pub["previous_export"] is None
        assert d_pub["edition"]["previous_export"] is None
        assert _http(server, "GET", str(d_pub["merged_audio"]["stream_url"]))[2] == b"ID3" + m2_payload
        # Old M1 previous URL is no longer available
        assert _http(server, "GET", prev_url)[0] == 404

        # 7) Next edit promotes M2 as the new previous export, rejecting old M1 rev pin with 409 stale_revision!
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.invalidate_audio(ch_ids[0], "en")
        st_m2_prev, _, raw_m2_prev = _http(server, "GET", "/api/projects/prev-lifecycle?volume_id=all")
        assert st_m2_prev == 200
        d_m2_prev = json.loads(raw_m2_prev)
        assert d_m2_prev["previous_export"]["sha256"] == hashlib.sha256(b"ID3" + m2_payload).hexdigest()
        st_stale_m1, _, raw_stale_m1 = _http(server, "GET", prev_url)
        assert st_stale_m1 == 409
        assert json.loads(raw_stale_m1)["code"] == "stale_revision"

        # Mandarin edition and original source remain 100% untouched
        assert zh_merged_path.read_bytes() == zh_bytes
        assert hashlib.sha256(source_paths[1].read_bytes()).hexdigest() == orig_source_sha
    finally:
        _teardown_server(svc, server, thread)


def test_previous_export_revocation_on_reset_delete_inactive_run_and_owned_bytes(tmp_path: Path) -> None:
    """Explicit volume reset/delete revokes previous archives with owned-byte safety while preserving unrelated volumes and inactive runs."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "reset-delete-prev"
    ch_ids, _ = _seed_multilingual_project(proj_dir, tmp_path, volumes=2)
    vol1_cids = ch_ids[:2]
    vol2_cids = ch_ids[2:]

    # Create verified Vol 1, Vol 2, and all-scope English exports, then archive all three into .previous/
    _populate_edition_audio(proj_dir, language="en", chapter_ids=vol1_cids, tag="v1", scope="1")
    _populate_edition_audio(proj_dir, language="en", chapter_ids=vol2_cids, tag="v2", scope="2")
    _populate_edition_audio(proj_dir, language="en", chapter_ids=ch_ids, tag="all", scope="all")

    with Project(proj_dir, create=False) as proj:
        snap_v1 = edition_exports.archive_current_export_as_previous(proj, "en", "1", reason="edited")
        snap_v2 = edition_exports.archive_current_export_as_previous(proj, "en", "2", reason="edited")
        snap_all = edition_exports.archive_current_export_as_previous(proj, "en", "all", reason="edited")
        assert snap_v1 is not None and snap_v2 is not None and snap_all is not None
        with proj.script_transaction():
            proj.invalidate_audio(vol1_cids[0], "en")
            proj.invalidate_audio(vol2_cids[0], "en")
        prev_dir = proj.output_root / "audio" / "en" / ".previous"
        v1_archive = prev_dir / snap_v1.archive_name
        v2_archive = prev_dir / snap_v2.archive_name
        all_archive = prev_dir / snap_all.archive_name
        assert v1_archive.is_file() and v2_archive.is_file() and all_archive.is_file()

    svc, _, server, thread = _make_server(lib_dir)
    try:
        # Capture Vol 1 previous URL before reset
        st_b, _, raw_b = _http(server, "GET", "/api/projects/reset-delete-prev?volume_id=1")
        assert st_b == 200
        vol1_prev_url = str(json.loads(raw_b)["previous_export"]["url"])
        assert _http(server, "GET", vol1_prev_url)[0] == 200

        # 1) Inactive volume run: switch Vol 1 to Run 2 -> Vol 1 Run 1 previous export MUST NOT be eligible on Run 2!
        with Project(proj_dir, create=False) as proj:
            volume_runs.new_run(proj, 1)
        st_r2, _, raw_r2 = _http(server, "GET", "/api/projects/reset-delete-prev?volume_id=1")
        assert st_r2 == 200
        assert json.loads(raw_r2)["previous_export"] is None
        assert _http(server, "GET", vol1_prev_url)[0] == 404

        # Resetting Vol 1 while on Run 2 MUST PRESERVE Run 1's inactive-run previous archive & receipt!
        with Project(proj_dir, create=False) as proj:
            volume_state.reset_volume(proj, 1)
            assert proj.setting(edition_exports.previous_setting_key("en", "1")) != ""
            assert v1_archive.is_file()
            # Switch back to Run 1 -> Run 1's preserved previous export becomes eligible again!
            volume_runs.select_run(proj, 1, 1)
        assert _http(server, "GET", vol1_prev_url)[0] == 200

        # 2) Explicit chapter exclusion (`included=0`) on a chapter inside previous export makes it ineligible
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.db.execute("UPDATE chapters SET included=0 WHERE id=?", (vol1_cids[1],))
        assert _http(server, "GET", vol1_prev_url)[0] == 404
        with Project(proj_dir, create=False) as proj:
            with proj.script_transaction():
                proj.db.execute("UPDATE chapters SET included=1 WHERE id=?", (vol1_cids[1],))
        assert _http(server, "GET", vol1_prev_url)[0] == 200

        # 3) Deliberate reset on ACTIVE Run 1 MUST revoke Vol 1 + all-scope previous receipts & delete owned files,
        # while preserving Vol 2's unrelated archive intact!
        with Project(proj_dir, create=False) as proj:
            volume_state.reset_volume(proj, 1)
            assert proj.setting(edition_exports.previous_setting_key("en", "1")) == ""
            assert proj.setting(edition_exports.previous_setting_key("en", "all")) == ""
            assert not v1_archive.exists()
            assert not all_archive.exists()
            # Vol 2 untouched!
            assert proj.setting(edition_exports.previous_setting_key("en", "2")) != ""
            assert v2_archive.is_file()

        # Old Vol 1 previous URL CANNOT resurrect after deliberate reset!
        assert _http(server, "GET", vol1_prev_url)[0] == 404

        # 3) Owned-byte protection on volume delete: user-modified bytes in Vol 2 archive are NOT deleted,
        # yet the receipt IS revoked so old URLs cannot serve them!
        user_bytes = b"USER-MODIFIED-OWNED-BACKUP-BYTES"
        v2_archive.write_bytes(user_bytes)
        with Project(proj_dir, create=False) as proj:
            volume_delete.delete(proj, 2)
            assert proj.setting(edition_exports.previous_setting_key("en", "2")) == ""
        assert v2_archive.read_bytes() == user_bytes
    finally:
        _teardown_server(svc, server, thread)


def test_commercial_download_provenance_gate_blocks_personal_relabel_and_allows_attested(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Commercial downloads (chapter/merged/previous) enforce actual recorded voice provenance and reject relabeled personal artifacts."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "commercial-gate"
    ch_ids, _ = _seed_multilingual_project(proj_dir, tmp_path, volumes=1)

    ch_info, merged_path, merged_bytes, merged_sha = _populate_edition_audio(
        proj_dir, language="vi", chapter_ids=ch_ids, tag="vi-comm", scope="all"
    )
    with Project(proj_dir, create=False) as proj:
        editions.set_selected_edition_language(proj, "vi")
        editions.set_edition_purpose(proj, "vi", "personal")

    svc, _, server, thread = _make_server(lib_dir)
    try:
        # 1) Personal edition allows chapter & merged downloads without commercial provenance
        st_d, _, raw_d = _http(server, "GET", "/api/projects/commercial-gate?volume_id=all")
        assert st_d == 200
        det = json.loads(raw_d)
        ch_dl_url = str(det["chapters"][0]["download_url"])
        mg_dl_url = str(det["merged_audio"]["download_url"])
        assert _http(server, "GET", ch_dl_url)[0] == 200
        assert _http(server, "GET", mg_dl_url)[0] == 200

        # 2) Switch personal -> commercial WITHOUT verified commercial provenance -> CANNOT relabel personal artifact!
        with Project(proj_dir, create=False) as proj:
            editions.set_edition_purpose(proj, "vi", "commercial")

        st_blk_ch, _, raw_blk_ch = _http(server, "GET", ch_dl_url)
        assert st_blk_ch == 403 and json.loads(raw_blk_ch)["code"] == "missing_commercial_provenance"
        st_blk_mg, _, raw_blk_mg = _http(server, "GET", mg_dl_url)
        assert st_blk_mg == 403 and json.loads(raw_blk_mg)["code"] == "missing_commercial_manifest"

        # Also block previous_export download when archived from unverified personal artifact!
        with Project(proj_dir, create=False) as proj:
            edition_exports.archive_current_export_as_previous(proj, "vi", "all", reason="edited")
            with proj.script_transaction():
                proj.invalidate_audio(ch_ids[0], "vi")
        st_p_blk, _, raw_p_blk = _http(server, "GET", "/api/projects/commercial-gate?volume_id=all")
        assert st_p_blk == 200
        prev_blk = json.loads(raw_p_blk)["previous_export"]
        assert prev_blk is not None and prev_blk["commercial_eligible"] is False
        st_blk_prev, _, _ = _http(server, "GET", str(prev_blk["download_url"]))
        assert st_blk_prev == 403

        # 3) Record genuine VieNeu v3 Turbo shipped-preset commercial attestations (with pinned asset digest)
        pinned_digest = commercial_voices.pinned_vieneu_asset_digest("cpu")
        assert pinned_digest
        cleared_voice = "Bình" if "Bình" in commercial_voices.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS else sorted(
            commercial_voices.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS
        )[0]
        assessment = commercial_voices.CommercialEngineAssessment(
            engine="vieneu",
            device="cpu",
            status="eligible",
            eligible=True,
            eligible_voice_ids=commercial_voices.VIENEU_V3_TURBO_SHIPPED_PRESET_IDS,
            model_identity="vieneu:pnnbao-ump/VieNeu-TTS-0.3B-q4-gguf",
            asset_digest=pinned_digest,
            license_basis=commercial_voices.VIENEU_LICENSE_BASIS,
            reason="Verified pinned VieNeu v3 Turbo shipped presets.",
        )

        with Project(proj_dir, create=False) as proj:
            # Restore current=1 and clear old unverified previous archive
            proj.db.execute("DELETE FROM settings WHERE name=?", (edition_exports.previous_setting_key("vi", "all"),))
            for cid in ch_ids:
                proj.db.execute("UPDATE audio SET current=1 WHERE chapter=? AND version='vi'", (cid,))
                fp = f"fp-vi-vi-comm-ch{cid}"
                p_ch, _, ch_sha = ch_info[cid]
                st_ch = p_ch.stat()
                prov = commercial_provenance.build_chapter_voice_provenance(
                    chapter_id=cid,
                    version="vi",
                    audio_fingerprint=fp,
                    file_sha256=ch_sha,
                    file_size=st_ch.st_size,
                    file_mtime_ns=st_ch.st_mtime_ns,
                    used_voice_ids=[cleared_voice],
                    role_voices={"narrator": [cleared_voice]},
                    clip_count=1,
                    assessment=assessment,
                )
                assert prov["eligible"] is True
                commercial_provenance.save_chapter_voice_provenance(proj, cid, "vi", prov)
            proj.db.commit()
            manifest = commercial_provenance.record_merged_commercial_manifest(
                proj,
                proj.chapters(),
                "vi",
                None,
                file_path=merged_path,
                file_sha256=merged_sha,
            )
            assert manifest["eligible"] is True

        # Now chapter AND merged commercial downloads succeed!
        assert _http(server, "GET", ch_dl_url)[0] == 200
        assert _http(server, "GET", mg_dl_url)[0] == 200

        # Archive verified commercial merged export, then overwrite chapter 1 with an unverified Kokoro voice
        # AND remove the live merged commercial manifest to prove archived attestations stay self-contained!
        with Project(proj_dir, create=False) as proj:
            snap_ok = edition_exports.archive_current_export_as_previous(proj, "vi", "all", reason="edited")
            assert snap_ok is not None
            assert snap_ok.raw_receipt["commercial_manifest"]["file_sha256"] == merged_sha
            proj.set_setting(commercial_provenance.merged_manifest_key("vi", "all"), "")
            # Overwrite Ch 1 provenance with non-commercial Kokoro voice & invalidate audio
            ch1_path, _, ch1_sha = ch_info[ch_ids[0]]
            st1 = ch1_path.stat()
            bad_prov = commercial_provenance.build_chapter_voice_provenance(
                chapter_id=ch_ids[0],
                version="vi",
                audio_fingerprint="fp-vi-kokoro-new",
                file_sha256=ch1_sha,
                file_size=st1.st_size,
                file_mtime_ns=st1.st_mtime_ns,
                used_voice_ids=["af_heart"],
                role_voices={"narrator": ["af_heart"]},
                engine="kokoro",
                device="cpu",
                model_identity="kokoro:v1.0",
            )
            commercial_provenance.save_chapter_voice_provenance(proj, ch_ids[0], "vi", bad_prov)
            with proj.script_transaction():
                proj.invalidate_audio(ch_ids[0], "vi")

            # Passing a wrong-bytes open handle against the archived manifest MUST fail closed!
            wrong_file = tmp_path / "wrong-handle.mp3"
            wrong_file.write_bytes(b"ID3" + b"NOT-THE-ATTESTED-PREVIOUS-BYTES" * 16)
            with wrong_file.open("rb") as wrong_handle:
                mismatch_decision = edition_exports.check_commercial_download_allowed(
                    proj,
                    language="vi",
                    artifact_kind="previous",
                    scope="all",
                    file_sha256=merged_sha,
                    receipt_payload=snap_ok.raw_receipt,
                    file_handle=wrong_handle,
                )
            assert mismatch_decision.allowed is False
            assert mismatch_decision.code == "audio_file_digest_mismatch"

        # Retained previous export was genuinely produced with verified VieNeu shipped preset -> allowed!
        st_p_ok, _, raw_p_ok = _http(server, "GET", "/api/projects/commercial-gate?volume_id=all")
        assert st_p_ok == 200
        prev_ok = json.loads(raw_p_ok)["previous_export"]
        assert prev_ok is not None and prev_ok["commercial_eligible"] is True
        st_dl_prev_ok, _, body_prev_ok = _http(server, "GET", str(prev_ok["download_url"]))
        assert st_dl_prev_ok == 200 and body_prev_ok == merged_bytes
    finally:
        _teardown_server(svc, server, thread)


def test_previous_export_safe_paths_reject_traversal_and_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tampered archive_name traversal, scope mismatch, or symlink/reparse path fails closed."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "safe-prev"
    ch_ids, _ = _seed_multilingual_project(proj_dir, tmp_path, volumes=1)
    _, _, _, m1_sha = _populate_edition_audio(
        proj_dir, language="en", chapter_ids=ch_ids, tag="safe", scope="all"
    )
    with Project(proj_dir, create=False) as proj:
        snap = edition_exports.archive_current_export_as_previous(proj, "en", "all", reason="edited")
        assert snap is not None
        with proj.script_transaction():
            proj.invalidate_audio(ch_ids[0], "en")
        prev_key = edition_exports.previous_setting_key("en", "all")
        valid_raw = proj.setting(prev_key)
        valid_dict = json.loads(valid_raw)

        # 1) Path traversal archive_name is rejected
        bad_trav = dict(valid_dict)
        bad_trav["archive_name"] = "../toan-bo.mp3"
        proj.set_setting(prev_key, json.dumps(bad_trav))
        assert edition_exports.resolve_previous_export(proj, "en", None) is None

        # 2) Scope mismatch archive_name is rejected
        bad_scope = dict(valid_dict)
        bad_scope["archive_name"] = f"tap-0001-{m1_sha[:16]}.mp3"
        proj.set_setting(prev_key, json.dumps(bad_scope))
        assert edition_exports.resolve_previous_export(proj, "en", None) is None

        # 3) Restore valid receipt, then simulate symlink/reparse point on archived MP3 -> fails closed!
        proj.set_setting(prev_key, valid_raw)
        resolved_ok = edition_exports.resolve_previous_export(proj, "en", None)
        assert resolved_ok is not None

        orig_reparse = edition_exports.is_reparse_or_symlink
        target_resolved = resolved_ok.path.resolve()

        def fake_reparse(p: Path) -> bool:
            try:
                if p.resolve() == target_resolved:
                    return True
            except OSError:
                pass
            return orig_reparse(p)

        monkeypatch.setattr(edition_exports, "is_reparse_or_symlink", fake_reparse)
        assert edition_exports.resolve_previous_export(proj, "en", None) is None
        monkeypatch.setattr(edition_exports, "is_reparse_or_symlink", orig_reparse)

        # Also check WebService consolidated symlink guard rejects serving previous stream with 403!
        orig_svc_reparse = web_service_mod._is_reparse_or_symlink  # pyright: ignore[reportPrivateUsage]

        def fake_svc_reparse(p: Path) -> bool:
            try:
                if p.resolve() == target_resolved:
                    return True
            except OSError:
                pass
            return orig_svc_reparse(p)

        monkeypatch.setattr(web_service_mod, "_is_reparse_or_symlink", fake_svc_reparse)
        svc, _, server, thread = _make_server(lib_dir)
        try:
            st_sym, _, raw_sym = _http(
                server, "GET", "/api/projects/safe-prev/audio/merged/previous?volume_id=all&language=en"
            )
            assert st_sym == 403
            assert json.loads(raw_sym)["code"] == "forbidden_path"
        finally:
            monkeypatch.setattr(web_service_mod, "_is_reparse_or_symlink", orig_svc_reparse)
            _teardown_server(svc, server, thread)


def test_cross_run_pin_rejects_previous_export_after_run_switch(tmp_path: Path) -> None:
    """Switching active project run rejects Run 1 previous_export URLs with 409 stale_run."""
    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    proj_dir = lib_dir / "prev-run-pin"
    ch_ids, _ = _seed_multilingual_project(proj_dir, tmp_path, volumes=1)
    _populate_edition_audio(proj_dir, language="en", chapter_ids=ch_ids, tag="r1", scope="all")
    with Project(proj_dir, create=False) as proj:
        edition_exports.archive_current_export_as_previous(proj, "en", "all", reason="edited")
        with proj.script_transaction():
            proj.invalidate_audio(ch_ids[0], "en")

    svc, _, server, thread = _make_server(lib_dir)
    try:
        st1, _, raw1 = _http(server, "GET", "/api/projects/prev-run-pin?volume_id=all")
        assert st1 == 200
        prev_url = str(json.loads(raw1)["previous_export"]["url"])
        prev_tl = str(json.loads(raw1)["previous_export"]["timeline_url"])
        assert _http(server, "GET", prev_url)[0] == 200

        with Project(proj_dir, create=False) as proj:
            project_runs.new_run(proj)

        st_sr, _, raw_sr = _http(server, "GET", prev_url)
        assert st_sr == 409 and json.loads(raw_sr)["code"] == "stale_run"
        st_sr_tl, _, raw_sr_tl = _http(server, "GET", prev_tl)
        assert st_sr_tl == 409 and json.loads(raw_sr_tl)["code"] == "stale_run"
    finally:
        _teardown_server(svc, server, thread)
