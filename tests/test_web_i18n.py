"""Tests for per-request Vietnamese/English localization of StoryAudiobook's web server."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import quote

from story_audiobook.chat.chat_client import ChatError
from story_audiobook.pipeline.backend import UncertainError
from story_audiobook.pipeline.workflow import PausedError, TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import Voice, model_identity, save_cached_voices
from story_audiobook.web import WebServer, WebService
from story_audiobook.web.config import resolve_tts_config
from story_audiobook.web.i18n import (
    LOCALE_HEADER,
    current_locale,
    locale_context,
    localize_pipeline_log,
    localize_project_summary,
    localize_tts_install_reason,
    normalize_locale,
    t,
)
from story_audiobook.web.studio import WebStudioController

_VN_DIACRITIC_RE = re.compile(
    r"[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđĐ]"
)


class _FakeMachine:
    """In-memory machine settings stand-in (never touches host QSettings)."""

    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return thread


def _stop_server(server: WebServer, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=3.0)


def _http_json(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | bytes | None = None,
    locale: str | None = None,
    csrf: bool = False,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    headers: dict[str, str] = {"Host": f"127.0.0.1:{server.server_port}"}
    if locale is not None:
        headers[LOCALE_HEADER] = locale
    if csrf:
        headers["X-CSRF-Token"] = server.csrf_token
        headers["Origin"] = server.url
    if extra_headers:
        headers.update(extra_headers)

    payload_bytes: bytes | None
    if isinstance(body, dict):
        payload_bytes = json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json; charset=utf-8")
    else:
        payload_bytes = body

    if payload_bytes is not None:
        headers.setdefault("Content-Length", str(len(payload_bytes)))

    try:
        conn.request(method, path, body=payload_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        parsed: dict[str, Any] = json.loads(raw.decode("utf-8")) if raw else {}
        return resp.status, resp_headers, parsed
    finally:
        conn.close()


def _make_ready_machine(tmp_path: Path) -> _FakeMachine:
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    return _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:19090/v1",
            "quick/model": "fixture-model",
            "quick/mode": "prompt",
            "tts/engine": "kokoro",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
        }
    )


def _create_rich_project(
    lib_dir: Path,
    *,
    project_folder: str = "bo-rich",
    project_title: str = "Người kể chuyện: 1. Phân tích & Toàn bộ truyện",
    volume_title: str = "Tập đặc biệt: Còn thiếu",
    chapter_title: str = "Chương 1: Người kể chuyện và Đám đông",
    with_translation: bool = True,
    with_dialogue_narrator_issue: bool = False,
) -> tuple[str, int, int, str, str]:
    """Create a rich project with system roles AND a user character named 'Người kể chuyện'."""
    root = lib_dir / project_folder
    src_file = lib_dir / f"{project_folder}-source.txt"
    src_file.parent.mkdir(parents=True, exist_ok=True)

    line_narr = "The narrator opens the tale. "
    line_char = '"Người kể chuyện nói: 1. Phân tích xong chưa?" '
    line_crowd = '"Everyone cheers!" '
    line_male = '"Step aside!" '
    line_female = '"Wait for me!" '
    line_thought = "What a quiet night."
    full_text = line_narr + line_char + line_crowd + line_male + line_female + line_thought
    src_file.write_text(full_text, encoding="utf-8")

    project = Project(root, create=True)
    try:
        project.set_setting("project_title", project_title)
        project.set_setting("source_language", "en")
        project.set_setting("target_language", TARGET)

        vol_id = project.append_volume(src_file, [DraftChapter(chapter_title, full_text)])
        ch_id = project.chapters()[0].id
        novel_id = project.setting("novel_id")

        with project.script_transaction():
            project.db.execute("UPDATE volumes SET title=? WHERE id=?", (volume_title, vol_id))
            cur1 = project.db.execute(
                "INSERT INTO characters(novel_id, public_id, name, gender, traits) VALUES (?, ?, ?, ?, ?)",
                (novel_id, "char_001", "Người kể chuyện", "male", "Giọng trầm ấm"),
            )
            char_id = int(cur1.lastrowid or 1)
            cur2 = project.db.execute(
                "INSERT INTO characters(novel_id, public_id, name, gender, traits) VALUES (?, ?, ?, ?, ?)",
                (novel_id, "char_002", "Linh", "female", ""),
            )
            quiet_char_id = int(cur2.lastrowid or 2)

            chunks: list[tuple[str, str, str, int | None, str, str]] = [
                (line_narr, "narrator", "SYS_NARRATOR", None, "SYS_NARRATOR", "narration"),
                (
                    line_char,
                    "narrator" if with_dialogue_narrator_issue else "character",
                    "SYS_NARRATOR" if with_dialogue_narrator_issue else "Người kể chuyện",
                    None if with_dialogue_narrator_issue else char_id,
                    "SYS_NARRATOR" if with_dialogue_narrator_issue else "char_001",
                    "dialogue",
                ),
                (line_crowd, "crowd", "SYS_CROWD", None, "SYS_CROWD", "dialogue"),
                (line_male, "extra_male", "SYS_EXTRA_MALE", None, "SYS_EXTRA_MALE", "dialogue"),
                (line_female, "extra_female", "SYS_EXTRA_FEMALE", None, "SYS_EXTRA_FEMALE", "dialogue"),
                (line_thought, "character", "Linh", quiet_char_id, "char_002", "inner_thought"),
            ]

            pos = 0
            analysis_spans: list[AnalysisSpan] = []
            for text_chunk, role_name, speaker_name, _cid, _sid, _seg_type in chunks:
                end = pos + len(text_chunk)
                analysis_spans.append(AnalysisSpan(pos, end, role_name, speaker_name))
                pos = end

            project.apply_analysis(ch_id, 0, len(full_text), analysis_spans, [], {})
            saved_spans = project.spans(ch_id)
            for sp, (_txt, _role, _spk, cid, sid, seg_type) in zip(saved_spans, chunks, strict=True):
                project.db.execute(
                    "UPDATE spans SET character=?, speaker_id=?, segment_type=? WHERE id=?",
                    (cid, sid, seg_type, sp.id),
                )
            project.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?, 'analyze', '', 'done')",
                (ch_id,),
            )

            if with_translation:
                translations = [
                    "Người kể chuyện mở đầu câu chuyện.",
                    '"Người kể chuyện đáp: Đã tìm thấy cấu hình."',
                    '"Mọi người reo hò!"',
                    '"Tránh đường!"',
                    '"Đợi tôi với!"',
                    "Đêm nay thật yên tĩnh.",
                ]
                project.save_generated(
                    ch_id,
                    TARGET,
                    {sp.id: tr for sp, tr in zip(saved_spans, translations, strict=True)},
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?, 'translate', ?, 'done')",
                    (ch_id, TARGET),
                )
    finally:
        project.close()
    return project_folder, vol_id, ch_id, f"character:{char_id}", f"character:{quiet_char_id}"


# ---------------------------------------------------------------------------
# Unit tests for web/i18n.py helpers & pluralization
# ---------------------------------------------------------------------------


def test_normalize_locale_and_context_isolation() -> None:
    assert normalize_locale(None) == "vi"
    assert normalize_locale("") == "vi"
    assert normalize_locale("vi") == "vi"
    assert normalize_locale("vi-VN") == "vi"
    assert normalize_locale("en") == "en"
    assert normalize_locale("EN-us") == "en"
    assert normalize_locale("en_GB") == "en"
    assert normalize_locale("fr-FR") == "vi"
    assert normalize_locale(123) == "vi"

    assert current_locale() == "vi"
    with locale_context("en") as resolved:
        assert resolved == "en"
        assert current_locale() == "en"
        with locale_context("vi") as inner:
            assert inner == "vi"
            assert current_locale() == "vi"
        assert current_locale() == "en"
    assert current_locale() == "vi"


def test_pluralization_and_domain_formatters() -> None:
    assert (
        t("Đã mở thư mục MP3 cục bộ ({count} tệp MP3).", locale="en", count=1)
        == "Opened local MP3 folder (1 MP3 file)."
    )
    assert (
        t("Đã mở thư mục MP3 cục bộ ({count} tệp MP3).", locale="en", count=3)
        == "Opened local MP3 folder (3 MP3 files)."
    )
    assert (
        t("Đã mở thư mục MP3 cục bộ ({count} tệp MP3).", locale="vi", count=3)
        == "Đã mở thư mục MP3 cục bộ (3 tệp MP3)."
    )
    assert (
        t("Có {count} đoạn thoại đang gắn SYS_NARRATOR.", locale="en", count=1)
        == "1 dialogue line is assigned to SYS_NARRATOR."
    )
    assert (
        t("Có {count} đoạn thoại đang gắn SYS_NARRATOR.", locale="en", count=4)
        == "4 dialogue lines are assigned to SYS_NARRATOR."
    )

    assert (
        localize_project_summary("1 tập · 1 chương · Audio đã ghi nhận 1/1 · Phiên bản 2", locale="en")
        == "1 volume · 1 chapter · Recorded audio 1/1 · Run 2"
    )
    assert (
        localize_project_summary("2 tập · 10 chương · Audio đã ghi nhận 4/8 · Phiên bản 1", locale="en")
        == "2 volumes · 10 chapters · Recorded audio 4/8 · Run 1"
    )
    assert localize_project_summary("Mở dự án để xem tiến độ", locale="en") == "Open project to view progress"

    # Pipeline callback logs keep chapter title verbatim even when it looks like a UI string.
    assert (
        localize_pipeline_log("1/2 · Chương 1: Người kể chuyện · Tạo MP3", locale="en")
        == "1/2 · Chương 1: Người kể chuyện · Synthesize MP3"
    )
    assert (
        localize_pipeline_log("Đang ghép 3 chương thành sach-noi.mp3…", locale="en")
        == "Merging 3 chapters into sach-noi.mp3…"
    )
    assert (
        localize_tts_install_reason(
            "Bộ đọc VieNeu v3 Turbo (CPU) đã cài đặt đầy đủ và sẵn sàng hoạt động.",
            locale="en",
        )
        == "VieNeu v3 Turbo (CPU) is fully installed and ready."
    )


# ---------------------------------------------------------------------------
# HTTP localization: legacy default, headers, status, settings, probes, TTS install
# ---------------------------------------------------------------------------


def test_http_status_settings_and_headers_vi_default_and_en(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    machine = _FakeMachine()
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _cmd: None,
    )
    server = WebServer(svc, port=0)
    thread = _start_server(server)
    try:
        # 1) Legacy client with no X-Studio-Locale gets vi by default
        st_legacy, hdr_legacy, body_legacy = _http_json(server, "GET", "/api/status")
        assert st_legacy == 200
        assert hdr_legacy["content-language"] == "vi"
        assert hdr_legacy["vary"] == LOCALE_HEADER
        assert body_legacy["readiness"]["summary"].startswith("Cần thiết lập:")
        assert body_legacy["readiness"]["components"][0]["state_label"] == "Còn thiếu"

        # 2) Explicit unsupported locale safely falls back to vi
        st_fallback, hdr_fallback, body_fallback = _http_json(
            server, "GET", "/api/status", locale="de-DE"
        )
        assert st_fallback == 200
        assert hdr_fallback["content-language"] == "vi"
        assert body_fallback == body_legacy

        # 3) Explicit en locale returns English structured status with identical schema/codes
        st_en, hdr_en, body_en = _http_json(server, "GET", "/api/status", locale="en")
        assert st_en == 200
        assert hdr_en["content-language"] == "en"
        assert hdr_en["vary"] == LOCALE_HEADER
        assert body_en["readiness"]["all_configured"] is False
        assert body_en["readiness"]["tts_engine"] == body_legacy["readiness"]["tts_engine"]
        assert body_en["readiness"]["summary"].startswith("Setup needed:")
        assert not _VN_DIACRITIC_RE.search(body_en["readiness"]["summary"])
        assert not _VN_DIACRITIC_RE.search(body_en["readiness"]["setup_note"])
        assert body_en["readiness"]["primary_missing_section"] == "AI connection"
        for comp in body_en["readiness"]["components"]:
            assert comp["state"] == "missing"
            assert comp["state_label"] == "Missing"
            assert not _VN_DIACRITIC_RE.search(comp["name"])
            assert not _VN_DIACRITIC_RE.search(comp["detail"])
            assert not _VN_DIACRITIC_RE.search(comp["action_hint"])
            assert not _VN_DIACRITIC_RE.search(comp["settings_section"])

        # 4) /api/settings in en: guidance, ffmpeg, readiness, tts.installs all English
        st_set, hdr_set, settings_en = _http_json(server, "GET", "/api/settings", locale="en-US")
        assert st_set == 200
        assert hdr_set["content-language"] == "en"
        assert hdr_set["vary"] == LOCALE_HEADER
        for eng in ("vieneu", "omnivoice", "kokoro"):
            guidance_text = settings_en["tts"]["guidance"][eng]
            assert guidance_text
            assert not _VN_DIACRITIC_RE.search(guidance_text)
            install_info = settings_en["tts"]["installs"][eng]
            assert install_info["engine"] == eng
            assert not _VN_DIACRITIC_RE.search(install_info["message"])
        assert settings_en["ffmpeg"]["state_label"] == "Missing"
        assert settings_en["ffmpeg"]["install_command"] == "winget install Gyan.FFmpeg"
        assert not _VN_DIACRITIC_RE.search(settings_en["ffmpeg"]["detail"])
        assert not _VN_DIACRITIC_RE.search(settings_en["ffmpeg"]["action_hint"])

        # 5) POST /api/settings/probe/ffmpeg in en
        st_ff, hdr_ff, ff_en = _http_json(
            server, "POST", "/api/settings/probe/ffmpeg", body={}, locale="en", csrf=True
        )
        assert st_ff == 200
        assert hdr_ff["content-language"] == "en"
        assert not _VN_DIACRITIC_RE.search(ff_en["message"])
        assert "FFmpeg" in ff_en["message"]

        # 6) POST /api/settings/detect-bundle on an empty folder returns English not-found message
        empty_folder = tmp_path / "empty-bundle"
        empty_folder.mkdir()
        st_det, hdr_det, det_en = _http_json(
            server,
            "POST",
            "/api/settings/detect-bundle",
            body={"folder": str(empty_folder), "preferred_engine": "vieneu"},
            locale="en",
            csrf=True,
        )
        assert st_det == 200
        assert hdr_det["content-language"] == "en"
        assert det_en["found"] is False
        assert "No compatible voice bundle" in det_en["message"]
        assert not _VN_DIACRITIC_RE.search(det_en["message"])
    finally:
        _stop_server(server, thread)


def test_http_4xx_errors_setup_consent_uncertain_and_pause_in_en_and_vi(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    project_id, _vol_id, ch_id, _char_role, _quiet_role = _create_rich_project(
        lib_dir,
        with_translation=False,
    )

    # First server: missing AI/TTS/FFmpeg setup
    svc_missing = WebService(
        lib_dir,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _cmd: None,
    )
    server_missing = WebServer(svc_missing, port=0)
    thread_missing = _start_server(server_missing)
    try:
        # 404 unknown route
        st, hdr, err = _http_json(server_missing, "GET", "/api/does-not-exist", locale="en")
        assert st == 404
        assert hdr["content-language"] == "en"
        assert hdr["vary"] == LOCALE_HEADER
        assert err["code"] == "not_found"
        assert err["error"] == "Endpoint not found."

        # 405 unsupported method
        st, hdr, err = _http_json(server_missing, "PUT", "/api/status", locale="en")
        assert st == 405
        assert hdr["content-language"] == "en"
        assert err["code"] == "method_not_allowed"
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # 403 missing CSRF token
        st, hdr, err = _http_json(server_missing, "POST", "/api/settings", body={}, locale="en", csrf=False)
        assert st == 403
        assert hdr["content-language"] == "en"
        assert err["code"] == "invalid_csrf_token"
        assert "CSRF" in err["error"]
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # 400 invalid JSON
        st, hdr, err = _http_json(
            server_missing, "POST", "/api/settings", body=b"{not-json", locale="en", csrf=True
        )
        assert st == 400
        assert hdr["content-language"] == "en"
        assert err["code"] == "invalid_json"
        assert err["error"] == "Invalid JSON payload."

        # 400 settings validation error
        st, hdr, err = _http_json(
            server_missing,
            "POST",
            "/api/settings",
            body={"scope": "global", "ai": {"chapter_concurrency": 99}},
            locale="en",
            csrf=True,
        )
        assert st == 400
        assert hdr["content-language"] == "en"
        assert err["code"] == "invalid_settings"
        assert "1 and 8" in err["error"]
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # 400 bad volume ID
        st, hdr, err = _http_json(
            server_missing, "GET", f"/api/projects/{project_id}?volume_id=abc", locale="en"
        )
        assert st == 400
        assert err["code"] == "invalid_volume"
        assert err["error"] == "Invalid volume ID."

        # 422 missing setup blocker when trying to run translate without AI
        st, hdr, err = _http_json(
            server_missing,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate"},
            locale="en",
            csrf=True,
        )
        assert st == 422
        assert hdr["content-language"] == "en"
        assert err["code"] == "missing_ai_config"
        assert err["details"]["settings_tab"] == "ai"
        assert not _VN_DIACRITIC_RE.search(err["error"])
        assert not _VN_DIACRITIC_RE.search(err["details"]["readiness"]["summary"])

        # Same call in default (vi) returns Vietnamese
        st_vi, hdr_vi, err_vi = _http_json(
            server_missing,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate"},
            csrf=True,
        )
        assert st_vi == 422
        assert hdr_vi["content-language"] == "vi"
        assert err_vi["code"] == "missing_ai_config"
        assert "Cài đặt" in err_vi["error"]

        # 409 pause when no job running
        st, hdr, err = _http_json(
            server_missing,
            "POST",
            f"/api/projects/{project_id}/pause",
            body={},
            locale="en",
            csrf=True,
        )
        assert st == 409
        assert hdr["content-language"] == "en"
        assert err["code"] == "not_running"
        assert err["error"] == "This project has no active background job."
    finally:
        _stop_server(server_missing, thread_missing)

    # Second server: configured AI/TTS/FFmpeg, testing consent, uncertain retry, and pause
    machine = _make_ready_machine(tmp_path)
    started_evt = threading.Event()
    release_evt = threading.Event()

    def _blocking_translate(
        project: Project,
        chat: Any,
        emit: Any,
        is_paused: Any,
        **_kwargs: Any,
    ) -> None:
        emit("1/1 · Chương 1: Người kể chuyện và Đám đông · Tạo MP3")
        started_evt.set()
        while not is_paused() and not release_evt.is_set():
            time.sleep(0.02)
        if is_paused():
            raise PausedError("")

    svc_ready = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda cmd: "C:/ffmpeg/bin/ffmpeg.exe" if cmd == "ffmpeg" else None,
        get_secret_fn=lambda _url: "test-key",
        translate_fn=_blocking_translate,
    )
    server_ready = WebServer(svc_ready, port=0)
    thread_ready = _start_server(server_ready)
    try:
        # 409 consent_required in English (preserves endpoint & model verbatim)
        st, hdr, err = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate"},
            locale="en",
            csrf=True,
        )
        assert st == 409
        assert hdr["content-language"] == "en"
        assert err["code"] == "consent_required"
        assert "http://127.0.0.1:19090/v1" in err["error"]
        assert err["details"]["endpoint"] == "http://127.0.0.1:19090/v1"
        assert err["details"]["model"] == "fixture-model"
        assert not _VN_DIACRITIC_RE.search(err["error"])
        assert not _VN_DIACRITIC_RE.search(err["details"]["data_notice"])
        assert not _VN_DIACRITIC_RE.search(err["details"]["cost_notice"])

        # 409 endpoint_mismatch on consent with wrong URL
        st, hdr, err = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/consent",
            body={"endpoint": "https://wrong.example.com/v1"},
            locale="en",
            csrf=True,
        )
        assert st == 409
        assert err["code"] == "endpoint_mismatch"
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # Grant consent
        st, hdr, detail_en = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/consent",
            body={"endpoint": "http://127.0.0.1:19090/v1"},
            locale="en",
            csrf=True,
        )
        assert st == 200
        assert detail_en["consent"]["granted"] is True

        # Insert an uncertain work row to verify uncertain_confirmation_required & invalid_retry_token
        proj = Project(lib_dir / project_id, create=False)
        try:
            proj.db.execute(
                "INSERT INTO work(chapter, kind, version, unit, state, fingerprint) VALUES (?, 'translate', ?, 0, 'uncertain', 'fp1')",
                (ch_id, TARGET),
            )
            proj.db.commit()
        finally:
            proj.close()

        st, hdr, err = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate"},
            locale="en",
            csrf=True,
        )
        assert st == 409
        assert hdr["content-language"] == "en"
        assert err["code"] == "uncertain_confirmation_required"
        assert "retry_token" in err["details"]
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # Bad retry_token -> 409 invalid_retry_token in English
        st, hdr, err = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate", "retry_token": "bogus-token"},
            locale="en",
            csrf=True,
        )
        assert st == 409
        assert err["code"] == "invalid_retry_token"
        assert not _VN_DIACRITIC_RE.search(err["error"])

        # Clear uncertain row, start job, pause it, and verify BOTH en and vi views of the same job!
        proj = Project(lib_dir / project_id, create=False)
        try:
            proj.db.execute("DELETE FROM work WHERE state='uncertain'")
            proj.db.commit()
        finally:
            proj.close()

        st, hdr, started = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "translate"},
            locale="en",
            csrf=True,
        )
        assert st == 202
        assert hdr["content-language"] == "en"
        assert started["status"] == "started"
        assert started_evt.wait(timeout=5.0)

        # Pause in English
        st, hdr, paused_resp = _http_json(
            server_ready,
            "POST",
            f"/api/projects/{project_id}/pause",
            body={},
            locale="en",
            csrf=True,
        )
        assert st == 200
        assert hdr["content-language"] == "en"
        assert paused_resp["job"]["status"] in {"pausing", "paused"}

        # Wait until worker settles into paused state
        deadline = time.monotonic() + 5.0
        job_en: dict[str, Any] = {}
        while time.monotonic() < deadline:
            _, _, job_en = _http_json(server_ready, "GET", f"/api/projects/{project_id}/job", locale="en")
            if job_en["job"]["status"] == "paused":
                break
            time.sleep(0.03)
        assert job_en["job"]["status"] == "paused"
        assert "Paused" in job_en["job"]["message"]
        assert "Continue" in job_en["job"]["recovery_hint"]
        assert not _VN_DIACRITIC_RE.search(job_en["job"]["message"])
        assert not _VN_DIACRITIC_RE.search(job_en["job"]["recovery_hint"])
        en_log_messages = [entry["message"] for entry in job_en["job"]["recent_logs"]]
        assert any("Starting 2. Translate" in msg for msg in en_log_messages)
        # Chapter title inside pipeline log MUST remain verbatim!
        assert any("1/1 · Chương 1: Người kể chuyện và Đám đông · Synthesize MP3" == msg for msg in en_log_messages)

        # Polling the exact same job in Vietnamese (default) returns canonical Vietnamese!
        _, hdr_vi, job_vi = _http_json(server_ready, "GET", f"/api/projects/{project_id}/job")
        assert hdr_vi["content-language"] == "vi"
        assert job_vi["job"]["status"] == "paused"
        assert "tạm dừng" in job_vi["job"]["message"].lower()
        assert "Tiếp tục" in job_vi["job"]["recovery_hint"]
        vi_log_messages = [entry["message"] for entry in job_vi["job"]["recent_logs"]]
        assert any("Đang khởi chạy 2. Dịch" in msg for msg in vi_log_messages)
        assert any("1/1 · Chương 1: Người kể chuyện và Đám đông · Tạo MP3" == msg for msg in vi_log_messages)
    finally:
        release_evt.set()
        _stop_server(server_ready, thread_ready)


# ---------------------------------------------------------------------------
# Provenance & Verbatim Preservation Tests
# ---------------------------------------------------------------------------


def test_preserves_user_titles_names_text_and_voice_labels_verbatim(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    project_title = "Người kể chuyện: 1. Phân tích & Toàn bộ truyện"
    volume_title = "Tập đặc biệt: Còn thiếu"
    chapter_title = "Chương 1: Người kể chuyện và Đám đông"
    project_id, _vol_id, ch_id, char_role, quiet_role = _create_rich_project(
        lib_dir,
        project_title=project_title,
        volume_title=volume_title,
        chapter_title=chapter_title,
        with_translation=True,
    )

    machine = _make_ready_machine(tmp_path)
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda cmd: "C:/ffmpeg/bin/ffmpeg.exe" if cmd == "ffmpeg" else None,
    )

    # Populate voice catalog cache with Vietnamese voice labels and assign voices
    tts_cfg = resolve_tts_config(machine, lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""})
    identity = model_identity(tts_cfg)
    voices = [
        Voice(
            id="vie_minh_quang",
            label="Minh Quang (Người kể chuyện)",
            language="vi",
            description="Giọng nam miền Bắc",
            sample_text="Xin chào, đây là giọng mẫu.",
        ),
        Voice(
            id="vie_lan_anh",
            label="Lan Anh (Vai phụ nữ)",
            language="vi",
            description="Giọng nữ miền Nam",
            sample_text="Xin chào mọi người.",
        ),
    ]
    save_cached_voices(svc.voice_cache_path, tts_cfg, TARGET, voices)

    proj = Project(lib_dir / project_id, create=False)
    try:
        proj.set_voice(TARGET, "narrator", identity, "vie_minh_quang", False)
        proj.set_voice(TARGET, char_role, identity, "vie_lan_anh", True)
    finally:
        proj.close()

    minimal_wav = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
    controller = WebStudioController(
        svc,
        synthesize_preview_fn=lambda _cfg, _vid, _lang, _txt: (minimal_wav, "audio/wav"),
    )
    server = WebServer(svc, port=0, studio_controller=controller)
    thread = _start_server(server)
    try:
        # 1) GET /api/projects
        st, hdr, proj_list = _http_json(server, "GET", "/api/projects", locale="en")
        assert st == 200
        assert hdr["content-language"] == "en"
        item = proj_list["projects"][0]
        assert item["title"] == project_title
        assert item["summary"] == "1 volume · 1 chapter · Recorded audio 0/1 · Run 1"

        # 2) GET /api/projects/{id}
        st, hdr, detail = _http_json(server, "GET", f"/api/projects/{project_id}", locale="en")
        assert st == 200
        assert detail["title"] == project_title
        assert detail["volumes"][0]["title"] == volume_title
        assert detail["chapters"][0]["title"] == chapter_title
        assert detail["chapters"][0]["volume_title"] == volume_title
        assert detail["merged_audio"]["scope_label"] == "Entire book"
        assert detail["source_language_label"] == "English"
        assert detail["target_language_label"] == "Vietnamese"
        assert [p["label"] for p in detail["phases"]] == [
            "1. Analyze",
            "2. Translate",
            "3. Assign voices",
            "4. Synthesize audio",
            "5. Merge audio",
        ]

        # 3) GET /api/projects/{id}/chapters/{cid}/reader
        st, hdr, reader = _http_json(
            server, "GET", f"/api/projects/{project_id}/chapters/{ch_id}/reader", locale="en"
        )
        assert st == 200
        assert reader["chapter_title"] == chapter_title
        cards_by_role = {card["role"]: card for card in reader["cards"]}
        # System roles ARE localized
        assert cards_by_role["narrator"]["speaker_label"] == "Narrator"
        assert cards_by_role["crowd"]["speaker_label"] == "Crowd"
        assert cards_by_role["extra_male"]["speaker_label"] == "Male extra"
        assert cards_by_role["extra_female"]["speaker_label"] == "Female extra"
        # User-defined character named 'Người kể chuyện' MUST remain verbatim!
        assert cards_by_role[char_role]["speaker_label"] == "Người kể chuyện"
        assert cards_by_role[char_role]["voice_trait"] == "Giọng trầm ấm"
        assert cards_by_role[char_role]["text"] == '"Người kể chuyện đáp: Đã tìm thấy cấu hình."'
        # Inner thought with empty DB traits gets localized UI default
        assert cards_by_role[quiet_role]["speaker_label"] == "Linh"
        assert cards_by_role[quiet_role]["voice_trait"] == "Inner monologue"
        assert cards_by_role[quiet_role]["text"] == "Đêm nay thật yên tĩnh."

        # 4) GET /api/projects/{id}/chapters/{cid}/translation-compare
        st, hdr, cmp_data = _http_json(
            server,
            "GET",
            f"/api/projects/{project_id}/chapters/{ch_id}/translation-compare",
            locale="en",
        )
        assert st == 200
        assert cmp_data["chapter_title"] == chapter_title
        assert cmp_data["source_language_label"] == "English"
        assert cmp_data["target_language_label"] == "Vietnamese"
        rows_by_role = {row["role"]: row for row in cmp_data["rows"]}
        assert rows_by_role["narrator"]["speaker_label"] == "Narrator"
        assert rows_by_role[char_role]["speaker_label"] == "Người kể chuyện"
        assert rows_by_role[char_role]["source_text"] == '"Người kể chuyện nói: 1. Phân tích xong chưa?"'
        assert rows_by_role[char_role]["translated_text"] == '"Người kể chuyện đáp: Đã tìm thấy cấu hình."'

        # 5) GET /api/projects/{id}/voices
        st, hdr, voices_en = _http_json(server, "GET", f"/api/projects/{project_id}/voices", locale="en")
        assert st == 200
        roles_by_key = {r["role"]: r for r in voices_en["roles"]}
        assert roles_by_key["narrator"]["label"] == "Narrator"
        assert roles_by_key["crowd"]["label"] == "Crowd"
        assert roles_by_key["extra_male"]["label"] == "Male extra"
        assert roles_by_key["extra_female"]["label"] == "Female extra"
        # Character named 'Người kể chuyện' MUST NOT be translated in voice casting list!
        assert roles_by_key[char_role]["label"] == "Người kể chuyện"
        assert roles_by_key[char_role]["traits"] == "Giọng trầm ấm"
        # Voice catalog labels & sample texts MUST remain verbatim!
        assert roles_by_key["narrator"]["voice_label"] == "Minh Quang (Người kể chuyện)"
        assert roles_by_key[char_role]["voice_label"] == "Lan Anh (Vai phụ nữ)"
        assert voices_en["catalog_voices"][0]["label"] == "Minh Quang (Người kể chuyện)"
        assert voices_en["catalog_voices"][0]["description"] == "Giọng nam miền Bắc"
        # Unassigned role preview_reason IS localized
        assert roles_by_key["crowd"]["preview_reason"] == "No voice has been assigned to this role yet."

        # 6) POST /api/projects/{id}/voices/preview: system narrator vs character named 'Người kể chuyện'
        st, _, prev_narr = _http_json(
            server,
            "POST",
            f"/api/projects/{project_id}/voices/preview",
            body={"role": "narrator", "expected_run_number": 1},
            locale="en",
            csrf=True,
        )
        assert st == 200
        assert prev_narr["role_label"] == "Narrator"
        assert prev_narr["voice_label"] == "Minh Quang (Người kể chuyện)"

        st, _, prev_char = _http_json(
            server,
            "POST",
            f"/api/projects/{project_id}/voices/preview",
            body={"role": char_role, "expected_run_number": 1},
            locale="en",
            csrf=True,
        )
        assert st == 200
        assert prev_char["role_label"] == "Người kể chuyện"
        assert prev_char["voice_label"] == "Lan Anh (Vai phụ nữ)"

        # 7) DELETE /api/projects/{id} keeps verbatim title in English confirmation message
        st, hdr, deleted = _http_json(
            server,
            "DELETE",
            f"/api/projects/{quote(project_id, safe='')}",
            locale="en",
            csrf=True,
        )
        assert st == 200
        assert hdr["content-language"] == "en"
        assert deleted["title"] == project_title
        assert deleted["message"] == f'Permanently deleted project "{project_title}" from the library.'
    finally:
        _stop_server(server, thread)


# ---------------------------------------------------------------------------
# Concurrent multi-client thread-safety (simultaneous vi & en requests)
# ---------------------------------------------------------------------------


def test_concurrent_vi_and_en_clients_have_zero_locale_crosstalk(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    project_id, _vol_id, _ch_id, _char_role, _quiet_role = _create_rich_project(
        lib_dir,
        with_translation=True,
        with_dialogue_narrator_issue=True,
    )

    install_started = threading.Event()
    install_release = threading.Event()

    def _fake_describe(engine: str, **_kwargs: Any) -> dict[str, Any]:
        return {
            "available": True,
            "needed": True,
            "reason": f"Chưa có mô hình trên máy cho {engine} (CPU): thiếu thư mục mô hình VieNeu v3 Turbo.",
            "estimated_bytes": 1024,
        }

    def _fake_install(
        engine: str,
        /,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Any,
        cancelled: Any,
    ) -> dict[str, str]:
        progress("downloading", 512, 1024)
        install_started.set()
        install_release.wait(timeout=5.0)
        raise UncertainError("stop")

    svc = WebService(
        lib_dir,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda _cmd: None,
        tts_describe_install_fn=_fake_describe,
        tts_install_fn=_fake_install,
    )
    server = WebServer(svc, port=0)
    thread = _start_server(server)
    try:
        # Start a background TTS install so concurrent clients also poll a live background job
        st, _, _ = _http_json(
            server,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu", "device": "cpu"},
            locale="vi",
            csrf=True,
        )
        assert st == 202
        assert install_started.wait(timeout=5.0)

        def _worker(idx: int) -> None:
            want_en = idx % 2 == 0
            req_locale = "en" if want_en else ("vi" if idx % 4 == 1 else None)
            expected_lang = "en" if want_en else "vi"

            # 1) /api/status
            st1, h1, b1 = _http_json(server, "GET", "/api/status", locale=req_locale)
            assert st1 == 200
            assert h1["content-language"] == expected_lang
            assert h1["vary"] == LOCALE_HEADER
            if want_en:
                assert b1["readiness"]["summary"].startswith("Setup needed:")
            else:
                assert b1["readiness"]["summary"].startswith("Cần thiết lập:")

            # 2) /api/projects/{id} (includes phase labels + dialogue blocker)
            st2, h2, b2 = _http_json(server, "GET", f"/api/projects/{project_id}", locale=req_locale)
            assert st2 == 200
            assert h2["content-language"] == expected_lang
            if want_en:
                assert b2["phases"][0]["label"] == "1. Analyze"
                assert "dialogue line" in b2["phases"][0]["blockers"][0]["message"]
            else:
                assert b2["phases"][0]["label"] == "1. Phân tích"
                assert "đoạn thoại" in b2["phases"][0]["blockers"][0]["message"]

            # 3) /api/tts/install (polling active background install job simultaneously)
            st3, h3, b3 = _http_json(server, "GET", "/api/tts/install?engine=vieneu", locale=req_locale)
            assert st3 == 200
            assert h3["content-language"] == expected_lang
            assert b3["state"] == "installing"
            if want_en:
                assert b3["message"] == "Downloading local voice engine model files…"
            else:
                assert b3["message"] == "Đang tải tệp mô hình bộ đọc cục bộ…"

            # 4) 404 error endpoint
            st4, h4, b4 = _http_json(server, "GET", "/api/nope", locale=req_locale)
            assert st4 == 404
            assert h4["content-language"] == expected_lang
            assert b4["error"] == ("Endpoint not found." if want_en else "Đường dẫn không tồn tại.")

        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = [pool.submit(_worker, i) for i in range(36)]
            for fut in futures:
                fut.result()
    finally:
        install_release.set()
        _stop_server(server, thread)


def test_legacy_non_vi_target_blocked_and_technical_diagnostics_preserved(tmp_path: Path) -> None:
    lib_dir = tmp_path / "library"
    project_id, _vol_id, ch_id, _char_role, _quiet_role = _create_rich_project(
        lib_dir,
        project_folder="bo-legacy-en",
        with_translation=True,
    )
    # Set legacy unsupported target language to verify pipeline contract rejects unsupported editions
    proj = Project(lib_dir / project_id, create=False)
    try:
        proj.set_setting("target_language", "sv")
    finally:
        proj.close()

    class _FailingChat:
        def probe(self) -> None:
            raise ChatError("HTTP 502 upstream gateway timeout")

    def _fake_tts_probe(_cfg: object, **_kw: object) -> dict[str, Any]:
        return {
            "ok": True,
            "verified": True,
            "voice_count": 1,
            "sample_voice_label": "Minh Quang (vi)",
            "message": t(
                "Bộ đọc {engine} hoạt động tốt ({count} giọng). Mẫu thử: {sample_label}.",
                engine="kokoro",
                count=1,
                sample_label="Minh Quang (vi)",
            ),
        }

    machine = _make_ready_machine(tmp_path)
    opened_paths: list[Path] = []
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _eng: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda cmd: "C:/ffmpeg/bin/ffmpeg.exe" if cmd == "ffmpeg" else None,
        get_secret_fn=lambda _url: "secret-token",
        chat_factory=lambda _cfg, _key, _usage: _FailingChat(),  # type: ignore[arg-type,return-value]
        tts_probe_fn=_fake_tts_probe,
        folder_opener=lambda p: opened_paths.append(p),
    )
    server = WebServer(svc, port=0)
    thread = _start_server(server)
    try:
        # 1) Legacy unsupported target language: UI locale 'en' does NOT enable unsupported pipeline!
        st, hdr, detail = _http_json(server, "GET", f"/api/projects/{project_id}", locale="en")
        assert st == 200
        assert hdr["content-language"] == "en"
        assert detail["supports_pipeline"] is False
        assert detail["target_language"] == "sv"
        assert detail["target_language_label"] == "Swedish"
        assert detail["phases"][0]["blockers"][0]["code"] == "unsupported_language"
        assert "'sv'" in detail["phases"][0]["blockers"][0]["message"]
        assert "not supported by Web Studio yet" in detail["phases"][0]["blockers"][0]["message"]

        st_run, _, run_err = _http_json(
            server,
            "POST",
            f"/api/projects/{project_id}/run",
            body={"mode": "single", "phase": "analyze"},
            locale="en",
            csrf=True,
        )
        assert st_run == 400
        assert run_err["code"] == "unsupported_language"
        assert "'sv'" in run_err["error"]
        assert "not supported by Web Studio yet" in run_err["error"]

        # 2) AI probe preserves technical upstream error verbatim inside English context
        st_ai, hdr_ai, ai_err = _http_json(
            server,
            "POST",
            "/api/settings/probe/ai",
            body={"base_url": "http://127.0.0.1:19090/v1", "model": "fixture-model"},
            locale="en",
            csrf=True,
        )
        assert st_ai == 502
        assert hdr_ai["content-language"] == "en"
        assert ai_err["code"] == "ai_probe_failed"
        assert ai_err["error"] == "AI connection test failed: HTTP 502 upstream gateway timeout"

        # 3) TTS probe returns singular English count and verbatim voice label
        st_tts, hdr_tts, tts_ok = _http_json(
            server,
            "POST",
            "/api/settings/probe/tts",
            body={
                "engine": "kokoro",
                "python": sys.executable,
                "model": str(tmp_path / "kokoro-model"),
                "device": "cpu",
            },
            locale="en",
            csrf=True,
        )
        assert st_tts == 200
        assert hdr_tts["content-language"] == "en"
        assert tts_ok["sample_voice_label"] == "Minh Quang (vi)"
        assert tts_ok["message"] == "Voice engine kokoro is working (1 voice). Sample: Minh Quang (vi)."

        # 4) Open audio folder pluralization in English (1 file vs 2 files)
        proj = Project(lib_dir / project_id, create=False)
        try:
            proj.set_setting("target_language", TARGET)
            mp3_path = proj.audio_path(ch_id, TARGET)
            mp3_path.parent.mkdir(parents=True, exist_ok=True)
            mp3_path.write_bytes(b"ID3" + b"\x00" * 32)
        finally:
            proj.close()

        st_open1, _, open1 = _http_json(
            server,
            "POST",
            f"/api/projects/{project_id}/audio/open-folder",
            body={"expected_run_number": 1},
            locale="en",
            csrf=True,
        )
        assert st_open1 == 200
        assert open1["message"] == "Opened local MP3 folder (1 MP3 file)."

        (mp3_path.parent / "extra.mp3").write_bytes(b"ID3" + b"\x00" * 32)
        st_open2, _, open2 = _http_json(
            server,
            "POST",
            f"/api/projects/{project_id}/audio/open-folder",
            body={"expected_run_number": 1},
            locale="en",
            csrf=True,
        )
        assert st_open2 == 200
        assert open2["message"] == "Opened local MP3 folder (2 MP3 files)."
        assert len(opened_paths) == 2
    finally:
        _stop_server(server, thread)


def test_all_14_canonical_edition_labels_and_native_preview_samples() -> None:
    """All 14 canonical editions have friendly VI/EN labels and distinct native-language preview samples."""
    from story_audiobook.projects.editions import CANONICAL_EDITION_LANGUAGES
    from story_audiobook.web.i18n import language_label
    from story_audiobook.web.studio import (
        _PREVIEW_SAMPLE_TEXT_BY_LANG,  # pyright: ignore[reportPrivateUsage]
        _preview_sample_text_for_language,  # pyright: ignore[reportPrivateUsage]
    )

    expected_order = (
        "vi",
        "en",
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
    assert CANONICAL_EDITION_LANGUAGES == expected_order

    en_sample = _preview_sample_text_for_language("en")
    seen_samples: set[str] = set()
    for code in expected_order:
        vi_lbl = language_label(code, locale="vi")
        en_lbl = language_label(code, locale="en")
        assert vi_lbl and vi_lbl != code
        assert en_lbl and en_lbl != code
        assert code in _PREVIEW_SAMPLE_TEXT_BY_LANG
        sample = _preview_sample_text_for_language(code)
        assert sample.strip()
        if code != "en":
            assert sample != en_sample
        seen_samples.add(sample)
    assert len(seen_samples) == len(expected_order)

    # Alias and BCP-47 variant normalization for both labels and preview samples
    assert language_label("pt-BR", locale="vi") == "Tiếng Bồ Đào Nha"
    assert language_label("pt_BR", locale="en") == "Portuguese"
    assert language_label("cmn", locale="en") == "Chinese"
    assert _preview_sample_text_for_language("cmn") == _preview_sample_text_for_language("zh")
    assert _preview_sample_text_for_language("ja-JP") == _preview_sample_text_for_language("ja")
    assert _preview_sample_text_for_language("ko-KR") == _preview_sample_text_for_language("ko")

    # Generic source languages beyond the 14 canonical outputs get friendly labels or safe passthrough
    assert language_label("ar", locale="vi") == "Tiếng Ả Rập"
    assert language_label("ar", locale="en") == "Arabic"
    assert language_label("uk", locale="en") == "Ukrainian"
    assert language_label("pl", locale="en") == "Polish"
    assert language_label("fi", locale="en") == "fi"
