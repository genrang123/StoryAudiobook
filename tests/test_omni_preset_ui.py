"""End-to-end real Chromium/Edge CDP and HTTP contract tests for grouped OmniVoice preset add flow."""

from __future__ import annotations

from collections.abc import Callable
from http.client import HTTPConnection
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
from typing import Any, cast
from uuid import uuid4
import wave

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, model_identity
from story_audiobook.speech.omni_presets import OMNI_EMOTIONS
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.config import JsonMachineSettings, WEB_SETTINGS_FILENAME
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    find_node_binary,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)

_OMNI_MODEL_REQUIRED_FILES: tuple[str, ...] = (
    "config.json",
    "model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "audio_tokenizer/config.json",
    "audio_tokenizer/model.safetensors",
    "audio_tokenizer/preprocessor_config.json",
)


def _build_pcm_wav_bytes(
    *,
    duration_s: float = 1.5,
    sample_rate: int = 16_000,
    freq_hz: float = 220.0,
) -> bytes:
    """Create a real, decodable 16-bit mono PCM WAV payload with a distinct tone."""
    num_frames = max(1, int(round(duration_s * sample_rate)))
    amplitude = 8_000
    frames = bytearray(num_frames * 2)
    two_pi_f = 2.0 * math.pi * freq_hz / float(sample_rate)
    for i in range(num_frames):
        sample = int(amplitude * math.sin(two_pi_f * i))
        struct.pack_into("<h", frames, i * 2, sample)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _create_fake_omnivoice_model(model_dir: Path) -> Path:
    """Populate minimal non-empty files matching _OMNIVOICE_REQUIRED_FILES without real weights."""
    for rel in _OMNI_MODEL_REQUIRED_FILES:
        target = model_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"{}" if target.suffix == ".json" else b"fake-omni-weight")
    return model_dir


def _seed_legacy_omni_speaker(
    omni_voice_dir: Path,
    *,
    label: str = "Minh Cu",
    language: str = "vi",
) -> tuple[str, dict[str, str]]:
    """Seed one legacy UUID base folder + 4 legacy emotion variant folders (must count as 1 public voice)."""
    omni_voice_dir.mkdir(parents=True, exist_ok=True)
    base_id = uuid4().hex
    base_dir = omni_voice_dir / base_id
    base_dir.mkdir(parents=True, exist_ok=True)
    base_wav = _build_pcm_wav_bytes(duration_s=1.4, freq_hz=200.0)
    (base_dir / "reference.wav").write_bytes(base_wav)
    (base_dir / "voice.json").write_text(
        json.dumps(
            {
                "label": label,
                "language": language,
                "text": "Xin chào từ giọng mẫu cũ.",
                "description": "Legacy speaker fixture",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    variant_ids: dict[str, str] = {}
    for idx, emotion in enumerate(OMNI_EMOTIONS):
        var_id = uuid4().hex
        variant_ids[emotion] = var_id
        var_dir = omni_voice_dir / var_id
        var_dir.mkdir(parents=True, exist_ok=True)
        (var_dir / "reference.wav").write_bytes(
            _build_pcm_wav_bytes(duration_s=1.4, freq_hz=240.0 + idx * 35.0)
        )
        (var_dir / "voice.json").write_text(
            json.dumps(
                {
                    "label": label,
                    "language": language,
                    "text": f"Mẫu cảm xúc {emotion}.",
                    "description": f"Legacy {emotion}",
                    "base_voice_id": base_id,
                    "emotion": emotion,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return base_id, variant_ids


def _seed_omni_project(
    lib_dir: Path,
    tmp_path: Path,
    *,
    tts_cfg: TtsConfig,
    assigned_voice_id: str,
) -> Path:
    """Create a disposable project with narrator + 1 locked character assigned to an OmniVoice preset."""
    src_file = tmp_path / "omni-book.txt"
    src_file.write_text(
        "Morning light spread across the valley. Hello there, said Minh Anh.",
        encoding="utf-8",
    )
    project_dir = lib_dir / "bo-omni-e2e"
    identity = model_identity(tts_cfg)
    with Project(project_dir, create=True) as project:
        project.set_setting("project_title", "Truyện Kiểm Thử OmniVoice")
        project.import_book(
            src_file,
            [
                DraftChapter(
                    "Chương 1 — Mở đầu",
                    "Morning light spread across the valley. Hello there, said Minh Anh.",
                    True,
                ),
            ],
        )
        with project.script_transaction():
            hero_public_id = register_character(
                project,
                "Minh Anh",
                gender="female",
                traits="Ấm áp",
            )
            ch = project.chapters()[0]
            mid = max(1, len(ch.text) // 2)
            spans_spec = [
                AnalysisSpan(0, mid, "narrator", ""),
                AnalysisSpan(mid, len(ch.text), "dialogue", "Minh Anh"),
            ]
            project.apply_analysis(ch.id, 0, len(ch.text), spans_spec, [], {})
            spans = project.spans(ch.id)
            project.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' WHERE id=?",
                (spans[0].id,),
            )
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='happy' WHERE id=?",
                (hero_public_id, spans[1].id),
            )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch.id, "analyze", "", "done"),
            )
            project.save_generated(
                ch.id,
                TARGET,
                {
                    spans[0].id: "Ánh sáng buổi sớm lan khắp thung lũng.",
                    spans[1].id: "Chào bạn nhé, Minh Anh mỉm cười nói.",
                },
            )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch.id, "translate", TARGET, "done"),
            )
            project.set_voice(TARGET, "narrator", identity, assigned_voice_id, False)
            project.set_voice(
                TARGET,
                voice_role(project, hero_public_id),
                identity,
                assigned_voice_id,
                True,
            )
    return project_dir


def _build_multipart_body(
    fields: dict[str, str],
    files: dict[str, tuple[str, bytes, str] | list[tuple[str, bytes, str]]],
) -> tuple[bytes, str]:
    boundary = f"----StoryOmniTest{uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(value.encode("utf-8"))
        chunks.append(b"\r\n")
    for field_name, spec in files.items():
        items = spec if isinstance(spec, list) else [spec]
        for filename, content, content_type in items:
            chunks.append(f"--{boundary}\r\n".encode("utf-8"))
            chunks.append(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
            )
            chunks.append(content)
            chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _http_raw(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    if headers:
        req_headers.update(headers)
    host, port = str(server.server_address[0]), int(server.server_address[1])
    conn = HTTPConnection(host, port, timeout=15)
    try:
        conn.request(method, path, body=body, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _assert_grouped_folder_valid(
    folder: Path,
    *,
    expected_label: str,
    expected_language: str = "vi",
    expected_supported_languages: tuple[str, ...] = ("vi",),
    expected_durations: dict[str, float] | None = None,
    absent_emotions: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Assert grouped folder has valid voice.json, expected emotion WAVs, and no invented transcripts."""
    assert folder.is_dir(), f"Expected grouped voice folder to exist: {folder}"
    meta_path = folder / "voice.json"
    assert meta_path.is_file(), f"Missing voice.json in {folder}"
    raw_meta: Any = json.loads(meta_path.read_text(encoding="utf-8"))
    assert isinstance(raw_meta, dict)
    meta: dict[str, Any] = cast(dict[str, Any], raw_meta)
    assert meta.get("label") == expected_label
    assert meta.get("language") == expected_language
    assert meta.get("supported_languages") == list(expected_supported_languages)
    meta_id = meta.get("id")
    assert isinstance(meta_id, str) and meta_id.strip()

    # No invented transcripts for newly added audio-only web bundles.
    raw_text: Any = meta.get("text", "")
    assert raw_text in ("", None), f"Expected empty transcript for new audio-only preset, got {raw_text!r}"
    raw_samples: Any = meta.get("samples")
    if isinstance(raw_samples, dict):
        sample_map = cast(dict[str, Any], raw_samples)
        for emo in OMNI_EMOTIONS:
            entry: Any = sample_map.get(emo)
            if isinstance(entry, dict) and "text" in entry:
                entry_map = cast(dict[str, Any], entry)
                assert entry_map["text"] in ("", None), f"Unexpected invented transcript for {emo}: {entry_map}"

    required_emotions = tuple(expected_durations.keys()) if expected_durations else ("neutral",)
    for emotion in required_emotions:
        wav_path = folder / f"{emotion}.wav"
        assert wav_path.is_file(), f"Missing {emotion}.wav in {folder}"
        with wave.open(str(wav_path), "rb") as wf:
            assert wf.getcomptype() == "NONE"
            assert 1 <= wf.getnchannels() <= 2
            assert wf.getframerate() > 0
            dur = wf.getnframes() / float(wf.getframerate())
            assert 1.0 <= dur <= 20.0, f"{wav_path} duration out of 1-20s range: {dur}"
            if expected_durations and emotion in expected_durations:
                assert abs(dur - expected_durations[emotion]) < 0.05, (
                    f"{wav_path} duration {dur:.3f}s did not match uploaded {expected_durations[emotion]:.3f}s"
                )
    for emotion in absent_emotions:
        assert not (folder / f"{emotion}.wav").exists(), f"Expected {emotion}.wav to be absent in {folder}"
    return meta


def test_omni_preset_cdp_script_syntax() -> None:
    """Verify Node syntax check passes for tests/e2e/omni_preset_check.mjs."""
    node_bin, _ = find_node_binary()
    assert node_bin is not None, "node is required to syntax-check omni_preset_check.mjs"
    script_path = E2E_SCRIPTS_DIR / "omni_preset_check.mjs"
    proc = subprocess.run(
        [node_bin, "--check", str(script_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed for omni_preset_check.mjs:\n{proc.stderr}"


def test_omni_preset_ui_real_browser_e2e(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP E2E for grouped OmniVoice add flow from Settings & Role Chooser."""
    node_bin, chrome_bin = require_browser_prereqs()

    # Build real disposable local WAV clips (1-20s, distinct durations/tones) plus one invalid <1s clip.
    wav_dir = tmp_path / "wavs"
    wav_dir.mkdir(parents=True, exist_ok=True)
    wav_specs: dict[str, tuple[float, float]] = {
        "namNeutral": (1.2, 220.0),
        "namNeutral2": (1.7, 250.0),
        "namNeutralReplace": (1.4, 275.0),
        "namHappy": (1.5, 330.0),
        "namSad": (1.8, 180.0),
        "namAngry": (2.1, 440.0),
        "binhNeutral": (1.6, 290.0),
        "lanNeutral": (1.3, 260.0),
        "lanHappy": (1.6, 360.0),
        "lanSad": (1.9, 210.0),
        "lanAngry": (2.2, 480.0),
        "tooShort": (0.3, 300.0),
    }
    wav_paths: dict[str, str] = {}
    for key, (dur_s, freq_hz) in wav_specs.items():
        path = wav_dir / f"{key}.wav"
        path.write_bytes(_build_pcm_wav_bytes(duration_s=dur_s, freq_hz=freq_hz))
        wav_paths[key] = str(path)

    # Server 1: Empty library, saved engine = vieneu, NO OmniVoice model installed.
    settings_lib = tmp_path / "settings_lib"
    settings_lib.mkdir(parents=True, exist_ok=True)
    settings_machine = JsonMachineSettings(settings_lib / WEB_SETTINGS_FILENAME)
    settings_machine.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    settings_machine.setValue("quick/model", "initial-ai-model")
    settings_machine.setValue("tts/engine", "vieneu")

    # Server 2: Active OmniVoice library with fake model dir + seeded legacy UUID speaker (1 public voice) + project.
    studio_lib = tmp_path / "studio_lib"
    studio_lib.mkdir(parents=True, exist_ok=True)
    omni_model_dir = _create_fake_omnivoice_model(tmp_path / "omnivoice-model")
    studio_machine = JsonMachineSettings(studio_lib / WEB_SETTINGS_FILENAME)
    studio_machine.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    studio_machine.setValue("quick/model", "studio-ai-model")
    studio_machine.setValue("tts/engine", "omnivoice")
    studio_machine.setValue("tts/python", sys.executable)
    studio_machine.setValue("tts/model", str(omni_model_dir))
    studio_machine.setValue("tts/device", "cpu")
    studio_machine.setValue("tts/profiles/omnivoice/python", sys.executable)
    studio_machine.setValue("tts/profiles/omnivoice/model", str(omni_model_dir))
    studio_machine.setValue("tts/profiles/omnivoice/device", "cpu")

    legacy_voice_label = "Minh Cu"
    legacy_voice_id, legacy_variant_ids = _seed_legacy_omni_speaker(
        studio_lib / "omnivoice-voices",
        label=legacy_voice_label,
        language="vi",
    )
    studio_tts_cfg = TtsConfig(
        engine="omnivoice",
        python=Path(sys.executable),
        model=omni_model_dir,
        device="cpu",
        voice_dir=studio_lib / "omnivoice-voices",
    )
    studio_project_dir = _seed_omni_project(
        studio_lib,
        tmp_path,
        tts_cfg=studio_tts_cfg,
        assigned_voice_id=legacy_voice_id,
    )

    forbidden_calls: list[str] = []
    secret_writes: list[tuple[str, object]] = []

    def _forbid(name: str) -> Callable[..., Any]:
        def _fn(*_args: Any, **_kwargs: Any) -> Any:
            forbidden_calls.append(name)
            raise AssertionError(f"OmniVoice add-voice E2E must never invoke {name}")

        return _fn

    def fake_ffmpeg_probe(timeout: float = 10.0) -> tuple[bool, str, str]:
        del timeout
        return (True, "ffmpeg.exe", "FFmpeg ready (libmp3lame).")

    def fake_describe_install(engine: str, **_kwargs: Any) -> dict[str, Any]:
        norm = str(engine or "").strip().lower()
        if norm == "omnivoice":
            return {"available": True, "needed": False, "reason": "", "estimated_bytes": None}
        return {"available": True, "needed": True, "reason": "", "estimated_bytes": 1_200_000_000}

    def fake_set_secret(base_url: str, value: object) -> None:
        secret_writes.append((base_url, value))

    settings_svc = WebService(
        settings_lib,
        machine=settings_machine,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=_forbid("settings_analyze"),
        translate_fn=_forbid("settings_translate"),
        assign_voices_fn=_forbid("settings_assign_voices"),
        synthesize_fn=_forbid("settings_synthesize"),
        merge_fn=_forbid("settings_merge"),
        chat_factory=_forbid("settings_chat_factory"),
        tts_probe_fn=_forbid("settings_tts_probe"),
        tts_describe_install_fn=fake_describe_install,
        tts_install_fn=_forbid("settings_tts_install"),
        get_secret_fn=lambda _url: "",
        set_secret_fn=fake_set_secret,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
    )
    studio_svc = WebService(
        studio_lib,
        machine=studio_machine,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=_forbid("studio_analyze"),
        translate_fn=_forbid("studio_translate"),
        assign_voices_fn=_forbid("studio_assign_voices"),
        synthesize_fn=_forbid("studio_synthesize"),
        merge_fn=_forbid("studio_merge"),
        chat_factory=_forbid("studio_chat_factory"),
        tts_probe_fn=_forbid("studio_tts_probe"),
        tts_describe_install_fn=fake_describe_install,
        tts_install_fn=_forbid("studio_tts_install"),
        get_secret_fn=lambda _url: "",
        set_secret_fn=fake_set_secret,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
    )

    # Note: Do NOT stub load_catalog_fn; OmniVoice catalog discovery must come from the real disk filesystem!
    settings_server = create_server(
        library_dir=settings_lib,
        port=0,
        service=settings_svc,
        studio_controller=WebStudioController(settings_svc, load_catalog_fn=_forbid("settings_worker_catalog")),
    )
    studio_server = create_server(
        library_dir=studio_lib,
        port=0,
        service=studio_svc,
        studio_controller=WebStudioController(studio_svc, load_catalog_fn=_forbid("studio_worker_catalog")),
    )
    artifact_dir = resolve_artifact_dir(tmp_path)

    browser_cfg = {
        "chromeBin": chrome_bin,
        "settingsBaseUrl": settings_server.url,
        "studioBaseUrl": studio_server.url,
        "studioProjectId": studio_project_dir.name,
        "legacyVoiceId": legacy_voice_id,
        "legacyVoiceLabel": legacy_voice_label,
        "artifactDir": artifact_dir,
        "wavFiles": wav_paths,
    }

    with running_web_server(settings_server), running_web_server(studio_server):
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "omni_preset_check.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=110,
        )
        assert proc.returncode == 0 and "OMNI_PRESET_UI_E2E_OK" in proc.stdout, (
            f"OmniVoice preset UI real-browser E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    # 1. Zero forbidden pipeline, probe, install, worker catalog, or credential mutations.
    assert forbidden_calls == [], f"Unexpected forbidden backend calls: {forbidden_calls}"
    assert secret_writes == [], f"Unexpected credential writes: {secret_writes}"

    # 2. Server 1 (Settings): saved engine stayed 'vieneu'; 'Nam' was edited to 'Nam Moi' (neutral replaced, happy removed, sad added),
    #    and unused 'Binh' was deleted cleanly with zero leftovers.
    assert settings_machine.value("tts/engine") == "vieneu", "Settings add/edit/delete must never mutate saved engine"
    nam_root = settings_lib / "omnivoice-voices"
    nam_entries = [p.name for p in nam_root.iterdir() if not p.name.startswith(".")]
    assert nam_entries == ["Nam Moi"], f"Expected only 'Nam Moi' folder after edit & delete: {nam_entries}"
    _assert_grouped_folder_valid(
        nam_root / "Nam Moi",
        expected_label="Nam Moi",
        expected_language="vi",
        expected_supported_languages=("en", "ja"),
        expected_durations={"neutral": 1.4, "sad": 1.8},
        absent_emotions=("happy", "angry"),
    )

    # 3. Server 2 (Studio): legacy UUID folders preserved untouched alongside new grouped 'Lan' (renamed to 'Lan Moi');
    #    explicit role save persisted Lan assignment with lock=True, and protected delete refused deletion while in use.
    studio_omni_root = studio_lib / "omnivoice-voices"
    assert (studio_omni_root / legacy_voice_id / "reference.wav").is_file()
    for var_id in legacy_variant_ids.values():
        assert (studio_omni_root / var_id / "reference.wav").is_file()
    lan_meta = _assert_grouped_folder_valid(
        studio_omni_root / "Lan Moi",
        expected_label="Lan Moi",
        expected_language="vi",
        expected_supported_languages=("vi", "en", "ja"),
        expected_durations={"neutral": 1.3},
        absent_emotions=("happy", "sad", "angry"),
    )
    with Project(studio_project_dir, create=False) as project:
        assignments = project.voice_assignments(TARGET, "omnivoice")
        assert assignments["narrator"][1] == legacy_voice_id
        hero_entry = next(entry for role, entry in assignments.items() if role.startswith("character:"))
        assert hero_entry[1] == lan_meta["id"], "Explicit role save should persist new Lan voice ID"
        assert hero_entry[2] is True, "Existing lock=True should stay intact after explicit role save"


def test_omni_preset_readiness_transition_and_http_contract(tmp_path: Path) -> None:
    """Verify HTTP GET/POST contract, 0->1 readiness transition, and duplicate/missing-file rejection."""
    lib_dir = tmp_path / "readiness_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    omni_model_dir = _create_fake_omnivoice_model(tmp_path / "omnivoice-model-ready")

    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    machine.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    machine.setValue("quick/model", "ready-model")
    machine.setValue("tts/engine", "omnivoice")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(omni_model_dir))
    machine.setValue("tts/device", "cpu")
    machine.setValue("tts/profiles/omnivoice/python", sys.executable)
    machine.setValue("tts/profiles/omnivoice/model", str(omni_model_dir))
    machine.setValue("tts/profiles/omnivoice/device", "cpu")

    def fake_ffmpeg_probe(timeout: float = 10.0) -> tuple[bool, str, str]:
        del timeout
        return (True, "ffmpeg.exe", "FFmpeg OK")

    svc = WebService(
        lib_dir,
        machine=machine,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)

    with running_web_server(server):
        # 1. Initially 0 voices -> GET returns {voices: [], count: 0}
        st0, _, raw0 = _http_raw(server, "GET", "/api/tts/omnivoice/voices")
        assert st0 == 200
        assert json.loads(raw0) == {"voices": [], "count": 0}

        # 2. Missing required neutral sample -> 400 and no folder written
        bad_body, bad_ct = _build_multipart_body(
            {"name": "ThieuTrungTinh", "supported_languages": '["vi"]'},
            {"happy": ("happy.wav", _build_pcm_wav_bytes(duration_s=1.2), "audio/wav")},
        )
        st_bad, _, raw_bad = _http_raw(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=bad_body,
            headers={"Content-Type": bad_ct, "X-Studio-Locale": "en"},
            auth=True,
        )
        assert st_bad == 400
        assert not (lib_dir / "omnivoice-voices" / "ThieuTrungTinh").exists()
        assert json.loads(raw_bad).get("error")

        # 3. Multi-neutral with explicit capabilities -> 201 public voice metadata, count=1.
        ok_body, ok_ct = _build_multipart_body(
            {"name": "Hoa", "supported_languages": '["vi", "en"]'},
            {
                "neutral": [
                    ("n1.wav", _build_pcm_wav_bytes(duration_s=1.2, freq_hz=210.0), "audio/wav"),
                    ("n2.wav", _build_pcm_wav_bytes(duration_s=1.6, freq_hz=260.0), "audio/wav"),
                ],
            },
        )
        st_ok, _, raw_ok = _http_raw(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=ok_body,
            headers={"Content-Type": ok_ct, "X-Studio-Locale": "vi"},
            auth=True,
        )
        assert st_ok == 201, raw_ok.decode("utf-8", errors="replace")
        created = json.loads(raw_ok)
        assert created["count"] == 1
        assert set(created["voice"].keys()) == {"id", "label", "language", "supported_languages"}
        assert created["voice"]["supported_languages"] == ["vi", "en"]
        assert created["voice"]["label"] == "Hoa"
        assert created["voice"]["language"] == "vi"
        assert "omnivoice-voices" not in raw_ok.decode("utf-8")
        voice_id = str(created["voice"]["id"])

        # 4. GET list & GET detail reflect 2 neutral samples and 0 optional samples; readiness transitions to ready
        st1, _, raw1 = _http_raw(server, "GET", "/api/tts/omnivoice/voices")
        assert st1 == 200
        listed = json.loads(raw1)
        assert listed == {"voices": [created["voice"]], "count": 1}

        st_det, _, raw_det = _http_raw(server, "GET", f"/api/tts/omnivoice/voices/{voice_id}")
        assert st_det == 200, raw_det.decode("utf-8", errors="replace")
        detail_data = json.loads(raw_det)["voice"]
        assert detail_data["id"] == voice_id
        assert detail_data["label"] == "Hoa"
        assert detail_data["supported_languages"] == ["vi", "en"]
        assert detail_data["revision"]
        assert detail_data["samples"] == {"neutral": 2, "happy": 0, "sad": 0, "angry": 0}
        rev1 = str(detail_data["revision"])

        st_status, _, raw_status = _http_raw(server, "GET", "/api/status")
        assert st_status == 200
        status_data = json.loads(raw_status)
        tts_comp = next(c for c in status_data["readiness"]["components"] if c["key"] == "tts")
        assert tts_comp["state"] in {"configured", "verified"}, f"Expected ready TTS after add: {tts_comp}"

        # 5. Duplicate name -> 409 conflict, count remains 1
        st_dup, _, raw_dup = _http_raw(
            server,
            "POST",
            "/api/tts/omnivoice/voices",
            body=ok_body,
            headers={"Content-Type": ok_ct, "X-Studio-Locale": "en"},
            auth=True,
        )
        assert st_dup == 409, raw_dup.decode("utf-8", errors="replace")
        st2, _, raw2 = _http_raw(server, "GET", "/api/tts/omnivoice/voices")
        assert st2 == 200 and json.loads(raw2)["count"] == 1

        # 6. PATCH rename + promote secondary neutral (2) + add happy -> 200 with new revision
        patch_body, patch_ct = _build_multipart_body(
            {"revision": rev1, "name": "Hoa Moi", "primary_neutral": "2"},
            {"happy": ("h.wav", _build_pcm_wav_bytes(duration_s=1.3, freq_hz=310.0), "audio/wav")},
        )
        st_patch, _, raw_patch = _http_raw(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{voice_id}",
            body=patch_body,
            headers={"Content-Type": patch_ct, "X-Studio-Locale": "vi"},
            auth=True,
        )
        assert st_patch == 200, raw_patch.decode("utf-8", errors="replace")
        patched = json.loads(raw_patch)
        assert patched["count"] == 1
        assert patched["voice"]["label"] == "Hoa Moi"
        assert patched["voice"]["supported_languages"] == ["vi", "en"]
        assert patched["voice"]["samples"] == {"neutral": 2, "happy": 1, "sad": 0, "angry": 0}
        rev2 = str(patched["voice"]["revision"])
        assert rev2 != rev1

        # 7. Stale revision on DELETE -> 409 stale_revision
        st_stale, _, raw_stale = _http_raw(
            server,
            "DELETE",
            f"/api/tts/omnivoice/voices/{voice_id}",
            body=json.dumps({"revision": rev1}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Studio-Locale": "en"},
            auth=True,
        )
        assert st_stale == 409, raw_stale.decode("utf-8", errors="replace")
        assert json.loads(raw_stale).get("code") == "stale_revision"

        # 8. PATCH remove optional emotion happy -> 200 with happy=0
        rm_body, rm_ct = _build_multipart_body(
            {"revision": rev2, "remove": "happy", "supported_languages": '["en", "ja"]'}, {}
        )
        st_rm, _, raw_rm = _http_raw(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{voice_id}",
            body=rm_body,
            headers={"Content-Type": rm_ct, "X-Studio-Locale": "vi"},
            auth=True,
        )
        assert st_rm == 200, raw_rm.decode("utf-8", errors="replace")
        removed_happy = json.loads(raw_rm)
        assert removed_happy["voice"]["samples"] == {"neutral": 2, "happy": 0, "sad": 0, "angry": 0}
        assert removed_happy["voice"]["supported_languages"] == ["en", "ja"]
        assert removed_happy["voice"]["id"] == voice_id
        assert removed_happy["voice"]["language"] == "vi"
        rev3 = str(removed_happy["voice"]["revision"])
        for target_language in ("vi", "en", "ja", "fr"):
            st_filtered, _, raw_filtered = _http_raw(
                server, "GET", f"/api/tts/omnivoice/voices?language={target_language}"
            )
            assert st_filtered == 200
            filtered = json.loads(raw_filtered)
            expected_ids = [voice_id] if target_language in {"en", "ja"} else []
            assert [voice["id"] for voice in filtered["voices"]] == expected_ids
            assert filtered["count"] == len(expected_ids)

        _assert_grouped_folder_valid(
            lib_dir / "omnivoice-voices" / "Hoa Moi",
            expected_label="Hoa Moi",
            expected_language="vi",
            expected_supported_languages=("en", "ja"),
            expected_durations={"neutral": 1.6},
            absent_emotions=("happy", "sad", "angry"),
        )

        # 9. Tags-only PATCH needs no samples/name and keeps the stable speaker ID/reference language.
        tags_body, tags_ct = _build_multipart_body(
            {"revision": rev3, "supported_languages": '["ja"]'}, {}
        )
        st_tags, _, raw_tags = _http_raw(
            server,
            "PATCH",
            f"/api/tts/omnivoice/voices/{voice_id}",
            body=tags_body,
            headers={"Content-Type": tags_ct, "X-Studio-Locale": "en"},
            auth=True,
        )
        assert st_tags == 200, raw_tags.decode("utf-8", errors="replace")
        tagged_voice = json.loads(raw_tags)["voice"]
        assert tagged_voice["id"] == voice_id
        assert tagged_voice["label"] == "Hoa Moi"
        assert tagged_voice["language"] == "vi"
        assert tagged_voice["supported_languages"] == ["ja"]
        assert tagged_voice["samples"] == removed_happy["voice"]["samples"]
        assert tagged_voice["revision"] != rev3
        assert json.loads((lib_dir / "omnivoice-voices" / "Hoa Moi" / "voice.json").read_text("utf-8"))[
            "supported_languages"
        ] == ["ja"]

        # 10. Valid DELETE -> 200 {id, count: 0}
        st_del, _, raw_del = _http_raw(
            server,
            "DELETE",
            f"/api/tts/omnivoice/voices/{voice_id}",
            body=json.dumps({"revision": tagged_voice["revision"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Studio-Locale": "vi"},
            auth=True,
        )
        assert st_del == 200, raw_del.decode("utf-8", errors="replace")
        assert json.loads(raw_del) == {"id": voice_id, "count": 0}
        assert not (lib_dir / "omnivoice-voices" / "Hoa Moi").exists()
