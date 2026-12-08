"""Headless regression tests for Quick readiness, dialogue samples, voice swaps, and bookmarks."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import wave

import pytest

from story_audiobook.pipeline import quick_audio, readiness
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity


class _FakeMachine:
    def __init__(self, initial: dict[str, object] | None = None) -> None:
        self._data: dict[str, object] = dict(initial or {})

    def setValue(self, key: str, value: object) -> None:
        self._data[key] = value

    def value(self, key: str, defaultValue: object = None, /) -> object:
        return self._data.get(key, defaultValue)

    def contains(self, key: str, /) -> bool:
        return key in self._data


def _write_real_wav(path: Path, *, seconds: float = 1.0, rate: int = 24_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x01\x00" * frames)
    return path


def _create_project(root: Path, title: str, chapters: list[tuple[str, str]]) -> Project:
    source = root.parent / f"{root.name}.txt"
    source.write_text("\n\n".join(text for _, text in chapters), encoding="utf-8")
    project = Project(root, create=True)
    project.set_setting("project_title", title)
    project.set_setting("conversion_mode", "quick")
    project.set_setting("quick_import_state", "ready")
    project.import_book(source, [DraftChapter(ch_title, text) for ch_title, text in chapters])
    return project


def test_ffmpeg_probe_checks_libmp3lame_encoder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"ff")
    monkeypatch.setattr(readiness.shutil, "which", lambda _name: str(fake_ffmpeg))

    monkeypatch.setattr(
        readiness.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=" A..... libmp3lame MP3\n", stderr=""),
    )
    ok, resolved, msg = readiness.probe_ffmpeg_mp3()
    assert ok and Path(resolved) == fake_ffmpeg and "libmp3lame" in msg

    monkeypatch.setattr(
        readiness.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=" A..... aac AAC\n", stderr=""),
    )
    ok2, _, msg2 = readiness.probe_ffmpeg_mp3()
    assert not ok2 and "libmp3lame" in msg2


def test_readiness_three_scenarios_ready_single_missing_and_clean_profile(tmp_path: Path) -> None:
    bundle_root = tmp_path / "prepared-bundle"
    py = bundle_root / "venv" / "Scripts" / "python.exe"
    py.parent.mkdir(parents=True)
    py.write_bytes(b"exe")
    repo = bundle_root / "models" / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
    (repo / "refs").mkdir(parents=True)
    rev = "b" * 40
    (repo / "refs" / "main").write_text(rev, encoding="utf-8")
    (repo / "snapshots" / rev).mkdir(parents=True)

    empty_profile = {"python": "", "model": "", "device": "cpu", "hf_cache": ""}
    machine = _FakeMachine()

    with _create_project(tmp_path / "setup-book", "Setup Book", [("Ch1", "Text.")]) as project:
        # Scenario C: Clean profile (missing AI, TTS, FFmpeg).
        report_c = readiness.evaluate_readiness(
            project, machine, lambda _eng: dict(empty_profile), which_fn=lambda _name: None,
        )
        assert report_c.ai.state == "missing"
        assert report_c.tts.state == "missing"
        assert report_c.ffmpeg.state == "missing"
        assert not report_c.all_configured

        # Voice bundle folder detection resolves VieNeu python, snapshot, and HF cache.
        detected_bundle = readiness.detect_voice_bundle(bundle_root)
        assert detected_bundle is not None and detected_bundle.complete
        assert detected_bundle.engine == "vieneu"
        assert Path(detected_bundle.python) == py
        assert Path(detected_bundle.model) == repo / "snapshots" / rev
        assert Path(detected_bundle.hf_cache) == bundle_root / "models"

        # Scenario B: Missing only FFmpeg; AI configured, TTS auto-detected.
        project.set_setting("base_url", "http://127.0.0.1:8080/v1")
        project.set_setting("model", "fixture")

        def installed_tts(eng: str) -> dict[str, str]:
            if eng == "vieneu":
                return {
                    "python": detected_bundle.python,
                    "model": detected_bundle.model,
                    "device": "cpu",
                    "hf_cache": detected_bundle.hf_cache,
                }
            return dict(empty_profile)

        report_b = readiness.evaluate_readiness(
            project, machine, installed_tts, which_fn=lambda _name: None,
        )
        assert report_b.ai.state == "configured"
        assert report_b.tts.state == "configured"
        assert report_b.auto_detected_tts is True
        assert report_b.ffmpeg.state == "missing"

        # Scenario A: All ready and verified.
        fake_ffmpeg = tmp_path / "ffmpeg.exe"
        fake_ffmpeg.write_bytes(b"ff")
        machine.setValue(
            "readiness/chat_verified",
            readiness.chat_signature("http://127.0.0.1:8080/v1", "fixture", "prompt", False, "medium"),
        )
        machine.setValue(
            "readiness/tts_verified",
            readiness.tts_signature(
                "vieneu", detected_bundle.python, detected_bundle.model, "cpu", detected_bundle.hf_cache,
            ),
        )
        machine.setValue("readiness/ffmpeg_verified", readiness.ffmpeg_signature(str(fake_ffmpeg)))
        report_a = readiness.evaluate_readiness(
            project,
            machine,
            installed_tts,
            which_fn=lambda name: str(fake_ffmpeg) if name == "ffmpeg" else None,
        )
        assert report_a.all_configured and report_a.all_verified


def test_dialogue_sample_uses_real_roles_without_overwriting_mp3_and_single_role_returns_none(
    tmp_path: Path,
) -> None:
    model = tmp_path / "kokoro-model"
    model.mkdir()
    (model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    tts = TtsConfig("kokoro", Path(sys.executable), model)
    identity = model_identity(tts)

    text = 'Narrator opens the door. "Welcome!" Alice said.'
    with _create_project(tmp_path / "sample-book", "Dialogue Book", [("Chương 1", text)]) as project:
        ch1 = project.chapters()[0]
        split = text.index('"Welcome!')
        with project.db:
            project.apply_analysis(
                ch1.id,
                0,
                len(text),
                [
                    AnalysisSpan(0, split, "narrator", ""),
                    AnalysisSpan(split, len(text), "character", "Alice"),
                ],
                [],
                {},
            )
            s1, s2 = project.spans(ch1.id)
            project.save_generated(ch1.id, "vi", {s1.id: "Người kể mở cửa.", s2.id: "«Chào mừng!» Alice nói."})
        alice_id = project.characters()[0][0]
        project.set_voice("vi", "narrator", identity, "v_narrator", True)
        project.set_voice("vi", f"character:{alice_id}", identity, "v_alice", True)

        main_mp3 = project.audio_path(ch1.id, "vi")
        _write_real_wav(main_mp3, seconds=2.0)
        original_bytes = main_mp3.read_bytes()
        st = main_mp3.stat()
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO audio VALUES (?,?,?,1)", (ch1.id, "vi", "fp-main"))
        quick_audio.save_listening_bookmark(
            project,
            quick_audio.ListeningBookmark(ch1.id, ch1.volume_id, "vi", 2500, main_mp3.name, st.st_size, st.st_mtime_ns),
        )

        sample = quick_audio.find_dialogue_sample(project, "vi", "kokoro")
        assert sample is not None
        assert sample.has_narration_and_dialogue

        synth_calls: list[tuple[str, str]] = []

        class FakeSession:
            def __init__(self, _config: TtsConfig) -> None:
                pass

            def __enter__(self) -> FakeSession:
                return self

            def __exit__(self, *_args: object) -> None:
                return None

            def voices(self, language: str | None = None) -> list[Voice]:
                return [
                    Voice("v_narrator", "Giọng Kể", language or "vi"),
                    Voice("v_alice", "Giọng Alice", language or "vi"),
                ]

            def synthesize(self, text_arg: str, voice_id: str, _lang: str, output: Path) -> None:
                synth_calls.append((voice_id, text_arg))
                _write_real_wav(output, seconds=0.25)

        preview_wav = quick_audio.synthesize_dialogue_sample(
            sample, tts, "vi", tmp_path / "preview-out", session_cls=FakeSession,  # type: ignore[arg-type]
        )
        assert preview_wav.is_file()
        assert synth_calls == [
            ("v_narrator", "Người kể mở cửa."),
            ("v_alice", "«Chào mừng!» Alice nói."),
        ]
        assert main_mp3.read_bytes() == original_bytes
        bm = quick_audio.load_listening_bookmark(project, "vi")
        assert bm is not None and bm.position_ms == 2500

    # Solo narrator book has no multi-role dialogue sample.
    with _create_project(tmp_path / "solo-book", "Solo Book", [("Chương 1", "Only narrator speaks.")]) as solo:
        ch1 = solo.chapters()[0]
        with solo.db:
            solo.apply_analysis(ch1.id, 0, len(ch1.text), [AnalysisSpan(0, len(ch1.text), "narrator", "")], [], {})
            sid = solo.spans(ch1.id)[0].id
            solo.save_generated(ch1.id, "vi", {sid: "Chỉ người kể nói."})
        solo.set_voice("vi", "narrator", identity, "v_narrator", True)
        assert quick_audio.find_dialogue_sample(solo, "vi", "kokoro") is None


def test_change_single_role_voice_keeps_other_roles_and_marks_only_affected_chapters(tmp_path: Path) -> None:
    model = tmp_path / "kokoro-model"
    model.mkdir()
    (model / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    identity = model_identity(TtsConfig("kokoro", Path(sys.executable), model))

    with _create_project(
        tmp_path / "swap-voice",
        "Swap Voice Book",
        [
            ("Chương 1", 'Narrator opens. "Hi!" Alice said.'),
            ("Chương 2", "Narrator alone in chapter two."),
        ],
    ) as project:
        ch1, ch2 = project.chapters()
        split = ch1.text.index('"Hi!')
        with project.db:
            project.apply_analysis(
                ch1.id,
                0,
                len(ch1.text),
                [AnalysisSpan(0, split, "narrator", ""), AnalysisSpan(split, len(ch1.text), "character", "Alice")],
                [],
                {},
            )
            project.apply_analysis(
                ch2.id, 0, len(ch2.text), [AnalysisSpan(0, len(ch2.text), "narrator", "")], [], {},
            )
        alice_id = project.characters()[0][0]
        alice_role = f"character:{alice_id}"
        project.set_voice("vi", "narrator", identity, "v1", True)
        project.set_voice("vi", alice_role, identity, "v2", True)
        with project.db:
            for ch in (ch1, ch2):
                for s in project.spans(ch.id):
                    project.save_generated(ch.id, "vi", {s.id: f"Dịch {s.text}"})
                _write_real_wav(project.audio_path(ch.id, "vi"), seconds=0.5)
                project.db.execute("INSERT OR REPLACE INTO audio VALUES (?,?,?,1)", (ch.id, "vi", f"fp-{ch.id}"))

        assert project.chapters_for_voice_role(alice_role) == {ch1.id}
        project.set_voice("vi", alice_role, identity, "v3", True)

        saved = project.voice_assignments("vi", "kokoro")
        assert saved["narrator"][1] == "v1"
        assert saved[alice_role][1] == "v3"
        assert not project.audio_current(ch1.id, "vi")
        assert project.audio_current(ch2.id, "vi")


def test_listening_bookmark_restores_across_reopen_and_invalidates_when_file_replaced_or_stale(
    tmp_path: Path,
) -> None:
    root = tmp_path / "bookmark-book"
    with _create_project(root, "Bookmark Book", [("Chương 1", "A chapter.")]) as project:
        ch1 = project.chapters()[0]
        mp3 = project.audio_path(ch1.id, "vi")
        _write_real_wav(mp3, seconds=2.0)
        st = mp3.stat()
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO audio VALUES (?,?,?,1)", (ch1.id, "vi", "fp1"))
        quick_audio.save_listening_bookmark(
            project,
            quick_audio.ListeningBookmark(ch1.id, ch1.volume_id, "vi", 3500, mp3.name, st.st_size, st.st_mtime_ns),
        )

    with Project(root) as reopened:
        resolved = quick_audio.resolve_valid_bookmark(reopened, "vi", reopened.chapters())
        assert resolved is not None
        bm, chapter, path = resolved
        assert bm.position_ms == 3500
        assert chapter.id == ch1.id
        assert path == mp3

        # Replacing the MP3 with different bytes/size invalidates the bookmark.
        _write_real_wav(mp3, seconds=1.0)
        assert quick_audio.resolve_valid_bookmark(reopened, "vi", reopened.chapters()) is None

        # Saving a bookmark matching the new file works again, then becomes invalid if audio is marked stale or deleted.
        st2 = mp3.stat()
        quick_audio.save_listening_bookmark(
            reopened,
            quick_audio.ListeningBookmark(ch1.id, ch1.volume_id, "vi", 1200, mp3.name, st2.st_size, st2.st_mtime_ns),
        )
        assert quick_audio.resolve_valid_bookmark(reopened, "vi", reopened.chapters()) is not None

        with reopened.db:
            reopened.db.execute("UPDATE audio SET current=0 WHERE chapter=? AND version='vi'", (ch1.id,))
        assert quick_audio.resolve_valid_bookmark(reopened, "vi", reopened.chapters()) is None

        with reopened.db:
            reopened.db.execute("UPDATE audio SET current=1 WHERE chapter=? AND version='vi'", (ch1.id,))
        mp3.unlink()
        assert quick_audio.resolve_valid_bookmark(reopened, "vi", reopened.chapters()) is None
