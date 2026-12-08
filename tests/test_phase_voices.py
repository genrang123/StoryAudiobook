"""Synthetic backend, security, legacy, and real Chromium tests for Phase 3 interactive cast & voice preview."""

from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import struct
import sys
import threading
import wave
from typing import Any

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.audio import (
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
)
from story_audiobook.speech.local_tts import (
    TtsConfig,
    Voice,
    model_identity,
    save_cached_voices,
)
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.studio import (
    VOICE_PREVIEW_SAMPLE_TEXT,
    WebStudioController,
)
from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    find_node_binary,
    require_browser_prereqs,
    run_node_cdp_script,
    running_web_server,
)


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _kokoro_machine(tmp_path: Path) -> tuple[_FakeMachine, TtsConfig]:
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "studio-model",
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
    cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    return machine, cfg


def _omnivoice_machine(tmp_path: Path, lib_dir: Path) -> tuple[_FakeMachine, TtsConfig, Path]:
    model_dir = tmp_path / "omni-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    voice_dir = lib_dir / "omnivoice-voices"
    voice_dir.mkdir(parents=True, exist_ok=True)
    machine = _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "studio-model",
            "quick/mode": "prompt",
            "tts/engine": "omnivoice",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
            "tts/profiles/omnivoice/python": sys.executable,
            "tts/profiles/omnivoice/model": str(model_dir),
            "tts/profiles/omnivoice/device": "cpu",
        }
    )
    cfg = TtsConfig("omnivoice", Path(sys.executable), model_dir, "cpu", voice_dir=voice_dir)
    return machine, cfg, voice_dir


def _tone_wav_bytes(freq_hz: float = 440.0, *, duration_s: float = 0.25) -> bytes:
    total = int(TARGET_SAMPLE_RATE * duration_s)
    samples = bytearray()
    for i in range(total):
        val = int(32767 * 0.35 * math.sin(2.0 * math.pi * freq_hz * i / TARGET_SAMPLE_RATE))
        samples.extend(struct.pack("<h", val))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(bytes(samples))
    return buf.getvalue()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _start_server(server: WebServer) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    return t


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


def _create_phase3_project(
    lib_dir: Path,
    slug: str,
    identity: str,
    *,
    narrator_voice: str | None,
    alice_voice: str | None,
    bob_voice: str | None = None,
    add_second_volume: bool = False,
) -> tuple[Path, str, str | None]:
    proj_dir = lib_dir / slug
    src1 = lib_dir / f"{slug}-v1.txt"
    src1.parent.mkdir(parents=True, exist_ok=True)
    ch1_text = 'Người kể mở đầu câu chuyện. "Xin chào mọi người."'
    src1.write_text(ch1_text, encoding="utf-8")

    bob_role: str | None = None
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", f"Dự án {slug}")
        proj.append_volume(src1, [DraftChapter("Chương 1", ch1_text)])
        with proj.script_transaction():
            alice_pub = register_character(proj, "Minh Anh", gender="female", traits="Ấm áp, nhẹ nhàng")
            mid = ch1_text.index('"')
            proj.apply_analysis(
                1,
                0,
                len(ch1_text),
                [
                    AnalysisSpan(0, mid, "narrator", ""),
                    AnalysisSpan(mid, len(ch1_text), "character", "Minh Anh"),
                ],
                [],
                {},
            )
            spans = proj.spans(1)
            proj.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (spans[0].id,),
            )
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?",
                (alice_pub, spans[1].id),
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.save_generated(
                1,
                TARGET,
                {
                    spans[0].id: "Người kể mở đầu câu chuyện.",
                    spans[1].id: "Xin chào mọi người.",
                },
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate',?,'done')", (TARGET,))

        alice_role = voice_role(proj, alice_pub)
        if narrator_voice:
            proj.set_voice(TARGET, "narrator", identity, narrator_voice, False)
        if alice_voice:
            proj.set_voice(TARGET, alice_role, identity, alice_voice, False)

        if add_second_volume:
            src2 = lib_dir / f"{slug}-v2.txt"
            ch2_text = '"Ta đến từ tập hai."'
            src2.write_text(ch2_text, encoding="utf-8")
            proj.append_volume(src2, [DraftChapter("Chương 2", ch2_text)])
            with proj.script_transaction():
                bob_pub = register_character(proj, "Hoàng Nam", gender="male", traits="Trầm ấm")
                proj.apply_analysis(
                    2,
                    0,
                    len(ch2_text),
                    [AnalysisSpan(0, len(ch2_text), "character", "Hoàng Nam")],
                    [],
                    {},
                )
                sp2 = proj.spans(2)[0]
                proj.db.execute(
                    "UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?",
                    (bob_pub, sp2.id),
                )
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'analyze','','done')")
                proj.save_generated(2, TARGET, {sp2.id: "Ta đến từ tập hai."})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'translate',?,'done')", (TARGET,))
            bob_role = voice_role(proj, bob_pub)
            if bob_voice:
                proj.set_voice(TARGET, bob_role, identity, bob_voice, False)

    return proj_dir, alice_role, bob_role


# ---------------------------------------------------------------------------
# 1. Trusted .preview sample (OmniVoice) + Range + Zero Mutation + Cross-site Guard
# ---------------------------------------------------------------------------


def test_omnivoice_trusted_preview_stream_range_and_zero_mutation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg, voice_dir = _omnivoice_machine(tmp_path, lib_dir)
    identity = model_identity(tts_cfg)

    vid_narr = "a" * 32
    vid_alice = "b" * 32
    wav_narr = _tone_wav_bytes(330.0)
    wav_alice = _tone_wav_bytes(520.0)
    for vid, label, raw_wav in (
        (vid_narr, "Giọng Kể Trầm", wav_narr),
        (vid_alice, "Giọng Nữ Trong", wav_alice),
    ):
        folder = voice_dir / vid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "reference.wav").write_bytes(raw_wav)
        (folder / "voice.json").write_text(
            json.dumps({"label": label, "language": "vi", "text": "Mẫu giọng chuẩn tiếng Việt."}),
            encoding="utf-8",
        )

    proj_dir, alice_role, _ = _create_phase3_project(
        lib_dir,
        "omni-cast",
        identity,
        narrator_voice=vid_narr,
        alice_voice=vid_alice,
    )
    db_path = proj_dir / "project.db"
    before_db_sha = _sha256_file(db_path)
    before_non_sidecar_files = sorted(
        p.relative_to(proj_dir).as_posix()
        for p in proj_dir.rglob("*")
        if p.name not in {"project.db-wal", "project.db-shm"}
    )

    synth_called = False

    def _forbidden_synth(*_args: Any) -> tuple[bytes, str]:
        nonlocal synth_called
        synth_called = True
        raise AssertionError("OmniVoice with trusted .preview must NOT invoke synthesis")

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    controller = WebStudioController(svc, synthesize_preview_fn=_forbidden_synth)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # GET /voices exposes preview_mode=sample and NEVER leaks filesystem paths
        st_v, _, raw_v = _http(server, "GET", "/api/projects/omni-cast/voices")
        assert st_v == 200
        vdata = json.loads(raw_v.decode("utf-8"))
        assert str(voice_dir) not in raw_v.decode("utf-8")
        assert "reference.wav" not in raw_v.decode("utf-8")
        by_role = {r["role"]: r for r in vdata["roles"]}
        assert by_role["narrator"]["preview_mode"] == "sample"
        assert by_role[alice_role]["preview_mode"] == "sample"

        # Missing CSRF on POST -> 403
        st_nocsrf, _, _ = _http(
            server,
            "POST",
            "/api/projects/omni-cast/voices/preview",
            body={"role": alice_role, "expected_run_number": 1},
            auth=False,
        )
        assert st_nocsrf == 403

        # Authorized POST -> returns catalog_preview token URL
        st_p, _, raw_p = _http(
            server,
            "POST",
            "/api/projects/omni-cast/voices/preview",
            body={
                "role": alice_role,
                "expected_run_number": 1,
                "expected_voice_revision": vdata["voice_revision"],
                "expected_voice_id": vid_alice,
            },
            auth=True,
        )
        assert st_p == 200
        pdata = json.loads(raw_p.decode("utf-8"))
        assert pdata["source"] == "catalog_preview"
        assert pdata["voice_id"] == vid_alice
        assert pdata["content_type"] == "audio/wav"
        audio_url = str(pdata["audio_url"])
        assert audio_url.startswith("/api/projects/omni-cast/voices/preview/")
        assert not synth_called

        # Full GET stream
        st_g, hdrs_g, body_g = _http(server, "GET", audio_url)
        assert st_g == 200
        assert hdrs_g["content-type"] == "audio/wav"
        assert hdrs_g["cache-control"] == "no-store"
        assert hdrs_g["x-content-type-options"] == "nosniff"
        assert body_g == wav_alice

        # Range GET stream (206)
        st_r, hdrs_r, body_r = _http(server, "GET", audio_url, headers={"Range": "bytes=0-43"})
        assert st_r == 206
        assert hdrs_r["content-range"] == f"bytes 0-43/{len(wav_alice)}"
        assert body_r == wav_alice[:44]

        # Cross-site GET blocked
        st_cs, _, _ = _http(server, "GET", audio_url, headers={"Sec-Fetch-Site": "cross-site"})
        assert st_cs == 403

        # Cross-project token reuse rejected (404)
        token = audio_url.rsplit("/", 1)[-1]
        st_other, _, _ = _http(server, "GET", f"/api/projects/other-proj/voices/preview/{token}")
        assert st_other == 404

        # Zero DB/file mutation (ignore transient SQLite WAL reader sidecars; verify DB bytes, assignments & audio rows)
        assert _sha256_file(db_path) == before_db_sha
        after_non_sidecar_files = sorted(
            p.relative_to(proj_dir).as_posix()
            for p in proj_dir.rglob("*")
            if p.name not in {"project.db-wal", "project.db-shm"}
        )
        assert after_non_sidecar_files == before_non_sidecar_files
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as check_db:
            assert check_db.execute("SELECT COUNT(*) FROM audio").fetchone()[0] == 0
            voice_rows = sorted(
                check_db.execute("SELECT role, model, voice, locked FROM voices WHERE version=?", (TARGET,)).fetchall()
            )
            assert voice_rows == sorted(
                [
                    ("narrator", identity, vid_narr, 0),
                    (alice_role, identity, vid_alice, 0),
                ]
            )
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 2. Local Synthesis (Kokoro), Fixed VI Sample, Cache, Concurrency Guard & Retry
# ---------------------------------------------------------------------------


def test_kokoro_local_synthesis_cache_concurrency_and_retry(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    proj_dir, alice_role, _ = _create_phase3_project(
        lib_dir,
        "kokoro-cast",
        identity,
        narrator_voice="vi_an",
        alice_voice="vi_binh",
    )
    db_path = proj_dir / "project.db"
    before_db_sha = _sha256_file(db_path)

    catalog = [Voice("vi_an", "An (Nữ)", "vi"), Voice("vi_binh", "Bình (Nam)", "vi")]
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, catalog)

    synth_calls: list[tuple[str, str, str, str]] = []
    started_evt = threading.Event()
    release_evt = threading.Event()
    fail_once = {"alice": True}
    wav_an = _tone_wav_bytes(380.0)
    wav_binh = _tone_wav_bytes(260.0)

    def _fake_synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, lang, text))
        if voice_id == "vi_an":
            started_evt.set()
            assert release_evt.wait(timeout=5.0)
            return wav_an, "audio/wav"
        if voice_id == "vi_binh":
            if fail_once["alice"]:
                fail_once["alice"] = False
                raise RuntimeError("TTS worker temporary error")
            return wav_binh, "audio/wav"
        raise ValueError(f"Unsupported voice {voice_id}")

    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, _l: list(catalog),
        synthesize_preview_fn=_fake_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # First synthesis runs in background thread and holds concurrency slot
        first_res: dict[str, Any] = {}

        def _run_first() -> None:
            st, _, raw = _http(
                server,
                "POST",
                "/api/projects/kokoro-cast/voices/preview",
                body={"role": "narrator", "expected_run_number": 1},
                auth=True,
            )
            first_res["status"] = st
            first_res["body"] = json.loads(raw.decode("utf-8"))

        t1 = threading.Thread(target=_run_first, daemon=True)
        t1.start()
        assert started_evt.wait(timeout=4.0)

        # Simultaneous second synthesis -> 429 preview_busy
        st_busy, _, raw_busy = _http(
            server,
            "POST",
            "/api/projects/kokoro-cast/voices/preview",
            body={"role": alice_role, "expected_run_number": 1},
            auth=True,
        )
        assert st_busy == 429
        assert json.loads(raw_busy.decode("utf-8"))["code"] == "preview_busy"

        # Finish first synthesis
        release_evt.set()
        t1.join(timeout=5.0)
        assert first_res["status"] == 200
        assert first_res["body"]["source"] == "synthesized"
        assert first_res["body"]["cached"] is False
        assert first_res["body"]["sample_text"] == VOICE_PREVIEW_SAMPLE_TEXT
        assert synth_calls[0] == ("kokoro", "vi_an", TARGET, VOICE_PREVIEW_SAMPLE_TEXT)

        st_g, hdrs_g, body_g = _http(server, "GET", first_res["body"]["audio_url"])
        assert st_g == 200
        assert hdrs_g["content-type"] == "audio/wav"
        assert body_g == wav_an

        # Repeat click on same narrator voice -> hits cache, zero new synthesis!
        st_c, _, raw_c = _http(
            server,
            "POST",
            "/api/projects/kokoro-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_c == 200
        assert json.loads(raw_c.decode("utf-8"))["cached"] is True
        assert len(synth_calls) == 1

        # Error on alice -> 500 preview_synthesis_failed, then retry succeeds!
        st_err, _, raw_err = _http(
            server,
            "POST",
            "/api/projects/kokoro-cast/voices/preview",
            body={"role": alice_role, "expected_run_number": 1},
            auth=True,
        )
        assert st_err == 500
        assert json.loads(raw_err.decode("utf-8"))["code"] == "preview_synthesis_failed"

        st_retry, _, raw_retry = _http(
            server,
            "POST",
            "/api/projects/kokoro-cast/voices/preview",
            body={"role": alice_role, "expected_run_number": 1},
            auth=True,
        )
        assert st_retry == 200
        retry_body = json.loads(raw_retry.decode("utf-8"))
        st_g2, _, body_g2 = _http(server, "GET", retry_body["audio_url"])
        assert st_g2 == 200
        assert body_g2 == wav_binh

        assert _sha256_file(db_path) == before_db_sha
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 3. Path Safety & Untrusted Preview Metadata Guards
# ---------------------------------------------------------------------------


def test_untrusted_preview_paths_and_fake_audio_headers_are_rejected(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    model_dir = tts_cfg.model

    outside_wav = tmp_path / "outside-secret.wav"
    outside_wav.write_bytes(_tone_wav_bytes(440.0))

    disguised_wav = model_dir / "disguised.wav"
    disguised_wav.write_bytes(b"SQLite format 3\x00not a wave file")

    bad_ext = model_dir / "notes.txt"
    bad_ext.write_text("secret text", encoding="utf-8")

    missing_wav = model_dir / "missing.wav"
    identity = model_identity(tts_cfg)

    _create_phase3_project(
        lib_dir,
        "safety-cast",
        identity,
        narrator_voice="v_outside",
        alice_voice="v_disguised",
    )
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    controller = WebStudioController(svc)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        cases: list[tuple[str, Path, int, str]] = [
            ("v_outside", outside_wav, 403, "forbidden_preview_path"),
            ("v_disguised", disguised_wav, 403, "forbidden_preview_path"),
            ("v_badext", bad_ext, 403, "forbidden_preview_path"),
            ("v_relative", Path("../outside-secret.wav"), 403, "forbidden_preview_path"),
            ("v_missing", missing_wav, 404, "preview_not_found"),
        ]
        for vid, preview_path, expected_status, expected_code in cases:
            with Project(lib_dir / "safety-cast", create=False) as proj:
                proj.set_voice(TARGET, "narrator", identity, vid, False)
            save_cached_voices(
                svc.voice_cache_path,
                tts_cfg,
                TARGET,
                [Voice(vid, f"Test {vid}", "vi", preview=preview_path)],
            )
            st, _, raw = _http(
                server,
                "POST",
                "/api/projects/safety-cast/voices/preview",
                body={"role": "narrator", "expected_run_number": 1},
                auth=True,
            )
            assert st == expected_status, f"Case {vid}: expected {expected_status}, got {st} ({raw!r})"
            assert json.loads(raw.decode("utf-8"))["code"] == expected_code
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. Scope, Run, Revision, Model Mismatch, Unassigned, Missing TTS & Legacy v7 DB
# ---------------------------------------------------------------------------


def test_preview_guards_scope_run_model_unassigned_missing_tts_and_legacy_v7(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    proj_dir, alice_role, bob_role = _create_phase3_project(
        lib_dir,
        "scoped-cast",
        identity,
        narrator_voice="vi_an",
        alice_voice=None,  # Unassigned!
        bob_voice="vi_binh",
        add_second_volume=True,
    )
    assert bob_role is not None
    with Project(proj_dir, create=False) as proj:
        project_runs.new_run(proj)
        project_runs.select_run(proj, 1)

    catalog = [Voice("vi_an", "An", "vi"), Voice("vi_binh", "Bình", "vi")]
    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, catalog)
    def _simple_synth(_cfg: TtsConfig, _vid: str, _lang: str, _txt: str) -> tuple[bytes, str]:
        return _tone_wav_bytes(440.0), "audio/wav"

    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, _l: list(catalog),
        synthesize_preview_fn=_simple_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    _start_server(server)
    try:
        # Unassigned role -> 409 voice_unassigned
        st_u, _, raw_u = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": alice_role, "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st_u == 409
        assert json.loads(raw_u.decode("utf-8"))["code"] == "voice_unassigned"

        # Role only in Volume 2 requested under Volume 1 -> 404 role_not_in_scope
        st_scope, _, raw_scope = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": bob_role, "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st_scope == 404
        assert json.loads(raw_scope.decode("utf-8"))["code"] == "role_not_in_scope"

        # Same role under Volume 2 succeeds!
        st_ok2, _, _ = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": bob_role, "expected_run_number": 1, "volume_id": 2},
            auth=True,
        )
        assert st_ok2 == 200

        # Stale run -> 409 stale_run
        st_run, _, raw_run = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 2, "volume_id": 1},
            auth=True,
        )
        assert st_run == 409
        assert json.loads(raw_run.decode("utf-8"))["code"] == "stale_run"

        # Stale voice_revision & expected_voice_id -> 409 stale_revision
        st_rev, _, raw_rev = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 1, "volume_id": 1, "expected_voice_revision": "stale"},
            auth=True,
        )
        assert st_rev == 409
        assert json.loads(raw_rev.decode("utf-8"))["code"] == "stale_revision"

        st_vid, _, raw_vid = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 1, "volume_id": 1, "expected_voice_id": "vi_binh"},
            auth=True,
        )
        assert st_vid == 409
        assert json.loads(raw_vid.decode("utf-8"))["code"] == "stale_revision"

        # Invalid role syntax -> 400 invalid_role
        st_bad, _, raw_bad = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "../etc/passwd", "expected_run_number": 1},
            auth=True,
        )
        assert st_bad == 400
        assert json.loads(raw_bad.decode("utf-8"))["code"] == "invalid_role"

        # Model mismatch -> 409 voice_model_mismatch
        with Project(proj_dir, create=False) as proj:
            proj.set_voice(TARGET, "narrator", "kokoro:other-model-hash", "vi_an", False)
        st_mm, _, raw_mm = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st_mm == 409
        assert json.loads(raw_mm.decode("utf-8"))["code"] == "voice_model_mismatch"

        # Missing local TTS config -> 422 tts_unavailable
        machine.setValue("tts/model", str(tmp_path / "does-not-exist"))
        machine.setValue("tts/profiles/kokoro/model", str(tmp_path / "does-not-exist"))
        st_notts, _, raw_notts = _http(
            server,
            "POST",
            "/api/projects/scoped-cast/voices/preview",
            body={"role": "narrator", "expected_run_number": 1, "volume_id": 1},
            auth=True,
        )
        assert st_notts == 422
        assert json.loads(raw_notts.decode("utf-8"))["code"] == "tts_unavailable"
    finally:
        server.shutdown()
        server.server_close()

    # Legacy v7 DB (no voices.engine column, no v12 tables) stays read-only & previewable
    legacy_dir, _, _ = _create_phase3_project(
        lib_dir,
        "legacy-v7",
        identity,
        narrator_voice="vi_an",
        alice_voice="vi_binh",
    )
    legacy_db = legacy_dir / "project.db"
    with closing(sqlite3.connect(str(legacy_db))) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.executescript(
            """
            DROP TABLE IF EXISTS chapter_audio_cues;
            DROP TABLE IF EXISTS chapter_audio_index;
            DROP TABLE IF EXISTS studio_job;
            DROP TABLE IF EXISTS script_chunks;
            DROP TABLE IF EXISTS script_warnings;
            DROP TABLE IF EXISTS volume_prescans;
            DROP TABLE IF EXISTS chapter_povs;
            CREATE TABLE voices_v7 (
                version TEXT NOT NULL,
                role TEXT NOT NULL,
                model TEXT NOT NULL,
                voice TEXT NOT NULL,
                locked INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (version, role)
            );
            INSERT INTO voices_v7 (version, role, model, voice, locked)
                SELECT version, role, model, voice, locked FROM voices;
            DROP TABLE voices;
            ALTER TABLE voices_v7 RENAME TO voices;
            PRAGMA user_version = 7;
            """
        )
        conn.commit()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(legacy_db) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    before_legacy_sha = _sha256_file(legacy_db)
    before_legacy_files = sorted(p.relative_to(legacy_dir).as_posix() for p in legacy_dir.rglob("*"))
    machine2, _ = _kokoro_machine(tmp_path)
    svc2 = WebService(lib_dir, machine=machine2, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc2.voice_cache_path, tts_cfg, TARGET, catalog)

    def _legacy_synth(_cfg: TtsConfig, _vid: str, _lang: str, _txt: str) -> tuple[bytes, str]:
        return _tone_wav_bytes(500.0), "audio/wav"

    ctrl2 = WebStudioController(
        svc2,
        load_catalog_fn=lambda _c, _l: list(catalog),
        synthesize_preview_fn=_legacy_synth,
    )
    srv2 = create_server(library_dir=lib_dir, port=0, service=svc2, studio_controller=ctrl2)
    _start_server(srv2)
    try:
        st_leg, _, raw_leg = _http(
            srv2,
            "POST",
            "/api/projects/legacy-v7/voices/preview",
            body={"role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_leg == 200
        leg_body = json.loads(raw_leg.decode("utf-8"))
        st_aud, _, aud_bytes = _http(srv2, "GET", leg_body["audio_url"])
        assert st_aud == 200
        assert aud_bytes[:4] == b"RIFF"
        assert _sha256_file(legacy_db) == before_legacy_sha
        assert sorted(p.relative_to(legacy_dir).as_posix() for p in legacy_dir.rglob("*")) == before_legacy_files
    finally:
        srv2.shutdown()
        srv2.server_close()


# ---------------------------------------------------------------------------
# 5. Real Chromium Browser E2E: Interactive Cast, Real WAV Playback, Scoped Focus & CSP
# ---------------------------------------------------------------------------


def test_phase3_interactive_cast_browser_e2e_playback_edit_focus_and_csp(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    _, alice_role, _ = _create_phase3_project(
        lib_dir,
        "phase3-e2e",
        identity,
        narrator_voice="vi_an",
        alice_voice="vi_binh",
    )
    catalog = [
        Voice("vi_an", "An (Nữ miền Bắc)", "vi"),
        Voice("vi_binh", "Bình (Nam miền Bắc)", "vi"),
        Voice("vi_chi", "Chi (Nữ miền Nam)", "vi"),
    ]
    wav_by_voice = {
        "vi_an": _tone_wav_bytes(350.0, duration_s=0.6),
        "vi_binh": _tone_wav_bytes(480.0, duration_s=0.6),
        "vi_chi": _tone_wav_bytes(560.0, duration_s=0.6),
    }
    fail_state = {"fail_next_alice": True}

    def _synth(cfg: TtsConfig, voice_id: str, lang: str, text: str) -> tuple[bytes, str]:
        del cfg, lang, text
        if voice_id == "vi_binh" and fail_state["fail_next_alice"]:
            fail_state["fail_next_alice"] = False
            raise RuntimeError("Lỗi thử nghiệm bộ đọc cục bộ")
        return wav_by_voice[voice_id], "audio/wav"

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, catalog)
    ctrl = WebStudioController(
        svc,
        load_catalog_fn=lambda _c, _l: list(catalog),
        synthesize_preview_fn=_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=ctrl)

    script_path = tmp_path / "phase3_voices_e2e.mjs"
    script_path.write_text(
        f"""
import assert from "node:assert/strict";
import {{ withBrowserSession }} from {json.dumps((E2E_SCRIPTS_DIR / "cdp_harness.mjs").as_uri())};

const cfg = JSON.parse(process.argv[2]);

await withBrowserSession(
  {{
    chromeBin: cfg.chromeBin,
    viewport: {{ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }},
    reducedMotion: true,
    sessionLabel: "phase3-voices-e2e",
  }},
  async (session) => {{
    await session.navigate(cfg.baseUrl);
    await session.waitFor(
      `document.readyState === "complete" && Boolean(window.StoryPhaseVoices) && document.querySelectorAll("#voice-list .voice-row").length >= 2`,
      {{ timeoutMs: 12000, label: "studio loads project and StoryPhaseVoices" }},
    );

    // Track preview network calls to guarantee zero autoplay on showing tab
    await session.evalJs(`(() => {{
      window.__previewPosts = [];
      const origFetch = window.fetch;
      window.fetch = function(url, init) {{
        if (String(url).includes("/voices/preview") && init && String(init.method || "GET").toUpperCase() === "POST") {{
          window.__previewPosts.push(String(url));
        }}
        return origFetch.apply(this, arguments);
      }};
    }})()`);

    // Ensure Phase 3 view is mounted cleanly (either via Worker A's phase tab or direct contract invocation)
    const mounted = await session.evalJs(`(async () => {{
      const csrf = document.querySelector('meta[name="csrf-token"]').getAttribute("content");
      const apiReq = async (url, opts = {{}}) => {{
        const headers = Object.assign({{}}, opts.headers || {{}});
        if ((opts.method || "GET").toUpperCase() !== "GET") headers["X-CSRF-Token"] = csrf;
        const r = await fetch(url, {{ method: opts.method || "GET", headers, body: opts.body, signal: opts.signal, credentials: "same-origin" }});
        const p = await r.json().catch(() => null);
        if (!r.ok) {{
          const e = new Error((p && p.error) || "HTTP " + r.status);
          e.status = r.status;
          e.code = (p && p.code) || "http_error";
          throw e;
        }}
        return p;
      }};
      const strip = document.getElementById("phase-strip");
      if (strip && strip.shadowRoot) {{
        const tabs = strip.shadowRoot.querySelectorAll('button[role="tab"]');
        if (tabs[2]) tabs[2].click();
      }}
      await new Promise((r) => setTimeout(r, 120));
      const host = document.getElementById("phase-voices-view");
      if (!host) throw new Error("#phase-voices-view host missing");
      const detail = await apiReq("/api/projects/phase3-e2e");
      const voices = await apiReq("/api/projects/phase3-e2e/voices");
      window.__pvDetail = detail;
      window.__pvVoices = voices;
      window.__pvApiReq = apiReq;
      const cards = Array.from(host.querySelectorAll(".pv-card"));
      return {{
        hostHidden: host.hidden,
        cardCount: cards.length,
        avatarSvgs: host.querySelectorAll(".pv-avatar-host .avatar-svg").length,
        voiceTexts: cards.map((c) => c.querySelector(".pv-voice-pill").textContent.trim()),
        previewPostsOnShow: window.__previewPosts.length,
        headStyles: document.querySelectorAll("head style").length,
        bodyStyles: document.querySelectorAll("body style").length,
      }};
    }})()`);

    assert.equal(mounted.hostHidden, false, "Selecting completed Phase 3 tab must show #phase-voices-view");
    assert.equal(mounted.cardCount, 2, "Should render narrator and character cards");
    assert.equal(mounted.avatarSvgs, 2, "Should reuse real SVG portrait avatars");
    assert.ok(mounted.voiceTexts.some((t) => t.includes("An (Nữ miền Bắc)")), "Must show actual assigned narrator voice label");
    assert.ok(mounted.voiceTexts.some((t) => t.includes("Bình (Nam miền Bắc)")), "Must show actual assigned character voice label");
    assert.equal(mounted.previewPostsOnShow, 0, "Must NEVER autoplay or POST preview merely on showing tab");
    assert.equal(mounted.headStyles, 0, "Zero inline <style> in <head>");
    assert.equal(mounted.bodyStyles, 0, "Zero inline <style> in <body>");

    // Keyboard-activate avatar button -> reveals Nghe thử & Đổi giọng
    const revealed = await session.evalJs(`(() => {{
      const host = document.getElementById("phase-voices-view");
      const firstCard = host.querySelector('.pv-card[data-role="narrator"]');
      const avatarBtn = firstCard.querySelector(".pv-avatar-btn");
      avatarBtn.focus();
      avatarBtn.click();
      const tray = firstCard.querySelector(".pv-actions-tray");
      return {{
        expanded: avatarBtn.getAttribute("aria-expanded"),
        trayHidden: tray.hidden,
        previewText: firstCard.querySelector(".pv-preview-btn").textContent.trim(),
        editText: firstCard.querySelector(".pv-edit-btn").textContent.trim(),
      }};
    }})()`);
    assert.equal(revealed.expanded, "true");
    assert.equal(revealed.trayHidden, false);
    assert.equal(revealed.previewText, "Nghe thử");
    assert.equal(revealed.editText, "Đổi giọng");

    // Click Nghe thử -> plays real WAV audio over same-origin GET stream
    await session.evalJs(`document.querySelector('#phase-voices-view .pv-card[data-role="narrator"] .pv-preview-btn').click()`);
    await session.waitFor(
      `(() => {{
        const a = document.querySelector("#phase-voices-view audio.pv-audio");
        return Boolean(a && a.getAttribute("src") && a.getAttribute("src").startsWith("/api/projects/phase3-e2e/voices/preview/") && a.readyState >= 1 && a.duration > 0);
      }})()`,
      {{ timeoutMs: 8000, label: "real WAV voice preview loads and plays" }},
    );

    const playingState = await session.evalJs(`(() => {{
      const a = document.querySelector("#phase-voices-view audio.pv-audio");
      const btn = document.querySelector('#phase-voices-view .pv-card[data-role="narrator"] .pv-preview-btn');
      return {{
        src: a.getAttribute("src"),
        duration: a.duration,
        btnText: btn.textContent.trim(),
        posts: window.__previewPosts.length,
      }};
    }})()`);
    assert.ok(playingState.duration > 0.2, `Expected real WAV duration > 0.2s, got ${{playingState.duration}}`);
    assert.equal(playingState.posts, 1);

    // Leaving tab (active: false) stops playing audio immediately!
    const afterLeave = await session.evalJs(`(() => {{
      const host = document.getElementById("phase-voices-view");
      window.StoryPhaseVoices.sync({{
        host,
        active: false,
        detail: window.__pvDetail,
        voices: window.__pvVoices,
        openVoiceDialog: () => {{}},
        apiRequest: window.__pvApiReq,
        showToast: () => {{}},
      }});
      const a = host.querySelector("audio.pv-audio");
      return {{
        paused: a.paused,
        hasSrc: a.hasAttribute("src"),
        state: window.StoryPhaseVoices.getState(),
      }};
    }})()`);
    assert.equal(afterLeave.paused, true, "Leaving tab must pause preview audio");
    assert.equal(afterLeave.hasSrc, false, "Leaving tab must clear preview audio src");
    assert.equal(afterLeave.state.previewStatus, "idle");

    // Test missing local TTS disabled explanation & unassigned honest label
    const missingTtsUi = await session.evalJs(`(() => {{
      const host = document.getElementById("phase-voices-view");
      const mockVoices = Object.assign({{}}, window.__pvVoices, {{
        tts_ready: false,
        tts_error: "Chưa cấu hình thư mục mô hình TTS.",
        roles: [
          Object.assign({{}}, window.__pvVoices.roles[0], {{ assigned: false, voice_id: "", voice_label: "", preview_mode: "unavailable" }}),
        ],
      }});
      window.StoryPhaseVoices.sync({{
        host,
        active: true,
        detail: window.__pvDetail,
        voices: mockVoices,
        openVoiceDialog: () => {{}},
        apiRequest: window.__pvApiReq,
        showToast: () => {{}},
      }});
      const card = host.querySelector('.pv-card[data-role="narrator"]');
      card.querySelector(".pv-avatar-btn").click();
      return {{
        bannerHidden: host.querySelector(".pv-tts-banner").hidden,
        bannerText: host.querySelector(".pv-tts-banner").textContent.trim(),
        voiceText: card.querySelector(".pv-voice-pill").textContent.trim(),
        previewDisabled: card.querySelector(".pv-preview-btn").disabled,
        noteText: card.querySelector(".pv-role-note").textContent.trim(),
      }};
    }})()`);
    assert.equal(missingTtsUi.bannerHidden, false);
    assert.ok(missingTtsUi.bannerText.includes("Chưa cấu hình thư mục mô hình TTS"));
    assert.equal(missingTtsUi.voiceText, "Chưa gán giọng");
    assert.equal(missingTtsUi.previewDisabled, true);
    assert.ok(missingTtsUi.noteText.length > 0);

    // Assert strictly zero console, runtime, or CSP errors before the intentional 500 retry check
    session.assertNoErrors("phase3-happy-path-playback");

    // Error + Retry flow on alice_role (first synthesis fails with 500, retry succeeds and plays WAV!)
    await session.evalJs(`(() => {{
      const host = document.getElementById("phase-voices-view");
      window.StoryPhaseVoices.sync({{
        host,
        active: true,
        detail: window.__pvDetail,
        voices: window.__pvVoices,
        openVoiceDialog: () => {{}},
        apiRequest: window.__pvApiReq,
        showToast: () => {{}},
      }});
      const aliceCard = host.querySelector('.pv-card[data-role="{alice_role}"]');
      aliceCard.querySelector(".pv-avatar-btn").click();
      aliceCard.querySelector(".pv-preview-btn").click();
    }})()`);
    await session.waitFor(
      `(() => {{
        const note = document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"] .pv-role-note');
        return Boolean(note && !note.hidden && note.getAttribute("role") === "alert" && note.textContent.includes("Lỗi thử nghiệm"));
      }})()`,
      {{ timeoutMs: 8000, label: "preview error alert appears on failure" }},
    );
    const retryBtnText = await session.evalJs(`document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"] .pv-preview-btn').textContent.trim()`);
    assert.equal(retryBtnText, "Thử lại nghe thử", "Failed preview should offer Vietnamese Retry button");
    await session.evalJs(`document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"] .pv-preview-btn').click()`);
    await session.waitFor(
      `(() => {{
        const a = document.querySelector("#phase-voices-view audio.pv-audio");
        return Boolean(a && a.getAttribute("src") && a.readyState >= 1 && a.duration > 0);
      }})()`,
      {{ timeoutMs: 8000, label: "retry preview succeeds and plays real WAV" }},
    );
    await session.evalJs(`window.StoryPhaseVoices.stop()`);

    // Restore live voices & test responsive zero overflow across 1440, 960, 390
    await session.evalJs(`(() => {{
      const host = document.getElementById("phase-voices-view");
      window.StoryPhaseVoices.sync({{
        host,
        active: true,
        detail: window.__pvDetail,
        voices: window.__pvVoices,
        openVoiceDialog: () => {{}},
        apiRequest: window.__pvApiReq,
        showToast: () => {{}},
      }});
      host.querySelector('.pv-card[data-role="narrator"] .pv-avatar-btn').click();
    }})()`);

    for (const [w, h] of [[1440, 900], [960, 600], [390, 844]]) {{
      await session.setViewport({{ width: w, height: h, deviceScaleFactor: 1, mobile: w < 768 }});
      await new Promise((r) => setTimeout(r, 60));
      const overflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
      assert.ok(overflow <= 1, `Horizontal overflow at ${{w}}x${{h}}: ${{overflow}}px`);
    }}

    // Restore real app.js Phase 3 tab wiring & test editing directly from Phase 3 -> focus returns to Phase 3 role (NOT sidebar)!
    await session.setViewport({{ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }});
    await session.evalJs(`(() => {{
      const tabs = document.getElementById("phase-strip").shadowRoot.querySelectorAll('button[role="tab"]');
      tabs[0].click();
      tabs[2].click();
    }})()`);
    await session.waitFor(
      `Boolean(document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"] .pv-avatar-btn'))`,
      {{ timeoutMs: 5000, label: "Phase 3 cards synced via real app.js tab switch" }},
    );
    await session.evalJs(`(() => {{
      const aliceCard = document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"]');
      aliceCard.querySelector(".pv-avatar-btn").click();
      const editBtn = aliceCard.querySelector(".pv-edit-btn");
      editBtn.focus();
      editBtn.click();
    }})()`);
    await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {{
      timeoutMs: 5000,
      label: "voice dialog opens from Phase 3 edit button",
    }});
    await session.evalJs(`(() => {{
      const sel = document.getElementById("voice-dialog-select");
      sel.value = "vi_chi";
      sel.dispatchEvent(new Event("change", {{ bubbles: true }}));
      document.getElementById("voice-dialog-save-btn").click();
    }})()`);
    await session.waitFor(`!document.getElementById("voice-dialog").open`, {{
      timeoutMs: 6000,
      label: "voice dialog closes after saving from Phase 3",
    }});
    const afterPhase3Edit = await session.evalJs(`(() => {{
      const aliceCard = document.querySelector('#phase-voices-view .pv-card[data-role="{alice_role}"]');
      return {{
        voiceLabel: aliceCard.querySelector(".pv-voice-pill").textContent.trim(),
        focusInPhase3: Boolean(document.activeElement && aliceCard.contains(document.activeElement)),
        focusInSidebar: Boolean(document.activeElement && document.activeElement.closest("#voice-list")),
      }};
    }})()`);
    assert.equal(afterPhase3Edit.voiceLabel, "Chi (Nữ miền Nam)", "Phase 3 cast must update immediately after save");
    assert.equal(afterPhase3Edit.focusInPhase3, true, "Editing from Phase 3 MUST return focus to its own role inside #phase-voices-view");
    assert.equal(afterPhase3Edit.focusInSidebar, false, "Editing from Phase 3 MUST NOT move focus to sidebar #voice-list");

    // Test sidebar focus return preservation via #voice-dialog
    await session.evalJs(`(() => {{
      const aliceBtn = document.querySelector('#voice-list .voice-row[data-role="{alice_role}"] button');
      aliceBtn.focus();
      aliceBtn.click();
    }})()`);
    await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {{
      timeoutMs: 5000,
      label: "voice dialog opens from sidebar",
    }});
    await session.evalJs(`(() => {{
      const sel = document.getElementById("voice-dialog-select");
      sel.value = "vi_binh";
      sel.dispatchEvent(new Event("change", {{ bubbles: true }}));
      document.getElementById("voice-dialog-save-btn").click();
    }})()`);
    await session.waitFor(`!document.getElementById("voice-dialog").open`, {{
      timeoutMs: 6000,
      label: "voice dialog closes after saving from sidebar",
    }});
    const focusAfterSidebarSave = await session.evalJs(`Boolean(document.activeElement && document.activeElement.closest("#voice-list"))`);
    assert.equal(focusAfterSidebarSave, true, "Editing from sidebar must still return focus to sidebar #voice-list");

    const unexpectedErrors = session.getErrors().filter(
      (msg) => !(msg.startsWith("LOG[error]:") && msg.includes("/voices/preview") && msg.includes("500")),
    );
    assert.deepEqual(unexpectedErrors, [], `Unexpected console/CSP/runtime errors: ${{JSON.stringify(unexpectedErrors)}}`);
  }},
);
""",
        encoding="utf-8",
    )

    with running_web_server(server) as srv:
        proc = run_node_cdp_script(
            node_bin,
            script_path,
            [json.dumps({"chromeBin": str(chrome_bin), "baseUrl": srv.url})],
            timeout=90,
        )
        assert proc.returncode == 0, f"Phase 3 browser E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


# ---------------------------------------------------------------------------
# 6. Scoped Editing Focus & syncPhaseWorkspaces Integration Test (app.js + phase-voices.js)
# ---------------------------------------------------------------------------


def test_phase3_edit_focus_returns_to_phase3_role_and_updates_via_sync_phase_workspaces(tmp_path: Path) -> None:
    import subprocess

    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("Node.js not found")

    assets_dir = Path(__file__).resolve().parent.parent / "src" / "story_audiobook" / "web" / "assets"
    phase_voices_js = (assets_dir / "phase-voices.js").read_text(encoding="utf-8")
    app_js = (assets_dir / "app.js").read_text(encoding="utf-8")

    # Use the real app.js directly (with its real syncPhaseWorkspaces) and count calls.
    assert "function syncPhaseWorkspaces(" in app_js
    instrumented_app_js = app_js.replace(
        "  function syncPhaseWorkspaces(detailArg, chapterArg) {",
        "  function syncPhaseWorkspaces(detailArg, chapterArg) {\n    window.__syncPhaseWorkspacesCalls = (window.__syncPhaseWorkspacesCalls || 0) + 1;",
        1,
    )

    harness = tmp_path / "phase3_focus_harness.mjs"
    harness.write_text(
        r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...names) { for (const n of names) this.set.add(n); }
  remove(...names) { for (const n of names) this.set.delete(n); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.set.has(name)) { this.set.delete(name); return false; }
      this.set.add(name); return true;
    }
    if (force) this.set.add(name); else this.set.delete(name);
    return Boolean(force);
  }
  contains(name) { return this.set.has(name); }
}

let activeElement = null;
const byId = new Map();

class FakeEl {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.className = "";
    this.classList = new FakeClassList();
    this.dataset = {};
    this.attributes = new Map();
    this.children = [];
    this.parentNode = null;
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.checked = false;
    this.value = "";
    this._text = "";
    this.listeners = new Map();
    this.style = {};
    this.paused = true;
    this.isConnected = true;
  }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this._text + this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    for (const c of this.children) { c.parentNode = null; c.isConnected = false; }
    this.children = [];
    this._text = String(v ?? "");
  }
  setAttribute(k, v) {
    const s = String(v);
    this.attributes.set(k, s);
    if (k === "id") { this.id = s; byId.set(s, this); }
    if (k === "class") this.className = s;
  }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }
  hasAttribute(k) { return this.attributes.has(k); }
  removeAttribute(k) { this.attributes.delete(k); }
  toggleAttribute(k, f) { if (f) this.setAttribute(k, ""); else this.removeAttribute(k); }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    child.isConnected = true;
    this.children.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    child.isConnected = true;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, child);
    else this.children.push(child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) {
      this.children.splice(idx, 1);
      child.parentNode = null;
      child.isConnected = false;
    }
    return child;
  }
  contains(node) {
    if (node === this) return true;
    for (const c of this.children) {
      if (c.contains(node)) return true;
    }
    return false;
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatch(type, evt = {}) {
    for (const fn of (this.listeners.get(type) || [])) fn(evt);
  }
  click() { this.dispatch("click", { preventDefault() {} }); }
  focus() { activeElement = this; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatch("close", {}); }
  pause() { this.paused = true; }
  load() {}
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.children) {
        if (matches(c, sel)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) {
    const parts = String(sel || "").trim().split(/\s+/).filter(Boolean);
    if (parts.length === 0) return null;
    let cur = this;
    while (cur) {
      if (matches(cur, parts[parts.length - 1])) {
        if (parts.length === 1) return cur;
        let idx = parts.length - 2;
        let anc = cur.parentNode;
        while (anc && idx >= 0) {
          if (matches(anc, parts[idx])) idx -= 1;
          anc = anc.parentNode;
        }
        if (idx < 0) return cur;
      }
      cur = cur.parentNode;
    }
    return null;
  }
}

function matches(el, sel) {
  if (sel.startsWith("#")) return el.id === sel.slice(1);
  if (sel.startsWith(".")) {
    const cls = sel.slice(1);
    return el.className.split(/\s+/).includes(cls) || el.classList.contains(cls);
  }
  return el.tagName === sel.toUpperCase();
}

const body = new FakeEl("body");
for (const id of [
  "toast-banner", "project-list", "voice-list", "voices-empty", "voices-heading",
  "phase-strip-row", "phase-strip", "phase-panels", "phase-voices-view", "phase-translation-view",
  "reader-scroll", "voice-dialog", "voice-dialog-form", "voice-dialog-title",
  "voice-dialog-role-info", "voice-refresh-catalog-btn", "voice-dialog-select",
  "voice-dialog-impact", "voice-dialog-lock-field", "voice-dialog-lock", "voice-dialog-error",
  "voice-dialog-cancel-btn", "voice-dialog-save-btn", "project-title", "reader-subtitle",
  "chapter-list", "chapter-list-empty", "volume-select", "primary-action-btn",
  "primary-action-label", "export-output-btn", "export-output-sk",
]) {
  const tag = id === "voice-dialog" ? "dialog" : (id === "voice-dialog-form" ? "form" : "div");
  const el = new FakeEl(tag);
  el.setAttribute("id", id);
  body.appendChild(el);
}

const documentObj = {
  body,
  get activeElement() { return activeElement; },
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeEl(tag),
  createElementNS: (_ns, tag) => new FakeEl(tag),
  querySelector: (s) => {
    if (s.includes("csrf-token")) return { getAttribute: () => "tok-csrf" };
    return null;
  },
  querySelectorAll: () => [],
  addEventListener: () => {},
};

let currentVoice = "vi_an";
let currentVoiceLabel = "An (Nữ)";
let voiceRev = "vrev-1";

function buildVoicesPayload() {
  return {
    project_id: "proj-p3",
    active_run_number: 1,
    selected_volume_id: null,
    engine: "kokoro",
    tts_ready: true,
    tts_error: "",
    catalog_loaded: true,
    catalog_count: 2,
    voice_revision: voiceRev,
    catalog_voices: [
      { id: "vi_an", label: "An (Nữ)" },
      { id: "vi_chi", label: "Chi (Nữ miền Nam)" },
    ],
    roles: [
      {
        role: "narrator",
        label: "Người kể chuyện",
        gender: "narrator",
        traits: "",
        in_scope: true,
        assigned: true,
        model_matches: true,
        valid_in_catalog: true,
        voice_id: currentVoice,
        voice_label: currentVoiceLabel,
        locked: false,
        affected_chapter_count: 1,
        preview_mode: "synthesize",
        preview_reason: "",
      },
    ],
  };
}

const detailPayload = {
  id: "proj-p3",
  title: "Test Phase 3",
  active_run_number: 1,
  selected_volume_id: null,
  volumes: [{ id: 1, title: "Tập 1" }],
  chapters: [{ id: 1, index: 1, volume_id: 1, title: "Ch 1", translation_state: "complete", audio_ready: false }],
  phases: [
    { id: "analyze", index: 1, label: "1. Phân tích", state: "done", done_units: 1, total_units: 1, can_run: false, blockers: [] },
    { id: "translate", index: 2, label: "2. Dịch", state: "done", done_units: 1, total_units: 1, can_run: false, blockers: [] },
    { id: "assign_voices", index: 3, label: "3. Gán giọng", state: "done", done_units: 1, total_units: 1, can_run: false, blockers: [] },
    { id: "synthesize_audio", index: 4, label: "4. Tạo audio", state: "pending", done_units: 0, total_units: 1, can_run: true, blockers: [] },
    { id: "merge_export", index: 5, label: "5. Ghép", state: "blocked", done_units: 0, total_units: 1, can_run: false, blockers: [] },
  ],
  supports_pipeline: true,
  job: { active: false, status: "idle" },
};

const jsonResp = (obj, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  async json() { return JSON.parse(JSON.stringify(obj)); },
});

const fetchFn = async (url, init = {}) => {
  const method = (init.method || "GET").toUpperCase();
  if (url === "/api/status") return jsonResp({ readiness: { all_configured: true, all_verified: true } });
  if (url === "/api/projects") return jsonResp({ projects: [{ id: "proj-p3", title: "Test Phase 3" }] });
  if (url === "/api/projects/proj-p3") return jsonResp(detailPayload);
  if (url === "/api/projects/proj-p3/runs") return jsonResp({ active_run_number: 1, runs: [{ number: 1, active: true, main: true }] });
  if (url.startsWith("/api/projects/proj-p3/voices") && method === "GET") return jsonResp(buildVoicesPayload());
  if (url === "/api/projects/proj-p3/voices/assign" && method === "POST") {
    const parsed = JSON.parse(init.body);
    currentVoice = parsed.voice_id;
    currentVoiceLabel = parsed.voice_id === "vi_chi" ? "Chi (Nữ miền Nam)" : "An (Nữ)";
    voiceRev = "vrev-2";
    return jsonResp({ voice_changed: true, affected_chapter_ids: [1], voices: buildVoicesPayload() });
  }
  return jsonResp({ error: "not found" }, 404);
};

const sandbox = {
  window: null,
  document: documentObj,
  fetch: fetchFn,
  AbortController,
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  setTimeout,
  clearTimeout,
  console,
  URL,
  Event: class { constructor(t) { this.type = t; } },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

vm.runInContext(fs.readFileSync(process.argv[2], "utf-8"), sandbox);
vm.runInContext(fs.readFileSync(process.argv[3], "utf-8"), sandbox);

const flush = () => new Promise((r) => setTimeout(r, 40));
await flush();

// Switch selected phase to assign_voices via real app.js phase strip change event
const phaseStrip = byId.get("phase-strip");
if (phaseStrip) {
  phaseStrip.value = "assign_voices";
  phaseStrip.selected = 2;
  phaseStrip.dispatch("change", { detail: { value: "assign_voices", index: 2 } });
  await flush();
}

assert.ok(sandbox.__syncPhaseWorkspacesCalls >= 1, "loadVoices/renderVoicesList must call syncPhaseWorkspaces()");
const phaseHost = byId.get("phase-voices-view");
const avatarBtn = phaseHost.querySelector(".pv-avatar-btn");
assert.ok(avatarBtn, "Phase 3 card avatar button must be rendered");
avatarBtn.click();

const editBtn = phaseHost.querySelector(".pv-edit-btn");
assert.ok(editBtn, "Phase 3 edit button must be revealed");
editBtn.focus();
editBtn.click();
assert.equal(byId.get("voice-dialog").open, true, "Clicking Phase 3 edit must open #voice-dialog");

byId.get("voice-dialog-select").value = "vi_chi";
byId.get("voice-dialog-form").dispatch("submit", { preventDefault() {} });
await flush();

assert.equal(byId.get("voice-dialog").open, false, "Voice dialog closes after save");
assert.equal(
  phaseHost.querySelector(".pv-voice-pill").textContent.trim(),
  "Chi (Nữ miền Nam)",
  "Phase 3 view must update assigned voice label via syncPhaseWorkspaces()",
);
assert.equal(
  documentObj.activeElement,
  editBtn,
  "Editing from Phase 3 MUST return focus to Phase 3 role button (NOT sidebar #voice-list)",
);
assert.equal(
  byId.get("voice-list").contains(documentObj.activeElement),
  false,
  "Focus must NOT jump to sidebar #voice-list",
);

// Now edit from sidebar #voice-list -> focus MUST return to sidebar #voice-list!
const sidebarBtn = byId.get("voice-list").querySelector("button");
assert.ok(sidebarBtn);
assert.equal(sidebarBtn.textContent.trim(), "Đổi giọng", "Sidebar valid assigned narrator must display Đổi giọng");
assert.equal(sidebarBtn.getAttribute("aria-label"), "Đổi giọng cho Người kể chuyện");
sidebarBtn.focus();
sidebarBtn.click();
assert.equal(byId.get("voice-dialog").open, true);
assert.equal(byId.get("voice-dialog-lock-field").hidden, false, "Single-volume dialog must keep lock field visible");
byId.get("voice-dialog-select").value = "vi_an";
byId.get("voice-dialog-form").dispatch("submit", { preventDefault() {} });
await flush();
assert.equal(byId.get("voice-dialog").open, false);
assert.equal(
  byId.get("voice-list").contains(documentObj.activeElement),
  true,
  "Editing from sidebar must still return focus to sidebar #voice-list",
);

// Verify single-volume lock chip wording vs multi-volume hidden lock chip & series subtitle
const singleLockedVoices = buildVoicesPayload();
singleLockedVoices.roles[0].locked = true;
sandbox.StoryPhaseVoices.sync({
  host: phaseHost,
  active: true,
  detail: detailPayload,
  voices: singleLockedVoices,
  openVoiceDialog: () => {},
  apiRequest: async () => ({}),
  showToast: () => {},
});
const singleLockChip = phaseHost.querySelector(".pv-chip-locked");
assert.ok(singleLockChip, "Single-volume locked role must show lock chip in Phase 3");
assert.equal(singleLockChip.textContent.trim(), "Giữ khi chạy lại");

const multiDetail = Object.assign({}, detailPayload, {
  volumes: [{ id: 1, title: "Tập 1" }, { id: 2, title: "Tập 2" }],
});
sandbox.StoryPhaseVoices.sync({
  host: phaseHost,
  active: true,
  detail: multiDetail,
  voices: singleLockedVoices,
  openVoiceDialog: () => {},
  apiRequest: async () => ({}),
  showToast: () => {},
});
assert.equal(phaseHost.querySelector(".pv-chip-locked"), null, "Multi-volume Phase 3 must hide manual lock chip even for legacy locked=true");
assert.ok(
  phaseHost.querySelector(".pv-subtitle").textContent.includes("mọi tập"),
  "Multi-volume Phase 3 subtitle should reflect automatic cross-volume voice sync",
);
""",
        encoding="utf-8",
    )
    pv_copy = tmp_path / "phase-voices.js"
    pv_copy.write_text(phase_voices_js, encoding="utf-8")
    app_copy = tmp_path / "app-instrumented.js"
    app_copy.write_text(instrumented_app_js, encoding="utf-8")

    proc = subprocess.run(
        [str(node_bin), str(harness), str(pv_copy), str(app_copy)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Focus/sync integration harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

