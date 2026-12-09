"""Focused tests for Supertonic 3 (ONNX) English-only commercial voice path."""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import types
import wave
from typing import Any

import numpy as np
import pytest

from story_audiobook.pipeline import readiness
from story_audiobook.projects import commercial_provenance as cp
from story_audiobook.projects import editions
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.speech import commercial_voices as cv
from story_audiobook.speech import local_tts, supertonic_spec as supertonic, tts_installer, tts_manifests, tts_worker
from story_audiobook.web import config as web_config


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
        custom_path.write_text('{"style_ttl":{"dims":[1],"data":[0.0]},"style_dp":{"dims":[1],"data":[0.0]}}', encoding="utf-8")

    orig_spec = tts_manifests.ENGINE_SPECS["supertonic"]
    patched_plans = dict(orig_spec.plans)
    patched_plans["cpu"] = replace(orig_spec.plans["cpu"], direct_files=tuple(pinned_artifacts))
    patched_specs = dict(tts_manifests.ENGINE_SPECS)
    patched_specs["supertonic"] = replace(orig_spec, plans=patched_plans)

    monkeypatch.setattr(tts_manifests, "ENGINE_SPECS", patched_specs)
    monkeypatch.setattr(tts_installer, "ENGINE_SPECS", patched_specs)
    cv.clear_asset_digest_cache()

    cfg = local_tts.TtsConfig(
        engine="supertonic",
        python=py_exe,
        model=model_dir,
        device="cpu",
    )
    return cfg, model_dir, py_exe


def test_supertonic_manifest_policy_and_builtin_registry() -> None:
    spec = tts_manifests.ENGINE_SPECS["supertonic"]
    assert spec.engine == "supertonic"
    assert spec.label == supertonic.SUPERTONIC_ENGINE_LABEL
    assert spec.languages == ("en",)
    assert spec.supports_any_language is False
    assert spec.supported_devices == ("cpu",)
    assert spec.requires_hf_cache is False
    assert spec.requires_voice_presets is False
    assert "Open RAIL-M" in spec.summary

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

    # Built-in commercial registry binding: available immediately and non-overridable.
    assert "supertonic" in cv.registered_commercial_engines()
    assert "supertonic" in web_config.TTS_ENGINES
    summary = cv.engine_commercial_policy_summary("supertonic")
    assert summary["supports_commercial"] is True
    assert summary["license_basis"] == supertonic.SUPERTONIC_LICENSE_BASIS
    assert summary["allowed_languages"] == ["en"]
    assert summary["shipped_preset_count"] == 10
    assert summary["disclosure_required"] is True
    assert summary["third_party_legal_guarantee"] is False

    def _dummy_live(**_kwargs: Any) -> cv.CommercialEngineAssessment:
        return cv.CommercialEngineAssessment(
            engine="supertonic",
            status="unverified_assets",
            eligible=False,
            eligible_voice_ids=frozenset(),
        )

    def _dummy_att(**_kwargs: Any) -> tuple[bool, str, str, dict[str, str]]:
        return False, "unverified_assets", "", {}

    with pytest.raises(ValueError, match="Không được ghi đè"):
        cv.register_commercial_engine(
            "supertonic",
            live_verifier=_dummy_live,
            attestation_verifier=_dummy_att,
        )

    # English-only scope in editions.py
    assert editions.engine_supports_language("supertonic", "en") is True
    assert editions.engine_supports_language("supertonic", "en-US") is True
    assert editions.engine_supports_language("supertonic", "zh") is False
    assert editions.engine_supports_language("supertonic", "vi") is False
    assert editions.preferred_engines_for_language("en", purpose="commercial")[0] == "supertonic"
    assert editions.preferred_engines_for_language("en", purpose="personal")[0] == "kokoro"
    assert "supertonic" in editions.preferred_engines_for_language("en", purpose="personal")
    assert "supertonic" not in editions.preferred_engines_for_language("zh", purpose="commercial")
    assert "supertonic" not in editions.preferred_engines_for_language("zh", purpose="personal")


def test_supertonic_discovery_and_commercial_verification_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg, model_dir, _ = _build_synthetic_supertonic_env(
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

    # Live commercial assessment passes for exact pinned assets and records excluded custom files.
    assessment = cv.assess_commercial_engine("supertonic", config=cfg, catalog=voices)
    assert assessment.eligible is True
    assert assessment.status == "eligible"
    assert assessment.license_basis == supertonic.SUPERTONIC_LICENSE_BASIS
    assert assessment.asset_digest == cv.pinned_supertonic_asset_digest("cpu")
    assert assessment.eligible_voice_ids == supertonic.SUPERTONIC_STOCK_PRESET_IDS
    assert assessment.custom_voice_ids == frozenset({"CustomClone", "Mixed_M1_F1"})
    assert assessment.evidence["allowed_languages"] == ["en"]
    assert assessment.evidence["user_obligations"]["machine_generated_disclosure_required"] is True
    assert assessment.evidence["user_obligations"]["third_party_legal_guarantee"] is False

    # Stock voice eligible; custom/cloned/mixed voices blocked.
    assert cv.assess_commercial_voice("supertonic_en_m1", assessment=assessment).eligible is True
    custom_va = cv.assess_commercial_voice("CustomClone", assessment=assessment)
    assert custom_va.eligible is False
    assert custom_va.status == "custom_unverified"
    assert cv.assess_commercial_voice("M1", assessment=assessment).eligible is False

    # CUDA is rejected fail-closed.
    cuda_assessment = cv.assess_commercial_engine("supertonic", model=model_dir, device="cuda")
    assert cuda_assessment.eligible is False
    assert cuda_assessment.status == "unverified_assets"

    # Unsigned substitution of a stock voice style JSON fails closed.
    m1_path = model_dir / "voice_styles" / "M1.json"
    orig_m1 = m1_path.read_bytes()
    m1_path.write_bytes(orig_m1 + b" ")
    cv.clear_asset_digest_cache()
    tampered_style = cv.assess_commercial_engine("supertonic", config=cfg)
    assert tampered_style.eligible is False
    assert tampered_style.status == "unverified_assets"
    assert tampered_style.asset_digest == ""
    assert "supertonic_en_m1" in tampered_style.overridden_voice_ids
    m1_path.write_bytes(orig_m1)
    cv.clear_asset_digest_cache()

    # Unsigned substitution of an ONNX weight file fails closed.
    vocoder_path = model_dir / "onnx" / "vocoder.onnx"
    orig_vocoder = vocoder_path.read_bytes()
    vocoder_path.write_bytes(b"tampered-vocoder-weights")
    cv.clear_asset_digest_cache()
    tampered_onnx = cv.assess_commercial_engine("supertonic", config=cfg)
    assert tampered_onnx.eligible is False
    assert tampered_onnx.status == "unverified_assets"
    vocoder_path.write_bytes(orig_vocoder)
    cv.clear_asset_digest_cache()

    # Unsigned substitution of LICENSE fails closed.
    lic_path = model_dir / "LICENSE"
    orig_lic = lic_path.read_bytes()
    lic_path.write_bytes(b"modified-license")
    cv.clear_asset_digest_cache()
    tampered_lic = cv.assess_commercial_engine("supertonic", config=cfg)
    assert tampered_lic.eligible is False
    assert tampered_lic.status == "unverified_assets"
    lic_path.write_bytes(orig_lic)


def test_supertonic_commercial_provenance_and_fresh_process_attestation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Capture the real unpatched canonical pinned digest before synthetic monkeypatching.
    real_digest = cv.pinned_supertonic_asset_digest("cpu")
    assert len(real_digest) == 64

    cfg, _, _ = _build_synthetic_supertonic_env(tmp_path, monkeypatch)
    assessment = cv.assess_commercial_engine("supertonic", config=cfg)
    assert assessment.eligible is True

    proj_dir = tmp_path / "en-book"
    with Project(proj_dir, create=True) as proj:
        src = proj_dir / "source.txt"
        src.write_text("Hello English commercial audiobook.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Chapter 1", "Hello English commercial audiobook.")])
        proj.set_setting("target_language", "en")
        editions.set_edition_purpose(proj, "en", "commercial")

        mp3_path = proj.audio_path(1, "en")
        mp3_path.parent.mkdir(parents=True, exist_ok=True)
        mp3_bytes = b"ID3-valid-supertonic-en-audio"
        mp3_path.write_bytes(mp3_bytes)
        st = mp3_path.stat()
        mp3_sha = _sha256_bytes(mp3_bytes)
        fp = "fp-supertonic-ch1"
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (1,'en',?,1)",
                (fp,),
            )

        prov = cp.build_chapter_voice_provenance(
            chapter_id=1,
            version="en",
            audio_fingerprint=fp,
            file_sha256=mp3_sha,
            file_size=st.st_size,
            file_mtime_ns=st.st_mtime_ns,
            used_voice_ids=["supertonic_en_m1"],
            role_voices={"narrator": ["supertonic_en_m1"]},
            clip_count=1,
            assessment=assessment,
        )
        assert prov["eligible"] is True
        cp.save_chapter_voice_provenance(proj, 1, "en", prov)

        ok_res = cp.check_chapter_commercial_eligibility(proj, 1, "en")
        assert ok_res.eligible is True
        assert ok_res.code == "eligible"

        # Unsigned substitution of the MP3 file on disk is blocked fail-closed.
        mp3_path.write_bytes(b"ID3-unsigned-substituted-audio")
        bad_file = cp.check_chapter_commercial_eligibility(proj, 1, "en")
        assert bad_file.eligible is False
        assert bad_file.code == "audio_file_digest_mismatch"

    # Fresh Python process verifies real pinned attestation with ZERO runtime registration!
    probe = (
        "import json\n"
        "from story_audiobook.speech import commercial_voices as cv\n"
        f"digest = {real_digest!r}\n"
        "ok_stock = cv.verify_attestation_policy(\n"
        "    engine='supertonic', device='cpu', model_identity='supertonic:0123456789abcdef01234567',\n"
        "    asset_digest=digest, license_basis=cv.SUPERTONIC_LICENSE_BASIS,\n"
        "    used_voice_ids=['supertonic_en_f1', 'supertonic_en_m1'],\n"
        "    evidence={'allowed_languages': ['en']},\n"
        ")\n"
        "bad_custom = cv.verify_attestation_policy(\n"
        "    engine='supertonic', device='cpu', model_identity='supertonic:0123456789abcdef01234567',\n"
        "    asset_digest=digest, license_basis=cv.SUPERTONIC_LICENSE_BASIS,\n"
        "    used_voice_ids=['custom_cloned_voice'],\n"
        "    evidence={'allowed_languages': ['en']},\n"
        ")\n"
        "bad_lang = cv.verify_attestation_policy(\n"
        "    engine='supertonic', device='cpu', model_identity='supertonic:0123456789abcdef01234567',\n"
        "    asset_digest=digest, license_basis=cv.SUPERTONIC_LICENSE_BASIS,\n"
        "    used_voice_ids=['supertonic_en_f1'],\n"
        "    evidence={'allowed_languages': ['en', 'zh']},\n"
        ")\n"
        "bad_digest = cv.verify_attestation_policy(\n"
        "    engine='supertonic', device='cpu', model_identity='supertonic:0123456789abcdef01234567',\n"
        "    asset_digest='0'*64, license_basis=cv.SUPERTONIC_LICENSE_BASIS,\n"
        "    used_voice_ids=['supertonic_en_f1'],\n"
        ")\n"
        "print(json.dumps({'ok_stock': ok_stock[0], 'bad_custom': bad_custom[0], 'bad_lang': bad_lang[0], 'bad_digest': bad_digest[0]}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    parsed = json.loads(proc.stdout.strip().splitlines()[-1])
    assert parsed == {"ok_stock": True, "bad_custom": False, "bad_lang": False, "bad_digest": False}


def test_supertonic_worker_en_synthesis_and_installer_describe_and_bundle_detection(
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

        def synthesize(self, text: str, *, voice_style: str, lang: str) -> tuple[np.ndarray[Any, Any], np.ndarray[Any, Any]]:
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
