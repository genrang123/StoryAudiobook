from __future__ import annotations

import json
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from story_audiobook import local_tts, tts_worker
from story_audiobook.backend import Runner
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project

KOKORO_VOICES = [
    {"id": "af_maple", "label": "Maple", "language": "en-US"},
    {"id": "bf_vale", "label": "Vale", "language": "en-GB"},
    {"id": "zf_001", "label": "Zf 001", "language": "zh"},
]

FAKE_WORKER = """
import json, os, struct, sys, time, wave

def reply(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()

for line in sys.stdin:
    request = json.loads(line)
    command = request.get("command")
    if command == "load":
        reply({"ok": True, "result": {"sample_rate": 8000, "device": request["device"],
                                      "voices": %(voices)s}})
    elif command == "voices":
        reply({"ok": True, "result": %(voices)s})
    elif command == "synthesize":
        if request["text"] == "SLOW":
            time.sleep(30)
        path = request["output_path"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(struct.pack("<800h", *([1000] * 800)))
        reply({"ok": True, "result": {"output_path": path, "sample_rate": 8000}})
    elif command == "close":
        reply({"ok": True, "result": None})
        break
    else:
        reply({"ok": False, "error_type": "ValueError", "error": "unknown command"})
"""


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number: int, payload: bytes) -> bytes:
    return _varint((number << 3) | 2) + _varint(len(payload)) + payload


def _onnx_model(entries: dict[str, str]) -> bytes:
    body = b"".join(_field(14, _field(1, k.encode()) + _field(2, v.encode())) for k, v in entries.items())
    return _field(1, _varint(7)) + _field(7, b"graph-bytes") + body


def test_read_onnx_metadata_skips_graph_and_parses_props(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(_onnx_model({"speaker_names": "af_maple,zf_001", "n_speakers": "2"}))

    assert tts_worker.read_onnx_metadata(model) == {"speaker_names": "af_maple,zf_001", "n_speakers": "2"}


def test_kokoro_speakers_map_language_from_official_names(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(_onnx_model({"speaker_names": "af_maple,bf_vale,zf_001,zm_009", "n_speakers": "4"}))

    voices, sids = tts_worker._discover_kokoro_onnx_voices(tmp_path, model)

    assert [v["id"] for v in voices] == ["af_maple", "bf_vale", "zf_001", "zm_009"]
    assert [v["language"] for v in voices] == ["en-US", "en-GB", "zh", "zh"]
    assert sids == {"af_maple": 0, "bf_vale": 1, "zf_001": 2, "zm_009": 3}
    assert all("Female" in v["label"] or "Male" in v["label"] for v in voices)


def test_kokoro_speaker_count_mismatch_is_rejected(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(_onnx_model({"speaker_names": "af_maple,zf_001", "n_speakers": "3"}))

    with pytest.raises(ValueError, match="inconsistent"):
        tts_worker._discover_kokoro_onnx_voices(tmp_path, model)


def test_kokoro_missing_speaker_metadata_never_invents_voices(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(_onnx_model({"model_type": "kokoro"}))

    with pytest.raises(ValueError, match="authoritative speaker metadata"):
        tts_worker._discover_kokoro_onnx_voices(tmp_path, model)


def test_kokoro_voices_json_manifest_orders_ids(tmp_path: Path) -> None:
    model = tmp_path / "model.onnx"
    model.write_bytes(_onnx_model({"model_type": "kokoro"}))
    (tmp_path / "voices.json").write_text(json.dumps({"zf_001": 1, "af_maple": 0}), encoding="utf-8")

    voices, sids = tts_worker._discover_kokoro_onnx_voices(tmp_path, model)

    assert sids == {"af_maple": 0, "zf_001": 1}
    assert [v["id"] for v in voices] == ["af_maple", "zf_001"]

    (tmp_path / "voices.json").write_text(json.dumps({"af_maple": 2, "zf_001": 5}), encoding="utf-8")
    with pytest.raises(ValueError, match="contiguous"):
        tts_worker._discover_kokoro_onnx_voices(tmp_path, model)


def test_unknown_kokoro_prefix_is_rejected() -> None:
    with pytest.raises(ValueError, match="language prefix"):
        tts_worker._kokoro_voice_entry("qf_mystery")


def test_lexicon_languages_come_from_sherpa_filenames() -> None:
    assert tts_worker._lexicon_languages(["a/lexicon-us-en.txt", "a/lexicon-zh.txt"]) == {"en", "zh"}
    assert tts_worker._lexicon_languages(["a/lexicon-gb-en.txt"]) == {"en"}
    assert tts_worker._lexicon_languages(["a/lexicon.txt"]) == {"en"}
    assert tts_worker._lexicon_languages(["a/notes.txt"]) == set()


def _config(tmp_path: Path, **overrides: object) -> local_tts.TtsConfig:
    kwargs: dict[str, object] = {
        "engine": "kokoro",
        "python": Path(sys.executable),
        "model": tmp_path / "model",
    }
    kwargs.update(overrides)
    if "model" not in overrides:
        Path(kwargs["model"]).mkdir(parents=True, exist_ok=True)
    return local_tts.TtsConfig(**kwargs)  # type: ignore[arg-type]


def test_config_rejects_invalid_content(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="engine"):
        _config(tmp_path, engine="piper")
    with pytest.raises(ValueError, match="device"):
        _config(tmp_path, device="mps")
    with pytest.raises(ValueError, match="python"):
        _config(tmp_path, python=tmp_path / "missing-python.exe")
    with pytest.raises(ValueError, match="model"):
        _config(tmp_path, model=tmp_path / "missing-model")
    with pytest.raises(ValueError, match="hf_cache is required"):
        _config(tmp_path, engine="vieneu")


def test_model_identity_is_portable_and_detects_weight_drift(tmp_path: Path) -> None:
    first = _config(tmp_path / "a")
    second = _config(tmp_path / "b")
    payload = bytes(range(256)) * 8192
    for config in (first, second):
        (config.model / "model.onnx").write_bytes(payload)
        (config.model / "tokens.txt").write_text("a 1\n", encoding="utf-8")

    identity = local_tts.model_identity(first)
    assert identity == local_tts.model_identity(second)

    (first.model / "tokens.txt").write_text("a 2\n", encoding="utf-8")
    assert local_tts.model_identity(first) != identity


def test_omnivoice_catalog_growth_does_not_invalidate_saved_model_assignments(tmp_path: Path) -> None:
    voice_dir = tmp_path / "voices"
    config = _config(tmp_path, engine="omnivoice", voice_dir=voice_dir)
    weights = config.model / "model.safetensors"
    weights.write_bytes(b"initial weights")
    identity = local_tts.model_identity(config)

    voice_dir.mkdir()
    (voice_dir / "voice.json").write_text('{"language":"vi"}', encoding="utf-8")
    download_cache = config.model / ".cache" / "huggingface"
    download_cache.mkdir(parents=True)
    (download_cache / "model.safetensors.metadata").write_text("new revision receipt", encoding="utf-8")
    assert local_tts.model_identity(config) == identity

    weights.write_bytes(b"updated weights")
    assert local_tts.model_identity(config) != identity
    with pytest.raises(ValueError, match="ngoài snapshot"):
        _config(tmp_path, engine="omnivoice", voice_dir=config.model / "voices")


def test_worker_path_resolves_sibling_and_rejects_missing(tmp_path: Path) -> None:
    assert local_tts.worker_path().name == "tts_worker.py"
    (tmp_path / "tts_worker.py").write_text("# worker\n", encoding="utf-8")
    assert local_tts.worker_path(tmp_path) == (tmp_path / "tts_worker.py").resolve()
    with pytest.raises(ValueError, match="not found"):
        local_tts.worker_path(tmp_path / "missing.py")


def _write_fake_worker(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    script = root / "tts_worker.py"
    script.write_text(FAKE_WORKER % {"voices": json.dumps(KOKORO_VOICES)}, encoding="utf-8")
    return script


def test_session_round_trip_writes_mono_wav(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = _write_fake_worker(tmp_path / "worker")
    monkeypatch.setattr(local_tts, "worker_path", lambda path=None: script)
    config = _config(tmp_path)
    with local_tts.TtsSession(config, timeout=20) as session:
        assert session.voices() == [
            local_tts.Voice(id="af_maple", label="Maple", language="en-US"),
            local_tts.Voice(id="bf_vale", label="Vale", language="en-GB"),
            local_tts.Voice(id="zf_001", label="Zf 001", language="zh"),
        ]
        output = tmp_path / "out" / "clip.wav"
        session.synthesize("Xin chào", "af_maple", "en", output)
        with wave.open(str(output), "rb") as wf:
            assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate()) == (1, 2, 8000)
            assert wf.getnframes() == 800

        with pytest.raises(ValueError, match="Unknown voice_id"):
            session.synthesize("hi", "af_missing", "en", tmp_path / "bad.wav")
        with pytest.raises(ValueError, match="incompatible with"):
            session.synthesize("你好", "af_maple", "zh", tmp_path / "bad.wav")
        with pytest.raises(ValueError, match="voice_id"):
            session.synthesize("hi", "  ", "en", tmp_path / "bad.wav")

    with pytest.raises(RuntimeError, match="closed"):
        session.voices()


def test_voice_proposals_only_use_voices_compatible_with_reading_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _write_fake_worker(tmp_path / "worker")
    monkeypatch.setattr(local_tts, "worker_path", lambda path=None: script)
    config = _config(tmp_path)
    (config.model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    with Project(tmp_path / "project", create=True) as project:
        project.edit_chapters([DraftChapter('One', 'Hello.')])
        with project.db:
            project.apply_analysis(1, 0, 6, [AnalysisSpan(0, 6, 'narrator', '')], [], {})
        runner = Runner(project)
        runner.propose_voices("original", config, "en-US")
        assert {role: voice for role, (_, voice, _) in project.voice_assignments("original", "kokoro").items()} == {
            "narrator": "af_maple",
        }


def test_session_timeout_terminates_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = _write_fake_worker(tmp_path / "worker")
    monkeypatch.setattr(local_tts, "worker_path", lambda path=None: script)
    session = local_tts.TtsSession(_config(tmp_path), timeout=1.0)
    with pytest.raises(TimeoutError):
        session.synthesize("SLOW", "af_maple", "en", tmp_path / "slow.wav")
    session.close()
    with pytest.raises(RuntimeError, match="closed"):
        session.voices()


def test_omnivoice_description_and_sample_survive_catalog_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_dir = tmp_path / "model"
    voice_dir = tmp_path / "voices"
    for name in ("config.json", "model.safetensors", "tokenizer.json", "tokenizer_config.json",
                 "audio_tokenizer/config.json", "audio_tokenizer/model.safetensors",
                 "audio_tokenizer/preprocessor_config.json"):
        path = model_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")

    class Model:
        device = SimpleNamespace(type="cpu")
        sampling_rate = 8000

        def supported_language_ids(self):
            return ["vi"]

        def generate(self, *, text, language, instruct):
            assert (text, language, instruct) == ("Xin chào. Tôi đang kể một câu chuyện.", "vi", "female, young adult, low pitch")
            return ([0.0],)

        def create_voice_clone_prompt(self, *, ref_audio, ref_text):
            assert Path(ref_audio).is_file()
            return object()

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(float16="float16", float32="float32"))
    monkeypatch.setitem(sys.modules, "omnivoice", SimpleNamespace(
        OmniVoice=SimpleNamespace(from_pretrained=lambda *_, **__: Model()),
    ))

    def write_wav(path, _audio, rate):
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(b"\0\0" * rate)

    monkeypatch.setattr(tts_worker, "_write_mono_wav", write_wav)
    load = dict(engine="omnivoice", model_path=str(model_dir), device="cpu", voice_dir=str(voice_dir))
    worker = tts_worker.Worker()
    worker.load(load)
    result = worker._create_omni_voice(dict(
        label="Alice", language="vi", text="Xin chào. Tôi đang kể một câu chuyện.",
        instruct="female, young adult, low pitch", reference="",
    ))
    voice = local_tts.TtsSession._parse_voice(result["voice"])
    assert voice.description == "female, young adult, low pitch"
    assert voice.sample_text == "Xin chào. Tôi đang kể một câu chuyện."
    assert voice.preview == Path(result["preview"]) and voice.preview.is_file()

    legacy = voice_dir / ("0" * 32)
    legacy.mkdir()
    write_wav(legacy / "reference.wav", None, 8000)
    (legacy / "voice.json").write_text(json.dumps(dict(label="Cũ", language="vi", text="Mẫu cũ.")), encoding="utf-8")
    reloaded = tts_worker.Worker().load(load)
    catalog = {v.id: v for v in map(local_tts.TtsSession._parse_voice, reloaded["voices"])}
    assert catalog[voice.id] == voice
    assert catalog[legacy.name].description == ""
    assert catalog[legacy.name].sample_text == "Mẫu cũ."
    assert catalog[legacy.name].preview == legacy / "reference.wav"
