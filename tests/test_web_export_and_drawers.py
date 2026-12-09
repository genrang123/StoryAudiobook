"""Focused real-browser E2E tests for merged MP3 downloads, legacy whole-book playback, and responsive drawer accessibility."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import wave

from story_audiobook.pipeline.workflow import Runner, TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.audio import encode_chapter, merge_chapters
from story_audiobook.speech.local_tts import TtsConfig, model_identity
from story_audiobook.web import WebService, create_server
from story_audiobook.web.config import JsonMachineSettings, WEB_SETTINGS_FILENAME
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    build_silent_mp3_bytes,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)


def _write_tone_wav(path: Path, freq_hz: float, *, duration_s: float = 0.45, sample_rate: int = 24000) -> None:
    count = int(sample_rate * duration_s)
    frames = bytearray()
    for i in range(count):
        val = int(12000 * math.sin(2.0 * math.pi * freq_hz * i / sample_rate))
        frames.extend(struct.pack("<h", val))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(frames))


def _encode_or_fallback_mp3(
    tmp_path: Path,
    dest: Path,
    freq_hz: float,
    frames_fallback: int,
    ffmpeg_bin: str | None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if ffmpeg_bin is not None:
        wav = tmp_path / f"tone-{freq_hz:.0f}-{dest.stem}.wav"
        _write_tone_wav(wav, freq_hz)
        encode_chapter([wav], dest, pauses_ms=[], ffmpeg=ffmpeg_bin)
    else:
        dest.write_bytes(build_silent_mp3_bytes(frames=frames_fallback))


def _merge_or_fallback(paths: list[Path], output: Path, ffmpeg_bin: str | None) -> None:
    if ffmpeg_bin is not None:
        merge_chapters(paths, output, ffmpeg=ffmpeg_bin)
    else:
        output.write_bytes(b"".join(p.read_bytes() for p in paths))


def _prepare_ready_machine(model_root: Path, lib_dir: Path) -> tuple[JsonMachineSettings, TtsConfig]:
    model_dir = model_root / "kokoro-model"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME, legacy_reader=lambda: {})
    machine.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    machine.setValue("quick/model", "demo-model")
    machine.setValue("tts/engine", "kokoro")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(model_dir))
    machine.setValue("tts/device", "cpu")
    machine.setValue("tts/profiles/kokoro/python", sys.executable)
    machine.setValue("tts/profiles/kokoro/model", str(model_dir))
    machine.setValue("tts/profiles/kokoro/device", "cpu")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    return machine, tts_cfg


def _seed_translated_chapter(project: Project, ch_id: int, translated_text: str, fp: str) -> None:
    ch = next(c for c in project.chapters() if c.id == ch_id)
    with project.script_transaction():
        project.apply_analysis(ch.id, 0, len(ch.text), [AnalysisSpan(0, len(ch.text), "narrator", "")], [], {})
        project.db.execute(
            "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' WHERE chapter=?",
            (ch.id,),
        )
        spans = project.spans(ch.id)
        project.save_generated(ch.id, TARGET, {s.id: translated_text for s in spans})
        project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "analyze", "", "done"))
        project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "translate", TARGET, "done"))
        project.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "audio", TARGET, "done"))
        project.db.execute(
            "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,1)",
            (ch.id, TARGET, fp),
        )


def test_web_e2e_merged_download_legacy_whole_book_and_responsive_drawers(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    ffmpeg_bin = shutil.which("ffmpeg")

    # 1) Completed 2-chapter volume preserving both chapter MP3s + final merged MP3
    completed_lib = tmp_path / "completed-lib"
    completed_lib.mkdir()
    completed_machine, completed_tts = _prepare_ready_machine(tmp_path / "m1", completed_lib)
    completed_title = "Completed Merged Book"
    completed_dir = completed_lib / "completed-book"
    src1 = tmp_path / "completed.txt"
    src1.write_text("One. Two.", encoding="utf-8")

    with Project(completed_dir, create=True) as proj:
        proj.set_setting("project_title", completed_title)
        proj.set_setting("target_language", TARGET)
        proj.set_voice(TARGET, "narrator", model_identity(completed_tts), "vi_voice_1", False)
        proj.append_volume(
            src1,
            [
                DraftChapter("Chương 1: Bình Minh", "Morning light across the valley."),
                DraftChapter("Chương 2: Hoàng Hôn", "Evening wind over the ridge."),
            ],
        )
        chapters = proj.chapters()
        for idx, ch in enumerate(chapters, 1):
            _seed_translated_chapter(proj, ch.id, f"Bản dịch hoàn chỉnh chương {idx}.", f"fp-completed-{idx}")
            _encode_or_fallback_mp3(
                tmp_path,
                proj.audio_path(ch.id, TARGET),
                260.0 + idx * 180.0,
                frames_fallback=22 + idx * 8,
                ffmpeg_bin=ffmpeg_bin,
            )
        runner = Runner(proj)
        merged_path = runner.merge_audio(
            chapters,
            TARGET,
            1,
            lambda _: None,
            merge=lambda paths, out: _merge_or_fallback(paths, out, ffmpeg_bin),
            keep_chapter_files=True,
        )
        ch1_bytes = proj.audio_path(chapters[0].id, TARGET).read_bytes()
        merged_bytes = merged_path.read_bytes()

    opened_folders: list[Path] = []
    completed_svc = WebService(
        completed_lib,
        machine=completed_machine,
        which_fn=lambda _: ffmpeg_bin or "ffmpeg",
        get_secret_fn=lambda _: "sk-test",
        folder_opener=lambda p: opened_folders.append(p),
    )
    completed_server = create_server(
        library_dir=completed_lib,
        port=0,
        service=completed_svc,
        studio_controller=WebStudioController(completed_svc),
    )

    # 2) Two-volume legacy project with ONLY current audio/vi/toan-bo.mp3 (merged-only)
    legacy_lib = tmp_path / "legacy-lib"
    legacy_lib.mkdir()
    legacy_machine, legacy_tts = _prepare_ready_machine(tmp_path / "m2", legacy_lib)
    legacy_pid = "legacy-two-vol"
    legacy_title = "Legacy Two Volume Series"
    legacy_dir = legacy_lib / legacy_pid
    src_v1 = tmp_path / "vol1.txt"
    src_v2 = tmp_path / "vol2.txt"
    src_v1.write_text("Volume one text.", encoding="utf-8")
    src_v2.write_text("Volume two text.", encoding="utf-8")

    with Project(legacy_dir, create=True) as proj:
        proj.set_setting("project_title", legacy_title)
        proj.set_setting("target_language", TARGET)
        proj.set_voice(TARGET, "narrator", model_identity(legacy_tts), "vi_voice_1", False)
        proj.append_volume(src_v1, [DraftChapter("Chương 1: Tập Một", "Volume one opening.")])
        proj.append_volume(src_v2, [DraftChapter("Chương 2: Tập Hai", "Volume two opening.")])
        all_ch = proj.chapters()
        for idx, ch in enumerate(all_ch, 1):
            _seed_translated_chapter(proj, ch.id, f"Nội dung tập {idx} chỉ có tệp gộp.", f"fp-legacy-{idx}")
            _encode_or_fallback_mp3(
                tmp_path,
                proj.audio_path(ch.id, TARGET),
                320.0 + idx * 140.0,
                frames_fallback=36 + idx * 12,
                ffmpeg_bin=ffmpeg_bin,
            )
        runner = Runner(proj)
        legacy_all_path = runner.merge_audio(
            all_ch,
            TARGET,
            None,
            lambda _: None,
            merge=lambda paths, out: _merge_or_fallback(paths, out, ffmpeg_bin),
            keep_chapter_files=False,
        )
        assert legacy_all_path.name == "toan-bo.mp3"
        assert all(not proj.audio_path(ch.id, TARGET).exists() for ch in all_ch)
        legacy_all_bytes = legacy_all_path.read_bytes()

    legacy_svc = WebService(
        legacy_lib,
        machine=legacy_machine,
        which_fn=lambda _: ffmpeg_bin or "ffmpeg",
        get_secret_fn=lambda _: "sk-test",
    )
    legacy_server = create_server(
        library_dir=legacy_lib,
        port=0,
        service=legacy_svc,
        studio_controller=WebStudioController(legacy_svc),
    )

    artifact_dir = resolve_artifact_dir(tmp_path)
    browser_cfg = {
        "chromeBin": chrome_bin,
        "artifactDir": artifact_dir,
        "completedBaseUrl": completed_server.url,
        "completedTitle": completed_title,
        "completedChapter1Bytes": len(ch1_bytes),
        "completedChapter1Sha256": hashlib.sha256(ch1_bytes).hexdigest(),
        "completedMergedBytes": len(merged_bytes),
        "completedMergedSha256": hashlib.sha256(merged_bytes).hexdigest(),
        "legacyBaseUrl": legacy_server.url,
        "legacyProjectId": legacy_pid,
        "legacyTitle": legacy_title,
        "legacyAllBytes": len(legacy_all_bytes),
        "legacyAllSha256": hashlib.sha256(legacy_all_bytes).hexdigest(),
    }
    with running_web_server(completed_server), running_web_server(legacy_server):
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "merged_export_and_drawers.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=120,
        )
        assert proc.returncode == 0, f"Export & drawers E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "EXPORT_AND_DRAWERS_E2E_OK" in proc.stdout
        assert len(opened_folders) == 1
