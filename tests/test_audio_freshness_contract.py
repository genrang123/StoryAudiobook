"""Service/HTTP, Runner, cache-recovery, and scale tests for the shared audio freshness contract."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
from typing import Any, Literal, cast
from urllib.parse import quote
import wave

import pytest

from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.backend import Runner, _usable_cached_clip  # pyright: ignore[reportPrivateUsage]
from story_audiobook.projects import audio_integrity, volume_delete, volume_state
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import audio, local_tts, omni_presets
from story_audiobook.speech.audio import TARGET_CHANNELS, TARGET_SAMPLE_RATE, TARGET_SAMPLE_WIDTH
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebService, create_server
from story_audiobook.web import service as web_service_mod
from story_audiobook.web.config import JsonMachineSettings

import test_omni_preset_audio_cache as omni_cache
import test_phase_rerun as phase_rerun
import test_web_omni_preset_crud as omni_crud
from test_web_studio import _http as raw_http  # pyright: ignore[reportPrivateUsage]


def _noop_set_secret(_base: str, _val: object) -> None:
    return None


def _no_ffmpeg(_cmd: str) -> str | None:
    return None


def _write_pcm_wav(path: Path, *, sample_rate: int = 8000, seconds: float = 0.1, value: int = 1200) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = max(1, int(sample_rate * seconds))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", value) * nframes)
    return path


def _make_nonzero_wav_bytes(*, sample_rate: int = 8000, seconds: float = 1.25, value: int = 1800) -> bytes:
    """Create a valid 1-20s PCM WAV whose first sample is non-zero (for _RecordingOmniModel)."""
    buf = io.BytesIO()
    nframes = max(1, int(sample_rate * seconds))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", value) * nframes)
    return buf.getvalue()


def _write_tone_wav(path: Path, freq_hz: float, *, duration_s: float = 0.12) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    total = max(1, int(TARGET_SAMPLE_RATE * duration_s))
    samples = bytearray()
    for idx in range(total):
        val = int(10_000 * math.sin(2.0 * math.pi * freq_hz * idx / TARGET_SAMPLE_RATE))
        samples.extend(struct.pack("<h", val))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(bytes(samples))


def test_http_engine_switch_back_regenerates_impacted_scope_and_preserves_unrelated_volume_and_lock_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc, server, thread, state, root = phase_rerun._build_service_and_server(  # pyright: ignore[reportPrivateUsage]
        tmp_path, monkeypatch
    )
    pid = root.name
    api = f"/api/projects/{pid}"

    def detail(volume: int | str) -> dict[str, Any]:
        st, obj = phase_rerun._http(server, "GET", f"{api}?volume_id={volume}")  # pyright: ignore[reportPrivateUsage]
        assert st == 200, obj
        return obj

    def run(mode: str = "single", name: str | None = None, volume: int | None = 1, **extra: Any) -> tuple[int, str]:
        body: dict[str, Any] = {"mode": mode, "volume_id": volume, **extra}
        if name is not None:
            body["phase"] = name
        st, data, job = phase_rerun._run_and_wait(svc, server, pid, body)  # pyright: ignore[reportPrivateUsage]
        assert st in (200, 202), (st, data)
        assert st == 200 or job["status"] == "completed", (st, job)
        return st, str(data.get("status", job["status"]))

    def post(url: str, **body: Any) -> dict[str, Any]:
        st, data = phase_rerun._http(server, "POST", url, body=body, auth=True)  # pyright: ignore[reportPrivateUsage]
        assert st == 200, (st, data)
        return data

    try:
        # 1) Build Vol 1, Vol 2, and whole-book merge with Kokoro.
        for vol in (1, 2):
            assert run("continue", volume=vol)[0] == 202
        assert run(name="merge_export", volume=None)[0] == 202

        kokoro_v2_detail = detail(2)
        kokoro_v2_ch_bytes = raw_http(server, "GET", kokoro_v2_detail["chapters"][0]["audio_url"])[2]

        # Verify newly produced merged receipts record chunked sha256 matching actual bytes.
        with Project(root, create=False) as proj:
            for scope_key, fname in (("1", "tap-0001.mp3"), ("2", "tap-0002.mp3"), ("all", "toan-bo.mp3")):
                receipt = json.loads(proj.setting(f"audio_export:vi:{scope_key}"))
                mp3_path = proj.audio_path(1, "vi").with_name(fname)
                assert receipt["sha256"] == hashlib.sha256(mp3_path.read_bytes()).hexdigest()
                assert receipt["file"][0] == mp3_path.stat().st_size

        # 2) Lock-only toggle preserves cached audio -> already_complete, 0 TTS calls.
        kokoro_cfg = TtsConfig("kokoro", Path(sys.executable), Path(str(svc.machine.value("tts/model"))), "cpu")
        voices = [Voice(k, k, "vi") for k in ("v_one", "v_two", "v_three")]
        save_cached_voices(svc.voice_cache_path, kokoro_cfg, "vi", voices)
        with Project(root, create=False) as proj:
            kokoro_assignments = proj.voice_assignments("vi", "kokoro")
        non_narrator = next(role for role in kokoro_assignments if role != "narrator")
        _, old_voice, was_locked = kokoro_assignments[non_narrator]
        lock_resp = post(
            f"{api}/voices/assign",
            expected_run_number=1,
            volume_id=1,
            role=non_narrator,
            voice_id=old_voice,
            locked=not was_locked,
        )
        assert lock_resp["affected_chapter_ids"] == []
        state["tts_calls"].clear()
        assert [p["state"] for p in detail(1)["phases"]] == ["done"] * 5
        assert run("continue", volume=1) == (200, "already_complete")
        assert state["tts_calls"] == []

        # 3) Switch engine to VieNeu (NO VieNeu assignments yet).
        vieneu_dir = tmp_path / "vieneu-model"
        vieneu_dir.mkdir()
        (vieneu_dir / "config.json").write_text("{}", encoding="utf-8")
        hf_cache = tmp_path / "hf-cache"
        hf_cache.mkdir()
        vieneu_cfg = TtsConfig("vieneu", Path(sys.executable), vieneu_dir, "cpu", hf_cache=hf_cache)
        save_cached_voices(svc.voice_cache_path, vieneu_cfg, "vi", voices)
        post(
            "/api/settings",
            scope="global",
            tts={
                "engine": "vieneu",
                "python": sys.executable,
                "model": str(vieneu_dir),
                "device": "cpu",
                "hf_cache": str(hf_cache),
            },
        )
        after_switch_to_vieneu = detail(1)
        assert [p["state"] for p in after_switch_to_vieneu["phases"]] == [
            "done",
            "done",
            "pending",
            "blocked",
            "blocked",
        ]
        assert after_switch_to_vieneu["chapters"][0]["audio_ready"] is False
        assert after_switch_to_vieneu["merged_audio"]["available"] is False

        # Normal Continue on Vol 1 (without manual voices/assign) runs assign_voices + synthesize + merge!
        state["tts_gen"] = 3
        state["tts_calls"].clear()
        assert run("continue", volume=1, voice_strategy="local")[0] == 202
        assert state["tts_calls"]
        vieneu_v1_detail = detail(1)
        assert [p["state"] for p in vieneu_v1_detail["phases"]] == ["done"] * 5
        vieneu_v1_ch_bytes = raw_http(server, "GET", vieneu_v1_detail["chapters"][0]["audio_url"])[2]
        vieneu_v1_merged_bytes = raw_http(server, "GET", vieneu_v1_detail["merged_audio"]["stream_url"])[2]

        # 4) Switch engine BACK to Kokoro (saved Kokoro assignments still exist).
        post("/api/settings", scope="global", tts={"engine": "kokoro"})
        v1_stale = detail(1)

        # Vol 1 was overwritten by VieNeu -> must be stale!
        assert [p["state"] for p in v1_stale["phases"]] == ["done", "done", "done", "pending", "blocked"]
        assert v1_stale["chapters"][0]["audio_ready"] is False
        assert v1_stale["chapters"][0]["audio_stale"] is True
        assert v1_stale["merged_audio"]["available"] is False

        state["tts_calls"].clear()
        state["encode_calls"].clear()
        state["merge_calls"].clear()
        state["tts_gen"] = 4

        # Single chapter synthesize -> 202; subsequent volume synthesize -> 200; single merge -> 202; continue -> 200.
        assert run(name="synthesize_audio", chapter_id=1, volume=1)[0] == 202
        assert run(name="synthesize_audio", volume=1) == (200, "already_complete")
        assert run(name="merge_export", volume=1)[0] == 202
        assert run("continue", volume=1) == (200, "already_complete")
        assert len(state["tts_calls"]) > 0
        assert len(state["encode_calls"]) == 1
        assert len(state["merge_calls"]) == 1

        rebuilt_v1 = detail(1)
        rebuilt_v1_ch_bytes = raw_http(server, "GET", rebuilt_v1["chapters"][0]["audio_url"])[2]
        rebuilt_v1_merged_bytes = raw_http(server, "GET", rebuilt_v1["merged_audio"]["stream_url"])[2]
        assert rebuilt_v1_ch_bytes != vieneu_v1_ch_bytes
        assert rebuilt_v1_merged_bytes != vieneu_v1_merged_bytes

        # Vol 2 kept Kokoro's intact MP3 on disk -> continuing Vol 2 reuses cached audio with 0 TTS & 0 encode calls!
        state["tts_calls"].clear()
        state["encode_calls"].clear()
        run("continue", volume=2)
        assert state["tts_calls"] == []
        assert state["encode_calls"] == []
        v2_after = detail(2)
        assert [p["state"] for p in v2_after["phases"]] == ["done"] * 5
        assert raw_http(server, "GET", v2_after["chapters"][0]["audio_url"])[2] == kokoro_v2_ch_bytes
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_http_omni_emotion_add_replace_rename_and_selective_chapter_regeneration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib = tmp_path / "library"
    lib.mkdir()
    machine, _, voice_dir = omni_crud._omnivoice_machine(tmp_path, lib)  # pyright: ignore[reportPrivateUsage]
    model_dir = omni_cache._make_omni_model_dir(tmp_path)  # pyright: ignore[reportPrivateUsage]
    nar_wav = _write_pcm_wav(tmp_path / "nar.wav", value=123)
    hero_wav = _write_pcm_wav(tmp_path / "hero.wav", value=234)
    nid = omni_presets.create_omni_preset(voice_dir, "Narrator", {"neutral": nar_wav}, language="vi")
    hid = omni_presets.create_omni_preset(voice_dir, "Hero", {"neutral": hero_wav}, language="vi")

    fake_model = omni_cache._RecordingOmniModel()  # pyright: ignore[reportPrivateUsage]
    synth_log = omni_cache._make_worker_session_factory(  # pyright: ignore[reportPrivateUsage]
        monkeypatch, model_dir, voice_dir, fake_model
    )
    tts_cfg = TtsConfig("omnivoice", Path(sys.executable), model_dir, "cpu", voice_dir=voice_dir)

    with Project(lib / "sample", create=True) as proj:
        omni_cache._setup_two_chapter_project(proj, model_identity(tts_cfg), nid, hid)  # pyright: ignore[reportPrivateUsage]
        for ch in proj.chapters():
            with proj.db:
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (ch.id,))
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (ch.id,))
        workflow.synthesize_chapters(proj, tts_cfg, lambda _: None, lambda: False)
        workflow.merge_export(proj, lambda _: None, lambda: False)

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _: {},
        get_secret_fn=lambda _: "",
        set_secret_fn=_noop_set_secret,
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = phase_rerun._start_server(server)  # pyright: ignore[reportPrivateUsage]

    def detail() -> dict[str, Any]:
        st, obj = phase_rerun._http(server, "GET", "/api/projects/sample")  # pyright: ignore[reportPrivateUsage]
        assert st == 200, obj
        return obj

    def patch_hero(parts: list[tuple[str, bytes, str | None, str | None]]) -> dict[str, Any]:
        url = "/api/tts/omnivoice/voices/" + quote(hid, safe="")
        rev = json.loads(omni_crud._http(server, "GET", url)[2])["voice"]["revision"]  # pyright: ignore[reportPrivateUsage]
        ctype, body = omni_crud._encode_multipart([("revision", rev.encode(), None, None), *parts])  # pyright: ignore[reportPrivateUsage]
        st, _, raw = omni_crud._http(  # pyright: ignore[reportPrivateUsage]
            server, "PATCH", url, headers={"Content-Type": ctype}, body=body, auth=True
        )
        info = json.loads(raw)
        assert st == 200, info
        return info

    try:
        before = detail()
        assert [p["state"] for p in before["phases"]] == ["done"] * 5
        ch1_bytes_0 = raw_http(server, "GET", before["chapters"][0]["audio_url"])[2]
        ch2_bytes_0 = raw_http(server, "GET", before["chapters"][1]["audio_url"])[2]
        merged_bytes_0 = raw_http(server, "GET", before["merged_audio"]["stream_url"])[2]
        ch2_mtime_0 = (lib / "sample" / "audio" / "vi" / "0002.mp3").stat().st_mtime_ns

        # 1) Rename-only PATCH preserves cached audio -> already_complete, 0 TTS calls!
        patch_hero([("name", b"Hero Renamed", None, None)])
        synth_log.clear()
        after_rename = detail()
        assert [p["state"] for p in after_rename["phases"]] == ["done"] * 5
        st_rn, resp_rn, _ = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "sample", {"mode": "continue"}
        )
        assert st_rn == 200 and resp_rn["status"] == "already_complete"
        assert synth_log == []

        # 2) Add used happy emotion sample -> invalidates ONLY Chapter 1 + merge; Chapter 2 preserved!
        patch_hero([("happy", _make_nonzero_wav_bytes(value=1450), "happy.wav", "audio/wav")])
        after_add = detail()
        assert [p["state"] for p in after_add["phases"]] == ["done", "done", "done", "partial", "blocked"]
        assert after_add["chapters"][0]["audio_ready"] is False
        assert after_add["chapters"][0]["audio_stale"] is True
        assert after_add["chapters"][1]["audio_ready"] is True
        assert after_add["merged_audio"]["available"] is False

        # Single chapter 2 is still complete (0 TTS); normal continue regenerates ONLY chapter 1 + merges!
        synth_log.clear()
        st_c2, resp_c2, _ = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "sample", {"mode": "single", "phase": "synthesize_audio", "chapter_id": 2}
        )
        assert st_c2 == 200 and resp_c2["status"] == "already_complete"
        assert synth_log == []

        st_cont, _, job_cont = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "sample", {"mode": "continue"}
        )
        assert st_cont == 202 and job_cont["status"] == "completed"
        assert len(synth_log) == 4  # Only Ch 1's 4 spans, never Ch 2!
        assert all(item["text"] != "Chỉ có người kể ở chương hai." for item in synth_log)

        after_rebuild = detail()
        assert [p["state"] for p in after_rebuild["phases"]] == ["done"] * 5
        ch1_bytes_1 = raw_http(server, "GET", after_rebuild["chapters"][0]["audio_url"])[2]
        ch2_bytes_1 = raw_http(server, "GET", after_rebuild["chapters"][1]["audio_url"])[2]
        merged_bytes_1 = raw_http(server, "GET", after_rebuild["merged_audio"]["stream_url"])[2]
        assert ch1_bytes_1 != ch1_bytes_0
        assert merged_bytes_1 != merged_bytes_0
        assert ch2_bytes_1 == ch2_bytes_0
        assert (lib / "sample" / "audio" / "vi" / "0002.mp3").stat().st_mtime_ns == ch2_mtime_0

        # 3) Replace existing happy emotion sample -> again invalidates ONLY Chapter 1 + merge!
        patch_hero([("happy", _make_nonzero_wav_bytes(value=2750), "happy2.wav", "audio/wav")])
        after_replace = detail()
        assert [p["state"] for p in after_replace["phases"]] == ["done", "done", "done", "partial", "blocked"]
        assert after_replace["chapters"][0]["audio_ready"] is False
        assert after_replace["chapters"][1]["audio_ready"] is True
        assert after_replace["merged_audio"]["available"] is False

        synth_log.clear()
        st_cont2, _, job_cont2 = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "sample", {"mode": "continue"}
        )
        assert st_cont2 == 202 and job_cont2["status"] == "completed"
        assert len(synth_log) == 4
        assert detail()["merged_audio"]["available"] is True
        assert (lib / "sample" / "audio" / "vi" / "0002.mp3").stat().st_mtime_ns == ch2_mtime_0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_normal_continue_after_voice_assignment_executes_downstream_or_exposes_blocker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc, server, thread, state, root = phase_rerun._build_service_and_server(  # pyright: ignore[reportPrivateUsage]
        tmp_path, monkeypatch
    )
    pid = root.name
    api = f"/api/projects/{pid}"
    try:
        assert phase_rerun._run_and_wait(svc, server, pid, {"mode": "continue", "volume_id": 1})[0] == 202  # pyright: ignore[reportPrivateUsage]
        kokoro_cfg = TtsConfig("kokoro", Path(sys.executable), Path(str(svc.machine.value("tts/model"))), "cpu")
        voices = [Voice(k, k, "vi") for k in ("v_one", "v_two", "v_three")]
        save_cached_voices(svc.voice_cache_path, kokoro_cfg, "vi", voices)
        with Project(root, create=False) as proj:
            assignments = proj.voice_assignments("vi", "kokoro")
            role = next(r for r in assignments if r != "narrator" and 1 in proj.chapters_for_voice_role(r))
        old_voice = assignments[role][1]
        alt_voice = next(v.id for v in voices if v.id != old_voice)

        st_pol, _ = phase_rerun._http(  # pyright: ignore[reportPrivateUsage]
            server,
            "POST",
            f"{api}/voices/policy",
            body={"expected_run_number": 1, "allow_all": True, "voice_ids": None, "share": True},
            auth=True,
        )
        assert st_pol == 200

        st_assign, assign_data = phase_rerun._http(  # pyright: ignore[reportPrivateUsage]
            server,
            "POST",
            f"{api}/voices/assign",
            body={
                "expected_run_number": 1,
                "volume_id": 1,
                "role": role,
                "voice_id": alt_voice,
                "locked": True,
            },
            auth=True,
        )
        assert st_assign == 200
        assert assign_data["affected_chapter_ids"] == [1]

        # When FFmpeg is unavailable, normal Continue MUST expose 422 missing_ffmpeg blocker (never already_complete!).
        orig_which = svc._which_fn  # pyright: ignore[reportPrivateUsage]
        svc._which_fn = _no_ffmpeg  # pyright: ignore[reportPrivateUsage]
        st_blk, blk_data = phase_rerun._http(  # pyright: ignore[reportPrivateUsage]
            server,
            "POST",
            f"{api}/run",
            body={"mode": "continue", "volume_id": 1},
            auth=True,
        )
        assert st_blk == 422
        assert blk_data["code"] == "missing_ffmpeg"

        # Restore FFmpeg -> normal Continue executes synthesize_audio + merge_export!
        svc._which_fn = orig_which  # pyright: ignore[reportPrivateUsage]
        state["tts_calls"].clear()
        state["merge_calls"].clear()
        st_go, _, job_go = phase_rerun._run_and_wait(svc, server, pid, {"mode": "continue", "volume_id": 1})  # pyright: ignore[reportPrivateUsage]
        assert st_go == 202 and job_go["status"] == "completed"
        assert state["tts_calls"]
        assert state["merge_calls"]
        _, after_det = phase_rerun._http(server, "GET", f"{api}?volume_id=1")  # pyright: ignore[reportPrivateUsage]
        assert [p["state"] for p in after_det["phases"]] == ["done"] * 5
        assert after_det["merged_audio"]["available"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_chapter_audio_index_receipt_mismatch_and_zero_byte_replacement_trigger_rebuild(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        pytest.skip("ffmpeg not installed on PATH")

    lib = tmp_path / "lib"
    proj_dir = lib / "receipt-rebuild"
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    machine = JsonMachineSettings(tmp_path / "machine.json")
    machine.setValue("tts/engine", "kokoro")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(model_dir))
    machine.setValue("tts/device", "cpu")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    identity = model_identity(tts_cfg)

    with Project(proj_dir, create=True) as proj:
        src = tmp_path / "story.txt"
        src.write_text("One.\nTwo.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "One."), DraftChapter("Ch 2", "Two.")])
        with proj.script_transaction():
            for cid, txt, vi in ((1, "One.", "Một."), (2, "Two.", "Hai.")):
                proj.apply_analysis(cid, 0, len(txt), [AnalysisSpan(0, len(txt), "narrator", "SYS_NARRATOR")], [], {})
                span = proj.spans(cid)[0]
                proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (span.id,))
                proj.save_generated(cid, "vi", {span.id: vi})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (cid,))
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (cid,))
        proj.set_voice("vi", "narrator", identity, "vi_an", True)

    synth_calls: list[str] = []

    class _ToneSession:
        def __init__(self, _cfg: TtsConfig, **_kw: object) -> None:
            pass

        def __enter__(self) -> _ToneSession:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def voices(self, lang: str) -> list[Voice]:
            return [Voice("vi_an", "An", lang)]

        def synthesize(self, text: str, _voice: str, _lang: str, output: Path) -> None:
            synth_calls.append(text.strip())
            _write_tone_wav(output, 330.0)

    monkeypatch.setattr(workflow, "TtsSession", _ToneSession)
    monkeypatch.setattr(backend, "TtsSession", _ToneSession)

    svc = WebService(lib, machine=machine, installed_tts_fn=lambda _: {}, which_fn=lambda _: ffmpeg_bin)
    save_cached_voices(svc.voice_cache_path, tts_cfg, "vi", [Voice("vi_an", "An", "vi")])
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = phase_rerun._start_server(server)  # pyright: ignore[reportPrivateUsage]
    try:
        # Initial full build with real FFmpeg -> creates chapter_audio_index + merged MP3.
        assert phase_rerun._run_and_wait(svc, server, "receipt-rebuild", {"mode": "continue"})[0] == 202  # pyright: ignore[reportPrivateUsage]
        ch1_path = proj_dir / "audio" / "vi" / "0001.mp3"
        ch2_path = proj_dir / "audio" / "vi" / "0002.mp3"
        ch2_mtime_before = ch2_path.stat().st_mtime_ns
        with Project(proj_dir, create=False) as proj:
            assert proj.get_chapter_audio_index(1, "vi") is not None

        # A) Zero-byte replacement on 0001.mp3 -> must NOT hide behind merged export; must rebuild!
        ch1_path.write_bytes(b"")
        _, det_zero = phase_rerun._http(server, "GET", "/api/projects/receipt-rebuild")  # pyright: ignore[reportPrivateUsage]
        assert det_zero["chapters"][0]["audio_ready"] is False
        assert det_zero["chapters"][0]["audio_merged_only"] is False
        assert det_zero["chapters"][1]["audio_ready"] is True
        assert det_zero["merged_audio"]["available"] is False
        assert [p["state"] for p in det_zero["phases"]] == ["done", "done", "done", "partial", "blocked"]

        synth_calls.clear()
        st_z, _, job_z = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "receipt-rebuild", {"mode": "continue"}
        )
        assert st_z == 202 and job_z["status"] == "completed"
        assert synth_calls == ["Một."]  # Only damaged Ch 1 rebuilt; Ch 2 preserved!
        assert ch1_path.stat().st_size > 0
        assert ch2_path.stat().st_mtime_ns == ch2_mtime_before

        # B) Receipt mismatch on existing chapter_audio_index (overwrite 0001.mp3 with different size/bytes).
        ch1_path.write_bytes(b"TAMPERED-MP3-PAYLOAD")
        _, det_mm = phase_rerun._http(server, "GET", "/api/projects/receipt-rebuild")  # pyright: ignore[reportPrivateUsage]
        assert det_mm["chapters"][0]["audio_ready"] is False
        assert det_mm["chapters"][0]["audio_stale"] is True
        assert det_mm["merged_audio"]["available"] is False
        assert [p["state"] for p in det_mm["phases"]] == ["done", "done", "done", "partial", "blocked"]

        synth_calls.clear()
        st_m, _, job_m = phase_rerun._run_and_wait(  # pyright: ignore[reportPrivateUsage]
            svc, server, "receipt-rebuild", {"mode": "single", "phase": "synthesize_audio", "chapter_id": 1}
        )
        assert st_m == 202 and job_m["status"] == "completed"
        assert synth_calls == ["Một."]
        assert ch1_path.read_bytes() != b"TAMPERED-MP3-PAYLOAD"
        with Project(proj_dir, create=False) as proj:
            idx = proj.get_chapter_audio_index(1, "vi")
            assert idx is not None and idx["file_size"] == ch1_path.stat().st_size
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        svc.close()


def test_legacy_playable_indexed_unindexed_and_merged_only_preserved_when_tts_unavailable(
    tmp_path: Path,
) -> None:
    lib = tmp_path / "lib"
    machine = JsonMachineSettings(tmp_path / "empty-machine.json")  # No TTS configured!

    # 1) Archive with real 64-hex fingerprints: Ch 1 indexed, Ch 2 unindexed.
    p1_dir = lib / "legacy-chapters"
    fp1 = hashlib.sha256(b"legacy-ch1").hexdigest()
    fp2 = hashlib.sha256(b"legacy-ch2").hexdigest()
    with Project(p1_dir, create=True) as proj:
        src = tmp_path / "a.txt"
        src.write_text("A.\nB.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "A."), DraftChapter("Ch 2", "B.")])
        with proj.script_transaction():
            for cid, txt, vi, fp in ((1, "A.", "Mot.", fp1), (2, "B.", "Hai.", fp2)):
                proj.apply_analysis(cid, 0, len(txt), [AnalysisSpan(0, len(txt), "narrator", "SYS_NARRATOR")], [], {})
                span = proj.spans(cid)[0]
                proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (span.id,))
                proj.save_generated(cid, "vi", {span.id: vi})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (cid,))
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate','vi','done')", (cid,))
                mp3 = proj.audio_path(cid, "vi")
                mp3.parent.mkdir(parents=True, exist_ok=True)
                mp3.write_bytes(b"ID3" + f"data-{cid}".encode() * 16)
                proj.db.execute("INSERT OR REPLACE INTO audio VALUES (?,'vi',?,1)", (cid, fp))
        st1 = proj.audio_path(1, "vi").stat()
        proj.save_chapter_audio_index(
            1,
            "vi",
            audio_fingerprint=fp1,
            file_size=st1.st_size,
            file_mtime_ns=st1.st_mtime_ns,
            sample_rate=24_000,
            frame_count=24_000,
            peaks=b"\x40\x80",
            cues=[(0, proj.spans(1)[0].id, 0, 24_000)],
        )

    # 2) Legacy merged-only archive with real 64-hex fingerprint and legacy receipt (no sha256).
    p2_dir = lib / "legacy-merged-only"
    fp_m = hashlib.sha256(b"legacy-merged").hexdigest()
    with Project(p2_dir, create=True) as proj:
        src2 = tmp_path / "b.txt"
        src2.write_text("Only.", encoding="utf-8")
        proj.append_volume(src2, [DraftChapter("Ch 1", "Only.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, 5, [AnalysisSpan(0, 5, "narrator", "SYS_NARRATOR")], [], {})
            span = proj.spans(1)[0]
            proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (span.id,))
            proj.save_generated(1, "vi", {span.id: "Duy nhất."})
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','vi','done')")
            proj.db.execute("INSERT OR REPLACE INTO audio VALUES (1,'vi',?,1)", (fp_m,))
        merged = proj.audio_path(1, "vi").with_name("toan-bo.mp3")
        merged.parent.mkdir(parents=True, exist_ok=True)
        merged.write_bytes(b"ID3MERGED-LEGACY" * 8)
        mst = merged.stat()
        proj.set_setting(
            "audio_export:vi:all",
            json.dumps({"chapters": [[1, fp_m]], "file": [mst.st_size, mst.st_mtime_ns]}),
        )

    svc = WebService(lib, machine=machine, installed_tts_fn=lambda _: {}, which_fn=lambda _: "ffmpeg")
    try:
        det1 = svc.get_project_detail("legacy-chapters")
        assert det1["chapters"][0]["audio_ready"] is True
        assert det1["chapters"][0]["audio_url"] is not None
        assert det1["chapters"][1]["audio_ready"] is True
        assert det1["chapters"][1]["audio_url"] is not None
        assert {p["id"]: p["state"] for p in det1["phases"]}["synthesize_audio"] == "done"

        det2 = svc.get_project_detail("legacy-merged-only")
        assert det2["chapters"][0]["audio_ready"] is False
        assert det2["chapters"][0]["audio_merged_only"] is True
        assert det2["merged_audio"]["available"] is True
        phases2 = {p["id"]: p["state"] for p in det2["phases"]}
        assert phases2["synthesize_audio"] == "done"
        assert phases2["merge_export"] == "done"
    finally:
        svc.close()


def test_repeated_polls_do_not_rehash_model_weights_or_synthesize(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib = tmp_path / "lib"
    proj_dir = lib / "poll-book"
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir()
    weights = model_dir / "model.onnx"
    weights.write_bytes(b"WEIGHTS-V1")

    machine = JsonMachineSettings(tmp_path / "machine.json")
    machine.setValue("tts/engine", "kokoro")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(model_dir))
    machine.setValue("tts/device", "cpu")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    identity = model_identity(tts_cfg)

    with Project(proj_dir, create=True) as proj:
        src = tmp_path / "p.txt"
        src.write_text("Hello.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "Hello.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, 6, [AnalysisSpan(0, 6, "narrator", "SYS_NARRATOR")], [], {})
            span = proj.spans(1)[0]
            proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (span.id,))
            proj.save_generated(1, "vi", {span.id: "Xin chào."})
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','vi','done')")
        proj.set_voice("vi", "narrator", identity, "vi_an", True)

    identity_calls = 0
    real_identity: Callable[[object], str] = web_service_mod.model_identity

    def _counted_identity(cfg: object) -> str:
        nonlocal identity_calls
        identity_calls += 1
        return real_identity(cfg)

    monkeypatch.setattr(web_service_mod, "model_identity", _counted_identity)
    monkeypatch.setattr(local_tts, "model_identity", _counted_identity)

    synth_calls = 0

    def _forbid_synth(*_args: object, **_kwargs: object) -> list[int]:
        nonlocal synth_calls
        synth_calls += 1
        return []

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        synthesize_fn=_forbid_synth,
    )
    save_cached_voices(svc.voice_cache_path, tts_cfg, "vi", [Voice("vi_an", "An", "vi")])
    identity_calls = 0
    try:
        for _ in range(5):
            svc.get_project_detail("poll-book")
        # First poll caches model_identity + voice catalog hint; polls 2..5 do ZERO weight hashing!
        assert identity_calls <= 2
        before_change = identity_calls
        for _ in range(5):
            svc.get_project_detail("poll-book")
        assert identity_calls == before_change
        assert synth_calls == 0

        # When model file changes on disk, next poll notices immediately and recomputes identity!
        weights.write_bytes(b"WEIGHTS-V2-LONGER")
        svc.get_project_detail("poll-book")
        assert identity_calls > before_change
    finally:
        svc.close()


def test_runner_compatibility_silent_clip_recovery_sha256_receipt_and_single_query_merge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Silent and near-silent PCM cached WAV clips are rejected by _usable_cached_clip and regenerated on recovery.
    silent_clip = _write_pcm_wav(tmp_path / "silent.wav", value=0)
    near_silent_clip = _write_pcm_wav(tmp_path / "near_silent.wav", value=10)
    voiced_clip = _write_pcm_wav(tmp_path / "voiced.wav", value=1200)
    assert _usable_cached_clip(silent_clip) is False
    assert _usable_cached_clip(near_silent_clip) is False
    assert _usable_cached_clip(voiced_clip) is True

    model_k = tmp_path / "kokoro"
    model_k.mkdir()
    (model_k / "config.json").write_text("k", encoding="utf-8")
    model_v = tmp_path / "vieneu"
    model_v.mkdir()
    (model_v / "config.json").write_text("v", encoding="utf-8")
    hf_cache = tmp_path / "hf"
    hf_cache.mkdir()
    tts_k = TtsConfig("kokoro", Path(sys.executable), model_k, "cpu")
    tts_v = TtsConfig("vieneu", Path(sys.executable), model_v, "cpu", hf_cache=hf_cache)
    id_k = model_identity(tts_k)
    id_v = model_identity(tts_v)

    synth_log: list[tuple[str, str]] = []

    class _Session:
        def __init__(self, cfg: TtsConfig) -> None:
            self.config = cfg

        def __enter__(self) -> _Session:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def voices(self, lang: str) -> list[Voice]:
            return [Voice("v1", "V1", lang)]

        def synthesize(self, text: str, voice: str, _lang: str, output: Path) -> None:
            synth_log.append((self.config.engine, text.strip()))
            _write_pcm_wav(output, value=1500 if self.config.engine == "kokoro" else 2500)

    def _encode(clips: list[Path], out: Path, **_kw: object) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"MP3:" + b"|".join(c.read_bytes()[:48] for c in clips))

    def _merge(paths: list[Path], out: Path) -> None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"MERGED:" + b"|".join(p.read_bytes() for p in paths))

    monkeypatch.setattr(backend, "TtsSession", _Session)
    monkeypatch.setattr(backend, "encode_chapter", _encode)
    monkeypatch.setattr(backend, "merge_chapters", _merge)

    with Project(tmp_path / "runner-book", create=True) as proj:
        src = tmp_path / "r.txt"
        src.write_text("Line one.\nLine two.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "Line one.\nLine two.")])
        with proj.script_transaction():
            proj.apply_analysis(
                1,
                0,
                len("Line one.\nLine two."),
                [
                    AnalysisSpan(0, len("Line one.\n"), "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(len("Line one.\n"), len("Line one.\nLine two."), "narrator", "SYS_NARRATOR"),
                ],
                [],
                {},
            )
            spans = proj.spans(1)
            for sp in spans:
                proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (sp.id,))
            proj.save_generated(1, "vi", {spans[0].id: "Câu một.", spans[1].id: "Câu hai."})
        proj.set_voice("vi", "narrator", id_k, "v1", True)
        proj.set_voice("vi", "narrator", id_v, "v1", True)

        # Pre-seed clip cache: clip 1 is valid non-silent WAV (reused!), clip 2 is pure silence (discarded & regenerated!).
        clips_dir = proj.output_root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        k1 = audio.clip_key("Câu một.", id_k, "v1", "vi")
        k2 = audio.clip_key("Câu hai.", id_k, "v1", "vi")
        _write_pcm_wav(clips_dir / f"{k1}.wav", value=1111)
        _write_pcm_wav(clips_dir / f"{k2}.wav", value=0)

        runner = Runner(proj)
        runner.run("audio", "vi", None, tts=tts_k)
        assert synth_log == [("kokoro", "Câu hai.")]

        # Verify receipt contains chunked sha256 matching merged output bytes.
        merged_path = proj.audio_path(1, "vi").with_name("toan-bo.mp3")
        receipt_k = json.loads(proj.setting("audio_export:vi:all"))
        assert receipt_k["sha256"] == hashlib.sha256(merged_path.read_bytes()).hexdigest()

        # Runner.run with VieNeu MUST NOT short-circuit on Kokoro's toan-bo.mp3!
        synth_log.clear()
        runner.run("audio", "vi", None, tts=tts_v)
        assert synth_log == [("vieneu", "Câu một."), ("vieneu", "Câu hai.")]
        receipt_v = json.loads(proj.setting("audio_export:vi:all"))
        assert receipt_v["sha256"] == hashlib.sha256(merged_path.read_bytes()).hexdigest()

        # invalidate_audio_exports preserves sha256 while marking stale=True.
        proj.invalidate_audio_exports(1, "vi")
        stale_receipt = json.loads(proj.setting("audio_export:vi:all"))
        assert stale_receipt["stale"] is True
        assert stale_receipt["sha256"] == receipt_v["sha256"]

    # 2) Cached 50-chapter merge_export verifies the receipt ONCE (1 audio fingerprint SELECT, not 50).
    with Project(tmp_path / "scale-50", create=True) as proj50:
        n = 50
        src50 = tmp_path / "s50.txt"
        src50.write_text("Hello.", encoding="utf-8")
        proj50.append_volume(src50, [DraftChapter(f"Ch {i + 1}", "Hello.") for i in range(n)])
        out = proj50.audio_path(1, "vi").with_name("toan-bo.mp3")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ID3-MERGED-50")
        rows = [[i + 1, hashlib.sha256(str(i + 1).encode()).hexdigest()] for i in range(n)]
        with proj50.db:
            proj50.db.executemany(
                "INSERT INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,1)",
                [(cid, "vi", fp) for cid, fp in rows],
            )
        st = out.stat()
        proj50.set_setting(
            "audio_export:vi:all",
            json.dumps({"chapters": rows, "file": [st.st_size, st.st_mtime_ns]}),
        )
        fp_selects = 0

        def _trace(sql: str) -> None:
            nonlocal fp_selects
            if "SELECT chapter, fingerprint, current FROM audio" in sql:
                fp_selects += 1

        proj50.db.set_trace_callback(_trace)
        try:
            assert workflow.merge_export(proj50, lambda _: None, lambda: False, export_txt=False) == out
        finally:
            proj50.db.set_trace_callback(None)
        assert fp_selects == 1


def _write_sine_wav(path: Path, *, freq_hz: float = 440.0, seconds: float = 0.25) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = max(1, int(TARGET_SAMPLE_RATE * seconds))
    frames = b"".join(
        struct.pack("<h", int(12000 * math.sin(2.0 * math.pi * freq_hz * idx / TARGET_SAMPLE_RATE)))
        for idx in range(nframes)
    )
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(frames)
    return path


@pytest.mark.parametrize("action", ["reset", "delete"])
@pytest.mark.parametrize(
    "replace_mode",
    ["inplace_same_size_mtime", "atomic_same_size_mtime", "copy2_different_size"],
)
def test_real_merge_staged_digest_preserves_external_backup_restored_before_receipt(
    tmp_path: Path,
    action: Literal["reset", "delete"],
    replace_mode: Literal["inplace_same_size_mtime", "atomic_same_size_mtime", "copy2_different_size"],
) -> None:
    """P0 regression: external backup restore between publish and receipt must never be adopted or deleted."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not installed on PATH")

    src1 = tmp_path / "v1.txt"
    src2 = tmp_path / "v2.txt"
    src1.write_text("Volume one text.", encoding="utf-8")
    src2.write_text("Volume two text.", encoding="utf-8")

    with Project(tmp_path / "toctou-book", create=True) as proj:
        proj.append_volume(src1, [DraftChapter("Ch 1", "Volume one text.")])
        proj.append_volume(src2, [DraftChapter("Ch 2", "Volume two text.")])

        # Produce real FFmpeg chapter MP3s for both volumes.
        wav1 = _write_sine_wav(tmp_path / "c1.wav", freq_hz=440.0)
        wav2 = _write_sine_wav(tmp_path / "c2.wav", freq_hz=660.0)
        ch1_mp3 = proj.audio_path(1, "vi")
        ch2_mp3 = proj.audio_path(2, "vi")
        enc1 = audio.encode_chapter([wav1], ch1_mp3, ffmpeg=ffmpeg_bin)
        enc2 = audio.encode_chapter([wav2], ch2_mp3, ffmpeg=ffmpeg_bin)
        assert enc1.file_size is not None and enc1.file_mtime_ns is not None
        assert enc2.file_size is not None and enc2.file_mtime_ns is not None
        assert enc1.file_size == ch1_mp3.stat().st_size
        assert enc1.file_mtime_ns == ch1_mp3.stat().st_mtime_ns
        assert enc2.file_size == ch2_mp3.stat().st_size
        assert enc2.file_mtime_ns == ch2_mp3.stat().st_mtime_ns

        fp1 = hashlib.sha256(b"real-ch1").hexdigest()
        fp2 = hashlib.sha256(b"real-ch2").hexdigest()
        proj.save_chapter_audio_index(
            1, "vi", audio_fingerprint=fp1,
            file_size=enc1.file_size, file_mtime_ns=enc1.file_mtime_ns,
            sample_rate=enc1.sample_rate, frame_count=enc1.frame_count,
            peaks=enc1.peaks, cues=[],
        )
        proj.save_chapter_audio_index(
            2, "vi", audio_fingerprint=fp2,
            file_size=enc2.file_size, file_mtime_ns=enc2.file_mtime_ns,
            sample_rate=enc2.sample_rate, frame_count=enc2.frame_count,
            peaks=enc2.peaks, cues=[],
        )

        # Control: normal unmodified volume 2 export records staged sha256 cleanly (no stale flag).
        v2_out = workflow.merge_export(
            proj, lambda _: None, lambda: False,
            version="vi", volume_id=2, export_txt=False,
            merge=lambda paths, out: audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin),
        )
        v2_receipt = json.loads(proj.setting("audio_export:vi:2"))
        assert v2_receipt["sha256"] == hashlib.sha256(v2_out.read_bytes()).hexdigest()
        assert "stale" not in v2_receipt
        assert proj.scope_audio_export_path("vi", "2", current=True) == v2_out

        # Now merge volume 1 AND whole-book with deterministic after_replace hook that restores
        # an external user backup AFTER os.replace(temporary, target) and BEFORE receipt commit.
        recorded_generated: dict[str, tuple[bytes, int, int]] = {}
        expected_backups: dict[str, bytes] = {}

        def _make_racy_merge(scope_key: str) -> Callable[[list[Path], Path], audio.MergedAudio]:
            def _merge(paths: list[Path], out: Path) -> audio.MergedAudio:
                def _after_replace() -> None:
                    gen_bytes = out.read_bytes()
                    gen_st = out.stat()
                    recorded_generated[scope_key] = (gen_bytes, gen_st.st_size, gen_st.st_mtime_ns)
                    if replace_mode == "copy2_different_size":
                        backup_src = tmp_path / f"user-backup-{scope_key}.mp3"
                        backup_bytes = b"USER-BACKUP-DIFFERENT-SIZE-" + scope_key.encode("ascii") + b"!" * 77
                        backup_src.write_bytes(backup_bytes)
                        os.utime(backup_src, ns=(gen_st.st_atime_ns, gen_st.st_mtime_ns - 5_000_000_000))
                        shutil.copy2(backup_src, out)
                        expected_backups[scope_key] = backup_bytes
                    else:
                        # Construct user backup with IDENTICAL byte length and IDENTICAL mtime_ns.
                        backup_bytes = (b"USER-BACKUP-SAME-SIZE-" + scope_key.encode("ascii") + b"-")
                        backup_bytes = (backup_bytes * ((gen_st.st_size // len(backup_bytes)) + 1))[:gen_st.st_size]
                        assert len(backup_bytes) == gen_st.st_size
                        assert backup_bytes != gen_bytes
                        expected_backups[scope_key] = backup_bytes
                        if replace_mode == "inplace_same_size_mtime":
                            out.write_bytes(backup_bytes)
                            os.utime(out, ns=(gen_st.st_atime_ns, gen_st.st_mtime_ns))
                        else:
                            staged_backup = out.parent / f".ext-backup-{scope_key}.mp3"
                            staged_backup.write_bytes(backup_bytes)
                            os.utime(staged_backup, ns=(gen_st.st_atime_ns, gen_st.st_mtime_ns))
                            os.replace(staged_backup, out)

                return audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin, after_replace=_after_replace)

            return _merge

        v1_out = proj.audio_path(1, "vi").with_name("tap-0001.mp3")
        all_out = proj.audio_path(1, "vi").with_name("toan-bo.mp3")
        with pytest.raises(RuntimeError, match="thay đổi bên ngoài"):
            workflow.merge_export(
                proj, lambda _: None, lambda: False,
                version="vi", volume_id=1, export_txt=False,
                merge=_make_racy_merge("1"),
            )
        with pytest.raises(RuntimeError, match="thay đổi bên ngoài"):
            workflow.merge_export(
                proj, lambda _: None, lambda: False,
                version="vi", volume_id=None, export_txt=False,
                merge=_make_racy_merge("all"),
            )

        # Verify receipts NEVER adopted the user backup's sha256 or stat; they reference generated bytes and mark stale!
        for scope_key, out_path in (("1", v1_out), ("all", all_out)):
            gen_bytes, gen_size, gen_mtime_ns = recorded_generated[scope_key]
            backup_bytes = expected_backups[scope_key]
            receipt = json.loads(proj.setting(f"audio_export:vi:{scope_key}"))
            assert receipt["sha256"] == hashlib.sha256(gen_bytes).hexdigest()
            assert receipt["sha256"] != hashlib.sha256(backup_bytes).hexdigest()
            assert receipt["file"] == [gen_size, gen_mtime_ns]
            assert receipt.get("stale") is True
            assert out_path.read_bytes() == backup_bytes
            assert proj.scope_audio_export_path("vi", scope_key, current=True) is None

        # Compacting default (keep_chapter_files=False) MUST refuse completion AND retain source chapter MP3s
        # across ALL external replacement modes (including in-place equal-size, mtime-preserving restore!).
        with pytest.raises(RuntimeError, match="thay đổi bên ngoài"):
            Runner(proj).merge_audio(
                [proj.chapters()[0]], "vi", 1, lambda _: None,
                merge=_make_racy_merge("1-compact"),
                keep_chapter_files=False,
            )
        assert ch1_mp3.is_file()
        assert ch1_mp3.stat().st_size == enc1.file_size
        compact_receipt = json.loads(proj.setting("audio_export:vi:1"))
        assert compact_receipt["stale"] is True
        assert compact_receipt["sha256"] == hashlib.sha256(recorded_generated["1-compact"][0]).hexdigest()
        assert compact_receipt["sha256"] != hashlib.sha256(expected_backups["1-compact"]).hexdigest()
        assert proj.scope_audio_export_path("vi", "1", current=True) is None
        expected_v1_backup = expected_backups["1-compact"]

        # Both reset_volume(1) and volume_delete.delete(1) MUST preserve BOTH user backups intact!
        if action == "reset":
            volume_state.reset_volume(proj, 1)
        else:
            volume_delete.delete(proj, 1)

        assert v1_out.read_bytes() == expected_v1_backup
        assert all_out.read_bytes() == expected_backups["all"]
        assert proj.setting("audio_export:vi:1") == ""
        assert proj.setting("audio_export:vi:all") == ""
        # Volume 2 untouched export stays valid and intact.
        assert v2_out.is_file()
        assert proj.scope_audio_export_path("vi", "2", current=True) == v2_out


def test_chapter_cache_proofs_truncated_clip_recovery_and_staged_index_stat(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirm chapter cache proofs: truncated/silent clip recovery and staged chapter_audio_index stat."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not installed on PATH")

    # Truncated WAV (header claims 2400 frames, body truncated to 100 bytes) must be rejected.
    truncated = _write_sine_wav(tmp_path / "truncated.wav", seconds=0.1)
    truncated.write_bytes(truncated.read_bytes()[:100])
    assert _usable_cached_clip(truncated) is False

    # Build a 1-chapter project and verify Runner.audio_chapter uses staged temp_mp3 stat for chapter_audio_index,
    # never adopting an external replacement that happens after encode_chapter's os.replace.
    model_dir = tmp_path / "kokoro"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("k", encoding="utf-8")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    ident = model_identity(tts_cfg)

    class _SineSession:
        def __init__(self, cfg: TtsConfig) -> None:
            self.config = cfg

        def __enter__(self) -> _SineSession:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def voices(self, lang: str) -> list[Voice]:
            return [Voice("v1", "V1", lang)]

        def synthesize(self, _text: str, _voice: str, _lang: str, output: Path) -> None:
            _write_sine_wav(output, freq_hz=520.0, seconds=0.2)

    orig_encode = audio.encode_chapter
    external_replaced = False

    def _encode_then_external_swap(clips: Any, out: Path, **kwargs: Any) -> audio.EncodedAudio:
        nonlocal external_replaced
        kwargs.setdefault("ffmpeg", ffmpeg_bin)
        encoded = orig_encode(clips, out, **kwargs)
        # Simulate external process replacing 0001.mp3 right after os.replace and before save_chapter_audio_index.
        out.write_bytes(b"EXTERNAL-CHAPTER-REPLACEMENT")
        external_replaced = True
        return encoded

    monkeypatch.setattr(backend, "TtsSession", _SineSession)
    monkeypatch.setattr(backend, "encode_chapter", _encode_then_external_swap)

    with Project(tmp_path / "chap-proof", create=True) as proj:
        src = tmp_path / "c.txt"
        src.write_text("Chapter line.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "Chapter line.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len("Chapter line."), [AnalysisSpan(0, len("Chapter line."), "narrator", "SYS_NARRATOR")], [], {})
            sp = proj.spans(1)[0]
            proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (sp.id,))
            proj.save_generated(1, "vi", {sp.id: "Dòng chương một."})
        proj.set_voice("vi", "narrator", ident, "v1", True)

        # Pre-seed a truncated clip at the exact clip_key path; Runner must discard & regenerate it.
        clips_dir = proj.output_root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        k1 = audio.clip_key("Dòng chương một.", ident, "v1", "vi")
        bad_clip = _write_sine_wav(clips_dir / f"{k1}.wav", seconds=0.2)
        bad_clip.write_bytes(bad_clip.read_bytes()[:90])

        with _SineSession(tts_cfg) as sess:
            with pytest.raises(RuntimeError, match="thay đổi bên ngoài"):
                Runner(proj).audio_chapter(
                    proj.chapters()[0], "vi", cast(Any, sess), ident, "vi", {"v1"}, lambda: False
                )
        assert external_replaced is True

        # chapter_audio_index and receipt recorded the STAGED generated MP3's size/sha256 (NOT the external swap!).
        idx = proj.get_chapter_audio_index(1, "vi")
        assert idx is not None
        assert idx["file_size"] != len(b"EXTERNAL-CHAPTER-REPLACEMENT")
        raw_ch_receipt = json.loads(proj.setting("chapter_audio_receipt:vi:1"))
        assert raw_ch_receipt["stale"] is True
        assert raw_ch_receipt["sha256"] != hashlib.sha256(b"EXTERNAL-CHAPTER-REPLACEMENT").hexdigest()
        # Consequently, chapter_audio_file_matches detects the external replacement instead of blessing it!
        assert proj.chapter_audio_file_matches(1, "vi") is False
        assert proj.audio_current_path(1, "vi") is None
        # And reset_volume preserves the externally replaced chapter file instead of silently deleting it!
        ch1_path = proj.audio_path(1, "vi")
        volume_state.reset_volume(proj, 1)
        assert ch1_path.read_bytes() == b"EXTERNAL-CHAPTER-REPLACEMENT"
        assert proj.setting("chapter_audio_receipt:vi:1") == ""


def test_audio_integrity_handle_helper_cursor_cache_and_fail_closed_receipts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify matches_audio_digest and Project.merged_export_digest agreed interface invariants."""
    audio_integrity.clear_digest_cache()
    sample = tmp_path / "sample.mp3"
    payload_a = b"ID3-AUDIO-A-" + (b"12345678" * 32)
    payload_b = b"ID3-AUDIO-B-" + (b"87654321" * 32)
    assert len(payload_a) == len(payload_b)
    sample.write_bytes(payload_a)
    sha_a = hashlib.sha256(payload_a).hexdigest()
    sha_b = hashlib.sha256(payload_b).hexdigest()

    hash_calls = 0
    real_file_digest = hashlib.file_digest

    def _counting_digest(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal hash_calls
        hash_calls += 1
        return real_file_digest(fileobj, digest, *args, **kwargs)

    monkeypatch.setattr(audio_integrity.hashlib, "file_digest", _counting_digest)

    # 1) Cursor restored on miss, hit, mismatch, and malformed digest; repeated checks hit cache (1 hash total).
    with sample.open("rb") as fh:
        fh.seek(73)
        assert audio_integrity.matches_audio_digest(fh, sha_a) is True
        assert fh.tell() == 73
        assert hash_calls == 1

        # Repeated checks (simulating polls / seeks / range reads) MUST NOT re-hash.
        fh.seek(140)
        for _ in range(5):
            assert audio_integrity.matches_audio_digest(fh, sha_a) is True
            assert fh.tell() == 140
        assert audio_integrity.matches_audio_digest(fh, sha_b) is False
        assert fh.tell() == 140
        assert hash_calls == 1

        # Malformed digests fail closed immediately without moving cursor or hashing.
        for bad in ("", "invalid", sha_a.upper(), sha_a[:-1], "z" * 64):
            assert audio_integrity.matches_audio_digest(fh, bad) is False
            assert fh.tell() == 140
        assert hash_calls == 1

    # Non-OS file-like objects fail closed.
    assert audio_integrity.matches_audio_digest(io.BytesIO(payload_a), sha_a) is False

    # 2) Equal-size, preserved-mtime in-place overwrite invalidates cache immediately via OS change identity.
    st_before = sample.stat()
    sample.write_bytes(payload_b)
    os.utime(sample, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
    st_after = sample.stat()
    assert st_after.st_size == st_before.st_size
    assert st_after.st_mtime_ns == st_before.st_mtime_ns

    with sample.open("rb") as fh:
        assert audio_integrity.matches_audio_digest(fh, sha_a) is False
        assert hash_calls == 2
        assert audio_integrity.matches_audio_digest(fh, sha_b) is True
        assert hash_calls == 2

    # 3) Unstable file (changes while hashing) fails closed and is NOT cached.
    def _unstable_digest(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_file_digest(fileobj, digest, *args, **kwargs)
        st_mid = sample.stat()
        sample.write_bytes(payload_a)
        os.utime(sample, ns=(st_mid.st_atime_ns, st_mid.st_mtime_ns))
        return result

    audio_integrity.clear_digest_cache()
    monkeypatch.setattr(audio_integrity.hashlib, "file_digest", _unstable_digest)
    with sample.open("rb") as fh:
        assert audio_integrity.matches_audio_digest(fh, sha_b) is False

    # 4) Project.merged_export_digest: None ONLY for legacy receipt without sha256; invalid fails closed.
    monkeypatch.setattr(audio_integrity.hashlib, "file_digest", real_file_digest)
    with Project(tmp_path / "digest-contract", create=True) as proj:
        src = tmp_path / "d.txt"
        src.write_text("Hello.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "Hello.")])

        # Missing receipt / invalid scope / invalid version fail closed (never None).
        for bad_ver, bad_scope in (("vi", "1"), ("vi", "all"), ("vi", "0"), ("vi", "-1"), ("vi", "bad"), ("../bad", "1")):
            got = proj.merged_export_digest(bad_ver, bad_scope)
            assert got is not None
            with sample.open("rb") as fh:
                assert audio_integrity.matches_audio_digest(fh, got) is False

        # Legacy receipt omitting 'sha256' returns None.
        proj.set_setting("audio_export:vi:1", json.dumps({"chapters": [[1, "fp-1"]], "file": [10, 20]}))
        assert proj.merged_export_digest("vi", "1") is None

        # Valid 64-hex sha256 returns the exact digest.
        proj.set_setting(
            "audio_export:vi:1",
            json.dumps({"chapters": [[1, "fp-1"]], "file": [10, 20], "sha256": sha_a}),
        )
        assert proj.merged_export_digest("vi", "1") == sha_a

        # Malformed supplied sha256 values fail closed (never turn into None!).
        for bad_sha in (None, "", "not-hex", sha_a.upper(), sha_a[:-2], 12345, ["x"]):
            proj.set_setting(
                "audio_export:vi:1",
                json.dumps({"chapters": [[1, "fp-1"]], "file": [10, 20], "sha256": bad_sha}),
            )
            got = proj.merged_export_digest("vi", "1")
            assert got is not None
            with sample.open("rb") as fh:
                assert audio_integrity.matches_audio_digest(fh, got) is False

        # Corrupt JSON receipt fails closed.
        proj.set_setting("audio_export:vi:1", "{broken-json")
        got = proj.merged_export_digest("vi", "1")
        assert got is not None
        with sample.open("rb") as fh:
            assert audio_integrity.matches_audio_digest(fh, got) is False


@pytest.mark.parametrize("overwrite_kind", ["inplace", "atomic"])
def test_real_equal_size_preserved_mtime_overwrite_after_receipt_invalidates_and_remerges(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    overwrite_kind: Literal["inplace", "atomic"],
) -> None:
    """P1 regression: restoring another valid MP3 with equal size+mtime after receipt commit must not pass as current."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not installed on PATH")

    audio_integrity.clear_digest_cache()
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    src1 = tmp_path / "vol1.txt"
    src2 = tmp_path / "vol2.txt"
    src1.write_text("Volume one line.", encoding="utf-8")
    src2.write_text("Volume two line.", encoding="utf-8")

    slug = "overwrite-book"
    with Project(lib_dir / slug, create=True) as proj:
        proj.append_volume(src1, [DraftChapter("Ch 1", "Volume one line.")])
        proj.append_volume(src2, [DraftChapter("Ch 2", "Volume two line.")])
        for cid, text, vi_text in (
            (1, "Volume one line.", "Dòng tập một."),
            (2, "Volume two line.", "Dòng tập hai."),
        ):
            with proj.script_transaction():
                proj.apply_analysis(cid, 0, len(text), [AnalysisSpan(0, len(text), "narrator", "SYS_NARRATOR")], [], {})
                sp = proj.spans(cid)[0]
                proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (sp.id,))
                proj.save_generated(cid, "vi", {sp.id: vi_text})
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (cid, "analyze", "", "done"))
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (cid, "translate", "vi", "done"))
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (cid, "audio", "vi", "done"))

        # Encode two distinct valid real FFmpeg MP3s of IDENTICAL duration (and identical CBR 128k MP3 byte size).
        wav1 = _write_sine_wav(tmp_path / "v1.wav", freq_hz=440.0, seconds=0.4)
        wav2 = _write_sine_wav(tmp_path / "v2.wav", freq_hz=720.0, seconds=0.4)
        ch1_mp3 = proj.audio_path(1, "vi")
        ch2_mp3 = proj.audio_path(2, "vi")
        enc1 = audio.encode_chapter([wav1], ch1_mp3, ffmpeg=ffmpeg_bin)
        enc2 = audio.encode_chapter([wav2], ch2_mp3, ffmpeg=ffmpeg_bin)
        assert enc1.file_size is not None and enc1.file_mtime_ns is not None
        assert enc2.file_size is not None and enc2.file_mtime_ns is not None
        proj.save_chapter_audio_index(
            1, "vi", audio_fingerprint="fp-ch1",
            file_size=enc1.file_size, file_mtime_ns=enc1.file_mtime_ns,
            sample_rate=enc1.sample_rate, frame_count=enc1.frame_count,
            peaks=enc1.peaks, cues=[],
        )
        proj.save_chapter_audio_index(
            2, "vi", audio_fingerprint="fp-ch2",
            file_size=enc2.file_size, file_mtime_ns=enc2.file_mtime_ns,
            sample_rate=enc2.sample_rate, frame_count=enc2.frame_count,
            peaks=enc2.peaks, cues=[],
        )

        # Produce genuine merged exports for volume 1 and volume 2 via real FFmpeg merge_chapters.
        v1_out = workflow.merge_export(
            proj, lambda _: None, lambda: False,
            version="vi", volume_id=1, export_txt=False,
            merge=lambda paths, out: audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin),
        )
        v2_out = workflow.merge_export(
            proj, lambda _: None, lambda: False,
            version="vi", volume_id=2, export_txt=False,
            merge=lambda paths, out: audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin),
        )
        gen_v1_bytes = v1_out.read_bytes()
        other_mp3_bytes = v2_out.read_bytes()
        assert len(gen_v1_bytes) == len(other_mp3_bytes)
        assert gen_v1_bytes != other_mp3_bytes
        gen_v1_sha = hashlib.sha256(gen_v1_bytes).hexdigest()
        other_sha = hashlib.sha256(other_mp3_bytes).hexdigest()
        assert proj.merged_export_digest("vi", "1") == gen_v1_sha

    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(tmp_path / "machine.json"),
        which_fn=lambda cmd: ffmpeg_bin if cmd == "ffmpeg" else None,
        installed_tts_fn=lambda _engine: {},
        set_secret_fn=_noop_set_secret,
    )
    try:
        # Before overwrite: detail shows merge_export=done and merged_audio.available=True; repeated polls use digest cache.
        hash_count = 0
        real_fd = hashlib.file_digest

        def _spy_digest(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hash_count
            hash_count += 1
            return real_fd(fileobj, digest, *args, **kwargs)

        monkeypatch.setattr(audio_integrity.hashlib, "file_digest", _spy_digest)
        detail_before = svc.get_project_detail(slug, volume_id=1)
        phases_before = {p["id"]: p["state"] for p in detail_before["phases"]}
        assert phases_before["merge_export"] == "done"
        assert detail_before["merged_audio"]["available"] is True
        first_poll_hashes = hash_count
        assert first_poll_hashes >= 1

        # Second and third polls MUST NOT re-hash the unchanged merged MP3.
        for _ in range(3):
            d_again = svc.get_project_detail(slug, volume_id=1)
            assert d_again["merged_audio"]["available"] is True
        assert hash_count == first_poll_hashes

        # Now restore another valid MP3 (volume 2's MP3) onto tap-0001.mp3 with IDENTICAL size AND IDENTICAL mtime_ns!
        orig_st = v1_out.stat()
        if overwrite_kind == "inplace":
            v1_out.write_bytes(other_mp3_bytes)
            os.utime(v1_out, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        else:
            tmp_backup = v1_out.parent / ".restored-backup.mp3"
            tmp_backup.write_bytes(other_mp3_bytes)
            os.utime(tmp_backup, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(tmp_backup, v1_out)
        new_st = v1_out.stat()
        assert new_st.st_size == orig_st.st_size
        assert new_st.st_mtime_ns == orig_st.st_mtime_ns
        assert hashlib.sha256(v1_out.read_bytes()).hexdigest() == other_sha

        # Store, planner, detail, and merge_export MUST ALL reject the overwritten backup as NOT current!
        with Project(lib_dir / slug) as proj_check:
            assert proj_check.scope_audio_export_path("vi", "1", current=True) is None
            assert proj_check.audio_export_path(1, "vi", current=True, scope="1") is None
            assert proj_check.valid_export_chapters("vi", ["1"]) == set()
            # Volume 2 remains unaffected and current.
            assert proj_check.scope_audio_export_path("vi", "2", current=True) == v2_out

        detail_after = svc.get_project_detail(slug, volume_id=1)
        phases_after = {p["id"]: p["state"] for p in detail_after["phases"]}
        assert phases_after["merge_export"] == "pending"
        assert detail_after["merged_audio"]["available"] is False

        # Normal merge_export MUST NOT accept the backup — it must re-merge from chapter 1 and restore genuine bytes!
        merge_calls = 0

        def _real_merge_counted(paths: list[Path], out: Path) -> audio.MergedAudio:
            nonlocal merge_calls
            merge_calls += 1
            return audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin)

        with Project(lib_dir / slug) as proj_remerge:
            remerged = workflow.merge_export(
                proj_remerge, lambda _: None, lambda: False,
                version="vi", volume_id=1, export_txt=False,
                merge=_real_merge_counted,
            )
            assert merge_calls == 1
            assert remerged == v1_out
            assert hashlib.sha256(remerged.read_bytes()).hexdigest() == gen_v1_sha
            assert proj_remerge.scope_audio_export_path("vi", "1", current=True) == v1_out

        detail_rebuilt = svc.get_project_detail(slug, volume_id=1)
        phases_rebuilt = {p["id"]: p["state"] for p in detail_rebuilt["phases"]}
        assert phases_rebuilt["merge_export"] == "done"
        assert detail_rebuilt["merged_audio"]["available"] is True

        # Legacy receipt (no 'sha256' key) still works as current when unmodified!
        with Project(lib_dir / slug) as proj_legacy:
            legacy_receipt = json.loads(proj_legacy.setting("audio_export:vi:2"))
            legacy_receipt.pop("sha256", None)
            proj_legacy.set_setting("audio_export:vi:2", json.dumps(legacy_receipt))
            assert proj_legacy.merged_export_digest("vi", "2") is None
            assert proj_legacy.scope_audio_export_path("vi", "2", current=True) == v2_out
    finally:
        svc.close()


@pytest.mark.parametrize("overwrite_kind", ["inplace", "atomic"])
@pytest.mark.parametrize("cleanup_action", ["reset", "delete"])
def test_chapter_audio_digest_equal_size_mtime_overwrite_blocks_reuse_merge_and_silent_delete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    overwrite_kind: Literal["inplace", "atomic"],
    cleanup_action: Literal["reset", "delete"],
) -> None:
    """Per-chapter staged digest catches equal-size/mtime 939-Hz overwrite across status, reuse, merge, regen, reset/delete."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        pytest.skip("ffmpeg not installed on PATH")

    audio_integrity.clear_digest_cache()
    model_dir = tmp_path / "kokoro"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("k", encoding="utf-8")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    ident = model_identity(tts_cfg)

    synth_calls: list[str] = []

    class _ChapterSession:
        def __init__(self, cfg: TtsConfig) -> None:
            self.config = cfg

        def __enter__(self) -> _ChapterSession:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

        def voices(self, lang: str) -> list[Voice]:
            return [Voice("v1", "V1", lang)]

        def synthesize(self, text: str, _voice: str, _lang: str, output: Path) -> None:
            synth_calls.append(text.strip())
            _write_sine_wav(output, freq_hz=440.0, seconds=0.35)

    orig_encode = audio.encode_chapter

    def _real_encode(clips: Any, out: Path, **kwargs: Any) -> audio.EncodedAudio:
        kwargs.setdefault("ffmpeg", ffmpeg_bin)
        return orig_encode(clips, out, **kwargs)

    monkeypatch.setattr(backend, "TtsSession", _ChapterSession)
    monkeypatch.setattr(backend, "encode_chapter", _real_encode)

    # Pre-render a distinct valid 939-Hz MP3 of IDENTICAL byte length.
    wav_939 = _write_sine_wav(tmp_path / "user939.wav", freq_hz=939.0, seconds=0.35)
    mp3_939 = tmp_path / "user939.mp3"
    enc_939 = orig_encode([wav_939], mp3_939, ffmpeg=ffmpeg_bin)
    bytes_939 = mp3_939.read_bytes()
    assert enc_939.file_sha256 == hashlib.sha256(bytes_939).hexdigest()

    src1 = tmp_path / "v1.txt"
    src2 = tmp_path / "v2.txt"
    src1.write_text("Chapter one.", encoding="utf-8")
    src2.write_text("Chapter two.", encoding="utf-8")

    with Project(tmp_path / "ch-digest-book", create=True) as proj:
        proj.append_volume(src1, [DraftChapter("Ch 1", "Chapter one.")])
        proj.append_volume(src2, [DraftChapter("Ch 2", "Chapter two.")])
        for cid, orig_txt, vi_txt in ((1, "Chapter one.", "Chương một."), (2, "Chapter two.", "Chương hai.")):
            with proj.script_transaction():
                proj.apply_analysis(cid, 0, len(orig_txt), [AnalysisSpan(0, len(orig_txt), "narrator", "SYS_NARRATOR")], [], {})
                sp = proj.spans(cid)[0]
                proj.db.execute("UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?", (sp.id,))
                proj.save_generated(cid, "vi", {sp.id: vi_txt})
        proj.set_voice("vi", "narrator", ident, "v1", True)

        runner = Runner(proj)
        with _ChapterSession(tts_cfg) as sess:
            assert runner.audio_chapter(proj.chapters()[0], "vi", cast(Any, sess), ident, "vi", {"v1"}, lambda: False) is True
            assert runner.audio_chapter(proj.chapters()[1], "vi", cast(Any, sess), ident, "vi", {"v1"}, lambda: False) is True
            with proj.script_transaction():
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'audio','vi','done')")
                proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'audio','vi','done')")

        ch1_path = proj.audio_path(1, "vi")
        ch2_path = proj.audio_path(2, "vi")
        gen_ch1_bytes = ch1_path.read_bytes()
        assert len(gen_ch1_bytes) == len(bytes_939)
        assert gen_ch1_bytes != bytes_939
        gen_ch1_sha = hashlib.sha256(gen_ch1_bytes).hexdigest()
        assert proj.chapter_audio_digest(1, "vi") == gen_ch1_sha

        # Verify audio_content_digest preserves cursor and caches by OS change identity.
        hash_calls = 0
        real_fd = hashlib.file_digest

        def _counting_fd(fileobj: Any, digest: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal hash_calls
            hash_calls += 1
            return real_fd(fileobj, digest, *args, **kwargs)

        audio_integrity.clear_digest_cache()
        monkeypatch.setattr(audio_integrity.hashlib, "file_digest", _counting_fd)
        with ch1_path.open("rb") as fh:
            fh.seek(123)
            assert audio_integrity.audio_content_digest(fh) == gen_ch1_sha
            assert fh.tell() == 123
            assert hash_calls == 1
            fh.seek(256)
            assert audio_integrity.audio_content_digest(fh) == gen_ch1_sha
            assert fh.tell() == 256
            assert hash_calls == 1
        monkeypatch.setattr(audio_integrity.hashlib, "file_digest", real_fd)

        # Produce genuine volume 1 merged export before chapter overwrite.
        v1_merged = workflow.merge_export(
            proj, lambda _: None, lambda: False,
            version="vi", volume_id=1, export_txt=False,
            merge=lambda paths, out: audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin),
        )
        assert proj.scope_audio_export_path("vi", "1", current=True) == v1_merged

        # Overwrite 0001.mp3 with 939-Hz user audio preserving exact byte length AND mtime_ns!
        orig_st = ch1_path.stat()
        if overwrite_kind == "inplace":
            ch1_path.write_bytes(bytes_939)
            os.utime(ch1_path, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        else:
            staged = ch1_path.parent / ".swap-939.mp3"
            staged.write_bytes(bytes_939)
            os.utime(staged, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
            os.replace(staged, ch1_path)
        after_st = ch1_path.stat()
        assert after_st.st_size == orig_st.st_size
        assert after_st.st_mtime_ns == orig_st.st_mtime_ns

        # 1) Current status, chapter_audio_file_matches, audio_current, and scope export MUST reject substituted 0001.mp3!
        assert proj.chapter_audio_file_matches(1, "vi") is False
        assert proj.audio_current(1, "vi") is False
        assert proj.audio_current_path(1, "vi") is None
        assert proj.status(1, "audio", "vi") == "pending"
        assert proj.scope_audio_export_path("vi", "1", current=True) is None

        # 2) merge_export MUST refuse to merge the substituted chapter MP3!
        with pytest.raises(ValueError, match="chưa có tệp MP3 riêng"):
            workflow.merge_export(
                proj, lambda _: None, lambda: False,
                version="vi", volume_id=1, export_txt=False,
                merge=lambda paths, out: audio.merge_chapters(paths, out, ffmpeg=ffmpeg_bin),
            )

        # 3) Normal regen (Runner.audio_chapter) MUST NOT reuse substituted 0001.mp3 as cached; it regenerates genuine 440-Hz!
        synth_calls.clear()
        with _ChapterSession(tts_cfg) as sess:
            assert runner.audio_chapter(proj.chapters()[0], "vi", cast(Any, sess), ident, "vi", {"v1"}, lambda: False) is True
        assert synth_calls == ["Chương một."]
        assert hashlib.sha256(ch1_path.read_bytes()).hexdigest() == gen_ch1_sha
        assert proj.chapter_audio_file_matches(1, "vi") is True

        # 4) Substitute 0001.mp3 again and run reset/delete: substituted 0001.mp3 MUST survive, unmodified 0002.mp3 untouched!
        orig_st2 = ch1_path.stat()
        ch1_path.write_bytes(bytes_939)
        os.utime(ch1_path, ns=(orig_st2.st_atime_ns, orig_st2.st_mtime_ns))

        # Malformed chapter receipt fails closed on chapter_audio_digest too (never turns into None).
        saved_receipt = proj.setting("chapter_audio_receipt:vi:1")
        proj.set_setting("chapter_audio_receipt:vi:1", json.dumps({"fingerprint": "x", "file": [1, 1], "sha256": "BAD"}))
        bad_dig = proj.chapter_audio_digest(1, "vi")
        assert bad_dig is not None
        with ch1_path.open("rb") as fh:
            assert audio_integrity.matches_audio_digest(fh, bad_dig) is False
        proj.set_setting("chapter_audio_receipt:vi:1", saved_receipt)

        if cleanup_action == "reset":
            volume_state.reset_volume(proj, 1)
        else:
            volume_delete.delete(proj, 1)
        assert ch1_path.read_bytes() == bytes_939
        assert proj.setting("chapter_audio_receipt:vi:1") == ""
        # Volume 2 unmodified generated chapter remains valid; resetting volume 2 deletes its unmodified 0002.mp3.
        assert ch2_path.is_file()
        volume_state.reset_volume(proj, 2)
        assert not ch2_path.exists()
        assert proj.setting("chapter_audio_receipt:vi:2") == ""


@pytest.mark.parametrize("legacy_version", [7, 11, 12])
def test_legacy_schema_v7_v11_v12_readonly_reads_without_writes_and_reopens_to_continue(
    tmp_path: Path,
    legacy_version: int,
) -> None:
    """Schema v7, v11, and pre-digest v12 projects read cleanly without DB writes and reopen/continue cleanly."""
    root = tmp_path / f"legacy-v{legacy_version}"
    with Project(root, create=True) as proj:
        src = tmp_path / f"src-v{legacy_version}.txt"
        src.write_text("Legacy chapter text.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Ch 1", "Legacy chapter text.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len("Legacy chapter text."), [AnalysisSpan(0, len("Legacy chapter text."), "narrator", "SYS_NARRATOR")], [], {})
            sp = proj.spans(1)[0]
            proj.save_generated(1, "vi", {sp.id: "Nội dung cũ."})
            proj.db.execute("INSERT OR REPLACE INTO audio VALUES (1,'vi','legacy-fp-1',1)")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'audio','vi','done')")
        ch1 = proj.audio_path(1, "vi")
        ch1.parent.mkdir(parents=True, exist_ok=True)
        ch1.write_bytes(b"LEGACY-MP3-BYTES-V" + str(legacy_version).encode("ascii"))
        ch1_sha = hashlib.sha256(ch1.read_bytes()).hexdigest()

    # Downgrade SQLite schema in-place to simulate an authentic v7 or v11 (or pre-digest v12) library DB.
    db_path = root / "project.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        if legacy_version < 12:
            conn.execute("DROP TABLE IF EXISTS chapter_audio_cues")
            conn.execute("DROP TABLE IF EXISTS chapter_audio_index")
            conn.execute("DROP TABLE IF EXISTS studio_job")
        if legacy_version < 11:
            conn.execute("DROP TABLE IF EXISTS volume_prescans")
            conn.execute("DROP TABLE IF EXISTS chapter_povs")
        if legacy_version == 7:
            conn.execute("DROP TABLE IF EXISTS voices")
            conn.execute(
                "CREATE TABLE voices (version TEXT NOT NULL, role TEXT NOT NULL, model TEXT NOT NULL, "
                "voice TEXT NOT NULL, locked INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(version, role))"
            )
            conn.execute("INSERT INTO voices VALUES ('vi','narrator','kokoro:v1','af_heart',1)")
        conn.execute(f"PRAGMA user_version = {legacy_version}")
        conn.commit()
    finally:
        conn.close()

    # 1) Read-only open (standalone ?mode=ro AND WebService.get_project_detail) MUST perform zero DB writes.
    lib_dir = tmp_path / f"lib-v{legacy_version}"
    lib_dir.mkdir()
    slug = f"legacy-v{legacy_version}"
    proj_dir = lib_dir / slug
    shutil.move(str(root), str(proj_dir))
    db_path = proj_dir / "project.db"
    ch1 = proj_dir / "audio" / "vi" / "0001.mp3"
    before_db_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    before_db_mtime = db_path.stat().st_mtime_ns

    with web_service_mod._open_standalone_readonly(proj_dir) as ro:  # pyright: ignore[reportPrivateUsage]
        assert ro.db.execute("PRAGMA user_version").fetchone()[0] == legacy_version
        assert ro.chapter_audio_digest(1, "vi") is None
        assert ro.audio_current(1, "vi") is True
        assert ro.audio_current_path(1, "vi") == ch1
        with ch1.open("rb") as fh:
            assert audio_integrity.audio_content_digest(fh) == ch1_sha

    svc = WebService(
        lib_dir,
        machine=JsonMachineSettings(tmp_path / f"machine-v{legacy_version}.json"),
        which_fn=_no_ffmpeg,
        installed_tts_fn=lambda _engine: {},
        set_secret_fn=_noop_set_secret,
    )
    try:
        detail = svc.get_project_detail(slug)
        assert detail["chapters"][0]["audio_url"]
    finally:
        svc.close()

    assert hashlib.sha256(db_path.read_bytes()).hexdigest() == before_db_sha
    assert db_path.stat().st_mtime_ns == before_db_mtime

    # 2) Read-write reopen migrates cleanly to v12 and preserves legacy chapter playability.
    with Project(proj_dir) as rw:
        assert rw.db.execute("PRAGMA user_version").fetchone()[0] == 12
        assert rw.chapter_audio_digest(1, "vi") is None
        assert rw.audio_current(1, "vi") is True
        assert rw.audio_current_path(1, "vi") == ch1
