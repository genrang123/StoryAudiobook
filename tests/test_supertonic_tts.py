"""Focused tests for Supertonic 3 (ONNX) English-only TTS manifests, discovery, installer, and worker."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import sys
import types
import wave
from typing import Any

import numpy as np
import pytest

from story_audiobook.pipeline import readiness
from story_audiobook.projects import editions
from story_audiobook.speech import (
    local_tts,
    supertonic_spec as supertonic,
    tts_installer,
    tts_manifests,
    tts_worker,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_synthetic_supertonic_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    extra_custom_styles: tuple[str, ...] = (),
) -> tuple[local_tts.TtsConfig, Path, Path]:
    """Create a tiny pinned synthetic Supertonic 3 model tree + fake venv and patch ENGINE_SPECS."""
    env_root = tmp_path / "supertonic-venv"
    scripts_dir = env_root / "Scripts"
    site_dir = env_root / "Lib" / "site-packages"
    scripts_dir.mkdir(parents=True)
    site_dir.mkdir(parents=True)
    for pkg in ("supertonic", "onnxruntime", "numpy", "soundfile"):
        (site_dir / pkg).mkdir()
    py_exe = scripts_dir / "python.exe"
    py_exe.write_bytes(b"fake-python")

    model_dir = tmp_path / "Supertonic3"
    model_dir.mkdir(parents=True)

    pinned_artifacts: list[tts_manifests.DownloadArtifact] = []
    for rel, _, _ in supertonic.SUPERTONIC_ALL_PINNED_FILES:
        target = model_dir / Path(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel == "config.json":
            payload = b'{"model_name":"Supertonic 3","model_type":"onnx"}'
        elif rel == "onnx/tts.json":
            payload = b'{"tts_version":"v1.7.3","ae":{"sample_rate":44100}}'
        elif rel == "onnx/unicode_indexer.json":
            payload = b"[-1, 0, 1]"
        elif rel.startswith("voice_styles/"):
            payload = json.dumps(
                {
                    "style_ttl": {"dims": [1, 1, 1], "data": [[[0.1]]], "type": "float32"},
                    "style_dp": {"dims": [1, 1, 1], "data": [[[0.2]]], "type": "float32"},
                    "metadata": {"source_file": Path(rel).name},
                },
                sort_keys=True,
            ).encode("utf-8")
        else:
            payload = f"pinned-supertonic-{rel}".encode("utf-8")
        target.write_bytes(payload)
        pinned_artifacts.append(
            tts_manifests.DownloadArtifact(
                rel_path=rel,
                url=f"https://huggingface.co/{supertonic.SUPERTONIC_REPO_ID}/resolve/{supertonic.SUPERTONIC_REVISION}/{rel}",
                size_bytes=len(payload),
                sha256=_sha256_bytes(payload),
            )
        )

    for custom_name in extra_custom_styles:
        custom_path = model_dir / "voice_styles" / f"{custom_name}.json"
        custom_path.write_text(
            '{"style_ttl":{"dims":[1],"data":[0.0]},"style_dp":{"dims":[1],"data":[0.0]}}',
            encoding="utf-8",
        )

    orig_spec = tts_manifests.ENGINE_SPECS["supertonic"]
    patched_plans = dict(orig_spec.plans)
    patched_plans["cpu"] = replace(orig_spec.plans["cpu"], direct_files=tuple(pinned_artifacts))
    patched_specs = dict(tts_manifests.ENGINE_SPECS)
    patched_specs["supertonic"] = replace(orig_spec, plans=patched_plans)

    monkeypatch.setattr(tts_manifests, "ENGINE_SPECS", patched_specs)
    monkeypatch.setattr(tts_installer, "ENGINE_SPECS", patched_specs)

    cfg = local_tts.TtsConfig(
        engine="supertonic",
        python=py_exe,
        model=model_dir,
        device="cpu",
    )
    return cfg, model_dir, py_exe


def test_supertonic_manifest_pins_and_language_scope() -> None:
    spec = tts_manifests.ENGINE_SPECS["supertonic"]
    assert spec.engine == "supertonic"
    assert spec.label == supertonic.SUPERTONIC_ENGINE_LABEL
    assert spec.languages == ("en",)
    assert spec.supports_any_language is False
    assert spec.supported_devices == ("cpu",)
    assert spec.requires_hf_cache is False
    assert spec.requires_voice_presets is False
    assert "Open RAIL-M" in spec.summary
    assert "Open RAIL-M" in supertonic.SUPERTONIC_DISCLOSURE_NOTICE
    assert not hasattr(supertonic, "supertonic_policy_summary")
    assert not hasattr(supertonic, "SUPERTONIC_LICENSE_BASIS")

    cpu_plan = spec.plans["cpu"]
    assert cpu_plan.supported is True
    assert cpu_plan.model_subdir == "Supertonic3"
    assert cpu_plan.runtime.env_name == "supertonic"
    assert cpu_plan.runtime.pip_steps == (("supertonic==1.3.1",),)
    assert len(cpu_plan.direct_files) == 18
    rel_paths = {item.rel_path for item in cpu_plan.direct_files}
    assert "LICENSE" in rel_paths
    assert "onnx/duration_predictor.onnx" in rel_paths
    assert "onnx/text_encoder.onnx" in rel_paths
    assert "onnx/vector_estimator.onnx" in rel_paths
    assert "onnx/vocoder.onnx" in rel_paths
    assert all(p.rel_path in rel_paths for p in supertonic.SUPERTONIC_STOCK_PRESETS)
    assert all(
        tts_manifests.is_allowed_download_url(item.url, allow_redirect_hosts=False)
        for item in cpu_plan.direct_files
    )

    cuda_plan = spec.plans["cuda"]
    assert cuda_plan.supported is False

    # English-only scope and normal purpose-free ranking in editions.py
    assert "supertonic" in editions.known_tts_engines()
    assert editions.engine_supports_language("supertonic", "en") is True
    assert editions.engine_supports_language("supertonic", "en-US") is True
    assert editions.engine_supports_language("supertonic", "zh") is False
    assert editions.engine_supports_language("supertonic", "vi") is False
    en_order = editions.preferred_engines_for_language("en")
    assert en_order[0] == "kokoro"
    assert "supertonic" in en_order
    assert "supertonic" not in editions.preferred_engines_for_language("zh")
    assert "supertonic" not in editions.preferred_engines_for_language("vi")

    for removed in (
        "edition_purpose",
        "set_edition_purpose",
        "normalize_purpose",
        "DEFAULT_PURPOSE",
        "SUPPORTED_PURPOSES",
        "evaluate_commercial_policy",
    ):
        assert not hasattr(editions, removed)


def test_supertonic_stock_voice_discovery_and_style_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, model_dir, _ = _build_synthetic_supertonic_env(
        tmp_path,
        monkeypatch,
        extra_custom_styles=("CustomClone", "Mixed_M1_F1"),
    )

    # Discovery exposes ONLY the 10 official stock EN presets; extra custom/mixed JSONs are ignored.
    voices = local_tts.discover_voice_catalog("supertonic", model=model_dir)
    assert voices is not None
    assert {v.id for v in voices} == supertonic.SUPERTONIC_STOCK_PRESET_IDS
    assert all(v.language == "en" for v in voices)
    assert local_tts.discover_voice_catalog("supertonic", model=model_dir, language="en-US") == voices
    assert local_tts.discover_voice_catalog("supertonic", model=model_dir, language="zh") == []
    assert local_tts.discover_voice_catalog("supertonic", model=model_dir, language="vi") == []

    # Stock style path resolution succeeds for stock IDs and rejects custom/unknown IDs.
    resolved_m1 = supertonic.resolve_supertonic_style_path(model_dir, "supertonic_en_m1")
    assert resolved_m1 == (model_dir / "voice_styles" / "M1.json").resolve()
    with pytest.raises(ValueError, match="Unsupported or custom"):
        supertonic.resolve_supertonic_style_path(model_dir, "CustomClone")
    with pytest.raises(ValueError, match="Unsupported or custom"):
        supertonic.resolve_supertonic_style_path(model_dir, "M1")

    # Missing required ONNX file or corrupt tts.json fails closed during discovery.
    tts_json = model_dir / "onnx" / "tts.json"
    orig_tts_json = tts_json.read_bytes()
    tts_json.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(ValueError, match="onnx/tts.json"):
        supertonic.discover_supertonic_voices(model_dir)
    tts_json.write_bytes(orig_tts_json)

    vocoder = model_dir / "onnx" / "vocoder.onnx"
    orig_vocoder = vocoder.read_bytes()
    vocoder.unlink()
    with pytest.raises(ValueError, match="missing required ONNX/config files"):
        supertonic.discover_supertonic_voices(model_dir)
    vocoder.write_bytes(orig_vocoder)


def test_supertonic_worker_en_synthesis_installer_describe_and_bundle_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, model_dir, py_exe = _build_synthetic_supertonic_env(tmp_path, monkeypatch)

    # Describe install: ready for EN, unsupported_language for ZH/VI, unsupported_device for CUDA.
    ready = tts_installer.describe_tts_install(
        "supertonic",
        profile={"python": str(py_exe), "model": str(model_dir), "device": "cpu", "hf_cache": ""},
        target_language="en",
    )
    assert ready["needed"] is False
    assert ready["status"] == "ready"

    zh_desc = tts_installer.describe_tts_install(
        "supertonic",
        profile={"python": str(py_exe), "model": str(model_dir), "device": "cpu", "hf_cache": ""},
        target_language="zh",
    )
    assert zh_desc["status"] == "unsupported_language"

    cuda_desc = tts_installer.describe_tts_install(
        "supertonic",
        profile={"python": str(py_exe), "model": str(model_dir), "device": "cuda", "hf_cache": ""},
        target_language="en",
    )
    assert cuda_desc["status"] == "unsupported_device"

    # Bundle detection finds Supertonic3 + runtime/supertonic.
    runtime_root = tmp_path / "rt"
    (runtime_root / "supertonic" / "Scripts").mkdir(parents=True)
    (runtime_root / "supertonic" / "Scripts" / "python.exe").write_bytes(b"py")
    rt_model = runtime_root / "models" / "Supertonic3"
    (rt_model / "onnx").mkdir(parents=True)
    (rt_model / "voice_styles").mkdir(parents=True)
    (rt_model / "onnx" / "tts.json").write_text("{}", encoding="utf-8")
    (rt_model / "onnx" / "vocoder.onnx").write_bytes(b"onnx")
    detected = readiness.detect_voice_bundle(runtime_root, preferred_engine="supertonic")
    assert detected is not None
    assert detected.engine == "supertonic"
    assert detected.complete is True

    # Mock official supertonic SDK in worker and verify offline load, EN synthesis, sanitization, and rejections.
    seen_calls: list[dict[str, Any]] = []

    class _FakeTextProc:
        @staticmethod
        def validate_text(txt: str) -> tuple[bool, list[str]]:
            bad = [ch for ch in txt if ord(ch) > 127]
            return (not bad), bad

    class _FakeInnerModel:
        text_processor = _FakeTextProc()

    class _FakeSupertonicTTS:
        def __init__(
            self,
            *,
            model: str,
            model_dir: str,
            auto_download: bool,
            intra_op_num_threads: int,
        ) -> None:
            assert model == "supertonic-3"
            assert auto_download is False
            assert intra_op_num_threads >= 1
            self.model_dir = Path(model_dir)
            self.sample_rate = 44100
            self.model = _FakeInnerModel()

        def get_voice_style_from_path(self, style_path: Path) -> str:
            assert Path(style_path).is_file()
            return f"style:{Path(style_path).stem}"

        def synthesize(
            self, text: str, *, voice_style: str, lang: str
        ) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any]]:
            seen_calls.append({"text": text, "voice_style": voice_style, "lang": lang})
            t = np.arange(4410, dtype=np.float32) / 44100.0
            wav = (0.3 * np.sin(2.0 * math.pi * 440.0 * t)).astype(np.float32).reshape(1, -1)
            return wav, np.array([0.1], dtype=np.float32)

    fake_pkg = types.ModuleType("supertonic")
    setattr(fake_pkg, "TTS", _FakeSupertonicTTS)
    monkeypatch.setitem(sys.modules, "supertonic", fake_pkg)

    worker = tts_worker.Worker()
    with pytest.raises(RuntimeError, match="CPU"):
        worker.load({"engine": "supertonic", "model_path": str(model_dir), "device": "cuda"})

    loaded = worker.load({"engine": "supertonic", "model_path": str(model_dir), "device": "cpu"})
    assert loaded["sample_rate"] == 44100
    assert len(loaded["voices"]) == 10

    out_wav = tmp_path / "en_clip.wav"
    res = worker.synthesize(
        {
            "text": "Hello… world™ from Supertonic 3!",
            "voice_id": "supertonic_en_m1",
            "language": "en-US",
            "output_path": str(out_wav),
        }
    )
    assert res["sample_rate"] == 44100
    assert out_wav.is_file()
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 44100
        assert wf.getnframes() == 4410
    assert seen_calls == [
        {"text": "Hello... world from Supertonic 3!", "voice_style": "style:M1", "lang": "en"}
    ]

    with pytest.raises(ValueError, match="requires language compatible"):
        worker.synthesize(
            {
                "text": "Should reject Mandarin",
                "voice_id": "supertonic_en_m1",
                "language": "zh",
                "output_path": str(tmp_path / "bad_zh.wav"),
            }
        )
