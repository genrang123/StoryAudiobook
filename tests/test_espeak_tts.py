"""Unit and integration tests for the deterministic offline eSpeak NG (espeak) TTS route."""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import wave
from typing import Any

import pytest

from story_audiobook.pipeline import readiness
from story_audiobook.speech import (
    espeak_japanese,
    espeak_spec,
    local_tts,
    tts_installer,
    tts_manifests,
    tts_worker,
)
from story_audiobook.web import config as web_config

EXPECTED_ESPEAK_LANGUAGES: tuple[str, ...] = (
    "en-US",
    "zh",
    "ja",
    "ko",
    "fr",
    "de",
    "es",
    "it",
    "pt",
    "ru",
    "hi",
    "th",
    "id",
)


def _make_espeak_bundle(
    root: Path,
    *,
    languages: Iterable[str] | None = None,
    include_en: bool | None = None,
    include_cmn: bool | None = None,
    include_variants: bool = True,
    include_mbrola_decoy: bool = True,
    cli_script: str | None = None,
) -> Path:
    """Create a synthetic offline eSpeak NG bundle directory."""
    root.mkdir(parents=True, exist_ok=True)
    data_dir = root / "espeak-ng-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for core_file in espeak_spec.ESPEAK_REQUIRED_DATA_FILES:
        (data_dir / core_file).write_bytes(b"espeak-core-" + core_file.encode("ascii"))

    selected: set[str]
    if languages is not None:
        selected = set(languages)
    elif include_en is not None or include_cmn is not None:
        selected = set()
        if include_en is not False:
            selected.add("en-US")
        if include_cmn is not False:
            selected.add("zh")
    else:
        selected = set(EXPECTED_ESPEAK_LANGUAGES)

    for lang_spec in espeak_spec.ESPEAK_LANGUAGE_SPECS:
        if lang_spec.language not in selected and lang_spec.espeak_lang not in selected:
            continue
        (data_dir / lang_spec.dict_name).write_bytes(f"{lang_spec.dict_name}-data".encode("ascii"))
        lang_path = data_dir.joinpath(*lang_spec.lang_rel)
        lang_path.parent.mkdir(parents=True, exist_ok=True)
        lang_path.write_text(
            f"name {lang_spec.label_prefix}\nlanguage {lang_spec.espeak_lang}\n",
            encoding="utf-8",
        )

    if include_variants:
        vdir = data_dir / "voices" / "!v"
        vdir.mkdir(parents=True, exist_ok=True)
        for variant, _ in espeak_spec.ESPEAK_VARIANTS:
            (vdir / variant).write_text(f"name {variant}\n", encoding="utf-8")

    if include_mbrola_decoy:
        mb_dir = data_dir / "voices" / "mb"
        mb_dir.mkdir(parents=True, exist_ok=True)
        (mb_dir / "mb-us1").write_text("name us-mbrola-1\n", encoding="utf-8")
        (mb_dir / "mb-jp1").write_text("name japanese-mbrola-1\n", encoding="utf-8")

    cli_name = "espeak-ng.exe" if os.name == "nt" else "espeak-ng"
    if cli_script is not None:
        (root / cli_name).write_text(cli_script, encoding="utf-8")
    else:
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


def test_espeak_manifest_is_pinned_cpu_only_ordered_and_shared() -> None:
    spec = tts_manifests.ENGINE_SPECS["espeak"]
    assert spec.engine == "espeak"
    assert spec.languages == EXPECTED_ESPEAK_LANGUAGES
    assert spec.languages is espeak_spec.ESPEAK_SUPPORTED_LANGUAGES
    assert tts_manifests.TTS_INSTALL_ENGINES["espeak"]["languages"] == list(EXPECTED_ESPEAK_LANGUAGES)
    assert spec.supported_devices == ("cpu",)
    assert spec.requires_hf_cache is False
    assert spec.requires_voice_presets is False
    assert "GPL-3.0" in spec.summary

    # Preserve shipped languages for other engines unchanged.
    assert tts_manifests.ENGINE_SPECS["vieneu"].languages == ("vi",)
    assert tts_manifests.ENGINE_SPECS["kokoro"].languages == ("en-US", "en-GB", "zh")
    assert tts_manifests.ENGINE_SPECS["supertonic"].languages == ("en",)
    assert tts_manifests.ENGINE_SPECS["omnivoice"].supports_any_language is True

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


def test_espeak_voice_discovery_lists_all_13_languages_preserves_ids_and_excludes_mbrola(
    tmp_path: Path,
) -> None:
    bundle = _make_espeak_bundle(tmp_path / "eSpeakNG", include_mbrola_decoy=True)
    voices = local_tts.discover_voice_catalog("espeak", model=bundle)
    assert voices is not None

    ids = [v.id for v in voices]
    assert len(ids) == len(set(ids)) == 13 * len(espeak_spec.ESPEAK_VARIANTS)
    assert all(not vid.startswith("mb") and "mbrola" not in vid.lower() for vid in ids)
    assert tuple(dict.fromkeys(v.language for v in voices)) == EXPECTED_ESPEAK_LANGUAGES

    # Original en-US and cmn/zh IDs and labels stay exact.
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

    # All 11 expanded canonical languages discover exact expected IDs and labels.
    for lang_spec in espeak_spec.ESPEAK_LANGUAGE_SPECS[2:]:
        lang_voices = local_tts.discover_voice_catalog("espeak", model=bundle, language=lang_spec.language)
        assert lang_voices is not None and len(lang_voices) == 8
        assert all(v.id.startswith(f"{lang_spec.id_prefix}_") for v in lang_voices)
        assert all(v.language == lang_spec.language for v in lang_voices)
        assert all(v.label.startswith(lang_spec.label_prefix) and "Formant" in v.label for v in lang_voices)
        assert all("GPL-3.0" in v.description for v in lang_voices)

    # Regional tag matching works without cross-language leakage.
    assert [v.id for v in local_tts.discover_voice_catalog("espeak", model=bundle, language="ja-JP") or []] == [
        f"espeak_ja_{code}" for code, _ in espeak_spec.ESPEAK_VARIANTS
    ]
    assert [v.id for v in local_tts.discover_voice_catalog("espeak", model=bundle, language="pt-BR") or []] == [
        f"espeak_pt_{code}" for code, _ in espeak_spec.ESPEAK_VARIANTS
    ]
    assert [v.id for v in local_tts.discover_voice_catalog("espeak", model=bundle, language="id-ID") or []] == [
        f"espeak_id_{code}" for code, _ in espeak_spec.ESPEAK_VARIANTS
    ]
    assert local_tts.discover_voice_catalog("espeak", model=bundle, language="en-GB") == []


def test_espeak_partial_and_missing_locales_only_advertise_present_files_and_report_readiness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing_bin = _make_espeak_bundle(tmp_path / "no_bin")
    for name in ("espeak-ng.exe", "espeak-ng"):
        (missing_bin / name).unlink(missing_ok=True)
    with pytest.raises(ValueError, match="espeak-ng executable"):
        tts_worker.discover_espeak_voices(missing_bin)

    missing_data = _make_espeak_bundle(tmp_path / "no_phondata")
    (missing_data / "espeak-ng-data" / "phondata").unlink()
    with pytest.raises(ValueError, match="espeak-ng-data"):
        tts_worker.discover_espeak_voices(missing_data)

    no_langs = _make_espeak_bundle(tmp_path / "no_langs", languages=())
    with pytest.raises(ValueError, match="en_dict/en-US"):
        tts_worker.discover_espeak_voices(no_langs)

    # Variant-less fallback still exposes base IDs for present locales only.
    base_only = _make_espeak_bundle(
        tmp_path / "base_only",
        languages=("en-US", "zh", "ja", "id"),
        include_variants=False,
    )
    base_voices = tts_worker.discover_espeak_voices(base_only)
    assert [v["id"] for v in base_voices] == ["espeak_en_us", "espeak_cmn", "espeak_ja", "espeak_id"]

    # Partial bundle with only ja + fr, plus half-broken ko (dict without lang) and de (empty dict).
    partial = _make_espeak_bundle(tmp_path / "partial", languages=("ja", "fr"))
    data_dir = partial / "espeak-ng-data"
    (data_dir / "ko_dict").write_bytes(b"ko-dict-only")  # missing lang/ko
    (data_dir / "de_dict").write_bytes(b"")  # empty dict
    de_lang = data_dir / "lang" / "gmw" / "de"
    de_lang.parent.mkdir(parents=True, exist_ok=True)
    de_lang.write_text("name German\nlanguage de\n", encoding="utf-8")

    partial_voices = local_tts.discover_voice_catalog("espeak", model=partial)
    assert partial_voices is not None
    assert tuple(dict.fromkeys(v.language for v in partial_voices)) == ("ja", "fr")
    assert local_tts.discover_voice_catalog("espeak", model=partial, language="ko") == []
    assert local_tts.discover_voice_catalog("espeak", model=partial, language="de") == []
    assert local_tts.discover_voice_catalog("espeak", model=partial, language="en-US") == []

    # describe_tts_install reports ready for present locales, incomplete_model for missing shipped
    # locales (on win32), unsupported_platform on non-win32, and unsupported_language for vi.
    profile = {"python": sys.executable, "model": str(partial), "device": "cpu", "hf_cache": ""}
    monkeypatch.setattr(tts_installer.sys, "platform", "win32")

    desc_ja = tts_installer.describe_tts_install("espeak", profile=profile, target_language="ja")
    desc_fr = tts_installer.describe_tts_install("espeak", profile=profile, target_language="fr")
    desc_ko = tts_installer.describe_tts_install("espeak", profile=profile, target_language="ko")
    desc_vi = tts_installer.describe_tts_install("espeak", profile=profile, target_language="vi")
    desc_gb = tts_installer.describe_tts_install("espeak", profile=profile, target_language="en-GB")

    assert desc_ja["status"] == "ready" and desc_ja["needed"] is False
    assert desc_fr["status"] == "ready" and desc_fr["needed"] is False
    assert desc_ko["status"] == "incomplete_model" and desc_ko["needed"] is True
    assert desc_ko["available"] is True
    assert any("ko_dict" in part and "lang/ko" in part for part in desc_ko["missing_parts"])
    assert desc_ko["estimated_bytes"] == tts_manifests.ENGINE_SPECS["espeak"].plans["cpu"].estimated_bytes
    assert desc_vi["status"] == "unsupported_language" and desc_vi["needed"] is False
    assert desc_vi["estimated_bytes"] == 0
    assert desc_gb["status"] == "unsupported_language" and desc_gb["needed"] is False

    monkeypatch.setattr(tts_installer.sys, "platform", "linux")
    desc_ko_linux = tts_installer.describe_tts_install("espeak", profile=profile, target_language="ko")
    assert desc_ko_linux["status"] == "unsupported_platform"
    assert desc_ko_linux["available"] is False
    assert desc_ko_linux["needed"] is True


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


def test_espeak_worker_cli_load_and_language_specific_dispatch_all_13_languages(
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
    assert len(loaded["voices"]) == 13 * len(espeak_spec.ESPEAK_VARIANTS)

    dispatch_cases: list[tuple[str, str, str, str]] = [
        ("espeak_en_us_m1", "en-US", "Hello from eSpeak NG.", "en-us+m1"),
        ("espeak_cmn_f3", "cmn", "你好，这是普通话离线测试。", "cmn+f3"),
        ("espeak_ja_m1", "ja", "あさ、ちいさなまち", "ja+m1"),
        ("espeak_ko_f1", "ko", "안녕하세요.", "ko+f1"),
        ("espeak_fr_m2", "fr", "Bonjour le monde.", "fr+m2"),
        ("espeak_de_f2", "de", "Hallo Welt.", "de+f2"),
        ("espeak_es_m3", "es", "Hola mundo.", "es+m3"),
        ("espeak_it_f3", "it", "Ciao mondo.", "it+f3"),
        ("espeak_pt_klatt", "pt", "Olá mundo.", "pt+klatt"),
        ("espeak_ru_klatt2", "ru", "Привет, мир.", "ru+klatt2"),
        ("espeak_hi_m1", "hi", "नमस्ते दुनिया।", "hi+m1"),
        ("espeak_th_f1", "th", "สวัสดีชาวโลก", "th+f1"),
        ("espeak_id_m2", "id", "Halo dunia.", "id+m2"),
    ]

    for idx, (voice_id, lang, sample_text, expected_espeak_voice) in enumerate(dispatch_cases):
        out_path = tmp_path / "out" / f"{idx}_{lang}.wav"
        res = worker.synthesize(
            {
                "text": sample_text,
                "voice_id": voice_id,
                "language": lang,
                "output_path": str(out_path),
            }
        )
        assert res["sample_rate"] == 22050
        assert out_path.is_file()
        cmd, _, stdin_bytes = seen_commands[idx + 1]
        assert expected_espeak_voice in cmd
        assert stdin_bytes == (sample_text + "\n").encode("utf-8")

    assert seen_commands[0][0][-1] == "--voices=en-us"
    assert len(seen_commands) == 1 + len(dispatch_cases)

    # Cross-language mismatch must fail closed across existing and new languages.
    for voice_id, bad_lang in (
        ("espeak_en_us_m1", "zh"),
        ("espeak_ja_m1", "ko"),
        ("espeak_fr_m2", "es"),
        ("espeak_id_m2", "hi"),
    ):
        with pytest.raises(ValueError, match="requires language compatible"):
            worker.synthesize(
                {
                    "text": "Mismatch",
                    "voice_id": voice_id,
                    "language": bad_lang,
                    "output_path": str(tmp_path / "bad.wav"),
                }
            )


def test_espeak_worker_partial_bundle_probes_discovered_non_english_locale(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A partial bundle with only ja/ko (no en-US or cmn) must probe --voices=ja, not cmn."""
    partial = _make_espeak_bundle(tmp_path / "partial_ja_ko", languages=("ja", "ko"))
    seen_probe_cmds: list[list[str]] = []

    class _FakeCompleted:
        stdout = b"Pty Language VoiceName\n 5 ja Japanese\n"
        stderr = b""
        returncode = 0

    def _fake_run(cmd: list[str], **_kwargs: Any) -> _FakeCompleted:
        seen_probe_cmds.append(list(cmd))
        return _FakeCompleted()

    monkeypatch.setattr(tts_worker.subprocess, "run", _fake_run)

    worker = tts_worker.Worker()
    loaded = worker.load({"engine": "espeak", "model_path": str(partial), "device": "cpu"})
    assert seen_probe_cmds and seen_probe_cmds[0][-1] == "--voices=ja"
    assert tuple(dict.fromkeys(v["language"] for v in loaded["voices"])) == ("ja", "ko")


def test_espeak_spec_and_worker_load_standalone_without_installed_package(tmp_path: Path) -> None:
    """Standalone external interpreter (python -I -u .../tts_worker.py) loads espeak_spec with zero deps."""
    worker_script = local_tts.worker_path()
    spec_script = worker_script.with_name("espeak_spec.py")
    assert spec_script.is_file()

    # 1. Verify espeak_spec.py loads cleanly in isolated no-site mode (-I -S) without story_audiobook.
    check_code = (
        "import importlib.util, json, pathlib, sys\n"
        "assert importlib.util.find_spec('story_audiobook') is None\n"
        "assert importlib.util.find_spec('pykakasi') is None\n"
        f"spec_path = pathlib.Path({str(spec_script)!r})\n"
        "spec = importlib.util.spec_from_file_location('espeak_spec', spec_path)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['espeak_spec'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "print(json.dumps(list(mod.ESPEAK_SUPPORTED_LANGUAGES)))\n"
    )
    isolated_env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    proc_spec = subprocess.run(
        [sys.executable, "-I", "-S", "-c", check_code],
        cwd=str(tmp_path),
        env=isolated_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc_spec.returncode == 0, proc_spec.stderr
    assert json.loads(proc_spec.stdout.strip()) == list(EXPECTED_ESPEAK_LANGUAGES)

    # 2. Verify tts_worker.py starts in isolated no-site mode (-I -S -u), loads sibling espeak_spec.py,
    # and runs discover_espeak_voices on a synthetic bundle without story_audiobook or pykakasi.
    bundle = _make_espeak_bundle(tmp_path / "standalone_bundle", languages=("ja", "id"))
    worker_check = (
        "import importlib.util, json, pathlib, sys\n"
        "assert importlib.util.find_spec('story_audiobook') is None\n"
        "assert importlib.util.find_spec('pykakasi') is None\n"
        f"wpath = pathlib.Path({str(worker_script)!r})\n"
        "spec = importlib.util.spec_from_file_location('standalone_tts_worker', wpath)\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['standalone_tts_worker'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        f"voices = mod.discover_espeak_voices(pathlib.Path({str(bundle)!r}))\n"
        "assert 'pykakasi' not in sys.modules\n"
        "print(json.dumps([v['id'] for v in voices]))\n"
    )
    proc_worker = subprocess.run(
        [sys.executable, "-I", "-S", "-u", "-c", worker_check],
        cwd=str(tmp_path),
        env=isolated_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc_worker.returncode == 0, proc_worker.stderr
    discovered_ids = json.loads(proc_worker.stdout.strip())
    assert discovered_ids == [
        *(f"espeak_ja_{code}" for code, _ in espeak_spec.ESPEAK_VARIANTS),
        *(f"espeak_id_{code}" for code, _ in espeak_spec.ESPEAK_VARIANTS),
    ]

    # 3. Verify running `python -I -S -u .../tts_worker.py` directly over JSON-lines stdio works cleanly.
    proc_stdio = subprocess.run(
        [sys.executable, "-I", "-S", "-u", str(worker_script)],
        cwd=str(tmp_path),
        env=isolated_env,
        input='{"command":"close"}\n',
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc_stdio.returncode == 0, proc_stdio.stderr
    reply = json.loads(proc_stdio.stdout.strip())
    assert reply == {"ok": True, "result": None}


def test_espeak_japanese_kanji_to_kana_conversion_and_edge_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ordinary Japanese Kanji -> accurate hiragana readings with punctuation preserved.
    assert espeak_japanese.prepare_espeak_japanese_text("朝、小さな町") == "あさ、ちいさなまち"
    assert espeak_japanese.prepare_espeak_japanese_text("こんにちは、世界！") == "こんにちは、せかい！"
    assert espeak_japanese.prepare_espeak_japanese_text("日々、人々、時々") == "ひび、ひとびと、ときどき"
    assert espeak_japanese.prepare_espeak_japanese_text("一ヶ月") == "いっかげつ"
    assert espeak_japanese.prepare_espeak_japanese_text("二〇二六年") == "にまるにろくねん"
    assert espeak_japanese.prepare_espeak_japanese_text("龍ヶ崎") == "りゅうけさき"
    assert espeak_japanese.prepare_espeak_japanese_text("〆切") == "しめせつ"

    # Common Japanese kanji variants, compatibility ideographs, and variation selectors.
    assert espeak_japanese.prepare_espeak_japanese_text("𠮷野家") == "よしのや"
    assert espeak_japanese.prepare_espeak_japanese_text("𠮷") == "きち"
    assert (
        espeak_japanese.prepare_espeak_japanese_text("髙橋さん、山﨑さんと𠮷野家へ行く。")
        == "たかはしさん、やまざきさんとよしのやへいく。"
    )
    assert (
        espeak_japanese.prepare_espeak_japanese_text("𠮟る、剝がす、充塡、神社、福岡")
        == "しかる、はがす、じゅうてん、じんじゃ、ふくおか"
    )
    assert (
        espeak_japanese.prepare_espeak_japanese_text("神\ufe00社、葛\U000e0100城市")
        == "じんじゃ、かつらぎし"
    )

    # Mixed Japanese + Katakana + spaces + Latin + numbers: non-Kanji preserved verbatim.
    mixed = "東京タワー (Tokyo Tower) は 333m です。"
    assert (
        espeak_japanese.prepare_espeak_japanese_text(mixed)
        == "とうきょうタワー (Tokyo Tower) は 333m です。"
    )
    assert (
        espeak_japanese.prepare_espeak_japanese_text("ABC-123と漢字の混在、テスト！")
        == "ABC-123とかんじのこんざい、テスト！"
    )
    assert (
        espeak_japanese.prepare_espeak_japanese_text("𠮷野家 (Yoshinoya) 24時間営業！")
        == "よしのや (Yoshinoya) 24じかんえいぎょう！"
    )

    # Kana-only text passes through unchanged without touching pykakasi.
    kana_only = "これはカタカナとひらがなだけです。"
    assert espeak_japanese.prepare_espeak_japanese_text(kana_only) == kana_only
    assert espeak_japanese.prepare_espeak_japanese_text("こんにちは、せかい！") == "こんにちは、せかい！"
    assert espeak_japanese.prepare_espeak_japanese_text("あゕいゖ") == "あかいけ"

    # Unsupported ideographs in ordinary words/sentences or standalone must fail closed with an
    # actionable ValueError instead of silently dropping characters or truncating readings.
    unsupported_cases: tuple[tuple[str, str], ...] = (
        ("テスト㐀です", "㐀"),
        ("㐀朝", "㐀"),
        ("朝㐀", "㐀"),
        ("朝、テスト㐀です。", "㐀"),
        ("𩸽定食", "𩸽"),
        ("テスト𩸽です", "𩸽"),
        ("漢字々", "々"),
        ("㐀", "㐀"),
        ("㐀、丳。", "㐀"),
        ("𩸽", "𩸽"),
        ("々", "々"),
        ("〻", "〻"),
        ("仝", "仝"),
    )
    for bad_text, expected_char in unsupported_cases:
        with pytest.raises(ValueError, match="kana") as exc_info:
            espeak_japanese.prepare_espeak_japanese_text(bad_text)
        msg = str(exc_info.value)
        assert expected_char in msg
        assert "OmniVoice" in msg or "giọng đọc cục bộ khác" in msg

    # Malformed or truncated converter mappings are rejected in one pass before synthesis.
    class _BrokenConverter:
        def __init__(self, payload: Any) -> None:
            self._payload = payload

        def convert(self, _text: str) -> Any:
            return self._payload

    for bad_payload in (
        [{"orig": "朝", "hira": "あさ"}],  # drops trailing character of "朝町"
        [{"orig": "朝町", "hira": "あさ町"}],  # leaks raw Kanji into hira
        [{"orig": "朝町", "hira": "   "}],  # blank reading
        [{"orig": "朝町"}],  # missing hira
        ["not-a-dict"],  # malformed entry
    ):
        monkeypatch.setattr(espeak_japanese, "_kakasi_converter", _BrokenConverter(bad_payload))
        with pytest.raises(ValueError, match="kana"):
            espeak_japanese.prepare_espeak_japanese_text("朝町")

    monkeypatch.setattr(espeak_japanese, "_kakasi_converter", _BrokenConverter("not-a-list"))
    with pytest.raises(RuntimeError, match="pykakasi"):
        espeak_japanese.prepare_espeak_japanese_text("朝町")

    # Thread-safe lazy reuse across concurrent preview calls initializes pykakasi once.
    monkeypatch.setattr(espeak_japanese, "_kakasi_converter", None)
    init_count = 0
    real_import = espeak_japanese.importlib.import_module
    real_pykakasi = real_import("pykakasi")

    class _CountingPykakasi:
        @staticmethod
        def kakasi() -> Any:
            nonlocal init_count
            init_count += 1
            return real_pykakasi.kakasi()

    def _counting_import(name: str) -> Any:
        if name == "pykakasi":
            return _CountingPykakasi
        return real_import(name)

    monkeypatch.setattr(espeak_japanese.importlib, "import_module", _counting_import)

    # Kana-only call must NOT trigger pykakasi initialization.
    assert espeak_japanese.prepare_espeak_japanese_text("あさ、ちいさなまち") == "あさ、ちいさなまち"
    assert espeak_japanese.prepare_espeak_japanese_text("あゕいゖ") == "あかいけ"
    assert init_count == 0

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                espeak_japanese.prepare_espeak_japanese_text,
                ["朝、小さな町"] * 12,
            )
        )
    assert results == ["あさ、ちいさなまち"] * 12
    assert init_count == 1

    # Missing pykakasi must fail loudly (no silent fallback to English/raw Kanji),
    # while kana-only text still succeeds.
    monkeypatch.setattr(espeak_japanese, "_kakasi_converter", None)

    def _missing_pykakasi(name: str) -> Any:
        if name == "pykakasi":
            raise ModuleNotFoundError("No module named 'pykakasi'")
        return real_import(name)

    monkeypatch.setattr(espeak_japanese.importlib, "import_module", _missing_pykakasi)
    with pytest.raises(RuntimeError, match="pykakasi"):
        espeak_japanese.prepare_espeak_japanese_text("朝、小さな町")
    assert espeak_japanese.prepare_espeak_japanese_text("あさ、ちいさなまち") == "あさ、ちいさなまち"


def test_tts_session_applies_japanese_kana_conversion_only_for_japanese_espeak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Host TtsSession converts Kanji only for espeak+ja; other languages and engines stay unmodified."""
    recorded_path = tmp_path / "recorded.jsonl"
    fake_worker = tmp_path / "fake_worker.py"
    fake_worker.write_text(
        f"""
import json, os, struct, sys, wave
from pathlib import Path

LOG = Path({str(recorded_path)!r})
VOICES = {{
    "espeak": [
        {{"id": "espeak_ja_m1", "label": "eSpeak Japanese Male 1 (Formant)", "language": "ja"}},
        {{"id": "espeak_cmn_m1", "label": "eSpeak Mandarin Male 1 (Formant)", "language": "zh"}},
        {{"id": "espeak_en_us_m1", "label": "eSpeak US Male 1 (Formant)", "language": "en-US"}},
    ],
    "vieneu": [
        {{"id": "vieneu_vi", "label": "VieNeu VI", "language": "vi"}},
    ],
    "omnivoice": [
        {{"id": "omni_ja", "label": "Omni JA", "language": "ja"}},
    ],
    "kokoro": [
        {{"id": "jf_alpha", "label": "Alpha (Japanese, Female)", "language": "ja"}},
    ],
}}

def reply(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\\n")
    sys.stdout.flush()

engine = ""
for line in sys.stdin:
    req = json.loads(line)
    cmd = req.get("command")
    if cmd == "load":
        engine = req["engine"]
        reply({{"ok": True, "result": {{"sample_rate": 22050, "device": "cpu", "voices": VOICES[engine]}}}})
    elif cmd == "synthesize":
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({{
                "engine": engine,
                "voice_id": req["voice_id"],
                "language": req["language"],
                "text": req["text"],
            }}, ensure_ascii=False) + "\\n")
        out = Path(req["output_path"])
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(22050)
            wf.writeframes(struct.pack("<400h", *([1200] * 400)))
        reply({{"ok": True, "result": {{"output_path": str(out), "sample_rate": 22050}}}})
    elif cmd == "close":
        reply({{"ok": True, "result": None}})
        break
""",
        encoding="utf-8",
    )
    def _fake_worker_path(_path: Path | str | None = None) -> Path:
        return fake_worker

    monkeypatch.setattr(local_tts, "worker_path", _fake_worker_path)

    model_dir = tmp_path / "model"
    model_dir.mkdir()
    hf_cache_dir = tmp_path / "hf-cache"
    hf_cache_dir.mkdir()
    voice_dir = tmp_path / "omni-voices"
    voice_dir.mkdir()

    # 1. eSpeak JA converts Kanji (including common variants like 𠮷野家) -> kana, stops before
    # synthesis on unsupported ideographs, and leaves eSpeak ZH/EN and kana-only JA untouched.
    espeak_cfg = local_tts.TtsConfig(engine="espeak", python=Path(sys.executable), model=model_dir)
    blocked_out = tmp_path / "espeak_ja_blocked.wav"
    with local_tts.TtsSession(espeak_cfg, timeout=20) as session:
        session.synthesize("朝、小さな町", "espeak_ja_m1", "ja", tmp_path / "espeak_ja_kanji.wav")
        session.synthesize("𠮷野家", "espeak_ja_m1", "ja", tmp_path / "espeak_ja_variant.wav")
        with pytest.raises(ValueError, match="kana"):
            session.synthesize("テスト㐀です", "espeak_ja_m1", "ja", blocked_out)
        assert not blocked_out.exists()
        session.synthesize("こんにちは、せかい！", "espeak_ja_m1", "ja-JP", tmp_path / "espeak_ja_kana.wav")
        session.synthesize("你好，世界！", "espeak_cmn_m1", "zh", tmp_path / "espeak_zh.wav")
        session.synthesize("Hello world.", "espeak_en_us_m1", "en-US", tmp_path / "espeak_en.wav")

    # 2. VieNeu VI receives Vietnamese text unmodified.
    vieneu_cfg = local_tts.TtsConfig(
        engine="vieneu",
        python=Path(sys.executable),
        model=model_dir,
        hf_cache=hf_cache_dir,
    )
    with local_tts.TtsSession(vieneu_cfg, timeout=20) as session:
        session.synthesize("Xin chào, thế giới!", "vieneu_vi", "vi", tmp_path / "vieneu_vi.wav")

    # 3. OmniVoice JA receives raw Japanese Kanji unmodified.
    omni_cfg = local_tts.TtsConfig(
        engine="omnivoice",
        python=Path(sys.executable),
        model=model_dir,
        voice_dir=voice_dir,
    )
    with local_tts.TtsSession(omni_cfg, timeout=20) as session:
        session.synthesize("朝、小さな町", "omni_ja", "ja", tmp_path / "omni_ja.wav")

    # 4. Kokoro JA receives raw Japanese Kanji unmodified.
    kokoro_cfg = local_tts.TtsConfig(engine="kokoro", python=Path(sys.executable), model=model_dir)
    with local_tts.TtsSession(kokoro_cfg, timeout=20) as session:
        session.synthesize("朝、小さな町", "jf_alpha", "ja", tmp_path / "kokoro_ja.wav")

    events = [json.loads(line) for line in recorded_path.read_text(encoding="utf-8").splitlines()]
    assert events == [
        {"engine": "espeak", "voice_id": "espeak_ja_m1", "language": "ja", "text": "あさ、ちいさなまち"},
        {"engine": "espeak", "voice_id": "espeak_ja_m1", "language": "ja", "text": "よしのや"},
        {"engine": "espeak", "voice_id": "espeak_ja_m1", "language": "ja-JP", "text": "こんにちは、せかい！"},
        {"engine": "espeak", "voice_id": "espeak_cmn_m1", "language": "zh", "text": "你好，世界！"},
        {"engine": "espeak", "voice_id": "espeak_en_us_m1", "language": "en-US", "text": "Hello world."},
        {"engine": "vieneu", "voice_id": "vieneu_vi", "language": "vi", "text": "Xin chào, thế giới!"},
        {"engine": "omnivoice", "voice_id": "omni_ja", "language": "ja", "text": "朝、小さな町"},
        {"engine": "kokoro", "voice_id": "jf_alpha", "language": "ja", "text": "朝、小さな町"},
    ]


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
        languages=espeak_spec.ESPEAK_SUPPORTED_LANGUAGES,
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
            local_tts.Voice(
                id=f"{spec.id_prefix}_m1",
                label=f"{spec.label_prefix} Male 1 (Formant)",
                language=spec.language,
            )
            for spec in espeak_spec.ESPEAK_LANGUAGE_SPECS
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

    for lang in (*EXPECTED_ESPEAK_LANGUAGES, "en", "cmn", "ja-JP", "pt-BR", "id-ID"):
        desc = tts_installer.describe_tts_install("espeak", profile=profile, target_language=lang)
        assert desc["status"] == "ready" and desc["needed"] is False, (lang, desc)

    desc_vi = tts_installer.describe_tts_install("espeak", profile=profile, target_language="vi")
    desc_cuda = tts_installer.describe_tts_install("espeak", profile=profile, device="cuda")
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
