"""Deterministic fail-closed visual acceptance regression for <sakuga-action> and <sakuga-choice-row>.

Compares served production controls against offline SHA-256-verified authentic unmodified upstream
Sakuga button.js (secondary variant) and radio.js in two independent Chromium/Edge contexts
without Pillow (using Chrome Canvas 2D ROI ImageData and Canvas PNG paired frame sheets).
"""

from __future__ import annotations

import hashlib
import http.client
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.web import WebServer, WebService, create_server

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    REPO_ROOT,
    WEB_ASSETS_DIR,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)

_BUTTON_SHA256 = "a44b5b453915ab99dc8f325f51cc11c1d1847fef1f207b6c11f14dbbab3d0fc8"
_BUTTON_BYTES = 46708
_RADIO_SHA256 = "ae88918ed1fb262bc449111e93a47158be51c134f8f20d0e6757b6204dc38f13"
_RADIO_BYTES = 44922
_VISUAL_SCRIPT = E2E_SCRIPTS_DIR / "sakuga_visual_acceptance.mjs"


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: object = None) -> object:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _http_get_status(server: WebServer, path: str) -> int:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        resp.read()
        return resp.status
    finally:
        conn.close()


def test_sakuga_reference_fixtures_provenance_hashes_and_not_bundled(tmp_path: Path) -> None:
    button_ref = WEB_ASSETS_DIR / "button.js"
    radio_ref = REPO_ROOT / "vendor" / "sakuga-vfx" / "radio.js"

    assert button_ref.is_file(), f"Missing canonical button.js reference at {button_ref}"
    assert radio_ref.is_file(), f"Missing canonical radio.js reference at {radio_ref}"

    button_bytes = button_ref.read_bytes()
    radio_bytes = radio_ref.read_bytes()
    assert len(button_bytes) == _BUTTON_BYTES
    assert hashlib.sha256(button_bytes).hexdigest() == _BUTTON_SHA256
    assert len(radio_bytes) == _RADIO_BYTES
    assert hashlib.sha256(radio_bytes).hexdigest() == _RADIO_SHA256

    # Byte-preserving .gitattributes and provenance notice
    gitattributes = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "vendor/sakuga-vfx/radio.js -text" in gitattributes
    assert "src/story_audiobook/web/static/button.js -text" in gitattributes

    notices = (REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert _RADIO_SHA256 in notices
    assert "vendor/sakuga-vfx/radio.js" in notices
    assert "https://sakuga-vfx.vercel.app/radio/radio.js" in notices

    # Reference-only radio.js must NEVER be bundled into production web assets or served over HTTP
    assert not (WEB_ASSETS_DIR / "radio.js").exists()
    assert not (WEB_ASSETS_DIR / "components" / "radio.js").exists()

    svc = WebService(
        tmp_path / "lib",
        machine=_FakeMachine({}),
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda _u, _v: None,
    )
    server = create_server(library_dir=tmp_path / "lib", port=0, service=svc)
    with running_web_server(server):
        assert _http_get_status(server, "/assets/radio.js") == 404
        assert _http_get_status(server, "/assets/components/radio.js") == 404

    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")
    syntax = subprocess.run(
        [node_bin, "--check", str(_VISUAL_SCRIPT)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert syntax.returncode == 0, f"node --check failed for {_VISUAL_SCRIPT}:\n{syntax.stderr}"


def test_sakuga_visual_comparator_self_parity_and_negative_controls(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    artifact_dir = resolve_artifact_dir(tmp_path)

    proc = run_node_cdp_script(
        node_bin,
        _VISUAL_SCRIPT,
        [
            "--mode",
            "negative-control",
            "--chrome",
            chrome_bin,
            "--artifact-dir",
            artifact_dir,
        ],
        timeout=150,
    )
    assert proc.returncode == 0 and "SAKUGA_NEGATIVE_CONTROL_OK" in proc.stdout, (
        f"Sakuga visual comparator negative-control suite failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )

    metrics_path = Path(artifact_dir) / "sakuga-negative-control-metrics.json"
    assert metrics_path.is_file(), f"Missing negative-control metrics JSON at {metrics_path}"
    payload = json.loads(metrics_path.read_text(encoding="utf-8"))

    self_parity = payload["selfParity"]
    assert len(self_parity) == 4
    for entry in self_parity:
        assert entry["passed"] is True
        sheet = Path(entry["sheetPath"])
        assert sheet.is_file() and sheet.stat().st_size > 1000

    neg_controls = payload["negativeControls"]
    names = {item["name"] for item in neg_controls}
    assert {
        "action-omitted",
        "action-delayed",
        "action-wrong-color-shifted",
        "radio-omitted",
        "radio-delayed",
        "radio-palette-mismatch",
        "radio-missing-late-smoke-lettering",
    }.issubset(names)
    for item in neg_controls:
        assert item["rejectedAsExpected"] is True, f"Negative control {item['name']} was not rejected"
        assert item["failureCount"] >= 1


def test_sakuga_action_and_choice_row_visual_acceptance(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "sakuga-acceptance-demo"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Truyện Kiểm Thử Sakuga")
        proj.set_setting("conversion_mode", "quick")
        proj.set_setting("target_language", TARGET)
        src = tmp_path / "seed.txt"
        src.write_text("Chương 1.\nChương 2.", encoding="utf-8")
        proj.append_volume(
            src,
            [
                DraftChapter("Chương 1", "Nội dung chương một."),
                DraftChapter("Chương 2", "Nội dung chương hai."),
            ],
        )

    svc = WebService(
        lib_dir,
        machine=_FakeMachine({}),
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda _u, _v: None,
    )
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    artifact_dir = resolve_artifact_dir(tmp_path)

    with running_web_server(server):
        proc = run_node_cdp_script(
            node_bin,
            _VISUAL_SCRIPT,
            [
                "--mode",
                "acceptance",
                "--chrome",
                chrome_bin,
                "--base-url",
                server.url,
                "--artifact-dir",
                artifact_dir,
            ],
            timeout=180,
        )
        assert proc.returncode == 0 and "SAKUGA_VISUAL_ACCEPTANCE_OK" in proc.stdout, (
            f"Sakuga visual acceptance failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    metrics_path = Path(artifact_dir) / "sakuga-visual-acceptance-metrics.json"
    assert metrics_path.is_file(), f"Missing visual acceptance metrics JSON at {metrics_path}"
    payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    assert payload["discoveredProductionScripts"] == ["/assets/studio-react.js"], (
        f"Expected production Studio index to boot single React bundle, got: {payload['discoveredProductionScripts']}"
    )
    assert payload.get("stageApiRequests") == [], (
        f"Component-only stage must not fire Studio API requests, got: {payload.get('stageApiRequests')}"
    )
    comparisons = payload["comparisons"]
    assert len(comparisons) == 6
    for comp in comparisons:
        assert comp["passed"] is True, f"Comparison failed: {comp['failures']}"
        sheet = Path(comp["sheetPath"])
        assert sheet.is_file() and sheet.stat().st_size > 1000
