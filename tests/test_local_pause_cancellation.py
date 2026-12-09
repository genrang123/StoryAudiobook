"""Focused tests for prompt local TTS / FFmpeg pause cancellation in Studio phases 3-5."""
from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
import wave
from typing import Any

import pytest

from story_audiobook.errors import PausedError as SharedPausedError
from story_audiobook.pipeline import backend, workflow
from story_audiobook.pipeline.workflow import (
    PausedError,
    assign_book_voices,
    merge_export,
    synthesize_chapters,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech import audio, local_tts
from story_audiobook.speech.audio import (
    TARGET_CHANNELS,
    TARGET_SAMPLE_RATE,
    TARGET_SAMPLE_WIDTH,
    clip_key,
)


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=10,
        )
        return str(pid) in res.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _wait_for_file(path: Path, *, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            content = path.read_text(encoding="utf-8").strip()
            if content:
                return content
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for marker file {path}")


def _write_wav(path: Path, frames: int = 240, *, rate: int = TARGET_SAMPLE_RATE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(os.fspath(path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{frames}h", *([1200] * frames)))


def _make_model_config(tmp_path: Path, *, engine: str = "kokoro") -> local_tts.TtsConfig:
    model_dir = tmp_path / f"{engine}-model"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    if engine == "omnivoice":
        voice_dir = tmp_path / "omni-voices"
        voice_dir.mkdir(parents=True, exist_ok=True)
        return local_tts.TtsConfig(
            engine="omnivoice",
            python=Path(sys.executable),
            model=model_dir,
            voice_dir=voice_dir,
        )
    return local_tts.TtsConfig(engine="kokoro", python=Path(sys.executable), model=model_dir)


def _write_delayed_worker(root: Path) -> Path:
    script = root / "delayed_tts_worker.py"
    script.write_text(
        """
import json, os, struct, subprocess, sys, time, wave
from pathlib import Path

VOICES = [{"id": "vi_an", "label": "An", "language": "vi-VN"}]

def reply(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()

def write_wav(path_str):
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<240h", *([1000] * 240)))

def hold_with_child(marker_env):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    marker = os.environ.get(marker_env, "")
    if marker:
        Path(marker).write_text(f"{os.getpid()},{child.pid}", encoding="utf-8")
    time.sleep(30)

for line in sys.stdin:
    req = json.loads(line)
    cmd = req.get("command")
    if cmd == "load":
        if os.environ.get("TEST_HOLD_LOAD") == "1":
            hold_with_child("TEST_LOAD_MARKER")
        reply({"ok": True, "result": {"sample_rate": 24000, "device": req["device"], "voices": VOICES}})
    elif cmd == "voices":
        reply({"ok": True, "result": VOICES})
    elif cmd == "synthesize":
        text = req["text"]
        if os.environ.get("TEST_HOLD_SYNTH_MATCH", "") and os.environ["TEST_HOLD_SYNTH_MATCH"] in text:
            hold_with_child("TEST_SYNTH_MARKER")
        write_wav(req["output_path"])
        reply({"ok": True, "result": {"output_path": req["output_path"], "sample_rate": 24000}})
    elif cmd == "synthesize_batch":
        if os.environ.get("TEST_HOLD_BATCH") == "1":
            hold_with_child("TEST_BATCH_MARKER")
        for item in req["clips"]:
            write_wav(item["output_path"])
        reply({"ok": True, "result": {"outputs": [item["output_path"] for item in req["clips"]]}})
    elif cmd == "close":
        reply({"ok": True, "result": None})
        break
""",
        encoding="utf-8",
    )
    return script


def _write_ffmpeg_shim(root: Path, *, py_script: str) -> str:
    py_file = root / "fake_ffmpeg.py"
    py_file.write_text(py_script, encoding="utf-8")
    if os.name == "nt":
        wrapper = root / "fake_ffmpeg.cmd"
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{py_file}" %*\r\n', encoding="utf-8")
        return str(wrapper)
    wrapper = root / "fake_ffmpeg.sh"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{py_file}" "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return str(wrapper)


def _patch_worker(monkeypatch: pytest.MonkeyPatch, script: Path) -> None:
    def _resolve(_path: Path | str | None = None) -> Path:
        return script

    monkeypatch.setattr(local_tts, "worker_path", _resolve)


def _run_ffmpeg_helper(args: list[str], *, timeout: float, pause: Any = None) -> None:
    fn: Any = getattr(audio, "_run_ffmpeg")
    fn(args, timeout=timeout, pause=pause)


def test_paused_error_identity_preserved() -> None:
    assert PausedError is SharedPausedError
    assert issubclass(PausedError, RuntimeError)


def test_tts_session_pause_cancels_held_load_and_reaps_descendants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _write_delayed_worker(tmp_path)
    _patch_worker(monkeypatch, worker)
    marker = tmp_path / "load.pids"
    monkeypatch.setenv("TEST_HOLD_LOAD", "1")
    monkeypatch.setenv("TEST_LOAD_MARKER", str(marker))

    cfg = _make_model_config(tmp_path)
    pause_ev = threading.Event()

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()

    t0 = time.monotonic()
    with pytest.raises(PausedError):
        local_tts.TtsSession(cfg, timeout=30.0, pause=pause_ev.is_set)
    elapsed = time.monotonic() - t0
    trigger.join(timeout=2)

    assert elapsed < 4.0
    worker_pid, child_pid = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
    assert not _pid_alive(worker_pid)
    assert not _pid_alive(child_pid)


@pytest.mark.parametrize("mode", ["single", "batch"])
def test_tts_session_pause_cancels_held_synthesis_without_affecting_other_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    worker = _write_delayed_worker(tmp_path)
    _patch_worker(monkeypatch, worker)
    monkeypatch.delenv("TEST_HOLD_LOAD", raising=False)

    other_cfg = _make_model_config(tmp_path / "other", engine="kokoro")
    target_cfg = _make_model_config(
        tmp_path / "target",
        engine="omnivoice" if mode == "batch" else "kokoro",
    )

    with local_tts.TtsSession(other_cfg, timeout=20.0) as other_session:
        other_proc: Any = getattr(other_session, "_process")
        assert other_proc is not None
        other_pid = int(other_proc.pid)

        marker = tmp_path / f"{mode}.pids"
        if mode == "batch":
            monkeypatch.setenv("TEST_HOLD_BATCH", "1")
            monkeypatch.setenv("TEST_BATCH_MARKER", str(marker))
        else:
            monkeypatch.setenv("TEST_HOLD_SYNTH_MATCH", "HOLD_ME")
            monkeypatch.setenv("TEST_SYNTH_MARKER", str(marker))

        pause_ev = threading.Event()

        def trigger_pause() -> None:
            _wait_for_file(marker)
            pause_ev.set()

        trigger = threading.Thread(target=trigger_pause, daemon=True)
        trigger.start()

        out_wav = tmp_path / "out.wav"
        t0 = time.monotonic()
        with pytest.raises(PausedError):
            with local_tts.TtsSession(target_cfg, timeout=30.0, pause=pause_ev.is_set) as session:
                if mode == "batch":
                    session.synthesize_batch([("HOLD_ME", "vi_an", "vi", out_wav)])
                else:
                    session.synthesize("HOLD_ME", "vi_an", "vi", out_wav)
        elapsed = time.monotonic() - t0
        trigger.join(timeout=2)

        assert elapsed < 4.0
        assert not out_wav.exists()
        worker_pid, child_pid = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(child_pid)

        # Unrelated preview/other session must stay alive and usable!
        assert _pid_alive(other_pid)
        monkeypatch.delenv("TEST_HOLD_SYNTH_MATCH", raising=False)
        monkeypatch.delenv("TEST_HOLD_BATCH", raising=False)
        preview_out = tmp_path / "preview.wav"
        other_session.synthesize("Xin chào.", "vi_an", "vi", preview_out)
        assert preview_out.is_file() and preview_out.stat().st_size > 0


def test_run_ffmpeg_pause_timeout_and_diagnostics(tmp_path: Path) -> None:
    marker = tmp_path / "ff.pids"
    hold_script = (
        "import os, subprocess, sys, time; from pathlib import Path; "
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"Path({str(marker)!r}).write_text(f'{{os.getpid()}},{{c.pid}}', encoding='utf-8'); "
        "time.sleep(30)"
    )
    pause_ev = threading.Event()

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()
    t0 = time.monotonic()
    with pytest.raises(PausedError):
        _run_ffmpeg_helper([sys.executable, "-c", hold_script], timeout=30.0, pause=pause_ev.is_set)
    elapsed = time.monotonic() - t0
    trigger.join(timeout=2)

    assert elapsed < 4.0
    pid1, pid2 = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
    assert not _pid_alive(pid1)
    assert not _pid_alive(pid2)

    # Diagnostics preserved on non-zero exit with pause callable provided.
    with pytest.raises(RuntimeError, match="FFmpeg lỗi \\(mã 3\\): custom diagnostic stderr"):
        _run_ffmpeg_helper(
            [sys.executable, "-c", "import sys; sys.stderr.write('custom diagnostic stderr\\n'); sys.exit(3)"],
            timeout=10.0,
            pause=lambda: False,
        )

    # Timeout preserved with pause callable provided.
    with pytest.raises(TimeoutError, match="vượt quá thời gian chờ"):
        _run_ffmpeg_helper(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout=0.25,
            pause=lambda: False,
        )

    # FileNotFoundError preserved with pause callable provided.
    with pytest.raises(FileNotFoundError, match="Không tìm thấy công cụ FFmpeg"):
        _run_ffmpeg_helper(
            [str(tmp_path / "missing-ffmpeg-binary")],
            timeout=5.0,
            pause=lambda: False,
        )


@pytest.mark.parametrize("stage", ["encode", "verify", "before_replace"])
def test_encode_chapter_pause_preserves_old_mp3_and_skips_before_replace(
    tmp_path: Path,
    stage: str,
) -> None:
    clip = tmp_path / "clip.wav"
    _write_wav(clip, frames=240)
    output = tmp_path / "chapter_01.mp3"
    output.write_bytes(b"OLD_CHAPTER_MP3")

    marker = tmp_path / "stage.marker"
    pause_ev = threading.Event()
    before_replace_called = False

    def before_replace() -> None:
        nonlocal before_replace_called
        before_replace_called = True

    shim = _write_ffmpeg_shim(
        tmp_path,
        py_script=f"""
import os, struct, sys, time, wave
from pathlib import Path

args = sys.argv[1:]
out = Path(args[-1])
marker = Path({str(marker)!r})
stage = {stage!r}

if out.name == "chapter.mp3":
    if stage == "encode":
        marker.write_text(str(os.getpid()), encoding="utf-8")
        out.write_bytes(b"PARTIAL_NEW_MP3")
        time.sleep(30)
    out.write_bytes(b"NEW_MP3")
elif out.name == "verify.wav":
    if stage == "verify":
        marker.write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(30)
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<10h", *([100] * 10)))
    if stage == "before_replace":
        marker.write_text("READY", encoding="utf-8")
        time.sleep(0.15)
""",
    )

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()

    t0 = time.monotonic()
    with pytest.raises(PausedError):
        audio.encode_chapter(
            [clip],
            output,
            ffmpeg=shim,
            before_replace=before_replace,
            timeout=30.0,
            pause=pause_ev.is_set,
        )
    elapsed = time.monotonic() - t0
    trigger.join(timeout=2)

    assert elapsed < 4.0
    assert not before_replace_called
    assert output.read_bytes() == b"OLD_CHAPTER_MP3"
    assert not list(tmp_path.glob(".encode_chapter_*"))


@pytest.mark.parametrize("stage", ["concat", "verify", "before_replace"])
def test_merge_chapters_pause_preserves_old_merged_mp3(
    tmp_path: Path,
    stage: str,
) -> None:
    ch1 = tmp_path / "0001.mp3"
    ch2 = tmp_path / "0002.mp3"
    ch1.write_bytes(b"CH1")
    ch2.write_bytes(b"CH2")
    output = tmp_path / "tap-0001.mp3"
    output.write_bytes(b"OLD_MERGED_MP3")

    marker = tmp_path / "merge.marker"
    pause_ev = threading.Event()

    shim = _write_ffmpeg_shim(
        tmp_path,
        py_script=f"""
import os, sys, time
from pathlib import Path

args = sys.argv[1:]
marker = Path({str(marker)!r})
stage = {stage!r}

if "-c:a" in args:
    out = Path(args[-1])
    if stage == "concat":
        marker.write_text(str(os.getpid()), encoding="utf-8")
        out.write_bytes(b"PARTIAL_MERGED")
        time.sleep(30)
    out.write_bytes(b"NEW_MERGED_MP3")
else:
    if stage == "verify":
        marker.write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(30)
    if stage == "before_replace":
        marker.write_text("READY", encoding="utf-8")
        time.sleep(0.15)
""",
    )

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()

    t0 = time.monotonic()
    with pytest.raises(PausedError):
        audio.merge_chapters(
            [ch1, ch2],
            output,
            ffmpeg=shim,
            timeout=30.0,
            pause=pause_ev.is_set,
        )
    elapsed = time.monotonic() - t0
    trigger.join(timeout=2)

    assert elapsed < 4.0
    assert output.read_bytes() == b"OLD_MERGED_MP3"
    assert not list(tmp_path.glob(".merge_chapters_*"))


def _make_translated_project(tmp_path: Path, text: str = "Câu một. Câu hai.") -> Project:
    source = tmp_path / "source.txt"
    source.write_text(text, encoding="utf-8")
    project = Project(tmp_path / "book", create=True)
    project.import_book(source, [DraftChapter("Chương 1", text)])
    with project.db:
        project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), "narrator", "")], [], {})
        project.db.execute("UPDATE spans SET speaker_id='SYS_NARRATOR' WHERE chapter=1")
    for sp in project.spans(1):
        project.set_translation(sp.id, "vi", sp.text)
    with project.db:
        project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
        project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','vi','done')")
    return project


def test_phase3_assign_voices_pause_cancels_local_catalog_load(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _write_delayed_worker(tmp_path)
    _patch_worker(monkeypatch, worker)
    marker = tmp_path / "p3_load.pids"
    monkeypatch.setenv("TEST_HOLD_LOAD", "1")
    monkeypatch.setenv("TEST_LOAD_MARKER", str(marker))

    cfg = _make_model_config(tmp_path)
    cache_path = tmp_path / "voice-cache.json"
    pause_ev = threading.Event()

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()

    with _make_translated_project(tmp_path) as project:
        t0 = time.monotonic()
        with pytest.raises(PausedError):
            assign_book_voices(
                project,
                cfg,
                lambda _: None,
                pause_ev.is_set,
                voice_strategy="local",
                voice_cache_path=cache_path,
            )
        elapsed = time.monotonic() - t0
        trigger.join(timeout=2)

        assert elapsed < 4.0
        assert project.voice_assignments("vi", "kokoro") == {}
        assert not cache_path.exists()
        worker_pid, child_pid = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(child_pid)


def test_phase4_rerun_pause_preserves_old_mp3_index_usable_clips_and_skips_corrupt_clip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = _write_delayed_worker(tmp_path)
    _patch_worker(monkeypatch, worker)
    monkeypatch.delenv("TEST_HOLD_LOAD", raising=False)
    monkeypatch.delenv("TEST_HOLD_SYNTH_MATCH", raising=False)

    cfg = _make_model_config(tmp_path)
    identity = local_tts.model_identity(cfg)
    shim = _write_ffmpeg_shim(
        tmp_path,
        py_script="""
import struct, sys, wave
from pathlib import Path

args = sys.argv[1:]
out = Path(args[-1])
if out.name == "chapter.mp3":
    in_wav = Path(args[args.index("-i") + 1])
    out.write_bytes(b"MP3:" + str(in_wav.stat().st_size).encode("ascii"))
elif out.name == "verify.wav":
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<10h", *([100] * 10)))
""",
    )
    orig_encode = audio.encode_chapter

    def _encode_with_shim(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("ffmpeg", shim)
        return orig_encode(*args, **kwargs)

    monkeypatch.setattr(backend, "encode_chapter", _encode_with_shim)

    with _make_translated_project(tmp_path, text="Câu một. Câu hai.") as project:
        project.set_voice("vi", "narrator", identity, "vi_an", False)

        # Complete initial Phase 4 run.
        completed = synthesize_chapters(project, cfg, lambda _: None, lambda: False)
        assert completed == [1]
        mp3_path = project.audio_path(1, "vi")
        old_mp3 = mp3_path.read_bytes()
        old_index = project.get_chapter_audio_index(1, "vi")
        old_cues = project.get_chapter_audio_cues(1, "vi")
        assert old_index is not None and old_cues

        # Now start a Phase 4 rerun where clip 1 succeeds and clip 2 holds for 30s.
        marker = tmp_path / "p4_synth.pids"
        monkeypatch.setenv("TEST_HOLD_SYNTH_MATCH", "Câu hai")
        monkeypatch.setenv("TEST_SYNTH_MARKER", str(marker))
        pause_ev = threading.Event()

        def trigger_pause() -> None:
            _wait_for_file(marker)
            pause_ev.set()

        trigger = threading.Thread(target=trigger_pause, daemon=True)
        trigger.start()

        t0 = time.monotonic()
        with pytest.raises(PausedError):
            synthesize_chapters(project, cfg, lambda _: None, pause_ev.is_set, rerun=True)
        elapsed = time.monotonic() - t0
        trigger.join(timeout=2)

        assert elapsed < 4.0
        worker_pid, child_pid = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
        assert not _pid_alive(worker_pid)
        assert not _pid_alive(child_pid)

        # Old MP3, audio row, waveform index, cues, and chapter_runs survive untouched; no failure log!
        assert mp3_path.read_bytes() == old_mp3
        assert project.audio_current(1, "vi")
        assert project.get_chapter_audio_index(1, "vi") == old_index
        assert project.get_chapter_audio_cues(1, "vi") == old_cues
        assert not (project.root / "chat-errors.jsonl").exists()

        # Clip 1's cached usable WAV survived; no temp batch dir or incomplete clip 2 left behind!
        clips_dir = project.output_root / "clips"
        key1 = clip_key("Câu một. ", identity, "vi_an", "vi")
        key2 = clip_key("Câu hai.", identity, "vi_an", "vi")
        assert (clips_dir / f"{key1}.wav").is_file()
        assert not (clips_dir / f"{key2}.wav").exists()
        assert not list(clips_dir.glob(".tts_batch_*"))

        # Plant a truncated/corrupt WAV at clip 2 and resume on a non-current chapter:
        # usable clip 1 must be reused, corrupt clip 2 must be re-synthesized cleanly.
        (clips_dir / f"{key2}.wav").write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00")
        with project.db:
            project.db.execute("UPDATE audio SET fingerprint='stale' WHERE chapter=1 AND version='vi'")
        monkeypatch.delenv("TEST_HOLD_SYNTH_MATCH", raising=False)

        synth_texts: list[str] = []
        orig_synth = local_tts.TtsSession.synthesize

        def tracking_synth(self: local_tts.TtsSession, text: str, *args: Any, **kwargs: Any) -> None:
            synth_texts.append(text)
            orig_synth(self, text, *args, **kwargs)

        monkeypatch.setattr(local_tts.TtsSession, "synthesize", tracking_synth)
        resumed = synthesize_chapters(project, cfg, lambda _: None, lambda: False)
        assert resumed == [1]
        assert synth_texts == ["Câu hai."]
        assert project.audio_current(1, "vi")
        assert list(clips_dir.iterdir()) == []


def test_phase5_merge_export_pause_preserves_old_merged_mp3_and_db_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _make_translated_project(tmp_path) as project:
        ch_mp3 = project.audio_path(1, "vi")
        ch_mp3.parent.mkdir(parents=True, exist_ok=True)
        ch_mp3.write_bytes(b"CH1_MP3_BYTES")
        merged_path = ch_mp3.with_name("tap-0001.mp3")
        merged_path.write_bytes(b"OLD_MERGED_MP3")
        st = merged_path.stat()
        old_receipt = json.dumps({"chapters": [[1, "fp1"]], "file": [st.st_size, st.st_mtime_ns]})
        with project.db:
            project.db.execute("INSERT OR REPLACE INTO audio VALUES (1,'vi','fp1',1)")
            project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'audio','vi','done')")
        project.set_setting("audio_export:vi:1", old_receipt)

        marker = tmp_path / "p5_merge.marker"
        pause_ev = threading.Event()
        shim = _write_ffmpeg_shim(
            tmp_path,
            py_script=f"""
import os, sys, time
from pathlib import Path

Path({str(marker)!r}).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(30)
""",
        )
        orig_merge = audio.merge_chapters

        def _merge_with_shim(paths: Any, out: Path, **kwargs: Any) -> None:
            kwargs.setdefault("ffmpeg", shim)
            orig_merge(paths, out, **kwargs)

        monkeypatch.setattr(workflow, "merge_chapters", _merge_with_shim)

        def trigger_pause() -> None:
            _wait_for_file(marker)
            pause_ev.set()

        trigger = threading.Thread(target=trigger_pause, daemon=True)
        trigger.start()

        t0 = time.monotonic()
        with pytest.raises(PausedError):
            merge_export(project, lambda _: None, pause_ev.is_set, volume_id=1, rerun=True)
        elapsed = time.monotonic() - t0
        trigger.join(timeout=2)

        assert elapsed < 4.0
        assert merged_path.read_bytes() == b"OLD_MERGED_MP3"
        assert project.setting("audio_export:vi:1") == old_receipt
        assert not list(merged_path.parent.glob(".merge_chapters_*"))
        assert not _pid_alive(int(marker.read_text(encoding="utf-8")))


def test_phase4_omnivoice_mid_batch_pause_keeps_finished_batch_and_resumes_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEST_HOLD_LOAD", raising=False)
    monkeypatch.delenv("TEST_HOLD_SYNTH_MATCH", raising=False)
    monkeypatch.delenv("TEST_HOLD_BATCH", raising=False)

    cfg = _make_model_config(tmp_path, engine="omnivoice")
    identity = local_tts.model_identity(cfg)
    shim = _write_ffmpeg_shim(
        tmp_path,
        py_script="""
import struct, sys, wave
from pathlib import Path

args = sys.argv[1:]
out = Path(args[-1])
if out.name == "chapter.mp3":
    out.write_bytes(b"OMNI_MP3")
elif out.name == "verify.wav":
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<10h", *([100] * 10)))
""",
    )
    orig_encode = audio.encode_chapter

    def _encode_with_shim(*args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault("ffmpeg", shim)
        return orig_encode(*args, **kwargs)

    monkeypatch.setattr(backend, "encode_chapter", _encode_with_shim)

    text = "Một. Hai. Ba. Bốn. Năm. Sáu. Bảy. Tám. Chín. Mười."
    marker = tmp_path / "omni_batch2.pids"
    pause_ev = threading.Event()
    batch_calls: list[int] = []
    orig_batch = local_tts.TtsSession.synthesize_batch

    omni_worker = tmp_path / "omni_batch_worker.py"
    omni_worker.write_text(
        f"""
import json, os, struct, subprocess, sys, time, wave
from pathlib import Path

VOICES = [{{"id": "vi_an", "label": "An", "language": "vi-VN"}}]
batch_count = 0

def reply(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()

def write_wav(path_str):
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<240h", *([1000] * 240)))

for line in sys.stdin:
    req = json.loads(line)
    cmd = req.get("command")
    if cmd == "load":
        reply({{"ok": True, "result": {{"sample_rate": 24000, "device": req["device"], "voices": VOICES}}}})
    elif cmd == "synthesize_batch":
        batch_count += 1
        if batch_count == 2 and os.environ.get("TEST_HOLD_SECOND_BATCH") == "1":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            Path({str(marker)!r}).write_text(f"{{os.getpid()}},{{child.pid}}", encoding="utf-8")
            time.sleep(30)
        for item in req["clips"]:
            write_wav(item["output_path"])
        reply({{"ok": True, "result": {{"outputs": [item["output_path"] for item in req["clips"]]}}}})
    elif cmd == "close":
        reply({{"ok": True, "result": None}})
        break
""",
        encoding="utf-8",
    )
    _patch_worker(monkeypatch, omni_worker)
    monkeypatch.setenv("TEST_HOLD_SECOND_BATCH", "1")

    def tracking_batch(
        self: local_tts.TtsSession,
        clips: list[tuple[str, str, str, Path]],
        *,
        pause: Any = None,
    ) -> None:
        batch_calls.append(len(clips))
        orig_batch(self, clips, pause=pause)

    monkeypatch.setattr(local_tts.TtsSession, "synthesize_batch", tracking_batch)

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()

    with _make_translated_project(tmp_path, text=text) as project:
        project.set_voice("vi", "narrator", identity, "vi_an", False)
        t0 = time.monotonic()
        with pytest.raises(PausedError):
            synthesize_chapters(project, cfg, lambda _: None, pause_ev.is_set)
        elapsed = time.monotonic() - t0
        trigger.join(timeout=2)

        assert elapsed < 4.0
        assert batch_calls == [8, 2]
        p1, p2 = (int(p) for p in marker.read_text(encoding="utf-8").split(","))
        assert not _pid_alive(p1)
        assert not _pid_alive(p2)

        clips_dir = project.output_root / "clips"
        cached_wavs = sorted(clips_dir.glob("*.wav"))
        assert len(cached_wavs) == 8
        assert not list(clips_dir.glob(".tts_batch_*"))
        assert not project.audio_path(1, "vi").exists()

        # Resume must reuse the 8 completed clips and only synthesize the remaining 2!
        monkeypatch.setenv("TEST_HOLD_SECOND_BATCH", "0")
        batch_calls.clear()
        completed = synthesize_chapters(project, cfg, lambda _: None, lambda: False)
        assert completed == [1]
        assert batch_calls == [2]
        assert project.audio_path(1, "vi").read_bytes() == b"OMNI_MP3"
        assert list(clips_dir.iterdir()) == []


def test_injected_legacy_test_doubles_without_pause_kwarg_still_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = _make_model_config(tmp_path)
    identity = local_tts.model_identity(cfg)

    class LegacySession:
        def __init__(self, config: Any) -> None:
            self.config = config

        def __enter__(self) -> LegacySession:
            return self

        def __exit__(self, *_args: object) -> None:
            pass

        def voices(self, language: str) -> list[local_tts.Voice]:
            return [local_tts.Voice("vi_an", "An", language)]

        def synthesize(self, text: str, voice: str, language: str, output: Path) -> None:
            output.write_bytes(text.encode("utf-8"))

    def legacy_encode(clips: list[Path], output: Path, *, pauses_ms: list[int]) -> None:
        del pauses_ms
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"LEGACY:" + b"".join(c.read_bytes() for c in clips))

    def legacy_merge(paths: list[Path], output: Path) -> None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"MERGED:" + b"".join(p.read_bytes() for p in paths))

    monkeypatch.setattr(workflow, "TtsSession", LegacySession)
    monkeypatch.setattr(backend, "encode_chapter", legacy_encode)
    monkeypatch.setattr(workflow, "merge_chapters", legacy_merge)

    with _make_translated_project(tmp_path, text="Xin chào.") as project:
        assign_book_voices(project, cfg, lambda _: None, lambda: False, voice_strategy="local")
        assert project.voice_assignments("vi", "kokoro")["narrator"][:2] == (identity, "vi_an")
        assert synthesize_chapters(project, cfg, lambda _: None, lambda: False) == [1]
        merged = merge_export(project, lambda _: None, lambda: False, volume_id=1)
        assert merged.read_bytes() == "MERGED:LEGACY:Xin chào.".encode("utf-8")


def test_tts_session_cpu_batch_timeout_budget_and_gpu_pause_preservation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = tmp_path / "timed_omni_worker.py"
    worker.write_text(
        """
import json, os, struct, subprocess, sys, time, wave
from pathlib import Path

VOICES = [{"id": "vi_an", "label": "An", "language": "vi-VN"}]

def reply(payload):
    sys.stdout.write(json.dumps(payload) + "\\n")
    sys.stdout.flush()

def write_wav(path_str):
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(struct.pack("<240h", *([1200] * 240)))

for line in sys.stdin:
    req = json.loads(line)
    cmd = req.get("command")
    if cmd == "load":
        reply({"ok": True, "result": {"sample_rate": 24000, "device": req["device"], "voices": VOICES}})
    elif cmd == "synthesize":
        delay = float(os.environ.get("TEST_SYNTH_DELAY", "0"))
        if delay > 0:
            time.sleep(delay)
        write_wav(req["output_path"])
        reply({"ok": True, "result": {"output_path": req["output_path"], "sample_rate": 24000}})
    elif cmd == "synthesize_batch":
        marker = os.environ.get("TEST_BATCH_PAUSE_MARKER", "")
        if marker:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            Path(marker).write_text(f"{os.getpid()},{child.pid}", encoding="utf-8")
            time.sleep(30)
        delay = float(os.environ.get("TEST_BATCH_DELAY", "0"))
        if delay > 0:
            time.sleep(delay)
        for item in req["clips"]:
            write_wav(item["output_path"])
        reply({"ok": True, "result": {"outputs": [item["output_path"] for item in req["clips"]]}})
    elif cmd == "close":
        reply({"ok": True, "result": None})
        break
""",
        encoding="utf-8",
    )
    _patch_worker(monkeypatch, worker)
    monkeypatch.delenv("TEST_SYNTH_DELAY", raising=False)
    monkeypatch.delenv("TEST_BATCH_DELAY", raising=False)
    monkeypatch.delenv("TEST_BATCH_PAUSE_MARKER", raising=False)

    cpu_cfg = _make_model_config(tmp_path / "cpu", engine="omnivoice")
    cuda_cfg = local_tts.TtsConfig(
        engine="omnivoice",
        python=cpu_cfg.python,
        model=cpu_cfg.model,
        device="cuda",
        voice_dir=cpu_cfg.voice_dir,
    )

    # 1) Exact deadline calculation checks: bounded up to 8 on OmniVoice CPU; 1x on single/load/CUDA
    with local_tts.TtsSession(cpu_cfg, timeout=0.5) as cpu_session:
        timeout_fn: Any = getattr(cpu_session, "_command_timeout")
        assert timeout_fn("load", {}) == pytest.approx(0.5)
        assert timeout_fn("synthesize", {"text": "a"}) == pytest.approx(0.5)
        assert timeout_fn("synthesize_batch", {"clips": [{}]}) == pytest.approx(0.5)
        assert timeout_fn("synthesize_batch", {"clips": [{}] * 4}) == pytest.approx(2.0)
        assert timeout_fn("synthesize_batch", {"clips": [{}] * 8}) == pytest.approx(4.0)
        assert timeout_fn("synthesize_batch", {"clips": [{}] * 12}) == pytest.approx(4.0)

    with local_tts.TtsSession(cuda_cfg, timeout=0.5) as cuda_session:
        cuda_timeout_fn: Any = getattr(cuda_session, "_command_timeout")
        assert cuda_timeout_fn("synthesize_batch", {"clips": [{}] * 8}) == pytest.approx(0.5)

    # 2) OmniVoice CPU batch of 4 succeeds past 1x ceiling (0.45s) within bounded 4x budget (1.8s)
    monkeypatch.setenv("TEST_BATCH_DELAY", "0.7")
    with local_tts.TtsSession(cpu_cfg, timeout=0.45) as cpu_session:
        clips4 = [(f"Câu {i}.", "vi_an", "vi", tmp_path / f"ok4-{i}.wav") for i in range(4)]
        cpu_session.synthesize_batch(clips4)
        assert all(p.is_file() and p.stat().st_size > 0 for _, _, _, p in clips4)

    # 3) Single clip ceiling on CPU is preserved (0.7s > 0.35s times out)
    monkeypatch.setenv("TEST_SYNTH_DELAY", "0.9")
    with local_tts.TtsSession(cpu_cfg, timeout=0.35) as cpu_session:
        with pytest.raises(TimeoutError, match="0.3s|0.4s"):
            cpu_session.synthesize("Một câu.", "vi_an", "vi", tmp_path / "single-timeout.wav")
    monkeypatch.delenv("TEST_SYNTH_DELAY", raising=False)

    # 4) CPU batch of 2 still enforces bounded 2x ceiling (0.6s) and kills hung worker
    monkeypatch.setenv("TEST_BATCH_DELAY", "2.0")
    with local_tts.TtsSession(cpu_cfg, timeout=0.3) as cpu_session:
        proc_before: Any = getattr(cpu_session, "_process")
        assert proc_before is not None
        worker_pid = int(proc_before.pid)
        t0 = time.monotonic()
        with pytest.raises(TimeoutError, match="0.6s"):
            cpu_session.synthesize_batch(
                [(f"Chậm {i}.", "vi_an", "vi", tmp_path / f"slow2-{i}.wav") for i in range(2)]
            )
        assert time.monotonic() - t0 < 2.0
        assert not _pid_alive(worker_pid)

    # 5) Default GPU (CUDA) batch keeps 1x timeout ceiling
    monkeypatch.setenv("TEST_BATCH_DELAY", "0.9")
    with local_tts.TtsSession(cuda_cfg, timeout=0.35) as cuda_session:
        t0 = time.monotonic()
        with pytest.raises(TimeoutError, match="0.3s|0.4s"):
            cuda_session.synthesize_batch(
                [(f"GPU {i}.", "vi_an", "vi", tmp_path / f"cuda4-{i}.wav") for i in range(4)]
            )
        assert time.monotonic() - t0 < 1.5

    # 6) Pause cancellation during CPU batch of 8 with large budget cancels promptly and reaps tree
    monkeypatch.delenv("TEST_BATCH_DELAY", raising=False)
    marker = tmp_path / "cpu_batch8_pause.pids"
    monkeypatch.setenv("TEST_BATCH_PAUSE_MARKER", str(marker))
    pause_ev = threading.Event()

    def trigger_pause() -> None:
        _wait_for_file(marker)
        pause_ev.set()

    trigger = threading.Thread(target=trigger_pause, daemon=True)
    trigger.start()
    out8 = [(f"Tám {i}.", "vi_an", "vi", tmp_path / f"pause8-{i}.wav") for i in range(8)]
    t0 = time.monotonic()
    with pytest.raises(PausedError):
        with local_tts.TtsSession(cpu_cfg, timeout=30.0, pause=pause_ev.is_set) as cpu_session:
            cpu_session.synthesize_batch(out8)
    elapsed = time.monotonic() - t0
    trigger.join(timeout=2)
    assert elapsed < 4.0
    assert all(not p.exists() for _, _, _, p in out8)
    w_pid, c_pid = (int(x) for x in marker.read_text(encoding="utf-8").split(","))
    assert not _pid_alive(w_pid)
    assert not _pid_alive(c_pid)

