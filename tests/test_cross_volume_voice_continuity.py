"""Backend regressions for automatic cross-volume voice continuity across all entry points."""

from __future__ import annotations

from collections.abc import Callable
from http.client import HTTPConnection
import json
import math
from pathlib import Path
import struct
import sys
import threading
import time
from typing import Any
import wave

import pytest

from story_audiobook.chat.chat_client import ChatConfig, ChatError
from story_audiobook.json_types import is_dict, is_list
from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.backend import Runner
from story_audiobook.pipeline.voice_selection import has_uncertain_voice, propose_voices
from story_audiobook.pipeline.workflow import PHASE_IDS, TARGET, assign_book_voices, voice_roles
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import add_alias, register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.audio import (
    AudioCue,
    EncodedAudio,
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
)
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.studio import WebStudioController


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _kokoro_machine(
    tmp_path: Path,
    *,
    model_name: str = "kokoro-model",
    include_ai: bool = True,
) -> tuple[_FakeMachine, TtsConfig]:
    model_dir = tmp_path / model_name
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text(f"{model_name} 1\n", encoding="utf-8")
    values: dict[str, object] = {
        "tts/engine": "kokoro",
        "tts/python": sys.executable,
        "tts/model": str(model_dir),
        "tts/device": "cpu",
        "tts/profiles/kokoro/python": sys.executable,
        "tts/profiles/kokoro/model": str(model_dir),
        "tts/profiles/kokoro/device": "cpu",
    }
    if include_ai:
        values.update(
            {
                "quick/base_url": "http://127.0.0.1:18080/v1",
                "quick/model": "continuity-model",
                "quick/mode": "prompt",
            }
        )
    return _FakeMachine(values), TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")


def _write_tone_wav(path: Path, freq_hz: float = 330.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    total = int(TARGET_SAMPLE_RATE * 0.05)
    samples = bytearray()
    for i in range(total):
        val = int(12000 * math.sin(2.0 * math.pi * freq_hz * i / TARGET_SAMPLE_RATE))
        samples.extend(struct.pack("<h", val))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(TARGET_CHANNELS)
        wav.setsampwidth(TARGET_SAMPLE_WIDTH)
        wav.setframerate(TARGET_SAMPLE_RATE)
        wav.writeframes(bytes(samples))


def _install_fake_media(
    monkeypatch: pytest.MonkeyPatch,
    voices: list[Voice],
    state: dict[str, Any],
) -> None:
    class _FakeTtsSession:
        def __init__(self, config: Any) -> None:
            self.config = config

        def __enter__(self) -> _FakeTtsSession:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def voices(self, language: str) -> list[Voice]:
            del language
            return list(state.get("catalog", voices))

        def synthesize(self, text: str, voice: str, language: str, output: Path) -> None:
            state["tts_calls"].append((text, voice, language))
            _write_tone_wav(output)

        def synthesize_batch(self, items: list[tuple[str, str, str, Path]]) -> None:
            for text, voice, language, out in items:
                self.synthesize(text, voice, language, out)

    def _fake_encode_chapter(
        clips: list[Path],
        output: Path,
        *,
        pauses_ms: list[int] | None = None,
        clip_span_ids: list[int] | None = None,
        before_replace: Callable[[], None] | None = None,
        **kwargs: Any,
    ) -> EncodedAudio:
        del pauses_ms, kwargs
        if before_replace is not None:
            before_replace()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(f"MP3:{output.name}:clips={len(clips)}".encode("utf-8"))
        cues = tuple(
            AudioCue(ordinal=idx, span_id=sid, start_frame=idx * 500, end_frame=(idx + 1) * 500)
            for idx, sid in enumerate(clip_span_ids or [1])
        )
        return EncodedAudio(
            sample_rate=TARGET_SAMPLE_RATE,
            frame_count=max(500, len(cues) * 500),
            peaks=bytes([32] * 8),
            cues=cues,
        )

    def _fake_merge_chapters(paths: list[Path], output: Path, **kwargs: Any) -> None:
        del kwargs
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"MERGED:" + b"|".join(p.read_bytes() for p in paths))

    monkeypatch.setattr(workflow, "TtsSession", _FakeTtsSession)
    monkeypatch.setattr(backend, "TtsSession", _FakeTtsSession)
    monkeypatch.setattr(backend, "encode_chapter", _fake_encode_chapter)
    monkeypatch.setattr(workflow, "merge_chapters", _fake_merge_chapters)
    monkeypatch.setattr(backend, "merge_chapters", _fake_merge_chapters)


class _ContinuityChat:
    def __init__(self, config: ChatConfig, state: dict[str, Any]) -> None:
        self.config = config
        self.state = state

    def complete(
        self,
        instruction: str,
        payload: dict[str, Any],
        schema: dict[str, Any],
        *,
        kind: str,
    ) -> dict[str, Any]:
        del instruction, schema
        self.state["calls"].append((kind, payload))
        if self.state.get("fail_kind") == kind:
            if self.state.get("fail_uncertain"):
                raise ChatError("Simulated uncertain timeout", uncertain=True)
            raise ChatError("Simulated clean server 500", uncertain=False)

        if kind == "voice":
            voice_ids = list(payload["voices"].keys())
            offset = int(self.state.get("voice_offset", 0))
            return {
                "assignments": [
                    {"role": role, "voice": voice_ids[(idx + offset) % len(voice_ids)]}
                    for idx, role in enumerate(payload["roles"])
                ]
            }

        if kind == "prescan":
            text_all = "\n".join(ch["text"] for ch in payload["chapters"])
            existing = {row["canonical_name"]: row["id"] for row in payload.get("registry", [])}
            chars: list[dict[str, Any]] = []
            if "Alice" in text_all or "Ali" in text_all:
                quote = "Alice" if "Alice" in text_all else "Ali"
                ch_id = next(ch["id"] for ch in payload["chapters"] if quote in ch["text"])
                chars.append(
                    {
                        "id": existing.get("Alice", "char_alice"),
                        "canonical_name": "Alice",
                        "aliases": ["Ali"] if "Ali" in text_all else [],
                        "gender": "female",
                        "traits": "Calm",
                        "evidence": [{"chapter": ch_id, "quote": quote}],
                    }
                )
            if "Bob" in text_all:
                ch_id = next(ch["id"] for ch in payload["chapters"] if "Bob" in ch["text"])
                chars.append(
                    {
                        "id": existing.get("Bob", "char_bob"),
                        "canonical_name": "Bob",
                        "aliases": [],
                        "gender": "male",
                        "traits": "Steady",
                        "evidence": [{"chapter": ch_id, "quote": "Bob"}],
                    }
                )
            return {
                "new_or_updated_characters": chars,
                "chapter_povs": [
                    {"chapter": ch["id"], "pov_type": "third_person", "pov_character_id": None}
                    for ch in payload["chapters"]
                ],
            }

        if kind == "reconcile":
            return {"mappings": []}

        if kind == "script_translation":
            return {
                "translations": [
                    {
                        "id": row["id"],
                        "text_vi": "VI: "
                        + "".join(
                            s["text"] for s in payload["sentences"] if row["first"] <= s["id"] <= row["last"]
                        ).strip(),
                    }
                    for row in payload["segments"]
                ]
            }

        assert kind == "script"
        codes_by_name: dict[str, str] = {}
        reg: object = payload.get("registry")
        if is_dict(reg):
            for code, info in reg.items():
                if is_dict(info):
                    cname = info.get("canonical_name") or info.get("name")
                    if isinstance(cname, str):
                        codes_by_name[cname] = code
        elif is_list(reg):
            for item in reg:
                if is_dict(item):
                    code = item.get("id")
                    cname = item.get("canonical_name") or item.get("name")
                    if isinstance(code, str) and isinstance(cname, str):
                        codes_by_name[cname] = code
        segments: list[dict[str, Any]] = []
        for sent in payload["sentences"]:
            txt = sent["text"]
            if '"' in txt:
                speaker = codes_by_name.get("Bob", "m") if "Bob" in txt else codes_by_name.get("Alice", "f")
                seg_type = "dialogue"
            else:
                speaker = "n"
                seg_type = "narration"
            seg: dict[str, Any] = {
                "first": sent["id"],
                "last": sent["id"],
                "type": seg_type,
                "speaker_id": speaker,
                "emotion": "neutral",
            }
            if "pov_type" not in payload:
                seg["pov_type"] = "third_person"
                seg["pov_character_id"] = None
            segments.append(seg)
        out: dict[str, Any] = {
            "segments": segments,
            "temp_entities": [],
            "facts": [],
            "aliases": [],
            "pauses": [],
        }
        if "pov_type" not in payload:
            out["pov_type"] = "third_person"
            out["pov_character_id"] = None
        return out


def _start_server(server: WebServer) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    return t


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if auth:
        headers["X-CSRF-Token"] = server.csrf_token
        headers["Origin"] = server.url
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    host, port = server.server_address[0], int(server.server_address[1])
    conn = HTTPConnection(str(host), port, timeout=10)
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, (json.loads(raw.decode("utf-8")) if raw else {})
    finally:
        conn.close()


def _wait_idle(svc: WebService, project_id: str, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = svc.get_project_job(project_id)["job"]
        if not job["active"]:
            return job
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for job completion")


def _run_and_wait(
    svc: WebService,
    server: WebServer,
    project_id: str,
    body: dict[str, Any],
) -> tuple[int, dict[str, Any], dict[str, Any]]:
    status, payload = _http(server, "POST", f"/api/projects/{project_id}/run", body=body, auth=True)
    if status == 202:
        job = _wait_idle(svc, project_id)
    else:
        job = svc.get_project_job(project_id)["job"]
    return status, payload, job


def _seed_analyzed_chapter(
    proj: Project,
    chapter_id: int,
    text: str,
    spans_spec: list[tuple[int, int, str, str, str]],
) -> None:
    """Seed analyzed + translated spans: (start, end, role, char_or_empty, speaker_id)."""
    analysis_spans = [
        AnalysisSpan(lo, hi, role, name)
        for lo, hi, role, name, _spk in spans_spec
    ]
    with proj.script_transaction():
        proj.apply_analysis(chapter_id, 0, len(text), analysis_spans, [], {})
        spans = proj.spans(chapter_id)
        translations: dict[int, str] = {}
        for span, (_lo, _hi, role, _name, spk) in zip(spans, spans_spec):
            seg_type = "narration" if role == "narrator" else "dialogue"
            proj.db.execute(
                "UPDATE spans SET segment_type=?, speaker_id=? WHERE id=?",
                (seg_type, spk, span.id),
            )
            translations[span.id] = f"VI: {span.text.strip()}"
        proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'analyze','','done')", (chapter_id,))
        proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'scene','','done')", (chapter_id,))
        proj.save_generated(chapter_id, TARGET, translations)
        proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,'translate',?,'done')", (chapter_id, TARGET))


# ---------------------------------------------------------------------------
# 1. Two-volume continuity: unlocked narrator + returning alias + new role +
#    reopen idempotence + scoped explicit rerun with 0 AI / 0 consent / 0 key
# ---------------------------------------------------------------------------


def test_two_volume_series_auto_syncs_unlocked_voices_assigns_only_new_role_and_reopen_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [
        Voice("v_nar", "Narrator Voice", "vi"),
        Voice("v_alice", "Alice Voice", "vi"),
        Voice("v_bob", "Bob Voice", "vi"),
        Voice("v_extra", "Extra Voice", "vi"),
    ]
    state: dict[str, Any] = {"calls": [], "tts_calls": [], "voice_offset": 0}
    _install_fake_media(monkeypatch, catalog, state)
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    proj_root = lib_dir / "series-sync"
    with Project(proj_root, create=True) as proj:
        proj.set_setting("project_title", "Series Sync")
        proj.set_setting("base_url", "http://127.0.0.1:18080/v1")
        proj.set_setting("model", "continuity-model")
        proj.set_setting("mode", "prompt")
        proj.set_setting("target_language", TARGET)
        proj.set_setting("source_language", "en")
        proj.set_setting("chapter_concurrency", "1")
        proj.allow_endpoint("http://127.0.0.1:18080/v1")

        src1 = proj_root / "v1.epub"
        src1.write_bytes(b"vol-1")
        proj.append_volume(
            src1,
            [DraftChapter("Vol 1 Ch 1", 'The wind blew softly. "Hello there," Alice said.')],
        )

    svc = WebService(
        lib_dir,
        machine=machine,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, _secret, _on_usage: _ContinuityChat(cfg, state),  # type: ignore[arg-type,return-value]
        get_secret_fn=lambda _base: "test-key",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Finish Volume 1 completely (all voices stay unlocked!)
        st, _, job = _run_and_wait(svc, server, "series-sync", {"mode": "continue", "volume_id": 1})
        assert st == 202 and job["status"] == "completed"

        with Project(proj_root, create=False) as proj:
            v1_voices = proj.voice_assignments(TARGET, "kokoro")
            assert set(v1_voices) == {"narrator", "character:1"}
            assert v1_voices["narrator"][2] is False
            assert v1_voices["character:1"][2] is False
            v1_nar_voice = v1_voices["narrator"][1]
            v1_alice_voice = v1_voices["character:1"][1]
            v1_ch_id = proj.chapters()[0].id
            v1_mp3_before = proj.audio_path(v1_ch_id, TARGET).read_bytes()

            # Add alias 'Ali' to Alice and append Volume 2 with returning Ali + new Bob
            alice_pub = proj.db.execute("SELECT public_id FROM characters WHERE id=1").fetchone()[0]
            with proj.script_transaction():
                add_alias(proj, alice_pub, "Ali")
            src2 = proj_root / "v2.epub"
            src2.write_bytes(b"vol-2")
            proj.append_volume(
                src2,
                [
                    DraftChapter(
                        "Vol 2 Ch 1",
                        'Morning arrived early. "Good morning," Ali smiled. "Ready to go," Bob replied.',
                    )
                ],
            )

        # Run Volume 2 end-to-end: AI voice call MUST ask ONLY for new role Bob!
        state["calls"].clear()
        state["voice_offset"] = 1
        st, _, job = _run_and_wait(svc, server, "series-sync", {"mode": "continue", "volume_id": 2})
        assert st == 202 and job["status"] == "completed"

        voice_calls = [payload for kind, payload in state["calls"] if kind == "voice"]
        assert len(voice_calls) == 1
        assert list(voice_calls[0]["roles"].keys()) == ["character:2"]
        assert voice_calls[0]["roles"]["character:2"] == "Bob"
        assert set(voice_calls[0]["already_used"]) == {v1_nar_voice, v1_alice_voice}

        with Project(proj_root, create=False) as proj:
            v2_voices = proj.voice_assignments(TARGET, "kokoro")
            assert v2_voices["narrator"] == (identity, v1_nar_voice, False)
            assert v2_voices["character:1"] == (identity, v1_alice_voice, False)
            assert v2_voices["character:2"][0] == identity
            assert v2_voices["character:2"][1] not in {v1_nar_voice, v1_alice_voice}
            assert v2_voices["character:2"][2] is False
            # Volume 1 audio untouched & still current!
            assert proj.audio_current(v1_ch_id, TARGET)
            assert proj.audio_path(v1_ch_id, TARGET).read_bytes() == v1_mp3_before
            bob_voice = v2_voices["character:2"][1]
            vol2_ch_id = [c.id for c in proj.chapters() if c.volume_id == 2][0]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        svc.close()

    # Re-open project in a fresh WebService WITHOUT AI consent and with forbidden get_secret:
    # idempotent normal + explicit rerun across volume, chapter, and whole-book scopes!
    with Project(proj_root, create=False) as proj:
        with proj.script_transaction():
            proj.db.execute("DELETE FROM consent")

    secret_calls: list[str] = []

    def _forbidden_secret(base: str) -> str:
        secret_calls.append(base)
        raise AssertionError("Must not read API key when all series roles already have synced voices")

    def _forbidden_chat_factory(*_args: Any) -> Any:
        raise AssertionError("Must not construct ChatClient")

    state["calls"].clear()
    machine_no_ai, _ = _kokoro_machine(tmp_path, include_ai=False)
    svc2 = WebService(
        lib_dir,
        machine=machine_no_ai,
        which_fn=lambda _: "ffmpeg",
        chat_factory=_forbidden_chat_factory,
        get_secret_fn=_forbidden_secret,
    )
    server2 = create_server(library_dir=lib_dir, port=0, service=svc2)
    thread2 = _start_server(server2)
    try:
        detail_v2 = svc2.get_project_detail("series-sync", volume_id=2, use_saved_volume=False)
        phases_v2 = {p["id"]: p for p in detail_v2["phases"]}
        assert phases_v2["assign_voices"]["state"] == "done"
        assert phases_v2["assign_voices"]["may_incur_ai_cost"] is False
        assert detail_v2["consent"]["required"] is False

        # Normal run -> 200 already_complete, 0 AI, 0 key
        st_norm, payload_norm, _ = _run_and_wait(
            svc2,
            server2,
            "series-sync",
            {"mode": "single", "phase": "assign_voices", "volume_id": 2},
        )
        assert st_norm == 200 and payload_norm["status"] == "already_complete"

        # Explicit rerun across Volume 1, Volume 2, Chapter 2, and whole-book (volume_id=None)
        for scope_body in (
            {"mode": "single", "phase": "assign_voices", "volume_id": 1, "rerun": True, "voice_strategy": "ai"},
            {"mode": "single", "phase": "assign_voices", "volume_id": 2, "rerun": True, "voice_strategy": "ai"},
            {
                "mode": "single",
                "phase": "assign_voices",
                "volume_id": 2,
                "chapter_id": vol2_ch_id,
                "rerun": True,
                "voice_strategy": "ai",
            },
            {"mode": "single", "phase": "assign_voices", "volume_id": None, "rerun": True, "voice_strategy": "ai"},
        ):
            st_re, _, job_re = _run_and_wait(svc2, server2, "series-sync", scope_body)
            assert st_re == 202
            assert job_re["status"] == "completed"
            assert job_re["rerun"] is True

        assert state["calls"] == []
        assert secret_calls == []
        with Project(proj_root, create=False) as proj:
            assert proj.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity, v1_nar_voice, False),
                "character:1": (identity, v1_alice_voice, False),
                "character:2": (identity, bob_voice, False),
            }
            assert proj.audio_current(v1_ch_id, TARGET)
            assert proj.audio_current(vol2_ch_id, TARGET)
    finally:
        server2.shutdown()
        server2.server_close()
        thread2.join(timeout=3)
        svc2.close()


# ---------------------------------------------------------------------------
# 2. Manual override applies across volumes, marks ONLY affected audio stale,
#    and keeps prior MP3 files on disk
# ---------------------------------------------------------------------------


def test_manual_override_applies_across_volumes_marks_only_affected_audio_stale_and_keeps_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [
        Voice("v_nar", "Narrator", "vi"),
        Voice("v_alice_old", "Alice Old", "vi"),
        Voice("v_alice_new", "Alice New", "vi"),
        Voice("v_bob", "Bob", "vi"),
    ]
    state: dict[str, Any] = {"calls": [], "tts_calls": []}
    _install_fake_media(monkeypatch, catalog, state)
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    proj_root = lib_dir / "override-series"
    with Project(proj_root, create=True) as proj:
        proj.set_setting("project_title", "Override Series")
        proj.set_setting("target_language", TARGET)
        src1 = proj_root / "v1.epub"
        src1.write_bytes(b"v1")
        ch1_text = 'Intro. "Hi from Alice."'
        proj.append_volume(src1, [DraftChapter("V1 Ch1", ch1_text)])

        src2 = proj_root / "v2.epub"
        src2.write_bytes(b"v2")
        ch2_text = '"Alice returns." "Bob answers."'
        ch3_text = '"Bob speaks alone here."'
        proj.append_volume(src2, [DraftChapter("V2 Ch1", ch2_text), DraftChapter("V2 Ch2", ch3_text)])

        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female")
            bob_pub = register_character(proj, "Bob", gender="male")
        alice_role = voice_role(proj, alice_pub)
        bob_role = voice_role(proj, bob_pub)

        mid1 = ch1_text.index('"')
        _seed_analyzed_chapter(
            proj,
            1,
            ch1_text,
            [
                (0, mid1, "narrator", "", "SYS_NARRATOR"),
                (mid1, len(ch1_text), "character", alice_pub, alice_pub),
            ],
        )
        mid2 = ch2_text.index(' "Bob')
        _seed_analyzed_chapter(
            proj,
            2,
            ch2_text,
            [
                (0, mid2, "character", alice_pub, alice_pub),
                (mid2, len(ch2_text), "character", bob_pub, bob_pub),
            ],
        )
        _seed_analyzed_chapter(
            proj,
            3,
            ch3_text,
            [(0, len(ch3_text), "character", bob_pub, bob_pub)],
        )

        proj.set_voice(TARGET, "narrator", identity, "v_nar", False)
        proj.set_voice(TARGET, alice_role, identity, "v_alice_old", False)
        proj.set_voice(TARGET, bob_role, identity, "v_bob", False)

    svc = WebService(lib_dir, machine=machine, which_fn=lambda _: "ffmpeg")
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, catalog)
    controller = WebStudioController(svc, load_catalog_fn=lambda _c, _l: list(catalog))
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # Synthesize and merge both volumes first
        for vol in (1, 2):
            st, _, job = _run_and_wait(svc, server, "override-series", {"mode": "continue", "volume_id": vol})
            assert st == 202 and job["status"] == "completed"

        with Project(proj_root, create=False) as proj:
            mp3_1_before = proj.audio_path(1, TARGET).read_bytes()
            mp3_2_before = proj.audio_path(2, TARGET).read_bytes()
            mp3_3_before = proj.audio_path(3, TARGET).read_bytes()
            merged_1_before = proj.audio_path(1, TARGET).with_name("tap-0001.mp3").read_bytes()
            merged_2_before = proj.audio_path(2, TARGET).with_name("tap-0002.mp3").read_bytes()

        # User explicitly changes Alice's voice from Volume 2 panel
        st_v, vdata_v2 = _http(server, "GET", "/api/projects/override-series/voices?volume_id=2")
        assert st_v == 200
        st_assign, assign_resp = _http(
            server,
            "POST",
            "/api/projects/override-series/voices/assign",
            body={
                "role": alice_role,
                "voice_id": "v_alice_new",
                "locked": False,
                "expected_run_number": 1,
                "voice_revision": vdata_v2["voice_revision"],
                "volume_id": 2,
            },
            auth=True,
        )
        assert st_assign == 200
        assert assign_resp["voice_changed"] is True
        assert assign_resp["affected_chapter_ids"] == [1, 2]

        # Single shared mapping immediately visible in BOTH Volume 1 and Volume 2!
        for q in ("volume_id=1", "volume_id=2", "volume_id=all"):
            st_check, panel = _http(server, "GET", f"/api/projects/override-series/voices?{q}")
            assert st_check == 200
            by_role = {r["role"]: r for r in panel["roles"]}
            assert by_role[alice_role]["voice_id"] == "v_alice_new"

        # Audio readiness: Ch 1 & Ch 2 stale, Ch 3 (Bob only) STILL ready, ALL prior MP3 files kept!
        det_v1 = svc.get_project_detail("override-series", volume_id=1, use_saved_volume=False)
        ch1_info = det_v1["chapters"][0]
        assert ch1_info["audio_ready"] is False and ch1_info["audio_stale"] is True
        assert {p["id"]: p["state"] for p in det_v1["phases"]}["synthesize_audio"] == "pending"

        det_v2 = svc.get_project_detail("override-series", volume_id=2, use_saved_volume=False)
        ch_by_id = {c["id"]: c for c in det_v2["chapters"]}
        assert ch_by_id[2]["audio_ready"] is False and ch_by_id[2]["audio_stale"] is True
        assert ch_by_id[3]["audio_ready"] is True and ch_by_id[3]["audio_stale"] is False
        assert {p["id"]: p["state"] for p in det_v2["phases"]}["synthesize_audio"] == "partial"

        with Project(proj_root, create=False) as proj:
            assert not proj.audio_current(1, TARGET)
            assert not proj.audio_current(2, TARGET)
            assert proj.audio_current(3, TARGET)
            assert proj.audio_path(1, TARGET).read_bytes() == mp3_1_before
            assert proj.audio_path(2, TARGET).read_bytes() == mp3_2_before
            assert proj.audio_path(3, TARGET).read_bytes() == mp3_3_before
            assert proj.audio_path(1, TARGET).with_name("tap-0001.mp3").read_bytes() == merged_1_before
            assert proj.audio_path(2, TARGET).with_name("tap-0002.mp3").read_bytes() == merged_2_before
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        svc.close()


# ---------------------------------------------------------------------------
# 3. Local strategy + direct workflow/Runner paths assign only new roles
# ---------------------------------------------------------------------------


def test_series_local_strategy_and_direct_runner_preserve_unlocked_roles_and_assign_only_new(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [
        Voice("v_1", "Voice 1", "vi"),
        Voice("v_2", "Voice 2", "vi"),
        Voice("v_3", "Voice 3", "vi"),
        Voice("v_4", "Voice 4", "vi"),
    ]
    state: dict[str, Any] = {"calls": [], "tts_calls": []}
    _install_fake_media(monkeypatch, catalog, state)
    machine, tts_cfg = _kokoro_machine(tmp_path, include_ai=False)
    identity = model_identity(tts_cfg)

    proj_root = lib_dir / "local-series"
    with Project(proj_root, create=True) as proj:
        proj.set_setting("project_title", "Local Series")
        proj.set_setting("target_language", TARGET)
        src1 = proj_root / "v1.epub"
        src1.write_bytes(b"v1")
        ch1_text = 'Scene 1. "Alice speaks."'
        proj.append_volume(src1, [DraftChapter("V1 Ch1", ch1_text)])

        src2 = proj_root / "v2.epub"
        src2.write_bytes(b"v2")
        ch2_text = 'Scene 2. "Alice returns." "Bob arrives."'
        proj.append_volume(src2, [DraftChapter("V2 Ch1", ch2_text)])

        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female")
            bob_pub = register_character(proj, "Bob", gender="male")
        alice_role = voice_role(proj, alice_pub)
        bob_role = voice_role(proj, bob_pub)

        mid1 = ch1_text.index('"')
        _seed_analyzed_chapter(
            proj,
            1,
            ch1_text,
            [(0, mid1, "narrator", "", "SYS_NARRATOR"), (mid1, len(ch1_text), "character", alice_pub, alice_pub)],
        )
        m2a = ch2_text.index('"Alice')
        m2b = ch2_text.index(' "Bob')
        _seed_analyzed_chapter(
            proj,
            2,
            ch2_text,
            [
                (0, m2a, "narrator", "", "SYS_NARRATOR"),
                (m2a, m2b, "character", alice_pub, alice_pub),
                (m2b, len(ch2_text), "character", bob_pub, bob_pub),
            ],
        )
        # Seed Volume 1 unlocked voices (intentionally NOT v_1/v_2 order to prove no overwrite)
        proj.set_voice(TARGET, "narrator", identity, "v_3", False)
        proj.set_voice(TARGET, alice_role, identity, "v_4", False)

    svc = WebService(
        lib_dir,
        machine=machine,
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: (_ for _ in ()).throw(AssertionError("Local path must not touch secrets")),
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, job = _run_and_wait(
            svc,
            server,
            "local-series",
            {"mode": "single", "phase": "assign_voices", "volume_id": 2, "voice_strategy": "local", "rerun": True},
        )
        assert st == 202 and job["status"] == "completed"

        with Project(proj_root, create=False) as proj:
            assigned = proj.voice_assignments(TARGET, "kokoro")
            assert assigned["narrator"] == (identity, "v_3", False)
            assert assigned[alice_role] == (identity, "v_4", False)
            assert assigned[bob_role][0] == identity
            assert assigned[bob_role][1] in {"v_1", "v_2"}
            assert assigned[bob_role][2] is False
            bob_voice = assigned[bob_role][1]

            # Direct Runner.propose_voices(..., rerun=True) and assign_book_voices(..., rerun=True)
            # also preserve unlocked voices and assign ONLY a newly added character Carol.
            src3 = proj_root / "v3.epub"
            src3.write_bytes(b"v3")
            ch3_text = '"Carol joins." "Alice replies."'
            proj.append_volume(src3, [DraftChapter("V3 Ch1", ch3_text)])
            with proj.script_transaction():
                carol_pub = register_character(proj, "Carol", gender="female")
            carol_role = voice_role(proj, carol_pub)
            m3 = ch3_text.index(' "Alice')
            _seed_analyzed_chapter(
                proj,
                3,
                ch3_text,
                [(0, m3, "character", carol_pub, carol_pub), (m3, len(ch3_text), "character", alice_pub, alice_pub)],
            )

            Runner(proj).propose_voices(TARGET, tts_cfg, "vi-VN", chat=None, volume_id=3, rerun=True)
            after_runner = proj.voice_assignments(TARGET, "kokoro")
            assert after_runner["narrator"] == (identity, "v_3", False)
            assert after_runner[alice_role] == (identity, "v_4", False)
            assert after_runner[bob_role] == (identity, bob_voice, False)
            assert after_runner[carol_role][1] not in {"v_3", "v_4", bob_voice}

            # Direct assign_book_voices(..., rerun=True) with all assigned -> 0 AI calls & preserved
            assign_book_voices(
                proj,
                tts_cfg,
                lambda _: None,
                lambda: False,
                chat=None,
                voice_strategy="ai",
                volume_id=3,
                rerun=True,
            )
            assert proj.voice_assignments(TARGET, "kokoro") == after_runner
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        svc.close()


# ---------------------------------------------------------------------------
# 4. Invalid model/catalog safety, engine/version/project isolation
# ---------------------------------------------------------------------------


def test_series_invalid_model_refuses_silent_overwrite_and_boundaries_stay_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [Voice("v_1", "Voice 1", "vi"), Voice("v_2", "Voice 2", "vi")]
    state: dict[str, Any] = {"calls": [], "tts_calls": []}
    _install_fake_media(monkeypatch, catalog, state)
    _machine_a, tts_a = _kokoro_machine(tmp_path, model_name="kokoro-model-a", include_ai=False)
    identity_a = model_identity(tts_a)
    machine_b, tts_b = _kokoro_machine(tmp_path, model_name="kokoro-model-b", include_ai=False)

    # Create two separate projects BOTH having a character named "Minh Anh"
    for slug in ("series-a", "series-b"):
        root = lib_dir / slug
        with Project(root, create=True) as proj:
            proj.set_setting("project_title", slug)
            proj.set_setting("target_language", TARGET)
            for idx in (1, 2):
                src = root / f"v{idx}.epub"
                src.write_bytes(f"{slug}-v{idx}".encode("utf-8"))
                txt = f'Narration {idx}. "Hello from Minh Anh."'
                proj.append_volume(src, [DraftChapter(f"V{idx} Ch1", txt)])
                with proj.script_transaction():
                    ma_pub = register_character(proj, "Minh Anh", gender="female")
                mid = txt.index('"')
                _seed_analyzed_chapter(
                    proj,
                    idx,
                    txt,
                    [(0, mid, "narrator", "", "SYS_NARRATOR"), (mid, len(txt), "character", ma_pub, ma_pub)],
                )
            if slug == "series-a":
                proj.set_voice(TARGET, "narrator", identity_a, "v_1", False)
                proj.set_voice(TARGET, "character:1", identity_a, "v_2", False)

    # Cross-project isolation: series-b has NO voices inherited from series-a despite identical character name
    with Project(lib_dir / "series-b", create=False) as proj_b:
        assert proj_b.voice_assignments(TARGET, "kokoro") == {}

    # Model mismatch on series-a (unlocked series voices saved under Model A, active TTS is Model B):
    # Must refuse without silently changing voices AND without demanding AI config/consent/key!
    svc_b = WebService(
        lib_dir,
        machine=machine_b,
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: (_ for _ in ()).throw(AssertionError("Must not read secrets on series model mismatch")),
    )
    server_b = create_server(library_dir=lib_dir, port=0, service=svc_b)
    thread_b = _start_server(server_b)
    try:
        detail = svc_b.get_project_detail("series-a", volume_id=2, use_saved_volume=False)
        p3 = {p["id"]: p for p in detail["phases"]}["assign_voices"]
        assert p3["state"] != "done"
        assert p3["may_incur_ai_cost"] is False

        st, _, job = _run_and_wait(
            svc_b,
            server_b,
            "series-a",
            {"mode": "single", "phase": "assign_voices", "volume_id": 2, "rerun": True, "voice_strategy": "ai"},
        )
        assert st == 202
        assert job["status"] == "error"
        assert "model hiện tại" in job["error"]

        with Project(lib_dir / "series-a", create=False) as proj_a:
            # Unlocked voices saved under Model A were NOT silently overwritten!
            assert proj_a.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity_a, "v_1", False),
                "character:1": (identity_a, "v_2", False),
            }
            # Direct propose_voices(..., rerun=True) also refuses silently overwriting series voices!
            with pytest.raises(ValueError, match="Giọng đã lưu của bộ truyện không có trong model hiện tại"):
                propose_voices(
                    proj_a,
                    TARGET,
                    model_identity(tts_b),
                    catalog,
                    voice_roles(proj_a, 2),
                    chat=None,
                    volume_id=2,
                    rerun=True,
                )

            # Engine boundary: assigning for 'vieneu' does not collide with or alter 'kokoro'
            propose_voices(
                proj_a,
                TARGET,
                "vieneu:default",
                catalog,
                voice_roles(proj_a, 2),
                chat=None,
                volume_id=2,
                rerun=True,
            )
            assert set(proj_a.voice_assignments(TARGET, "vieneu")) == {"narrator", "character:1"}
            assert proj_a.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity_a, "v_1", False),
                "character:1": (identity_a, "v_2", False),
            }

            # Project run/version boundary: new run starts clean without leaking Run 1 voices
            project_runs.new_run(proj_a)
            assert proj_a.voice_assignments(TARGET, "kokoro") == {}
            project_runs.select_run(proj_a, 1)
            assert proj_a.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity_a, "v_1", False),
                "character:1": (identity_a, "v_2", False),
            }
    finally:
        server_b.shutdown()
        server_b.server_close()
        thread_b.join(timeout=3)
        svc_b.close()


# ---------------------------------------------------------------------------
# 5. Uncertain & clean failure for genuinely new role in Vol 2 preserves Vol 1
# ---------------------------------------------------------------------------


def test_series_new_role_uncertain_and_clean_failure_preserve_returning_voices_and_receipts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [
        Voice("v_1", "Voice 1", "vi"),
        Voice("v_2", "Voice 2", "vi"),
        Voice("v_3", "Voice 3", "vi"),
    ]
    state: dict[str, Any] = {"calls": [], "tts_calls": []}
    _install_fake_media(monkeypatch, catalog, state)
    machine, tts_cfg = _kokoro_machine(tmp_path)
    identity = model_identity(tts_cfg)

    proj_root = lib_dir / "uncertain-series"
    with Project(proj_root, create=True) as proj:
        proj.set_setting("project_title", "Uncertain Series")
        proj.set_setting("base_url", "http://127.0.0.1:18080/v1")
        proj.set_setting("model", "continuity-model")
        proj.set_setting("mode", "prompt")
        proj.set_setting("target_language", TARGET)
        proj.allow_endpoint("http://127.0.0.1:18080/v1")

        src1 = proj_root / "v1.epub"
        src1.write_bytes(b"v1")
        ch1_text = 'Opening. "Alice speaks."'
        proj.append_volume(src1, [DraftChapter("V1 Ch1", ch1_text)])

        src2 = proj_root / "v2.epub"
        src2.write_bytes(b"v2")
        ch2_text = 'Next. "Alice returns." "Bob appears."'
        proj.append_volume(src2, [DraftChapter("V2 Ch1", ch2_text)])

        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female")
            bob_pub = register_character(proj, "Bob", gender="male")
        alice_role = voice_role(proj, alice_pub)
        bob_role = voice_role(proj, bob_pub)

        mid1 = ch1_text.index('"')
        _seed_analyzed_chapter(
            proj,
            1,
            ch1_text,
            [(0, mid1, "narrator", "", "SYS_NARRATOR"), (mid1, len(ch1_text), "character", alice_pub, alice_pub)],
        )
        m2a = ch2_text.index('"Alice')
        m2b = ch2_text.index(' "Bob')
        _seed_analyzed_chapter(
            proj,
            2,
            ch2_text,
            [
                (0, m2a, "narrator", "", "SYS_NARRATOR"),
                (m2a, m2b, "character", alice_pub, alice_pub),
                (m2b, len(ch2_text), "character", bob_pub, bob_pub),
            ],
        )
        proj.set_voice(TARGET, "narrator", identity, "v_1", False)
        proj.set_voice(TARGET, alice_role, identity, "v_2", False)

    svc = WebService(
        lib_dir,
        machine=machine,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, _secret, _on_usage: _ContinuityChat(cfg, state),  # type: ignore[arg-type,return-value]
        get_secret_fn=lambda _base: "test-key",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        # Finish Vol 1 audio/merge first
        st, _, job = _run_and_wait(svc, server, "uncertain-series", {"mode": "continue", "volume_id": 1})
        assert st == 202 and job["status"] == "completed"

        # 1) Clean AI failure on Vol 2 rerun for new Bob -> Vol 1 voices & audio untouched
        state["calls"].clear()
        state["fail_kind"] = "voice"
        state["fail_uncertain"] = False
        st, _, job = _run_and_wait(
            svc,
            server,
            "uncertain-series",
            {"mode": "single", "phase": "assign_voices", "volume_id": 2, "rerun": True},
        )
        assert st == 202 and job["status"] == "error"
        assert [list(p["roles"].keys()) for k, p in state["calls"] if k == "voice"] == [[bob_role]]
        with Project(proj_root, create=False) as proj:
            assert proj.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity, "v_1", False),
                alice_role: (identity, "v_2", False),
            }
            assert proj.audio_current(1, TARGET)

        # 2) Uncertain failure on Vol 2 -> blocks silent retry, Vol 1 remains done
        state["calls"].clear()
        state["fail_uncertain"] = True
        st, _, job = _run_and_wait(
            svc,
            server,
            "uncertain-series",
            {"mode": "single", "phase": "assign_voices", "volume_id": 2, "rerun": True},
        )
        assert st == 202 and job["status"] == "uncertain" and job["uncertain"] is True
        det_v1 = svc.get_project_detail("uncertain-series", volume_id=1, use_saved_volume=False)
        assert {p["id"]: p["state"] for p in det_v1["phases"]} == {pid: "done" for pid in PHASE_IDS}

        state["fail_kind"] = None
        state["fail_uncertain"] = False
        st_blk, err_blk = _http(
            server,
            "POST",
            "/api/projects/uncertain-series/run",
            body={"mode": "single", "phase": "assign_voices", "volume_id": 2, "rerun": True},
            auth=True,
        )
        assert st_blk == 409 and err_blk["code"] == "uncertain_confirmation_required"
        retry_tok = err_blk["details"]["retry_token"]
        assert retry_tok

        # Explicit retry with retry_token assigns ONLY Bob, preserves unlocked narrator + Alice, clears receipt
        state["calls"].clear()
        st_ok, _, job_ok = _run_and_wait(
            svc,
            server,
            "uncertain-series",
            {
                "mode": "single",
                "phase": "assign_voices",
                "volume_id": 2,
                "rerun": True,
                "retry_token": retry_tok,
            },
        )
        assert st_ok == 202 and job_ok["status"] == "completed"
        assert [list(p["roles"].keys()) for k, p in state["calls"] if k == "voice"] == [[bob_role]]
        with Project(proj_root, create=False) as proj:
            assert not has_uncertain_voice(proj, TARGET, 2)
            assert proj.voice_assignments(TARGET, "kokoro") == {
                "narrator": (identity, "v_1", False),
                alice_role: (identity, "v_2", False),
                bob_role: (identity, "v_3", False),
            }
            assert proj.audio_current(1, TARGET)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        svc.close()


# ---------------------------------------------------------------------------
# 6. Single-volume explicit rerun preserves prior unlock/lock & failure rules
# ---------------------------------------------------------------------------


def test_single_volume_explicit_rerun_behavior_remains_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lib_dir = tmp_path / "library"
    lib_dir.mkdir()
    catalog = [
        Voice("v_1", "Voice 1", "vi"),
        Voice("v_2", "Voice 2", "vi"),
        Voice("v_3", "Voice 3", "vi"),
    ]
    state: dict[str, Any] = {"calls": [], "tts_calls": [], "voice_offset": 0}
    _install_fake_media(monkeypatch, catalog, state)
    machine, _tts_cfg = _kokoro_machine(tmp_path)

    proj_root = lib_dir / "single-vol"
    with Project(proj_root, create=True) as proj:
        proj.set_setting("project_title", "Single Vol")
        proj.set_setting("base_url", "http://127.0.0.1:18080/v1")
        proj.set_setting("model", "continuity-model")
        proj.set_setting("mode", "prompt")
        proj.set_setting("target_language", TARGET)
        proj.allow_endpoint("http://127.0.0.1:18080/v1")
        src1 = proj_root / "v1.epub"
        src1.write_bytes(b"single")
        txt = 'Narration. "Alice speaks."'
        proj.append_volume(src1, [DraftChapter("Ch 1", txt)])
        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female")
        alice_role = voice_role(proj, alice_pub)
        mid = txt.index('"')
        _seed_analyzed_chapter(
            proj,
            1,
            txt,
            [(0, mid, "narrator", "", "SYS_NARRATOR"), (mid, len(txt), "character", alice_pub, alice_pub)],
        )

    svc = WebService(
        lib_dir,
        machine=machine,
        which_fn=lambda _: "ffmpeg",
        chat_factory=lambda cfg, _secret, _on_usage: _ContinuityChat(cfg, state),  # type: ignore[arg-type,return-value]
        get_secret_fn=lambda _base: "test-key",
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, job = _run_and_wait(svc, server, "single-vol", {"mode": "continue"})
        assert st == 202 and job["status"] == "completed"

        with Project(proj_root, create=False) as proj:
            before = proj.voice_assignments(TARGET, "kokoro")
            nar_model, nar_voice, _ = before["narrator"]
            old_alice_voice = before[alice_role][1]
            proj.set_voice(TARGET, "narrator", nar_model, nar_voice, True)

        # Clean failure during single-volume rerun preserves existing voices & current audio
        state["fail_kind"] = "voice"
        st_f, _, job_f = _run_and_wait(
            svc, server, "single-vol", {"mode": "single", "phase": "assign_voices", "rerun": True}
        )
        assert st_f == 202 and job_f["status"] == "error"
        state["fail_kind"] = None
        with Project(proj_root, create=False) as proj:
            assert proj.voice_assignments(TARGET, "kokoro")[alice_role][1] == old_alice_voice
            assert proj.audio_current(1, TARGET)

        # Successful single-volume rerun re-picks ONLY unlocked Alice, preserves locked narrator
        state["calls"].clear()
        state["voice_offset"] = 1
        st_r, _, job_r = _run_and_wait(
            svc, server, "single-vol", {"mode": "single", "phase": "assign_voices", "rerun": True}
        )
        assert st_r == 202 and job_r["status"] == "completed"
        voice_calls = [p for k, p in state["calls"] if k == "voice"]
        assert len(voice_calls) == 1
        assert list(voice_calls[0]["roles"].keys()) == [alice_role]
        with Project(proj_root, create=False) as proj:
            after = proj.voice_assignments(TARGET, "kokoro")
            assert after["narrator"] == (nar_model, nar_voice, True)
            assert after[alice_role][1] != old_alice_voice
            assert not proj.audio_current(1, TARGET)

            # Lock all roles -> single-volume rerun still rejects with 409 all_voices_locked
            proj.set_voice(TARGET, alice_role, after[alice_role][0], after[alice_role][1], True)

        st_l, err_l = _http(
            server,
            "POST",
            "/api/projects/single-vol/run",
            body={"mode": "single", "phase": "assign_voices", "rerun": True},
            auth=True,
        )
        assert st_l == 409 and err_l["code"] == "all_voices_locked"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        svc.close()
