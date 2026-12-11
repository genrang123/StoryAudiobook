"""Tests for Studio web backend integration of one-click local TTS model installation."""

from __future__ import annotations

from collections.abc import Callable
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, BinaryIO
from urllib.parse import quote

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.speech.local_tts import Voice
from story_audiobook.speech.tts_installer import TtsInstallCancelledError, TtsInstallError
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.config import (
    JsonMachineSettings,
    TTS_RUNTIME_DIRNAME,
    resolve_tts_config,
)
from story_audiobook.web.studio import WebStudioController


def _hold_os_lock(lock_path: Path) -> BinaryIO:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh: BinaryIO = lock_path.open("a+b")
    fh.seek(0)
    if lock_path.stat().st_size == 0:
        fh.write(b"0")
        fh.flush()
        fh.seek(0)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fh


def _release_os_lock(fh: BinaryIO) -> None:
    try:
        fh.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_UN)
    finally:
        fh.close()

_CONTRACT_KEYS = {
    "engine",
    "state",
    "needed",
    "available",
    "message",
    "downloaded_bytes",
    "total_bytes",
    "estimated_bytes",
    "job_id",
}
_VALID_STATES = {"idle", "installing", "ready", "error"}


class _FakeMachine:
    """In-memory MachineSettings stand-in for isolated unit tests."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self._values: dict[str, str] = dict(values or {})
        self._lock = threading.RLock()

    def value(self, key: str, defaultValue: Any = None) -> Any:
        with self._lock:
            return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        with self._lock:
            return key in self._values

    def setValue(self, key: str, value: Any) -> None:
        with self._lock:
            self._values[key] = "" if value is None else str(value)

    def snapshot(self) -> dict[str, str]:
        with self._lock:
            return dict(self._values)


def _start_server(server: WebServer) -> threading.Thread:
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        daemon=True,
    )
    thread.start()
    return thread


def _http(
    server: WebServer,
    method: str,
    path: str,
    *,
    body: bytes | dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    auth: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: dict[str, str] = {}
    if auth:
        req_headers["X-CSRF-Token"] = server.csrf_token
        req_headers["Origin"] = server.url
    if isinstance(body, dict):
        payload: bytes | None = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    else:
        payload = body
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


def _wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError("Timed out waiting for condition")


def _assert_install_contract(payload: dict[str, Any], *, expected_engine: str | None = None) -> None:
    assert set(payload.keys()) == _CONTRACT_KEYS
    if expected_engine is not None:
        assert payload["engine"] == expected_engine
    assert payload["state"] in _VALID_STATES
    assert isinstance(payload["needed"], bool)
    assert isinstance(payload["available"], bool)
    assert isinstance(payload["message"], str)
    assert isinstance(payload["downloaded_bytes"], int) and not isinstance(payload["downloaded_bytes"], bool)
    assert payload["downloaded_bytes"] >= 0
    assert payload["total_bytes"] is None or (
        isinstance(payload["total_bytes"], int) and not isinstance(payload["total_bytes"], bool)
    )
    assert payload["estimated_bytes"] is None or (
        isinstance(payload["estimated_bytes"], int) and not isinstance(payload["estimated_bytes"], bool)
    )
    assert payload["job_id"] is None or isinstance(payload["job_id"], str)


def _create_fake_engine_files(root: Path, engine: str, *, device: str = "cpu") -> dict[str, str]:
    """Create tiny valid local fixture files (no multi-GB weights) for offline validation."""
    env_dir = root / ("venv" if engine == "vieneu" else engine) / "Scripts"
    env_dir.mkdir(parents=True, exist_ok=True)
    py_exe = env_dir / "python.exe"
    py_exe.write_bytes(b"fake-python")

    models_dir = root / "models"
    if engine == "vieneu":
        snap = models_dir / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo" / "snapshots" / ("a" * 40)
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "config.json").write_text("{}", encoding="utf-8")
        return {
            "python": str(py_exe.resolve()),
            "model": str(snap.resolve()),
            "hf_cache": str(models_dir.resolve()),
            "device": device,
        }
    if engine == "omnivoice":
        model_dir = models_dir / "OmniVoice"
        (model_dir / "audio_tokenizer").mkdir(parents=True, exist_ok=True)
        (model_dir / "config.json").write_text("{}", encoding="utf-8")
        return {
            "python": str(py_exe.resolve()),
            "model": str(model_dir.resolve()),
            "hf_cache": "",
            "device": device,
        }
    model_dir = models_dir / "Kokoro"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    return {
        "python": str(py_exe.resolve()),
        "model": str(model_dir.resolve()),
        "hf_cache": "",
        "device": device,
    }


def _make_fake_describe(
    *,
    available_engines: set[str] | None = None,
    estimated_bytes: int = 4096,
    calls: list[tuple[str, dict[str, str]]] | None = None,
) -> Callable[..., dict[str, Any]]:
    allowed = available_engines if available_engines is not None else {"vieneu", "omnivoice", "kokoro"}

    def _describe(
        engine: str,
        *,
        profile: dict[str, str],
        device: str | None = None,
        voice_dir: Path | None = None,
        target_language: str | None = None,
    ) -> dict[str, Any]:
        if calls is not None:
            calls.append((engine, dict(profile)))
        py_ok = bool(profile.get("python", "").strip()) and Path(profile["python"]).is_file()
        model_ok = bool(profile.get("model", "").strip()) and Path(profile["model"]).is_dir()
        cache_ok = engine != "vieneu" or (
            bool(profile.get("hf_cache", "").strip()) and Path(profile["hf_cache"]).is_dir()
        )
        if py_ok and model_ok and cache_ok:
            if engine == "omnivoice" and voice_dir is not None and not (voice_dir.is_dir() and any(voice_dir.iterdir())):
                return {
                    "available": engine in allowed,
                    "needed": False,
                    "reason": "Mô hình OmniVoice đã có sẵn; chưa có giọng preset trong omnivoice-voices (không cần tải lại mô hình).",
                    "estimated_bytes": 0,
                }
            if target_language and engine == "vieneu" and not target_language.lower().startswith("vi"):
                return {
                    "available": engine in allowed,
                    "needed": False,
                    "reason": f"VieNeu đã cài đặt đầy đủ nhưng không hỗ trợ ngôn ngữ '{target_language}'; không cần tải lại mô hình.",
                    "estimated_bytes": 0,
                }
            return {
                "available": engine in allowed,
                "needed": False,
                "reason": f"Bộ đọc {engine} đã sẵn sàng trên máy.",
                "estimated_bytes": 0,
            }
        return {
            "available": engine in allowed,
            "needed": True,
            "reason": (
                f"Cần cài đặt {engine}."
                if engine in allowed
                else f"Bộ đọc {engine} không hỗ trợ cài đặt tự động."
            ),
            "estimated_bytes": estimated_bytes if engine in allowed else None,
        }

    return _describe


def _create_sample_project(library_dir: Path, name: str = "demo-book", *, target_language: str = "vi") -> Path:
    src_file = library_dir.parent / f"{name}.epub"
    if not src_file.exists():
        src_file.write_bytes(b"fake-epub")
    proj_dir = library_dir / name
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Truyện Kiểm Thử")
        proj.set_setting("target_language", target_language)
        proj.append_volume(src_file, [DraftChapter("Chương 1", "Xin chào thế giới.")])
    return proj_dir


def test_http_security_validation_and_readonly_get(tmp_path: Path) -> None:
    """Loopback host, CSRF/Origin guards, 4xx validation, and cheap network-free single-engine GET."""
    lib = tmp_path / "library"
    describe_calls: list[tuple[str, dict[str, str]]] = []
    install_called = False

    def _forbidden_install(*args: Any, **kwargs: Any) -> dict[str, str]:
        nonlocal install_called
        install_called = True
        raise AssertionError("GET or invalid POST must never invoke install_tts_engine")

    svc = WebService(
        lib,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_forbidden_install,
        tts_describe_install_fn=_make_fake_describe(calls=describe_calls),
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = _start_server(server)
    try:
        # GET watches selected engine only (default vieneu) and creates nothing on disk.
        status, _, raw = _http(server, "GET", "/api/tts/install")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        _assert_install_contract(body, expected_engine="vieneu")
        assert body["state"] == "idle"
        assert body["needed"] is True
        assert body["available"] is True
        assert body["job_id"] is None
        assert [eng for eng, _ in describe_calls] == ["vieneu"]
        assert not (lib / TTS_RUNTIME_DIRNAME).exists()

        # GET with explicit engine watches ONLY that engine.
        describe_calls.clear()
        status, _, raw = _http(server, "GET", "/api/tts/install?engine=kokoro")
        assert status == 200
        body = json.loads(raw.decode("utf-8"))
        _assert_install_contract(body, expected_engine="kokoro")
        assert [eng for eng, _ in describe_calls] == ["kokoro"]

        # GET with invalid engine -> 400
        status, _, raw = _http(server, "GET", "/api/tts/install?engine=unknown")
        assert status == 400
        assert json.loads(raw.decode("utf-8"))["code"] == "invalid_engine"

        # Non-loopback Host -> 403 on GET and POST
        status, _, _ = _http(server, "GET", "/api/tts/install", headers={"Host": "evil.example:80"})
        assert status == 403
        status, _, _ = _http(
            server,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu"},
            headers={"Host": "evil.example:80", "X-CSRF-Token": server.csrf_token},
        )
        assert status == 403

        # Missing CSRF / bad Origin / cross-site Sec-Fetch-Site -> 403
        status, _, raw = _http(server, "POST", "/api/tts/install", body={"engine": "vieneu"})
        assert status == 403
        assert json.loads(raw.decode("utf-8"))["code"] == "invalid_csrf_token"

        status, _, raw = _http(
            server,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu"},
            headers={"X-CSRF-Token": server.csrf_token, "Origin": "https://evil.example"},
        )
        assert status == 403
        assert json.loads(raw.decode("utf-8"))["code"] == "forbidden_origin"

        status, _, raw = _http(
            server,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu"},
            headers={
                "X-CSRF-Token": server.csrf_token,
                "Origin": server.url,
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert status == 403
        assert json.loads(raw.decode("utf-8"))["code"] == "forbidden_fetch_site"

        # Invalid POST bodies -> 400
        for bad_body, expected_code in (
            ({}, "invalid_engine"),
            ({"engine": ""}, "invalid_engine"),
            ({"engine": "bogus"}, "invalid_engine"),
            ({"engine": 123}, "invalid_engine"),
            ({"engine": "vieneu", "device": "tpu"}, "invalid_device"),
            ({"engine": "vieneu", "device": True}, "invalid_device"),
        ):
            status, _, raw = _http(server, "POST", "/api/tts/install", body=bad_body, auth=True)
            assert status == 400, f"Expected 400 for {bad_body}, got {status}"
            assert json.loads(raw.decode("utf-8"))["code"] == expected_code

        # Unsupported HTTP methods -> 405
        for method in ("PUT", "PATCH", "DELETE"):
            status, _, _ = _http(server, method, "/api/tts/install", auth=True)
            assert status == 405

        assert install_called is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def test_real_page_open_and_describe_zero_network_and_no_runtime_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Opening index/status/settings/voices/install with real describe_tts_install triggers zero network or writes."""
    import urllib.request

    def _forbid_network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Page load / GET endpoints must never perform network calls")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_network)

    lib = tmp_path / "library"
    proj_dir = _create_sample_project(lib)
    svc = WebService(
        lib,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = _start_server(server)
    try:
        for path in (
            "/",
            "/api/status",
            "/api/settings",
            "/api/tts/install",
            f"/api/projects/{quote(proj_dir.name)}/voices",
        ):
            st, _, raw = _http(server, "GET", path)
            assert st == 200, f"GET {path} failed with {st}: {raw!r}"

        # Verify tts_install shape in GET /api/projects/{id}/voices and GET /api/settings
        _, _, voices_raw = _http(server, "GET", f"/api/projects/{quote(proj_dir.name)}/voices")
        voices_json = json.loads(voices_raw.decode("utf-8"))
        _assert_install_contract(voices_json["tts_install"], expected_engine="vieneu")
        assert voices_json["tts_install"]["state"] == "idle"
        assert voices_json["tts_install"]["needed"] is True

        _, _, settings_raw = _http(server, "GET", "/api/settings")
        settings_json = json.loads(settings_raw.decode("utf-8"))
        _assert_install_contract(settings_json["tts"]["install"], expected_engine="vieneu")
        assert set(settings_json["tts"]["installs"].keys()) == {"vieneu", "omnivoice", "kokoro", "espeak", "supertonic"}
        for eng, info in settings_json["tts"]["installs"].items():
            _assert_install_contract(info, expected_engine=eng)

        assert not (lib / TTS_RUNTIME_DIRNAME).exists()
        assert not (lib / "token-usage.db").exists()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def test_install_flow_progress_persistence_and_unrelated_settings_preserved(tmp_path: Path) -> None:
    """One-click install for selected engine streams progress, validates, persists only that engine, preserves AI/other engines."""
    lib = tmp_path / "library"
    machine = JsonMachineSettings(lib / "web-settings.json")
    machine.set_many(
        {
            "quick/base_url": "http://127.0.0.1:19999/v1",
            "quick/model": "kept-ai-model",
            "tts/engine": "vieneu",
            "tts/profiles/kokoro/python": "/custom/kokoro/python",
            "tts/profiles/kokoro/model": "/custom/kokoro/model",
            "tts/profiles/kokoro/device": "cpu",
            "tts/profiles/kokoro/hf_cache": "",
        }
    )

    gate = threading.Event()
    started = threading.Event()
    recorded_args: list[dict[str, Any]] = []

    def _fake_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        recorded_args.append(
            {
                "engine": engine,
                "root": root,
                "existing": dict(existing),
                "device": device,
                "voice_dir": voice_dir,
            }
        )
        progress("downloading", 1024, 4096)
        started.set()
        assert gate.wait(timeout=5.0)
        assert not cancelled()
        profile = _create_fake_engine_files(root, engine, device=device)
        progress("complete", 4096, 4096)
        return profile

    secret_store: dict[str, str] = {}
    svc = WebService(
        lib,
        machine=machine,
        get_secret_fn=lambda url: secret_store.get(url, ""),
        set_secret_fn=lambda url, val: secret_store.__setitem__(url, str(val)),
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_fake_install,
        tts_describe_install_fn=_make_fake_describe(estimated_bytes=4096),
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, raw = _http(server, "POST", "/api/tts/install", body={"engine": "vieneu"}, auth=True)
        assert st == 202
        start_payload = json.loads(raw.decode("utf-8"))
        _assert_install_contract(start_payload, expected_engine="vieneu")
        assert start_payload["state"] == "installing"
        assert start_payload["job_id"] is not None
        job_id = start_payload["job_id"]

        assert started.wait(timeout=5.0)

        # Mid-install GET reports progress and same job_id.
        st_get, _, raw_get = _http(server, "GET", "/api/tts/install?engine=vieneu")
        assert st_get == 200
        mid = json.loads(raw_get.decode("utf-8"))
        _assert_install_contract(mid, expected_engine="vieneu")
        assert mid["state"] == "installing"
        assert mid["job_id"] == job_id
        assert mid["downloaded_bytes"] == 1024
        assert mid["total_bytes"] == 4096

        # Single-flight: second POST from another browser gets 202 with SAME job_id and does NOT start a second worker.
        st_dup, _, raw_dup = _http(server, "POST", "/api/tts/install", body={"engine": "vieneu"}, auth=True)
        assert st_dup == 202
        dup = json.loads(raw_dup.decode("utf-8"))
        assert dup["job_id"] == job_id
        assert len(recorded_args) == 1

        # Racing device change while installing -> 409 conflict.
        st_dev, _, raw_dev = _http(
            server,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu", "device": "cuda"},
            auth=True,
        )
        assert st_dev == 409
        assert json.loads(raw_dev.decode("utf-8"))["code"] == "tts_install_device_conflict"

        # Racing TTS settings save while installing -> 409 conflict; AI-only save still succeeds!
        st_tts_save, _, raw_tts_save = _http(
            server,
            "POST",
            "/api/settings",
            body={"scope": "global", "tts": {"engine": "kokoro"}},
            auth=True,
        )
        assert st_tts_save == 409
        assert json.loads(raw_tts_save.decode("utf-8"))["code"] == "tts_install_in_progress"

        st_ai_save, _, _ = _http(
            server,
            "POST",
            "/api/settings",
            body={
                "scope": "global",
                "ai": {"base_url": "http://127.0.0.1:19999/v1", "model": "updated-ai-model"},
            },
            auth=True,
        )
        assert st_ai_save == 200

        gate.set()

        def _is_ready() -> bool:
            _, _, r = _http(server, "GET", "/api/tts/install?engine=vieneu")
            return json.loads(r.decode("utf-8"))["state"] == "ready"

        _wait_for(_is_ready)

        # Verify persisted machine config: VieNeu activated & saved, Kokoro & AI untouched!
        snap = machine.snapshot()
        assert snap["tts/engine"] == "vieneu"
        assert snap["tts/python"] == snap["tts/profiles/vieneu/python"]
        assert Path(snap["tts/profiles/vieneu/python"]).is_file()
        assert Path(snap["tts/profiles/vieneu/model"]).is_dir()
        assert Path(snap["tts/profiles/vieneu/hf_cache"]).is_dir()
        assert snap["tts/profiles/kokoro/python"] == "/custom/kokoro/python"
        assert snap["tts/profiles/kokoro/model"] == "/custom/kokoro/model"
        assert snap["quick/model"] == "updated-ai-model"
        assert recorded_args[0]["root"] == (lib / TTS_RUNTIME_DIRNAME).resolve()
        assert recorded_args[0]["voice_dir"] == svc.omni_voice_dir

        # Subsequent POST returns 200 OK (already ready) and does NOT re-download.
        st_again, _, raw_again = _http(server, "POST", "/api/tts/install", body={"engine": "vieneu"}, auth=True)
        assert st_again == 200
        again = json.loads(raw_again.decode("utf-8"))
        _assert_install_contract(again, expected_engine="vieneu")
        assert again["state"] == "ready"
        assert again["needed"] is False
        assert len(recorded_args) == 1
    finally:
        gate.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def test_unsaved_kokoro_install_does_not_switch_active_vieneu_until_save(tmp_path: Path) -> None:
    """Installing non-active Kokoro while VieNeu is active persists Kokoro profile without switching active engine, and Save can activate it."""
    lib = tmp_path / "library"
    external_vieneu = _create_fake_engine_files(tmp_path / "ext-vieneu", "vieneu")
    machine = JsonMachineSettings(lib / "web-settings.json")
    machine.set_many(
        {
            "tts/engine": "vieneu",
            "tts/python": external_vieneu["python"],
            "tts/model": external_vieneu["model"],
            "tts/hf_cache": external_vieneu["hf_cache"],
            "tts/device": "cpu",
            "tts/profiles/vieneu/python": external_vieneu["python"],
            "tts/profiles/vieneu/model": external_vieneu["model"],
            "tts/profiles/vieneu/hf_cache": external_vieneu["hf_cache"],
            "tts/profiles/vieneu/device": "cpu",
        }
    )

    def _fake_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        return _create_fake_engine_files(root, engine, device=device)

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_fake_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, _ = _http(server, "POST", "/api/tts/install", body={"engine": "kokoro"}, auth=True)
        assert st == 202

        _wait_for(
            lambda: json.loads(_http(server, "GET", "/api/tts/install?engine=kokoro")[2].decode("utf-8"))["state"]
            == "ready"
        )

        # Active engine MUST remain VieNeu; top-level tts/* untouched; Kokoro profile populated!
        snap = machine.snapshot()
        assert snap["tts/engine"] == "vieneu"
        assert snap["tts/python"] == external_vieneu["python"]
        assert snap["tts/model"] == external_vieneu["model"]
        assert Path(snap["tts/profiles/kokoro/python"]).is_file()
        assert Path(snap["tts/profiles/kokoro/model"]).is_dir()

        st_s, _, raw_s = _http(server, "GET", "/api/settings")
        assert st_s == 200
        settings_before = json.loads(raw_s.decode("utf-8"))
        assert settings_before["tts"]["engine"] == "vieneu"
        assert settings_before["tts"]["profiles"]["kokoro"]["model"] == snap["tts/profiles/kokoro/model"]
        assert settings_before["tts"]["installs"]["kokoro"]["state"] == "ready"

        # Now user explicitly clicks Save for Kokoro -> activates using the newly installed Kokoro paths!
        st_save, _, raw_save = _http(
            server,
            "POST",
            "/api/settings",
            body={"scope": "global", "tts": {"engine": "kokoro"}},
            auth=True,
        )
        assert st_save == 200
        settings_after = json.loads(raw_save.decode("utf-8"))
        assert settings_after["tts"]["engine"] == "kokoro"
        assert machine.snapshot()["tts/engine"] == "kokoro"
        assert machine.snapshot()["tts/model"] == snap["tts/profiles/kokoro/model"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def test_unsaved_kokoro_on_fresh_default_vieneu_does_not_silently_switch(tmp_path: Path) -> None:
    """Even when tts/engine was never saved (default VieNeu), installing Kokoro must not silently switch active engine."""
    lib = tmp_path / "library"
    machine = JsonMachineSettings(lib / "web-settings.json")

    def _fake_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        return _create_fake_engine_files(root, engine, device=device)

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_fake_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        st, _ = svc.start_tts_install(engine="kokoro")
        assert st == 202
        _wait_for(lambda: svc.get_tts_install_status(engine="kokoro")["state"] == "ready")

        settings = svc.get_settings()
        assert settings["tts"]["engine"] == "vieneu"
        assert Path(settings["tts"]["profiles"]["kokoro"]["model"]).is_dir()

        saved = svc.save_settings({"scope": "global", "tts": {"engine": "kokoro"}})
        assert saved["tts"]["engine"] == "kokoro"
        assert saved["readiness"]["tts_engine"] == "kokoro"
    finally:
        svc.close()


def test_existing_external_installation_and_omni_presets_respected(tmp_path: Path) -> None:
    """Existing valid external install returns 200 without re-downloading; OmniVoice no-preset & Japanese target recommendations work cleanly."""
    lib = tmp_path / "library"
    ext_omni = _create_fake_engine_files(tmp_path / "external-omni", "omnivoice")
    ext_vieneu = _create_fake_engine_files(tmp_path / "external-vieneu", "vieneu")

    # Create a user OmniVoice preset in library/omnivoice-voices that must remain untouched.
    preset_dir = lib / "omnivoice-voices" / "user_voice_1"
    preset_dir.mkdir(parents=True, exist_ok=True)
    preset_meta = preset_dir / "voice.json"
    preset_meta.write_text('{"label":"Custom","language":"vi","text":"Xin chào"}', encoding="utf-8")

    install_calls = 0

    def _never_install(*args: Any, **kwargs: Any) -> dict[str, str]:
        nonlocal install_calls
        install_calls += 1
        raise AssertionError("Existing valid external installation must not be re-downloaded")

    # Case 1: Existing external OmniVoice via installed_tts_fn
    svc_omni = WebService(
        lib,
        machine=_FakeMachine({"tts/engine": "omnivoice"}),
        installed_tts_fn=lambda eng: ext_omni if eng == "omnivoice" else {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_never_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        st, payload = svc_omni.start_tts_install(engine="omnivoice")
        assert st == 200
        _assert_install_contract(payload, expected_engine="omnivoice")
        assert payload["state"] == "ready"
        assert payload["needed"] is False
        assert install_calls == 0
        assert preset_meta.read_text(encoding="utf-8") == '{"label":"Custom","language":"vi","text":"Xin chào"}'
        assert not (lib / TTS_RUNTIME_DIRNAME).exists()
    finally:
        svc_omni.close()

    # Case 2: OmniVoice model installed, NO presets -> voices panel reports ready/needed=False (no re-download!)
    lib_empty_omni = tmp_path / "lib-empty-omni"
    proj_omni = _create_sample_project(lib_empty_omni, "omni-book", target_language="vi")
    svc_empty_omni = WebService(
        lib_empty_omni,
        machine=_FakeMachine({"tts/engine": "omnivoice"}),
        installed_tts_fn=lambda eng: ext_omni if eng == "omnivoice" else {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_never_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    server_omni = create_server(library_dir=lib_empty_omni, port=0, service=svc_empty_omni)
    t_omni = _start_server(server_omni)
    try:
        st, _, raw = _http(server_omni, "GET", f"/api/projects/{quote(proj_omni.name)}/voices")
        assert st == 200
        voices = json.loads(raw.decode("utf-8"))
        _assert_install_contract(voices["tts_install"], expected_engine="omnivoice")
        assert voices["tts_install"]["state"] == "ready"
        assert voices["tts_install"]["needed"] is False
        assert "không cần tải lại" in voices["tts_install"]["message"].lower()
    finally:
        server_omni.shutdown()
        server_omni.server_close()
        t_omni.join(timeout=5.0)

    # Case 3: Only VieNeu installed, supported Japanese target ('ja'):
    # - Project voices panel recommends installing eSpeak NG for 'ja' (idle, needed=True) rather than stranding on VieNeu.
    # - Already-installed-but-incompatible VieNeu still reports ready/needed=False and is never re-downloaded.
    lib_lang = tmp_path / "lib-lang"
    proj_ja = _create_sample_project(lib_lang, "ja-book", target_language="ja")
    svc_lang = WebService(
        lib_lang,
        machine=_FakeMachine({"tts/engine": "vieneu"}),
        installed_tts_fn=lambda eng: ext_vieneu if eng == "vieneu" else {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_never_install,
        tts_describe_install_fn=_make_fake_describe(
            available_engines={"vieneu", "omnivoice", "kokoro", "espeak"}
        ),
    )
    server_lang = create_server(library_dir=lib_lang, port=0, service=svc_lang)
    t_lang = _start_server(server_lang)
    try:
        st, _, raw = _http(server_lang, "GET", f"/api/projects/{quote(proj_ja.name)}/voices")
        assert st == 200
        voices = json.loads(raw.decode("utf-8"))
        assert voices["engine"] == "espeak"
        assert voices["tts_ready"] is False
        _assert_install_contract(voices["tts_install"], expected_engine="espeak")
        assert voices["tts_install"]["state"] == "idle"
        assert voices["tts_install"]["needed"] is True
        assert voices["tts_install"]["available"] is True

        # Installed-engine status vs project target: VieNeu itself is installed and must never advertise re-download.
        vieneu_ja_status = svc_lang.get_tts_install_status(engine="vieneu", target_language="ja")
        _assert_install_contract(vieneu_ja_status, expected_engine="vieneu")
        assert vieneu_ja_status["state"] == "ready"
        assert vieneu_ja_status["needed"] is False
        assert "ja" in vieneu_ja_status["message"].lower()

        st_get_v, _, raw_get_v = _http(server_lang, "GET", "/api/tts/install?engine=vieneu")
        assert st_get_v == 200
        get_v_payload = json.loads(raw_get_v.decode("utf-8"))
        _assert_install_contract(get_v_payload, expected_engine="vieneu")
        assert get_v_payload["state"] == "ready"
        assert get_v_payload["needed"] is False

        st_start_v, payload_start_v = svc_lang.start_tts_install(engine="vieneu")
        assert st_start_v == 200
        _assert_install_contract(payload_start_v, expected_engine="vieneu")
        assert payload_start_v["state"] == "ready"
        assert payload_start_v["needed"] is False
        assert install_calls == 0
    finally:
        server_lang.shutdown()
        server_lang.server_close()
        t_lang.join(timeout=5.0)


def test_failed_partial_install_does_not_persist_and_allows_retry(tmp_path: Path) -> None:
    """Network error or incomplete/unvalidated install leaves machine config untouched and supports clean retry."""
    lib = tmp_path / "library"
    machine = JsonMachineSettings(lib / "web-settings.json")
    machine.setValue("quick/model", "keep-me")
    attempt = 0

    def _flaky_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        nonlocal attempt
        attempt += 1
        progress("downloading", 500, 4000)
        if attempt == 1:
            raise TtsInstallError("Mất kết nối mạng giữa chừng.")
        if attempt == 2:
            # Partial/broken return: model directory does not exist -> must fail validation & not persist!
            return {
                "python": sys.executable,
                "model": str(root / "missing-model-dir"),
                "hf_cache": str(root / "missing-cache-dir"),
                "device": device,
            }
        return _create_fake_engine_files(root, engine, device=device)

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_flaky_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        # Attempt 1: installer raises TtsInstallError
        st1, j1 = svc.start_tts_install(engine="vieneu")
        assert st1 == 202
        _wait_for(lambda: svc.get_tts_install_status(engine="vieneu")["state"] == "error")
        err1 = svc.get_tts_install_status(engine="vieneu")
        _assert_install_contract(err1, expected_engine="vieneu")
        assert err1["needed"] is True
        assert "Mất kết nối" in err1["message"]
        assert "tts/profiles/vieneu/python" not in machine.snapshot()
        assert machine.snapshot()["quick/model"] == "keep-me"

        # Attempt 2: installer returns broken/partial paths -> post-validation rejects without persisting
        st2, j2 = svc.start_tts_install(engine="vieneu")
        assert st2 == 202
        assert j2["job_id"] != j1["job_id"]
        _wait_for(lambda: svc.get_tts_install_status(engine="vieneu")["state"] == "error")
        assert "tts/profiles/vieneu/python" not in machine.snapshot()

        # Attempt 3: succeeds and persists!
        st3, j3 = svc.start_tts_install(engine="vieneu")
        assert st3 == 202
        assert j3["job_id"] != j2["job_id"]
        _wait_for(lambda: svc.get_tts_install_status(engine="vieneu")["state"] == "ready")
        assert Path(machine.snapshot()["tts/profiles/vieneu/model"]).is_dir()
    finally:
        svc.close()


def test_service_close_cancels_active_install_cleanly(tmp_path: Path) -> None:
    """service.close() sets cancelled(), waits for worker exit, persists nothing, and releases locks."""
    lib = tmp_path / "library"
    machine = JsonMachineSettings(lib / "web-settings.json")
    entered = threading.Event()
    saw_cancel = threading.Event()

    def _cancellable_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        progress("downloading", 128, 2048)
        entered.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if cancelled():
                saw_cancel.set()
                raise TtsInstallCancelledError("cancelled")
            time.sleep(0.01)
        raise AssertionError("Install worker did not observe cancellation")

    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_install_fn=_cancellable_install,
        tts_describe_install_fn=_make_fake_describe(),
    )
    st, _ = svc.start_tts_install(engine="vieneu")
    assert st == 202
    assert entered.wait(timeout=5.0)

    svc.close(wait_seconds=3.0)
    assert saw_cancel.is_set()
    assert not svc.is_tts_install_active()
    assert machine.snapshot() == {}

    # Verify lock file was released so another lock acquisition succeeds immediately.
    lock_path = svc.tts_runtime_dir / ".web-install-vieneu.lock"
    handle = _hold_os_lock(lock_path)
    _release_os_lock(handle)


def test_interprocess_lock_and_live_pipeline_mutual_exclusion(tmp_path: Path) -> None:
    """Inter-process file lock blocks concurrent installs; live TTS pipeline and TTS install mutually exclude."""
    lib = tmp_path / "library"
    proj_dir = _create_sample_project(lib, "pipeline-book")
    ext_kokoro = _create_fake_engine_files(tmp_path / "ext-kokoro", "kokoro")

    # 1. Inter-process file lock test
    svc_lock = WebService(
        lib,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_describe_install_fn=_make_fake_describe(),
    )
    server_lock = create_server(library_dir=lib, port=0, service=svc_lock)
    t_lock = _start_server(server_lock)
    lock_handle = _hold_os_lock(svc_lock.tts_runtime_dir / ".web-install-vieneu.lock")
    try:
        st, _, raw = _http(server_lock, "POST", "/api/tts/install", body={"engine": "vieneu"}, auth=True)
        assert st == 409
        assert json.loads(raw.decode("utf-8"))["code"] == "tts_install_locked"
    finally:
        _release_os_lock(lock_handle)
        server_lock.shutdown()
        server_lock.server_close()
        t_lock.join(timeout=5.0)

    # 2. Live pipeline owning TTS blocks POST /api/tts/install with 409 tts_busy_pipeline
    pipeline_entered = threading.Event()
    pipeline_release = threading.Event()

    def _blocking_assign_voices(*args: Any, **kwargs: Any) -> list[Voice]:
        pipeline_entered.set()
        pipeline_release.wait(timeout=5.0)
        return [Voice(id="v1", label="Voice 1", language="vi")]

    # Seed analyzed+translated span so voices phase can start cleanly.
    with Project(proj_dir) as proj:
        ch = proj.chapters()[0]
        from story_audiobook.projects.store import AnalysisSpan

        with proj.script_transaction():
            proj.apply_analysis(
                ch.id,
                0,
                len(ch.text),
                [AnalysisSpan(0, len(ch.text), "narrator", "SYS_NARRATOR")],
                [],
                {},
            )
            span = proj.spans(ch.id)[0]
            proj.set_translation(span.id, "vi", ch.text)

    machine_ready = _FakeMachine(
        {
            "tts/engine": "kokoro",
            "tts/python": ext_kokoro["python"],
            "tts/model": ext_kokoro["model"],
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": ext_kokoro["python"],
            "tts/profiles/kokoro/model": ext_kokoro["model"],
            "tts/profiles/kokoro/device": "cpu",
        }
    )
    svc_pipe = WebService(
        lib,
        machine=machine_ready,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: "ffmpeg",
        assign_voices_fn=_blocking_assign_voices,
        tts_describe_install_fn=_make_fake_describe(),
    )
    server_pipe = create_server(library_dir=lib, port=0, service=svc_pipe)
    t_pipe = _start_server(server_pipe)
    try:
        st_run, _, raw_run = _http(
            server_pipe,
            "POST",
            f"/api/projects/{quote(proj_dir.name)}/run",
            body={
                "mode": "single",
                "phase": "assign_voices",
                "voice_strategy": "local",
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_run == 202, raw_run
        assert pipeline_entered.wait(timeout=5.0)

        # Installing any TTS while live TTS pipeline runs -> 409 tts_busy_pipeline
        st_inst, _, raw_inst = _http(
            server_pipe,
            "POST",
            "/api/tts/install",
            body={"engine": "vieneu"},
            auth=True,
        )
        assert st_inst == 409
        assert json.loads(raw_inst.decode("utf-8"))["code"] == "tts_busy_pipeline"
    finally:
        pipeline_release.set()
        server_pipe.shutdown()
        server_pipe.server_close()
        t_pipe.join(timeout=5.0)

    # 3. Active TTS install blocks TTS-needing pipeline run with 409 tts_install_in_progress
    inst_entered = threading.Event()
    inst_release = threading.Event()

    def _blocking_install(
        engine: str,
        *,
        root: Path,
        existing: dict[str, str],
        device: str,
        voice_dir: Path,
        progress: Callable[[str, int, int | None], None],
        cancelled: Callable[[], bool],
    ) -> dict[str, str]:
        inst_entered.set()
        while not inst_release.is_set() and not cancelled():
            time.sleep(0.01)
        if cancelled():
            raise TtsInstallCancelledError("cancelled")
        return _create_fake_engine_files(root, engine, device=device)

    def _force_describe(engine: str, *, profile: dict[str, str]) -> dict[str, Any]:
        return {
            "available": True,
            "needed": True,
            "reason": f"force-install-{engine}",
            "estimated_bytes": 1024,
        }

    svc_rev = WebService(
        lib,
        machine=machine_ready,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: "ffmpeg",
        assign_voices_fn=lambda *a, **kw: [Voice(id="v1", label="Voice 1", language="vi")],
        tts_install_fn=_blocking_install,
        tts_describe_install_fn=_force_describe,
    )
    server_rev = create_server(library_dir=lib, port=0, service=svc_rev)
    t_rev = _start_server(server_rev)
    try:
        st_i, _, _ = _http(server_rev, "POST", "/api/tts/install", body={"engine": "kokoro"}, auth=True)
        assert st_i == 202
        assert inst_entered.wait(timeout=5.0)

        st_r, _, raw_r = _http(
            server_rev,
            "POST",
            f"/api/projects/{quote(proj_dir.name)}/run",
            body={
                "mode": "single",
                "phase": "assign_voices",
                "voice_strategy": "local",
                "expected_run_number": 1,
            },
            auth=True,
        )
        assert st_r == 409
        assert json.loads(raw_r.decode("utf-8"))["code"] == "tts_install_in_progress"

        # Voice catalog refresh also blocked with 409 while that engine installs.
        st_cat, _, raw_cat = _http(
            server_rev,
            "POST",
            f"/api/projects/{quote(proj_dir.name)}/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_cat == 409
        assert json.loads(raw_cat.decode("utf-8"))["code"] == "tts_install_in_progress"
    finally:
        inst_release.set()
        server_rev.shutdown()
        server_rev.server_close()
        t_rev.join(timeout=5.0)


def test_unavailable_engine_returns_400_and_cli_startup_works() -> None:
    """Unavailable install plan returns 400 and CLI/module entry points start cleanly."""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    for args in (
        [sys.executable, "-m", "story_audiobook", "--help"],
        [sys.executable, "-m", "story_audiobook.web", "--help"],
        [sys.executable, "-c", "import story_audiobook.app as app; assert callable(app.main)"],
    ):
        proc = subprocess.run(args, capture_output=True, encoding="utf-8", timeout=15, env=env, check=False)
        assert proc.returncode == 0, proc.stderr


def test_unavailable_install_plan_rejected_with_400(tmp_path: Path) -> None:
    """POST /api/tts/install returns 400 tts_install_unavailable when describe reports available=False."""
    lib = tmp_path / "library"
    svc = WebService(
        lib,
        machine=_FakeMachine(),
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: None,
        tts_describe_install_fn=_make_fake_describe(available_engines=set()),
    )
    server = create_server(library_dir=lib, port=0, service=svc)
    thread = _start_server(server)
    try:
        st, _, raw = _http(server, "POST", "/api/tts/install", body={"engine": "kokoro"}, auth=True)
        assert st == 400
        err = json.loads(raw.decode("utf-8"))
        assert err["code"] == "tts_install_unavailable"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)


def test_blank_saved_paths_reconcile_across_worker_voices_settings_and_install(tmp_path: Path) -> None:
    """Legacy/incomplete blank saved paths reuse detected defaults consistently without writing on GET or switching engines."""
    lib = tmp_path / "library"
    proj_dir = _create_sample_project(lib, "blank-saved-book", target_language="vi")
    bundled_vieneu = _create_fake_engine_files(tmp_path / "bundled-vieneu", "vieneu")
    bundled_kokoro = _create_fake_engine_files(tmp_path / "bundled-kokoro", "kokoro")

    # 1. Exact repro: machine has tts/engine='vieneu', tts/python='', tts/model='' alongside valid bundled VieNeu.
    initial_vieneu_values = {
        "tts/engine": "vieneu",
        "tts/python": "",
        "tts/model": "",
    }
    machine_vieneu = _FakeMachine(initial_vieneu_values)
    def installed_fn_vieneu(eng: str) -> dict[str, str]:
        return bundled_vieneu if eng == "vieneu" else {}

    cfg = resolve_tts_config(machine_vieneu, installed_fn_vieneu, omni_voice_dir=lib / "omnivoice-voices")
    assert cfg.engine == "vieneu"
    assert str(cfg.python) == bundled_vieneu["python"]
    assert str(cfg.model) == bundled_vieneu["model"]
    assert cfg.hf_cache is not None and str(cfg.hf_cache) == bundled_vieneu["hf_cache"]

    svc = WebService(
        lib,
        machine=machine_vieneu,
        installed_tts_fn=installed_fn_vieneu,
        which_fn=lambda _cmd: "ffmpeg",
        tts_describe_install_fn=_make_fake_describe(),
    )
    controller = WebStudioController(
        svc,
        load_catalog_fn=lambda _cfg, _lang: [Voice(id="vn-1", label="Giọng Việt 1", language="vi")],
    )
    server = create_server(library_dir=lib, port=0, service=svc, studio_controller=controller)
    thread = _start_server(server)
    try:
        st_inst, _, raw_inst = _http(server, "GET", "/api/tts/install")
        assert st_inst == 200
        inst_json = json.loads(raw_inst.decode("utf-8"))
        _assert_install_contract(inst_json, expected_engine="vieneu")
        assert inst_json["state"] == "ready"
        assert inst_json["needed"] is False

        st_v, _, raw_v = _http(server, "GET", f"/api/projects/{quote(proj_dir.name)}/voices")
        assert st_v == 200
        voices_json = json.loads(raw_v.decode("utf-8"))
        assert voices_json["engine"] == "vieneu"
        assert voices_json["tts_ready"] is True
        assert voices_json["tts_error"] == ""
        assert voices_json["tts_install"]["state"] == "ready"
        assert voices_json["tts_install"]["needed"] is False

        st_s, _, raw_s = _http(server, "GET", "/api/settings")
        assert st_s == 200
        settings_json = json.loads(raw_s.decode("utf-8"))
        assert settings_json["tts"]["engine"] == "vieneu"
        assert settings_json["tts"]["profiles"]["vieneu"]["python"] == bundled_vieneu["python"]
        assert settings_json["tts"]["profiles"]["vieneu"]["model"] == bundled_vieneu["model"]
        assert settings_json["tts"]["profiles"]["vieneu"]["hf_cache"] == bundled_vieneu["hf_cache"]
        tts_comp = next(c for c in settings_json["readiness"]["components"] if c["key"] == "tts")
        assert tts_comp["state"] == "configured"

        # Read-only GET endpoints must NEVER mutate machine settings.
        assert machine_vieneu.snapshot() == initial_vieneu_values

        # Actual voice catalog refresh works end-to-end with the reconciled config!
        st_ref, _, raw_ref = _http(
            server,
            "POST",
            f"/api/projects/{quote(proj_dir.name)}/voices/catalog/refresh",
            body={"expected_run_number": 1},
            auth=True,
        )
        assert st_ref == 200
        ref_json = json.loads(raw_ref.decode("utf-8"))
        assert ref_json["catalog_loaded"] is True
        assert ref_json["catalog_count"] == 1
        assert ref_json["catalog_voices"][0]["id"] == "vn-1"

        # POST /api/tts/install agrees: already ready (200), no re-download.
        st_post, _, raw_post = _http(server, "POST", "/api/tts/install", body={"engine": "vieneu"}, auth=True)
        assert st_post == 200
        assert json.loads(raw_post.decode("utf-8"))["state"] == "ready"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)

    # 2. Manually installed Kokoro with blank saved paths + saved device='cuda' -> stays Kokoro, keeps device='cuda'.
    machine_kokoro = _FakeMachine(
        {
            "tts/engine": "kokoro",
            "tts/profiles/kokoro/python": "",
            "tts/profiles/kokoro/model": "",
            "tts/profiles/kokoro/device": "cuda",
            "tts/python": "",
            "tts/model": "",
            "tts/device": "cuda",
        }
    )
    def installed_fn_kokoro(eng: str) -> dict[str, str]:
        return bundled_kokoro if eng == "kokoro" else {}
    kokoro_cfg = resolve_tts_config(machine_kokoro, installed_fn_kokoro, omni_voice_dir=lib / "omnivoice-voices")
    assert kokoro_cfg.engine == "kokoro"
    assert str(kokoro_cfg.python) == bundled_kokoro["python"]
    assert str(kokoro_cfg.model) == bundled_kokoro["model"]
    assert kokoro_cfg.device == "cuda"

    svc_kokoro = WebService(
        lib,
        machine=machine_kokoro,
        installed_tts_fn=installed_fn_kokoro,
        which_fn=lambda _cmd: "ffmpeg",
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        st_k = svc_kokoro.get_tts_install_status()
        assert st_k["engine"] == "kokoro"
        assert st_k["state"] == "ready"
        assert st_k["needed"] is False
        assert svc_kokoro.get_settings()["tts"]["profiles"]["kokoro"]["device"] == "cuda"
    finally:
        svc_kokoro.close()

    # 3. Blank saved VieNeu when VieNeu is NOT installed but Kokoro IS installed -> stays VieNeu, missing + needed=True (no silent switch, no dead end).
    machine_missing_vieneu = _FakeMachine(
        {
            "tts/engine": "vieneu",
            "tts/python": "",
            "tts/model": "",
        }
    )
    svc_missing = WebService(
        lib,
        machine=machine_missing_vieneu,
        installed_tts_fn=installed_fn_kokoro,
        which_fn=lambda _cmd: "ffmpeg",
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        with pytest.raises(ValueError):
            resolve_tts_config(machine_missing_vieneu, installed_fn_kokoro, omni_voice_dir=lib / "omnivoice-voices")
        st_mv = svc_missing.get_tts_install_status()
        assert st_mv["engine"] == "vieneu"
        assert st_mv["state"] == "idle"
        assert st_mv["needed"] is True
        settings_mv = svc_missing.get_settings()
        assert settings_mv["tts"]["engine"] == "vieneu"
        assert settings_mv["readiness"]["tts_engine"] == "vieneu"
        assert settings_mv["tts"]["installs"]["kokoro"]["state"] == "ready"
        assert machine_missing_vieneu.snapshot() == {"tts/engine": "vieneu", "tts/python": "", "tts/model": ""}
    finally:
        svc_missing.close()

    # 4. Custom non-empty broken paths are NEVER silently overwritten by bundled defaults; worker & install status both report not ready.
    machine_custom_broken = _FakeMachine(
        {
            "tts/engine": "vieneu",
            "tts/python": str(tmp_path / "custom-missing" / "python.exe"),
            "tts/model": str(tmp_path / "custom-missing" / "model"),
            "tts/hf_cache": str(tmp_path / "custom-missing" / "cache"),
        }
    )
    svc_broken = WebService(
        lib,
        machine=machine_custom_broken,
        installed_tts_fn=installed_fn_vieneu,
        which_fn=lambda _cmd: "ffmpeg",
        tts_describe_install_fn=_make_fake_describe(),
    )
    try:
        with pytest.raises(ValueError):
            resolve_tts_config(machine_custom_broken, installed_fn_vieneu, omni_voice_dir=lib / "omnivoice-voices")
        st_b = svc_broken.get_tts_install_status()
        assert st_b["engine"] == "vieneu"
        assert st_b["state"] == "idle"
        assert st_b["needed"] is True
        assert svc_broken.get_settings()["tts"]["profiles"]["vieneu"]["python"] == str(
            tmp_path / "custom-missing" / "python.exe"
        )
    finally:
        svc_broken.close()

    # 5. Partial blank field alongside custom valid python -> preserves custom python and reuses detected model/hf_cache.
    custom_py = tmp_path / "custom-py" / "python.exe"
    custom_py.parent.mkdir(parents=True, exist_ok=True)
    custom_py.write_bytes(b"custom-python")
    machine_partial = _FakeMachine(
        {
            "tts/engine": "vieneu",
            "tts/python": str(custom_py),
            "tts/model": "",
        }
    )
    partial_cfg = resolve_tts_config(machine_partial, installed_fn_vieneu, omni_voice_dir=lib / "omnivoice-voices")
    assert str(partial_cfg.python) == str(custom_py.resolve())
    assert str(partial_cfg.model) == bundled_vieneu["model"]
    assert partial_cfg.hf_cache is not None and str(partial_cfg.hf_cache) == bundled_vieneu["hf_cache"]


def test_resolve_engine_tts_config_rejects_blank_model_without_walking_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd = tmp_path / "cwd-with-noise"
    noise = cwd / "unrelated"
    noise.mkdir(parents=True)
    for idx in range(50):
        (noise / f"noise-{idx:03d}.dat").write_bytes(b"x" * 128)
    monkeypatch.chdir(cwd)

    hf_cache = tmp_path / "hf"
    hf_cache.mkdir()
    lib = tmp_path / "lib"
    lib.mkdir()
    machine = _FakeMachine(
        {
            "tts/engine": "vieneu",
            "tts/profiles/vieneu/python": sys.executable,
            "tts/profiles/vieneu/model": "",
            "tts/profiles/vieneu/hf_cache": str(hf_cache),
            "tts/profiles/vieneu/device": "cpu",
        }
    )
    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: "ffmpeg",
    )
    try:
        with pytest.raises(ValueError, match="thư mục mô hình"):
            svc.resolve_engine_tts_config("vieneu")
    finally:
        svc.close()


def test_get_tts_install_status_rejects_corrupt_model_and_distinguishes_probed_vs_marker(
    tmp_path: Path,
) -> None:
    from story_audiobook.pipeline.readiness import tts_signature
    from story_audiobook.speech import tts_installer, tts_manifests

    lib = tmp_path / "lib"
    lib.mkdir()
    omni_env = tmp_path / "omni-venv"
    omni_py = omni_env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    omni_py.parent.mkdir(parents=True)
    omni_py.write_bytes(b"py")
    sp = omni_env / ("Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages")
    for pkg in ("omnivoice", "torch", "transformers", "safetensors", "soundfile"):
        (sp / pkg).mkdir(parents=True)
        (sp / pkg / "__init__.py").write_text("", encoding="utf-8")
    (omni_env / tts_installer._READY_MARKER).write_text(  # pyright: ignore[reportPrivateUsage]
        json.dumps({"engine": "omnivoice", "device": "cpu"}), encoding="utf-8"
    )

    omni_model = tmp_path / "models" / "OmniVoice"
    for art in tts_manifests.ENGINE_SPECS["omnivoice"].plans["cpu"].direct_files:
        dst = omni_model / art.rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"{}" if dst.suffix == ".json" else b"weights")

    # Seed one valid Vietnamese preset so OmniVoice catalog is non-empty
    preset_dir = lib / "omnivoice-voices" / ("a" * 32)
    preset_dir.mkdir(parents=True)
    (preset_dir / "reference.wav").write_bytes(b"RIFF" + b"\x00" * 64)
    (preset_dir / "voice.json").write_text(
        json.dumps({"label": "Lan", "language": "vi", "text": "Xin chào."}),
        encoding="utf-8",
    )

    machine = _FakeMachine(
        {
            "tts/engine": "omnivoice",
            "tts/profiles/omnivoice/python": str(omni_py),
            "tts/profiles/omnivoice/model": str(omni_model),
            "tts/profiles/omnivoice/device": "cpu",
        }
    )
    svc = WebService(
        lib,
        machine=machine,
        installed_tts_fn=lambda _eng: {},
        which_fn=lambda _cmd: "ffmpeg",
    )
    try:
        # 1. Valid marker, NOT yet live-probed -> keeps contract, distinguishes unprobed marker in message
        st_marker = svc.get_tts_install_status(engine="omnivoice")
        _assert_install_contract(st_marker, expected_engine="omnivoice")
        assert st_marker["state"] == "ready"
        assert st_marker["needed"] is False
        assert "chưa kiểm tra nạp" in st_marker["message"].lower()

        # 2. After explicit live probe records readiness/tts_verified -> upgrades message to verified ready
        sig = tts_signature("omnivoice", str(omni_py), str(omni_model), "cpu", "")
        machine.setValue("readiness/tts_verified", sig)
        st_probed = svc.get_tts_install_status(engine="omnivoice")
        _assert_install_contract(st_probed, expected_engine="omnivoice")
        assert st_probed["state"] == "ready"
        assert "đã kiểm tra hoạt động" in st_probed["message"].lower()

        # 3. Corrupt root config.json -> must NOT report ready even if tts_verified was previously set
        (omni_model / "config.json").write_text("{", encoding="utf-8")
        st_corrupt = svc.get_tts_install_status(engine="omnivoice")
        _assert_install_contract(st_corrupt, expected_engine="omnivoice")
        assert st_corrupt["state"] == "idle"
        assert st_corrupt["needed"] is True
        assert "config.json" in st_corrupt["message"]
    finally:
        svc.close()


def test_get_project_detail_default_startup_blank_model_never_hashes_cwd_and_allows_complete_alternate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """RC-19b: default startup/get_project_detail must never coerce blank model='' to Path('.')/cwd."""
    from story_audiobook.web.config import evaluate_web_readiness

    # Synthetic cwd filled with unrelated files; any open() inside it proves a cwd walk regression.
    fake_cwd = tmp_path / "synthetic-cwd"
    noise_dir = fake_cwd / "unrelated-worktree"
    noise_dir.mkdir(parents=True)
    for idx in range(200):
        (noise_dir / f"file-{idx:04d}.dat").write_bytes(b"z" * 512)
    monkeypatch.chdir(fake_cwd)

    hf_cache = tmp_path / "hf-cache"
    hf_cache.mkdir()
    lib = tmp_path / "library"
    proj_dir = _create_sample_project(lib)

    unrelated_opens = 0
    noise_prefix = str(noise_dir)

    def _audit_open(event: str, args: tuple[Any, ...]) -> None:
        nonlocal unrelated_opens
        if event == "open" and args and isinstance(args[0], str) and args[0].startswith(noise_prefix):
            unrelated_opens += 1

    sys.addaudithook(_audit_open)

    class _EmptyReader:
        def setting(self, _name: str, default: str = "") -> str:
            return default

    # 1. Default startup: valid VieNeu interpreter + hf_cache, missing/blank model, no complete alternate
    incomplete_vieneu = {
        "python": sys.executable,
        "model": "",
        "hf_cache": str(hf_cache),
        "device": "cpu",
    }
    machine_default = JsonMachineSettings(lib / "web-settings-default.json")
    lookup_incomplete = lambda eng: incomplete_vieneu if eng == "vieneu" else {}  # noqa: E731

    with pytest.raises(ValueError, match="thư mục mô hình"):
        resolve_tts_config(machine_default, lookup_incomplete, omni_voice_dir=lib / "omnivoice-voices")

    readiness_missing = evaluate_web_readiness(
        _EmptyReader(),
        machine_default,
        lookup_incomplete,
        omni_voice_dir=lib / "omnivoice-voices",
        which_fn=lambda _cmd: "ffmpeg",
    )
    assert readiness_missing.tts_engine == "vieneu"
    assert readiness_missing.tts.state == "missing"

    svc_incomplete = WebService(
        lib,
        machine=machine_default,
        installed_tts_fn=lookup_incomplete,
        which_fn=lambda _cmd: "ffmpeg",
        get_secret_fn=lambda _k: "",
        set_secret_fn=lambda *_a: None,
    )
    try:
        detail = svc_incomplete.get_project_detail(proj_dir.name)
        assert detail["id"] == proj_dir.name
        assert unrelated_opens == 0
        # No bogus/synthetic voice catalog derived from cwd
        snap = svc_incomplete._read_tts_catalog_snapshot("vi")  # pyright: ignore[reportPrivateUsage]
        assert snap.identity == ""
        assert snap.catalog_loaded is False
        assert snap.base_voice_ids == frozenset()
    finally:
        svc_incomplete.close()

    # Prepare a genuinely complete alternate OmniVoice bundle + one Vietnamese preset
    omni_model = tmp_path / "models" / "OmniVoice"
    (omni_model / "audio_tokenizer").mkdir(parents=True)
    (omni_model / "config.json").write_text("{}", encoding="utf-8")
    preset_dir = lib / "omnivoice-voices" / ("b" * 32)
    preset_dir.mkdir(parents=True)
    (preset_dir / "reference.wav").write_bytes(b"RIFF" + b"\x00" * 64)
    (preset_dir / "voice.json").write_text(
        json.dumps({"label": "Minh", "language": "vi", "text": "Xin chào."}),
        encoding="utf-8",
    )
    complete_omni = {
        "python": sys.executable,
        "model": str(omni_model),
        "hf_cache": "",
        "device": "cpu",
    }

    def _lookup_with_alternate(eng: str) -> dict[str, str]:
        if eng == "vieneu":
            return incomplete_vieneu
        if eng == "omnivoice":
            return complete_omni
        return {}

    # 2. Explicit engine blank profile -> retains VieNeu setup guidance (does not silently switch)
    machine_explicit_blank = JsonMachineSettings(lib / "web-settings-explicit.json")
    machine_explicit_blank.set_many({"tts/engine": "vieneu", "tts/python": "", "tts/model": ""})
    with pytest.raises(ValueError, match="thư mục mô hình"):
        resolve_tts_config(
            machine_explicit_blank,
            _lookup_with_alternate,
            omni_voice_dir=lib / "omnivoice-voices",
        )
    readiness_explicit = evaluate_web_readiness(
        _EmptyReader(),
        machine_explicit_blank,
        _lookup_with_alternate,
        omni_voice_dir=lib / "omnivoice-voices",
        which_fn=lambda _cmd: "ffmpeg",
    )
    assert readiness_explicit.tts_engine == "vieneu"
    assert readiness_explicit.tts.state == "missing"

    svc_explicit = WebService(
        lib,
        machine=machine_explicit_blank,
        installed_tts_fn=_lookup_with_alternate,
        which_fn=lambda _cmd: "ffmpeg",
        get_secret_fn=lambda _k: "",
        set_secret_fn=lambda *_a: None,
    )
    try:
        detail_explicit = svc_explicit.get_project_detail(proj_dir.name)
        assert detail_explicit["id"] == proj_dir.name
        assert unrelated_opens == 0
    finally:
        svc_explicit.close()

    # 3. Default startup autodetection (no explicit tts/engine) -> skips incomplete VieNeu, picks complete OmniVoice
    machine_auto = JsonMachineSettings(lib / "web-settings-auto.json")
    auto_cfg = resolve_tts_config(
        machine_auto,
        _lookup_with_alternate,
        omni_voice_dir=lib / "omnivoice-voices",
    )
    assert auto_cfg.engine == "omnivoice"
    assert auto_cfg.model == omni_model.resolve()
    assert auto_cfg.model != fake_cwd.resolve()

    readiness_auto = evaluate_web_readiness(
        _EmptyReader(),
        machine_auto,
        _lookup_with_alternate,
        omni_voice_dir=lib / "omnivoice-voices",
        which_fn=lambda _cmd: "ffmpeg",
    )
    assert readiness_auto.tts_engine == "omnivoice"
    assert readiness_auto.auto_detected_tts is True
    assert readiness_auto.tts.state == "configured"

    svc_auto = WebService(
        lib,
        machine=machine_auto,
        installed_tts_fn=_lookup_with_alternate,
        which_fn=lambda _cmd: "ffmpeg",
        get_secret_fn=lambda _k: "",
        set_secret_fn=lambda *_a: None,
    )
    try:
        detail_auto = svc_auto.get_project_detail(proj_dir.name)
        assert detail_auto["id"] == proj_dir.name
        assert unrelated_opens == 0
        snap_auto = svc_auto._read_tts_catalog_snapshot("vi")  # pyright: ignore[reportPrivateUsage]
        assert snap_auto.engine == "omnivoice"
        assert snap_auto.catalog_loaded is True
        assert snap_auto.base_voice_ids == frozenset({"b" * 32})
    finally:
        svc_auto.close()
