"""Unit and integration tests for the deterministic offline eSpeak NG (espeak) TTS route."""

from __future__ import annotations

import hashlib
import io
import math
import os
from pathlib import Path
import struct
import wave
from typing import Any

import pytest

from story_audiobook.pipeline import readiness
from story_audiobook.speech import local_tts, tts_installer, tts_manifests, tts_worker
from story_audiobook.web import config as web_config


def _make_espeak_bundle(
    root: Path,
    *,
    include_en: bool = True,
    include_cmn: bool = True,
    include_variants: bool = True,
    include_mbrola_decoy: bool = True,
    cli_script: str | None = None,
) -> Path:
    """Create a synthetic offline eSpeak NG bundle directory."""
    root.mkdir(parents=True, exist_ok=True)
    data_dir = root / "espeak-ng-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for core_file in ("phondata", "phontab", "phonindex", "intonations"):
        (data_dir / core_file).write_bytes(b"espeak-core-" + core_file.encode("ascii"))

    if include_en:
        (data_dir / "en_dict").write_bytes(b"en-dict-data")
        en_lang = data_dir / "lang" / "gmw" / "en-US"
        en_lang.parent.mkdir(parents=True, exist_ok=True)
        en_lang.write_text("name English (America)\nlanguage en-us 2\n", encoding="utf-8")

    if include_cmn:
        (data_dir / "cmn_dict").write_bytes(b"cmn-dict-data")
        cmn_lang = data_dir / "lang" / "sit" / "cmn"
        cmn_lang.parent.mkdir(parents=True, exist_ok=True)
        cmn_lang.write_text("name Chinese (Mandarin)\nlanguage cmn\nlanguage zh\n", encoding="utf-8")

    if include_variants:
        vdir = data_dir / "voices" / "!v"
        vdir.mkdir(parents=True, exist_ok=True)
        for variant in ("m1", "m2", "m3", "f1", "f2", "f3", "klatt", "klatt2"):
            (vdir / variant).write_text(f"name {variant}\n", encoding="utf-8")

    if include_mbrola_decoy:
        mb_dir = data_dir / "voices" / "mb"
        mb_dir.mkdir(parents=True, exist_ok=True)
        (mb_dir / "mb-us1").write_text("name us-mbrola-1\n", encoding="utf-8")

    if cli_script is not None:
        cli_name = "espeak-ng.exe" if os.name == "nt" else "espeak-ng"
        (root / cli_name).write_bytes(b"stub-cli")
    else:
        cli_name = "espeak-ng.exe" if os.name == "nt" else "espeak-ng"
        (root / cli_name).write_bytes(b"stub-cli")
    return root


def _streaming_wav_bytes(sample_rate: int = 22050, n_samples: int = 1102, amplitude: int = 8000) -> bytes:
    """Build a streaming RIFF/WAVE payload mimicking espeak-ng --stdout (0x7ffff000 data size)."""
    pcm = struct.pack(
        f"<{n_samples}h",
        *(int(amplitude * math.sin(2.0 * math.pi * 440.0 * i / sample_rate)) for i in range(n_samples)),
    )
    fmt_chunk = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
    data_header = struct.pack("<4sI", b"data", 0x7FFFF000)
    riff_header = struct.pack("<4sI4s", b"RIFF", 0x7FFFF024, b"WAVE")
    return riff_header + fmt_chunk + data_header + pcm


def test_espeak_manifest_is_pinned_cpu_only_and_transparent() -> None:
    spec = tts_manifests.ENGINE_SPECS["espeak"]
    assert spec.engine == "espeak"
    assert spec.languages == ("en-US", "zh")
    assert spec.supported_devices == ("cpu",)
    assert spec.requires_hf_cache is False
    assert spec.requires_voice_presets is False
    assert "GPL-3.0" in spec.summary

    cpu_plan = spec.plans["cpu"]
    assert cpu_plan.supported is True
    assert cpu_plan.model_subdir == "eSpeakNG"
    assert cpu_plan.runtime.pip_steps == ()
    assert cpu_plan.runtime.required_packages_fs == ()
    assert cpu_plan.archive is not None
    assert cpu_plan.archive.archive_format == "msi"
    assert cpu_plan.archive.url == tts_manifests.ESPEAK_ARCHIVE_URL
    assert cpu_plan.archive.size_bytes == tts_manifests.ESPEAK_ARCHIVE_SIZE
    assert cpu_plan.archive.sha256 == tts_manifests.ESPEAK_ARCHIVE_SHA256
    assert tts_manifests.is_allowed_download_url(cpu_plan.archive.url, allow_redirect_hosts=False)

    cuda_plan = spec.plans["cuda"]
    assert cuda_plan.supported is False
    assert "CPU" in cuda_plan.unsupported_reason


def test_espeak_voice_discovery_lists_unique_us_and_mandarin_formants_and_excludes_mbrola(
    tmp_path: Path,
) -> None:
    bundle = _make_espeak_bundle(tmp_path / "eSpeakNG", include_mbrola_decoy=True)
    voices = local_tts.discover_voice_catalog("espeak", model=bundle)
    assert voices is not None

    ids = [v.id for v in voices]
    assert len(ids) == len(set(ids)) == 16
    assert all(not vid.startswith("mb") and "mbrola" not in vid.lower() for vid in ids)

    en_voices = local_tts.discover_voice_catalog("espeak", model=bundle, language="en-US")
    zh_voices = local_tts.discover_voice_catalog("espeak", model=bundle, language="zh")
    cmn_voices = local_tts.discover_voice_catalog("espeak", model=bundle, language="cmn")
    vi_voices = local_tts.discover_voice_catalog("espeak", model=bundle, language="vi")

    assert en_voices is not None and len(en_voices) == 8
    assert zh_voices is not None and len(zh_voices) == 8
    assert cmn_voices is not None and [v.id for v in cmn_voices] == [v.id for v in zh_voices]
    assert vi_voices == []
    assert all(v.id.startswith("espeak_en_us_") and v.language == "en-US" for v in en_voices)
    assert all(v.id.startswith("espeak_cmn_") and v.language == "zh" for v in zh_voices)
    assert all("Formant" in v.label for v in voices)
    assert all("GPL-3.0" in v.description for v in voices)


def test_espeak_voice_discovery_rejects_incomplete_bundles(tmp_path: Path) -> None:
    missing_bin = _make_espeak_bundle(tmp_path / "no_bin")
    for name in ("espeak-ng.exe", "espeak-ng"):
        (missing_bin / name).unlink(missing_ok=True)
    with pytest.raises(ValueError, match="espeak-ng executable"):
        tts_worker.discover_espeak_voices(missing_bin)

    missing_data = _make_espeak_bundle(tmp_path / "no_phondata")
    (missing_data / "espeak-ng-data" / "phondata").unlink()
    with pytest.raises(ValueError, match="espeak-ng-data"):
        tts_worker.discover_espeak_voices(missing_data)

    no_langs = _make_espeak_bundle(tmp_path / "no_langs", include_en=False, include_cmn=False)
    with pytest.raises(ValueError, match="en_dict/en-US"):
        tts_worker.discover_espeak_voices(no_langs)

    # Variant-less fallback still exposes base en-us and cmn voices.
    base_only = _make_espeak_bundle(tmp_path / "base_only", include_variants=False)
    base_voices = tts_worker.discover_espeak_voices(base_only)
    assert [v["id"] for v in base_voices] == ["espeak_en_us", "espeak_cmn"]


def test_parse_espeak_wav_stdout_handles_streaming_header_and_writes_canonical_wav(tmp_path: Path) -> None:
    raw = _streaming_wav_bytes(sample_rate=22050, n_samples=2205, amplitude=10000)
    pcm_bytes, sr = tts_worker._parse_espeak_wav_stdout(raw)  # pyright: ignore[reportPrivateUsage]
    assert sr == 22050
    assert len(pcm_bytes) == 2205 * 2

    out_wav = tmp_path / "thử_nghiệm" / "clip.wav"
    tts_worker._write_mono_pcm16_wav(out_wav, pcm_bytes, sr)  # pyright: ignore[reportPrivateUsage]
    with wave.open(str(out_wav), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 22050
        assert wf.getnframes() == 2205

    silent_pcm = b"\x00\x00" * 500
    with pytest.raises(ValueError, match="silent") as exc_info:
        tts_worker._write_mono_pcm16_wav(tmp_path / "silent.wav", silent_pcm, 22050)  # pyright: ignore[reportPrivateUsage]
    diag = getattr(exc_info.value, "_tts_diagnostics", {})
    assert diag["problem"] == "silent"

    with pytest.raises(RuntimeError, match="RIFF/WAVE"):
        tts_worker._parse_espeak_wav_stdout(b"not-a-wav")  # pyright: ignore[reportPrivateUsage]


def test_espeak_worker_cli_load_and_synthesize_english_and_mandarin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _make_espeak_bundle(tmp_path / "eSpeakNG")
    seen_commands: list[tuple[list[str], str | None, bytes | None]] = []

    class _FakeCompleted:
        def __init__(self, stdout: bytes, stderr: bytes = b"", returncode: int = 0) -> None:
            self.stdout = stdout
            self.stderr = stderr
            self.returncode = returncode

    def _fake_run(cmd: list[str], **kwargs: Any) -> _FakeCompleted:
        seen_commands.append((list(cmd), kwargs.get("cwd"), kwargs.get("input")))
        if any(arg.startswith("--voices=") for arg in cmd):
            return _FakeCompleted(stdout=b"Pty Language VoiceName\n 2 en-us English\n")
        assert "--version" not in cmd
        assert "-b" in cmd and "1" in cmd
        assert "--stdout" in cmd and "--stdin" in cmd
        return _FakeCompleted(stdout=_streaming_wav_bytes(sample_rate=22050, n_samples=1600, amplitude=9000))

    monkeypatch.setattr(tts_worker.subprocess, "run", _fake_run)

    worker = tts_worker.Worker()
    with pytest.raises(RuntimeError, match="CPU"):
        worker.load({"engine": "espeak", "model_path": str(bundle), "device": "cuda"})

    loaded = worker.load({"engine": "espeak", "model_path": str(bundle), "device": "cpu"})
    assert loaded["sample_rate"] == 22050
    assert loaded["device"] == "cpu"
    assert len(loaded["voices"]) == 16

    en_out = tmp_path / "out" / "en.wav"
    res_en = worker.synthesize(
        {
            "text": "Hello from eSpeak NG.",
            "voice_id": "espeak_en_us_m1",
            "language": "en-US",
            "output_path": str(en_out),
        }
    )
    assert res_en["sample_rate"] == 22050
    assert en_out.is_file()

    zh_out = tmp_path / "out" / "zh.wav"
    res_zh = worker.synthesize(
        {
            "text": "你好，这是普通话离线测试。",
            "voice_id": "espeak_cmn_f3",
            "language": "cmn",
            "output_path": str(zh_out),
        }
    )
    assert res_zh["sample_rate"] == 22050
    assert zh_out.is_file()

    # Check the exact CLI invocations: probe + en-us+m1 + cmn+f3
    assert len(seen_commands) == 3
    assert seen_commands[0][0][-1] == "--voices=en-us"
    assert "en-us+m1" in seen_commands[1][0]
    assert "cmn+f3" in seen_commands[2][0]
    assert seen_commands[2][2] == "你好，这是普通话离线测试。".encode("utf-8")

    # Cross-language mismatch must fail closed.
    with pytest.raises(ValueError, match="requires language compatible"):
        worker.synthesize(
            {
                "text": "Mismatch",
                "voice_id": "espeak_en_us_m1",
                "language": "zh",
                "output_path": str(tmp_path / "bad.wav"),
            }
        )


def test_espeak_config_readiness_bundle_detection_and_installer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "espeak" in web_config.TTS_ENGINES
    assert "tts/profiles/espeak/model" in web_config.ALLOWED_MACHINE_KEYS

    runtime_root = tmp_path / "runtime"
    # Before install: uninstalled espeak returns blank paths
    empty_detected = web_config.installed_tts("espeak", runtime_root=runtime_root)
    assert empty_detected == {"python": "", "model": "", "device": "cpu", "hf_cache": ""}

    # Build a synthetic pinned MSI payload and run install_tts_engine end-to-end (offline mocked)
    msi_payload = b"synthetic-espeak-ng-1.52.0-msi-bytes"
    msi_sha = hashlib.sha256(msi_payload).hexdigest()
    art = tts_manifests.DownloadArtifact(
        rel_path="espeak-ng-1.52.0-x64.msi",
        url="https://github.com/espeak-ng/espeak-ng/releases/download/1.52.0/espeak-ng.msi",
        size_bytes=len(msi_payload),
        sha256=msi_sha,
        archive_format="msi",
    )
    fake_spec = tts_manifests.EngineSpec(
        engine="espeak",
        label="eSpeak NG (Formant)",
        summary="Test espeak spec",
        languages=("en-US", "zh"),
        supports_any_language=False,
        requires_hf_cache=False,
        requires_voice_presets=False,
        supported_devices=("cpu",),
        source_label="GitHub Releases",
        plans={
            "cpu": tts_manifests.EngineDevicePlan(
                device="cpu",
                supported=True,
                runtime=tts_manifests.RuntimeRequirement(
                    env_name="espeak",
                    required_imports=("wave", "struct"),
                    required_packages_fs=(),
                    pip_steps=(),
                ),
                archive=art,
                model_subdir="eSpeakNG",
            ),
            "cuda": tts_manifests.EngineDevicePlan(
                device="cuda",
                supported=False,
                runtime=tts_manifests.RuntimeRequirement(
                    env_name="espeak",
                    required_imports=("wave", "struct"),
                    required_packages_fs=(),
                    pip_steps=(),
                ),
                archive=art,
                model_subdir="eSpeakNG",
                unsupported_reason="CPU only",
            ),
        },
    )
    monkeypatch.setattr(tts_installer, "ENGINE_SPECS", {**tts_manifests.ENGINE_SPECS, "espeak": fake_spec})
    monkeypatch.setattr(tts_installer.sys, "platform", "win32")

    class _FakeResp:
        def __init__(self, data: bytes, url: str) -> None:
            self._buf = io.BytesIO(data)
            self._url = url

        def read(self, n: int = -1) -> bytes:
            return self._buf.read(n)

        def geturl(self) -> str:
            return self._url

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: object) -> None:
            self._buf.close()

    def _fake_open_url(url: str, **_kw: Any) -> _FakeResp:
        return _FakeResp(msi_payload, url)

    monkeypatch.setattr(tts_installer, "_open_url", _fake_open_url)

    def _fake_extract(_msi: Path, dest: Path, **_kw: Any) -> None:
        _make_espeak_bundle(dest)

    monkeypatch.setattr(tts_installer, "_safe_extract_espeak_msi", _fake_extract)

    def _fake_validate(**_kw: Any) -> list[local_tts.Voice]:
        return [
            local_tts.Voice(id="espeak_en_us_m1", label="eSpeak US Male 1 (Formant)", language="en-US"),
            local_tts.Voice(id="espeak_cmn_m1", label="eSpeak Mandarin Male 1 (Formant)", language="zh"),
        ]

    monkeypatch.setattr(tts_installer, "_validate_with_worker", _fake_validate)

    phases: list[str] = []
    profile = tts_installer.install_tts_engine(
        "espeak",
        root=runtime_root,
        device="cpu",
        progress=lambda phase, _dl, _tot: phases.append(phase),
    )
    assert profile["device"] == "cpu"
    assert profile["hf_cache"] == ""
    assert Path(profile["python"]).is_file()
    assert Path(profile["model"]).is_dir()
    assert "downloading" in phases and "extracting" in phases and "complete" in phases

    # Post-install detection across web/config, readiness, and describe_tts_install
    detected = web_config.installed_tts("espeak", runtime_root=runtime_root)
    assert Path(detected["model"]).resolve() == Path(profile["model"]).resolve()
    assert Path(detected["python"]).is_file()

    bundle = readiness.detect_voice_bundle(runtime_root, preferred_engine="espeak")
    assert bundle is not None and bundle.complete and bundle.engine == "espeak"

    desc_en = tts_installer.describe_tts_install("espeak", profile=profile, target_language="en-US")
    desc_zh = tts_installer.describe_tts_install("espeak", profile=profile, target_language="cmn")
    desc_vi = tts_installer.describe_tts_install("espeak", profile=profile, target_language="vi")
    desc_cuda = tts_installer.describe_tts_install("espeak", profile=profile, device="cuda")
    assert desc_en["status"] == "ready" and desc_en["needed"] is False
    assert desc_zh["status"] == "ready" and desc_zh["needed"] is False
    assert desc_vi["status"] == "unsupported_language"
    assert desc_cuda["status"] == "unsupported_device"

    # Settings persistence + resolve_tts_config round-trip
    settings_path = tmp_path / "web-settings.json"
    machine = web_config.JsonMachineSettings(settings_path)
    machine.set_many(
        {
            "tts/engine": "espeak",
            "tts/python": profile["python"],
            "tts/model": profile["model"],
            "tts/device": "cpu",
            "tts/hf_cache": "",
            "tts/profiles/espeak/python": profile["python"],
            "tts/profiles/espeak/model": profile["model"],
            "tts/profiles/espeak/device": "cpu",
            "tts/profiles/espeak/hf_cache": "",
        }
    )
    reloaded = web_config.JsonMachineSettings(settings_path)
    cfg = web_config.resolve_tts_config(
        reloaded,
        installed_tts_fn=lambda eng: web_config.installed_tts(eng, runtime_root=runtime_root),
    )
    assert cfg.engine == "espeak"
    assert cfg.device == "cpu"
    assert cfg.hf_cache is None
    assert local_tts.model_identity(cfg).startswith("espeak:")
