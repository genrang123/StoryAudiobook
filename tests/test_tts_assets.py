from __future__ import annotations

import json
import os
import struct
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from story_audiobook.speech import local_tts, tts_worker
from story_audiobook.pipeline.backend import Runner
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project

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
        if request["text"] == "INVALID_AUDIO":
            reply({"ok": False, "error_type": "ValueError", "error": "TTS engine returned invalid mono audio samples",
                   "audio_diagnostics": {"problem": "empty", "shape": [0], "samples": 0, "sample_rate": 24000,
                                         "nan_samples": 0, "inf_samples": 0}})
            continue
        path = request["output_path"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(struct.pack("<800h", *([1000] * 800)))
        reply({"ok": True, "result": {"output_path": path, "sample_rate": 8000}})
    elif command == "synthesize_batch":
        for item in request["clips"]:
            path = item["output_path"]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(8000)
                wf.writeframes(struct.pack("<h", len(item["text"])))
        reply({"ok": True, "result": {"outputs": [item["output_path"] for item in request["clips"]]}})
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
    worker_file = tmp_path / "tts_worker.py"
    worker_file.write_text("# worker\n", encoding="utf-8")
    assert local_tts.worker_path(tmp_path) == worker_file.resolve()
    assert local_tts.worker_path(worker_file) == worker_file.resolve()
    with pytest.raises(ValueError, match="not found"):
        local_tts.worker_path(tmp_path / "missing.py")


def _write_fake_worker(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    script = root / "tts_worker.py"
    script.write_text(FAKE_WORKER % {"voices": json.dumps(KOKORO_VOICES)}, encoding="utf-8")
    return script


@pytest.mark.parametrize('count', [1, 3, 4, 8])
def test_session_batch_round_trip_and_validation(tmp_path, monkeypatch, count):
    script = _write_fake_worker(tmp_path / 'worker')
    monkeypatch.setattr(local_tts, 'worker_path', lambda path=None: script)
    config = _config(tmp_path, engine='omnivoice', voice_dir=tmp_path / 'voices')
    with local_tts.TtsSession(config, timeout=20) as session:
        clips = [('Hello' + '!' * n, 'af_maple', 'en', tmp_path / f'{n}.wav') for n in range(count)]
        session.synthesize_batch(clips)
        for n, (_, _, _, output) in enumerate(clips):
            with wave.open(str(output), 'rb') as wav:
                assert int.from_bytes(wav.readframes(1), 'little') == 5 + n
        oversized = [('Hello', 'af_maple', 'en', tmp_path / f'large-{n}.wav') for n in range(9)]
        for bad in ([], oversized, [clips[0], clips[0]], [('Hello', 'missing', 'en', tmp_path / 'bad.wav')],
                    [('Hello', 'af_maple', 'vi', tmp_path / 'bad.wav')]):
            with pytest.raises(ValueError):
                session.synthesize_batch(bad)


@pytest.mark.parametrize('fault', [None, 'invalid_audio', 'short_result', 'unknown_voice', 'duplicate_path', 'too_many'])
def test_omnivoice_batch_preserves_voice_order_and_reports_failed_item(tmp_path, monkeypatch, fault):
    worker = tts_worker.Worker()
    worker.engine = 'omnivoice'
    worker.sample_rate = 24000
    worker._voice_langs = {'one': 'vi', 'two': 'vi'}
    worker._omni_prompts = {'one': 'prompt-one', 'two': 'prompt-two'}
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return list(range(11, 19))[:7 if fault == 'short_result' else 8]

    worker.model = SimpleNamespace(generate=generate, supported_language_ids=lambda: ['vi'])

    def write(output, value, rate):
        if fault == 'invalid_audio' and value == 12:
            error = ValueError('invalid samples')
            error._tts_diagnostics = {'problem': 'empty'}
            raise error
        output.write_text(str(value))

    monkeypatch.setattr(tts_worker, '_write_mono_wav', write)
    clips = [dict(text=f'Clip {n}', voice_id=voice, language='vi', output_path=str(tmp_path / f'{n}.wav'))
             for n, voice in enumerate(['one', 'two'] * 4)]
    if fault == 'unknown_voice':
        clips[-1]['voice_id'] = 'missing'
    elif fault == 'duplicate_path':
        clips[-1]['output_path'] = clips[0]['output_path']
    elif fault == 'too_many':
        clips.append(dict(text='Ninth clip', voice_id='one', language='vi', output_path=str(tmp_path / '8.wav')))
    if fault:
        with pytest.raises((ValueError, RuntimeError)) as failure:
            worker.dispatch(dict(command='synthesize_batch', clips=clips))
        if fault == 'invalid_audio':
            assert failure.value._tts_diagnostics == {'problem': 'empty', 'batch_index': 1}
        if fault in ('unknown_voice', 'duplicate_path', 'too_many'):
            assert not calls
        return
    worker.dispatch(dict(command='synthesize_batch', clips=clips))
    assert calls == [dict(text=[f'Clip {n}' for n in range(8)], language=['vi'] * 8,
                          voice_clone_prompt=['prompt-one', 'prompt-two'] * 4,
                          denoise=False, guidance_scale=2.3, postprocess_output=False, fade_duration=0)]
    assert [(tmp_path / f'{n}.wav').read_text() for n in range(8)] == [str(n) for n in range(11, 19)]


def test_session_preserves_worker_audio_failure_metadata(tmp_path, monkeypatch):
    script = _write_fake_worker(tmp_path / 'worker')
    monkeypatch.setattr(local_tts, 'worker_path', lambda path=None: script)
    with local_tts.TtsSession(_config(tmp_path), timeout=20) as session:
        with pytest.raises(ValueError, match='invalid mono') as failure:
            session.synthesize('INVALID_AUDIO', 'af_maple', 'en', tmp_path / 'bad.wav')
        assert failure.value._tts_diagnostics == {
            'problem': 'empty', 'shape': [0], 'samples': 0, 'sample_rate': 24000,
            'nan_samples': 0, 'inf_samples': 0}
        assert not (tmp_path / 'bad.wav').exists()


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

        def generate(self, *, text, language, instruct, postprocess_output, fade_duration):
            assert (text, language, instruct) == ("Xin chào. Tôi đang kể một câu chuyện.", "vi", "female, young adult, low pitch")
            assert postprocess_output is False and fade_duration == 0
            return ([0.0],)

        def create_voice_clone_prompt(self, *, ref_audio, ref_text, preprocess_prompt):
            assert preprocess_prompt is False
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


@pytest.fixture
def omni_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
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
            return ["vi", "en"]

        def generate(self, **kwargs):
            raise AssertionError("Reference imports must not generate or download voices")

        def create_voice_clone_prompt(self, *, ref_audio, ref_text, preprocess_prompt):
            assert preprocess_prompt is False
            assert Path(ref_audio).is_file()
            return (Path(ref_audio).read_bytes(), ref_text)

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(float16="float16", float32="float32"))
    monkeypatch.setitem(sys.modules, "omnivoice", SimpleNamespace(
        OmniVoice=SimpleNamespace(from_pretrained=lambda *_, **__: Model()),
    ))
    reference = tmp_path / "user.wav"
    with wave.open(str(reference), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(struct.pack("<h", 1200) * 8000)
    load = dict(engine="omnivoice", model_path=str(model_dir), device="cpu", voice_dir=str(voice_dir))
    worker = tts_worker.Worker()
    worker.load(load)
    request = dict(label="Alice", language="vi", text="Xin chào.", instruct="", reference=str(reference))
    base = worker.dispatch(dict(command="create_voice", **request))["voice"]
    return worker, load, request, base


@pytest.mark.parametrize("emotion", ["neutral", "angry", "sad", "happy"])
def test_emotion_reference_survives_reload_without_changing_original(omni_catalog, emotion):
    worker, load, request, base = omni_catalog
    root = Path(load["voice_dir"])
    original = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    source = Path(request["reference"]).read_bytes()
    result = worker.dispatch(dict(command="create_voice", **request, base_voice_id=base["id"], emotion=emotion))
    variant = local_tts.TtsSession._parse_voice(result["voice"])
    assert variant.id != base["id"] and len(variant.id) == 32
    assert variant.base_voice_id == base["id"] and variant.emotion == emotion
    assert variant.label != base["label"] and emotion in variant.label
    assert variant.preview.parent == root / variant.id
    saved = json.loads((variant.preview.parent / "voice.json").read_text(encoding="utf-8"))
    assert saved["base_voice_id"] == base["id"] and saved["emotion"] == emotion
    assert all(path.read_bytes() == content for path, content in original.items())
    assert Path(request["reference"]).read_bytes() == source

    # A variant must reload even when its UUID sorts before its parent.
    earlier_id = "0" * 32
    variant.preview.parent.rename(root / earlier_id)
    reloaded = tts_worker.Worker()
    reloaded.load(load)
    catalog = {voice["id"]: voice for voice in reloaded.voices()}
    assert catalog[base["id"]] == base
    restored = local_tts.TtsSession._parse_voice(catalog[earlier_id])
    assert restored.base_voice_id == base["id"] and restored.emotion == emotion
    assert restored.label == variant.label and restored.sample_text == request["text"]
    assert restored.preview == root / earlier_id / "reference.wav"
    assert reloaded._omni_prompt(earlier_id)[1] == request["text"]
    with pytest.raises(ValueError, match="đã có mẫu"):
        reloaded.dispatch(dict(command="create_voice", **request, base_voice_id=base["id"], emotion=emotion))
    assert {path.name for path in root.iterdir()} == {base["id"], earlier_id}


@pytest.mark.parametrize("changes, message", [
    ({"base_voice_id": "missing", "emotion": "sad"}, "Không tìm thấy"),
    ({"base_voice_id": "", "emotion": "sad"}, "Chọn giọng gốc"),
    ({"emotion": "excited"}, "Chọn giọng gốc"),
    ({"emotion": "Happy"}, "Chọn giọng gốc"),
    ({"emotion": ""}, "Chọn giọng gốc"),
    ({"emotion": None}, "văn bản"),
    ({"base_voice_id": None}, "văn bản"),
    ({"language": "en"}, "Ngôn ngữ"),
    ({"language": "vi-vn", "base_language": "vi-us"}, "Ngôn ngữ"),
    ({"reference": "", "instruct": "sad voice"}, "tệp WAV"),
    ({"text": ""}, "câu mẫu"),
])
def test_emotion_reference_rejects_invalid_metadata_without_writing(omni_catalog, changes, message):
    worker, load, request, base = omni_catalog
    root = Path(load["voice_dir"])
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    payload = dict(command="create_voice", **request, base_voice_id=base["id"], emotion="sad")
    changes = dict(changes)
    if "base_language" in changes:
        base["language"] = changes.pop("base_language")
    payload.update(changes)
    with pytest.raises(ValueError, match=message):
        worker.dispatch(payload)
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    assert {path.name for path in root.iterdir()} == {base["id"]}


def test_emotion_reference_rejects_variant_parent_and_duplicate_mapping(omni_catalog):
    worker, load, request, base = omni_catalog
    root = Path(load["voice_dir"])
    variant = worker.dispatch(dict(command="create_voice", **request,
                                   base_voice_id=base["id"], emotion="angry"))["voice"]
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    for parent, emotion, message in [(variant["id"], "sad", "giọng cảm xúc làm giọng gốc"),
                                     (base["id"], "angry", "đã có mẫu angry")]:
        with pytest.raises(ValueError, match=message):
            worker.dispatch(dict(command="create_voice", **request, base_voice_id=parent, emotion=emotion))
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    assert worker.voices() == [base, variant]


@pytest.mark.parametrize("fields", [
    {"base_voice_id": None, "emotion": "sad"},
    {"base_voice_id": 1, "emotion": "sad"},
    {"base_voice_id": "parent", "emotion": ["sad"]},
    {"base_voice_id": "parent", "emotion": "excited"},
    {"base_voice_id": "parent", "emotion": ""},
    {"base_voice_id": "", "emotion": "sad"},
    {"base_voice_id": " parent", "emotion": "sad"},
    {"base_voice_id": "voice", "emotion": "sad"},
])
def test_session_rejects_malformed_emotion_metadata(fields):
    with pytest.raises(RuntimeError, match="emotion metadata"):
        local_tts.TtsSession._parse_voice(dict(id="voice", label="Voice", language="vi", **fields))


def test_session_create_voice_preserves_default_request_and_variant_fields(tmp_path, monkeypatch):
    session = local_tts.TtsSession.__new__(local_tts.TtsSession)
    session._voices = []
    session._voice_map = {}
    preview = tmp_path / "reference.wav"
    preview.write_bytes(b"preview")
    calls = []

    def request(command, **kwargs):
        calls.append((command, kwargs))
        voice = dict(id=str(len(calls)), label="Voice", language="vi", preview=str(preview))
        voice.update({key: kwargs[key] for key in ("base_voice_id", "emotion") if key in kwargs})
        return {"voice": voice, "preview": str(preview)}

    monkeypatch.setattr(session, "_request", request)
    base, _ = session.create_voice("Voice", "vi", "Xin chào.", reference="user.wav")
    assert calls[0] == ("create_voice", dict(label="Voice", language="vi", text="Xin chào.",
                                            instruct="", reference="user.wav"))
    variant, _ = session.create_voice("Voice", "vi", "Xin chào.", reference="user.wav",
                                      base_voice_id=base.id, emotion="happy")
    assert calls[1][1]["base_voice_id"] == base.id and calls[1][1]["emotion"] == "happy"
    assert variant.base_voice_id == base.id and variant.emotion == "happy"
    assert session._voice_map[variant.id] == variant


def test_emotion_reference_accepts_compatible_language_tag(omni_catalog):
    worker, _, request, base = omni_catalog
    request = dict(request, language="vi-vn")
    variant = worker.dispatch(dict(command="create_voice", **request,
                                   base_voice_id=base["id"], emotion="happy"))["voice"]
    assert variant["language"] == "vi-vn" and variant["base_voice_id"] == base["id"]


@pytest.mark.parametrize("fields", [
    {"base_voice_id": None, "emotion": None},
    {"base_voice_id": [], "emotion": ""},
    {"base_voice_id": "missing", "emotion": "sad"},
    {"emotion": "excited"},
    {"emotion": None},
    {"language": "en"},
])
def test_catalog_reload_rejects_invalid_variant_metadata(omni_catalog, fields):
    _, load, request, base = omni_catalog
    folder = Path(load["voice_dir"]) / ("0" * 32)
    folder.mkdir()
    (folder / "reference.wav").write_bytes(Path(request["reference"]).read_bytes())
    metadata = dict(label="Invalid", language="vi", text="Xin chào.",
                    base_voice_id=base["id"], emotion="sad")
    metadata.update(fields)
    path = folder / "voice.json"
    path.write_text(json.dumps(metadata), encoding="utf-8")
    before = path.read_bytes()
    reloaded = tts_worker.Worker()
    reloaded.load(load)
    assert reloaded.voices() == [base]
    assert path.read_bytes() == before


def test_catalog_reload_rejects_newer_duplicate_mapping_without_deleting_files(omni_catalog):
    worker, load, request, base = omni_catalog
    original = worker.dispatch(dict(command="create_voice", **request,
                                    base_voice_id=base["id"], emotion="sad"))["voice"]
    root = Path(load["voice_dir"])
    source = root / original["id"]
    newer = root / ("0" * 32)
    newer.mkdir()
    for name in ("voice.json", "reference.wav"):
        (newer / name).write_bytes((source / name).read_bytes())
    os.utime(source / "voice.json", ns=(1_000_000_000, 1_000_000_000))
    os.utime(newer / "voice.json", ns=(2_000_000_000, 2_000_000_000))
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    reloaded = tts_worker.Worker()
    reloaded.load(load)
    assert reloaded.voices() == [base, original]
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before


@pytest.mark.parametrize("frames, accepted", [(4000, False), (160000, True), (160001, False)])
def test_emotion_reference_keeps_existing_wav_duration_limits(omni_catalog, frames, accepted):
    worker, _, request, base = omni_catalog
    with wave.open(request["reference"], "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(struct.pack("<h", 1200) * frames)
    payload = dict(command="create_voice", **request, base_voice_id=base["id"], emotion="sad")
    if accepted:
        variant = worker.dispatch(payload)["voice"]
        assert variant["base_voice_id"] == base["id"] and variant["emotion"] == "sad"
    else:
        with pytest.raises(ValueError, match="1–20 giây"):
            worker.dispatch(payload)
        assert worker.voices() == [base]


def test_tts_session_joins_stderr_on_crash_and_falls_back_when_taskkill_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import queue
    import subprocess
    import threading
    from unittest.mock import MagicMock

    session = local_tts.TtsSession.__new__(local_tts.TtsSession)
    session.timeout = 2.0
    session._responses = queue.Queue()
    session._errors = local_tts.deque(maxlen=200)
    session._threads = []

    proc = MagicMock()
    proc.pid = 424242
    proc.poll.return_value = None
    proc.stdin = MagicMock()
    proc.stdout = MagicMock()
    proc.stderr = MagicMock()
    session._process = proc

    def emit_stderr() -> None:
        session._errors.append("CUDA out of memory traceback")

    session._threads.append(threading.Thread(target=emit_stderr))
    session._threads[0].start()
    session._responses.put(None)

    monkeypatch.setattr(
        local_tts.subprocess,
        "run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired(["taskkill"], 5)),
    )
    with pytest.raises(RuntimeError, match="CUDA out of memory traceback"):
        session._request("voices")
    if os.name == "nt":
        proc.kill.assert_called()


def test_voice_catalog_cache_roundtrip_and_invalidation(tmp_path: Path) -> None:
    import sys

    kokoro_dir = tmp_path / "kokoro"
    kokoro_dir.mkdir()
    model_file = kokoro_dir / "model.onnx"
    model_file.write_bytes(b"v1")
    config = local_tts.TtsConfig(engine="kokoro", python=Path(sys.executable), model=kokoro_dir)
    cache_path = tmp_path / "voice-catalog-cache.json"

    voices = [local_tts.Voice(id="k1", label="Kokoro 1", language="vi", description="Warm")]
    local_tts.save_cached_voices(cache_path, config, "vi", voices)
    assert local_tts.load_cached_voices(cache_path, config, "vi") == voices
    assert local_tts.load_cached_voices(cache_path, config, "en") is None

    model_file.write_bytes(b"v2-changed")
    assert local_tts.load_cached_voices(cache_path, config, "vi") is None

    omni_dir = tmp_path / "omni"
    omni_dir.mkdir()
    (omni_dir / "config.json").write_text("{}", encoding="utf-8")
    voice_dir = tmp_path / "omni-voices"
    voice_dir.mkdir()
    omni_cfg = local_tts.TtsConfig(
        engine="omnivoice", python=Path(sys.executable), model=omni_dir, voice_dir=voice_dir,
    )
    preview = voice_dir / "v1" / "reference.wav"
    preview.parent.mkdir()
    preview.write_bytes(b"RIFF1")
    (preview.parent / "voice.json").write_text('{"label":"A"}', encoding="utf-8")
    omni_voices = [local_tts.Voice(id="v1", label="A", language="vi", preview=preview)]
    local_tts.save_cached_voices(cache_path, omni_cfg, "vi", omni_voices)
    assert local_tts.load_cached_voices(cache_path, omni_cfg, "vi") == omni_voices

    added = voice_dir / "v2" / "reference.wav"
    added.parent.mkdir()
    added.write_bytes(b"RIFF2")
    (added.parent / "voice.json").write_text('{"label":"B"}', encoding="utf-8")
    assert local_tts.load_cached_voices(cache_path, omni_cfg, "vi") is None


def test_list_omnivoice_voices_reads_base_and_four_emotions_from_disk(tmp_path: Path) -> None:
    voice_dir = tmp_path / "omnivoice-voices"
    voice_dir.mkdir()
    base_id = "1" * 32
    en_id = "2" * 32

    def write_entry(folder_id: str, data: dict[str, object], mtime_ns: int | None = None) -> None:
        folder = voice_dir / folder_id
        folder.mkdir()
        (folder / "reference.wav").write_bytes(b"RIFF")
        meta = folder / "voice.json"
        meta.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        if mtime_ns is not None:
            os.utime(meta, ns=(mtime_ns, mtime_ns))

    write_entry(base_id, {"label": "An", "language": "vi", "text": "Xin chào.", "description": "Trầm ấm"})
    write_entry(en_id, {"label": "Alex", "language": "en-us", "text": "Hello."})
    emotions = ("neutral", "angry", "sad", "happy")
    for idx, emotion in enumerate(emotions, 3):
        write_entry(
            f"{idx}" * 32,
            {
                "label": f"An ({emotion})",
                "language": "vi",
                "text": f"Mẫu {emotion}",
                "description": emotion,
                "base_voice_id": base_id,
                "emotion": emotion,
            },
            mtime_ns=1_000_000_000 + idx,
        )
    # Duplicate older/newer sad tie-breaking: newer entry must be ignored in favor of older entry.
    write_entry(
        "9" * 32,
        {
            "label": "An (sad newer)",
            "language": "vi",
            "text": "Mẫu sad mới",
            "base_voice_id": base_id,
            "emotion": "sad",
        },
        mtime_ns=2_000_000_000,
    )

    vi_voices = local_tts.list_omnivoice_voices(voice_dir, "vi")
    assert vi_voices[0].id == base_id
    assert vi_voices[0].label == "An"
    assert vi_voices[0].description == "Trầm ấm"
    variants = [v for v in vi_voices if v.base_voice_id == base_id]
    assert [(v.emotion, v.id, v.label) for v in variants] == [
        ("neutral", "3" * 32, "An (neutral) [neutral]"),
        ("angry", "4" * 32, "An (angry) [angry]"),
        ("sad", "5" * 32, "An (sad) [sad]"),
        ("happy", "6" * 32, "An (happy) [happy]"),
    ]
    assert all(v.id != en_id for v in vi_voices)

    en_voices = local_tts.list_omnivoice_voices(voice_dir, "en")
    assert [v.id for v in en_voices] == [en_id]


def test_worker_write_mono_wav_rejects_silent_and_near_silent_without_publishing(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")

    zero_out = tmp_path / "zero.wav"
    with pytest.raises(ValueError, match="silent") as zero_err:
        tts_worker._write_mono_wav(zero_out, np.zeros(24000, dtype=np.float32), 24000)
    assert getattr(zero_err.value, "_tts_diagnostics", {}).get("problem") == "silent"
    assert not zero_out.exists()

    # Near-silent peak 4/32768 (~-78 dBFS) must be rejected without writing output
    near_silent = np.zeros(24000, dtype=np.float32)
    near_silent[100] = 4.0 / 32767.0
    near_out = tmp_path / "near.wav"
    with pytest.raises(ValueError, match="silent") as near_err:
        tts_worker._write_mono_wav(near_out, near_silent, 24000)
    assert getattr(near_err.value, "_tts_diagnostics", {}).get("problem") == "silent"
    assert getattr(near_err.value, "_tts_diagnostics", {}).get("peak_pcm") == 4
    assert not near_out.exists()

    # Legitimate quiet speech (~-48 dBFS, peak=120) must be accepted
    quiet_audio = np.full(2400, 120.0 / 32767.0, dtype=np.float32)
    quiet_out = tmp_path / "quiet.wav"
    tts_worker._write_mono_wav(quiet_out, quiet_audio, 24000)
    assert quiet_out.is_file() and quiet_out.stat().st_size > 44


def test_worker_omnivoice_retries_silent_takes_and_fails_cleanly_if_exhausted(tmp_path: Path) -> None:
    np = pytest.importorskip("numpy")

    worker = tts_worker.Worker()
    worker.engine = "omnivoice"
    worker.sample_rate = 24000
    worker._voice_langs = {"v1": "vi"}
    worker._omni_prompts = {"v1": "prompt-v1"}

    silent = np.zeros(1200, dtype=np.float32)
    audible = np.full(1200, 0.25, dtype=np.float32)

    # 1. Single synthesize: silent first take recovers on retry
    single_calls = 0

    def flaky_single(**_kwargs: object) -> list[object]:
        nonlocal single_calls
        single_calls += 1
        return [silent if single_calls == 1 else audible]

    worker.model = SimpleNamespace(generate=flaky_single, supported_language_ids=lambda: ["vi"])
    out1 = tmp_path / "single.wav"
    worker.dispatch(dict(command="synthesize", text="Xin chào.", voice_id="v1", language="vi", output_path=str(out1)))
    assert single_calls == 2
    assert out1.is_file()

    # 2. Batch synthesize: clip 1 silent in batch recovers via targeted single-clip retry
    batch_calls = 0

    def flaky_batch(**kwargs: object) -> list[object]:
        nonlocal batch_calls
        batch_calls += 1
        if batch_calls == 1:
            return [audible, silent]
        assert kwargs.get("text") == "Clip 1"
        return [audible]

    worker.model = SimpleNamespace(generate=flaky_batch, supported_language_ids=lambda: ["vi"])
    b0, b1 = tmp_path / "b0.wav", tmp_path / "b1.wav"
    worker.dispatch(
        dict(
            command="synthesize_batch",
            clips=[
                dict(text="Clip 0", voice_id="v1", language="vi", output_path=str(b0)),
                dict(text="Clip 1", voice_id="v1", language="vi", output_path=str(b1)),
            ],
        )
    )
    assert batch_calls == 2
    assert b0.is_file() and b1.is_file()

    # 3. Persistent silence exhausts bounded retries, reports diagnostics, and publishes zero files
    always_calls = 0

    def always_silent(**kwargs: object) -> list[object]:
        nonlocal always_calls
        always_calls += 1
        text = kwargs.get("text")
        if isinstance(text, list):
            return [audible, silent]
        return [silent]

    worker.model = SimpleNamespace(generate=always_silent, supported_language_ids=lambda: ["vi"])
    c0, c1 = tmp_path / "c0.wav", tmp_path / "c1.wav"
    with pytest.raises(ValueError, match="silent") as exc_info:
        worker.dispatch(
            dict(
                command="synthesize_batch",
                clips=[
                    dict(text="Good clip", voice_id="v1", language="vi", output_path=str(c0)),
                    dict(text="Dead clip", voice_id="v1", language="vi", output_path=str(c1)),
                ],
            )
        )
    diag = getattr(exc_info.value, "_tts_diagnostics", {})
    assert diag.get("problem") == "silent"
    assert diag.get("batch_index") == 1
    assert diag.get("attempts") == 3
    assert always_calls == 3
    assert not c0.exists() and not c1.exists()


def test_worker_kokoro_sherpa_rejects_cpu_only_bundle_when_cuda_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_pkg = tmp_path / "site" / "sherpa_onnx"
    fake_lib = fake_pkg / "lib"
    fake_lib.mkdir(parents=True)
    (fake_pkg / "__init__.py").write_text("", encoding="utf-8")
    (fake_lib / "onnxruntime.dll").write_bytes(b"cpu-only-ort")

    fake_sherpa = SimpleNamespace(
        __file__=str(fake_pkg / "__init__.py"),
        OfflineTtsKokoroModelConfig=lambda **kw: kw,
        OfflineTtsModelConfig=lambda **kw: kw,
        OfflineTtsConfig=lambda **kw: kw,
        OfflineTts=lambda _cfg: SimpleNamespace(sample_rate=24000),
    )
    monkeypatch.setitem(sys.modules, "sherpa_onnx", fake_sherpa)
    monkeypatch.setattr(tts_worker.importlib.util, "find_spec", lambda name: None if name == "onnxruntime" else object())

    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir()
    (model_dir / "model.onnx").write_bytes(_onnx_model({"speaker_names": "af_maple", "n_speakers": "1"}))
    (model_dir / "voices.bin").write_bytes(b"voices")
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    (model_dir / "lexicon-us-en.txt").write_text("hi h i\n", encoding="utf-8")

    worker = tts_worker.Worker()
    with pytest.raises(RuntimeError, match="CUDAExecutionProvider unavailable"):
        worker.load(dict(engine="kokoro", model_path=str(model_dir), device="cuda"))

    # When a native CUDA provider library is present in sherpa_onnx/lib, CUDA load is permitted
    (fake_lib / "onnxruntime_providers_cuda.dll").write_bytes(b"cuda-provider")
    worker2 = tts_worker.Worker()
    res = worker2.load(dict(engine="kokoro", model_path=str(model_dir), device="cuda"))
    assert res["device"] == "cuda"
    assert len(res["voices"]) == 1


def test_worker_guard_namespace_triton_blocks_bare_cache_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    decoy = tmp_path / "cache-root"
    (decoy / "triton").mkdir(parents=True)
    monkeypatch.syspath_prepend(str(decoy))
    monkeypatch.delitem(sys.modules, "triton", raising=False)
    orig_meta = list(sys.meta_path)
    try:
        tts_worker._guard_namespace_triton()  # pyright: ignore[reportPrivateUsage]
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module("triton")
    finally:
        sys.meta_path[:] = orig_meta
        sys.modules.pop("triton", None)
