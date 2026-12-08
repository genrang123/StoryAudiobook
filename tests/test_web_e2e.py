"""End-to-end real Chromium/Edge browser tests for StoryAudiobook's 4-column Light Studio web UI."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

from story_audiobook.chat.chat_client import ChatClient
from story_audiobook.pipeline.workflow import PausedError, TARGET, included_chapters
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebService, create_server
from story_audiobook.web.config import JsonMachineSettings, WEB_SETTINGS_FILENAME
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    build_epub_bytes,
    build_silent_mp3_bytes,
    find_node_binary,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)


def _mark_chapter_audio(
    project: Project,
    chapter_id: int,
    payload: bytes,
    *,
    fingerprint: str = "fp-e2e",
) -> Path:
    path = project.audio_path(chapter_id, TARGET)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    st = path.stat()
    spans = [s for s in project.spans(chapter_id, TARGET) if s.text.strip()]
    sample_rate = 24000
    total_frames = sample_rate * 3
    peaks = bytes([(40 + (i * 19) % 180) for i in range(96)])
    cues: list[tuple[int, int, int, int]] = []
    if spans:
        step = max(1, total_frames // len(spans))
        for idx, sp in enumerate(spans):
            sf = idx * step
            ef = total_frames if idx == len(spans) - 1 else (idx + 1) * step
            cues.append((idx, sp.id, sf, ef))
    with project.script_transaction():
        project.db.execute(
            "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
            (chapter_id, TARGET, fingerprint, 1),
        )
        project.db.execute(
            "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
            (chapter_id, "audio", TARGET, "done"),
        )
    project.save_chapter_audio_index(
        chapter_id,
        TARGET,
        audio_fingerprint=fingerprint,
        file_size=st.st_size,
        file_mtime_ns=st.st_mtime_ns,
        sample_rate=sample_rate,
        frame_count=total_frames,
        peaks=peaks,
        cues=cues,
    )
    return path


def _write_merged_export(
    project: Project,
    chapters: list[Any],
    volume_id: int | None,
    payload: bytes,
    *,
    chapter_fingerprints: dict[int, str],
) -> Path:
    name = "toan-bo.mp3" if volume_id is None else f"tap-{volume_id:04d}.mp3"
    merged = project.audio_path(chapters[0].id, TARGET).with_name(name)
    merged.parent.mkdir(parents=True, exist_ok=True)
    merged.write_bytes(payload)
    st = merged.stat()
    scope = "all" if volume_id is None else str(volume_id)
    receipt = json.dumps(
        {
            "chapters": [[c.id, chapter_fingerprints[c.id]] for c in chapters],
            "file": [st.st_size, st.st_mtime_ns],
        },
        separators=(",", ":"),
    )
    project.set_setting(f"audio_export:{TARGET}:{scope}", receipt)
    return merged


def _make_e2e_5phase_pipeline(
    calls: list[str],
    chapter_mp3_payloads: list[bytes],
    merged_mp3_payload: bytes,
    catalog_voices: list[Voice],
) -> tuple[
    Callable[..., None],
    Callable[..., None],
    Callable[..., list[Voice]],
    Callable[..., list[int]],
    Callable[..., Path],
]:
    """Fake 5-phase Studio pipeline writing real spans, characters, voices, cue indices & playable MP3s."""

    def fake_analyze(
        project: Project,
        chat: ChatClient | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        retry_uncertain: Any = False,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        repair_speakers: bool = False,
    ) -> None:
        del chat
        calls.append(f"analyze:vol={volume_id}:ch={chapter_id}:retry={bool(retry_uncertain)}:repair={repair_speakers}")
        progress("1. Phân tích · Đang giả lập phân tích nhân vật và phân đoạn…")
        time.sleep(0.3)
        if pause():
            raise PausedError("Đã tạm dừng ở bước 1.")
        chapters = included_chapters(project.chapters(), volume_id)
        if chapter_id is not None:
            chapters = [c for c in chapters if c.id == chapter_id]
        with project.script_transaction():
            hero_public_id = register_character(
                project,
                "Kiyotaka Ayanokoji",
                gender="male",
                traits="Calm / Detached",
            )
            for ch in chapters:
                mid = max(1, len(ch.text) // 2)
                if mid < len(ch.text):
                    spans_spec = [
                        AnalysisSpan(0, mid, "narrator", ""),
                        AnalysisSpan(mid, len(ch.text), "dialogue", "Kiyotaka Ayanokoji"),
                    ]
                else:
                    spans_spec = [AnalysisSpan(0, len(ch.text), "narrator", "")]
                project.apply_analysis(ch.id, 0, len(ch.text), spans_spec, [], {})
                ch_spans = project.spans(ch.id)
                for idx_s, sp in enumerate(ch_spans):
                    if idx_s == 0:
                        project.db.execute(
                            "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' WHERE id=?",
                            (sp.id,),
                        )
                    else:
                        project.db.execute(
                            "UPDATE spans SET segment_type='dialogue', speaker_id=?, emotion='neutral' WHERE id=?",
                            (hero_public_id, sp.id),
                        )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "analyze", "", "done"),
                )

    def fake_translate(
        project: Project,
        chat: ChatClient | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        retry_uncertain: Any = False,
        volume_id: int | None = None,
        chapter_id: int | None = None,
    ) -> None:
        del chat
        calls.append(f"translate:vol={volume_id}:ch={chapter_id}:retry={bool(retry_uncertain)}")
        progress("2. Dịch · Đang giả lập dịch tiếng Việt…")
        time.sleep(0.15)
        if pause():
            raise PausedError("Đã tạm dừng ở bước 2.")
        chapters = included_chapters(project.chapters(), volume_id)
        if chapter_id is not None:
            chapters = [c for c in chapters if c.id == chapter_id]
        with project.script_transaction():
            for idx, ch in enumerate(chapters, 1):
                spans = project.spans(ch.id)
                translated = {
                    s.id: f"Bản dịch E2E chương {idx} đoạn {s_idx + 1}: {s.text.strip()}"
                    for s_idx, s in enumerate(spans)
                }
                project.save_generated(ch.id, TARGET, translated)
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "translate", TARGET, "done"),
                )

    def fake_assign_voices(
        project: Project,
        tts: TtsConfig | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        chat: ChatClient | None = None,
        voice_strategy: str = "ai",
        retry_uncertain: bool = False,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        voice_cache_path: Path | None = None,
    ) -> list[Voice]:
        del chat, chapter_id, retry_uncertain
        assert tts is not None
        calls.append(f"assign_voices:vol={volume_id}:strategy={voice_strategy}")
        progress("3. Gán giọng · Đang gán giọng đọc cho các vai…")
        if pause():
            raise PausedError("Đã tạm dừng ở bước 3.")
        if voice_cache_path is not None:
            save_cached_voices(voice_cache_path, tts, TARGET, catalog_voices)
        identity = model_identity(tts)
        with project.script_transaction():
            project.set_voice(TARGET, "narrator", identity, catalog_voices[0].id, False)
            hero_row = project.db.execute("SELECT public_id FROM characters ORDER BY id LIMIT 1").fetchone()
            if hero_row is not None:
                project.set_voice(
                    TARGET,
                    voice_role(project, str(hero_row[0])),
                    identity,
                    catalog_voices[1].id,
                    False,
                )
        return list(catalog_voices)

    def fake_synthesize(
        project: Project,
        tts: TtsConfig | None,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        volume_id: int | None = None,
        chapter_id: int | None = None,
        on_chapter_done: Callable[[int], None] | None = None,
    ) -> list[int]:
        del tts
        calls.append(f"synthesize_audio:vol={volume_id}:ch={chapter_id}")
        progress("4. Tạo audio · Đang tạo MP3 từng chương…")
        time.sleep(0.15)
        if pause():
            raise PausedError("Đã tạm dừng ở bước 4.")
        chapters = included_chapters(project.chapters(), volume_id)
        if chapter_id is not None:
            chapters = [c for c in chapters if c.id == chapter_id]
        done_ids: list[int] = []
        for idx, ch in enumerate(chapters):
            payload = chapter_mp3_payloads[idx % len(chapter_mp3_payloads)]
            _mark_chapter_audio(project, ch.id, payload, fingerprint=f"fp-e2e-{ch.id}")
            done_ids.append(ch.id)
            if on_chapter_done is not None:
                on_chapter_done(ch.id)
        return done_ids

    def fake_merge(
        project: Project,
        progress: Callable[[str], None],
        pause: Callable[[], bool],
        *,
        volume_id: int | None = None,
    ) -> Path:
        calls.append(f"merge_export:vol={volume_id}")
        progress("5. Ghép audio · Đang ghép MP3 hoàn chỉnh…")
        if pause():
            raise PausedError("Đã tạm dừng ở bước 5.")
        chapters = included_chapters(project.chapters(), volume_id)
        fps = {ch.id: f"fp-e2e-{ch.id}" for ch in chapters}
        return _write_merged_export(project, chapters, volume_id, merged_mp3_payload, chapter_fingerprints=fps)

    return fake_analyze, fake_translate, fake_assign_voices, fake_synthesize, fake_merge


def test_web_e2e_cdp_scripts_syntax_check() -> None:
    node_bin, _ = find_node_binary()
    assert node_bin is not None, "node is required to syntax-check E2E scripts"
    for name in (
        "cdp_harness.mjs",
        "sakuga_vfx_check.mjs",
        "sakuga_components_check.mjs",
        "sakuga_frame_sheets.mjs",
        "web_journeys_check.mjs",
    ):
        script_path = E2E_SCRIPTS_DIR / name
        proc = subprocess.run(
            [node_bin, "--check", str(script_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {name}:\n{proc.stderr}"


def test_web_e2e_real_browser_user_journeys(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP E2E for 4-column Light Studio: import, settings, 5-phase run, voices, player, delete & responsive."""
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)

    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")

    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    machine.setValue("tts/engine", "kokoro")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(model_dir))
    machine.setValue("tts/device", "cpu")
    machine.setValue("tts/profiles/kokoro/python", sys.executable)
    machine.setValue("tts/profiles/kokoro/model", str(model_dir))
    machine.setValue("tts/profiles/kokoro/device", "cpu")

    secret_store: dict[str, str] = {}
    secret_writes: list[tuple[str, object]] = []

    def fake_get_secret(base_url: str) -> str:
        return secret_store.get(base_url, "")

    def fake_set_secret(base_url: str, value: object) -> None:
        secret_writes.append((base_url, value))
        if not value:
            secret_store.pop(base_url, None)
        else:
            secret_store[base_url] = str(value)

    chapter1_mp3 = build_silent_mp3_bytes(115)
    chapter2_mp3 = build_silent_mp3_bytes(125)
    merged_mp3 = build_silent_mp3_bytes(140)
    catalog_voices = [
        Voice(id="vi_narrator_e2e", label="Giọng Kể Chuyện E2E", language=TARGET),
        Voice(id="vi_hero_e2e", label="Giọng Nam Trầm E2E", language=TARGET),
        Voice(id="vi_alt_e2e", label="Giọng Nam Ấm E2E", language=TARGET),
    ]

    pipeline_calls: list[str] = []
    opened_folders: list[Path] = []
    fake_analyze, fake_translate, fake_assign, fake_synth, fake_merge = _make_e2e_5phase_pipeline(
        pipeline_calls,
        [chapter1_mp3, chapter2_mp3],
        merged_mp3,
        catalog_voices,
    )

    epub_stem = "SachE2E"
    epub_chapters = [
        ("Prologue - Monologue", "Morning light over the quiet valley. What is true equality in this school?"),
        ("Welcome to Class D", "Evening wind along the river bank. Are you planning on staring out the window?"),
    ]
    epub_file = tmp_path / f"{epub_stem}.epub"
    epub_file.write_bytes(build_epub_bytes("Sách Kiểm Thử E2E", epub_chapters))

    epub2_stem = "SachPhuE2E"
    epub2_file = tmp_path / f"{epub2_stem}.epub"
    epub2_file.write_bytes(build_epub_bytes("Sách Phụ Để Xoá", [("Chương 1", "A short secondary story.")]))

    def fake_ffmpeg_probe(timeout: float = 10.0) -> tuple[bool, str, str]:
        del timeout
        return (True, "ffmpeg.exe", "FFmpeg giả lập sẵn sàng (libmp3lame).")

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=fake_analyze,
        translate_fn=fake_translate,
        assign_voices_fn=fake_assign,
        synthesize_fn=fake_synth,
        merge_fn=fake_merge,
        get_secret_fn=fake_get_secret,
        set_secret_fn=fake_set_secret,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
        folder_opener=lambda p: opened_folders.append(p),
    )
    studio_ctrl = WebStudioController(
        svc,
        load_catalog_fn=lambda _cfg, _lang: list(catalog_voices),
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=studio_ctrl)
    artifact_dir = resolve_artifact_dir(tmp_path)

    ai_base_url = "http://127.0.0.1:18080/v1"
    ai_model = "e2e-safe-model"

    browser_cfg = {
        "chromeBin": chrome_bin,
        "baseUrl": server.url,
        "epubPath": str(epub_file),
        "epub2Path": str(epub2_file),
        "artifactDir": artifact_dir,
        "expectedTitle": epub_stem,
        "expectedTitle2": epub2_stem,
        "expectedChapters": [title for title, _ in epub_chapters],
        "aiBaseUrl": ai_base_url,
        "aiModel": ai_model,
        "altVoiceId": "vi_alt_e2e",
        "expectedChapter1Bytes": len(chapter1_mp3),
        "expectedChapter1Sha256": hashlib.sha256(chapter1_mp3).hexdigest(),
        "expectedMergedBytes": len(merged_mp3),
        "expectedMergedSha256": hashlib.sha256(merged_mp3).hexdigest(),
    }

    with running_web_server(server):
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "web_journeys_check.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=95,
        )
        assert proc.returncode == 0 and "WEB_E2E_JOURNEYS_OK" in proc.stdout, (
            f"Real-browser web E2E journeys failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    # Backend persistence & safety invariants after real browser session completes.
    assert secret_writes == [], f"Safe settings edit must not write/clear credentials: {secret_writes}"
    assert any(c.startswith("analyze:") for c in pipeline_calls), f"Expected analyze call: {pipeline_calls}"
    assert any(c.startswith("translate:") for c in pipeline_calls), f"Expected translate call: {pipeline_calls}"
    assert any(c.startswith("assign_voices:") for c in pipeline_calls), f"Expected assign_voices call: {pipeline_calls}"
    assert any(c.startswith("synthesize_audio:") for c in pipeline_calls), f"Expected synthesize call: {pipeline_calls}"
    assert any(c.startswith("merge_export:") for c in pipeline_calls), f"Expected merge_export call: {pipeline_calls}"

    # Verify global temp web-settings.json persisted safe AI options with zero plaintext secrets.
    settings_json_path = lib_dir / WEB_SETTINGS_FILENAME
    assert settings_json_path.is_file()
    raw_settings_text = settings_json_path.read_text(encoding="utf-8")
    assert "api_key" not in raw_settings_text.lower()
    persisted_json = json.loads(raw_settings_text)
    persisted_settings = persisted_json.get("settings", {})
    assert persisted_settings.get("quick/base_url") == ai_base_url
    assert persisted_settings.get("quick/model") == ai_model
    assert persisted_settings.get("quick/mode") == "json_schema"
    assert persisted_settings.get("quick/reasoning_effort") == "high"
    assert str(persisted_settings.get("quick/chapter_concurrency")) == "2"

    # Both projects persist cleanly; primary project remains intact with locked voice assignment,
    # and programmatic backend delete removes only the secondary project when invoked via service API.
    project_dirs = [p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "project.db").is_file()]
    assert len(project_dirs) == 2, f"Expected both imported projects to persist (UI delete removed): {project_dirs}"
    primary_dir: Path | None = None
    secondary_dir: Path | None = None
    for pdir in project_dirs:
        with Project(pdir, create=False) as project:
            title = project.setting("project_title")
            if title == epub_stem:
                primary_dir = pdir
            elif title == epub2_stem:
                secondary_dir = pdir
    assert primary_dir is not None and secondary_dir is not None, f"Could not locate both projects: {project_dirs}"

    expected_audio_folder = (primary_dir / "audio" / TARGET).resolve()
    assert opened_folders == [expected_audio_folder], (
        f"Expected local MP3 folder opener to receive {expected_audio_folder}, got {opened_folders}"
    )
    with Project(primary_dir, create=False) as project:
        assert project.setting("project_title") == epub_stem
        assert project.setting("base_url") == ai_base_url
        assert project.setting("model") == ai_model
        assignments = project.voice_assignments(TARGET, "kokoro")
        hero_entries = [entry for role, entry in assignments.items() if role.startswith("character:")]
        assert len(hero_entries) == 1
        assert hero_entries[0][1] == "vi_alt_e2e"
        assert hero_entries[0][2] is True

    # Programmatic backend delete API still isolates and deletes secondary project cleanly.
    del_status, del_result = svc.delete_project(secondary_dir.name)
    assert del_status == 200 and del_result["deleted"] is True
    remaining_dirs = [p for p in lib_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "project.db").is_file()]
    assert remaining_dirs == [primary_dir], f"Expected only primary project after backend delete: {remaining_dirs}"
