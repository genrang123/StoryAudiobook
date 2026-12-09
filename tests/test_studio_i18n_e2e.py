"""End-to-end Chromium/Edge CDP and HTTP locale regression tests for Vietnamese/English Studio UI."""

from __future__ import annotations

from collections.abc import Callable
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity, save_cached_voices
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.config import JsonMachineSettings, WEB_SETTINGS_FILENAME
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    build_silent_mp3_bytes,
    find_node_binary,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)

_VI_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)
_ENGLISH_WORD_RE = re.compile(r"[A-Za-z]{2,}")

# Distinctive Vietnamese authored strings that resemble UI statuses to detect accidental translation.
_AUTHORED_PROJECT_1_TITLE = "Đang chạy"
_AUTHORED_PROJECT_2_TITLE = "Tập Phụ Không Đụng"
_AUTHORED_CHAPTER_1_TITLE = "Chương Đang chạy — Mở đầu"
_AUTHORED_CHAPTER_2_TITLE = "Đã hoàn tất ở Bến Sông"
_AUTHORED_CHAPTER_3_TITLE = "Tập Hai Đang chờ"
_AUTHORED_CHARACTER_NAME = "Đang chạy"
_AUTHORED_TRANSLATED_SNIPPET = "Đang chạy giữa màn sương sớm, nhân vật Đang chạy cất lời."


def _configure_kokoro_machine(lib_dir: Path, model_dir: Path) -> JsonMachineSettings:
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    machine.setValue("quick/base_url", "http://127.0.0.1:18080/v1")
    machine.setValue("quick/model", "i18n-fixture-model")
    machine.setValue("quick/mode", "prompt")
    machine.setValue("tts/engine", "kokoro")
    machine.setValue("tts/python", sys.executable)
    machine.setValue("tts/model", str(model_dir))
    machine.setValue("tts/device", "cpu")
    machine.setValue("tts/profiles/kokoro/python", sys.executable)
    machine.setValue("tts/profiles/kokoro/model", str(model_dir))
    machine.setValue("tts/profiles/kokoro/device", "cpu")
    return machine


def _mark_chapter_audio(
    project: Project,
    chapter_id: int,
    payload: bytes,
    *,
    fingerprint: str,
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


def _seed_studio_library(
    lib_dir: Path,
    tmp_path: Path,
    *,
    tts_cfg: TtsConfig,
    catalog_voices: list[Voice],
) -> tuple[Path, Path]:
    """Create two disposable projects with distinctive Vietnamese authored data."""
    vol1_src = tmp_path / "vol1-source.txt"
    vol1_src.write_text("Volume one source fixture text for i18n E2E.", encoding="utf-8")
    vol2_src = tmp_path / "vol2-source.txt"
    vol2_src.write_text("Volume two source fixture text for i18n E2E.", encoding="utf-8")
    aux_src = tmp_path / "aux-source.txt"
    aux_src.write_text("Secondary project source fixture text for i18n E2E.", encoding="utf-8")

    mp3_bytes = build_silent_mp3_bytes(115)
    identity = model_identity(tts_cfg)

    primary_dir = lib_dir / "bo-dang-chay"
    with Project(primary_dir, create=True) as project:
        project.set_setting("project_title", _AUTHORED_PROJECT_1_TITLE)
        project.import_book(
            vol1_src,
            [
                DraftChapter(
                    _AUTHORED_CHAPTER_1_TITLE,
                    "Morning fog drifted across the courtyard. Who is running ahead of the bell?",
                    True,
                ),
                DraftChapter(
                    _AUTHORED_CHAPTER_2_TITLE,
                    "Evening settled along the riverside. Keep every character name unchanged.",
                    True,
                ),
            ],
        )
        project.append_volume(
            vol2_src,
            [
                DraftChapter(
                    _AUTHORED_CHAPTER_3_TITLE,
                    "A second volume chapter so volume scope selection stays active.",
                    True,
                ),
            ],
        )

        with project.script_transaction():
            hero_public_id = register_character(
                project,
                _AUTHORED_CHARACTER_NAME,
                gender="male",
                traits="Trầm tĩnh / Lạnh lùng",
            )
            for ch in project.chapters():
                mid = max(1, len(ch.text) // 2)
                spans_spec = [
                    AnalysisSpan(0, mid, "narrator", ""),
                    AnalysisSpan(mid, len(ch.text), "dialogue", _AUTHORED_CHARACTER_NAME),
                ]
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
                translated = {
                    ch_spans[0].id: f"{_AUTHORED_TRANSLATED_SNIPPET} (C{ch.id}.1)",
                    ch_spans[1].id: f"«{_AUTHORED_CHARACTER_NAME}» đáp khẽ bên sông. (C{ch.id}.2)",
                }
                project.save_generated(ch.id, TARGET, translated)
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "translate", TARGET, "done"),
                )
            project.set_voice(TARGET, "narrator", identity, catalog_voices[0].id, False)
            project.set_voice(
                TARGET,
                voice_role(project, hero_public_id),
                identity,
                catalog_voices[1].id,
                False,
            )

        for ch in project.chapters():
            if ch.volume_id == 1:
                _mark_chapter_audio(project, ch.id, mp3_bytes, fingerprint=f"fp-i18n-{ch.id}")

    secondary_dir = lib_dir / "bo-phu-khong-dung"
    with Project(secondary_dir, create=True) as project:
        project.set_setting("project_title", _AUTHORED_PROJECT_2_TITLE)
        project.import_book(
            aux_src,
            [DraftChapter("Chương Phụ 1", "A short secondary fixture chapter.", True)],
        )

    return primary_dir, secondary_dir


def _http_request(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    payload: bytes | None = None
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    host, port = str(server.server_address[0]), int(server.server_address[1])
    conn = HTTPConnection(host, port, timeout=10)
    try:
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _wait_until(predicate: Callable[[], bool], *, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for background job state")


def _assert_english_system_copy(en_text: str, vi_text: str, *, label: str) -> None:
    en_clean = en_text.strip()
    vi_clean = vi_text.strip()
    assert en_clean, f"[{label}] Expected non-empty English server text"
    assert _ENGLISH_WORD_RE.search(en_clean), f"[{label}] Expected English words, got: {en_clean!r}"
    assert not _VI_DIACRITIC_RE.search(en_clean), (
        f"[{label}] Expected server-localized English without Vietnamese diacritics, got: {en_clean!r}"
    )
    if _VI_DIACRITIC_RE.search(vi_clean):
        assert en_clean != vi_clean, f"[{label}] Expected English text to differ from Vietnamese {vi_clean!r}"


def test_studio_i18n_cdp_script_syntax() -> None:
    """Verify Node syntax check passes for tests/e2e/i18n_check.mjs."""
    node_bin, _ = find_node_binary()
    assert node_bin is not None, "node is required to syntax-check i18n_check.mjs"
    script_path = E2E_SCRIPTS_DIR / "i18n_check.mjs"
    proc = subprocess.run(
        [node_bin, "--check", str(script_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed for i18n_check.mjs:\n{proc.stderr}"


def test_studio_i18n_real_browser_e2e(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP E2E for Vietnamese/English Studio UI using actual WebService/create_server."""
    node_bin, chrome_bin = require_browser_prereqs()

    empty_lib = tmp_path / "empty_lib"
    empty_lib.mkdir(parents=True, exist_ok=True)
    studio_lib = tmp_path / "studio_lib"
    studio_lib.mkdir(parents=True, exist_ok=True)

    model_dir = tmp_path / "kokoro-model"
    empty_machine = _configure_kokoro_machine(empty_lib, model_dir)
    studio_machine = _configure_kokoro_machine(studio_lib, model_dir)

    tts_cfg = TtsConfig(
        engine="kokoro",
        python=Path(sys.executable),
        model=model_dir,
        device="cpu",
    )
    catalog_voices = [
        Voice(id="vi_narrator_i18n", label="Giọng Kể Chuyện Mẫu", language=TARGET),
        Voice(id="vi_hero_i18n", label="Giọng Nam Trầm Mẫu", language=TARGET),
        Voice(id="vi_alt_i18n", label="Giọng Nữ Ấm Mẫu", language=TARGET),
    ]

    primary_dir, _secondary_dir = _seed_studio_library(
        studio_lib,
        tmp_path,
        tts_cfg=tts_cfg,
        catalog_voices=catalog_voices,
    )

    forbidden_pipeline_calls: list[str] = []
    tts_install_calls: list[str] = []
    secret_writes: list[tuple[str, object]] = []
    opened_folders: list[Path] = []

    def _forbidden_stage(name: str) -> Callable[..., Any]:
        def _fn(*_args: Any, **_kwargs: Any) -> Any:
            forbidden_pipeline_calls.append(name)
            raise AssertionError(f"Language switch/browse must never trigger pipeline stage {name}")

        return _fn

    def fake_describe_install(engine: str, **_kwargs: Any) -> dict[str, Any]:
        norm = str(engine or "").strip().lower()
        if norm == "kokoro":
            return {"available": True, "needed": False, "reason": "", "estimated_bytes": None}
        return {"available": True, "needed": True, "reason": "", "estimated_bytes": 1_200_000_000}

    def fake_install_tts(engine: str, **_kwargs: Any) -> dict[str, Any]:
        tts_install_calls.append(str(engine))
        raise AssertionError(f"i18n E2E must never invoke real TTS install for {engine}")

    def fake_ffmpeg_probe(timeout: float = 10.0) -> tuple[bool, str, str]:
        del timeout
        return (True, "ffmpeg.exe", "FFmpeg ready (libmp3lame).")

    def fake_set_secret(base_url: str, value: object) -> None:
        secret_writes.append((base_url, value))

    empty_svc = WebService(
        empty_lib,
        machine=empty_machine,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=_forbidden_stage("empty_analyze"),
        translate_fn=_forbidden_stage("empty_translate"),
        assign_voices_fn=_forbidden_stage("empty_assign_voices"),
        synthesize_fn=_forbidden_stage("empty_synthesize"),
        merge_fn=_forbidden_stage("empty_merge"),
        get_secret_fn=lambda _url: "",
        set_secret_fn=fake_set_secret,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
        folder_opener=lambda p: opened_folders.append(p),
        tts_describe_install_fn=fake_describe_install,
        tts_install_fn=fake_install_tts,
    )
    studio_svc = WebService(
        studio_lib,
        machine=studio_machine,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=_forbidden_stage("studio_analyze"),
        translate_fn=_forbidden_stage("studio_translate"),
        assign_voices_fn=_forbidden_stage("studio_assign_voices"),
        synthesize_fn=_forbidden_stage("studio_synthesize"),
        merge_fn=_forbidden_stage("studio_merge"),
        get_secret_fn=lambda _url: "",
        set_secret_fn=fake_set_secret,
        ffmpeg_probe_fn=fake_ffmpeg_probe,
        folder_opener=lambda p: opened_folders.append(p),
        tts_describe_install_fn=fake_describe_install,
        tts_install_fn=fake_install_tts,
    )
    save_cached_voices(studio_svc.voice_cache_path, tts_cfg, TARGET, catalog_voices)

    empty_server = create_server(
        library_dir=empty_lib,
        port=0,
        service=empty_svc,
        studio_controller=WebStudioController(empty_svc, load_catalog_fn=lambda _cfg, _lang: list(catalog_voices)),
    )
    studio_server = create_server(
        library_dir=studio_lib,
        port=0,
        service=studio_svc,
        studio_controller=WebStudioController(studio_svc, load_catalog_fn=lambda _cfg, _lang: list(catalog_voices)),
    )
    artifact_dir = resolve_artifact_dir(tmp_path)

    with running_web_server(empty_server), running_web_server(studio_server):
        browser_cfg = {
            "chromeBin": chrome_bin,
            "emptyBaseUrl": empty_server.url,
            "studioBaseUrl": studio_server.url,
            "artifactDir": artifact_dir,
            "authored": {
                "project1Title": _AUTHORED_PROJECT_1_TITLE,
                "project2Title": _AUTHORED_PROJECT_2_TITLE,
                "chapter1Title": _AUTHORED_CHAPTER_1_TITLE,
                "chapter2Title": _AUTHORED_CHAPTER_2_TITLE,
                "chapter3Title": _AUTHORED_CHAPTER_3_TITLE,
                "characterName": _AUTHORED_CHARACTER_NAME,
                "translatedSnippet": _AUTHORED_TRANSLATED_SNIPPET,
            },
        }
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "i18n_check.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=110,
        )
        assert proc.returncode == 0 and "STUDIO_I18N_E2E_OK" in proc.stdout, (
            f"Studio i18n real-browser E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    # Backend safety & authored-data invariants after the browser session completes.
    assert forbidden_pipeline_calls == [], f"Unexpected AI/pipeline calls: {forbidden_pipeline_calls}"
    assert tts_install_calls == [], f"Unexpected TTS install calls: {tts_install_calls}"
    assert secret_writes == [], f"Unexpected credential writes: {secret_writes}"
    assert opened_folders == [], f"Unexpected folder opener calls: {opened_folders}"
    with Project(primary_dir, create=False) as project:
        assert project.setting("project_title") == _AUTHORED_PROJECT_1_TITLE
        char_names = [str(row[0]) for row in project.db.execute("SELECT name FROM characters").fetchall()]
        assert _AUTHORED_CHARACTER_NAME in char_names


def test_studio_i18n_server_locale_and_busy_smoke(tmp_path: Path) -> None:
    """Smoke-check server-localized /api/status and 409 project_busy via explicit X-Studio-Locale."""
    lib_dir = tmp_path / "busy_lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    model_dir = tmp_path / "kokoro-busy"
    machine = _configure_kokoro_machine(lib_dir, model_dir)

    src = tmp_path / "busy-book.txt"
    src.write_text("Smoke chapter text for busy locale check.", encoding="utf-8")
    proj_dir = lib_dir / "bo-busy-locale"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", _AUTHORED_PROJECT_1_TITLE)
        proj.import_book(src, [DraftChapter(_AUTHORED_CHAPTER_1_TITLE, "Smoke chapter text.", True)])
        proj.allow_endpoint("http://127.0.0.1:18080/v1")

    started = threading.Event()
    release = threading.Event()

    def gated_analyze(*_args: Any, **_kwargs: Any) -> None:
        started.set()
        release.wait(timeout=8.0)

    svc = WebService(
        lib_dir,
        machine=machine,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        installed_tts_fn=lambda _engine: {},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        analyze_fn=gated_analyze,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)

    with running_web_server(server):
        try:
            # 1. Server-localized /api/status (readiness summary + component labels)
            st_vi, _, raw_vi = _http_request(server, "GET", "/api/status", headers={"X-Studio-Locale": "vi"})
            st_en, _, raw_en = _http_request(server, "GET", "/api/status", headers={"X-Studio-Locale": "en"})
            assert st_vi == 200 and st_en == 200
            status_vi = json.loads(raw_vi)
            status_en = json.loads(raw_en)

            _assert_english_system_copy(
                str(status_en["readiness"]["summary"]),
                str(status_vi["readiness"]["summary"]),
                label="status.readiness.summary",
            )
            comps_vi = {c["key"]: c for c in status_vi["readiness"]["components"]}
            comps_en = {c["key"]: c for c in status_en["readiness"]["components"]}
            assert set(comps_en.keys()) == set(comps_vi.keys()) and comps_en
            for key, comp_en in comps_en.items():
                comp_vi = comps_vi[key]
                _assert_english_system_copy(
                    str(comp_en["name"]),
                    str(comp_vi["name"]),
                    label=f"status.component[{key}].name",
                )
                _assert_english_system_copy(
                    str(comp_en["state_label"]),
                    str(comp_vi["state_label"]),
                    label=f"status.component[{key}].state_label",
                )

            # 2. Server-localized busy error (409 project_busy) & active project detail
            st_run, _, raw_run = _http_request(
                server,
                "POST",
                f"/api/projects/{proj_dir.name}/run",
                body={"mode": "single", "phase": "analyze"},
                headers={"X-Studio-Locale": "en"},
                auth=True,
            )
            assert st_run == 202, raw_run.decode("utf-8", errors="replace")
            assert started.wait(timeout=4.0), "Gated analyze job did not start in time"

            st_busy_vi, _, raw_busy_vi = _http_request(
                server,
                "PATCH",
                f"/api/projects/{proj_dir.name}",
                body={"title": "Blocked Rename VI"},
                headers={"X-Studio-Locale": "vi"},
                auth=True,
            )
            st_busy_en, _, raw_busy_en = _http_request(
                server,
                "PATCH",
                f"/api/projects/{proj_dir.name}",
                body={"title": "Blocked Rename EN"},
                headers={"X-Studio-Locale": "en"},
                auth=True,
            )
            assert st_busy_vi == 409 and st_busy_en == 409
            busy_vi = json.loads(raw_busy_vi)
            busy_en = json.loads(raw_busy_en)
            assert busy_vi["code"] == "project_busy" and busy_en["code"] == "project_busy"
            _assert_english_system_copy(
                str(busy_en["error"]),
                str(busy_vi["error"]),
                label="patch.project_busy.error",
            )

            st_det_vi, _, raw_det_vi = _http_request(
                server,
                "GET",
                f"/api/projects/{proj_dir.name}",
                headers={"X-Studio-Locale": "vi"},
            )
            st_det_en, _, raw_det_en = _http_request(
                server,
                "GET",
                f"/api/projects/{proj_dir.name}",
                headers={"X-Studio-Locale": "en"},
            )
            assert st_det_vi == 200 and st_det_en == 200
            det_vi = json.loads(raw_det_vi)
            det_en = json.loads(raw_det_en)
            assert det_en["job"]["active"] is True
            assert det_en["title"] == _AUTHORED_PROJECT_1_TITLE, "Server must preserve authored Vietnamese project title"
            phases_vi = {p["id"]: p for p in det_vi["phases"]}
            phases_en = {p["id"]: p for p in det_en["phases"]}
            for phase_id, p_en in phases_en.items():
                _assert_english_system_copy(
                    str(p_en["label"]),
                    str(phases_vi[phase_id]["label"]),
                    label=f"project.phase[{phase_id}].label",
                )
        finally:
            release.set()
            _wait_until(lambda: not svc.get_project_job(proj_dir.name)["job"]["active"])
