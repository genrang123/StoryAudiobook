"""Focused backend tests for cold metadata-only voice discovery and global voice preview."""

from __future__ import annotations

import http.client
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import threading
from typing import Any
import wave

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import local_tts
from story_audiobook.speech.local_tts import (
    TtsConfig,
    Voice,
    discover_voice_catalog,
    fast_voice_catalog,
    model_identity,
    save_cached_voices,
)
from story_audiobook.speech.omni_presets import create_omni_preset
from story_audiobook.web.http_server import WebServer, create_server
from story_audiobook.web.omni_upload import resolve_fast_voice_catalog
from story_audiobook.web.service import WebService
from story_audiobook.web.studio import WebStudioController


class _FakeMachine:
    """In-memory MachineSettings avoiding real registry or user files."""

    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._values: dict[str, str] = dict(initial or {})

    def value(self, key: str, defaultValue: Any = None, /) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str, /) -> bool:
        return key in self._values

    def setValue(self, key: str, value: Any, /) -> None:
        self._values[key] = "" if value is None else str(value)

    def set_many(self, updates: dict[str, Any], *, removals: tuple[str, ...] = ()) -> None:
        for key in removals:
            self._values.pop(key, None)
        for key, value in updates.items():
            self._values[key] = "" if value is None else str(value)

    def snapshot(self) -> dict[str, str]:
        return dict(self._values)


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _pb_field(number: int, payload: bytes) -> bytes:
    return _varint((number << 3) | 2) + _varint(len(payload)) + payload


def _onnx_model_bytes(entries: dict[str, str]) -> bytes:
    body = b"".join(_pb_field(14, _pb_field(1, k.encode()) + _pb_field(2, v.encode())) for k, v in entries.items())
    return _pb_field(1, _varint(7)) + _pb_field(7, b"opaque-onnx-graph-bytes") + body


def _tone_wav_bytes(freq_hz: float = 440.0, *, duration_s: float = 1.2, sample_rate: int = 16_000) -> bytes:
    n_samples = int(duration_s * sample_rate)
    frames = bytearray()
    for i in range(n_samples):
        sample = int(12000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        frames.extend(struct.pack("<h", sample))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _create_desktop_vieneu_fixture(root: Path, *, with_model_override: bool = False) -> dict[str, str]:
    """Create the exact desktop VieNeu v3 Turbo layout:

    - <root>/venv/Scripts/python.exe
    - <root>/venv/Lib/site-packages/vieneu/assets/voices_v3_turbo.json
    - <root>/model/{config.json,denoiser.onnx,speaker_encoder.onnx,update/config.json}
    - <root>/hf_cache/
    """
    venv_dir = root / "venv"
    py_exe = venv_dir / "Scripts" / "python.exe"
    py_exe.parent.mkdir(parents=True, exist_ok=True)
    py_exe.write_bytes(b"fake-python")

    assets_dir = venv_dir / "Lib" / "site-packages" / "vieneu" / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    builtin_manifest = {
        "default_voice": "Adam bựa",
        "presets": {
            "Vĩnh": {"description": "Nam · Miền Nam", "gender": "male"},
            "Trúc Ly": {"description": "Nữ · Bắc · Tự nhiên", "featured": 2, "gender": "female"},
            "Adam bựa": {"description": "Nam · Bắc · Tự nhiên", "featured": 1, "gender": "male"},
        },
    }
    (assets_dir / "voices_v3_turbo.json").write_text(
        json.dumps(builtin_manifest, ensure_ascii=False),
        encoding="utf-8",
    )

    model_dir = root / "model"
    (model_dir / "update").mkdir(parents=True, exist_ok=True)
    (model_dir / "config.json").write_text('{"arch":"v3turbo"}', encoding="utf-8")
    (model_dir / "denoiser.onnx").write_bytes(b"denoiser-stub")
    (model_dir / "speaker_encoder.onnx").write_bytes(b"speaker-stub")
    (model_dir / "update" / "config.json").write_text("{}", encoding="utf-8")

    if with_model_override:
        (model_dir / "voices_v3_turbo.json").write_text(
            json.dumps(
                {
                    "default_voice": "Cường",
                    "presets": {
                        "Cường": {
                            "description": "Nam · Miền Bắc · Tự nhiên",
                            "gender": "male",
                            "speaker_emb": [0.1, 0.2],
                        }
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    hf_cache = root / "hf_cache"
    hf_cache.mkdir(parents=True, exist_ok=True)
    return {
        "python": str(py_exe),
        "model": str(model_dir),
        "device": "cpu",
        "hf_cache": str(hf_cache),
    }


def _create_kokoro_onnx_fixture(root: Path, *, via_voices_json: bool = False) -> dict[str, str]:
    py_exe = root / "kokoro-py" / "python.exe"
    py_exe.parent.mkdir(parents=True, exist_ok=True)
    py_exe.write_bytes(b"fake-python")

    model_dir = root / "kokoro-onnx"
    model_dir.mkdir(parents=True, exist_ok=True)
    if via_voices_json:
        (model_dir / "model.onnx").write_bytes(_onnx_model_bytes({"model_type": "kokoro"}))
        (model_dir / "voices.json").write_text(
            json.dumps({"zf_xiaobei": 1, "af_heart": 0, "bf_emma": 2}),
            encoding="utf-8",
        )
    else:
        (model_dir / "model.onnx").write_bytes(
            _onnx_model_bytes(
                {
                    "speaker_names": "af_heart,bf_emma,zf_xiaobei,jf_alpha",
                    "n_speakers": "4",
                }
            )
        )
    (model_dir / "voices.bin").write_bytes(b"bin")
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    (model_dir / "lexicon-us-en.txt").write_text("hello h\n", encoding="utf-8")
    (model_dir / "lexicon-zh.txt").write_text("ni n\n", encoding="utf-8")
    return {
        "python": str(py_exe),
        "model": str(model_dir),
        "device": "cpu",
        "hf_cache": "",
    }


def _create_kokoro_native_fixture(root: Path) -> dict[str, str]:
    py_exe = root / "kokoro-native-py" / "python.exe"
    py_exe.parent.mkdir(parents=True, exist_ok=True)
    py_exe.write_bytes(b"fake-python")

    model_dir = root / "kokoro-native"
    voices_dir = model_dir / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    (model_dir / "kokoro-v1_0.pth").write_bytes(b"not-a-real-torch-file")
    for stem in ("af_heart", "bf_emma", "zm_yunxi"):
        (voices_dir / f"{stem}.pt").write_bytes(b"unloaded-pt-stub")
    return {
        "python": str(py_exe),
        "model": str(model_dir),
        "device": "cpu",
        "hf_cache": "",
    }


def _create_omni_presets_fixture(voice_dir: Path, tmp_path: Path) -> tuple[str, str, Path]:
    """Create one grouped preset + one legacy UUID base + emotion variant in voice_dir."""
    staging = tmp_path / "omni-staging"
    staging.mkdir(parents=True, exist_ok=True)
    sample_wavs: dict[str, Path] = {}
    for idx, emo in enumerate(("neutral", "happy", "sad", "angry")):
        wav_path = staging / f"{emo}.wav"
        wav_path.write_bytes(_tone_wav_bytes(330.0 + idx * 45.0))
        sample_wavs[emo] = wav_path
    grouped_id = create_omni_preset(voice_dir, "Minh Anh", sample_wavs, language="vi")
    grouped_preview = voice_dir / "Minh Anh" / "neutral.wav"

    legacy_id = "a" * 32
    legacy_dir = voice_dir / legacy_id
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_wav = legacy_dir / "reference.wav"
    legacy_wav.write_bytes(_tone_wav_bytes(520.0))
    (legacy_dir / "voice.json").write_text(
        json.dumps({"label": "Legacy En", "language": "en-us", "text": "Hello from legacy."}),
        encoding="utf-8",
    )
    variant_id = "b" * 32
    variant_dir = voice_dir / variant_id
    variant_dir.mkdir(parents=True, exist_ok=True)
    (variant_dir / "reference.wav").write_bytes(_tone_wav_bytes(600.0))
    (variant_dir / "voice.json").write_text(
        json.dumps(
            {
                "label": "Legacy En",
                "language": "en-us",
                "text": "Happy legacy.",
                "base_voice_id": legacy_id,
                "emotion": "happy",
            }
        ),
        encoding="utf-8",
    )
    return grouped_id, legacy_id, grouped_preview


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return thread


def _stop_server(server: WebServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5.0)


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    auth: bool = False,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        req_headers: dict[str, str] = {}
        payload: bytes | None = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
            req_headers["Content-Length"] = str(len(payload))
        if auth:
            req_headers["Origin"] = server.url
            req_headers["X-CSRF-Token"] = server.csrf_token
        if headers:
            req_headers.update(headers)
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


def _forbid_runtime_start(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("TTS worker/runtime subprocess must NOT start during metadata discovery")

    monkeypatch.setattr(local_tts, "TtsSession", _boom)
    monkeypatch.setattr("story_audiobook.web.studio.TtsSession", _boom)
    monkeypatch.setattr(subprocess, "Popen", _boom)


# ---------------------------------------------------------------------------
# 1. Cold metadata discovery for all 3 engines (zero worker/model/network)
# ---------------------------------------------------------------------------


def test_cold_metadata_discovery_for_all_three_engines_without_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    # 1) VieNeu v3 Turbo desktop layout: voices_v3_turbo.json ONLY in venv/Lib/site-packages/vieneu/assets/
    vieneu_prof = _create_desktop_vieneu_fixture(tmp_path / "vieneu-desktop", with_model_override=False)
    vieneu_cfg = TtsConfig(
        engine="vieneu",
        python=Path(vieneu_prof["python"]),
        model=Path(vieneu_prof["model"]),
        device="cpu",
        hf_cache=Path(vieneu_prof["hf_cache"]),
    )
    vieneu_voices = fast_voice_catalog(vieneu_cfg, "vi", cache_path=tmp_path / "cold-cache.json")
    assert vieneu_voices is not None
    assert [v.id for v in vieneu_voices] == ["Adam bựa", "Trúc Ly", "Vĩnh"]
    assert vieneu_voices[0].label == "⭐ Adam bựa — Nam · Bắc · Tự nhiên"
    assert vieneu_voices[1].label == "⭐ Trúc Ly — Nữ · Bắc · Tự nhiên"
    assert vieneu_voices[2].label == "Vĩnh — Nam · Miền Nam"
    assert all(v.language == "vi" for v in vieneu_voices)

    # VieNeu with model-level voices_v3_turbo.json fine-tune override merged on top
    vieneu_ft = _create_desktop_vieneu_fixture(tmp_path / "vieneu-ft", with_model_override=True)
    ft_voices = discover_voice_catalog(
        "vieneu",
        python=Path(vieneu_ft["python"]),
        model=Path(vieneu_ft["model"]),
    )
    assert ft_voices is not None
    assert [v.id for v in ft_voices] == ["Adam bựa", "Trúc Ly", "Vĩnh", "Cường"]

    # 2) Kokoro ONNX metadata_props (lexicons filter out jf_alpha, keeping en-US, en-GB, zh)
    kokoro_onnx = _create_kokoro_onnx_fixture(tmp_path / "kokoro-meta", via_voices_json=False)
    k_onnx_cfg = TtsConfig(engine="kokoro", python=Path(kokoro_onnx["python"]), model=Path(kokoro_onnx["model"]))
    k_all = fast_voice_catalog(k_onnx_cfg, None, cache_path=tmp_path / "cold-cache.json")
    assert k_all is not None
    assert [(v.id, v.language) for v in k_all] == [
        ("af_heart", "en-US"),
        ("bf_emma", "en-GB"),
        ("zf_xiaobei", "zh"),
    ]
    k_en = fast_voice_catalog(k_onnx_cfg, "en", cache_path=tmp_path / "cold-cache.json")
    assert k_en is not None and [v.id for v in k_en] == ["af_heart", "bf_emma"]

    # Kokoro ONNX via voices.json fallback
    kokoro_json = _create_kokoro_onnx_fixture(tmp_path / "kokoro-json", via_voices_json=True)
    k_json_voices = discover_voice_catalog("kokoro", model=Path(kokoro_json["model"]))
    assert k_json_voices is not None
    assert [v.id for v in k_json_voices] == ["af_heart", "zf_xiaobei", "bf_emma"]

    # Kokoro native voices/*.pt speaker filenames (without torch / .pth loading)
    kokoro_native = _create_kokoro_native_fixture(tmp_path / "kokoro-native")
    k_native_cfg = TtsConfig(
        engine="kokoro",
        python=Path(kokoro_native["python"]),
        model=Path(kokoro_native["model"]),
    )
    k_native = fast_voice_catalog(k_native_cfg, None, cache_path=tmp_path / "cold-cache.json")
    assert k_native is not None
    assert [(v.id, v.language) for v in k_native] == [
        ("af_heart", "en-US"),
        ("bf_emma", "en-GB"),
        ("zm_yunxi", "zh"),
    ]

    # 3) OmniVoice grouped + legacy reader works with absent model, and empty scan NEVER resurrects deleted voices
    omni_voice_dir = tmp_path / "omni-voices"
    grouped_id, legacy_id, _ = _create_omni_presets_fixture(omni_voice_dir, tmp_path)
    omni_discovered = discover_voice_catalog("omnivoice", voice_dir=omni_voice_dir)
    assert omni_discovered is not None
    base_ids = [v.id for v in omni_discovered if not v.base_voice_id and not v.emotion]
    assert base_ids == [grouped_id, legacy_id]

    omni_model = tmp_path / "omni-model"
    omni_model.mkdir()
    (omni_model / "config.json").write_text("{}", encoding="utf-8")
    omni_cfg = TtsConfig(
        engine="omnivoice",
        python=Path(sys.executable),
        model=omni_model,
        voice_dir=omni_voice_dir,
    )
    cache_path = tmp_path / "omni-cache.json"
    save_cached_voices(cache_path, omni_cfg, "vi", [v for v in omni_discovered if v.language == "vi"])
    # Delete ALL OmniVoice folders on disk -> authoritative empty scan must NOT resurrect cached voices
    shutil.rmtree(omni_voice_dir)
    omni_voice_dir.mkdir()
    assert fast_voice_catalog(omni_cfg, "vi", cache_path=cache_path) == []
    assert resolve_fast_voice_catalog(omni_cfg, "vi", cache_path=cache_path) == []


# ---------------------------------------------------------------------------
# 2. HTTP GET /api/tts/voices + project refresh + cache fallback + zero writes
# ---------------------------------------------------------------------------


def test_http_get_voices_and_project_refresh_never_start_runtime_or_write_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    lib_dir = tmp_path / "lib"
    vieneu_prof = _create_desktop_vieneu_fixture(tmp_path / "vieneu")
    kokoro_prof = _create_kokoro_onnx_fixture(tmp_path / "kokoro")

    initial_settings = {
        "tts/engine": "vieneu",
        "tts/python": vieneu_prof["python"],
        "tts/model": vieneu_prof["model"],
        "tts/device": "cpu",
        "tts/hf_cache": vieneu_prof["hf_cache"],
        "tts/profiles/vieneu/python": vieneu_prof["python"],
        "tts/profiles/vieneu/model": vieneu_prof["model"],
        "tts/profiles/vieneu/device": "cpu",
        "tts/profiles/vieneu/hf_cache": vieneu_prof["hf_cache"],
        "tts/profiles/kokoro/python": kokoro_prof["python"],
        "tts/profiles/kokoro/model": kokoro_prof["model"],
        "tts/profiles/kokoro/device": "cpu",
    }
    machine = _FakeMachine(initial_settings)

    # Create OmniVoice presets with NO OmniVoice model configured!
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _: "ffmpeg",
    )
    grouped_id, legacy_id, _ = _create_omni_presets_fixture(svc.omni_voice_dir, tmp_path)

    # Also create a Vietnamese project so we can test GET /voices and POST /voices/catalog/refresh
    proj_dir = lib_dir / "lazy-book"
    src = tmp_path / "book.txt"
    src.write_text("Xin chào thế giới.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Lazy Book")
        proj.append_volume(src, [DraftChapter("Ch 1", "Xin chào thế giới.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len("Xin chào thế giới."), [AnalysisSpan(0, len("Xin chào thế giới."), "narrator", "")], [], {})

    # Default WebStudioController (uses _default_catalog_loader — NO injected catalog loader!)
    controller = WebStudioController(svc)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # Repeated engine switches / Settings queries -> all 3 engines work cold with zero runtime start!
        for _ in range(2):
            st_v, hdrs_v, raw_v = _http(server, "GET", "/api/tts/voices?engine=vieneu")
            assert st_v == 200
            assert "media-src 'self'" in hdrs_v["content-security-policy"]
            body_v = json.loads(raw_v.decode("utf-8"))
            assert body_v["engine"] == "vieneu"
            assert body_v["count"] == 3
            assert [v["id"] for v in body_v["voices"]] == ["Adam bựa", "Trúc Ly", "Vĩnh"]
            assert all(set(v.keys()) == {"id", "label", "language"} for v in body_v["voices"])

            # Settings Kokoro returns ALL languages (en-US, en-GB, zh), while ?language=zh filters
            st_k, _, raw_k = _http(server, "GET", "/api/tts/voices?engine=kokoro")
            assert st_k == 200
            body_k = json.loads(raw_k.decode("utf-8"))
            assert body_k["engine"] == "kokoro"
            assert body_k["count"] == 3
            assert {(v["id"], v["language"]) for v in body_k["voices"]} == {
                ("af_heart", "en-US"),
                ("bf_emma", "en-GB"),
                ("zf_xiaobei", "zh"),
            }
            st_kz, _, raw_kz = _http(server, "GET", "/api/tts/voices?engine=kokoro&language=zh")
            assert st_kz == 200
            assert json.loads(raw_kz.decode("utf-8"))["voices"] == [
                {"id": "zf_xiaobei", "label": "Xiaobei (Mandarin Chinese, Female)", "language": "zh"}
            ]

            # OmniVoice works with absent model, returns ALL languages (vi + en-us), zero local paths leaked
            st_o, _, raw_o = _http(server, "GET", "/api/tts/voices?engine=omnivoice")
            assert st_o == 200
            text_o = raw_o.decode("utf-8")
            assert str(lib_dir) not in text_o
            assert "neutral.wav" not in text_o
            body_o = json.loads(text_o)
            assert body_o["engine"] == "omnivoice"
            assert body_o["count"] == 2
            assert [(v["id"], v["language"]) for v in body_o["voices"]] == [
                (grouped_id, "vi"),
                (legacy_id, "en-us"),
            ]

            # Optional language filter on OmniVoice
            st_ov, _, raw_ov = _http(server, "GET", "/api/tts/voices?engine=omnivoice&language=vi")
            assert st_ov == 200
            assert json.loads(raw_ov.decode("utf-8")) == {
                "engine": "omnivoice",
                "voices": [
                    {
                        "id": grouped_id,
                        "label": "Minh Anh",
                        "language": "vi",
                        "supported_languages": ["vi"],
                    }
                ],
                "count": 1,
            }

        # Invalid engine -> 400 invalid_engine
        st_bad, _, raw_bad = _http(server, "GET", "/api/tts/voices?engine=unknown")
        assert st_bad == 400
        assert json.loads(raw_bad.decode("utf-8"))["code"] == "invalid_engine"

        # Project Studio GET /voices honors book language ("vi") and discovers cold VieNeu catalog
        st_pv, _, raw_pv = _http(server, "GET", "/api/projects/lazy-book/voices")
        assert st_pv == 200
        pv = json.loads(raw_pv.decode("utf-8"))
        assert pv["catalog_loaded"] is True
        assert pv["catalog_count"] == 3
        assert [v["id"] for v in pv["catalog_voices"]] == ["Adam bựa", "Trúc Ly", "Vĩnh"]

        # Explicit "Nạp lại danh mục" (POST /voices/catalog/refresh) via _default_catalog_loader: ZERO runtime start!
        st_ref, _, raw_ref = _http(
            server,
            "POST",
            "/api/projects/lazy-book/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_ref == 200
        ref = json.loads(raw_ref.decode("utf-8"))
        assert ref["catalog_loaded"] is True
        assert ref["catalog_count"] == 3

        # Machine settings were NEVER mutated across all reads, switches, and catalog refresh!
        assert machine.snapshot() == initial_settings
    finally:
        _stop_server(server, thread)


def test_missing_model_and_compatible_disk_cache_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    lib_dir = tmp_path / "lib"
    # Unconfigured / missing models -> 200 with empty list, no errors or writes
    empty_machine = _FakeMachine({})
    svc_empty = WebService(
        lib_dir / "empty",
        machine=empty_machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
    )
    server_empty = create_server(library_dir=lib_dir / "empty", port=0, service=svc_empty)
    thread_empty = _start_server(server_empty)
    try:
        for eng in ("vieneu", "kokoro", "omnivoice"):
            st, _, raw = _http(server_empty, "GET", f"/api/tts/voices?engine={eng}")
            assert st == 200
            assert json.loads(raw.decode("utf-8")) == {"engine": eng, "voices": [], "count": 0}
        assert empty_machine.snapshot() == {}
        assert not svc_empty.omni_voice_dir.exists()
    finally:
        _stop_server(server_empty, thread_empty)

    # Stub Kokoro model (no ONNX metadata, no voices.json, no voices/*.pt) with compatible disk cache fallback
    stub_model = tmp_path / "stub-kokoro"
    stub_model.mkdir()
    (stub_model / "model.onnx").write_bytes(b"not-valid-protobuf-stub")
    stub_cfg = TtsConfig(engine="kokoro", python=Path(sys.executable), model=stub_model)
    machine_stub = _FakeMachine(
        {
            "tts/engine": "kokoro",
            "tts/python": str(sys.executable),
            "tts/model": str(stub_model),
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": str(sys.executable),
            "tts/profiles/kokoro/model": str(stub_model),
            "tts/profiles/kokoro/device": "cpu",
        }
    )
    svc_stub = WebService(
        lib_dir / "stub",
        machine=machine_stub,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
    )
    save_cached_voices(
        svc_stub.voice_cache_path,
        stub_cfg,
        "vi",
        [Voice(id="cached_vi", label="Cached VI", language="vi")],
    )
    proj_dir = lib_dir / "stub" / "fallback-book"
    src = tmp_path / "fb.txt"
    src.write_text("Xin chào.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.append_volume(src, [DraftChapter("Ch 1", "Xin chào.")])
    server_stub = create_server(library_dir=lib_dir / "stub", port=0, service=svc_stub)
    thread_stub = _start_server(server_stub)
    try:
        st_g, _, raw_g = _http(server_stub, "GET", "/api/tts/voices?engine=kokoro")
        assert st_g == 200
        assert json.loads(raw_g.decode("utf-8")) == {
            "engine": "kokoro",
            "voices": [{"id": "cached_vi", "label": "Cached VI", "language": "vi"}],
            "count": 1,
        }

        # Explicit catalog refresh also uses compatible disk cache fallback without spawning runtime!
        st_r, _, raw_r = _http(
            server_stub,
            "POST",
            "/api/projects/fallback-book/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_r == 200
        assert [v["id"] for v in json.loads(raw_r.decode("utf-8"))["catalog_voices"]] == ["cached_vi"]
    finally:
        _stop_server(server_stub, thread_stub)


# ---------------------------------------------------------------------------
# 3. Dedicated global voice preview (POST JSON -> GET token stream, CSP, isolation, guards)
# ---------------------------------------------------------------------------


def test_global_voice_preview_sample_synth_cache_csp_isolation_and_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    lib_dir = tmp_path / "lib"
    kokoro_prof = _create_kokoro_onnx_fixture(tmp_path / "kokoro")
    initial_settings = {
        "tts/engine": "omnivoice",
        "tts/profiles/kokoro/python": kokoro_prof["python"],
        "tts/profiles/kokoro/model": kokoro_prof["model"],
        "tts/profiles/kokoro/device": "cpu",
    }
    machine = _FakeMachine(initial_settings)

    synth_calls: list[tuple[str, str, str, str]] = []
    synth_wav = _tone_wav_bytes(660.0)
    synth_started = threading.Event()
    synth_release = threading.Event()
    hold_next_synth = [False]

    def _fake_synth(cfg: TtsConfig, voice_id: str, language: str, sample_text: str) -> tuple[bytes, str]:
        synth_calls.append((cfg.engine, voice_id, language, sample_text))
        if hold_next_synth[0]:
            synth_started.set()
            assert synth_release.wait(5.0)
        return synth_wav, "audio/wav"

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _: "ffmpeg",
    )
    grouped_id, _legacy_id, grouped_preview_path = _create_omni_presets_fixture(svc.omni_voice_dir, tmp_path)
    expected_neutral_bytes = grouped_preview_path.read_bytes()

    # Also create a project with a Kokoro assignment so we can prove token scope isolation
    k_cfg = TtsConfig(engine="kokoro", python=Path(kokoro_prof["python"]), model=Path(kokoro_prof["model"]))
    k_id = model_identity(k_cfg)
    proj_dir = lib_dir / "iso-book"
    src = tmp_path / "iso.txt"
    src.write_text("Hello world.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("target_language", "en")
        proj.append_volume(src, [DraftChapter("Ch 1", "Hello world.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len("Hello world."), [AnalysisSpan(0, len("Hello world."), "narrator", "")], [], {})
        proj.set_voice("en", "narrator", k_id, "af_heart", True)

    controller = WebStudioController(svc, synthesize_preview_fn=_fake_synth)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # 1) CSRF required on POST /api/tts/voices/preview
        st_nocsrf, _, raw_nocsrf = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "omnivoice", "voice_id": grouped_id},
            auth=False,
        )
        assert st_nocsrf == 403
        assert json.loads(raw_nocsrf.decode("utf-8"))["code"] == "invalid_csrf_token"

        # 2) OmniVoice preset preview works WITHOUT model and WITHOUT synthesis!
        st_op, hdrs_op, raw_op = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "omnivoice", "voice_id": grouped_id},
            auth=True,
        )
        assert st_op == 200
        assert "media-src 'self'" in hdrs_op["content-security-policy"]
        op_json = json.loads(raw_op.decode("utf-8"))
        assert op_json["source"] == "catalog_preview"
        assert op_json["engine"] == "omnivoice"
        assert op_json["voice_id"] == grouped_id
        assert op_json["audio_url"].startswith("/api/tts/voices/preview/")
        assert synth_calls == []

        omni_token = op_json["audio_url"].rsplit("/", 1)[-1]
        # Stream full WAV + Range request under strict media-src 'self'
        st_g1, hdrs_g1, wav_g1 = _http(server, "GET", op_json["audio_url"])
        assert st_g1 == 200
        assert hdrs_g1["content-type"] == "audio/wav"
        assert hdrs_g1["accept-ranges"] == "bytes"
        assert hdrs_g1["cache-control"] == "no-store"
        assert "media-src 'self'" in hdrs_g1["content-security-policy"]
        assert wav_g1 == expected_neutral_bytes

        st_rng, hdrs_rng, wav_rng = _http(
            server,
            "GET",
            op_json["audio_url"],
            headers={"Range": "bytes=0-63"},
        )
        assert st_rng == 206
        assert hdrs_rng["content-range"] == f"bytes 0-63/{len(expected_neutral_bytes)}"
        assert wav_rng == expected_neutral_bytes[:64]

        # Cross-site GET on global preview token is rejected with 403
        st_xs, _, _ = _http(
            server,
            "GET",
            op_json["audio_url"],
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert st_xs == 403

        # Scope isolation: global token MUST NOT resolve via project preview route!
        st_leak1, _, raw_leak1 = _http(server, "GET", f"/api/projects/iso-book/voices/preview/{omni_token}")
        assert st_leak1 == 404
        assert json.loads(raw_leak1.decode("utf-8"))["code"] == "preview_not_found"

        # 3) Explicit Kokoro synthesis preview (while active saved engine stays 'omnivoice'!)
        st_kp, _, raw_kp = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "kokoro", "voice_id": "af_heart"},
            auth=True,
        )
        assert st_kp == 200
        kp_json = json.loads(raw_kp.decode("utf-8"))
        assert kp_json["source"] == "synthesized"
        assert kp_json["cached"] is False
        assert kp_json["engine"] == "kokoro"
        assert kp_json["voice_id"] == "af_heart"
        assert kp_json["language"] == "en-US"
        assert kp_json["audio_url"].startswith("/api/tts/voices/preview/")
        assert len(synth_calls) == 1
        assert synth_calls[0][0] == "kokoro"
        assert synth_calls[0][1] == "af_heart"
        assert synth_calls[0][2] == "en-US"

        # GET streams exact synthesized WAV bytes
        st_kg, hdrs_kg, wav_kg = _http(server, "GET", kp_json["audio_url"])
        assert st_kg == 200
        assert hdrs_kg["content-type"] == "audio/wav"
        assert wav_kg == synth_wav

        # Repeated explicit preview for same voice hits audio cache (NO second synthesis!)
        st_kp2, _, raw_kp2 = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "kokoro", "voice_id": "af_heart"},
            auth=True,
        )
        assert st_kp2 == 200
        assert json.loads(raw_kp2.decode("utf-8"))["cached"] is True
        assert len(synth_calls) == 1

        # Active saved engine was NOT changed and NO project jobs were started!
        assert machine.snapshot() == initial_settings
        assert svc._jobs == {}  # pyright: ignore[reportPrivateUsage]

        # 4) Single-flight concurrency guard returns 429 preview_busy while synthesis runs
        hold_next_synth[0] = True
        first_result: list[tuple[int, dict[str, Any]]] = []

        def _run_first() -> None:
            st, _, raw = _http(
                server,
                "POST",
                "/api/tts/voices/preview",
                body={"engine": "kokoro", "voice_id": "bf_emma"},
                auth=True,
            )
            first_result.append((st, json.loads(raw.decode("utf-8"))))

        worker_thread = threading.Thread(target=_run_first)
        worker_thread.start()
        assert synth_started.wait(5.0)
        try:
            st_busy, _, raw_busy = _http(
                server,
                "POST",
                "/api/tts/voices/preview",
                body={"engine": "kokoro", "voice_id": "zf_xiaobei"},
                auth=True,
            )
            assert st_busy == 429
            assert json.loads(raw_busy.decode("utf-8"))["code"] == "preview_busy"
        finally:
            hold_next_synth[0] = False
            synth_release.set()
            worker_thread.join(timeout=5.0)
        assert first_result and first_result[0][0] == 200

        # 5) Project token MUST NOT resolve via global preview route!
        machine.setValue("tts/engine", "kokoro")
        machine.setValue("tts/python", kokoro_prof["python"])
        machine.setValue("tts/model", kokoro_prof["model"])
        st_pp, _, raw_pp = _http(
            server,
            "POST",
            "/api/projects/iso-book/voices/preview",
            body={"role": "narrator", "expected_run_number": 1},
            auth=True,
        )
        assert st_pp == 200
        proj_token = json.loads(raw_pp.decode("utf-8"))["audio_url"].rsplit("/", 1)[-1]
        st_leak2, _, raw_leak2 = _http(server, "GET", f"/api/tts/voices/preview/{proj_token}")
        assert st_leak2 == 404
        assert json.loads(raw_leak2.decode("utf-8"))["code"] == "preview_not_found"

        # 6) Reject unknown voice, traversal path, and emotion variant ID
        for bad_vid in ("../secret.wav", "nonexistent_voice", "b" * 32):
            st_u, _, raw_u = _http(
                server,
                "POST",
                "/api/tts/voices/preview",
                body={"engine": "omnivoice", "voice_id": bad_vid},
                auth=True,
            )
            assert st_u == 404
            assert json.loads(raw_u.decode("utf-8"))["code"] == "voice_not_in_catalog"

        # 7) Unavailable synthesis engine fails clearly with 422 without saving active engine
        vieneu_only_manifest = tmp_path / "vieneu-no-model" / "venv" / "Scripts" / "python.exe"
        vieneu_only_manifest.parent.mkdir(parents=True, exist_ok=True)
        vieneu_only_manifest.write_bytes(b"py")
        v_assets = vieneu_only_manifest.parent.parent / "Lib" / "site-packages" / "vieneu" / "assets"
        v_assets.mkdir(parents=True, exist_ok=True)
        (v_assets / "voices_v3_turbo.json").write_text(
            json.dumps({"presets": {"Vĩnh": {"description": "Nam"}}}, ensure_ascii=False),
            encoding="utf-8",
        )
        machine.setValue("tts/profiles/vieneu/python", str(vieneu_only_manifest))
        machine.setValue("tts/profiles/vieneu/model", str(tmp_path / "missing-vieneu-model"))
        before_fail_snap = machine.snapshot()
        st_unavail, _, raw_unavail = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "vieneu", "voice_id": "Vĩnh"},
            auth=True,
        )
        assert st_unavail == 422
        assert json.loads(raw_unavail.decode("utf-8"))["code"] == "tts_unavailable"
        assert machine.snapshot() == before_fail_snap

        # 8) Reject symlink / reparse point swapped into an issued catalog preview token before GET!
        outside_wav = tmp_path / "outside.wav"
        outside_wav.write_bytes(_tone_wav_bytes(220.0))
        grouped_preview_path.unlink()
        try:
            os.symlink(outside_wav, grouped_preview_path)
            symlink_created = True
        except OSError:
            symlink_created = False
        if symlink_created:
            st_sym, _, raw_sym = _http(server, "GET", op_json["audio_url"])
            assert st_sym == 403
            assert json.loads(raw_sym.decode("utf-8"))["code"] == "forbidden_preview_path"
        else:
            # Windows without symlink privilege: simulate reparse-point detection cleanly
            grouped_preview_path.write_bytes(expected_neutral_bytes)

            def _always_reparse(_path: Path) -> bool:
                return True

            monkeypatch.setattr("story_audiobook.web.studio._is_reparse_or_symlink", _always_reparse)
            st_rep, _, raw_rep = _http(server, "GET", op_json["audio_url"])
            assert st_rep == 403
            assert json.loads(raw_rep.decode("utf-8"))["code"] == "forbidden_preview_path"
    finally:
        _stop_server(server, thread)


def test_active_synth_job_guard_caller_injection_and_legacy_tts_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    lib_dir = tmp_path / "lib"
    kokoro_prof = _create_kokoro_onnx_fixture(tmp_path / "kokoro")
    machine = _FakeMachine(
        {
            "tts/engine": "kokoro",
            "tts/python": kokoro_prof["python"],
            "tts/model": kokoro_prof["model"],
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": kokoro_prof["python"],
            "tts/profiles/kokoro/model": kokoro_prof["model"],
            "tts/profiles/kokoro/device": "cpu",
        }
    )

    probe_calls: list[str] = []

    def _fake_probe(cfg: TtsConfig, **_kwargs: Any) -> dict[str, Any]:
        probe_calls.append(cfg.engine)
        return {
            "ok": True,
            "verified": True,
            "voice_count": 3,
            "sample_voice_label": "Heart (en-US)",
            "message": "OK",
        }

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        tts_probe_fn=_fake_probe,
    )
    grouped_id, _, _ = _create_omni_presets_fixture(svc.omni_voice_dir, tmp_path)

    proj_dir = lib_dir / "inj-book"
    src = tmp_path / "inj.txt"
    src.write_text("Hello.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.append_volume(src, [DraftChapter("Ch 1", "Hello.")])

    # Simulate an active background synthesize_audio job
    class _ActiveSynthJob:
        active = True
        phase = "synthesize_audio"

    svc._jobs["inj-book"] = _ActiveSynthJob()  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]

    custom_loader_calls: list[tuple[str, str]] = []

    def _custom_loader(cfg: TtsConfig, lang: str) -> list[Voice]:
        custom_loader_calls.append((cfg.engine, lang))
        return [Voice(id="custom_v1", label="Custom 1", language=lang)]

    def _noop_synth(_cfg: TtsConfig, _vid: str, _lang: str, _txt: str) -> tuple[bytes, str]:
        return _tone_wav_bytes(), "audio/wav"

    controller = WebStudioController(
        svc,
        load_catalog_fn=_custom_loader,
        synthesize_preview_fn=_noop_synth,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        # Active synth job blocks Kokoro synthesis preview with 409 preview_busy...
        st_busy, _, raw_busy = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "kokoro", "voice_id": "af_heart"},
            auth=True,
        )
        assert st_busy == 409
        assert json.loads(raw_busy.decode("utf-8"))["code"] == "preview_busy"

        # ...but OmniVoice preset sample preview STILL works without synthesis!
        st_omni, _, raw_omni = _http(
            server,
            "POST",
            "/api/tts/voices/preview",
            body={"engine": "omnivoice", "voice_id": grouped_id},
            auth=True,
        )
        assert st_omni == 200
        assert json.loads(raw_omni.decode("utf-8"))["source"] == "catalog_preview"

        # Clear fake active job so project write operations can verify caller load_catalog_fn injection
        svc._jobs.clear()  # pyright: ignore[reportPrivateUsage]
        before_ref_snap = machine.snapshot()
        st_ref, _, raw_ref = _http(
            server,
            "POST",
            "/api/projects/inj-book/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_ref == 200
        assert custom_loader_calls == [("kokoro", "vi")]
        ref_payload = json.loads(raw_ref.decode("utf-8"))
        assert ref_payload["engine"] == "kokoro"
        assert ref_payload["tts_ready"] is True
        assert [v["id"] for v in ref_payload["catalog_voices"]] == ["custom_v1"]
        assert machine.snapshot() == before_ref_snap

        # Legacy POST /api/settings/probe/tts remains intact
        st_pr, _, raw_pr = _http(
            server,
            "POST",
            "/api/settings/probe/tts",
            body={
                "engine": "kokoro",
                "python": kokoro_prof["python"],
                "model": kokoro_prof["model"],
                "device": "cpu",
            },
            auth=True,
        )
        assert st_pr == 200
        assert json.loads(raw_pr.decode("utf-8"))["verified"] is True
        assert probe_calls == ["kokoro"]
    finally:
        svc._jobs.clear()  # pyright: ignore[reportPrivateUsage]
        _stop_server(server, thread)


def test_project_voices_exposes_discoverable_omni_catalog_without_model_weights(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_runtime_start(monkeypatch)

    lib_dir = tmp_path / "lib"
    initial_settings = {
        "tts/engine": "omnivoice",
        "tts/profiles/omnivoice/python": "",
        "tts/profiles/omnivoice/model": "",
        "tts/profiles/omnivoice/device": "cpu",
    }
    machine = _FakeMachine(initial_settings)
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
    )
    grouped_id, _legacy_en_id, _ = _create_omni_presets_fixture(svc.omni_voice_dir, tmp_path)

    proj_dir = lib_dir / "omni-no-weights"
    src = tmp_path / "omni.txt"
    src.write_text("Xin chào.", encoding="utf-8")
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Omni No Weights")
        proj.append_volume(src, [DraftChapter("Ch 1", "Xin chào.")])
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len("Xin chào."), [AnalysisSpan(0, len("Xin chào."), "narrator", "")], [], {})
        proj.set_voice("vi", "narrator", "omnivoice:stale-model", grouped_id, False)

    server = create_server(library_dir=lib_dir, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, raw = _http(server, "GET", "/api/projects/omni-no-weights/voices")
        assert st == 200
        text = raw.decode("utf-8")
        assert str(lib_dir) not in text
        assert "neutral.wav" not in text
        data = json.loads(text)
        assert data["engine"] == "omnivoice"
        assert data["tts_ready"] is False
        assert data["tts_error"]
        assert data["tts_install"]["needed"] is True
        assert data["catalog_loaded"] is True
        assert data["catalog_count"] == 1
        assert [v["id"] for v in data["catalog_voices"]] == [grouped_id]
        assert data["catalog_voices"][0]["label"] == "Minh Anh"

        # Assignment identity guard & preview_mode preserved when weights/runtime are missing
        narrator = next(r for r in data["roles"] if r["role"] == "narrator")
        assert narrator["voice_id"] == grouped_id
        assert narrator["voice_label"] == "Minh Anh"
        assert narrator["model_matches"] is False
        assert narrator["valid_in_catalog"] is False
        assert narrator["preview_mode"] == "unavailable"
        assert machine.snapshot() == initial_settings
    finally:
        _stop_server(server, thread)


def test_custom_catalog_loader_prefers_compatible_alternate_and_blocks_cross_language_voices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Caller-injected load_catalog_fn prefers a configured compatible alternate and never exposes wrong-language voices."""
    _forbid_runtime_start(monkeypatch)

    # 1) When a usable compatible alternate (VieNeu) IS configured alongside global Kokoro,
    #    target 'vi' prefers VieNeu instead of falling back to Kokoro (without mutating global settings).
    lib_alt = tmp_path / "lib-alt"
    kokoro_prof = _create_kokoro_onnx_fixture(tmp_path / "kokoro-alt")
    vieneu_prof = _create_desktop_vieneu_fixture(tmp_path / "vieneu-alt")
    initial_alt = {
        "tts/engine": "kokoro",
        "tts/python": kokoro_prof["python"],
        "tts/model": kokoro_prof["model"],
        "tts/device": "cpu",
        "tts/profiles/kokoro/python": kokoro_prof["python"],
        "tts/profiles/kokoro/model": kokoro_prof["model"],
        "tts/profiles/kokoro/device": "cpu",
        "tts/profiles/vieneu/python": vieneu_prof["python"],
        "tts/profiles/vieneu/model": vieneu_prof["model"],
        "tts/profiles/vieneu/device": "cpu",
        "tts/profiles/vieneu/hf_cache": vieneu_prof["hf_cache"],
    }
    machine_alt = _FakeMachine(initial_alt)
    svc_alt = WebService(
        lib_alt,
        machine=machine_alt,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
    )
    proj_alt = lib_alt / "vi-alt"
    src_alt = tmp_path / "vi-alt.txt"
    src_alt.write_text("Xin chào.", encoding="utf-8")
    with Project(proj_alt, create=True) as proj:
        proj.append_volume(src_alt, [DraftChapter("Ch 1", "Xin chào.")])

    alt_calls: list[tuple[str, str]] = []

    def _alt_loader(cfg: TtsConfig, lang: str) -> list[Voice]:
        alt_calls.append((cfg.engine, lang))
        return [Voice(id="Vĩnh", label="Vĩnh", language=lang)]

    ctrl_alt = WebStudioController(svc_alt, load_catalog_fn=_alt_loader)
    srv_alt = create_server(library_dir=lib_alt, port=0, service=svc_alt, studio_controller=ctrl_alt)
    t_alt = _start_server(srv_alt)
    try:
        st_alt, _, raw_alt = _http(
            srv_alt,
            "POST",
            "/api/projects/vi-alt/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_alt == 200
        assert alt_calls == [("vieneu", "vi")]
        assert json.loads(raw_alt.decode("utf-8"))["engine"] == "vieneu"
        assert machine_alt.snapshot() == initial_alt
    finally:
        _stop_server(srv_alt, t_alt)

    # 2) When custom loader returns ONLY wrong-language voices ('en' for 'vi'), they are never
    #    cached/exposed as valid 'vi' voices and readiness remains 'missing'.
    lib_mismatch = tmp_path / "lib-mismatch"
    initial_mm = {
        "tts/engine": "kokoro",
        "tts/python": kokoro_prof["python"],
        "tts/model": kokoro_prof["model"],
        "tts/device": "cpu",
        "tts/profiles/kokoro/python": kokoro_prof["python"],
        "tts/profiles/kokoro/model": kokoro_prof["model"],
        "tts/profiles/kokoro/device": "cpu",
    }
    machine_mm = _FakeMachine(initial_mm)
    svc_mm = WebService(
        lib_mismatch,
        machine=machine_mm,
        installed_tts_fn=lambda _e: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
    )
    proj_mm = lib_mismatch / "vi-mismatch"
    with Project(proj_mm, create=True) as proj:
        proj.append_volume(src_alt, [DraftChapter("Ch 1", "Xin chào.")])

    mm_calls: list[tuple[str, str]] = []

    def _wrong_lang_loader(cfg: TtsConfig, lang: str) -> list[Voice]:
        mm_calls.append((cfg.engine, lang))
        return [Voice(id="af_heart", label="Heart (EN)", language="en-US")]

    ctrl_mm = WebStudioController(svc_mm, load_catalog_fn=_wrong_lang_loader)
    srv_mm = create_server(library_dir=lib_mismatch, port=0, service=svc_mm, studio_controller=ctrl_mm)
    t_mm = _start_server(srv_mm)
    try:
        st_mm, _, raw_mm = _http(
            srv_mm,
            "POST",
            "/api/projects/vi-mismatch/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_mm == 200
        assert mm_calls == [("kokoro", "vi")]
        mm_payload = json.loads(raw_mm.decode("utf-8"))
        assert mm_payload["engine"] == "vieneu"
        assert mm_payload["tts_ready"] is False
        assert mm_payload["catalog_voices"] == []
        with Project(proj_mm) as proj:
            readiness = svc_mm.evaluate_edition_readiness(
                svc_mm._effective_project_settings(proj),  # pyright: ignore[reportPrivateUsage]
                "vi",
                project=proj,
            )
            assert readiness.tts.state == "missing"
        assert machine_mm.snapshot() == initial_mm
    finally:
        _stop_server(srv_mm, t_mm)
