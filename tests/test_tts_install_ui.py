"""Focused real-browser CDP & fixture HTTP regression tests for one-click local TTS model install UI."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from story_audiobook.web import http_server as web_http_server
from story_audiobook.web.middleware import CSP
from story_audiobook.web.routers.static import ASSETS_DIR, STATIC_ASSETS

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    find_node_binary,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
)

_ASSETS_DIR: Path = ASSETS_DIR
_CSP: str = CSP
_STATIC_ASSETS: dict[str, str] = dict(STATIC_ASSETS)
_CSRF_TOKEN = "test-csrf-token-tts-install"


class _FixtureServer(ThreadingHTTPServer):
    request_queue_size = web_http_server.WebServer.request_queue_size


class _FixtureState:
    """Thread-safe deterministic mock backend state for TTS model install UI E2E scenarios."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.scenario = "missing_vieneu_can_edit_false"
        self.install_by_engine: dict[str, dict[str, Any]] = {}
        self.install_posts: list[dict[str, Any]] = []
        self.catalog_refreshes: list[dict[str, Any]] = []
        self.voice_assigns: list[dict[str, Any]] = []
        self.forbidden_calls: list[str] = []
        self.slow_get_engines: dict[str, float] = {}
        self.reset(self.scenario)

    def reset(self, scenario: str) -> dict[str, Any]:
        with self._lock:
            self.scenario = scenario
            self.install_posts = []
            self.catalog_refreshes = []
            self.voice_assigns = []
            self.forbidden_calls = []
            self.slow_get_engines = {}

            if scenario == "missing_vieneu_can_edit_false":
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "Missing D:\\runtime\\models\\VieNeu\\model.onnx and pip snapshot HF cache",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 1288490188,
                        "job_id": None,
                    },
                    "kokoro": {
                        "engine": "kokoro",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "Missing tokens.txt",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 335544320,
                        "job_id": None,
                    },
                    "omnivoice": {
                        "engine": "omnivoice",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                }
            elif scenario == "missing_vieneu_phase3_done_no_size":
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "Missing pip snapshot HF cache",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                }
            elif scenario == "disk_error_then_sync_200":
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 629145600,
                        "job_id": None,
                    },
                }
            elif scenario == "reload_and_switch_project_run_volume":
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "installing",
                        "phase": "downloading",
                        "needed": True,
                        "available": True,
                        "message": "downloading",
                        "downloaded_bytes": 450000000,
                        "total_bytes": 900000000,
                        "estimated_bytes": 900000000,
                        "job_id": "job-resume-1",
                    },
                }
            elif scenario == "empty_library_settings_only":
                self.slow_get_engines = {"vieneu": 0.30}
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 1200000000,
                        "job_id": None,
                    },
                    "kokoro": {
                        "engine": "kokoro",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 335544320,
                        "job_id": None,
                    },
                    "omnivoice": {
                        "engine": "omnivoice",
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                }
            elif scenario == "working_model_and_missing_presets":
                self.install_by_engine = {
                    "vieneu": {
                        "engine": "vieneu",
                        "state": "ready",
                        "needed": False,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                    "omnivoice": {
                        "engine": "omnivoice",
                        "state": "idle",
                        "needed": False,
                        "available": False,
                        "message": "Mô hình OmniVoice đã có sẵn nhưng chưa có mẫu giọng (preset) tiếng Việt. Hãy thêm tệp mẫu giọng vào thư mục giọng rồi nạp lại.",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                }
            return {"ok": True, "scenario": scenario}

    def set_install(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            engine = str(payload.get("engine") or "vieneu").lower()
            self.install_by_engine[engine] = dict(payload, engine=engine)
            return {"ok": True}

    def get_log(self) -> dict[str, Any]:
        with self._lock:
            return {
                "install_posts": list(self.install_posts),
                "catalog_refreshes": list(self.catalog_refreshes),
                "voice_assigns": list(self.voice_assigns),
                "forbidden_calls": list(self.forbidden_calls),
            }

    def _readiness(self, engine: str = "vieneu") -> dict[str, Any]:
        inst = self.install_by_engine.get(engine, {})
        tts_ready = inst.get("state") == "ready" or (not inst.get("needed", True) and inst.get("available", True))
        return {
            "all_configured": tts_ready,
            "all_verified": tts_ready,
            "summary": "Sẵn sàng" if tts_ready else "Thiếu bộ giọng đọc cục bộ.",
            "tts_engine": engine,
            "auto_detected_tts": False,
            "primary_missing_section": "Giọng đọc & FFmpeg" if not tts_ready else "Kết nối AI",
            "components": [
                {
                    "key": "ai",
                    "name": "Kết nối AI",
                    "state": "configured",
                    "state_label": "Đã tìm thấy cấu hình",
                    "detail": "http://127.0.0.1:18080/v1",
                    "action_hint": "",
                    "settings_section": "Kết nối AI",
                },
                {
                    "key": "tts",
                    "name": "Bộ giọng tiếng Việt",
                    "state": "verified" if tts_ready else "missing",
                    "state_label": "Đã kiểm tra hoạt động" if tts_ready else "Còn thiếu",
                    "detail": "Sẵn sàng" if tts_ready else "Chưa cài mô hình giọng đọc.",
                    "action_hint": "",
                    "settings_section": "Giọng đọc & FFmpeg",
                },
                {
                    "key": "ffmpeg",
                    "name": "FFmpeg (MP3)",
                    "state": "verified",
                    "state_label": "Đã kiểm tra hoạt động",
                    "detail": "FFmpeg sẵn sàng",
                    "action_hint": "",
                    "settings_section": "Giọng đọc & FFmpeg",
                },
            ],
            "setup_note": "",
        }

    def status_payload(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "max_upload_mb": 100,
                "readiness": self._readiness("vieneu"),
                "usage": {"incoming": 0, "outgoing": 0, "total": 0, "missing": 0, "rows": []},
            }

    def projects_payload(self) -> dict[str, Any]:
        with self._lock:
            if self.scenario == "empty_library_settings_only":
                return {"projects": []}
            if self.scenario == "reload_and_switch_project_run_volume":
                return {
                    "projects": [
                        {"id": "proj-a", "title": "Dự án A", "chapter_count": 1, "job_active": False},
                        {"id": "proj-b", "title": "Dự án B", "chapter_count": 2, "job_active": False},
                    ]
                }
            if self.scenario == "working_model_and_missing_presets":
                return {
                    "projects": [
                        {"id": "proj-working", "title": "Dự án Đã Sẵn Sàng", "chapter_count": 1, "job_active": False},
                        {"id": "proj-presets", "title": "Dự án Thiếu Preset", "chapter_count": 1, "job_active": False},
                    ]
                }
            return {
                "projects": [
                    {"id": "proj-a", "title": "Dự án A", "chapter_count": 1, "job_active": False},
                ]
            }

    def project_detail(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            is_b = project_id == "proj-b"
            is_presets = project_id == "proj-presets"
            engine = "omnivoice" if is_presets else "vieneu"
            inst = self.install_by_engine.get(engine, {})
            tts_ready = inst.get("state") == "ready" or (not inst.get("needed", True) and inst.get("available", True))
            phase3_done = self.scenario in {"missing_vieneu_phase3_done_no_size", "working_model_and_missing_presets"}
            title_map = {
                "proj-a": "Dự án A",
                "proj-b": "Dự án B",
                "proj-working": "Dự án Đã Sẵn Sàng",
                "proj-presets": "Dự án Thiếu Preset",
            }
            active_run = 2 if is_b else 1
            selected_vol = 2 if is_b else 1
            volumes = (
                [{"id": 1, "title": "Tập 1", "chapter_count": 1}, {"id": 2, "title": "Tập 2", "chapter_count": 1}]
                if is_b
                else [{"id": 1, "title": "Tập 1", "chapter_count": 1}]
            )
            return {
                "id": project_id,
                "title": title_map.get(project_id, project_id),
                "supports_pipeline": True,
                "active_run_number": active_run,
                "selected_volume_id": selected_vol,
                "scope_revision": f"rev-{project_id}-{active_run}-{selected_vol}",
                "volumes": volumes,
                "chapters": [
                    {
                        "id": 2 if is_b else 1,
                        "index": 1,
                        "volume_id": selected_vol,
                        "title": "Chương 1",
                        "included": True,
                        "word_count": 120,
                        "duration_ms": 0,
                        "translation_state": "done",
                        "audio_ready": False,
                        "audio_stale": False,
                        "audio_merged_only": False,
                    }
                ],
                "stats": {
                    "total_chapters": 1,
                    "included_chapters": 1,
                    "translated_chapters": 1,
                    "current_audio_chapters": 0,
                    "chapter_audio_chapters": 0,
                    "merged_only_chapters": 0,
                },
                "next_phase": "synthesize_audio" if phase3_done else "assign_voices",
                "phases": [
                    {"id": "analyze", "index": 1, "label": "1. Phân tích", "state": "done", "done_units": 1, "total_units": 1, "can_run": False, "blockers": []},
                    {"id": "translate", "index": 2, "label": "2. Dịch", "state": "done", "done_units": 1, "total_units": 1, "can_run": False, "blockers": []},
                    {
                        "id": "assign_voices",
                        "index": 3,
                        "label": "3. Gán giọng",
                        "state": "done" if phase3_done else ("pending" if tts_ready else "blocked"),
                        "done_units": 2 if phase3_done else 0,
                        "total_units": 2,
                        "can_run": tts_ready,
                        "blockers": [] if tts_ready else [{"code": "missing_tts", "message": "Chưa cài mô hình giọng đọc.", "settings_tab": "tts", "label": "Mở Cài đặt"}],
                    },
                    {"id": "synthesize_audio", "index": 4, "label": "4. Tạo audio", "state": "pending", "done_units": 0, "total_units": 1, "can_run": False, "blockers": []},
                    {"id": "merge_export", "index": 5, "label": "5. Ghép", "state": "pending", "done_units": 0, "total_units": 1, "can_run": False, "blockers": []},
                ],
                "job": {"active": False, "status": "idle", "phase": None, "recent_logs": []},
                "readiness": self._readiness(engine),
                "merged_audio": {"available": False},
                "audio_folder": {"available": False, "mp3_count": 0},
                "dialogue_narrator_issues": [],
            }

    def runs_payload(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            if project_id == "proj-b":
                return {
                    "active_run_number": 2,
                    "runs": [
                        {"number": 1, "main": False, "active": False},
                        {"number": 2, "main": True, "active": True},
                    ],
                }
            return {"active_run_number": 1, "runs": [{"number": 1, "main": True, "active": True}]}

    def voices_payload(self, project_id: str, *, volume_id: int | None = None) -> dict[str, Any]:
        with self._lock:
            is_b = project_id == "proj-b"
            is_presets = project_id == "proj-presets"
            engine = "omnivoice" if is_presets else "vieneu"
            inst = dict(self.install_by_engine.get(engine, {"engine": engine, "state": "ready", "needed": False, "available": True, "message": ""}))
            tts_ready = inst.get("state") == "ready" or (not inst.get("needed", True) and inst.get("available", True))
            catalog = (
                [
                    {"id": "vi_narrator_1", "label": "Giọng Kể Chuyện Bắc"},
                    {"id": "vi_hero_1", "label": "Giọng Nam Trầm"},
                ]
                if tts_ready
                else []
            )
            can_edit = self.scenario != "missing_vieneu_can_edit_false"
            selected_vol = volume_id if volume_id is not None else (2 if is_b else 1)
            return {
                "project_id": project_id,
                "active_run_number": 2 if is_b else 1,
                "selected_volume_id": selected_vol,
                "engine": engine,
                "target_language": "vi",
                "voice_revision": f"vrev-{project_id}-{'ready' if tts_ready else 'missing'}",
                "can_edit": can_edit,
                "tts_ready": tts_ready,
                "tts_error": "" if tts_ready else (inst.get("message") or "Chưa sẵn sàng."),
                "tts_install": inst,
                "model_identity": f"{engine}-v1" if tts_ready else "",
                "catalog_loaded": bool(catalog),
                "catalog_count": len(catalog),
                "catalog_voices": catalog,
                "roles": [
                    {
                        "role": "narrator",
                        "label": "Người kể chuyện",
                        "traits": "Truyền cảm",
                        "gender": "narrator",
                        "in_scope": True,
                        "voice_id": "vi_narrator_1" if tts_ready else "",
                        "voice_label": "Giọng Kể Chuyện Bắc" if tts_ready else "",
                        "model_matches": tts_ready,
                        "locked": True,
                        "assigned": tts_ready,
                        "valid_in_catalog": tts_ready,
                        "in_whitelist": True,
                        "affected_chapter_count": 1,
                        "affected_chapter_ids": [1],
                        "preview_mode": "synthesize" if tts_ready else "unavailable",
                        "preview_reason": "" if tts_ready else "Chưa cài mô hình.",
                    },
                    {
                        "role": "character:1",
                        "label": "Minh Anh",
                        "traits": "Ấm áp",
                        "gender": "female",
                        "in_scope": True,
                        "voice_id": "vi_hero_1",
                        "voice_label": "Giọng Nam Trầm",
                        "model_matches": True,
                        "locked": True,
                        "assigned": True,
                        "valid_in_catalog": tts_ready,
                        "in_whitelist": True,
                        "affected_chapter_count": 1,
                        "affected_chapter_ids": [1],
                        "preview_mode": "synthesize" if tts_ready else "unavailable",
                        "preview_reason": "",
                    },
                ],
                "whitelist": None,
                "allow_all_voices": True,
                "share_voices": False,
                "policy_error": "",
                "uncertain_voice": False,
            }

    def settings_payload(self, project_id: str | None) -> dict[str, Any]:
        with self._lock:
            return {
                "settings_storage": "library_json",
                "migrated_from_legacy": False,
                "scope": "project" if project_id else "global",
                "project": {"id": project_id, "title": "Dự án A", "ai_source": "global_default", "job_active": False} if project_id else None,
                "ai": {"base_url": "http://127.0.0.1:18080/v1", "model": "default-model", "mode": "prompt", "reasoning_effort": "medium", "chapter_concurrency": 3, "streaming": False, "input_rate": 0, "output_rate": 0, "has_api_key": False},
                "global_ai": {"base_url": "http://127.0.0.1:18080/v1", "model": "default-model", "mode": "prompt", "reasoning_effort": "medium", "chapter_concurrency": 3, "streaming": False, "input_rate": 0, "output_rate": 0, "has_api_key": False},
                "tts": {
                    "engine": "vieneu",
                    "auto_detected": False,
                    "profiles": {
                        "vieneu": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                        "kokoro": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                        "omnivoice": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                    },
                    "installed": {},
                    "guidance": {
                        "vieneu": "VieNeu hỗ trợ tiếng Việt cục bộ.",
                        "kokoro": "Kokoro ONNX chạy nhẹ trên CPU.",
                        "omnivoice": "OmniVoice dùng mẫu giọng tham chiếu.",
                    },
                },
                "ffmpeg": {"state": "verified", "state_label": "Đã kiểm tra hoạt động", "detail": "FFmpeg sẵn sàng", "install_command": "winget install Gyan.FFmpeg"},
                "readiness": self._readiness("vieneu"),
                "usage": {"incoming": 0, "outgoing": 0, "total": 0, "missing": 0, "rows": []},
            }

    def handle_get_install(self, engine: str) -> dict[str, Any]:
        delay = 0.0
        with self._lock:
            delay = self.slow_get_engines.get(engine, 0.0)
        if delay > 0:
            time.sleep(delay)
        with self._lock:
            return dict(
                self.install_by_engine.get(
                    engine,
                    {
                        "engine": engine,
                        "state": "idle",
                        "needed": True,
                        "available": True,
                        "message": "",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": None,
                        "job_id": None,
                    },
                )
            )

    def handle_post_install(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._lock:
            engine = str(body.get("engine") or "vieneu").lower()
            entry: dict[str, Any] = {"engine": engine}
            if "device" in body and body["device"] is not None:
                entry["device"] = body["device"]
            self.install_posts.append(entry)

            if self.scenario == "disk_error_then_sync_200":
                if len(self.install_posts) == 1:
                    err = {
                        "engine": engine,
                        "state": "error",
                        "needed": True,
                        "available": True,
                        "message": "Ổ đĩa không đủ dung lượng trống để tải mô hình (cần thêm 1,5 GB).",
                        "downloaded_bytes": None,
                        "total_bytes": None,
                        "estimated_bytes": 629145600,
                        "job_id": "job-disk-err",
                    }
                    self.install_by_engine[engine] = err
                    return 202, dict(err)
                ready = {
                    "engine": engine,
                    "state": "ready",
                    "phase": "complete",
                    "needed": False,
                    "available": True,
                    "message": "",
                    "downloaded_bytes": 629145600,
                    "total_bytes": 629145600,
                    "estimated_bytes": 629145600,
                    "job_id": "job-disk-retry-ok",
                }
                self.install_by_engine[engine] = ready
                return 200, dict(ready)

            if self.scenario == "empty_library_settings_only":
                ready = {
                    "engine": engine,
                    "state": "ready",
                    "phase": "complete",
                    "needed": False,
                    "available": True,
                    "message": "",
                    "downloaded_bytes": 335544320,
                    "total_bytes": 335544320,
                    "estimated_bytes": 335544320,
                    "job_id": f"job-settings-{engine}",
                }
                self.install_by_engine[engine] = ready
                return 200, dict(ready)

            installing = {
                "engine": engine,
                "state": "installing",
                "phase": "installing_runtime",
                "needed": True,
                "available": True,
                "message": "installing_runtime",
                "downloaded_bytes": None,
                "total_bytes": None,
                "estimated_bytes": None,
                "job_id": f"job-{engine}-1",
            }
            self.install_by_engine[engine] = installing
            return 202, dict(installing)

    def handle_catalog_refresh(self, project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self.catalog_refreshes.append(
                {
                    "project_id": project_id,
                    "expected_run_number": body.get("expected_run_number"),
                    "volume_id": body.get("volume_id"),
                }
            )
        vol = body.get("volume_id")
        return self.voices_payload(project_id, volume_id=vol if isinstance(vol, int) else None)

    def record_voice_assign(self, project_id: str, body: dict[str, Any]) -> None:
        with self._lock:
            self.voice_assigns.append({"project_id": project_id, "body": body})

    def record_forbidden_call(self, label: str) -> None:
        with self._lock:
            self.forbidden_calls.append(label)


def _start_fixture_server(fixture: _FixtureState) -> tuple[ThreadingHTTPServer, str, threading.Thread]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            parsed: Any = json.loads(raw.decode("utf-8") or "{}")
            if isinstance(parsed, dict):
                return cast(dict[str, Any], parsed)
            return {}

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            path = parts.path
            qs = parse_qs(parts.query)

            if path == "/" or path == "/index.html":
                html = (_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
                html = html.replace("{{CSRF_TOKEN}}", _CSRF_TOKEN)
                self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html.encode("utf-8"))
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/"):]
                mime = _STATIC_ASSETS.get(rel)
                if mime is None:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                asset_path = _ASSETS_DIR / rel
                self._send_bytes(HTTPStatus.OK, mime, asset_path.read_bytes())
                return

            if path == "/__test/log":
                self._send_json(HTTPStatus.OK, fixture.get_log())
                return

            if path == "/api/status":
                self._send_json(HTTPStatus.OK, fixture.status_payload())
                return

            if path == "/api/projects":
                self._send_json(HTTPStatus.OK, fixture.projects_payload())
                return

            if path == "/api/settings":
                pid_vals = qs.get("project_id")
                self._send_json(HTTPStatus.OK, fixture.settings_payload(pid_vals[0] if pid_vals else None))
                return

            if path == "/api/tts/install":
                eng_vals = qs.get("engine")
                engine = (eng_vals[0] if eng_vals else "vieneu").lower()
                self._send_json(HTTPStatus.OK, fixture.handle_get_install(engine))
                return

            if path == "/api/tts/voices":
                eng_vals = qs.get("engine")
                engine = (eng_vals[0] if eng_vals else "vieneu").lower()
                self._send_json(HTTPStatus.OK, {"engine": engine, "voices": [], "count": 0})
                return

            if path == "/api/tts/omnivoice/voices":
                self._send_json(HTTPStatus.OK, {"voices": [], "count": 0})
                return

            if path.startswith("/api/projects/"):
                segs = [unquote(s) for s in path.strip("/").split("/")]
                if len(segs) == 3:
                    self._send_json(HTTPStatus.OK, fixture.project_detail(segs[2]))
                    return
                if len(segs) == 4 and segs[3] == "runs":
                    self._send_json(HTTPStatus.OK, fixture.runs_payload(segs[2]))
                    return
                if len(segs) == 4 and segs[3] == "voices":
                    self._send_json(HTTPStatus.OK, fixture.voices_payload(segs[2]))
                    return
                if len(segs) == 6 and segs[3] == "chapters" and segs[5] in {"script", "reader"}:
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "chapter": {"id": int(segs[4]), "title": "Chương 1"},
                            "translated": True,
                            "total": 1,
                            "offset": 0,
                            "limit": 50,
                            "items": [
                                {"id": 1, "speaker": "Người kể chuyện", "role": "narrator", "text": "Đoạn mở đầu đã dịch."},
                            ],
                            "spans": [
                                {"id": 1, "speaker": "Người kể chuyện", "text": "Đoạn mở đầu đã dịch."},
                            ],
                        },
                    )
                    return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown GET {path}"})

        def do_POST(self) -> None:
            parts = urlsplit(self.path)
            path = parts.path
            body = self._read_json()

            if path == "/__test/reset":
                self._send_json(HTTPStatus.OK, fixture.reset(str(body.get("scenario") or "")))
                return
            if path == "/__test/set-install":
                self._send_json(HTTPStatus.OK, fixture.set_install(body))
                return

            # Enforce CSRF token check on all /api/ POST mutations
            if self.headers.get("X-CSRF-Token") != _CSRF_TOKEN:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid CSRF token"})
                return

            if path == "/api/tts/install":
                status, payload = fixture.handle_post_install(body)
                self._send_json(status, payload)
                return

            if path.startswith("/api/projects/"):
                segs = [unquote(s) for s in path.strip("/").split("/")]
                if len(segs) == 6 and segs[3] == "voices" and segs[4] == "catalog" and segs[5] == "refresh":
                    self._send_json(HTTPStatus.OK, fixture.handle_catalog_refresh(segs[2], body))
                    return
                if len(segs) == 5 and segs[3] == "voices" and segs[4] == "assign":
                    fixture.record_voice_assign(segs[2], body)
                    self._send_json(HTTPStatus.OK, {"ok": True, "voices": fixture.voices_payload(segs[2])})
                    return
                if len(segs) == 4 and segs[3] in {"run", "consent"}:
                    fixture.record_forbidden_call(f"POST {path}")
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unexpected pipeline/AI trigger"})
                    return

            if path == "/api/settings/probe/ai":
                fixture.record_forbidden_call(f"POST {path}")
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Unexpected AI probe"})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown POST {path}"})

    server = _FixtureServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    base_url = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, base_url, thread


def test_tts_install_cdp_script_syntax() -> None:
    node_bin, _ = find_node_binary()
    assert node_bin is not None, "node is required to syntax-check tts_install_check.mjs"
    script_path = E2E_SCRIPTS_DIR / "tts_install_check.mjs"
    proc = subprocess.run(
        [node_bin, "--check", str(script_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed for tts_install_check.mjs:\n{proc.stderr}"


def test_tts_install_ui_real_browser_regressions(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP regressions for one-click local TTS model installation UI."""
    node_bin, chrome_bin = require_browser_prereqs()
    fixture = _FixtureState()
    server, base_url, _thread = _start_fixture_server(fixture)
    artifact_dir = resolve_artifact_dir(tmp_path)
    cfg = {
        "chromeBin": chrome_bin,
        "baseUrl": base_url,
        "artifactDir": artifact_dir,
    }
    try:
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "tts_install_check.mjs",
            [json.dumps(cfg, ensure_ascii=False)],
            timeout=90,
        )
        assert proc.returncode == 0 and "TTS_INSTALL_UI_E2E_OK" in proc.stdout, (
            f"TTS install UI real-browser regressions failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    finally:
        server.shutdown()
        server.server_close()
