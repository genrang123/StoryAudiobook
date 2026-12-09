from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tarfile
import threading
import urllib.error
import urllib.request
from unittest.mock import Mock

import pytest

from story_audiobook.speech import local_tts, tts_installer, tts_manifests


# ---------------------------------------------------------------------------
# Helpers for synthetic offline fixtures
# ---------------------------------------------------------------------------


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


def _fake_onnx_bytes(entries: dict[str, str]) -> bytes:
    body = b"".join(_pb_field(14, _pb_field(1, k.encode()) + _pb_field(2, v.encode())) for k, v in entries.items())
    return _pb_field(1, _varint(7)) + _pb_field(7, b"graph-bytes") + body


def _make_fake_venv(env_dir: Path, packages: tuple[str, ...]) -> Path:
    py = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_bytes(b"fake-python")
    (env_dir / "pyvenv.cfg").write_text("home = C:/Python312\n", encoding="utf-8")
    sp = env_dir / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    sp.mkdir(parents=True, exist_ok=True)
    for pkg in packages:
        mod_dir = sp / pkg.replace("-", "_")
        mod_dir.mkdir(parents=True, exist_ok=True)
        (mod_dir / "__init__.py").write_text("", encoding="utf-8")
    return py


def _write_fake_worker(
    root: Path,
    *,
    voices_by_engine: dict[str, list[dict[str, str]]] | None = None,
    fail_engine: str | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    voices_map = voices_by_engine or {
        "vieneu": [{"id": "XuanVinh", "label": "Xuân Vĩnh", "language": "vi"}],
        "kokoro": [
            {"id": "af_alloy", "label": "Alloy (American English, Female)", "language": "en-US"},
            {"id": "zf_xiaobei", "label": "Xiaobei (Mandarin Chinese, Female)", "language": "zh"},
        ],
        "omnivoice": [],
    }
    script = root / "tts_worker.py"
    script.write_text(
        f"""
import json, os, sys
from pathlib import Path

VOICES = {json.dumps(voices_map)}
FAIL_ENGINE = {fail_engine!r}

def reply(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()

for line in sys.stdin:
    req = json.loads(line)
    cmd = req.get("command")
    if cmd == "load":
        eng = req["engine"]
        if eng == FAIL_ENGINE:
            reply({{"ok": False, "error_type": "RuntimeError", "error": "Simulated worker load failure"}})
            continue
        if os.environ.get("HF_HUB_OFFLINE") != "1":
            reply({{"ok": False, "error_type": "RuntimeError", "error": "HF_HUB_OFFLINE must be 1"}})
            continue
        model_dir = Path(req["model_path"])
        if not model_dir.is_dir():
            reply({{"ok": False, "error_type": "ValueError", "error": "missing model_dir"}})
            continue
        if eng == "vieneu":
            hf_cache = req.get("hf_cache")
            if not hf_cache or not Path(hf_cache).is_dir():
                reply({{"ok": False, "error_type": "ValueError", "error": "missing hf_cache"}})
                continue
        if eng == "omnivoice":
            for rel in ("config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
                        "audio_tokenizer/config.json", "audio_tokenizer/model.safetensors",
                        "audio_tokenizer/preprocessor_config.json"):
                if not (model_dir / rel).is_file():
                    reply({{"ok": False, "error_type": "ValueError", "error": f"missing {{rel}}"}})
                    break
            else:
                reply({{"ok": True, "result": {{"sample_rate": 24000, "device": req["device"], "voices": VOICES[eng]}}}})
                continue
            continue
        reply({{"ok": True, "result": {{"sample_rate": 24000, "device": req["device"], "voices": VOICES[eng]}}}})
    elif cmd == "voices":
        reply({{"ok": True, "result": []}})
    elif cmd == "close":
        reply({{"ok": True, "result": None}})
        break
    else:
        reply({{"ok": False, "error_type": "ValueError", "error": "unknown"}})
""",
        encoding="utf-8",
    )
    return script


class _FakeHttpResponse:
    def __init__(self, payload: bytes, url: str, *, chunk_limit: int | None = None) -> None:
        self._stream = io.BytesIO(payload)
        self._url = url
        self._chunk_limit = chunk_limit

    def read(self, size: int = -1) -> bytes:
        if self._chunk_limit is not None and (size < 0 or size > self._chunk_limit):
            size = self._chunk_limit
        return self._stream.read(size)

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        self._stream.close()


def _make_kokoro_tar_bz2(
    *,
    prefix: str = "kokoro-multi-lang-v1_0",
    extra_entries: list[tuple[str, bytes | str]] | None = None,
) -> bytes:
    buf = io.BytesIO()
    onnx_bytes = _fake_onnx_bytes({"speaker_names": "af_alloy,zf_xiaobei", "n_speakers": "2"})
    files: dict[str, bytes] = {
        f"{prefix}/model.onnx": onnx_bytes,
        f"{prefix}/voices.bin": b"\x00\x01\x02\x03" * 64,
        f"{prefix}/tokens.txt": b"a 1\nb 2\n",
        f"{prefix}/lexicon-us-en.txt": b"hello h e l o\n",
        f"{prefix}/lexicon-zh.txt": b"ni n i\n",
        f"{prefix}/date-zh.fst": b"fst-date",
        f"{prefix}/number-zh.fst": b"fst-num",
        f"{prefix}/phone-zh.fst": b"fst-phone",
    }
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, payload in extra_entries or []:
            if isinstance(payload, str):
                info = tarfile.TarInfo(name=name)
                info.type = tarfile.SYMTYPE
                info.linkname = payload
                tar.addfile(info)
            else:
                info = tarfile.TarInfo(name=name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def _synthetic_specs() -> tuple[dict[str, tts_manifests.EngineSpec], dict[str, bytes]]:
    """Build lightweight synthetic EngineSpecs with valid real allowlisted URLs & SHA256s."""
    payloads: dict[str, bytes] = {}

    def hf_art(repo: str, rev: str, rel: str, content: bytes) -> tts_manifests.DownloadArtifact:
        url = f"https://huggingface.co/{repo}/resolve/{rev}/{rel}"
        payloads[url] = content
        return tts_manifests.DownloadArtifact(
            rel_path=rel,
            url=url,
            size_bytes=len(content),
            sha256=_sha256(content),
        )

    v_rev = "61b85e3d937fbbacb387714180e8182823512523"
    m_onnx_rev = "ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae"
    m_pt_rev = "6aa02b01e445cc585582cf0ba480bc3ea6c8dd68"
    o_rev = "3fc979d1cd72492cd679c5ac2611e0d7ac047ba1"

    vieneu_cpu_repo = tts_manifests.HfRepoManifest(
        repo_id="pnnbao-ump/VieNeu-TTS-v3-Turbo",
        revision=v_rev,
        files=(
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "config.json", b'{"model_type":"vieneu"}'),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/config.json", b'{"n_vq":16}'),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/tokenizer.json", b"{}"),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/vieneu_acoustic_cached.onnx", b"ac-onnx" * 64),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/vieneu_backbone_shared.data", b"bb-data" * 128),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/vieneu_decode_step.onnx", b"dec-onnx" * 32),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/vieneu_prefill.onnx", b"pre-onnx" * 32),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "onnx_update/vieneu_v3_heads.npz", b"heads-npz" * 64),
        ),
    )
    moss_onnx_repo = tts_manifests.HfRepoManifest(
        repo_id="OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX",
        revision=m_onnx_rev,
        files=(
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "codec_browser_onnx_meta.json", b"{}"),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "moss_audio_tokenizer_decode_full.onnx", b"df" * 32),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "moss_audio_tokenizer_decode_shared.data", b"ds" * 64),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "moss_audio_tokenizer_decode_step.onnx", b"dt" * 32),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "moss_audio_tokenizer_encode.data", b"ed" * 64),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano-ONNX", m_onnx_rev, "moss_audio_tokenizer_encode.onnx", b"eo" * 32),
        ),
    )
    vieneu_cuda_repo = tts_manifests.HfRepoManifest(
        repo_id="pnnbao-ump/VieNeu-TTS-v3-Turbo",
        revision=v_rev,
        files=(
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "config.json", b'{"model_type":"vieneu"}'),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "denoiser.onnx", b"denoise" * 32),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "speaker_encoder.onnx", b"spk" * 32),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "update/config.json", b'{"use_speaker_embedding":true}'),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "update/model.safetensors", b"weights" * 128),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "update/special_tokens_map.json", b"{}"),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "update/tokenizer.json", b"{}"),
            hf_art("pnnbao-ump/VieNeu-TTS-v3-Turbo", v_rev, "update/tokenizer_config.json", b"{}"),
        ),
    )
    moss_pt_repo = tts_manifests.HfRepoManifest(
        repo_id="OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano",
        revision=m_pt_rev,
        files=(
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "__init__.py", b"" + b"#\n"),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "config.json", b"{}"),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "configuration_moss_audio_tokenizer.py", b"x=1\n"),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "model-00001-of-00001.safetensors", b"pt" * 64),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "model.safetensors.index.json", b"{}"),
            hf_art("OpenMOSS-Team/MOSS-Audio-Tokenizer-Nano", m_pt_rev, "modeling_moss_audio_tokenizer.py", b"y=2\n"),
        ),
    )

    kokoro_tar = _make_kokoro_tar_bz2()
    kokoro_url = tts_manifests.KOKORO_ARCHIVE_URL
    payloads[kokoro_url] = kokoro_tar
    kokoro_archive = tts_manifests.DownloadArtifact(
        rel_path="kokoro-multi-lang-v1_0.tar.bz2",
        url=kokoro_url,
        size_bytes=len(kokoro_tar),
        sha256=_sha256(kokoro_tar),
        archive_format="tar.bz2",
    )

    omni_files = (
        hf_art("k2-fsa/OmniVoice", o_rev, "config.json", b'{"omni":1}'),
        hf_art("k2-fsa/OmniVoice", o_rev, "chat_template.jinja", b"{{text}}"),
        hf_art("k2-fsa/OmniVoice", o_rev, "tokenizer_config.json", b"{}"),
        hf_art("k2-fsa/OmniVoice", o_rev, "tokenizer.json", b"{}"),
        hf_art("k2-fsa/OmniVoice", o_rev, "model.safetensors", b"omni-weights" * 128),
        hf_art("k2-fsa/OmniVoice", o_rev, "audio_tokenizer/config.json", b"{}"),
        hf_art("k2-fsa/OmniVoice", o_rev, "audio_tokenizer/preprocessor_config.json", b"{}"),
        hf_art("k2-fsa/OmniVoice", o_rev, "audio_tokenizer/model.safetensors", b"tok-weights" * 64),
    )

    real = tts_manifests.ENGINE_SPECS
    specs = {
        "vieneu": tts_manifests.EngineSpec(
            engine="vieneu",
            label=real["vieneu"].label,
            summary=real["vieneu"].summary,
            languages=real["vieneu"].languages,
            supports_any_language=False,
            requires_hf_cache=True,
            requires_voice_presets=False,
            supported_devices=("cpu", "cuda"),
            source_label=real["vieneu"].source_label,
            plans={
                "cpu": tts_manifests.EngineDevicePlan(
                    device="cpu",
                    supported=True,
                    runtime=real["vieneu"].plans["cpu"].runtime,
                    hf_repos=(vieneu_cpu_repo, moss_onnx_repo),
                ),
                "cuda": tts_manifests.EngineDevicePlan(
                    device="cuda",
                    supported=True,
                    runtime=real["vieneu"].plans["cuda"].runtime,
                    hf_repos=(vieneu_cuda_repo, moss_pt_repo),
                ),
            },
        ),
        "kokoro": tts_manifests.EngineSpec(
            engine="kokoro",
            label=real["kokoro"].label,
            summary=real["kokoro"].summary,
            languages=real["kokoro"].languages,
            supports_any_language=False,
            requires_hf_cache=False,
            requires_voice_presets=False,
            supported_devices=("cpu",),
            source_label=real["kokoro"].source_label,
            plans={
                "cpu": tts_manifests.EngineDevicePlan(
                    device="cpu",
                    supported=True,
                    runtime=real["kokoro"].plans["cpu"].runtime,
                    archive=kokoro_archive,
                    model_subdir="Kokoro",
                ),
                "cuda": tts_manifests.EngineDevicePlan(
                    device="cuda",
                    supported=False,
                    runtime=real["kokoro"].plans["cuda"].runtime,
                    archive=kokoro_archive,
                    model_subdir="Kokoro",
                    unsupported_reason=real["kokoro"].plans["cuda"].unsupported_reason,
                ),
            },
        ),
        "omnivoice": tts_manifests.EngineSpec(
            engine="omnivoice",
            label=real["omnivoice"].label,
            summary=real["omnivoice"].summary,
            languages=real["omnivoice"].languages,
            supports_any_language=True,
            requires_hf_cache=False,
            requires_voice_presets=True,
            supported_devices=("cpu", "cuda"),
            source_label=real["omnivoice"].source_label,
            plans={
                "cpu": tts_manifests.EngineDevicePlan(
                    device="cpu",
                    supported=True,
                    runtime=real["omnivoice"].plans["cpu"].runtime,
                    direct_files=omni_files,
                    model_subdir="OmniVoice",
                ),
                "cuda": tts_manifests.EngineDevicePlan(
                    device="cuda",
                    supported=True,
                    runtime=real["omnivoice"].plans["cuda"].runtime,
                    direct_files=omni_files,
                    model_subdir="OmniVoice",
                ),
            },
        ),
    }
    return specs, payloads


# ---------------------------------------------------------------------------
# 1. Structural & Manifest Security Tests
# ---------------------------------------------------------------------------


def test_curated_manifests_and_public_engine_mapping_are_pinned_and_allowlisted() -> None:
    assert set(tts_installer.TTS_INSTALL_ENGINES) == {"vieneu", "kokoro", "omnivoice", "espeak", "supertonic"}
    for engine, meta in tts_installer.TTS_INSTALL_ENGINES.items():
        assert meta["engine"] == engine
        min_bytes = 10_000_000 if engine == "espeak" else 100_000_000
        assert meta["estimated_bytes"] > min_bytes
        assert "cpu" in meta["supported_devices"]

    assert tts_installer.TTS_INSTALL_ENGINES["vieneu"]["requires_hf_cache"] is True
    assert tts_installer.TTS_INSTALL_ENGINES["kokoro"]["requires_hf_cache"] is False
    assert tts_installer.TTS_INSTALL_ENGINES["omnivoice"]["requires_voice_presets"] is True
    assert tts_installer.TTS_INSTALL_ENGINES["espeak"]["requires_hf_cache"] is False
    assert tts_installer.TTS_INSTALL_ENGINES["espeak"]["requires_voice_presets"] is False
    assert tts_installer.TTS_INSTALL_ENGINES["espeak"]["supported_devices"] == ["cpu"]

    # Verify every curated artifact in real ENGINE_SPECS uses strict HTTPS official URLs + SHA256
    for spec in tts_manifests.ENGINE_SPECS.values():
        for plan in spec.plans.values():
            artifacts: list[tts_manifests.DownloadArtifact] = list(plan.direct_files)
            for repo in plan.hf_repos:
                assert len(repo.revision) == 40
                artifacts.extend(repo.files)
            if plan.archive is not None:
                artifacts.append(plan.archive)
            assert artifacts
            for art in artifacts:
                assert tts_manifests.is_allowed_download_url(art.url, allow_redirect_hosts=False)
                assert len(art.sha256) == 64
                assert art.size_bytes > 0


def test_url_allowlist_blocks_untrusted_hosts_http_and_credentials() -> None:
    assert tts_manifests.is_allowed_download_url(
        "https://huggingface.co/k2-fsa/OmniVoice/resolve/3fc979d1cd72492cd679c5ac2611e0d7ac047ba1/config.json"
    )
    assert tts_manifests.is_allowed_download_url(
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2"
    )
    # Redirect hosts only allowed when allow_redirect_hosts=True
    cdn_url = "https://release-assets.githubusercontent.com/github-production-release-asset/123"
    hf_cdn = "https://cas-bridge.xethub.hf.co/xet-bridge-us/abc"
    assert not tts_manifests.is_allowed_download_url(cdn_url, allow_redirect_hosts=False)
    assert tts_manifests.is_allowed_download_url(cdn_url, allow_redirect_hosts=True)
    assert not tts_manifests.is_allowed_download_url(hf_cdn, allow_redirect_hosts=False)
    assert tts_manifests.is_allowed_download_url(hf_cdn, allow_redirect_hosts=True)

    for bad in (
        "http://huggingface.co/model.bin",
        "https://user:pass@huggingface.co/model.bin",
        "https://evil.example.com/model.bin",
        "https://huggingface.co.evil.com/model.bin",
        "https://127.0.0.1/model.bin",
        "file:///C:/Windows/win.ini",
        "",
    ):
        assert not tts_manifests.is_allowed_download_url(bad, allow_redirect_hosts=True)

    handler = tts_installer._AllowlistedRedirectHandler()  # pyright: ignore[reportPrivateUsage]
    req = urllib.request.Request("https://huggingface.co/a/b")
    with pytest.raises(tts_installer.TtsInstallError, match="không thuộc danh sách tin cậy"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example.com/payload")
    with pytest.raises(tts_installer.TtsInstallError, match="không thuộc danh sách tin cậy"):
        handler.redirect_request(req, None, 302, "Found", {}, "http://huggingface.co/downgrade")


# ---------------------------------------------------------------------------
# 2. describe_tts_install (cheap, zero-network, zero-subprocess)
# ---------------------------------------------------------------------------


def test_describe_tts_install_never_uses_network_or_subprocesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("describe_tts_install must never invoke network or subprocesses")

    monkeypatch.setattr(urllib.request, "urlopen", forbid)
    monkeypatch.setattr(tts_installer.subprocess, "Popen", forbid)
    monkeypatch.setattr(tts_installer.subprocess, "run", forbid)

    unknown = tts_installer.describe_tts_install("piper", profile={})
    assert unknown["available"] is False
    assert unknown["needed"] is False
    assert unknown["estimated_bytes"] is None
    assert unknown["status"] == "unsupported_engine"

    bad_dev = tts_installer.describe_tts_install("vieneu", profile={"device": "mps"})
    assert bad_dev["available"] is False
    assert bad_dev["needed"] is False
    assert bad_dev["status"] == "unsupported_device"

    missing_vieneu = tts_installer.describe_tts_install("vieneu", profile={})
    assert missing_vieneu["available"] is True
    assert missing_vieneu["needed"] is True
    assert missing_vieneu["estimated_bytes"] == tts_manifests.ENGINE_SPECS["vieneu"].plans["cpu"].estimated_bytes
    assert missing_vieneu["status"] == "missing_runtime_and_model"

    kokoro_cuda = tts_installer.describe_tts_install("kokoro", profile={"device": "cuda"})
    assert kokoro_cuda["available"] is False
    assert kokoro_cuda["needed"] is True
    assert kokoro_cuda["estimated_bytes"] is None
    assert "CPU" in kokoro_cuda["reason"]


def test_describe_tts_install_distinguishes_missing_model_vs_empty_omni_catalog_vs_unsupported_lang(
    tmp_path: Path,
) -> None:
    # 1. OmniVoice complete model + runtime, EMPTY voice_dir -> needed=False, empty_voice_catalog
    omni_py = _make_fake_venv(
        tmp_path / "omni-venv",
        ("omnivoice", "torch", "transformers", "safetensors", "soundfile"),
    )
    omni_model = tmp_path / "models" / "OmniVoice"
    for art in tts_manifests.ENGINE_SPECS["omnivoice"].plans["cpu"].direct_files:
        target = omni_model / art.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"{}" if target.suffix == ".json" else b"weights")
    empty_voices = tmp_path / "omnivoice-voices"
    empty_voices.mkdir()

    omni_empty = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
        voice_dir=empty_voices,
        target_language="vi",
    )
    assert omni_empty["available"] is True
    assert omni_empty["needed"] is False
    assert omni_empty["estimated_bytes"] == 0
    assert omni_empty["status"] == "empty_voice_catalog"
    assert "không cần tải lại mô hình" in omni_empty["reason"].lower()

    # Add an English-only preset -> vi target language reports unsupported_language (still needed=False!)
    en_voice = empty_voices / ("a" * 32)
    en_voice.mkdir()
    (en_voice / "reference.wav").write_bytes(b"RIFF")
    (en_voice / "voice.json").write_text(
        json.dumps({"label": "Alex", "language": "en-us", "text": "Hello."}), encoding="utf-8"
    )
    omni_wrong_lang = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
        voice_dir=empty_voices,
        target_language="vi",
    )
    assert omni_wrong_lang["needed"] is False
    assert omni_wrong_lang["status"] == "unsupported_language"

    # Remove audio_tokenizer/model.safetensors -> now needed=True with exact missing file estimate!
    (omni_model / "audio_tokenizer/model.safetensors").unlink()
    omni_partial = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
        voice_dir=empty_voices,
    )
    assert omni_partial["available"] is True
    assert omni_partial["needed"] is True
    assert omni_partial["status"] == "incomplete_model"
    assert omni_partial["estimated_bytes"] == 805_665_628

    # Restore model, remove python -> missing_runtime with honest None (indeterminate) estimate
    (omni_model / "audio_tokenizer/model.safetensors").write_bytes(b"weights")
    omni_no_py = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": "", "model": str(omni_model), "device": "cpu"},
    )
    assert omni_no_py["needed"] is True
    assert omni_no_py["status"] == "missing_runtime"
    assert omni_no_py["estimated_bytes"] is None

    # 2. Kokoro complete bundle (en/zh) + target_language="vi" -> needed=False, unsupported_language
    kokoro_py = _make_fake_venv(tmp_path / "kokoro-venv", ("sherpa_onnx", "numpy"))
    kokoro_model = tmp_path / "models" / "Kokoro"
    kokoro_model.mkdir(parents=True)
    (kokoro_model / "model.onnx").write_bytes(
        _fake_onnx_bytes({"speaker_names": "af_alloy,zf_xiaobei", "n_speakers": "2"})
    )
    (kokoro_model / "voices.bin").write_bytes(b"voices")
    (kokoro_model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    (kokoro_model / "lexicon-us-en.txt").write_text("hi h i\n", encoding="utf-8")
    (kokoro_model / "lexicon-zh.txt").write_text("ni n i\n", encoding="utf-8")

    kokoro_vi = tts_installer.describe_tts_install(
        "kokoro",
        profile={"python": str(kokoro_py), "model": str(kokoro_model), "device": "cpu"},
        target_language="vi",
    )
    assert kokoro_vi["available"] is True
    assert kokoro_vi["needed"] is False
    assert kokoro_vi["estimated_bytes"] == 0
    assert kokoro_vi["status"] == "unsupported_language"

    kokoro_en = tts_installer.describe_tts_install(
        "kokoro",
        profile={"python": str(kokoro_py), "model": str(kokoro_model), "device": "cpu"},
        target_language="en-US",
    )
    assert kokoro_en["needed"] is False
    assert kokoro_en["status"] == "ready"


def test_native_kokoro_keeps_its_pytorch_model_and_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    python = _make_fake_venv(tmp_path / "native-env", ("torch", "kokoro"))
    model = tmp_path / "native-model"
    (model / "voices").mkdir(parents=True)
    (model / "config.json").write_text("{}", encoding="utf-8")
    (model / "kokoro-v1_0.pth").write_bytes(b"weights")
    (model / "voices" / "af_sarah.pt").write_bytes(b"voice")
    profile = {"model": str(model), "python": str(python), "device": "cpu"}
    status = tts_installer.describe_tts_install("kokoro", profile=profile, target_language="en")
    assert not status["needed"] and status["status"] == "ready"

    # Model a venv interpreter that resolves to the base executable, including on
    # Windows hosts where creating a real symlink requires extra privileges.
    resolve_path = Path.resolve

    def resolve(path: Path, strict: bool = False) -> Path:
        if path == python:
            return Path(sys.executable)
        return resolve_path(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve)
    assert local_tts.TtsConfig(engine="kokoro", python=python, model=model).python == python
    validated: list[Path] = []

    def record_model(*, model_path: Path, **_kwargs: object) -> None:
        validated.append(model_path)

    monkeypatch.setattr(tts_installer, "_validate_with_worker", record_model)
    monkeypatch.setattr(tts_installer, "_resolve_or_provision_python", Mock(side_effect=AssertionError("native worker was replaced")))
    result = tts_installer.install_tts_engine("kokoro", root=tmp_path / "managed", existing=profile)
    assert validated == [model] and result["python"] == str(python) and result["model"] == str(model)


# ---------------------------------------------------------------------------
# 3. Offline End-to-End Installs via Real TtsSession Worker
# ---------------------------------------------------------------------------


def _patch_synthetic_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    fail_engine: str | None = None,
    voices_by_engine: dict[str, list[dict[str, str]]] | None = None,
) -> tuple[dict[str, tts_manifests.EngineSpec], dict[str, bytes], list[str]]:
    specs, payloads = _synthetic_specs()
    monkeypatch.setattr(tts_installer, "ENGINE_SPECS", specs)
    worker_script = _write_fake_worker(
        tmp_path / "fake-worker",
        voices_by_engine=voices_by_engine,
        fail_engine=fail_engine,
    )
    monkeypatch.setattr(local_tts, "worker_path", Mock(return_value=worker_script))
    downloads: list[str] = []

    def fake_open_url(url: str, *, timeout: float = 60.0) -> _FakeHttpResponse:
        assert tts_manifests.is_allowed_download_url(url, allow_redirect_hosts=False)
        downloads.append(url)
        return _FakeHttpResponse(payloads[url], url)

    monkeypatch.setattr(tts_installer, "_open_url", fake_open_url)
    return specs, payloads, downloads


def test_install_vieneu_cpu_cuda_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs, _, downloads = _patch_synthetic_env(monkeypatch, tmp_path)

    def probe(python: Path, *_args: object, **_kwargs: object) -> tuple[bool, str]:
        return python.resolve() == Path(sys.executable).resolve(), ""

    monkeypatch.setattr(tts_installer, "_probe_python_runtime", probe)

    root = tmp_path / "r"
    events: list[tuple[str, int, int | None]] = []

    result = tts_installer.install_tts_engine(
        "vieneu",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda phase, dl, tot: events.append((phase, dl, tot)),
        cancelled=lambda: False,
    )

    assert result["python"] == str(Path(sys.executable).absolute())
    assert result["device"] == "cpu"
    assert Path(result["hf_cache"]) == (root / "models").resolve()
    model_path = Path(result["model"])
    assert model_path.is_dir()
    assert (model_path / "onnx_update" / "vieneu_prefill.onnx").is_file()
    moss_snap = (
        Path(result["hf_cache"])
        / "models--OpenMOSS-Team--MOSS-Audio-Tokenizer-Nano-ONNX"
        / "snapshots"
        / "ceff0d0749bfb3fa2d61149794ec6feef0d1e1ae"
    )
    assert tts_installer._fs_path(moss_snap / "moss_audio_tokenizer_decode_full.onnx").is_file()  # pyright: ignore[reportPrivateUsage]
    assert (
        Path(result["hf_cache"])
        / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
        / "refs"
        / "main"
    ).read_text(encoding="utf-8").strip() == "61b85e3d937fbbacb387714180e8182823512523"
    assert not (root / ".stg").exists()
    assert len(downloads) == 14

    # Progress phases & monotonicity check
    phases = [p for p, _, _ in events]
    assert "downloading" in phases
    assert "validating" in phases
    assert "publishing" in phases
    assert phases[-1] == "complete"
    dl_values = [dl for p, dl, _ in events if p == "downloading"]
    assert dl_values == sorted(dl_values)
    assert dl_values[-1] == specs["vieneu"].plans["cpu"].estimated_bytes

    # Add a custom user file in the VieNeu snapshot and verify second run is idempotent & preserves it
    custom_voices = model_path / "voices_v3_turbo.json"
    custom_voices.write_text('{"custom": true}', encoding="utf-8")
    downloads.clear()

    # Re-run without passing existing["model"]: should reuse all 14 verified files on disk without downloading!
    result2 = tts_installer.install_tts_engine(
        "vieneu",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    assert result2 == result
    assert downloads == []
    assert custom_voices.read_text(encoding="utf-8") == '{"custom": true}'

    # Now install CUDA into the SAME root: must download CUDA weights + MOSS PyTorch AND preserve onnx_update!
    cuda_result = tts_installer.install_tts_engine(
        "vieneu",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cuda"},
        device="cuda",
        voice_dir=tmp_path / "voices",
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    assert cuda_result["device"] == "cuda"
    assert (model_path / "update" / "model.safetensors").is_file()
    assert (model_path / "speaker_encoder.onnx").is_file()
    assert (model_path / "onnx_update" / "vieneu_prefill.onnx").is_file()
    assert custom_voices.read_text(encoding="utf-8") == '{"custom": true}'
    # config.json was already verified from CPU install -> 13 new files downloaded (7 model + 6 MOSS PT)
    assert len(downloads) == 13


def test_install_kokoro_extracts_validates_and_blocks_unsafe_archives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        tts_installer,
        "_probe_python_runtime",
        Mock(return_value=(True, "")),
    )

    root = tmp_path / "runtime-root"
    result = tts_installer.install_tts_engine(
        "kokoro",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    model_dir = Path(result["model"])
    assert result["hf_cache"] == ""
    assert result["device"] == "cpu"
    assert (model_dir / "model.onnx").is_file()
    assert (model_dir / "voices.bin").is_file()
    assert (model_dir / "tokens.txt").is_file()
    assert (model_dir / "lexicon-us-en.txt").is_file()
    assert (model_dir / "lexicon-zh.txt").is_file()

    # Safe extraction rejects traversal and symlinks
    traversal_tar = tmp_path / "traversal.tar.bz2"
    traversal_tar.write_bytes(_make_kokoro_tar_bz2(extra_entries=[("../escape.txt", b"bad")]))
    with pytest.raises(tts_installer.TtsInstallError, match="vượt thư mục đích"):
        tts_installer._safe_extract_tar_bz2(traversal_tar, tmp_path / "out1", cancelled=None)  # pyright: ignore[reportPrivateUsage]

    symlink_tar = tmp_path / "symlink.tar.bz2"
    symlink_tar.write_bytes(_make_kokoro_tar_bz2(extra_entries=[("kokoro-multi-lang-v1_0/link", "/etc/passwd")]))
    with pytest.raises(tts_installer.TtsInstallError, match="liên kết không an toàn"):
        tts_installer._safe_extract_tar_bz2(symlink_tar, tmp_path / "out2", cancelled=None)  # pyright: ignore[reportPrivateUsage]


def test_install_omnivoice_succeeds_with_empty_and_preserves_existing_voice_presets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        tts_installer,
        "_probe_python_runtime",
        Mock(return_value=(True, "")),
    )

    root = tmp_path / "runtime-root"
    voice_dir = tmp_path / "omnivoice-voices"
    voice_dir.mkdir()

    # Case 1: empty voice_dir succeeds cleanly
    result = tts_installer.install_tts_engine(
        "omnivoice",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=voice_dir,
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    model_dir = Path(result["model"])
    assert result["hf_cache"] == ""
    assert (model_dir / "audio_tokenizer" / "model.safetensors").is_file()
    assert list(voice_dir.iterdir()) == []

    # Case 2: populated user voice_dir is strictly preserved byte-for-byte on repair/re-install
    preset_folder = voice_dir / ("1" * 32)
    preset_folder.mkdir()
    ref_wav = preset_folder / "reference.wav"
    meta_json = preset_folder / "voice.json"
    ref_wav.write_bytes(b"RIFF-USER-VOICE-DATA")
    meta_json.write_text('{"label":"Lan","language":"vi","text":"Xin chào."}', encoding="utf-8")

    # Corrupt one model file to force a repair download
    (model_dir / "config.json").write_bytes(b"corrupted")
    tts_installer.install_tts_engine(
        "omnivoice",
        root=root,
        existing={"python": sys.executable, "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=voice_dir,
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    assert ref_wav.read_bytes() == b"RIFF-USER-VOICE-DATA"
    assert meta_json.read_text(encoding="utf-8") == '{"label":"Lan","language":"vi","text":"Xin chào."}'

    # Reject voice_dir placed inside the OmniVoice model directory
    with pytest.raises(tts_installer.TtsInstallError, match="nằm ngoài thư mục mô hình"):
        tts_installer.install_tts_engine(
            "omnivoice",
            root=root,
            existing={"python": sys.executable},
            device="cpu",
            voice_dir=model_dir / "nested-voices",
            progress=lambda _p, _d, _t: None,
            cancelled=lambda: False,
        )


# ---------------------------------------------------------------------------
# 4. Runtime Provisioning (Private Venv, Never Mutate System/User Python)
# ---------------------------------------------------------------------------


def test_provisions_private_venv_when_missing_without_mutating_existing_user_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_synthetic_env(monkeypatch, tmp_path)
    root = tmp_path / "runtime-root"

    # Place an existing incompatible user directory at root/kokoro -> installer must NOT delete/overwrite it!
    existing_user_dir = root / "kokoro"
    existing_user_dir.mkdir(parents=True)
    user_marker = existing_user_dir / "user-custom.txt"
    user_marker.write_text("keep-me", encoding="utf-8")

    commands: list[list[str]] = []
    provisioned_py: Path | None = None

    def fake_run_cmd(
        cmd: list[str], *, env: dict[str, str], timeout: float, cancelled: tts_installer.CancelCheck | None
    ) -> tuple[int, str, str]:
        nonlocal provisioned_py
        commands.append(cmd)
        if "-m" in cmd and "venv" in cmd:
            target = Path(cmd[-1])
            py = tts_installer._venv_python_path(target)  # pyright: ignore[reportPrivateUsage]
            py.parent.mkdir(parents=True, exist_ok=True)
            # Symlink/copy real sys.executable? No — on Windows we stub python and mock TtsSession/probe!
            py.write_bytes(b"managed-venv-python")
            provisioned_py = py.resolve()
        return 0, "", ""

    def probe(python: Path, *_args: object, **_kwargs: object) -> tuple[bool, str]:
        return python.resolve() == provisioned_py, "missing"

    monkeypatch.setattr(tts_installer, "_run_cancellable_command", fake_run_cmd)
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", probe)
    monkeypatch.setattr(
        tts_installer,
        "_validate_with_worker",
        Mock(return_value=[local_tts.Voice(id="af_alloy", label="Alloy", language="en-US")]),
    )

    events: list[tuple[str, int, int | None]] = []
    result = tts_installer.install_tts_engine(
        "kokoro",
        root=root,
        existing={"python": "", "model": "", "hf_cache": "", "device": "cpu"},
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda phase, dl, tot: events.append((phase, dl, tot)),
        cancelled=lambda: False,
    )

    assert provisioned_py is not None
    assert Path(result["python"]) == provisioned_py
    # Must have used sibling kokoro-cpu so user's existing root/kokoro was NOT touched!
    assert provisioned_py.is_relative_to(root / "kokoro-cpu")
    assert user_marker.read_text(encoding="utf-8") == "keep-me"
    # Never called pip on sys.executable
    assert any("venv" in cmd for cmd in commands)
    pip_cmds = [cmd for cmd in commands if "pip" in cmd]
    assert pip_cmds and all(Path(cmd[0]).resolve() == provisioned_py for cmd in pip_cmds)
    assert ("installing_runtime", 0, None) in events
    assert (root / "kokoro-cpu" / tts_installer._READY_MARKER).is_file()


def test_cuda_hardware_unavailable_fails_fast_without_provisioning_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(
        tts_installer,
        "_probe_python_runtime",
        Mock(return_value=(False, "CUDA_HARDWARE_UNAVAILABLE")),
    )

    def forbid_provision(*_args: object, **_kwargs: object) -> Path:
        raise AssertionError("Should fail fast on CUDA hardware unavailability instead of creating a venv")

    monkeypatch.setattr(tts_installer, "_provision_worker_runtime", forbid_provision)

    with pytest.raises(tts_installer.TtsInstallError, match="CUDA"):
        tts_installer.install_tts_engine(
            "vieneu",
            root=tmp_path / "root",
            existing={"python": sys.executable},
            device="cuda",
            voice_dir=tmp_path / "voices",
            progress=lambda _p, _d, _t: None,
            cancelled=lambda: False,
        )


# ---------------------------------------------------------------------------
# 5. Retries, Integrity Failure, Worker Failure, Cancellation & Concurrency
# ---------------------------------------------------------------------------


def test_download_retries_transient_http_503_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs, payloads, _ = _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(tts_installer, "_DOWNLOAD_RETRY_BASE_SECONDS", 0.01)
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", Mock(return_value=(True, "")))

    attempts: dict[str, int] = {}

    def flaky_open(url: str, *, timeout: float = 60.0) -> _FakeHttpResponse:
        attempts[url] = attempts.get(url, 0) + 1
        if attempts[url] == 1:
            raise urllib.error.HTTPError(url, 503, "Service Unavailable", hdrs=None, fp=None)  # type: ignore[arg-type]
        return _FakeHttpResponse(payloads[url], url)

    monkeypatch.setattr(tts_installer, "_open_url", flaky_open)

    result = tts_installer.install_tts_engine(
        "kokoro",
        root=tmp_path / "root",
        existing={"python": sys.executable},
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    assert attempts[specs["kokoro"].plans["cpu"].archive.url] == 2  # type: ignore[union-attr]
    assert Path(result["model"]).is_dir()


def test_sha256_and_worker_failure_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, payloads, _ = _patch_synthetic_env(monkeypatch, tmp_path, fail_engine="vieneu")
    monkeypatch.setattr(tts_installer, "_DOWNLOAD_RETRY_BASE_SECONDS", 0.01)
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", Mock(return_value=(True, "")))

    root = tmp_path / "r"
    existing_custom = tmp_path / "custom-model"
    existing_custom.mkdir()
    sentinel = existing_custom / "keep.bin"
    sentinel.write_bytes(b"precious-existing")

    # 1. Worker validation fails -> staged files must NOT be published and staging must be cleaned up
    with pytest.raises(tts_installer.TtsInstallError, match="Simulated worker load failure"):
        tts_installer.install_tts_engine(
            "vieneu",
            root=root,
            existing={"python": sys.executable, "model": str(existing_custom)},
            device="cpu",
            voice_dir=tmp_path / "voices",
            progress=lambda _p, _d, _t: None,
            cancelled=lambda: False,
        )
    assert sentinel.read_bytes() == b"precious-existing"
    assert not (root / ".stg").exists()
    assert not (
        root / "models" / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo" / "refs" / "main"
    ).exists()

    # 2. Corrupted download (SHA256 mismatch) -> fails cleanly & leaves no published files
    def corrupted_open(url: str, *, timeout: float = 60.0) -> _FakeHttpResponse:
        raw = bytearray(payloads[url])
        raw[0] ^= 0xFF
        return _FakeHttpResponse(bytes(raw), url)

    monkeypatch.setattr(tts_installer, "_open_url", corrupted_open)
    with pytest.raises(tts_installer.TtsInstallError, match="SHA256"):
        tts_installer.install_tts_engine(
            "kokoro",
            root=root,
            existing={"python": sys.executable},
            device="cpu",
            voice_dir=tmp_path / "voices",
            progress=lambda _p, _d, _t: None,
            cancelled=lambda: False,
        )
    assert not (root / ".stg").exists()
    assert not (root / "models" / "Kokoro").exists()


def test_cancellation_mid_download_raises_cancelled_error_and_cleans_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, payloads, _ = _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", Mock(return_value=(True, "")))

    chunks_seen = 0

    def slow_chunk_open(url: str, *, timeout: float = 60.0) -> _FakeHttpResponse:
        return _FakeHttpResponse(payloads[url], url, chunk_limit=64)

    monkeypatch.setattr(tts_installer, "_open_url", slow_chunk_open)

    def cancel_after_three_checks() -> bool:
        nonlocal chunks_seen
        chunks_seen += 1
        return chunks_seen > 5

    root = tmp_path / "root"
    with pytest.raises(tts_installer.TtsInstallCancelledError):
        tts_installer.install_tts_engine(
            "kokoro",
            root=root,
            existing={"python": sys.executable},
            device="cpu",
            voice_dir=tmp_path / "voices",
            progress=lambda _p, _d, _t: None,
            cancelled=cancel_after_three_checks,
        )

    assert not (root / ".stg").exists()
    assert not (root / "models" / "Kokoro").exists()


def test_concurrent_install_lock_rejects_overlap_and_releases_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, payloads, _ = _patch_synthetic_env(monkeypatch, tmp_path)
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", Mock(return_value=(True, "")))

    entered = threading.Event()
    release = threading.Event()

    def blocking_open(url: str, *, timeout: float = 60.0) -> _FakeHttpResponse:
        entered.set()
        release.wait(timeout=5)
        return _FakeHttpResponse(payloads[url], url)

    monkeypatch.setattr(tts_installer, "_open_url", blocking_open)

    root = tmp_path / "root"
    first_result: dict[str, str] = {}
    first_error: list[BaseException] = []

    def run_first() -> None:
        try:
            first_result.update(
                tts_installer.install_tts_engine(
                    "kokoro",
                    root=root,
                    existing={"python": sys.executable},
                    device="cpu",
                    voice_dir=tmp_path / "voices",
                    progress=lambda _p, _d, _t: None,
                    cancelled=lambda: False,
                )
            )
        except BaseException as exc:
            first_error.append(exc)

    thread = threading.Thread(target=run_first)
    thread.start()
    assert entered.wait(timeout=5)

    try:
        with pytest.raises(tts_installer.TtsInstallError, match="tiến trình cài đặt khác"):
            tts_installer.install_tts_engine(
                "kokoro",
                root=root,
                existing={"python": sys.executable},
                device="cpu",
                voice_dir=tmp_path / "voices",
                progress=lambda _p, _d, _t: None,
                cancelled=lambda: False,
            )
    finally:
        release.set()
        thread.join(timeout=10)

    assert not first_error
    assert Path(first_result["model"]).is_dir()

    # Lock is cleanly released after first install finishes; subsequent idempotent call succeeds.
    second = tts_installer.install_tts_engine(
        "kokoro",
        root=root,
        existing=first_result,
        device="cpu",
        voice_dir=tmp_path / "voices",
        progress=lambda _p, _d, _t: None,
        cancelled=lambda: False,
    )
    assert second == first_result


# ---------------------------------------------------------------------------
# 6. RC-19 P1: OmniVoice Pins, Probe Isolation, Corrupt & Backend Status
# ---------------------------------------------------------------------------


def test_omnivoice_manifest_uses_official_cpu_resolution_and_cuda_pins() -> None:
    cpu_runtime = tts_manifests.ENGINE_SPECS["omnivoice"].plans["cpu"].runtime
    cuda_runtime = tts_manifests.ENGINE_SPECS["omnivoice"].plans["cuda"].runtime
    assert cpu_runtime.pip_steps == (("omnivoice==0.2.1",),)
    assert cpu_runtime.supported_python_versions == ()

    cuda_flat = [arg for step in cuda_runtime.pip_steps for arg in step]
    assert tts_manifests.PYTORCH_CUDA_INDEX_URL in cuda_flat
    assert "torch==2.8.0" in cuda_flat
    assert "torchaudio==2.8.0" in cuda_flat
    assert "omnivoice==0.2.1" in cuda_flat
    assert cuda_runtime.supported_python_versions == ((3, 12), (3, 11), (3, 13))
    assert tts_manifests.ENGINE_SPECS["vieneu"].plans["cuda"].runtime.supported_python_versions == (
        (3, 12),
        (3, 11),
        (3, 13),
    )
    assert tts_installer._PROBE_TIMEOUT_SECONDS >= 90.0  # pyright: ignore[reportPrivateUsage]


def test_resolve_base_python_prefers_compatible_local_py_launcher_on_python_314_and_guides_when_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    fake_312 = tmp_path / "Python312" / "python.exe"
    fake_312.parent.mkdir(parents=True)
    fake_312.write_bytes(b"py312")

    monkeypatch.setattr(tts_installer.sys, "version_info", SimpleNamespace(major=3, minor=14))
    monkeypatch.setattr(tts_installer.sys, "platform", "win32")
    monkeypatch.setattr(
        tts_installer.shutil,
        "which",
        lambda name: "C:/Windows/py.exe" if name == "py" else None,
    )

    seen_cmds: list[list[str]] = []

    def fake_run(
        cmd: list[str], *, env: dict[str, str], timeout: float, cancelled: tts_installer.CancelCheck | None
    ) -> tuple[int, str, str]:
        del env, timeout, cancelled
        seen_cmds.append(list(cmd))
        if len(cmd) >= 2 and cmd[1] == "-3.12":
            return 0, json.dumps({"major": 3, "minor": 12, "exe": str(fake_312)}) + "\n", ""
        return 1, "", "not found"

    monkeypatch.setattr(tts_installer, "_run_cancellable_command", fake_run)
    resolved = tts_installer._resolve_base_python(  # pyright: ignore[reportPrivateUsage]
        ((3, 12), (3, 11), (3, 13)),
        label="OmniVoice",
    )
    assert resolved == fake_312.resolve()
    assert seen_cmds and seen_cmds[0][:2] == ["C:/Windows/py.exe", "-3.12"]

    # When no compatible local Python is installed on a 3.14 host, fail fast with actionable guidance
    monkeypatch.setattr(tts_installer, "_find_compatible_installed_python", lambda *_a, **_kw: None)
    with pytest.raises(tts_installer.TtsInstallError, match=r"3\.12.*3\.14|Python 3\.12"):
        tts_installer._resolve_base_python(  # pyright: ignore[reportPrivateUsage]
            ((3, 12), (3, 11), (3, 13)),
            label="OmniVoice",
        )


def test_probe_python_runtime_isolates_cwd_and_pythonpath_from_namespace_shadowing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A decoy 'json' directory in cwd/PYTHONPATH would break unisolated `import json` as a namespace package.
    decoy = tmp_path / "decoy"
    (decoy / "json").mkdir(parents=True)
    monkeypatch.chdir(decoy)
    monkeypatch.setenv("PYTHONPATH", str(decoy))

    req = tts_manifests.RuntimeRequirement(
        env_name="test",
        required_imports=("json",),
        required_packages_fs=(),
        pip_steps=(),
    )
    ok, detail = tts_installer._probe_python_runtime(  # pyright: ignore[reportPrivateUsage]
        Path(sys.executable),
        "test",
        "cpu",
        req,
        cancelled=None,
    )
    assert ok is True, detail


def test_describe_tts_install_rejects_corrupt_configs_markers_and_wrong_backends_and_tracks_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("default describe_tts_install listing must never spawn subprocesses or use network")

    monkeypatch.setattr(urllib.request, "urlopen", forbid)
    monkeypatch.setattr(tts_installer.subprocess, "Popen", forbid)
    monkeypatch.setattr(tts_installer.subprocess, "run", forbid)

    # 1. Corrupt OmniVoice config.json (1-byte invalid JSON '{') must NEVER report ready
    omni_py = _make_fake_venv(
        tmp_path / "omni-venv",
        ("omnivoice", "torch", "transformers", "safetensors", "soundfile"),
    )
    omni_model = tmp_path / "models" / "OmniVoice"
    for art in tts_manifests.ENGINE_SPECS["omnivoice"].plans["cpu"].direct_files:
        target = omni_model / art.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"{}" if target.suffix == ".json" else b"weights")

    # Without marker -> unverified_files
    unmarked = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
    )
    assert unmarked["status"] == "ready"
    assert unmarked["needed"] is False
    assert unmarked["runtime_marker"] == "unmanaged"
    assert unmarked["verification"] == "unverified_files"
    assert unmarked["verified"] is False

    # With valid installer ready marker -> installed_marker (still distinguishes from explicit probe)
    ready_marker = tmp_path / "omni-venv" / tts_installer._READY_MARKER  # pyright: ignore[reportPrivateUsage]
    ready_marker.write_text(json.dumps({"engine": "omnivoice", "device": "cpu"}), encoding="utf-8")
    marked = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
    )
    assert marked["status"] == "ready"
    assert marked["needed"] is False
    assert marked["runtime_marker"] == "ready"
    assert marked["verification"] == "installed_marker"
    assert marked["verified"] is False

    # Same CPU-marked OmniVoice venv requested as CUDA -> wrong_backend, needed=True
    wrong_cuda = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cuda"},
    )
    assert wrong_cuda["needed"] is True
    assert wrong_cuda["status"] == "missing_runtime"
    assert wrong_cuda["runtime_marker"] == "wrong_backend"
    assert wrong_cuda["verification"] == "unverified"

    # Corrupt ready marker JSON -> rejected
    ready_marker.write_text("{broken", encoding="utf-8")
    bad_marker = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
    )
    assert bad_marker["needed"] is True
    assert bad_marker["status"] == "missing_runtime"
    assert bad_marker["runtime_marker"] == "corrupt"

    # Restore valid marker, then corrupt root config.json to '{' -> incomplete_model, needed=True
    ready_marker.write_text(json.dumps({"engine": "omnivoice", "device": "cpu"}), encoding="utf-8")
    (omni_model / "config.json").write_text("{", encoding="utf-8")
    corrupt_omni = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
    )
    assert corrupt_omni["needed"] is True
    assert corrupt_omni["status"] == "incomplete_model"
    assert corrupt_omni["available"] is True
    assert any("config.json" in part for part in corrupt_omni["missing_parts"])

    # 2. Managed CPU Kokoro venv (bundled CPU onnxruntime.dll, no providers_cuda) requested as CUDA -> rejected
    kokoro_py = _make_fake_venv(tmp_path / "kokoro-cpu", ("sherpa_onnx", "numpy"))
    sp = tmp_path / "kokoro-cpu" / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    sherpa_lib = sp / "sherpa_onnx" / "lib"
    sherpa_lib.mkdir(parents=True, exist_ok=True)
    (sherpa_lib / "onnxruntime.dll").write_bytes(b"cpu-ort")
    kokoro_model = tmp_path / "models" / "Kokoro"
    kokoro_model.mkdir(parents=True)
    (kokoro_model / "model.onnx").write_bytes(
        _fake_onnx_bytes({"speaker_names": "af_alloy,zf_xiaobei", "n_speakers": "2"})
    )
    (kokoro_model / "voices.bin").write_bytes(b"voices")
    (kokoro_model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    (kokoro_model / "lexicon-us-en.txt").write_text("hi h i\n", encoding="utf-8")

    kokoro_cuda_cpu_venv = tts_installer.describe_tts_install(
        "kokoro",
        profile={"python": str(kokoro_py), "model": str(kokoro_model), "device": "cuda"},
    )
    assert kokoro_cuda_cpu_venv["needed"] is True
    assert kokoro_cuda_cpu_venv["available"] is False
    assert kokoro_cuda_cpu_venv["status"] == "unsupported_device"
    assert kokoro_cuda_cpu_venv["runtime_marker"] == "wrong_backend"

    # Adding a CUDA provider DLL in sherpa_onnx/lib allows a manually supplied CUDA runtime to pass FS check
    (sherpa_lib / "onnxruntime_providers_cuda.dll").write_bytes(b"cuda-ort")
    kokoro_cuda_ok = tts_installer.describe_tts_install(
        "kokoro",
        profile={"python": str(kokoro_py), "model": str(kokoro_model), "device": "cuda"},
    )
    assert kokoro_cuda_ok["needed"] is False
    assert kokoro_cuda_ok["status"] == "ready"
    assert kokoro_cuda_ok["verification"] == "unverified_files"

    # 3. CPU-only torch/version.py (`cuda = None`) requested as CUDA -> wrong_backend
    torch_venv = _make_fake_venv(
        tmp_path / "torch-cpu",
        ("omnivoice", "torch", "transformers", "safetensors", "soundfile"),
    )
    torch_sp = tmp_path / "torch-cpu" / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    (torch_sp / "torch" / "version.py").write_text("__version__ = '2.8.0+cpu'\ncuda = None\n", encoding="utf-8")
    (omni_model / "config.json").write_text("{}", encoding="utf-8")
    torch_wrong = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(torch_venv), "model": str(omni_model), "device": "cuda"},
    )
    assert torch_wrong["needed"] is True
    assert torch_wrong["status"] == "missing_runtime"
    assert torch_wrong["runtime_marker"] == "wrong_backend"

    # 4. Explicit probe_runtime=True runs _probe_python_runtime and distinguishes runtime_probed
    monkeypatch.setattr(tts_installer, "_probe_python_runtime", Mock(return_value=(True, "")))
    probed = tts_installer.describe_tts_install(
        "omnivoice",
        profile={"python": str(omni_py), "model": str(omni_model), "device": "cpu"},
        probe_runtime=True,
    )
    assert probed["status"] == "ready"
    assert probed["runtime_probed"] is True
    assert probed["verification"] == "runtime_probed"
