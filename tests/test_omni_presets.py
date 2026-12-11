from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import wave

import pytest

from story_audiobook.speech import espeak_spec, local_tts, omni_presets
from story_audiobook.speech.omni_presets import (
    OMNI_EMOTIONS,
    OMNI_SUPPORTED_LANGUAGES,
    OmniPresetConflictError,
    OmniSample,
    create_omni_preset,
    delete_omni_preset,
    get_omni_preset,
    migrate_legacy_omni_presets,
    normalize_supported_languages,
    omni_voice_dir_digest,
    read_omni_samples,
    update_omni_preset,
    validate_omni_preset_name,
)


def _write_pcm_wav(path: Path, *, sample_value: int = 1000, frames: int = 800, rate: int = 8000, channels: int = 1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{frames * channels}h", *([sample_value] * (frames * channels))))
    return path


def _make_sample_bundle(root: Path) -> dict[str, Path]:
    return {
        "neutral": _write_pcm_wav(root / "src_neutral.wav", sample_value=100),
        "happy": _write_pcm_wav(root / "src_happy.wav", sample_value=200),
        "sad": _write_pcm_wav(root / "src_sad.wav", sample_value=300),
        "angry": _write_pcm_wav(root / "src_angry.wav", sample_value=400),
    }


def _write_legacy_folder(
    voice_dir: Path,
    folder_id: str,
    metadata: dict[str, object],
    *,
    wav_bytes: bytes | None = None,
    mtime_ns: int | None = None,
) -> Path:
    folder = voice_dir / folder_id
    folder.mkdir(parents=True, exist_ok=True)
    wav_path = folder / "reference.wav"
    if wav_bytes is None:
        _write_pcm_wav(wav_path, sample_value=int(folder_id[:2], 16) + 1)
    else:
        wav_path.write_bytes(wav_bytes)
    meta_path = folder / "voice.json"
    meta_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    if mtime_ns is not None:
        os.utime(meta_path, ns=(mtime_ns, mtime_ns))
    return folder


def _catalog_signature(samples: list[OmniSample]) -> dict[str, tuple[str, str, str, str, str, str, bytes]]:
    return {
        s.id: (
            s.label,
            s.language,
            s.description,
            s.sample_text,
            s.base_voice_id,
            s.emotion,
            s.preview.read_bytes(),
        )
        for s in samples
    }


def test_omni_presets_is_stdlib_only_and_importable_standalone() -> None:
    module_path = Path(omni_presets.__file__).resolve()
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in sys.stdlib_module_names, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "Relative imports break standalone worker import"
            assert node.module is not None
            top = node.module.split(".", 1)[0]
            assert top in sys.stdlib_module_names, f"Non-stdlib import: {node.module}"

    spec = importlib.util.spec_from_file_location("_standalone_omni_presets_check", module_path)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = loaded
    try:
        spec.loader.exec_module(loaded)
        assert callable(loaded.read_omni_samples)
        assert callable(loaded.create_omni_preset)
        assert callable(loaded.get_omni_preset)
        assert callable(loaded.update_omni_preset)
        assert callable(loaded.delete_omni_preset)
        assert callable(loaded.migrate_legacy_omni_presets)
        assert callable(loaded.normalize_supported_languages)
        assert len(loaded.OMNI_SUPPORTED_LANGUAGES) == 14
        assert loaded.normalize_supported_languages('["vi", "en-US", "vi"]') == ("vi", "en")
        assert issubclass(loaded.OmniPresetConflictError, Exception)
    finally:
        sys.modules.pop(spec.name, None)

    # Also verify isolated no-site subprocess import (worker contract without story_audiobook package).
    probe = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('omni_presets', {str(module_path)!r})\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "sys.modules['omni_presets'] = mod\n"
        "spec.loader.exec_module(mod)\n"
        "assert mod.OMNI_SUPPORTED_LANGUAGES[0] == 'vi' and len(mod.OMNI_SUPPORTED_LANGUAGES) == 14\n"
        "assert mod.normalize_supported_languages(['EN', 'vi']) == ('en', 'vi')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-I", "-S", "-c", probe],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Isolated standalone import failed:\n{proc.stderr}"


def test_create_and_read_grouped_preset_physical_layout_and_pipeline_contract(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    base_id = create_omni_preset(voice_dir, "  Nam  ", sources, language="vi-VN")
    assert len(base_id) == 32

    preset_dir = voice_dir / "Nam"
    assert preset_dir.is_dir()
    assert {p.name for p in preset_dir.iterdir()} == {
        "neutral.wav",
        "happy.wav",
        "sad.wav",
        "angry.wav",
        "voice.json",
    }
    for emotion in OMNI_EMOTIONS:
        assert (preset_dir / f"{emotion}.wav").read_bytes() == sources[emotion].read_bytes()

    manifest = json.loads((preset_dir / "voice.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "grouped"
    assert manifest["version"] == 1
    assert manifest["id"] == base_id
    assert manifest["label"] == "Nam"
    assert manifest["language"] == "vi-vn"
    assert manifest["sample_text"] == ""
    assert manifest["base_audio"] == "neutral.wav"
    for emotion in OMNI_EMOTIONS:
        assert manifest["samples"][emotion]["sample_text"] == ""
        assert manifest["samples"][emotion]["file"] == f"{emotion}.wav"

    samples = read_omni_samples(voice_dir)
    bases = [s for s in samples if not s.base_voice_id and not s.emotion]
    variants = [s for s in samples if s.base_voice_id]

    assert len(bases) == 1
    base = bases[0]
    assert base.id == base_id
    assert base.label == "Nam"
    assert base.language == "vi-vn"
    assert base.description == ""
    assert base.sample_text == ""
    assert base.preview == preset_dir / "neutral.wav"

    assert [v.emotion for v in variants] == list(OMNI_EMOTIONS)
    assert len({s.id for s in samples}) == 5
    for variant in variants:
        assert variant.base_voice_id == base_id
        assert variant.id != base_id
        assert variant.language == "vi-vn"
        assert variant.sample_text == ""
        assert variant.preview == preset_dir / f"{variant.emotion}.wav"
        assert variant.emotion in variant.label and variant.label != base.label

    # Verify compatibility with local_tts.parse_voice_metadata and pipeline emotion lookup.
    for sample in samples:
        parsed = local_tts.parse_voice_metadata(
            {
                "id": sample.id,
                "label": sample.label,
                "language": sample.language,
                "description": sample.description,
                "sample_text": sample.sample_text,
                "preview": str(sample.preview),
                "base_voice_id": sample.base_voice_id,
                "emotion": sample.emotion,
            }
        )
        assert parsed.id == sample.id
        assert parsed.base_voice_id == sample.base_voice_id
        assert parsed.emotion == sample.emotion

    # Reads must never mutate disk.
    snapshot_before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in voice_dir.rglob("*") if p.is_file()}
    assert read_omni_samples(voice_dir) == samples
    snapshot_after = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in voice_dir.rglob("*") if p.is_file()}
    assert snapshot_after == snapshot_before


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "a" * 81,
        ".",
        "..",
        ".hidden",
        "Nam.",
        "Nam .",
        "Nam/Sub",
        "Nam\\Sub",
        "Nam:Warm",
        "Nam*1",
        "Nam?1",
        'Nam"1',
        "Nam<1>",
        "Nam|1",
        "Nam\n1",
        "Nam\t1",
        "Nam\x001",
        "CON",
        "con",
        "PRN",
        "AUX",
        "NUL",
        "nul.wav",
        "COM1",
        "com9.txt",
        "LPT1",
        "LPT9",
        "COM\u00b9",
    ],
)
def test_create_omni_preset_rejects_invalid_names_without_touching_disk(tmp_path: Path, bad_name: str) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    with pytest.raises(ValueError):
        validate_omni_preset_name(bad_name)
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, bad_name, sources)
    assert not voice_dir.exists()


def test_create_omni_preset_rejects_invalid_bundles_and_languages(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    # Missing required neutral key
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {k: v for k, v in sources.items() if k != "neutral"})

    # Empty neutral sequence, non-Path string, None, and multi-clip optional emotion
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {"neutral": []})
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {"neutral": str(sources["neutral"])})  # type: ignore[dict-item]
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {"neutral": sources["neutral"], "happy": None})  # type: ignore[dict-item]
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {"neutral": sources["neutral"], "happy": []})
    with pytest.raises(ValueError):
        create_omni_preset(
            voice_dir,
            "Nam",
            {"neutral": sources["neutral"], "happy": [sources["happy"], sources["sad"]]},
        )

    # Extra / wrong-cased key
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "excited": sources["neutral"]})
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**{k: v for k, v in sources.items() if k != "neutral"}, "Neutral": sources["neutral"]})

    # Invalid language
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", sources, language="123-bad")

    # Missing file
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "sad": tmp_path / "missing.wav"})

    # Directory instead of file
    subdir = tmp_path / "dir.wav"
    subdir.mkdir()
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "sad": subdir})

    # Empty file
    empty_wav = tmp_path / "empty.wav"
    empty_wav.write_bytes(b"")
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "sad": empty_wav})

    # Non-WAV garbage
    garbage = tmp_path / "garbage.wav"
    garbage.write_bytes(b"not a wav file at all")
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "sad": garbage})

    # Zero-frame WAV
    zero_frames = tmp_path / "zero.wav"
    with wave.open(str(zero_frames), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"")
    with pytest.raises(ValueError):
        create_omni_preset(voice_dir, "Nam", {**sources, "sad": zero_frames})

    assert not voice_dir.exists()


def test_create_omni_preset_detects_case_unicode_and_legacy_label_conflicts(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    base_id = create_omni_preset(voice_dir, "N\u0169 B\u1eafc", sources)
    assert base_id

    # Exact, case-insensitive, and NFD equivalent names must all raise FileExistsError.
    for conflicting in ("N\u0169 B\u1eafc", "n\u0169 b\u1eafc", "N\u0168 B\u1eaeC", "Nu\u0303 Ba\u0306\u0301c"):
        with pytest.raises(FileExistsError):
            create_omni_preset(voice_dir, conflicting, sources)

    # Conflict against existing legacy preset label (even though legacy folder is a UUID).
    _write_legacy_folder(
        voice_dir,
        "a" * 32,
        {"label": "Giọng Cổ Điển", "language": "vi", "text": "Xin chào."},
    )
    with pytest.raises(FileExistsError):
        create_omni_preset(voice_dir, "giọng cổ điển", sources)

    # Conflict against an existing arbitrary directory on disk (never overwrite).
    stray_dir = voice_dir / "ExistingFolder"
    stray_dir.mkdir()
    marker = stray_dir / "keep.txt"
    marker.write_text("do-not-overwrite", encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_omni_preset(voice_dir, "existingfolder", sources)
    assert marker.read_text(encoding="utf-8") == "do-not-overwrite"

    # Zero leftover staging or lock artifacts.
    assert not any(p.name.startswith(".") for p in voice_dir.iterdir())


def test_create_omni_preset_is_atomic_under_concurrent_race_and_rename_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    # Concurrent race on conflicting case variants of the same name.
    candidates = ["Nam", "nam", "NAM", "Nam", "nAm", "NaM", "nam", "NAM"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(create_omni_preset, voice_dir, name, sources) for name in candidates]
        successes: list[str] = []
        conflicts = 0
        for fut in futures:
            try:
                successes.append(fut.result())
            except FileExistsError:
                conflicts += 1

    assert len(successes) == 1
    assert conflicts == 7
    assert not any(p.name.startswith(".") for p in voice_dir.iterdir())
    samples = read_omni_samples(voice_dir)
    assert len([s for s in samples if not s.base_voice_id]) == 1
    assert len(samples) == 5

    # Concurrent race on distinct names: all succeed cleanly.
    distinct_names = [f"Speaker {idx}" for idx in range(6)]

    def _create_one(preset_name: str) -> str:
        return create_omni_preset(voice_dir, preset_name, sources)

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(_create_one, distinct_names))
    assert len(set(ids)) == 6
    assert not any(p.name.startswith(".") for p in voice_dir.iterdir())

    # Failure during publish leaves no staging directory or partial preset.
    real_rename = os.rename

    def failing_rename(src: object, dst: object) -> None:
        if ".creating-" in str(src):
            raise OSError("simulated disk failure")
        real_rename(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(omni_presets.os, "rename", failing_rename)
    with pytest.raises(OSError, match="simulated disk failure"):
        create_omni_preset(voice_dir, "NeverPublished", sources)
    assert not (voice_dir / "NeverPublished").exists()
    assert not any(p.name.startswith(".creating-") for p in voice_dir.iterdir())


def test_manual_named_folder_without_manifest_produces_stable_deterministic_ids(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    manual = voice_dir / "Nam Thủ Công"
    _write_pcm_wav(manual / "neutral.wav", sample_value=11)
    _write_pcm_wav(manual / "happy.wav", sample_value=22)
    _write_pcm_wav(manual / "sad.wav", sample_value=33)
    _write_pcm_wav(manual / "angry.wav", sample_value=44)
    (manual / "notes.txt").write_text("ignored", encoding="utf-8")
    _write_pcm_wav(manual / "excited.wav", sample_value=55)

    # Partial manual folder with only neutral.wav.
    solo = voice_dir / "Solo Neutral"
    _write_pcm_wav(solo / "neutral.wav", sample_value=66)

    # Incomplete manual folder missing neutral.wav -> skipped safely.
    incomplete = voice_dir / "NoNeutral"
    _write_pcm_wav(incomplete / "happy.wav", sample_value=77)

    first = read_omni_samples(voice_dir)
    second = read_omni_samples(voice_dir)
    assert first == second

    # Must not write voice.json or any file during read.
    assert not (manual / "voice.json").exists()
    assert not (solo / "voice.json").exists()

    bases = {s.label: s for s in first if not s.base_voice_id}
    assert set(bases) == {"Nam Thủ Công", "Solo Neutral"}
    assert bases["Nam Thủ Công"].sample_text == ""
    assert bases["Nam Thủ Công"].language == "vi"
    assert bases["Nam Thủ Công"].preview == manual / "neutral.wav"

    manual_variants = [s for s in first if s.base_voice_id == bases["Nam Thủ Công"].id]
    assert [v.emotion for v in manual_variants] == list(OMNI_EMOTIONS)
    assert all(v.sample_text == "" for v in manual_variants)

    solo_variants = [s for s in first if s.base_voice_id == bases["Solo Neutral"].id]
    assert [v.emotion for v in solo_variants] == ["neutral"]
    assert solo_variants[0].preview == solo / "neutral.wav"


def test_legacy_reader_preserves_ids_metadata_oldest_conflict_and_ignores_invalid_orphans(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    base_id = "1" * 32
    standalone_id = "2" * 32

    _write_legacy_folder(
        voice_dir,
        base_id,
        {"label": "An", "language": "vi", "text": "Xin chào.", "description": "Trầm ấm"},
        wav_bytes=b"RIFF-BASE",
        mtime_ns=1_000_000_000,
    )
    _write_legacy_folder(
        voice_dir,
        standalone_id,
        {"label": "Alex", "language": "en-us", "text": "Hello."},
        wav_bytes=b"RIFF-EN",
        mtime_ns=1_000_000_001,
    )
    # Four valid emotion variants, including variant with compatible regional tag vi-vn.
    for idx, (emotion, lang) in enumerate(
        [("neutral", "vi"), ("angry", "vi"), ("sad", "vi-vn"), ("happy", "vi")],
        start=3,
    ):
        _write_legacy_folder(
            voice_dir,
            f"{idx}" * 32,
            {
                "label": f"An ({emotion})",
                "language": lang,
                "text": f"Mẫu {emotion}",
                "description": f"desc-{emotion}",
                "base_voice_id": base_id,
                "emotion": emotion,
            },
            wav_bytes=f"RIFF-{emotion}".encode(),
            mtime_ns=1_000_000_000 + idx,
        )
    # Newer duplicate sad -> ignored in favor of older.
    _write_legacy_folder(
        voice_dir,
        "9" * 32,
        {
            "label": "An (sad newer)",
            "language": "vi",
            "text": "Mẫu sad mới",
            "base_voice_id": base_id,
            "emotion": "sad",
        },
        wav_bytes=b"RIFF-SAD-NEW",
        mtime_ns=2_000_000_000,
    )
    # Orphan variant pointing to missing base -> ignored.
    _write_legacy_folder(
        voice_dir,
        "a" * 32,
        {"label": "Orphan", "language": "vi", "text": "Hi", "base_voice_id": "f" * 32, "emotion": "sad"},
        wav_bytes=b"RIFF-ORPHAN",
    )
    # Language mismatch variant -> ignored.
    _write_legacy_folder(
        voice_dir,
        "b" * 32,
        {"label": "WrongLang", "language": "en", "text": "Hi", "base_voice_id": base_id, "emotion": "happy"},
        wav_bytes=b"RIFF-WRONGLANG",
    )
    # Corrupt JSON, empty text, loose files, hidden backup -> all ignored safely.
    bad_json = voice_dir / ("c" * 32)
    bad_json.mkdir()
    (bad_json / "reference.wav").write_bytes(b"RIFF")
    (bad_json / "voice.json").write_text("{corrupt", encoding="utf-8")
    _write_legacy_folder(
        voice_dir,
        "d" * 32,
        {"label": "EmptyText", "language": "vi", "text": "   "},
        wav_bytes=b"RIFF-EMPTYTEXT",
    )
    (voice_dir / "stray.wav").write_bytes(b"RIFF-STRAY")
    (voice_dir / "voice.json").write_text('{"label":"root-stray"}', encoding="utf-8")
    hidden = voice_dir / ".legacy-backup" / ("e" * 32)
    hidden.mkdir(parents=True)
    (hidden / "reference.wav").write_bytes(b"RIFF-HIDDEN")
    (hidden / "voice.json").write_text(json.dumps({"label": "Hidden", "language": "vi", "text": "Hidden"}), encoding="utf-8")

    samples = read_omni_samples(voice_dir)
    assert [(s.id, s.label, s.language, s.description, s.sample_text, s.base_voice_id, s.emotion) for s in samples] == [
        (base_id, "An", "vi", "Trầm ấm", "Xin chào.", "", ""),
        (standalone_id, "Alex", "en-us", "", "Hello.", "", ""),
        ("3" * 32, "An (neutral) [neutral]", "vi", "desc-neutral", "Mẫu neutral", base_id, "neutral"),
        ("4" * 32, "An (angry) [angry]", "vi", "desc-angry", "Mẫu angry", base_id, "angry"),
        ("5" * 32, "An (sad) [sad]", "vi-vn", "desc-sad", "Mẫu sad", base_id, "sad"),
        ("6" * 32, "An (happy) [happy]", "vi", "desc-happy", "Mẫu happy", base_id, "happy"),
    ]


def test_path_traversal_symlinks_and_windows_junctions_are_blocked(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_wav = _write_pcm_wav(outside / "secret.wav", sample_value=999)

    # Grouped folder attempting path traversal in base_audio -> skipped entirely.
    evil_base = voice_dir / "EvilBase"
    evil_base.mkdir()
    (evil_base / "voice.json").write_text(
        json.dumps(
            {
                "format": "grouped",
                "version": 1,
                "id": "evilbase000000000000000000000001",
                "label": "EvilBase",
                "language": "vi",
                "base_audio": "../outside/secret.wav",
            }
        ),
        encoding="utf-8",
    )

    # Grouped folder with valid base_audio but path traversal in happy sample -> happy skipped, base safe.
    evil_variant = voice_dir / "EvilVariant"
    evil_variant.mkdir()
    _write_pcm_wav(evil_variant / "neutral.wav", sample_value=123)
    (evil_variant / "voice.json").write_text(
        json.dumps(
            {
                "format": "grouped",
                "version": 1,
                "id": "evilvar0000000000000000000000001",
                "label": "EvilVariant",
                "language": "vi",
                "base_audio": "neutral.wav",
                "samples": {
                    "neutral": {"file": "neutral.wav"},
                    "happy": {"file": "../outside/secret.wav"},
                    "sad": {"file": str(outside_wav)},
                },
            }
        ),
        encoding="utf-8",
    )

    # External preset directory linked into voice_dir via junction (Windows) or symlink (POSIX).
    ext_preset = outside / "ExternalPreset"
    _write_pcm_wav(ext_preset / "neutral.wav", sample_value=321)
    link_target = voice_dir / "LinkedPreset"
    link_created = False
    if os.name == "nt":
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link_target), str(ext_preset)],
            capture_output=True,
            text=True,
            check=False,
        )
        link_created = proc.returncode == 0
    else:
        try:
            os.symlink(ext_preset, link_target, target_is_directory=True)
            link_created = True
        except OSError:
            link_created = False

    assert link_created, "Expected directory junction/symlink creation to succeed in test environment"

    samples = read_omni_samples(voice_dir)
    labels = {s.label for s in samples}
    assert "EvilBase" not in labels
    assert "LinkedPreset" not in labels
    assert "EvilVariant" in labels
    ev_variants = [s for s in samples if s.base_voice_id == "evilvar0000000000000000000000001"]
    assert [v.emotion for v in ev_variants] == ["neutral"]


def test_migrate_legacy_preserves_ids_metadata_distinct_base_audio_and_is_idempotent(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()

    # Speaker 1: legacy base audio DIFFERS from legacy neutral audio -> must keep base.wav + 4 emotions.
    sp1_base = "1" * 32
    _write_legacy_folder(
        voice_dir,
        sp1_base,
        {"label": "An", "language": "vi", "text": "Câu gốc của An.", "description": "Giọng trầm"},
        wav_bytes=b"RIFF-SP1-BASE-DISTINCT",
        mtime_ns=1_000_000_000,
    )
    for idx, emotion in enumerate(OMNI_EMOTIONS, start=2):
        _write_legacy_folder(
            voice_dir,
            f"{idx}" * 32,
            {
                "label": f"An ({emotion})",
                "language": "vi-vn" if emotion == "sad" else "vi",
                "text": f"Lời {emotion}",
                "description": f"desc-{emotion}",
                "base_voice_id": sp1_base,
                "emotion": emotion,
            },
            wav_bytes=f"RIFF-SP1-{emotion}".encode(),
            mtime_ns=1_000_000_000 + idx,
        )

    # Speaker 2: legacy base audio EQUALS legacy neutral audio -> shares neutral.wav, keeps both transcripts.
    sp2_base = "a" * 32
    shared_neutral_bytes = b"RIFF-SP2-SHARED-NEUTRAL"
    _write_legacy_folder(
        voice_dir,
        sp2_base,
        {"label": "Bình", "language": "vi", "text": "Lời gốc Bình."},
        wav_bytes=shared_neutral_bytes,
        mtime_ns=1_000_000_010,
    )
    _write_legacy_folder(
        voice_dir,
        "b" * 32,
        {
            "label": "Bình (neutral)",
            "language": "vi",
            "text": "Lời neutral Bình.",
            "base_voice_id": sp2_base,
            "emotion": "neutral",
        },
        wav_bytes=shared_neutral_bytes,
        mtime_ns=1_000_000_011,
    )
    _write_legacy_folder(
        voice_dir,
        "c" * 32,
        {
            "label": "Bình (happy)",
            "language": "vi",
            "text": "Lời happy Bình.",
            "base_voice_id": sp2_base,
            "emotion": "happy",
        },
        wav_bytes=b"RIFF-SP2-HAPPY",
        mtime_ns=1_000_000_012,
    )

    # Speaker 3: standalone legacy base with no variants.
    sp3_base = "d" * 32
    _write_legacy_folder(
        voice_dir,
        sp3_base,
        {"label": "Solo", "language": "en", "text": "Solo base."},
        wav_bytes=b"RIFF-SP3-SOLO",
        mtime_ns=1_000_000_020,
    )

    before_sig = _catalog_signature(read_omni_samples(voice_dir))

    report1 = migrate_legacy_omni_presets(voice_dir)
    assert len(report1.migrated) == 3
    assert report1.backup_dir == voice_dir / ".legacy-backup"
    assert report1.backup_dir is not None and report1.backup_dir.is_dir()

    # Speaker 1 preserved distinct base.wav + all 4 emotions.
    sp1_dir = voice_dir / "An"
    assert {p.name for p in sp1_dir.iterdir()} == {
        "base.wav",
        "neutral.wav",
        "happy.wav",
        "sad.wav",
        "angry.wav",
        "voice.json",
    }
    assert (sp1_dir / "base.wav").read_bytes() == b"RIFF-SP1-BASE-DISTINCT"
    assert (sp1_dir / "neutral.wav").read_bytes() == b"RIFF-SP1-neutral"

    # Speaker 2 shared neutral.wav (no duplicate base.wav).
    sp2_dir = voice_dir / "Bình"
    assert {p.name for p in sp2_dir.iterdir()} == {"neutral.wav", "happy.wav", "voice.json"}

    # Speaker 3 kept base.wav without inventing variants.
    sp3_dir = voice_dir / "Solo"
    assert {p.name for p in sp3_dir.iterdir()} == {"base.wav", "voice.json"}

    # All original legacy UUID folders moved into hidden .legacy-backup outside discovery.
    assert not (voice_dir / sp1_base).exists()
    assert (voice_dir / ".legacy-backup" / sp1_base / "reference.wav").read_bytes() == b"RIFF-SP1-BASE-DISTINCT"

    after_samples = read_omni_samples(voice_dir)
    assert _catalog_signature(after_samples) == before_sig

    # Idempotent second run does nothing and writes nothing.
    digest_before = omni_voice_dir_digest(voice_dir)
    report2 = migrate_legacy_omni_presets(voice_dir)
    assert report2.migrated == ()
    assert report2.already_migrated_count == 3
    assert _catalog_signature(read_omni_samples(voice_dir)) == before_sig
    assert omni_voice_dir_digest(voice_dir) == digest_before


def test_migrate_legacy_handles_duplicate_labels_reserved_names_and_invalid_chars(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()

    # Pre-existing grouped folder "Nam"
    sources = _make_sample_bundle(tmp_path / "uploads")
    existing_id = create_omni_preset(voice_dir, "Nam", sources)

    # Legacy speakers with conflicting / invalid / reserved labels
    dup_a = "1" * 32
    dup_b = "2" * 32
    bad_chars = "3" * 32
    reserved = "4" * 32
    _write_legacy_folder(voice_dir, dup_a, {"label": "nam", "language": "vi", "text": "Một."}, mtime_ns=1_000_000_001)
    _write_legacy_folder(voice_dir, dup_b, {"label": "Nam", "language": "vi", "text": "Hai."}, mtime_ns=1_000_000_002)
    _write_legacy_folder(voice_dir, bad_chars, {"label": "A:B / C?*", "language": "vi", "text": "Ba."}, mtime_ns=1_000_000_003)
    _write_legacy_folder(voice_dir, reserved, {"label": "CON", "language": "vi", "text": "Bốn."}, mtime_ns=1_000_000_004)

    before_sig = _catalog_signature(read_omni_samples(voice_dir))
    report = migrate_legacy_omni_presets(voice_dir)
    assert len(report.migrated) == 4

    folder_by_id = {m.base_id: m.folder for m in report.migrated}
    # Existing grouped folder untouched; legacy "nam" / "Nam" disambiguated.
    assert (voice_dir / "Nam").is_dir()
    assert folder_by_id[dup_a].name == f"nam ({dup_a[:8]})"
    assert folder_by_id[dup_b].name == f"Nam ({dup_b[:8]})"
    assert folder_by_id[bad_chars].name == "A B C"
    assert folder_by_id[reserved].name == f"CON-{reserved[:8]}"

    # Original display labels and IDs are 100% preserved inside voice.json and read_omni_samples.
    after = read_omni_samples(voice_dir)
    assert _catalog_signature(after) == before_sig
    by_id = {s.id: s for s in after}
    assert by_id[existing_id].label == "Nam"
    assert by_id[bad_chars].label == "A:B / C?*"
    assert by_id[reserved].label == "CON"


def test_migrate_partial_failure_and_retry_never_double_counts_or_loses_audio(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    base_id = "1" * 32
    neutral_id = "2" * 32
    angry_id = "3" * 32
    _write_legacy_folder(
        voice_dir,
        base_id,
        {"label": "Lan", "language": "vi", "text": "Gốc Lan."},
        wav_bytes=b"RIFF-LAN-BASE",
        mtime_ns=1_000_000_000,
    )
    _write_legacy_folder(
        voice_dir,
        neutral_id,
        {"label": "Lan (neutral)", "language": "vi", "text": "Neutral Lan.", "base_voice_id": base_id, "emotion": "neutral"},
        wav_bytes=b"RIFF-LAN-NEUTRAL",
        mtime_ns=1_000_000_001,
    )
    _write_legacy_folder(
        voice_dir,
        angry_id,
        {"label": "Lan (angry)", "language": "vi", "text": "Angry Lan.", "base_voice_id": base_id, "emotion": "angry"},
        wav_bytes=b"RIFF-LAN-ANGRY",
        mtime_ns=1_000_000_002,
    )
    before_sig = _catalog_signature(read_omni_samples(voice_dir))

    # Crash point 1: fail right when archiving the first legacy folder (after Lan/ was published).
    real_archive = getattr(omni_presets, "_archive_legacy_folder")
    archive_calls = 0

    def crash_before_archive(src: Path, backup_root: Path) -> Path:
        nonlocal archive_calls
        archive_calls += 1
        raise OSError("simulated crash before archiving")

    monkeypatch.setattr(omni_presets, "_archive_legacy_folder", crash_before_archive)
    with pytest.raises(OSError, match="simulated crash before archiving"):
        migrate_legacy_omni_presets(voice_dir)

    assert (voice_dir / "Lan").is_dir()
    assert (voice_dir / base_id).is_dir()
    assert (voice_dir / neutral_id).is_dir()
    assert (voice_dir / angry_id).is_dir()
    # Read during partial state must NOT double-count!
    mid_samples = read_omni_samples(voice_dir)
    assert len(mid_samples) == 3
    assert _catalog_signature(mid_samples) == before_sig

    # Crash point 2: allow archiving base_id, then crash before archiving variant folders.
    archived_so_far = 0

    def crash_after_base_archive(src: Path, backup_root: Path) -> Path:
        nonlocal archived_so_far
        archived_so_far += 1
        if archived_so_far == 2:
            raise OSError("simulated crash mid-archive")
        return real_archive(src, backup_root)

    monkeypatch.setattr(omni_presets, "_archive_legacy_folder", crash_after_base_archive)
    with pytest.raises(OSError, match="simulated crash mid-archive"):
        migrate_legacy_omni_presets(voice_dir)

    assert not (voice_dir / base_id).exists()
    assert (voice_dir / ".legacy-backup" / base_id).is_dir()
    assert (voice_dir / neutral_id).is_dir()
    assert (voice_dir / angry_id).is_dir()
    # Still no duplicate Lan folder and no double-counting!
    assert [p.name for p in voice_dir.iterdir() if not p.name.startswith(".") and p.name not in (neutral_id, angry_id)] == ["Lan"]
    assert _catalog_signature(read_omni_samples(voice_dir)) == before_sig

    # Final retry completes archiving remaining variants with zero duplication or loss.
    monkeypatch.setattr(omni_presets, "_archive_legacy_folder", real_archive)
    final_report = migrate_legacy_omni_presets(voice_dir)
    assert len(final_report.migrated) == 1
    assert final_report.migrated[0].already_published is True
    assert final_report.migrated[0].folder == voice_dir / "Lan"
    assert not (voice_dir / neutral_id).exists()
    assert not (voice_dir / angry_id).exists()
    assert (voice_dir / ".legacy-backup" / neutral_id / "reference.wav").read_bytes() == b"RIFF-LAN-NEUTRAL"
    assert (voice_dir / ".legacy-backup" / angry_id / "reference.wav").read_bytes() == b"RIFF-LAN-ANGRY"
    assert _catalog_signature(read_omni_samples(voice_dir)) == before_sig


def test_migrate_refuses_to_archive_legacy_if_existing_grouped_folder_has_mismatched_audio(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    base_id = "7" * 32
    _write_legacy_folder(
        voice_dir,
        base_id,
        {"label": "Minh", "language": "vi", "text": "Bản gốc."},
        wav_bytes=b"RIFF-ORIGINAL-MINH",
    )
    # Pre-existing grouped folder declaring the same base_id but DIFFERENT audio bytes.
    bad_grouped = voice_dir / "Minh"
    bad_grouped.mkdir()
    (bad_grouped / "base.wav").write_bytes(b"RIFF-CORRUPTED-MINH")
    (bad_grouped / "voice.json").write_text(
        json.dumps(
            {
                "format": "grouped",
                "version": 1,
                "id": base_id,
                "label": "Minh",
                "language": "vi",
                "sample_text": "Bản gốc.",
                "base_audio": "base.wav",
                "samples": {},
            }
        ),
        encoding="utf-8",
    )

    report = migrate_legacy_omni_presets(voice_dir)
    assert report.migrated == ()
    assert base_id in report.skipped
    # Original legacy audio must NOT be moved or deleted when verification fails.
    assert (voice_dir / base_id / "reference.wav").read_bytes() == b"RIFF-ORIGINAL-MINH"


def test_read_and_migrate_edge_cases_missing_root_duplicates_and_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = tmp_path / "does-not-exist"
    assert read_omni_samples(None) == []
    assert read_omni_samples(missing) == []
    assert omni_voice_dir_digest(None) == "missing"
    assert omni_voice_dir_digest(missing) == "missing"

    empty_report = migrate_legacy_omni_presets(missing)
    assert empty_report.migrated == ()
    assert empty_report.backup_dir is None
    assert not missing.exists()

    # Non-directory path returns empty safely on read.
    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("hi", encoding="utf-8")
    assert read_omni_samples(not_a_dir) == []

    # Symlink/reparse source rejected by create_omni_preset.
    sources = _make_sample_bundle(tmp_path / "uploads")
    voice_dir = tmp_path / "voices"

    def _fake_is_link(path: Path) -> bool:
        return path == sources["angry"]

    monkeypatch.setattr(omni_presets, "_is_reparse_or_symlink", _fake_is_link)
    with pytest.raises(ValueError, match="symlink/reparse"):
        create_omni_preset(voice_dir, "SymlinkBlocked", sources)
    assert not voice_dir.exists()
    monkeypatch.undo()

    # Losing newer duplicate legacy variant is skipped (not deleted) and never double-counted after migration.
    voice_dir.mkdir()
    base_id = "1" * 32
    older_sad = "2" * 32
    newer_sad = "9" * 32
    _write_legacy_folder(voice_dir, base_id, {"label": "Huy", "language": "vi", "text": "Gốc."}, mtime_ns=1_000_000_000)
    _write_legacy_folder(
        voice_dir,
        older_sad,
        {"label": "Huy (sad)", "language": "vi", "text": "Buồn cũ.", "base_voice_id": base_id, "emotion": "sad"},
        wav_bytes=b"RIFF-OLD-SAD",
        mtime_ns=1_000_000_005,
    )
    _write_legacy_folder(
        voice_dir,
        newer_sad,
        {"label": "Huy (sad new)", "language": "vi", "text": "Buồn mới.", "base_voice_id": base_id, "emotion": "sad"},
        wav_bytes=b"RIFF-NEW-SAD",
        mtime_ns=2_000_000_000,
    )
    before_sig = _catalog_signature(read_omni_samples(voice_dir))
    report = migrate_legacy_omni_presets(voice_dir)
    assert len(report.migrated) == 1
    assert newer_sad in report.skipped
    assert (voice_dir / newer_sad / "reference.wav").read_bytes() == b"RIFF-NEW-SAD"
    assert _catalog_signature(read_omni_samples(voice_dir)) == before_sig

    # Digest changes when visible presets change, and ignores hidden backup changes.
    digest1 = omni_voice_dir_digest(voice_dir)
    (voice_dir / ".legacy-backup" / "extra.txt").write_text("ignored", encoding="utf-8")
    assert omni_voice_dir_digest(voice_dir) == digest1
    create_omni_preset(voice_dir, "NewVoice", sources)
    assert omni_voice_dir_digest(voice_dir) != digest1


def test_create_sparse_and_multi_neutral_presets_and_get_contract(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=111)
    n2 = _write_pcm_wav(uploads / "n2.wav", sample_value=222)
    n3 = _write_pcm_wav(uploads / "n3.wav", sample_value=333)
    h1 = _write_pcm_wav(uploads / "h1.wav", sample_value=444)

    # 1) Neutral-only sparse preset (single Path signature compatible; NO synthetic optional WAVs).
    solo_id = create_omni_preset(voice_dir, "Solo Neutral", {"neutral": n1}, language="vi")
    solo_dir = voice_dir / "Solo Neutral"
    assert {p.name for p in solo_dir.iterdir()} == {"neutral.wav", "voice.json"}
    assert (solo_dir / "neutral.wav").read_bytes() == n1.read_bytes()

    solo_detail = get_omni_preset(voice_dir, solo_id)
    assert set(solo_detail) == {"id", "label", "language", "supported_languages", "revision", "samples"}
    assert solo_detail["id"] == solo_id
    assert solo_detail["label"] == "Solo Neutral"
    assert solo_detail["language"] == "vi"
    assert solo_detail["supported_languages"] == ["vi"]
    assert isinstance(solo_detail["revision"], str) and len(solo_detail["revision"]) >= 16
    assert solo_detail["samples"] == {"neutral": 1, "happy": 0, "sad": 0, "angry": 0}

    # 2) Multi-neutral + partial optional emotion preset.
    multi_id = create_omni_preset(
        voice_dir,
        "Multi Nam",
        {"neutral": [n1, n2, n3], "happy": h1},
        language="vi-VN",
    )
    multi_dir = voice_dir / "Multi Nam"
    assert {p.name for p in multi_dir.iterdir()} == {
        "neutral.wav",
        "neutral-2.wav",
        "neutral-3.wav",
        "happy.wav",
        "voice.json",
    }
    assert (multi_dir / "neutral.wav").read_bytes() == n1.read_bytes()
    assert (multi_dir / "neutral-2.wav").read_bytes() == n2.read_bytes()
    assert (multi_dir / "neutral-3.wav").read_bytes() == n3.read_bytes()
    assert (multi_dir / "happy.wav").read_bytes() == h1.read_bytes()

    multi_detail = get_omni_preset(voice_dir, multi_id)
    assert multi_detail["id"] == multi_id
    assert multi_detail["label"] == "Multi Nam"
    assert multi_detail["language"] == "vi-vn"
    assert multi_detail["samples"] == {"neutral": 3, "happy": 1, "sad": 0, "angry": 0}

    # Only actual emotions produce variants; first neutral is neutral.wav for worker/preview.
    samples = read_omni_samples(voice_dir)
    solo_variants = [s for s in samples if s.base_voice_id == solo_id]
    assert [v.emotion for v in solo_variants] == ["neutral"]
    multi_base = next(s for s in samples if s.id == multi_id)
    multi_variants = [s for s in samples if s.base_voice_id == multi_id]
    assert multi_base.preview == multi_dir / "neutral.wav"
    assert [v.emotion for v in multi_variants] == ["neutral", "happy"]
    assert next(v for v in multi_variants if v.emotion == "neutral").preview == multi_dir / "neutral.wav"

    # Unknown and non-base (variant) IDs raise FileNotFoundError; invalid args raise ValueError.
    with pytest.raises(FileNotFoundError):
        get_omni_preset(voice_dir, "missing-id")
    with pytest.raises(FileNotFoundError):
        get_omni_preset(voice_dir, multi_variants[0].id)
    with pytest.raises(FileNotFoundError):
        get_omni_preset(tmp_path / "no-such-root", solo_id)
    with pytest.raises(ValueError):
        get_omni_preset(voice_dir, "   ")


def test_update_omni_preset_rename_case_only_unrelated_files_and_collisions(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=101)
    h1 = _write_pcm_wav(uploads / "h1.wav", sample_value=202)

    vid = create_omni_preset(voice_dir, "nam", {"neutral": n1, "happy": h1})
    other_id = create_omni_preset(voice_dir, "Bình", {"neutral": n1})
    assert other_id != vid

    # Place unrelated files & subdirectory inside "nam" folder to ensure edits preserve them.
    (voice_dir / "nam" / "notes.txt").write_text("keep-me", encoding="utf-8")
    (voice_dir / "nam" / "extra").mkdir()
    (voice_dir / "nam" / "extra" / "info.txt").write_text("nested-keep", encoding="utf-8")

    before = get_omni_preset(voice_dir, vid)
    before_variants = {s.emotion: s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid}
    digest_before = omni_voice_dir_digest(voice_dir)

    # Case-only rename on Windows/POSIX must actually update folder name casing without colliding with itself.
    renamed = update_omni_preset(voice_dir, vid, name="Nam", expected_revision=before["revision"])
    assert renamed["id"] == vid
    assert renamed["label"] == "Nam"
    assert renamed["revision"] != before["revision"]
    assert omni_voice_dir_digest(voice_dir) != digest_before
    visible_names = [p.name for p in voice_dir.iterdir() if not p.name.startswith(".")]
    assert "Nam" in visible_names and "nam" not in visible_names
    assert not any(p.name.startswith(".") for p in voice_dir.iterdir())
    assert (voice_dir / "Nam" / "notes.txt").read_text(encoding="utf-8") == "keep-me"
    assert (voice_dir / "Nam" / "extra" / "info.txt").read_text(encoding="utf-8") == "nested-keep"

    # Full rename preserves IDs, audio, and unrelated files.
    renamed2 = update_omni_preset(voice_dir, vid, name="Minh Anh", expected_revision=renamed["revision"])
    assert renamed2["id"] == vid
    assert renamed2["label"] == "Minh Anh"
    assert (voice_dir / "Minh Anh").is_dir()
    assert not (voice_dir / "Nam").exists()
    assert (voice_dir / "Minh Anh" / "notes.txt").read_text(encoding="utf-8") == "keep-me"
    after_variants = {s.emotion: s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid}
    assert after_variants == before_variants

    # Same exact name is a clean no-op (no self-collision).
    noop = update_omni_preset(voice_dir, vid, name="Minh Anh", expected_revision=renamed2["revision"])
    assert noop == renamed2

    # Collision against another preset (case/Unicode), legacy label, or arbitrary stray folder -> FileExistsError.
    _write_legacy_folder(voice_dir, "a" * 32, {"label": "Cổ Điển", "language": "vi", "text": "Xin chào."})
    (voice_dir / "StrayDir").mkdir()
    for conflicting in ("bình", "BÌNH", "Bi\u0300nh", "cổ điển", "straydir"):
        with pytest.raises(FileExistsError):
            update_omni_preset(voice_dir, vid, name=conflicting, expected_revision=renamed2["revision"])
    assert get_omni_preset(voice_dir, vid) == renamed2


def test_update_omni_preset_primary_neutral_replace_and_remove_emotions(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=10)
    n2 = _write_pcm_wav(uploads / "n2.wav", sample_value=20)
    n3 = _write_pcm_wav(uploads / "n3.wav", sample_value=30)
    n4 = _write_pcm_wav(uploads / "n4.wav", sample_value=40)
    n5 = _write_pcm_wav(uploads / "n5.wav", sample_value=50)
    h1 = _write_pcm_wav(uploads / "h1.wav", sample_value=60)
    h2 = _write_pcm_wav(uploads / "h2.wav", sample_value=70)
    s1 = _write_pcm_wav(uploads / "s1.wav", sample_value=80)
    a1 = _write_pcm_wav(uploads / "a1.wav", sample_value=90)

    vid = create_omni_preset(voice_dir, "Lan", {"neutral": [n1, n2, n3], "happy": h1})
    preset_dir = voice_dir / "Lan"
    d0 = get_omni_preset(voice_dir, vid)
    digest0 = omni_voice_dir_digest(voice_dir)
    neutral_vid = next(s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid and s.emotion == "neutral")
    happy_vid = next(s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid and s.emotion == "happy")

    # Select retained neutral #2 as primary (1-based).
    d1 = update_omni_preset(voice_dir, vid, primary_neutral=2, expected_revision=d0["revision"])
    assert d1["samples"] == {"neutral": 3, "happy": 1, "sad": 0, "angry": 0}
    assert d1["revision"] != d0["revision"]
    assert omni_voice_dir_digest(voice_dir) != digest0
    assert (preset_dir / "neutral.wav").read_bytes() == n2.read_bytes()
    assert (preset_dir / "neutral-2.wav").read_bytes() == n1.read_bytes()
    assert (preset_dir / "neutral-3.wav").read_bytes() == n3.read_bytes()

    # Select retained neutral #3 as primary -> moves n3 to front, retains [n2, n1].
    d2 = update_omni_preset(voice_dir, vid, primary_neutral=3, expected_revision=d1["revision"])
    assert (preset_dir / "neutral.wav").read_bytes() == n3.read_bytes()
    assert (preset_dir / "neutral-2.wav").read_bytes() == n2.read_bytes()
    assert (preset_dir / "neutral-3.wav").read_bytes() == n1.read_bytes()

    # Replace whole neutral set in input order (shrinks 3 -> 2), replace happy, add sad & angry.
    d3 = update_omni_preset(
        voice_dir,
        vid,
        samples={"neutral": [n4, n5], "happy": h2, "sad": s1, "angry": a1},
        expected_revision=d2["revision"],
    )
    assert d3["samples"] == {"neutral": 2, "happy": 1, "sad": 1, "angry": 1}
    assert {p.name for p in preset_dir.iterdir()} == {
        "neutral.wav",
        "neutral-2.wav",
        "happy.wav",
        "sad.wav",
        "angry.wav",
        "voice.json",
    }
    assert (preset_dir / "neutral.wav").read_bytes() == n4.read_bytes()
    assert (preset_dir / "neutral-2.wav").read_bytes() == n5.read_bytes()
    assert (preset_dir / "happy.wav").read_bytes() == h2.read_bytes()
    assert (preset_dir / "sad.wav").read_bytes() == s1.read_bytes()
    assert (preset_dir / "angry.wav").read_bytes() == a1.read_bytes()
    # Stable internal variant IDs preserved!
    variants_after = {s.emotion: s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid}
    assert variants_after["neutral"] == neutral_vid
    assert variants_after["happy"] == happy_vid

    # Replace neutral with single Path and remove sad + angry.
    d4 = update_omni_preset(
        voice_dir,
        vid,
        samples={"neutral": n1},
        remove=("sad", "angry"),
        expected_revision=d3["revision"],
    )
    assert d4["samples"] == {"neutral": 1, "happy": 1, "sad": 0, "angry": 0}
    assert {p.name for p in preset_dir.iterdir()} == {"neutral.wav", "happy.wav", "voice.json"}
    assert [s.emotion for s in read_omni_samples(voice_dir) if s.base_voice_id == vid] == ["neutral", "happy"]

    # Invalid edit requests raise ValueError; non-base variant ID raises FileNotFoundError.
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, remove=("neutral",))
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, remove="happy")
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, samples={"happy": h1}, remove=("happy",))
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, primary_neutral=0)
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, primary_neutral=2)
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, primary_neutral=True)
    with pytest.raises(ValueError):
        update_omni_preset(voice_dir, vid, samples={"neutral": [n1, n2]}, primary_neutral=1)
    with pytest.raises(FileNotFoundError):
        update_omni_preset(voice_dir, happy_vid, name="NotAllowed")


def test_update_preserves_distinct_legacy_base_ids_metadata_and_transcript_safety(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    uploads = tmp_path / "uploads"
    base_wav = _write_pcm_wav(uploads / "base.wav", sample_value=11)
    neu_wav = _write_pcm_wav(uploads / "neu.wav", sample_value=22)
    hap_wav = _write_pcm_wav(uploads / "hap.wav", sample_value=33)
    hap_new = _write_pcm_wav(uploads / "hap_new.wav", sample_value=44)
    extra_n = _write_pcm_wav(uploads / "extra_n.wav", sample_value=55)

    # Speaker 1: distinct legacy base.wav + neutral + happy, then migrated.
    sp1_id = "1" * 32
    sp1_neu_id = "2" * 32
    sp1_hap_id = "3" * 32
    _write_legacy_folder(
        voice_dir,
        sp1_id,
        {"label": "An", "language": "vi", "text": "Câu gốc của An.", "description": "Trầm ấm"},
        wav_bytes=base_wav.read_bytes(),
        mtime_ns=1_000_000_000,
    )
    _write_legacy_folder(
        voice_dir,
        sp1_neu_id,
        {
            "label": "An (neutral)",
            "language": "vi",
            "text": "Lời neutral An.",
            "description": "desc-neu",
            "base_voice_id": sp1_id,
            "emotion": "neutral",
        },
        wav_bytes=neu_wav.read_bytes(),
        mtime_ns=1_000_000_001,
    )
    _write_legacy_folder(
        voice_dir,
        sp1_hap_id,
        {
            "label": "An (happy)",
            "language": "vi-vn",
            "text": "Lời happy cũ.",
            "description": "desc-hap",
            "base_voice_id": sp1_id,
            "emotion": "happy",
        },
        wav_bytes=hap_wav.read_bytes(),
        mtime_ns=1_000_000_002,
    )

    # Speaker 2: shared neutral.wav between base and neutral, with transcripts on both.
    sp2_id = "a" * 32
    sp2_neu_id = "b" * 32
    _write_legacy_folder(
        voice_dir,
        sp2_id,
        {"label": "Bình", "language": "vi", "text": "Lời gốc Bình."},
        wav_bytes=neu_wav.read_bytes(),
        mtime_ns=1_000_000_010,
    )
    _write_legacy_folder(
        voice_dir,
        sp2_neu_id,
        {
            "label": "Bình (neutral)",
            "language": "vi",
            "text": "Lời neutral Bình.",
            "base_voice_id": sp2_id,
            "emotion": "neutral",
        },
        wav_bytes=neu_wav.read_bytes(),
        mtime_ns=1_000_000_011,
    )

    migrate_legacy_omni_presets(voice_dir)
    (voice_dir / "An" / "notes.txt").write_text("an-notes", encoding="utf-8")

    # Rename An + replace happy with DIFFERENT audio -> distinct base.wav, neutral transcript, IDs, metadata preserved;
    # replaced happy transcript cleared!
    update_omni_preset(voice_dir, sp1_id, name="An Mới", samples={"happy": hap_new})
    an_dir = voice_dir / "An Mới"
    assert (an_dir / "base.wav").read_bytes() == base_wav.read_bytes()
    assert (an_dir / "neutral.wav").read_bytes() == neu_wav.read_bytes()
    assert (an_dir / "happy.wav").read_bytes() == hap_new.read_bytes()
    assert (an_dir / "notes.txt").read_text(encoding="utf-8") == "an-notes"

    by_id = {s.id: s for s in read_omni_samples(voice_dir)}
    assert by_id[sp1_id].label == "An Mới"
    assert by_id[sp1_id].description == "Trầm ấm"
    assert by_id[sp1_id].sample_text == "Câu gốc của An."
    assert by_id[sp1_id].preview == an_dir / "base.wav"
    assert by_id[sp1_neu_id].sample_text == "Lời neutral An."
    assert by_id[sp1_neu_id].description == "desc-neu"
    assert by_id[sp1_hap_id].sample_text == ""  # MUST NOT inherit transcript of different audio!
    assert by_id[sp1_hap_id].language == "vi-vn"
    assert by_id[sp1_hap_id].description == "desc-hap"

    # Speaker 2: rename preserves shared neutral transcripts; replacing with [same, extra] preserves clip 1 transcript;
    # selecting primary_neutral=2 MUST NOT leak clip 1 transcript to clip 2!
    update_omni_preset(voice_dir, sp2_id, name="Bình Mới")
    by_id = {s.id: s for s in read_omni_samples(voice_dir)}
    assert by_id[sp2_id].sample_text == "Lời gốc Bình."
    assert by_id[sp2_neu_id].sample_text == "Lời neutral Bình."

    update_omni_preset(voice_dir, sp2_id, samples={"neutral": [neu_wav, extra_n]})
    by_id = {s.id: s for s in read_omni_samples(voice_dir)}
    assert by_id[sp2_id].sample_text == "Lời gốc Bình."
    assert by_id[sp2_neu_id].sample_text == "Lời neutral Bình."

    update_omni_preset(voice_dir, sp2_id, primary_neutral=2)
    by_id = {s.id: s for s in read_omni_samples(voice_dir)}
    assert by_id[sp2_id].sample_text == ""
    assert by_id[sp2_neu_id].sample_text == ""
    assert (voice_dir / "Bình Mới" / "neutral.wav").read_bytes() == extra_n.read_bytes()

    # Promoting clip 1 back to primary restores its preserved transcript.
    update_omni_preset(voice_dir, sp2_id, primary_neutral=2)
    by_id = {s.id: s for s in read_omni_samples(voice_dir)}
    assert (voice_dir / "Bình Mới" / "neutral.wav").read_bytes() == neu_wav.read_bytes()
    assert by_id[sp2_neu_id].sample_text == "Lời neutral Bình."


def test_crud_on_manual_named_folder_and_legacy_layout_without_migrating_unrelated(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    uploads = tmp_path / "uploads"
    h_new = _write_pcm_wav(uploads / "h_new.wav", sample_value=777)

    # Pre-existing .legacy-backup sentinel that must NEVER be deleted or overwritten.
    backup_sentinel = voice_dir / ".legacy-backup" / "keep-backup.txt"
    backup_sentinel.parent.mkdir(parents=True)
    backup_sentinel.write_text("precious-backup", encoding="utf-8")

    # 1) Manual named folder with multi-neutral + angry + unrelated file.
    manual_dir = voice_dir / "Lan Thủ Công"
    n1 = _write_pcm_wav(manual_dir / "neutral.wav", sample_value=101)
    n2 = _write_pcm_wav(manual_dir / "neutral-2.wav", sample_value=202)
    _write_pcm_wav(manual_dir / "angry.wav", sample_value=303)
    (manual_dir / "notes.txt").write_text("manual-note", encoding="utf-8")
    n2_bytes = n2.read_bytes()
    n1_bytes = n1.read_bytes()

    manual_id = next(s.id for s in read_omni_samples(voice_dir) if s.label == "Lan Thủ Công" and not s.base_voice_id)
    manual_detail = get_omni_preset(voice_dir, manual_id)
    assert not (manual_dir / "voice.json").exists()  # read-only!
    assert manual_detail["samples"] == {"neutral": 2, "happy": 0, "sad": 0, "angry": 1}

    # Edit manual folder: rename + primary_neutral=2 + remove angry -> stable base_id preserved across rename!
    manual_updated = update_omni_preset(
        voice_dir,
        manual_id,
        name="Lan Chính Thức",
        primary_neutral=2,
        remove=("angry",),
        expected_revision=manual_detail["revision"],
    )
    assert manual_updated["id"] == manual_id
    assert manual_updated["label"] == "Lan Chính Thức"
    assert manual_updated["samples"] == {"neutral": 2, "happy": 0, "sad": 0, "angry": 0}
    assert not manual_dir.exists()
    new_manual_dir = voice_dir / "Lan Chính Thức"
    assert (new_manual_dir / "neutral.wav").read_bytes() == n2_bytes
    assert (new_manual_dir / "neutral-2.wav").read_bytes() == n1_bytes
    assert (new_manual_dir / "notes.txt").read_text(encoding="utf-8") == "manual-note"
    assert not (new_manual_dir / "angry.wav").exists()

    # 2) Legacy layout with TWO speakers (sp1 edited, sp2 must NOT be migrated!).
    sp1_id = "1" * 32
    sp1_neu_id = "2" * 32
    sp1_sad_id = "3" * 32
    sp1_sad_dup_id = "4" * 32
    sp2_id = "5" * 32
    sp2_happy_id = "6" * 32

    sp1_base_wav = _write_pcm_wav(uploads / "sp1_base.wav", sample_value=401)
    sp1_neu_wav = _write_pcm_wav(uploads / "sp1_neu.wav", sample_value=402)
    sp1_sad_wav = _write_pcm_wav(uploads / "sp1_sad.wav", sample_value=403)
    sp1_folder = _write_legacy_folder(
        voice_dir,
        sp1_id,
        {"label": "Cũ Một", "language": "vi", "text": "Gốc cũ một."},
        wav_bytes=sp1_base_wav.read_bytes(),
        mtime_ns=1_000_000_000,
    )
    (sp1_folder / "readme.txt").write_text("legacy-unrelated", encoding="utf-8")
    _write_legacy_folder(
        voice_dir,
        sp1_neu_id,
        {"label": "Cũ Một (n)", "language": "vi", "text": "Neutral cũ một.", "base_voice_id": sp1_id, "emotion": "neutral"},
        wav_bytes=sp1_neu_wav.read_bytes(),
        mtime_ns=1_000_000_001,
    )
    _write_legacy_folder(
        voice_dir,
        sp1_sad_id,
        {"label": "Cũ Một (s)", "language": "vi", "text": "Sad cũ.", "base_voice_id": sp1_id, "emotion": "sad"},
        wav_bytes=sp1_sad_wav.read_bytes(),
        mtime_ns=1_000_000_002,
    )
    # Losing newer duplicate sad for sp1 -> must also be archived so removing sad doesn't resurrect it!
    _write_legacy_folder(
        voice_dir,
        sp1_sad_dup_id,
        {"label": "Cũ Một (s2)", "language": "vi", "text": "Sad trùng.", "base_voice_id": sp1_id, "emotion": "sad"},
        wav_bytes=sp1_sad_wav.read_bytes(),
        mtime_ns=2_000_000_000,
    )
    _write_legacy_folder(
        voice_dir,
        sp2_id,
        {"label": "Cũ Hai", "language": "vi", "text": "Gốc cũ hai."},
        mtime_ns=1_000_000_010,
    )
    _write_legacy_folder(
        voice_dir,
        sp2_happy_id,
        {"label": "Cũ Hai (h)", "language": "vi", "text": "Vui hai.", "base_voice_id": sp2_id, "emotion": "happy"},
        mtime_ns=1_000_000_011,
    )

    sp1_before = get_omni_preset(voice_dir, sp1_id)
    assert sp1_before["samples"] == {"neutral": 1, "happy": 0, "sad": 1, "angry": 0}
    sp2_before = get_omni_preset(voice_dir, sp2_id)
    assert sp2_before["samples"] == {"neutral": 1, "happy": 1, "sad": 0, "angry": 0}

    sp1_after = update_omni_preset(
        voice_dir,
        sp1_id,
        name="Cũ Một Đã Sửa",
        samples={"happy": h_new},
        remove=("sad",),
        expected_revision=sp1_before["revision"],
    )
    assert sp1_after["id"] == sp1_id
    assert sp1_after["samples"] == {"neutral": 1, "happy": 1, "sad": 0, "angry": 0}
    sp1_grouped = voice_dir / "Cũ Một Đã Sửa"
    assert (sp1_grouped / "base.wav").read_bytes() == sp1_base_wav.read_bytes()
    assert (sp1_grouped / "neutral.wav").read_bytes() == sp1_neu_wav.read_bytes()
    assert (sp1_grouped / "happy.wav").read_bytes() == h_new.read_bytes()
    assert (sp1_grouped / "readme.txt").read_text(encoding="utf-8") == "legacy-unrelated"
    # None of sp1's legacy UUID folders remain visible; sad did NOT resurrect!
    for old_uid in (sp1_id, sp1_neu_id, sp1_sad_id, sp1_sad_dup_id):
        assert not (voice_dir / old_uid).exists()
        assert (voice_dir / ".legacy-backup" / old_uid).is_dir()
    sp1_variants = [s for s in read_omni_samples(voice_dir) if s.base_voice_id == sp1_id]
    assert {v.emotion for v in sp1_variants} == {"neutral", "happy"}
    assert next(v for v in sp1_variants if v.emotion == "neutral").id == sp1_neu_id

    # Unrelated legacy speaker sp2 was NOT migrated!
    assert (voice_dir / sp2_id).is_dir()
    assert (voice_dir / sp2_happy_id).is_dir()
    assert get_omni_preset(voice_dir, sp2_id) == sp2_before

    # Delete legacy speaker sp2 -> archives BOTH base and variant outside discovery; .legacy-backup untouched!
    delete_omni_preset(voice_dir, sp2_id, expected_revision=sp2_before["revision"])
    assert not (voice_dir / sp2_id).exists()
    assert not (voice_dir / sp2_happy_id).exists()
    with pytest.raises(FileNotFoundError):
        get_omni_preset(voice_dir, sp2_id)
    assert all(s.id != sp2_id and s.base_voice_id != sp2_id for s in read_omni_samples(voice_dir))
    assert (voice_dir / ".deleted-presets").is_dir()
    assert backup_sentinel.read_text(encoding="utf-8") == "precious-backup"


def test_optimistic_concurrency_stale_revision_concurrent_races_and_delete(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=11)
    n2 = _write_pcm_wav(uploads / "n2.wav", sample_value=22)

    vid1 = create_omni_preset(voice_dir, "Alpha", {"neutral": [n1, n2]})
    vid2 = create_omni_preset(voice_dir, "Beta", {"neutral": n1})
    backup_file = voice_dir / ".legacy-backup" / "untouched.txt"
    backup_file.parent.mkdir(parents=True)
    backup_file.write_text("keep", encoding="utf-8")

    rev0 = get_omni_preset(voice_dir, vid1)["revision"]
    rev1 = update_omni_preset(voice_dir, vid1, samples={"neutral": n1}, expected_revision=rev0)["revision"]
    assert rev1 != rev0

    # Stale expected_revision raises OmniPresetConflictError even when primary_neutral=2 is now out of range!
    with pytest.raises(OmniPresetConflictError):
        update_omni_preset(voice_dir, vid1, primary_neutral=2, expected_revision=rev0)
    with pytest.raises(OmniPresetConflictError):
        delete_omni_preset(voice_dir, vid1, expected_revision=rev0)

    # Concurrent updates with identical expected_revision -> exactly 1 wins, rest get OmniPresetConflictError.
    def _race_rename(idx: int) -> str:
        return update_omni_preset(
            voice_dir,
            vid1,
            name=f"Alpha {idx}",
            expected_revision=rev1,
        )["label"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_race_rename, i) for i in range(6)]
        won: list[str] = []
        conflicts = 0
        for fut in futs:
            try:
                won.append(fut.result())
            except OmniPresetConflictError:
                conflicts += 1
    assert len(won) == 1
    assert conflicts == 5

    # Concurrent renames of two different presets to conflicting case-variants -> 1 succeeds, 1 FileExistsError.
    def _rename_to(target_id: str, target_name: str) -> str:
        return update_omni_preset(voice_dir, target_id, name=target_name)["label"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_rename_to, vid1, "Winner")
        f_b = pool.submit(_rename_to, vid2, "winner")
        ok = 0
        dup = 0
        for fut in (f_a, f_b):
            try:
                fut.result()
                ok += 1
            except FileExistsError:
                dup += 1
    assert ok == 1 and dup == 1

    # Delete archives outside discovery, invalidates digest, never deletes .legacy-backup, and second delete -> FileNotFoundError.
    digest_before_del = omni_voice_dir_digest(voice_dir)
    cur_rev = get_omni_preset(voice_dir, vid2)["revision"]
    delete_omni_preset(voice_dir, vid2, expected_revision=cur_rev)
    assert omni_voice_dir_digest(voice_dir) != digest_before_del
    assert backup_file.read_text(encoding="utf-8") == "keep"
    with pytest.raises(FileNotFoundError):
        delete_omni_preset(voice_dir, vid2)
    with pytest.raises(FileNotFoundError):
        delete_omni_preset(voice_dir, "unknown-id")
    # Deleting non-base variant ID raises FileNotFoundError.
    vid1_variant = next(s.id for s in read_omni_samples(voice_dir) if s.base_voice_id == vid1)
    with pytest.raises(FileNotFoundError):
        delete_omni_preset(voice_dir, vid1_variant)


def test_atomic_rollback_and_interrupted_journal_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    voice_dir = tmp_path / "voices"
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=11)
    n2 = _write_pcm_wav(uploads / "n2.wav", sample_value=22)

    vid = create_omni_preset(voice_dir, "SafeVoice", {"neutral": n1})
    before = get_omni_preset(voice_dir, vid)

    # 1) Simulated OSError during Step B of update -> Step A rolled back, original folder intact.
    real_rename = os.rename

    def fail_step_b(src: object, dst: object) -> None:
        if ".editing-" in str(src):
            raise OSError("simulated Step B failure")
        real_rename(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(omni_presets.os, "rename", fail_step_b)
    with pytest.raises(OSError, match="simulated Step B failure"):
        update_omni_preset(voice_dir, vid, name="BrokenRename", samples={"neutral": n2})
    monkeypatch.undo()

    assert (voice_dir / "SafeVoice" / "neutral.wav").read_bytes() == n1.read_bytes()
    assert not (voice_dir / "BrokenRename").exists()
    assert not any(p.name.startswith(".") for p in voice_dir.iterdir())
    assert get_omni_preset(voice_dir, vid) == before

    # 2) Simulated OSError mid-archive during legacy update -> full rollback to original legacy folders.
    leg_base = "1" * 32
    leg_happy = "2" * 32
    _write_legacy_folder(voice_dir, leg_base, {"label": "LegOne", "language": "vi", "text": "Gốc."}, mtime_ns=1_000)
    _write_legacy_folder(
        voice_dir,
        leg_happy,
        {"label": "LegOne (h)", "language": "vi", "text": "Vui.", "base_voice_id": leg_base, "emotion": "happy"},
        mtime_ns=1_001,
    )
    leg_before = get_omni_preset(voice_dir, leg_base)

    rename_hits = 0

    def fail_second_legacy_archive(src: object, dst: object) -> None:
        nonlocal rename_hits
        if ".legacy-backup" in str(dst):
            rename_hits += 1
            if rename_hits == 2:
                raise OSError("simulated mid-legacy-archive crash")
        real_rename(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(omni_presets.os, "rename", fail_second_legacy_archive)
    with pytest.raises(OSError, match="simulated mid-legacy-archive crash"):
        update_omni_preset(voice_dir, leg_base, name="LegRenamed")
    monkeypatch.undo()

    assert (voice_dir / leg_base).is_dir()
    assert (voice_dir / leg_happy).is_dir()
    assert not (voice_dir / "LegRenamed").exists()
    assert get_omni_preset(voice_dir, leg_base) == leg_before

    # 3) Simulated OSError mid-archive during multi-folder legacy delete -> full rollback!
    del_hits = 0

    def fail_second_delete_move(src: object, dst: object) -> None:
        nonlocal del_hits
        if ".deleted-presets" in str(dst):
            del_hits += 1
            if del_hits == 2:
                raise OSError("simulated mid-delete crash")
        real_rename(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(omni_presets.os, "rename", fail_second_delete_move)
    with pytest.raises(OSError, match="simulated mid-delete crash"):
        delete_omni_preset(voice_dir, leg_base)
    monkeypatch.undo()

    assert (voice_dir / leg_base).is_dir()
    assert (voice_dir / leg_happy).is_dir()
    assert get_omni_preset(voice_dir, leg_base) == leg_before

    # 4) Simulated hard crash between Step A and Step B (journal + .swap + .editing, target missing)
    # -> next write rolls back .swap -> SafeVoice and succeeds cleanly!
    swap_dir = voice_dir / ".swap-crash1"
    editing_dir = voice_dir / ".editing-crash1"
    editing_dir.mkdir()
    os.rename(voice_dir / "SafeVoice", swap_dir)
    (voice_dir / ".omni-journal.json").write_text(
        json.dumps(
            {
                "op": "update",
                "old_folder": "SafeVoice",
                "final_target": "SafeVoiceRenamed",
                "backup_swap": swap_dir.name,
                "staged": editing_dir.name,
            }
        ),
        encoding="utf-8",
    )
    recovered = update_omni_preset(voice_dir, vid, name="RecoveredVoice")
    assert recovered["label"] == "RecoveredVoice"
    assert (voice_dir / "RecoveredVoice" / "neutral.wav").read_bytes() == n1.read_bytes()
    assert not swap_dir.exists()
    assert not editing_dir.exists()
    assert not (voice_dir / ".omni-journal.json").exists()

    # 5) Simulated hard crash between Step B and Step C (both final_target and .swap exist)
    # -> next write rolls forward by cleaning .swap and journal!
    leftover_swap = voice_dir / ".swap-crash2"
    leftover_swap.mkdir()
    (leftover_swap / "old.wav").write_bytes(b"old")
    (voice_dir / ".omni-journal.json").write_text(
        json.dumps(
            {
                "op": "update",
                "old_folder": "RecoveredVoice",
                "final_target": "RecoveredVoice",
                "backup_swap": leftover_swap.name,
                "staged": ".editing-gone",
            }
        ),
        encoding="utf-8",
    )
    created_other = create_omni_preset(voice_dir, "AfterRecovery", {"neutral": n2})
    assert created_other
    assert not leftover_swap.exists()
    assert not (voice_dir / ".omni-journal.json").exists()
    assert (voice_dir / "RecoveredVoice" / "neutral.wav").read_bytes() == n1.read_bytes()

    # 6) Simulated hard crash mid-legacy-delete -> next write rolls forward and archives remaining variant!
    batch_rel = ".deleted-presets/crash-batch"
    batch_dir = voice_dir / batch_rel
    batch_dir.mkdir(parents=True)
    os.rename(voice_dir / leg_base, batch_dir / leg_base)
    (voice_dir / ".omni-journal.json").write_text(
        json.dumps(
            {
                "op": "delete",
                "archive_batch": batch_rel,
                "moves": [
                    [leg_base, f"{batch_rel}/{leg_base}"],
                    [leg_happy, f"{batch_rel}/{leg_happy}"],
                ],
            }
        ),
        encoding="utf-8",
    )
    update_omni_preset(voice_dir, created_other, name="AfterRecovery2")
    assert not (voice_dir / leg_happy).exists()
    assert (batch_dir / leg_happy).is_dir()
    assert not (voice_dir / ".omni-journal.json").exists()


def test_normalize_supported_languages_canonical_dedup_and_invalid_inputs() -> None:
    expected_from_spec = (
        "vi",
        *(tag.strip().lower().split("-", 1)[0] for tag in espeak_spec.ESPEAK_SUPPORTED_LANGUAGES),
    )
    assert OMNI_SUPPORTED_LANGUAGES == expected_from_spec
    assert len(OMNI_SUPPORTED_LANGUAGES) == 14

    assert normalize_supported_languages(list(OMNI_SUPPORTED_LANGUAGES)) == OMNI_SUPPORTED_LANGUAGES
    assert normalize_supported_languages('["vi", "en"]') == ("vi", "en")
    assert normalize_supported_languages('[\n  "EN",\n  " vi ",\n  "en_US",\n  "ja"\n]') == (
        "en",
        "vi",
        "ja",
    )
    assert normalize_supported_languages(("ja", "vi", "JA", "en-US", "vi")) == ("ja", "vi", "en")

    invalid_inputs: list[object] = [
        None,
        123,
        True,
        False,
        b'["vi"]',
        {"vi"},
        {"vi": True},
        "",
        "   ",
        "vi",
        "vi,en",
        '"vi"',
        "{}",
        "null",
        "[]",
        [],
        (),
        ["vi", ""],
        ["vi", "   "],
        ["vi", 123],
        ["vi", None],
        ["vi", True],
        ["nl"],
        ["ar"],
        ["xx"],
        ["other"],
        ["unknown"],
        ["und"],
        ["fr-bogus"],
        ["vi-VN"],
        ["vi\n"],
        ["vi\x00"],
    ]
    for bad in invalid_inputs:
        with pytest.raises(ValueError):
            normalize_supported_languages(bad)


def test_create_and_update_supported_languages_tag_only_retag_revisions_and_variants(
    tmp_path: Path,
) -> None:
    voice_dir = tmp_path / "voices"
    sources = _make_sample_bundle(tmp_path / "uploads")

    # Invalid/empty explicit tags fail before creating anything on disk.
    for bad_tags in ("", "[]", [], ["nl"], ["vi", "bogus"]):
        with pytest.raises(ValueError):
            create_omni_preset(voice_dir, "BadTags", sources, language="vi", supported_languages=bad_tags)
    assert not voice_dir.exists()

    # Create with reference language="vi" separate from explicit supported_languages=["en", "ja"].
    vid = create_omni_preset(
        voice_dir,
        "Hoa",
        sources,
        language="vi",
        supported_languages='["en", "ja", "EN"]',
    )
    preset_dir = voice_dir / "Hoa"
    manifest = json.loads((preset_dir / "voice.json").read_text(encoding="utf-8"))
    assert manifest["language"] == "vi"
    assert manifest["supported_languages"] == ["en", "ja"]

    # Read returns one base + four emotion variants (no per-language synthetic duplication), all sharing IDs.
    samples = read_omni_samples(voice_dir)
    base = next(s for s in samples if s.id == vid)
    variants = [s for s in samples if s.base_voice_id == vid]
    assert len(samples) == 5
    assert base.language == "vi"
    assert base.supported_languages == ("en", "ja")
    assert {v.emotion for v in variants} == set(OMNI_EMOTIONS)
    assert all(v.language == "vi" and v.supported_languages == ("en", "ja") for v in variants)

    detail0 = get_omni_preset(voice_dir, vid)
    assert detail0["language"] == "vi"
    assert detail0["supported_languages"] == ["en", "ja"]
    rev0 = detail0["revision"]

    # Seed distinct audio_revisions & transcripts on base and variants to verify retag does NOT reset conditioning.
    manifest["sample_text"] = "Câu gốc."
    manifest["audio_revision"] = "base-audio-rev-1"
    for emo in OMNI_EMOTIONS:
        manifest["samples"][emo]["sample_text"] = f"Thoại {emo}."
        manifest["samples"][emo]["audio_revision"] = f"{emo}-audio-rev-1"
    (preset_dir / "voice.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    detail_seeded = get_omni_preset(voice_dir, vid)
    rev_seeded = detail_seeded["revision"]

    # No-op retag with identical canonical order keeps revision unchanged.
    noop = update_omni_preset(
        voice_dir,
        vid,
        supported_languages=["EN", "ja"],
        expected_revision=rev_seeded,
    )
    assert noop["revision"] == rev_seeded

    # Tag-only edit (retag & remove primary): changes revision, keeps ID/reference language/audio_revision/transcripts.
    retagged = update_omni_preset(
        voice_dir,
        vid,
        supported_languages='["ja", "fr", "vi"]',
        expected_revision=rev_seeded,
    )
    assert retagged["id"] == vid
    assert retagged["language"] == "vi"
    assert retagged["supported_languages"] == ["ja", "fr", "vi"]
    assert retagged["revision"] != rev_seeded

    # Stale revision guard blocks concurrent/stale tag-only edit.
    with pytest.raises(OmniPresetConflictError):
        update_omni_preset(voice_dir, vid, supported_languages=["vi"], expected_revision=rev_seeded)

    # Removing primary 'vi' from explicit tags makes it ineligible for 'vi' while keeping reference language='vi'.
    removed_primary = update_omni_preset(
        voice_dir,
        vid,
        supported_languages=["ja"],
        expected_revision=retagged["revision"],
    )
    assert removed_primary["supported_languages"] == ["ja"]
    assert removed_primary["language"] == "vi"
    assert removed_primary["revision"] != retagged["revision"]

    samples_after = read_omni_samples(voice_dir)
    base_after = next(s for s in samples_after if s.id == vid)
    variants_after = [s for s in samples_after if s.base_voice_id == vid]
    assert base_after.language == "vi"
    assert base_after.supported_languages == ("ja",)
    assert base_after.sample_text == "Câu gốc."
    assert base_after.audio_revision == "base-audio-rev-1"
    assert all(
        v.language == "vi"
        and v.supported_languages == ("ja",)
        and v.audio_revision == f"{v.emotion}-audio-rev-1"
        and v.sample_text == f"Thoại {v.emotion}."
        for v in variants_after
    )

    # Rename without passing supported_languages preserves explicit tags.
    renamed = update_omni_preset(
        voice_dir,
        vid,
        name="Hoa Mới",
        expected_revision=removed_primary["revision"],
    )
    assert renamed["label"] == "Hoa Mới"
    assert renamed["supported_languages"] == ["ja"]
    assert (voice_dir / "Hoa Mới" / "voice.json").is_file()
    assert json.loads((voice_dir / "Hoa Mới" / "voice.json").read_text(encoding="utf-8"))[
        "supported_languages"
    ] == ["ja"]

    # Invalid supported_languages on update raises ValueError without modifying disk.
    for bad_tags in ("", "[]", [], ["nl"]):
        with pytest.raises(ValueError):
            update_omni_preset(voice_dir, vid, supported_languages=bad_tags)
    assert get_omni_preset(voice_dir, vid) == renamed
    assert rev0 != renamed["revision"]


def test_old_records_manual_legacy_migration_and_corrupt_supported_languages(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    uploads = tmp_path / "uploads"
    n1 = _write_pcm_wav(uploads / "n1.wav", sample_value=123)
    h1 = _write_pcm_wav(uploads / "h1.wav", sample_value=234)

    # 1) Old grouped preset with region-qualified single language and NO supported_languages key.
    old_id = create_omni_preset(voice_dir, "OldRegion", {"neutral": n1, "happy": h1}, language="en-US")
    old_manifest = json.loads((voice_dir / "OldRegion" / "voice.json").read_text(encoding="utf-8"))
    assert "supported_languages" not in old_manifest
    old_samples = [s for s in read_omni_samples(voice_dir) if s.id == old_id or s.base_voice_id == old_id]
    assert len(old_samples) == 3
    assert all(s.language == "en-us" and s.supported_languages == ("en-us",) for s in old_samples)

    # Rename old preset without supported_languages -> does NOT widen/rewrite supported_languages.
    renamed_old = update_omni_preset(voice_dir, old_id, name="OldRegionRenamed")
    assert renamed_old["supported_languages"] == ["en-us"]
    assert "supported_languages" not in json.loads(
        (voice_dir / "OldRegionRenamed" / "voice.json").read_text(encoding="utf-8")
    )

    # Explicit tag edit on old preset persists supported_languages and changes revision.
    retagged_old = update_omni_preset(
        voice_dir,
        old_id,
        supported_languages=["en"],
        expected_revision=renamed_old["revision"],
    )
    assert retagged_old["supported_languages"] == ["en"]
    assert retagged_old["revision"] != renamed_old["revision"]

    # 2) Manual folder (no voice.json) gets ("vi",) on base and variants; tag-only edit converts it cleanly.
    manual_dir = voice_dir / "ManualVoice"
    _write_pcm_wav(manual_dir / "neutral.wav", sample_value=301)
    _write_pcm_wav(manual_dir / "sad.wav", sample_value=302)
    manual_base = next(s for s in read_omni_samples(voice_dir) if s.label == "ManualVoice" and not s.base_voice_id)
    manual_var = next(s for s in read_omni_samples(voice_dir) if s.base_voice_id == manual_base.id)
    assert manual_base.supported_languages == ("vi",)
    assert manual_var.supported_languages == ("vi",)

    manual_tagged = update_omni_preset(voice_dir, manual_base.id, supported_languages=["vi", "zh"])
    assert manual_tagged["id"] == manual_base.id
    assert manual_tagged["supported_languages"] == ["vi", "zh"]
    assert all(
        s.supported_languages == ("vi", "zh")
        for s in read_omni_samples(voice_dir)
        if s.id == manual_base.id or s.base_voice_id == manual_base.id
    )

    # 3) Legacy speaker with explicit supported_languages + legacy speaker without -> migration preserves both contracts.
    leg_tags_base = "1" * 32
    leg_tags_var = "2" * 32
    leg_old_base = "3" * 32
    _write_legacy_folder(
        voice_dir,
        leg_tags_base,
        {"label": "LegTagged", "language": "vi", "text": "Gốc tagged.", "supported_languages": ["en", "ja"]},
        mtime_ns=1_000,
    )
    _write_legacy_folder(
        voice_dir,
        leg_tags_var,
        {
            "label": "LegTagged (h)",
            "language": "vi",
            "text": "Vui tagged.",
            "base_voice_id": leg_tags_base,
            "emotion": "happy",
        },
        mtime_ns=1_001,
    )
    _write_legacy_folder(
        voice_dir,
        leg_old_base,
        {"label": "LegOldRegion", "language": "en-gb", "text": "Old UK."},
        mtime_ns=1_002,
    )

    # Before migration: legacy read inherits speaker supported_languages onto base and variants.
    pre_samples = {s.id: s for s in read_omni_samples(voice_dir)}
    assert pre_samples[leg_tags_base].supported_languages == ("en", "ja")
    assert pre_samples[leg_tags_var].supported_languages == ("en", "ja")
    assert pre_samples[leg_old_base].supported_languages == ("en-gb",)

    report = migrate_legacy_omni_presets(voice_dir)
    assert report.skipped == ()
    post_samples = {s.id: s for s in read_omni_samples(voice_dir)}
    assert post_samples[leg_tags_base].supported_languages == ("en", "ja")
    assert post_samples[leg_tags_var].supported_languages == ("en", "ja")
    assert post_samples[leg_old_base].supported_languages == ("en-gb",)
    assert json.loads((voice_dir / "LegTagged" / "voice.json").read_text(encoding="utf-8"))[
        "supported_languages"
    ] == ["en", "ja"]
    assert "supported_languages" not in json.loads(
        (voice_dir / "LegOldRegion" / "voice.json").read_text(encoding="utf-8")
    )

    # 4) Corrupt explicit supported_languages metadata must NEVER widen eligibility (must never fall back to language).
    for idx, corrupt_val in enumerate(["vi", [], None, 123, ["vi", "bogus"], ["nl"]]):
        corrupt_id = create_omni_preset(voice_dir, f"Corrupt{idx}", {"neutral": n1}, language="vi")
        c_path = voice_dir / f"Corrupt{idx}" / "voice.json"
        c_data = json.loads(c_path.read_text(encoding="utf-8"))
        c_data["supported_languages"] = corrupt_val
        c_path.write_text(json.dumps(c_data, ensure_ascii=False), encoding="utf-8")
        assert all(s.id != corrupt_id and s.base_voice_id != corrupt_id for s in read_omni_samples(voice_dir))
        with pytest.raises(FileNotFoundError):
            get_omni_preset(voice_dir, corrupt_id)

    # Corrupt legacy supported_languages is skipped safely without deleting or widening eligibility.
    corrupt_leg = "4" * 32
    _write_legacy_folder(
        voice_dir,
        corrupt_leg,
        {"label": "CorruptLeg", "language": "vi", "text": "Bad.", "supported_languages": ["nl"]},
        mtime_ns=1_003,
    )
    assert corrupt_leg not in {s.id for s in read_omni_samples(voice_dir)}
    mig2 = migrate_legacy_omni_presets(voice_dir)
    assert corrupt_leg in mig2.skipped
    assert (voice_dir / corrupt_leg / "voice.json").is_file()
