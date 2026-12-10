"""Release and real-browser CDP E2E tests for Settings voice library preload,
3-engine browsing, explicit user-initiated preview, read-only TTS check, and
Add Voice format alignment.
"""

from __future__ import annotations

from http.client import HTTPConnection
import io
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any
import wave

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice
from story_audiobook.speech.omni_presets import create_omni_preset
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.config import WEB_SETTINGS_FILENAME, JsonMachineSettings
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    build_silent_mp3_bytes,
    require_browser_prereqs,
    run_node_cdp_script,
    running_web_server,
)


def _build_pcm_wav_bytes(
    *,
    duration_s: float = 1.4,
    sample_rate: int = 16_000,
    freq_hz: float = 260.0,
) -> bytes:
    """Build a valid, decodable 16-bit mono PCM WAV clip."""
    num_frames = max(1, int(round(duration_s * sample_rate)))
    amplitude = 7_500
    frames = bytearray(num_frames * 2)
    two_pi_f = 2.0 * math.pi * freq_hz / float(sample_rate)
    for idx in range(num_frames):
        sample = int(amplitude * math.sin(two_pi_f * idx))
        struct.pack_into("<h", frames, idx * 2, sample)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _create_fake_vieneu_model(model_dir: Path, *, voice_count: int = 36) -> Path:
    """Create a VieNeu snapshot directory with a realistic 36-voice v3 turbo manifest."""
    model_dir.mkdir(parents=True, exist_ok=True)
    presets: dict[str, dict[str, Any]] = {}
    for idx in range(1, voice_count + 1):
        vid = f"VieVoice_{idx:02d}"
        entry: dict[str, Any] = {
            "description": f"Giọng đọc mẫu số {idx:02d}",
        }
        if idx <= 3:
            entry["featured"] = idx
        presets[vid] = entry
    (model_dir / "voices_v3_turbo.json").write_text(
        json.dumps({"presets": presets}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return model_dir


def _create_fake_kokoro_model(model_dir: Path) -> Path:
    """Create a Kokoro model directory with 3 discoverable voices/*.pt entries."""
    voices_dir = model_dir / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    for stem in ("af_heart", "am_michael", "bf_emma"):
        (voices_dir / f"{stem}.pt").write_bytes(b"fake-kokoro-voice-tensor")
    return model_dir


def _create_fake_omnivoice_model(model_dir: Path) -> Path:
    """Create a minimal OmniVoice model folder with required marker files."""
    for rel in (
        "config.json",
        "model.safetensors",
        "tokenizer.json",
        "tokenizer_config.json",
        "audio_tokenizer/config.json",
        "audio_tokenizer/model.safetensors",
        "audio_tokenizer/preprocessor_config.json",
    ):
        target = model_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"{}" if target.suffix == ".json" else b"fake-omni-weight")
    return model_dir


def _seed_grouped_omni_voice(omni_voice_dir: Path, staging_dir: Path, label: str = "Minh Anh") -> str:
    """Seed one valid grouped OmniVoice preset with 4 real WAV emotion files."""
    omni_voice_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)
    samples: dict[str, Path] = {}
    for idx, emotion in enumerate(("neutral", "happy", "sad", "angry")):
        wav_path = staging_dir / f"{label}-{emotion}.wav"
        wav_path.write_bytes(_build_pcm_wav_bytes(duration_s=1.3 + idx * 0.15, freq_hz=220.0 + idx * 45.0))
        samples[emotion] = wav_path
    created_id = create_omni_preset(omni_voice_dir, label, samples, language="vi")
    return created_id


def _http_raw(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    auth: bool = False,
    locale: str = "vi",
) -> tuple[int, dict[str, str], bytes]:
    headers: dict[str, str] = {
        "Host": f"127.0.0.1:{server.server_port}",
        "X-Studio-Locale": locale,
    }
    if auth:
        headers["X-CSRF-Token"] = server.csrf_token
        headers["Origin"] = server.url
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=15)
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _seed_project_with_chapter_audio(lib_dir: Path, tmp_path: Path) -> Path:
    """Create a disposable project with one chapter that already has a playable MP3."""
    text = "Chapter one begins with a calm morning breeze."
    src_file = tmp_path / "player-preserve-book.txt"
    src_file.write_text(text, encoding="utf-8")
    project_dir = lib_dir / "bo-player-preserve"
    with Project(project_dir, create=True) as project:
        project.set_setting("project_title", "Truyện Giữ Trình Phát")
        project.import_book(
            src_file,
            [DraftChapter("Chương 1 — Khởi đầu", text, True)],
        )
        chapters = project.chapters()
        ch_id = chapters[0].id
        with project.script_transaction():
            project.apply_analysis(
                ch_id,
                0,
                len(text),
                [AnalysisSpan(0, len(text), "narrator", "")],
                [],
                {},
            )
            sp = project.spans(ch_id)[0]
            project.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (sp.id,),
            )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch_id, "analyze", "", "done"),
            )
            project.save_generated(ch_id, TARGET, {sp.id: "Chương một mở đầu với làn gió sớm dịu nhẹ."})
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch_id, "translate", TARGET, "done"),
            )
        audio_path = project.audio_path(ch_id, TARGET)
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes(build_silent_mp3_bytes(115))
        with project.script_transaction():
            project.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
                (ch_id, TARGET, "fp-preserve", 1),
            )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch_id, "audio", TARGET, "done"),
            )
    return project_dir


def test_settings_voice_markup_and_source_alignment() -> None:
    """Static markup and React frontend sources follow strict no-speculative-audio, single-count, and format alignment rules."""
    repo_root = Path(__file__).resolve().parents[1]
    features_src_dir = repo_root / "frontend" / "src" / "features"
    html_text = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    bundle_text = (WEB_ASSETS_DIR / "studio-react.js").read_text(encoding="utf-8")
    feature_source_files = sorted(
        p for p in features_src_dir.rglob("*") if p.is_file() and p.suffix in {".js", ".jsx"}
    )
    assert feature_source_files, f"Expected frontend feature source files under {features_src_dir}"
    studio_source_text = "\n".join(p.read_text(encoding="utf-8") for p in feature_source_files)

    # Unified voice library block with zero static <audio> tags inside it
    block_start = html_text.index('id="settings-voice-library-block"')
    block_end = html_text.index('<div class="ffmpeg-block">', block_start)
    voice_block_html = html_text[block_start:block_end]
    assert "<audio" not in voice_block_html.lower(), "No speculative <audio> tags allowed in Settings voice library HTML"
    assert 'id="settings-voice-library-list"' in voice_block_html
    assert 'id="settings-voice-preview-btn"' in voice_block_html
    assert 'id="settings-omni-add-voice-btn"' in voice_block_html
    assert 'id="settings-omni-voices-block"' in voice_block_html

    # File pickers aligned with WAV, MP3, M4A, FLAC, OGG
    for ext in (".wav", ".mp3", ".m4a", ".flac", ".ogg"):
        assert ext in html_text, f"Missing {ext} in OmniVoice add-voice picker markup"

    # Legacy expensive probe endpoint & redundant GET /api/tts/omnivoice/voices must not be called by React studio modules or bundle
    for label, text in (("frontend/src/features/**/*.{js,jsx}", studio_source_text), ("studio-react.js", bundle_text)):
        assert '"/api/settings/probe/tts"' not in text, (
            f"Settings TTS check must not hit legacy POST /api/settings/probe/tts ({label})"
        )
        assert 'apiRequest("/api/tts/omnivoice/voices")' not in text, (
            f"Replace redundant GET /api/tts/omnivoice/voices with common /api/tts/voices ({label})"
        )
        assert '"/api/tts/voices/preview"' in text, f"Expected /api/tts/voices/preview in {label}"


def test_settings_voice_catalog_and_preview_http_contract(tmp_path: Path) -> None:
    """Verify GET /api/tts/voices (all 3 engines) and POST /api/tts/voices/preview with strict worker counters."""
    lib_dir = tmp_path / "http_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    hf_cache = tmp_path / "hf_cache"
    hf_cache.mkdir(parents=True, exist_ok=True)
    vieneu_dir = _create_fake_vieneu_model(tmp_path / "vieneu_model", voice_count=36)
    kokoro_dir = _create_fake_kokoro_model(tmp_path / "kokoro_model")
    omni_dir = _create_fake_omnivoice_model(tmp_path / "omni_model")
    omni_voice_id = _seed_grouped_omni_voice(lib_dir / "omnivoice-voices", tmp_path / "staging_http", label="Lan")

    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    machine.setValue("tts/engine", "vieneu")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(vieneu_dir))
    machine.setValue("tts/hf_cache", str(hf_cache))
    machine.setValue("tts/profiles/vieneu/python", sys.executable)
    machine.setValue("tts/profiles/vieneu/model", str(vieneu_dir))
    machine.setValue("tts/profiles/vieneu/hf_cache", str(hf_cache))
    machine.setValue("tts/profiles/kokoro/python", sys.executable)
    machine.setValue("tts/profiles/kokoro/model", str(kokoro_dir))
    machine.setValue("tts/profiles/omnivoice/python", sys.executable)
    machine.setValue("tts/profiles/omnivoice/model", str(omni_dir))

    probe_calls: list[str] = []
    catalog_worker_calls: list[str] = []
    synth_calls: list[tuple[str, str]] = []

    def fail_if_probed(cfg: TtsConfig, **_kwargs: Any) -> Any:
        probe_calls.append(cfg.engine)
        raise AssertionError("Legacy TTS probe must not run")

    def fail_if_catalog_worker(cfg: TtsConfig, _lang: str | None) -> list[Voice]:
        catalog_worker_calls.append(cfg.engine)
        raise AssertionError("Catalog worker must not spawn for GET /api/tts/voices")

    def fake_synth(cfg: TtsConfig, voice_id: str, language: str, text: str) -> tuple[bytes, str]:
        del language, text
        synth_calls.append((cfg.engine, voice_id))
        return (_build_pcm_wav_bytes(duration_s=1.2, freq_hz=330.0), "audio/wav")

    svc = WebService(
        lib_dir,
        machine=machine,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        installed_tts_fn=lambda _engine: {},
        tts_probe_fn=fail_if_probed,
    )
    ctrl = WebStudioController(
        svc,
        load_catalog_fn=fail_if_catalog_worker,
        synthesize_preview_fn=fake_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=ctrl)

    with running_web_server(server):
        # 1. Default GET /api/tts/voices -> saved active engine (vieneu, 36 voices), 0 worker/synth calls
        st, _, raw = _http_raw(server, "GET", "/api/tts/voices")
        assert st == 200
        data_default = json.loads(raw)
        assert data_default["engine"] == "vieneu"
        assert data_default["count"] == 36
        assert len(data_default["voices"]) == 36
        assert set(data_default["voices"][0].keys()) == {"id", "label", "language"}

        # 2. Explicit GET for kokoro & omnivoice
        st_k, _, raw_k = _http_raw(server, "GET", "/api/tts/voices?engine=kokoro")
        assert st_k == 200
        data_k = json.loads(raw_k)
        assert data_k["engine"] == "kokoro"
        assert data_k["count"] == 3

        st_o, _, raw_o = _http_raw(server, "GET", "/api/tts/voices?engine=omnivoice")
        assert st_o == 200
        data_o = json.loads(raw_o)
        assert data_o["engine"] == "omnivoice"
        assert data_o["count"] == 1
        assert data_o["voices"][0]["id"] == omni_voice_id
        assert data_o["voices"][0]["label"] == "Lan"
        assert "omnivoice-voices" not in raw_o.decode("utf-8")

        assert probe_calls == []
        assert catalog_worker_calls == []
        assert synth_calls == []

        # 3. OmniVoice preview streams trusted local reference WAV without synthesis (0 synth_calls!)
        st_op, _, raw_op = _http_raw(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "omnivoice", "voice_id": omni_voice_id},
            auth=True,
        )
        assert st_op == 200, raw_op.decode("utf-8", errors="replace")
        op_json = json.loads(raw_op)
        assert op_json["source"] == "catalog_preview"
        assert op_json["audio_url"].startswith("/api/tts/voices/preview/")
        assert synth_calls == []

        st_oa, hdrs_oa, raw_oa = _http_raw(server, "GET", op_json["audio_url"])
        assert st_oa == 200
        assert raw_oa.startswith(b"RIFF")
        assert "media-src 'self'" in hdrs_oa.get("content-security-policy", "")

        # 4. VieNeu preview synthesizes on explicit POST and serves playable WAV
        first_vie_id = data_default["voices"][0]["id"]
        st_vp, _, raw_vp = _http_raw(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "vieneu", "voice_id": first_vie_id},
            auth=True,
        )
        assert st_vp == 200, raw_vp.decode("utf-8", errors="replace")
        vp_json = json.loads(raw_vp)
        assert vp_json["source"] == "synthesized"
        assert vp_json["audio_url"].startswith("/api/tts/voices/preview/")
        assert synth_calls == [("vieneu", first_vie_id)]

        st_va, _, raw_va = _http_raw(server, "GET", vp_json["audio_url"])
        assert st_va == 200
        assert raw_va.startswith(b"RIFF")

        # Saved engine never mutated
        assert machine.value("tts/engine") == "vieneu"


def test_settings_voice_preload_and_preview_e2e(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP E2E test covering boot preload, 3-engine browsing, explicit preview, and player preservation."""
    node_bin, chrome_bin = require_browser_prereqs()

    # --- Server A: No project, saved active engine = vieneu (36 voices), kokoro (3), omnivoice (1) ---
    lib_a = tmp_path / "e2e_lib_a"
    lib_a.mkdir(parents=True, exist_ok=True)
    hf_cache_a = tmp_path / "e2e_hf_a"
    hf_cache_a.mkdir(parents=True, exist_ok=True)
    vieneu_a = _create_fake_vieneu_model(tmp_path / "e2e_vieneu_a", voice_count=36)
    kokoro_a = _create_fake_kokoro_model(tmp_path / "e2e_kokoro_a")
    omni_a = _create_fake_omnivoice_model(tmp_path / "e2e_omni_a")
    _seed_grouped_omni_voice(lib_a / "omnivoice-voices", tmp_path / "e2e_staging_a", label="Minh Anh")

    machine_a = JsonMachineSettings(lib_a / WEB_SETTINGS_FILENAME)
    machine_a.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    machine_a.setValue("quick/model", "test-model")
    machine_a.setValue("tts/engine", "vieneu")
    machine_a.setValue("tts/python", sys.executable)
    machine_a.setValue("tts/model", str(vieneu_a))
    machine_a.setValue("tts/hf_cache", str(hf_cache_a))
    machine_a.setValue("tts/profiles/vieneu/python", sys.executable)
    machine_a.setValue("tts/profiles/vieneu/model", str(vieneu_a))
    machine_a.setValue("tts/profiles/vieneu/hf_cache", str(hf_cache_a))
    machine_a.setValue("tts/profiles/kokoro/python", sys.executable)
    machine_a.setValue("tts/profiles/kokoro/model", str(kokoro_a))
    machine_a.setValue("tts/profiles/omnivoice/python", sys.executable)
    machine_a.setValue("tts/profiles/omnivoice/model", str(omni_a))

    probe_calls_a: list[str] = []
    catalog_worker_calls_a: list[str] = []
    synth_calls_a: list[tuple[str, str]] = []

    def count_probe_a(cfg: TtsConfig, **_kwargs: Any) -> Any:
        probe_calls_a.append(cfg.engine)
        raise AssertionError("Legacy POST /api/settings/probe/tts must not be invoked by UI")

    def count_catalog_worker_a(cfg: TtsConfig, _lang: str | None) -> list[Voice]:
        catalog_worker_calls_a.append(cfg.engine)
        raise AssertionError("Catalog worker must not spawn during Settings voice preload/browsing")

    def count_synth_a(cfg: TtsConfig, voice_id: str, language: str, text: str) -> tuple[bytes, str]:
        del language, text
        synth_calls_a.append((cfg.engine, voice_id))
        return (_build_pcm_wav_bytes(duration_s=1.3, freq_hz=310.0), "audio/wav")

    svc_a = WebService(
        lib_a,
        machine=machine_a,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        tts_probe_fn=count_probe_a,
    )
    ctrl_a = WebStudioController(
        svc_a,
        load_catalog_fn=count_catalog_worker_a,
        synthesize_preview_fn=count_synth_a,
    )
    server_a = create_server(library_dir=lib_a, port=0, service=svc_a, studio_controller=ctrl_a)

    # --- Server B: Project with chapter MP3 + empty OmniVoice ---
    lib_b = tmp_path / "e2e_lib_b"
    lib_b.mkdir(parents=True, exist_ok=True)
    omni_b = _create_fake_omnivoice_model(tmp_path / "e2e_omni_b")
    _seed_project_with_chapter_audio(lib_b, tmp_path)

    machine_b = JsonMachineSettings(lib_b / WEB_SETTINGS_FILENAME)
    machine_b.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    machine_b.setValue("quick/model", "test-model")
    machine_b.setValue("tts/engine", "omnivoice")
    machine_b.setValue("tts/python", sys.executable)
    machine_b.setValue("tts/model", str(omni_b))
    machine_b.setValue("tts/profiles/omnivoice/python", sys.executable)
    machine_b.setValue("tts/profiles/omnivoice/model", str(omni_b))

    synth_calls_b: list[tuple[str, str]] = []

    def count_synth_b(cfg: TtsConfig, voice_id: str, language: str, text: str) -> tuple[bytes, str]:
        del language, text
        synth_calls_b.append((cfg.engine, voice_id))
        return (_build_pcm_wav_bytes(duration_s=1.1, freq_hz=280.0), "audio/wav")

    svc_b = WebService(
        lib_b,
        machine=machine_b,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
    )
    ctrl_b = WebStudioController(svc_b, synthesize_preview_fn=count_synth_b)
    server_b = create_server(library_dir=lib_b, port=0, service=svc_b, studio_controller=ctrl_b)

    with running_web_server(server_a), running_web_server(server_b):
        payload = {
            "chromeBin": chrome_bin,
            "serverAUrl": server_a.url,
            "serverBUrl": server_b.url,
            "expectedVieNeuCount": 36,
            "expectedKokoroCount": 3,
        }
        res = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "settings_voice_preload_check.mjs",
            [json.dumps(payload)],
            timeout=120,
        )
        assert "SETTINGS_VOICE_PRELOAD_E2E_OK" in res.stdout, (
            f"Unexpected E2E stdout:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        )

    # Strict server-side verification: 0 probes, 0 catalog workers, ONLY 1 intentional synthesized preview!
    assert probe_calls_a == [], f"Legacy TTS probe must never run: {probe_calls_a}"
    assert catalog_worker_calls_a == [], f"Catalog worker must never spawn: {catalog_worker_calls_a}"
    assert len(synth_calls_a) == 1, f"Expected exactly 1 intentional VieNeu preview synthesis, got: {synth_calls_a}"
    assert synth_calls_a[0][0] == "vieneu"
    assert synth_calls_b == [], f"Empty OmniVoice browse must emit 0 preview synthesis calls: {synth_calls_b}"
    assert machine_a.value("tts/engine") == "vieneu", "Saved active engine must remain unchanged"
    assert machine_b.value("tts/engine") == "omnivoice", "Saved active engine on Server B must remain unchanged"
