"""Isolated real-browser fixture tests for the multilingual Studio frontend contract."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, urlparse

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, list_espeak_voices, model_identity
from story_audiobook.web import WebService, create_server
from story_audiobook.web.config import WEB_SETTINGS_FILENAME, JsonMachineSettings
from story_audiobook.web.middleware import CSP
from story_audiobook.web.routers.static import STATIC_ASSETS
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    build_silent_mp3_bytes,
    require_browser_prereqs,
    run_node_cdp_script,
    running_web_server,
)

_STATIC_ASSETS: dict[str, str] = dict(STATIC_ASSETS)
_CSP: str = CSP


class _MultilingualFixtureState:
    def __init__(self) -> None:
        self.csrf_token = "fixture-csrf-token"
        self.mp3_bytes = build_silent_mp3_bytes(40)
        self.active_language = "en"
        self.source_language = ""
        self.source_confirmed = False
        self.purposes: dict[str, str] = {"vi": "personal", "en": "personal", "zh": "personal"}
        self.tts_overrides: dict[str, str] = {"vi": "", "en": "", "zh": ""}
        self.rights_verified: dict[str, bool] = {"vi": True, "en": False, "zh": False}
        self.reader_revisions: dict[str, str] = {"en": "rev-en-1", "zh": "rev-zh-1", "vi": "rev-vi-1"}
        self.zh_edited_101 = False
        self.zh_text_101 = "你好，朋友。"
        self.zh_review_102 = True
        self.zh_text_102 = "我手动修改的句子。"
        self.zh_must_rebuild = False
        self.zh_single_voice_applied = False
        self.consent_granted: dict[str, bool] = {"en": True, "zh": False, "vi": True}
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def _edition_payload(self, lang: str) -> dict[str, Any]:
        src = self.source_language
        src_base = src.lower().split("-")[0] if src else ""
        mode = "original" if (self.source_confirmed and src_base == lang) else "translate"
        purpose = self.purposes.get(lang, "personal")
        override = self.tts_overrides.get(lang, "")
        eff_engine = override or ("vieneu" if lang == "vi" else "kokoro")
        choices_for_lang = (
            ["vieneu", "omnivoice"]
            if lang == "vi"
            else (["kokoro", "espeak", "supertonic", "omnivoice"] if lang == "en" else ["kokoro", "espeak", "omnivoice"])
        )
        tts_engine_choices = [
            {
                "id": eng,
                "engine": eng,
                "configured": True,
                "verified": eng in {"vieneu", "supertonic"},
                "compatible": True,
                "has_catalog_voices": True,
                "selected": eng == eff_engine,
                "is_override": eng == override,
                "commercial_supported": eng in {"vieneu", "supertonic"},
            }
            for eng in choices_for_lang
        ]
        commercial_ok = self.rights_verified.get(lang, False) or (lang == "en" and eff_engine == "supertonic")
        edition: dict[str, Any] = {
            "language": lang,
            "purpose": purpose,
            "source_language": src,
            "source_confirmed": self.source_confirmed,
            "mode": mode,
            "available_languages": ["vi", "en", "zh"],
            "tts_engine": eff_engine,
            "tts_engine_override": override,
            "tts_engine_choices": tts_engine_choices,
            "tts_compatible": True,
            "commercial_ready": commercial_ok if purpose == "commercial" else True,
            "rights_state": (
                "personal"
                if purpose != "commercial"
                else ("verified" if commercial_ok else "unverified")
            ),
            "rights_message": (
                ""
                if (purpose != "commercial" or commercial_ok)
                else "Kokoro voices are unverified for commercial sale. Pick a verified commercial voice or switch to Personal."
            ),
            "must_rebuild": self.zh_must_rebuild if lang == "zh" else False,
        }
        if lang == "zh" and self.zh_must_rebuild:
            edition["previous_export"] = {
                "url": "/api/projects/ml-demo/audio/merged?language=zh&previous=1",
                "download_url": "/api/projects/ml-demo/audio/merged?language=zh&previous=1&download=1",
                "filename": "ml-demo-zh-previous.mp3",
                "scope": "1",
                "scope_label": "Tập 1",
                "language": "zh",
                "audio_revision": "zh-prev-1",
                "commercial_eligible": False,
                "commercial_reason": "Bản xuất trước chưa xác minh quyền thương mại nên không thể tải ở chế độ Để bán.",
            }
        return edition

    def detail_payload(self, lang: str | None = None) -> dict[str, Any]:
        use_lang = lang or self.active_language
        ed = self._edition_payload(use_lang)
        zh_stale = use_lang == "zh" and self.zh_must_rebuild
        return {
            "id": "ml-demo",
            "title": "Multilingual Story",
            "active_run_number": 1,
            "selected_volume_id": 1,
            "scope_revision": f"scope-{use_lang}-{'stale' if zh_stale else 'fresh'}",
            "supports_pipeline": True,
            "edition": ed,
            "volumes": [{"id": 1, "title": "Book One"}],
            "chapters": [
                {
                    "id": 1,
                    "volume_id": 1,
                    "index": 1,
                    "title": "Chapter 1",
                    "included": True,
                    "has_text": True,
                    "word_count": 120,
                    "duration_ms": 3000,
                    "translation_state": "complete",
                    "translated_count": 2,
                    "total_span_count": 2,
                    "audio_ready": not zh_stale,
                    "audio_stale": zh_stale,
                    "must_rebuild": zh_stale,
                    "needs_review": use_lang == "zh" and self.zh_review_102,
                    "review_count": 1 if (use_lang == "zh" and self.zh_review_102) else 0,
                    "audio_url": f"/api/projects/ml-demo/chapters/1/audio?language={use_lang}",
                    "download_url": f"/api/projects/ml-demo/chapters/1/audio?language={use_lang}&download=1",
                    "timeline_url": f"/api/projects/ml-demo/chapters/1/timeline?language={use_lang}",
                    "audio_revision": f"ch1-{use_lang}-1",
                }
            ],
            "merged_audio": {
                "available": not zh_stale,
                "stale": zh_stale,
                "scope_label": "Tập 1",
                "filename": f"ml-demo-{use_lang}.mp3",
                "audio_revision": f"merged-{use_lang}-1",
                "stream_url": f"/api/projects/ml-demo/audio/merged?language={use_lang}",
                "download_url": f"/api/projects/ml-demo/audio/merged?language={use_lang}&download=1",
                "timeline_url": None,
            },
            "phases": [
                {"id": "analyze", "index": 1, "label": "Phân tích", "state": "done", "done_units": 1, "total_units": 1, "can_run": False, "blockers": []},
                {"id": "translate", "index": 2, "label": "Dịch", "state": "done", "done_units": 1, "total_units": 1, "can_run": False, "blockers": []},
                {"id": "assign_voices", "index": 3, "label": "Gán giọng", "state": "done", "done_units": 2, "total_units": 2, "can_run": False, "blockers": []},
                {
                    "id": "synthesize_audio",
                    "index": 4,
                    "label": "Tạo audio",
                    "state": "pending" if zh_stale else "done",
                    "done_units": 0 if zh_stale else 1,
                    "total_units": 1,
                    "can_run": True if zh_stale else False,
                    "blockers": [],
                },
                {
                    "id": "merge_export",
                    "index": 5,
                    "label": "Ghép audio",
                    "state": "pending" if zh_stale else "done",
                    "done_units": 0 if zh_stale else 1,
                    "total_units": 1,
                    "can_run": True if zh_stale else False,
                    "blockers": [],
                },
            ],
            "next_phase": "synthesize_audio" if zh_stale else None,
            "consent": {
                "required": True,
                "granted": self.consent_granted.get(use_lang, False),
                "endpoint": "http://127.0.0.1:18080/v1",
                "model": "test-llm",
            },
            "job": {"active": False, "status": "idle"},
        }

    def reader_payload(self, lang: str) -> dict[str, Any]:
        ed = self._edition_payload(lang)
        if lang == "en":
            cards = [
                {
                    "span_id": 101,
                    "ordinal": 0,
                    "role": "narrator",
                    "speaker_id": "SYS_NARRATOR",
                    "speaker_label": "Người kể chuyện",
                    "is_narrator": True,
                    "text": "The colour of the sky softened.",
                    "language": "en-GB",
                    "editable": True,
                },
                {
                    "span_id": 102,
                    "ordinal": 1,
                    "role": "character:alice",
                    "speaker_id": "char_alice",
                    "speaker_label": "Alice",
                    "is_narrator": False,
                    "text": "“Shall we go?”",
                    "language": "en-GB",
                    "editable": True,
                },
            ]
        else:
            cards = [
                {
                    "span_id": 101,
                    "ordinal": 0,
                    "role": "narrator",
                    "speaker_id": "SYS_NARRATOR",
                    "speaker_label": "Người kể chuyện",
                    "is_narrator": True,
                    "text": self.zh_text_101,
                    "language": "zh",
                    "edited": self.zh_edited_101,
                    "stale": False,
                    "edit_revision": "edit-rev-101-1",
                    "audio_stale": self.zh_must_rebuild,
                    "editable": True,
                },
                {
                    "span_id": 102,
                    "ordinal": 1,
                    "role": "character:alice",
                    "speaker_id": "char_alice",
                    "speaker_label": "Alice",
                    "is_narrator": False,
                    "text": self.zh_text_102,
                    "language": "zh",
                    "edited": True,
                    "stale": self.zh_review_102,
                    "edit_revision": "edit-rev-102-1",
                    "generated_text": "新译文：我们走吧？",
                    "editable": True,
                },
            ]
        return {
            "project_id": "ml-demo",
            "chapter_id": 1,
            "language": lang,
            "mode": ed["mode"],
            "reader_revision": self.reader_revisions.get(lang, "rev-1"),
            "translation_state": "complete",
            "translated_count": len(cards),
            "total_count": len(cards),
            "cards": cards,
        }

    def compare_payload(self, lang: str) -> dict[str, Any]:
        ed = self._edition_payload(lang)
        rows = [
            {
                "ordinal": 0,
                "span_id": 101,
                "row_key": "span:101",
                "role": "narrator",
                "speaker_id": "SYS_NARRATOR",
                "speaker_label": "Người kể chuyện",
                "is_narrator": True,
                "source_text": "The colour of the sky softened.",
                "translated_text": self.zh_text_101 if lang == "zh" else "The colour of the sky softened.",
                "translation_status": "translated",
                "edited": self.zh_edited_101 if lang == "zh" else False,
                "stale": False,
                "edit_revision": "edit-rev-101-1",
                "audio_stale": self.zh_must_rebuild if lang == "zh" else False,
            },
            {
                "ordinal": 1,
                "span_id": 102,
                "row_key": "span:102",
                "role": "character:alice",
                "speaker_id": "char_alice",
                "speaker_label": "Alice",
                "is_narrator": False,
                "source_text": "“Shall we go?”",
                "translated_text": self.zh_text_102 if lang == "zh" else "“Shall we go?”",
                "translation_status": "stale" if (lang == "zh" and self.zh_review_102) else "translated",
                "edited": True if lang == "zh" else False,
                "stale": self.zh_review_102 if lang == "zh" else False,
                "edit_revision": "edit-rev-102-1",
                "generated_text": "新译文：我们走吧？" if lang == "zh" else "",
            },
        ]
        return {
            "project_id": "ml-demo",
            "active_run_number": 1,
            "chapter_id": 1,
            "volume_id": 1,
            "included": True,
            "mode": ed["mode"],
            "editable": True,
            "source_language": self.source_language or "en",
            "target_language": lang,
            "reader_revision": self.reader_revisions.get(lang, "rev-1"),
            "source_mode": "spans",
            "analyzed": True,
            "analysis_complete": True,
            "translation_state": "complete",
            "translated_count": 2,
            "stale_count": 1 if (lang == "zh" and self.zh_review_102) else 0,
            "pending_count": 0,
            "total_count": 2,
            "offset": 0,
            "limit": 40,
            "has_more": False,
            "rows": rows,
        }

    def voices_payload(self, lang: str) -> dict[str, Any]:
        assigned_voice = "vetted-commercial-zh-1" if (lang == "zh" and self.zh_single_voice_applied) else f"kokoro-{lang}-1"
        assigned_label = "Vetted Commercial ZH" if (lang == "zh" and self.zh_single_voice_applied) else f"Kokoro {lang.upper()} 1"
        is_verified = bool(lang == "zh" and self.zh_single_voice_applied)
        return {
            "project_id": "ml-demo",
            "active_run_number": 1,
            "selected_volume_id": 1,
            "language": lang,
            "purpose": self.purposes.get(lang, "personal"),
            "engine": "vieneu" if is_verified else "kokoro",
            "tts_ready": True,
            "can_edit": True,
            "catalog_loaded": True,
            "voice_revision": f"vrev-{lang}-{'single' if is_verified else 'init'}",
            "single_voice_supported": True,
            "catalog_voices": [
                {
                    "id": f"kokoro-{lang}-1",
                    "label": f"Kokoro {lang.upper()} 1",
                    "commercial_eligible": False,
                    "rights_status": "unverified",
                },
                {
                    "id": "vetted-commercial-zh-1",
                    "label": "Vetted Commercial ZH",
                    "commercial_eligible": True,
                    "rights_status": "verified",
                },
            ],
            "roles": [
                {
                    "role": "narrator",
                    "label": "Người kể chuyện",
                    "gender": "narrator",
                    "assigned": True,
                    "voice_id": assigned_voice,
                    "voice_label": assigned_label,
                    "model_matches": True,
                    "valid_in_catalog": True,
                    "commercial_eligible": is_verified,
                    "rights_status": "verified" if is_verified else "unverified",
                    "in_scope": True,
                },
                {
                    "role": "character:alice",
                    "label": "Alice",
                    "gender": "female",
                    "traits": "Calm",
                    "assigned": True,
                    "voice_id": assigned_voice,
                    "voice_label": assigned_label,
                    "model_matches": True,
                    "valid_in_catalog": True,
                    "commercial_eligible": is_verified,
                    "rights_status": "verified" if is_verified else "unverified",
                    "in_scope": True,
                },
            ],
        }


def _make_handler(fixture: _MultilingualFixtureState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            del format, args

        def _send_json(self, status: int, data: dict[str, Any]) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", _CSP)
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", _CSP)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return dict(json.loads(raw.decode("utf-8")))

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)
            req_lang = (qs.get("language") or [""])[0].strip().lower() or fixture.active_language

            if path == "/":
                html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
                html = html.replace("{{CSRF_TOKEN}}", fixture.csrf_token)
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html.encode("utf-8"))
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/") :]
                ctype = _STATIC_ASSETS.get(rel)
                asset_path = WEB_ASSETS_DIR / rel
                if ctype and asset_path.is_file():
                    self._send_bytes(HTTPStatus.OK, ctype, asset_path.read_bytes())
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return

            if path == "/api/status":
                self._send_json(HTTPStatus.OK, {"ready": True, "max_upload_mb": 100})
                return

            if path == "/api/projects":
                self._send_json(
                    HTTPStatus.OK,
                    {"projects": [{"id": "ml-demo", "title": "Multilingual Story", "active_run_number": 1}]},
                )
                return

            if path == "/api/projects/ml-demo":
                self._send_json(HTTPStatus.OK, fixture.detail_payload(req_lang))
                return

            if path == "/api/projects/ml-demo/runs":
                self._send_json(HTTPStatus.OK, {"active_run_number": 1, "runs": [{"number": 1, "main": True, "active": True}]})
                return

            if path == "/api/projects/ml-demo/voices":
                self._send_json(HTTPStatus.OK, fixture.voices_payload(req_lang))
                return

            if path == "/api/projects/ml-demo/chapters/1/reader":
                self._send_json(HTTPStatus.OK, fixture.reader_payload(req_lang))
                return

            if path == "/api/projects/ml-demo/chapters/1/translation-compare":
                self._send_json(HTTPStatus.OK, fixture.compare_payload(req_lang))
                return

            if path == "/api/projects/ml-demo/chapters/1/timeline":
                self._send_json(HTTPStatus.OK, {"timing_available": False, "peaks": [30, 60, 40], "cues": [], "duration_ms": 3000})
                return

            if path.startswith("/api/projects/ml-demo/audio/") or path.endswith("/audio") or "/preview-audio/" in path:
                self._send_bytes(HTTPStatus.OK, "audio/mpeg", fixture.mp3_bytes)
                return

            if path == "/api/tts/voices":
                self._send_json(HTTPStatus.OK, {"engine": "kokoro", "voices": [], "loaded": True})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found", "path": path})

        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json()
            fixture.calls.append(("PATCH", path, body))

            if path == "/api/projects/ml-demo/edition":
                if body.get("language"):
                    fixture.active_language = str(body["language"]).strip().lower()
                if body.get("purpose"):
                    fixture.purposes[fixture.active_language] = str(body["purpose"]).strip().lower()
                if body.get("source_language"):
                    fixture.source_language = str(body["source_language"]).strip()
                    fixture.source_confirmed = True
                if "tts_engine" in body:
                    raw_eng = str(body.get("tts_engine") or "").strip().lower()
                    fixture.tts_overrides[fixture.active_language] = "" if raw_eng in {"", "auto"} else raw_eng
                self._send_json(HTTPStatus.OK, fixture.detail_payload(fixture.active_language))
                return

            if path == "/api/projects/ml-demo/chapters/1/sentences/101":
                action = str(body.get("action", "save"))
                if action == "save":
                    fixture.zh_text_101 = str(body.get("text", "")).strip()
                    fixture.zh_edited_101 = True
                    fixture.zh_must_rebuild = True
                    fixture.reader_revisions["zh"] = "rev-zh-2"
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "span_id": 101,
                        "language": "zh",
                        "action": action,
                        "changed": True,
                        "text": fixture.zh_text_101,
                        "edited": True,
                        "stale": False,
                        "edit_revision": "edit-rev-101-2",
                        "reader_revision": fixture.reader_revisions["zh"],
                        "compare_revision": fixture.reader_revisions["zh"],
                        "audio_stale": True,
                    },
                )
                return

            if path == "/api/projects/ml-demo/chapters/1/sentences/102":
                action = str(body.get("action", ""))
                if action == "keep":
                    fixture.zh_review_102 = False
                elif action == "generated":
                    fixture.zh_review_102 = False
                    fixture.zh_text_102 = "新译文：我们走吧？"
                fixture.reader_revisions["zh"] = "rev-zh-3"
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "span_id": 102,
                        "language": "zh",
                        "action": action,
                        "changed": True,
                        "text": fixture.zh_text_102,
                        "edited": action == "keep",
                        "stale": False,
                        "generated_text": "新译文：我们走吧？" if action == "keep" else None,
                        "edit_revision": "edit-rev-102-2",
                        "reader_revision": fixture.reader_revisions["zh"],
                        "compare_revision": fixture.reader_revisions["zh"],
                        "audio_stale": action == "generated",
                    },
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            body = self._read_json()
            fixture.calls.append(("POST", path, body))

            if path == "/api/tts/voices/preview":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "audio_url": "/api/projects/ml-demo/preview-audio/voice.mp3",
                    },
                )
                return

            if path == "/api/projects/ml-demo/chapters/1/sentences/101/preview":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "audio_url": "/api/projects/ml-demo/preview-audio/101.mp3",
                        "text": body.get("text", ""),
                    },
                )
                return

            if path == "/api/projects/ml-demo/voices/single":
                assert body.get("confirm") is True
                fixture.zh_single_voice_applied = True
                fixture.rights_verified["zh"] = True
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "voices": fixture.voices_payload("zh"),
                        "detail": fixture.detail_payload("zh"),
                    },
                )
                return

            if path == "/api/projects/ml-demo/consent":
                lang = str(body.get("language") or fixture.active_language)
                fixture.consent_granted[lang] = True
                self._send_json(HTTPStatus.OK, fixture.detail_payload(lang))
                return

            if path == "/api/projects/ml-demo/run":
                lang = str(body.get("language") or fixture.active_language)
                self._send_json(HTTPStatus.ACCEPTED, fixture.detail_payload(lang))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not_found"})

    return Handler


def test_multilingual_workflow_browser_contract() -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    fixture = _MultilingualFixtureState()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(fixture))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[0], int(server.server_address[1])
        base_url = f"http://{host}:{port}"
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "multilingual_workflow_check.mjs",
            [json.dumps({"url": base_url, "chromeBin": chrome_bin})],
            timeout=90,
        )
        assert proc.returncode == 0, f"Browser E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "MULTILINGUAL_WORKFLOW_E2E_OK" in proc.stdout

        # Verify backend contract payloads captured from real browser interactions
        edition_patches = [b for m, p, b in fixture.calls if m == "PATCH" and p == "/api/projects/ml-demo/edition"]
        assert any(b.get("source_language") == "en-GB" and b.get("source_confirmed") is True for b in edition_patches)
        assert all(b.get("source_language") != "other" for b in edition_patches)
        assert any(b.get("language") == "zh" and b.get("expected_language") == "en" for b in edition_patches)
        assert any(b.get("language") == "zh" and b.get("purpose") == "commercial" for b in edition_patches)
        assert any(
            b.get("language") == "zh"
            and b.get("tts_engine") == "espeak"
            and b.get("expected_tts_engine") == "auto"
            for b in edition_patches
        )
        assert any(
            b.get("language") == "zh"
            and b.get("tts_engine") == "auto"
            and b.get("expected_tts_engine") == "espeak"
            for b in edition_patches
        )
        assert any(
            b.get("language") == "en"
            and b.get("tts_engine") == "supertonic"
            and b.get("expected_tts_engine") == "auto"
            for b in edition_patches
        )

        # Sentence preview received the ACTUAL edited text before save
        preview_posts = [b for m, p, b in fixture.calls if m == "POST" and p.endswith("/sentences/101/preview")]
        assert len(preview_posts) == 1
        assert preview_posts[0]["language"] == "zh"
        assert preview_posts[0]["text"] == "你好，修订版。"

        # Sentence save & keep payloads carry per-sentence expected_revision and expected_run_number
        save_patches = [b for m, p, b in fixture.calls if m == "PATCH" and p.endswith("/sentences/101")]
        assert save_patches and save_patches[0]["action"] == "save"
        assert save_patches[0]["expected_revision"] == "edit-rev-101-1"
        assert save_patches[0]["expected_run_number"] == 1

        keep_patches = [b for m, p, b in fixture.calls if m == "PATCH" and p.endswith("/sentences/102")]
        assert keep_patches and keep_patches[0]["action"] == "keep"
        assert keep_patches[0]["expected_revision"] == "edit-rev-102-1"

        # Single voice POST happened only after explicit confirmation with confirm=True
        single_posts = [b for m, p, b in fixture.calls if m == "POST" and p.endswith("/voices/single")]
        assert len(single_posts) == 1
        assert single_posts[0]["language"] == "zh"
        assert single_posts[0]["voice_id"] == "vetted-commercial-zh-1"
        assert single_posts[0]["confirm"] is True

        # Consent and run passed active edition language=zh & purpose=commercial; zero en run calls occurred
        consent_posts = [b for m, p, b in fixture.calls if m == "POST" and p.endswith("/consent")]
        run_posts = [b for m, p, b in fixture.calls if m == "POST" and p.endswith("/run")]
        assert len(consent_posts) == 1 and consent_posts[0]["language"] == "zh"
        assert consent_posts[0]["expected_purpose"] == "commercial"
        assert len(run_posts) == 1 and run_posts[0]["language"] == "zh"
        assert run_posts[0]["expected_purpose"] == "commercial"
        assert all(b.get("language") != "en" for b in run_posts)
    finally:
        server.shutdown()
        server.server_close()


def _create_synthetic_espeak_bundle(root: Path) -> Path:
    """Create an isolated offline eSpeak NG folder discoverable by real list_espeak_voices."""
    root.mkdir(parents=True, exist_ok=True)
    data_dir = root / "espeak-ng-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    for core_file in ("phondata", "phontab", "phonindex", "intonations"):
        (data_dir / core_file).write_bytes(b"espeak-core-" + core_file.encode("ascii"))
    (data_dir / "en_dict").write_bytes(b"en-dict-data")
    en_lang = data_dir / "lang" / "gmw" / "en-US"
    en_lang.parent.mkdir(parents=True, exist_ok=True)
    en_lang.write_text("name English (America)\nlanguage en-us 2\n", encoding="utf-8")
    (data_dir / "cmn_dict").write_bytes(b"cmn-dict-data")
    cmn_lang = data_dir / "lang" / "sit" / "cmn"
    cmn_lang.parent.mkdir(parents=True, exist_ok=True)
    cmn_lang.write_text("name Chinese (Mandarin)\nlanguage cmn\nlanguage zh\n", encoding="utf-8")
    vdir = data_dir / "voices" / "!v"
    vdir.mkdir(parents=True, exist_ok=True)
    for variant in ("m1", "f1"):
        (vdir / variant).write_text(f"name {variant}\n", encoding="utf-8")
    cli_name = "espeak-ng.exe" if os.name == "nt" else "espeak-ng"
    (root / cli_name).write_bytes(b"stub-espeak-cli")
    return root


def test_espeak_settings_and_commercial_fail_closed_browser_e2e(tmp_path: Path) -> None:
    """Real combined backend + real Chrome E2E for eSpeak NG Settings, catalog listing, and commercial fail-closed safety."""
    node_bin, chrome_bin = require_browser_prereqs()
    lib_dir = tmp_path / "espeak-lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    espeak_dir = _create_synthetic_espeak_bundle(tmp_path / "eSpeakNG")

    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    machine.setValue("tts/engine", "vieneu")

    # Seed one isolated English project with analyzed chapter and merged audio so commercial export gating is tested end-to-end
    src_file = tmp_path / "story.txt"
    src_text = "The colour of the morning sky softened over the quiet valley."
    src_file.write_text(src_text, encoding="utf-8")
    project_dir = lib_dir / "espeak-book"
    with Project(project_dir, create=True) as proj:
        proj.set_setting("project_title", "eSpeak Story")
        proj.import_book(src_file, [DraftChapter("Chapter 1", src_text, True)])
        vol = proj.volumes()[0]
        ch = proj.chapters()[0]
        with proj.script_transaction():
            proj.set_setting(f"volume_source_lang:{vol.id}", "en")
            proj.set_setting(f"volume_source_origin:{vol.id}", "manual")
            proj.apply_analysis(
                ch.id,
                0,
                len(src_text),
                [AnalysisSpan(0, len(src_text), "narrator", "")],
                [],
                {},
            )
            sp = proj.spans(ch.id)[0]
            proj.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (sp.id,),
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "analyze", "", "done"))
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)", (ch.id, "translate", "en", "done"))
        espeak_model_id = model_identity(
            TtsConfig(engine="espeak", python=Path(sys.executable), model=espeak_dir, device="cpu")
        )
        en_voices = list_espeak_voices(espeak_dir, "en") or []
        assert en_voices, "Synthetic eSpeak bundle must discover at least one English voice"
        proj.set_voice("en", "narrator", espeak_model_id, en_voices[0].id, False)
        en_merged = project_dir / "exports" / "en" / "all.mp3"
        en_merged.parent.mkdir(parents=True, exist_ok=True)
        en_merged.write_bytes(build_silent_mp3_bytes(40))

    def _fake_ffmpeg_probe(timeout: float = 10.0) -> tuple[bool, str, str]:
        del timeout
        return (True, "ffmpeg.exe", "FFmpeg ready.")

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _engine: {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
        which_fn=lambda cmd: "ffmpeg.exe" if cmd == "ffmpeg" else None,
        get_secret_fn=lambda _url: "",
        set_secret_fn=lambda _url, _val: None,
        ffmpeg_probe_fn=_fake_ffmpeg_probe,
    )
    ctrl = WebStudioController(svc)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=ctrl)

    browser_cfg = {
        "url": server.url,
        "chromeBin": chrome_bin,
        "espeakModelDir": str(espeak_dir),
        "pythonExe": sys.executable,
    }
    with running_web_server(server):
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "espeak_settings_check.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=90,
        )
        assert proc.returncode == 0, f"eSpeak settings E2E failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "ESPEAK_SETTINGS_E2E_OK" in proc.stdout

    # Confirm backend persisted espeak engine & CPU device cleanly in isolated machine settings
    assert machine.value("tts/engine", "") == "espeak"
    assert machine.value("tts/profiles/espeak/model", "") == str(espeak_dir)
    assert machine.value("tts/profiles/espeak/device", "") == "cpu"
