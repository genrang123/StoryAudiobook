"""Tests for vendored Sakuga VFX canvas effects, CSP compliance, reduced motion, and triggers."""

from __future__ import annotations

import hashlib
import http.client
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import pytest
from setuptools import Distribution
from setuptools.config.pyprojecttoml import apply_configuration

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character, voice_role
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.speech.local_tts import TtsConfig, Voice, model_identity
from story_audiobook.web import WebServer, WebService, create_server
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    REPO_ROOT as _REPO_ROOT,
    WEB_ASSETS_DIR as _ASSETS_DIR,
    build_epub_bytes as _build_epub_bytes,
    build_silent_mp3_bytes as _build_silent_mp3_bytes,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)

_UPSTREAM_SHA = "58e1fae697fde98957d4bdad21e9ae8184bed7bf"
_SLIDER_SHA256 = "979c968d1ae99339ddbaa2b4a9a3ec3407fbad58b7487d24a1fee85a3b7db860"
_BUTTON_SHA256 = "a44b5b453915ab99dc8f325f51cc11c1d1847fef1f207b6c11f14dbbab3d0fc8"
_TOAST_SHA256 = "4280e2b7ddf444a8676c2df52afcc2fcedc680e8694855434fbd7673fd90c0ff"
_TABS_SHA256 = "58bfdfa6c72ee78fc3704d6a63015b1d4f9f5f895ebb7261651f8509e5cc8682"
_PROGRESS_SHA256 = "195ee9641c1267fc159f48dae178dba67b46d779719bd40fbfaf6958274d55b3"
_MIT_COPYRIGHT = "Copyright (c) 2026 Justin Finkelman"
_MIT_CLAUSE = "Permission is hereby granted, free of charge, to any person obtaining a copy"

_FRONTEND_SAKUGA_DIR = _REPO_ROOT / "frontend" / "src" / "shared" / "sakuga"
_PINNED_THIRD_PARTY_JS = ("button.js", "toast.js", "tabs.js", "progress.js")
_COMPONENT_CSS_FILES = (
    "sakuga-tokens.css",
    "sakuga-controls.css",
    "demo.css",
)
_EXPECTED_SAKUGA_SOURCE_MODULES = (
    "controls.jsx",
    "feedback.jsx",
    "demo.jsx",
    "action.jsx",
    "button.jsx",
    "checkbox.jsx",
    "choiceRow.jsx",
    "input.jsx",
    "progress.jsx",
    "select.jsx",
    "shadowAdapter.jsx",
    "tabs.jsx",
    "toast.jsx",
    "toggle.jsx",
)
_LEGACY_HTML_SCRIPT_URLS = (
    "/assets/components/sakuga-core.js",
    "/assets/components/sakuga-button.js",
    "/assets/components/sakuga-action.js",
    "/assets/components/sakuga-select.js",
    "/assets/components/sakuga-choice-row.js",
    "/assets/components/sakuga-toggle.js",
    "/assets/components/sakuga-checkbox.js",
    "/assets/components/sakuga-slider.js",
    "/assets/components/sakuga-progress.js",
    "/assets/components/sakuga-input.js",
    "/assets/components/sakuga-toast.js",
    "/assets/components/sakuga-tabs.js",
    "/assets/components/demo.js",
    "/assets/button.js",
    "/assets/toast.js",
    "/assets/tabs.js",
    "/assets/progress.js",
    "/assets/sakuga-feedback.js",
    "/assets/phase-translation.js",
    "/assets/reader.js",
    "/assets/phase-voices.js",
    "/assets/player.js",
    "/assets/omni-batch.js",
    "/assets/app.js",
    "/assets/i18n.js",
    "/assets/i18n-shell.js",
    "/assets/i18n-workspace.js",
    "/assets/i18n-settings.js",
    "/assets/i18n-reader.js",
)
_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>([\s\S]*?)</script>", re.IGNORECASE)
_SCRIPT_SRC_RE = re.compile(r'\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)


def _extract_script_srcs(html: str) -> list[str]:
    srcs: list[str] = []
    for attrs, body in _SCRIPT_TAG_RE.findall(html):
        assert not body.strip(), f"Inline <script> body is forbidden under strict CSP: {body[:120]!r}"
        match = _SCRIPT_SRC_RE.search(attrs)
        assert match is not None, f"<script> tag missing src attribute: <script{attrs}>"
        srcs.append(match.group(1))
    return srcs


def _bundle_frontend_module_cjs(node_bin: str, entry_path: Path, outfile: Path) -> None:
    """Compile an authored frontend ES/JSX module to CJS in tmp_path via test-only esbuild."""
    esbuild_runner = (
        "const esbuild = require('esbuild');"
        "esbuild.build({"
        "  entryPoints: [process.argv[1]],"
        "  outfile: process.argv[2],"
        "  bundle: true,"
        "  format: 'cjs',"
        "  platform: 'node',"
        "  target: ['node22'],"
        "  jsx: 'automatic',"
        "  define: { 'process.env.NODE_ENV': '\"production\"' },"
        "}).catch((err) => { console.error(err); process.exit(1); });"
    )
    proc = subprocess.run(
        [node_bin, "-e", esbuild_runner, str(entry_path), str(outfile)],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0 and outfile.is_file(), (
        f"Test-only esbuild failed for {entry_path.name}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: object = None) -> object:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _http_get(server: WebServer, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, data
    finally:
        conn.close()


def test_sakuga_static_assets_csp_and_mit_packaging(tmp_path: Path) -> None:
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
        st_idx, h_idx, body_idx = _http_get(server, "/")
        assert st_idx == 200
        csp = h_idx.get("content-security-policy", "")
        assert "style-src 'self';" in csp
        assert "sha256-" not in csp
        assert "script-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert "unsafe-eval" not in csp
        assert "https://" not in csp

        html = body_idx.decode("utf-8")
        assert '<link rel="stylesheet" href="/assets/components/sakuga-tokens.css">' in html
        assert '<link rel="stylesheet" href="/assets/sakuga-feedback.css">' in html
        index_scripts = _extract_script_srcs(html)
        assert index_scripts == ["/assets/studio-react.js"], (
            f"Shipped index.html must boot only the single React bundle, got: {index_scripts}"
        )
        for legacy_src in _LEGACY_HTML_SCRIPT_URLS:
            assert legacy_src not in html, f"Legacy standalone script tag must not appear in index.html: {legacy_src}"
        assert 'id="job-linear-progress"' not in html
        assert '<sakuga-progress id="phase-progress"' in html
        assert 'id="phase-translation-view"' in html
        assert 'id="phase-voices-view"' in html
        assert '<sakuga-toast id="toast-banner" class="studio-toast"></sakuga-toast>' in html
        assert '<sakuga-tabs id="phase-strip" class="header-phase-tabs" label="Tiến trình 5 bước">' in html
        assert '<option value="analyze">Phân tích</option>' in html
        assert '<option value="translate">Dịch</option>' in html
        assert '<option value="assign_voices">Gán giọng</option>' in html
        assert '<option value="synthesize_audio">Tạo audio</option>' in html
        assert '<option value="merge_export">Ghép</option>' in html
        assert '<sakuga-studio-tabs id="settings-tabs" value="ai">' in html
        assert '<sakuga-button id="primary-action-btn"' in html
        assert 'aria-describedby="output-action-desc"' not in html
        assert 'id="output-action-heading"' not in html
        assert 'id="output-action-desc"' not in html
        assert ">Xuất sách nói<" not in html
        assert '<span id="primary-action-label">Bắt đầu</span></sakuga-button>' in html
        assert 'id="phase-auto-toggle"' in html
        assert "<sakuga-toggle" in html
        assert 'id="open-audio-folder-btn"' in html
        assert '<sakuga-button id="voice-dialog-cancel-btn" variant="secondary">Hủy</sakuga-button>' in html
        assert '<sakuga-button id="voice-dialog-save-btn" type="submit">Lưu giọng</sakuga-button>' in html
        assert 'id="export-output-sk"' not in html
        assert 'id="export-output-btn"' not in html
        assert "Export Final Output" not in html
        assert "<sakuga-slider" in html
        assert 'id="player-volume-slider"' in html
        assert 'value="30"' in html
        assert 'label="Âm lượng"' in html
        # Preserve mobile navigation controls and 4-column light Studio structure.
        assert 'id="rail-toggle-btn"' in html
        assert 'id="mobile-setup-btn"' in html
        assert 'id="project-rail"' in html
        assert 'id="output-pane"' in html
        # Legacy assets must NOT be linked or served.
        assert "anime-listening.webp" not in html
        assert "review.js" not in html
        # No remote CDN script/link tags.
        assert "https://" not in html.split("<body", 1)[0]

        st_css, h_css, css_bytes = _http_get(server, "/assets/sakuga-feedback.css")
        assert st_css == 200
        assert "text/css" in h_css["content-type"]
        css_text = css_bytes.decode("utf-8")
        assert "canvas.story-audiobook-sakuga-fx" in css_text
        assert "pointer-events: none" in css_text
        assert "prefers-reduced-motion: reduce" in css_text

        # All shared component CSS assets and the React bundle served cleanly under strict style-src 'self'.
        for css_name in _COMPONENT_CSS_FILES:
            st_c, h_c, b_c = _http_get(server, f"/assets/components/{css_name}")
            assert st_c == 200, f"Expected 200 for components/{css_name}"
            assert "text/css" in h_c["content-type"]
            assert len(b_c) > 0

        st_bundle, h_bundle, bundle_bytes = _http_get(server, "/assets/studio-react.js")
        assert st_bundle == 200
        assert "javascript" in h_bundle["content-type"]
        assert len(bundle_bytes) > 0
        bundle_text = bundle_bytes.decode("utf-8")
        assert "SakugaFX" in bundle_text
        assert "StoryAudiobookSakugaFX" in bundle_text
        assert "sakuga-action" in bundle_text
        assert "sakuga-choice-row" in bundle_text
        assert "sakuga-select" in bundle_text
        assert "sakuga-slider" in bundle_text

        # Authored frontend/src/shared/sakuga ES/JSX modules must stay CSP-clean (zero runtime <style> injection).
        for mod_name in _EXPECTED_SAKUGA_SOURCE_MODULES:
            mod_path = _FRONTEND_SAKUGA_DIR / mod_name
            assert mod_path.is_file(), f"Missing authored React Sakuga module: {mod_path}"
            mod_text = mod_path.read_text(encoding="utf-8")
            assert "createElement('style')" not in mod_text
            assert 'createElement("style")' not in mod_text
            assert "`<style>" not in mod_text
            assert "'<style>" not in mod_text
            assert '"<style>' not in mod_text
        feedback_src = (_FRONTEND_SAKUGA_DIR / "feedback.jsx").read_text(encoding="utf-8")
        assert "export function createFeedbackFeature" in feedback_src
        assert 'addEventListener("playing"' in feedback_src
        controls_src = (_FRONTEND_SAKUGA_DIR / "controls.jsx").read_text(encoding="utf-8")
        assert "export function registerSakugaControls" in controls_src
        demo_src = (_FRONTEND_SAKUGA_DIR / "demo.jsx").read_text(encoding="utf-8")
        assert "export function StudioControlsDemo" in demo_src

        # Real packaged demo /assets/components/demo.html now boots the single React bundle.
        st_demo, h_demo, demo_bytes = _http_get(server, "/assets/components/demo.html")
        assert st_demo == 200
        assert "text/html" in h_demo["content-type"]
        demo_csp = h_demo.get("content-security-policy", "")
        assert "style-src 'self';" in demo_csp
        assert "script-src 'self'" in demo_csp
        assert "unsafe-inline" not in demo_csp
        demo_html = demo_bytes.decode("utf-8")
        assert "<style" not in demo_html
        assert 'id="studio-controls-demo-root"' in demo_html
        demo_scripts = _extract_script_srcs(demo_html)
        assert demo_scripts == ["/assets/studio-react.js"], (
            f"React demo.html must boot only /assets/studio-react.js, got: {demo_scripts}"
        )
        for legacy_src in _LEGACY_HTML_SCRIPT_URLS:
            assert legacy_src not in demo_html, f"Legacy standalone script must not appear in demo.html: {legacy_src}"

        # Public core + slider aliases stay backward-compatible and CSP-clean.
        st_fx, h_fx, fx_bytes = _http_get(server, "/assets/sakuga-fx.js")
        assert st_fx == 200
        assert "javascript" in h_fx["content-type"]
        assert len(fx_bytes) > 0
        core_file = _ASSETS_DIR / "components" / "sakuga-core.js"
        if core_file.is_file():
            assert fx_bytes == core_file.read_bytes()
        fx_text = fx_bytes.decode("utf-8")
        assert _UPSTREAM_SHA in fx_text
        assert _MIT_COPYRIGHT in fx_text
        assert _MIT_CLAUSE in fx_text
        assert "SakugaFX" in fx_text
        assert "StoryAudiobookSakugaFX" in fx_text
        assert "createElement('style')" not in fx_text
        assert 'createElement("style")' not in fx_text
        assert not re.search(r"[\"'`]<style\b", fx_text, re.IGNORECASE)

        st_slider, h_slider, slider_bytes = _http_get(server, "/assets/slider.js")
        assert st_slider == 200
        assert "javascript" in h_slider["content-type"]
        assert len(slider_bytes) > 0
        slider_file = _ASSETS_DIR / "components" / "sakuga-slider.js"
        if core_file.is_file() and slider_file.is_file():
            assert slider_bytes == core_file.read_bytes() + b"\n" + slider_file.read_bytes()
        slider_text = slider_bytes.decode("utf-8")
        assert "SakugaFX" in slider_text
        assert "sakuga-slider" in slider_text
        assert "createElement('style')" not in slider_text
        assert 'createElement("style")' not in slider_text
        assert "`<style>" not in slider_text
        assert "'<style>" not in slider_text
        assert '"<style>' not in slider_text

        # Exact unmodified upstream button.js served directly at /assets/button.js.
        st_btn, h_btn, btn_bytes = _http_get(server, "/assets/button.js")
        assert st_btn == 200
        assert "javascript" in h_btn["content-type"]
        assert hashlib.sha256(btn_bytes).hexdigest() == _BUTTON_SHA256
        assert hashlib.sha256((_ASSETS_DIR / "button.js").read_bytes()).hexdigest() == _BUTTON_SHA256

        # Exact unmodified upstream toast.js served directly at /assets/toast.js.
        st_toast, h_toast, toast_bytes = _http_get(server, "/assets/toast.js")
        assert st_toast == 200
        assert "javascript" in h_toast["content-type"]
        assert len(toast_bytes) == 45403
        assert hashlib.sha256(toast_bytes).hexdigest() == _TOAST_SHA256
        assert hashlib.sha256((_ASSETS_DIR / "toast.js").read_bytes()).hexdigest() == _TOAST_SHA256

        # Exact unmodified upstream tabs.js served directly at /assets/tabs.js.
        st_tabs, h_tabs, tabs_bytes = _http_get(server, "/assets/tabs.js")
        assert st_tabs == 200
        assert "javascript" in h_tabs["content-type"]
        assert len(tabs_bytes) == 46072
        assert hashlib.sha256(tabs_bytes).hexdigest() == _TABS_SHA256
        assert hashlib.sha256((_ASSETS_DIR / "tabs.js").read_bytes()).hexdigest() == _TABS_SHA256

        # Exact unmodified upstream progress.js served directly at /assets/progress.js.
        st_prog, h_prog, prog_bytes = _http_get(server, "/assets/progress.js")
        assert st_prog == 200
        assert "javascript" in h_prog["content-type"]
        assert len(prog_bytes) == 52529
        assert hashlib.sha256(prog_bytes).hexdigest() == _PROGRESS_SHA256
        assert hashlib.sha256((_ASSETS_DIR / "progress.js").read_bytes()).hexdigest() == _PROGRESS_SHA256
        gitattrs_text = (_REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
        assert "src/story_audiobook/web/static/progress.js -text" in gitattrs_text

        # Exact unmodified upstream slider.js archived in vendor/sakuga-vfx/slider.js.
        vendor_slider = _REPO_ROOT / "vendor" / "sakuga-vfx" / "slider.js"
        assert vendor_slider.is_file()
        assert hashlib.sha256(vendor_slider.read_bytes()).hexdigest() == _SLIDER_SHA256

        # Flat packaged MIT notice exists in static/* but stays outside the HTTP allowlist.
        license_path = _ASSETS_DIR / "sakuga-fx.LICENSE.txt"
        assert license_path.is_file()
        lic_text = license_path.read_text(encoding="utf-8")
        assert _UPSTREAM_SHA in lic_text
        assert _SLIDER_SHA256 in lic_text
        assert _BUTTON_SHA256 in lic_text
        assert _TOAST_SHA256 in lic_text
        assert _TABS_SHA256 in lic_text
        assert _PROGRESS_SHA256 in lic_text
        assert _MIT_COPYRIGHT in lic_text
        assert _MIT_CLAUSE in lic_text
        assert any(marker in lic_text for marker in ("sakuga-core.js", "frontend/src/shared/sakuga", "core.js"))
        for bad_path in (
            "/assets/sakuga-fx.LICENSE.txt",
            "/assets/components/..%2Fsakuga-fx.LICENSE.txt",
            "/assets/components/nonexistent.js",
        ):
            st_bad, _, _ = _http_get(server, bad_path)
            assert st_bad == 404, f"Expected 404 for {bad_path}"

        notices_path = _REPO_ROOT / "THIRD_PARTY_NOTICES.md"
        assert notices_path.is_file()
        notices_text = notices_path.read_text(encoding="utf-8")
        assert _UPSTREAM_SHA in notices_text
        assert _SLIDER_SHA256 in notices_text
        assert _BUTTON_SHA256 in notices_text
        assert _TOAST_SHA256 in notices_text
        assert _TABS_SHA256 in notices_text
        assert _PROGRESS_SHA256 in notices_text
        assert "https://sakuga-vfx.vercel.app/button/button.js" in notices_text
        assert "https://sakuga-vfx.vercel.app/toast/toast.js" in notices_text
        assert "https://sakuga-vfx.vercel.app/tabs/tabs.js" in notices_text
        assert "https://sakuga-vfx.vercel.app/progress/progress.js" in notices_text
        assert "https://sakuga-vfx.vercel.app/slider/slider.js" in notices_text
        assert _MIT_COPYRIGHT in notices_text
        assert _MIT_CLAUSE in notices_text
        assert "vendor/sakuga-vfx/slider.js" in notices_text

        pyproject_text = (_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert '"static/components/*"' in pyproject_text
        assert '"static/fonts/*"' in pyproject_text


_EXPECTED_FONT_WOFF2_SHA256: dict[str, str] = {
    "nunito-wght-normal.woff2": "299e1e8dca22120832a9fdac70eccd155d3686099f2da35ab938ebdb21508793",
    "nunito-wght-italic.woff2": "45b0237108ae43215beacb4f3dc2da06fe1aabcf5b3983ef1747a69b15221e24",
    "ibm-plex-mono-400-normal.woff2": "2517f26d6ae162e4cf0b6acd00e101d2dd79d2c8a6cdf2dff22c096f824c884b",
}
_EXPECTED_FONT_LICENSE_FILES = ("nunito.OFL.txt", "ibm-plex-mono.OFL.txt")


def test_self_hosted_fonts_assets_csp_licenses_and_wheel_packaging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
        st_idx, h_idx, body_idx = _http_get(server, "/")
        assert st_idx == 200
        csp = h_idx.get("content-security-policy", "")
        assert "font-src 'self';" in csp
        assert "https://" not in csp
        html = body_idx.decode("utf-8")
        assert '<link rel="stylesheet" href="/assets/fonts.css">' in html

        st_fcss, h_fcss, fcss_bytes = _http_get(server, "/assets/fonts.css")
        assert st_fcss == 200
        assert "text/css" in h_fcss["content-type"]
        fcss_text = fcss_bytes.decode("utf-8")
        assert 'font-family: "Nunito";' in fcss_text
        assert 'font-family: "IBM Plex Mono";' in fcss_text
        assert "font-style: normal;" in fcss_text
        assert "font-style: italic;" in fcss_text
        assert "https://fonts." not in fcss_text

        for name, expected_sha in _EXPECTED_FONT_WOFF2_SHA256.items():
            st_f, h_f, payload = _http_get(server, f"/assets/fonts/{name}")
            assert st_f == 200, f"Expected 200 for /assets/fonts/{name}"
            assert h_f.get("content-type") == "font/woff2"
            assert payload[:4] == b"wOF2"
            assert hashlib.sha256(payload).hexdigest() == expected_sha
            assert f"/assets/fonts/{name}" in fcss_text

        # OFL license files stay packaged on disk but outside HTTP static allowlist.
        for lic_name in _EXPECTED_FONT_LICENSE_FILES:
            lic_path = _ASSETS_DIR / "fonts" / lic_name
            assert lic_path.is_file()
            lic_text = lic_path.read_text(encoding="utf-8")
            assert "SIL OPEN FONT LICENSE Version 1.1" in lic_text
            st_lic, _, _ = _http_get(server, f"/assets/fonts/{lic_name}")
            assert st_lic == 404

        for bad_font_path in (
            "/assets/fonts/nonexistent.woff2",
            "/assets/fonts/..%2Fstyles.css",
        ):
            st_bad, _, _ = _http_get(server, bad_font_path)
            assert st_bad == 404

    notices_text = (_REPO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "8b0a1d0f5983c89bc2b93f1b5fb55f9e252744b5" in notices_text
    assert "431022a4eeb0e1009ba0126f41353d8ca2375a2a" in notices_text
    for expected_sha in _EXPECTED_FONT_WOFF2_SHA256.values():
        assert expected_sha in notices_text
    for lic_name in _EXPECTED_FONT_LICENSE_FILES:
        assert lic_name in notices_text

    # Build a real wheel into tmp_path (zero repo-tree build artifacts) and verify font + OFL packaging.
    egg_dir = tmp_path / "egg"
    egg_dir.mkdir()
    monkeypatch.chdir(_REPO_ROOT)
    dist = Distribution({"script_name": "pyproject.toml"})
    apply_configuration(dist, "pyproject.toml")
    dist.get_command_obj("build").build_base = str(tmp_path / "build")  # type: ignore[attr-defined]
    dist.get_command_obj("egg_info").egg_base = str(egg_dir)  # type: ignore[attr-defined]
    bdist_wheel = dist.get_command_obj("bdist_wheel")
    bdist_wheel.bdist_dir = str(tmp_path / "bdist")  # type: ignore[attr-defined]
    bdist_wheel.dist_dir = str(tmp_path / "dist")  # type: ignore[attr-defined]
    dist.run_command("bdist_wheel")

    wheels = list((tmp_path / "dist").glob("*.whl"))
    assert len(wheels) == 1
    with zipfile.ZipFile(wheels[0]) as zf:
        names = set(zf.namelist())
        assert "story_audiobook/web/static/fonts.css" in names
        for name in _EXPECTED_FONT_WOFF2_SHA256:
            assert f"story_audiobook/web/static/fonts/{name}" in names
        for lic_name in _EXPECTED_FONT_LICENSE_FILES:
            assert f"story_audiobook/web/static/fonts/{lic_name}" in names


def test_sakuga_js_syntax_check(tmp_path: Path) -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")

    # Fetch the actual served public alias payloads so syntax check tracks real runtime output.
    svc = WebService(
        tmp_path / "lib",
        machine=_FakeMachine({}),
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda _u, _v: None,
    )
    server = create_server(library_dir=tmp_path / "lib", port=0, service=svc)
    core_alias = tmp_path / "sakuga-fx-alias.js"
    slider_alias = tmp_path / "slider-alias.js"
    with running_web_server(server):
        st_fx, _, fx_bytes = _http_get(server, "/assets/sakuga-fx.js")
        st_sl, _, sl_bytes = _http_get(server, "/assets/slider.js")
        assert st_fx == 200 and len(fx_bytes) > 0
        assert st_sl == 200 and len(sl_bytes) > 0
        core_alias.write_bytes(fx_bytes)
        slider_alias.write_bytes(sl_bytes)

    js_paths = [
        _ASSETS_DIR / "studio-react.js",
        *(_ASSETS_DIR / name for name in _PINNED_THIRD_PARTY_JS),
        core_alias,
        slider_alias,
        E2E_SCRIPTS_DIR / "sakuga_vfx_check.mjs",
        E2E_SCRIPTS_DIR / "sakuga_components_check.mjs",
        E2E_SCRIPTS_DIR / "sakuga_frame_sheets.mjs",
        E2E_SCRIPTS_DIR / "sakuga_progress_check.mjs",
        E2E_SCRIPTS_DIR / "sakuga_select_check.mjs",
        E2E_SCRIPTS_DIR / "sakuga_visual_acceptance.mjs",
    ]
    for path in js_paths:
        proc = subprocess.run(
            [node_bin, "--check", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {path.name}:\n{proc.stderr}"

    # Verify authored React Sakuga modules compile cleanly via test-only esbuild.
    for entry_name in ("feedback.jsx", "controls.jsx", "demo.jsx"):
        out_cjs = tmp_path / f"{entry_name}.cjs"
        _bundle_frontend_module_cjs(node_bin, _FRONTEND_SAKUGA_DIR / entry_name, out_cjs)
        proc = subprocess.run(
            [node_bin, "--check", str(out_cjs)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for compiled {entry_name}:\n{proc.stderr}"


def test_sakuga_fx_and_feedback_behavior_via_node(tmp_path: Path) -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")

    # Serve the canonical core alias (/assets/sakuga-fx.js) and compile frontend/src/shared/sakuga/feedback.jsx via test-only esbuild.
    svc = WebService(
        tmp_path / "lib",
        machine=_FakeMachine({}),
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda _u, _v: None,
    )
    server = create_server(library_dir=tmp_path / "lib", port=0, service=svc)
    fx_path = tmp_path / "sakuga-fx.js"
    with running_web_server(server):
        st_fx, _, fx_bytes = _http_get(server, "/assets/sakuga-fx.js")
        assert st_fx == 200 and len(fx_bytes) > 0
        fx_path.write_bytes(fx_bytes)

    fb_module_path = tmp_path / "feedback.cjs"
    _bundle_frontend_module_cjs(node_bin, _FRONTEND_SAKUGA_DIR / "feedback.jsx", fb_module_path)

    # 1) Minimal Node harness (no Canvas2D/Path2D/rAF/matchMedia) -> harmless no-op + clean dispose().
    minimal_script = r"""
const fs = require("fs");
const assert = require("assert");
global.window = {};
global.document = {
  getElementById: () => null,
  createElement: () => ({}),
};
eval(fs.readFileSync(process.argv[1], "utf8"));
const { createFeedbackFeature } = require(process.argv[2]);
assert.strictEqual(typeof createFeedbackFeature, "function");
const fb = createFeedbackFeature({ win: global.window, doc: global.document });
assert.strictEqual(typeof window.StoryAudiobookSakugaFX, "object");
assert.strictEqual(window.SakugaFX, window.StoryAudiobookSakugaFX);
assert.strictEqual(typeof window.StoryAudiobookFX, "object");
assert.strictEqual(window.StoryAudiobookFX, fb);
assert.strictEqual(window.StoryAudiobookSakugaFX.isRunning, false);
assert.strictEqual(window.StoryAudiobookSakugaFX.canvas, null);
assert.strictEqual(fb.onImportSuccess({ mode: "import" }), false);
assert.strictEqual(fb.observeProjectDetail({
  id: "p1", action: "finished", selected_volume_id: 1, active_run_number: 1,
  stats: { included_chapters: 1, current_audio_chapters: 1 },
  job: { active: false, status: "completed", volume_id: 1, run_number: 1, started_at: "t1" }
}), false);
const fakeAudio = { src: "/a.mp3", addEventListener() {}, removeEventListener() {} };
assert.strictEqual(fb.armPlayback(fakeAudio, { key: "k", src: "/a.mp3" }), true);
fb.dispose();
assert.strictEqual(window.StoryAudiobookFX, undefined);
assert.strictEqual(fb.armPlayback(fakeAudio, { key: "k2", src: "/b.mp3" }), false);
console.log("MINIMAL_OK");
"""
    res_min = subprocess.run(
        [node_bin, "-e", minimal_script, str(fx_path), str(fb_module_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res_min.returncode == 0 and "MINIMAL_OK" in res_min.stdout, res_min.stderr

    # 2) Rich DOM + Canvas2D + matchMedia mock harness verifying all triggers, gating, reduced motion, and dispose().
    rich_script = r"""
const fs = require("fs");
const assert = require("assert");
const { createFeedbackFeature } = require(process.argv[2]);

function runScenario(initialReducedMotion) {
  const createdCanvases = [];
  const drawOps = [];
  const rafQueue = new Map();
  let nextRafId = 1;
  let canceledRafs = 0;

  class MockPath2D {
    constructor(d) { this.d = d || ""; this.ops = []; }
    moveTo(x, y) { this.ops.push(["M", x, y]); }
    lineTo(x, y) { this.ops.push(["L", x, y]); }
    quadraticCurveTo(...a) { this.ops.push(["Q", ...a]); }
    arc(...a) { this.ops.push(["A", ...a]); }
    closePath() { this.ops.push(["Z"]); }
  }

  class MockCtx {
    constructor() { this.fillStyle = ""; this.strokeStyle = ""; this.lineWidth = 1; }
    setTransform() {}
    clearRect() {}
    translate() {}
    rotate() {}
    save() {}
    restore() {}
    clip() {}
    beginPath() {}
    moveTo() {}
    lineTo() {}
    arc() {}
    ellipse(x, y, rx, ry) { drawOps.push({ op: "ellipse", x, y, rx, ry, stroke: this.strokeStyle }); }
    fill() { drawOps.push({ op: "fill", fill: this.fillStyle }); }
    stroke() { drawOps.push({ op: "stroke", stroke: this.strokeStyle }); }
    fillRect() {}
    drawImage() {}
  }

  class MockEl {
    constructor(tag, id, rect) {
      this.tagName = tag.toUpperCase();
      this.id = id || "";
      this.hidden = false;
      this.isConnected = true;
      this.className = "";
      this.attributes = {};
      this.children = [];
      this.parentNode = null;
      this.listeners = {};
      this._rect = rect || { left: 100, top: 80, width: 200, height: 40 };
      this.src = "";
      this.currentSrc = "";
      this.paused = false;
      this.error = null;
    }
    getBoundingClientRect() { return this._rect; }
    setAttribute(k, v) { this.attributes[k] = String(v); if (k === "src") this.src = String(v); }
    getAttribute(k) { return k === "src" ? (this.src || null) : (this.attributes[k] ?? null); }
    appendChild(c) { c.parentNode = this; c.isConnected = true; this.children.push(c); return c; }
    removeChild(c) {
      const i = this.children.indexOf(c);
      if (i >= 0) this.children.splice(i, 1);
      c.parentNode = null;
      c.isConnected = false;
      return c;
    }
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
    removeEventListener(type, fn) {
      const list = this.listeners[type];
      if (!list) return;
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    }
    dispatch(type, evt = {}) { for (const fn of (this.listeners[type] || []).slice()) fn(evt); }
    getContext(kind) {
      if (kind !== "2d") return null;
      this._ctx = this._ctx || new MockCtx();
      return this._ctx;
    }
  }

  const mqlListeners = [];
  const mql = {
    matches: Boolean(initialReducedMotion),
    addEventListener(type, fn) { if (type === "change") mqlListeners.push(fn); },
    setMatches(val) {
      this.matches = Boolean(val);
      for (const fn of mqlListeners) fn({ matches: this.matches });
    },
  };

  const body = new MockEl("body", "body", { left: 0, top: 0, width: 1280, height: 800 });
  const toastEl = new MockEl("div", "toast-banner", { left: 320, top: 18, width: 640, height: 42 });
  const welcomeDrop = new MockEl("div", "welcome-dropzone", { left: 0, top: 0, width: 0, height: 0 });
  welcomeDrop.hidden = true;
  const phaseStrip = new MockEl("ol", "phase-strip", { left: 320, top: 150, width: 680, height: 54 });
  const playerTitle = new MockEl("div", "player-title", { left: 320, top: 740, width: 260, height: 22 });
  const listeningDock = new MockEl("section", "listening-dock", { left: 288, top: 720, width: 992, height: 80 });
  const playMergedBtn = new MockEl("button", "play-merged-btn", { left: 720, top: 240, width: 160, height: 36 });
  const audioEl = new MockEl("audio", "audio-player", { left: 600, top: 735, width: 320, height: 40 });
  const byId = new Map([
    ["toast-banner", toastEl],
    ["welcome-dropzone", welcomeDrop],
    ["phase-strip", phaseStrip],
    ["player-title", playerTitle],
    ["listening-dock", listeningDock],
    ["play-merged-btn", playMergedBtn],
    ["audio-player", audioEl],
  ]);

  let fakeNow = 1000;
  global.Path2D = MockPath2D;
  global.performance = { now: () => fakeNow };
  global.document = {
    body,
    getElementById: (id) => byId.get(id) || null,
    createElement(tag) {
      const el = new MockEl(tag);
      if (tag === "canvas") createdCanvases.push(el);
      return el;
    },
  };
  global.window = {
    innerWidth: 1280,
    innerHeight: 800,
    scrollX: 0,
    scrollY: 0,
    devicePixelRatio: 1,
    matchMedia: () => mql,
    addEventListener() {},
    requestAnimationFrame(cb) {
      const id = nextRafId++;
      rafQueue.set(id, cb);
      return id;
    },
    cancelAnimationFrame(id) {
      if (rafQueue.delete(id)) canceledRafs++;
    },
  };

  eval(fs.readFileSync(process.argv[1], "utf8"));
  const fb = createFeedbackFeature({ win: global.window, doc: global.document });

  function drainFrames(maxSteps = 40, stepMs = 20) {
    let steps = 0;
    while (rafQueue.size > 0 && steps < maxSteps) {
      const entries = Array.from(rafQueue.entries());
      rafQueue.clear();
      fakeNow += stepMs;
      for (const [, cb] of entries) cb(fakeNow);
      steps++;
    }
    return steps;
  }

  return {
    fx: window.StoryAudiobookSakugaFX,
    fb,
    mql, body, toastEl, audioEl,
    createdCanvases, drawOps, rafQueue,
    getCanceledRafs: () => canceledRafs,
    drainFrames,
  };
}

// Scenario A: normal motion
(async () => {
  const s = runScenario(false);
  // Idle: no canvas, no RAF loop.
  assert.strictEqual(s.createdCanvases.length, 0);
  assert.strictEqual(s.fx.isRunning, false);
  assert.strictEqual(s.rafQueue.size, 0);

  // 1) Import success -> creates single aria-hidden canvas, draws burst + shards, stops cleanly < 500ms.
  assert.strictEqual(window.SakugaFX, window.StoryAudiobookSakugaFX);
  assert.strictEqual(s.fb.onImportSuccess({ mode: "import", targetEl: s.toastEl }), true);
  assert.strictEqual(s.createdCanvases.length, 1);
  assert.strictEqual(s.createdCanvases[0].className, "sakuga-fx story-audiobook-sakuga-fx");
  assert.strictEqual(s.createdCanvases[0].getAttribute("aria-hidden"), "true");
  assert.strictEqual(s.fx.isRunning, true);
  assert.ok(s.fx.activeCount >= 5);
  const steps = s.drainFrames(35, 20);
  assert.ok(steps <= 28, "expected mild duration <= 500ms, got steps=" + steps);
  assert.strictEqual(s.fx.isRunning, false);
  assert.strictEqual(s.fx.activeCount, 0);
  assert.ok(s.drawOps.some((d) => d.fill === "#ff5fa8"), "expected pink accent needles");
  assert.ok(s.drawOps.some((d) => d.stroke === "#5d36fe"), "expected indigo cel outline");

  // 2) Audio playback: fires ONLY on real `playing`, once per selected source, cleared on failure/rebuffer.
  s.audioEl.src = "/api/projects/p1/chapters/1/audio";
  s.audioEl.paused = false;
  s.fb.armPlayback(s.audioEl, {
    key: "p1:1",
    src: "/api/projects/p1/chapters/1/audio",
    kind: "chapter",
    playPromise: Promise.resolve(),
  });
  // Before `playing` event -> nothing running yet!
  assert.strictEqual(s.fx.isRunning, false);
  // Real `playing` fires -> emits ring + kira once.
  s.audioEl.dispatch("playing");
  assert.strictEqual(s.fx.isRunning, true);
  assert.strictEqual(s.fx.activeCount, 3);
  s.drainFrames(30, 20);
  assert.strictEqual(s.fx.isRunning, false);

  // Rebuffer / pause-resume `playing` event -> MUST NOT repeat.
  s.audioEl.dispatch("playing");
  assert.strictEqual(s.fx.isRunning, false);
  assert.strictEqual(s.fx.activeCount, 0);

  // Re-arming the SAME already-selected source -> MUST NOT repeat.
  assert.strictEqual(s.fb.armPlayback(s.audioEl, {
    key: "p1:1",
    src: "/api/projects/p1/chapters/1/audio",
    kind: "chapter",
    playPromise: Promise.resolve(),
  }), false);
  s.audioEl.dispatch("playing");
  assert.strictEqual(s.fx.isRunning, false);

  // Failed playback (rejected promise) -> clears pending, zero effect.
  let rejectPlay;
  const failingPromise = new Promise((_, rej) => { rejectPlay = rej; });
  s.audioEl.src = "/api/projects/p1/chapters/2/audio";
  s.fb.armPlayback(s.audioEl, {
    key: "p1:2",
    src: "/api/projects/p1/chapters/2/audio",
    kind: "chapter",
    playPromise: failingPromise,
  });
  rejectPlay(new Error("NotAllowedError"));
  await new Promise((r) => setTimeout(r, 10));
  s.audioEl.dispatch("playing");
  assert.strictEqual(s.fx.isRunning, false);

  // Selecting a new working source -> fires once.
  s.audioEl.src = "/api/projects/p1/audio/merged?volume_id=1";
  s.fb.armPlayback(s.audioEl, {
    key: "merged:p1:1",
    src: "/api/projects/p1/audio/merged?volume_id=1",
    kind: "merged",
    playPromise: Promise.resolve(),
  });
  s.audioEl.dispatch("playing");
  assert.strictEqual(s.fx.isRunning, true);
  s.drainFrames(30, 20);
  assert.strictEqual(s.fx.isRunning, false);

  // 3) Generation completion gating: never on reload, never on accepted active job, fires once on Phase 5 done.
  const baseDone = {
    id: "p1",
    selected_volume_id: 1,
    active_run_number: 1,
    phases: [
      { id: "analyze", state: "done" },
      { id: "translate", state: "done" },
      { id: "assign_voices", state: "done" },
      { id: "synthesize_audio", state: "done" },
      { id: "merge_export", state: "done" },
    ],
    stats: { included_chapters: 2, current_audio_chapters: 2 },
    job: { active: false, status: "completed", volume_id: 1, run_number: 1, started_at: "2026-12-05T14:00:00Z" },
  };
  // Reload already completed -> no effect!
  assert.strictEqual(s.fb.observeProjectDetail(baseDone), false);
  assert.strictEqual(s.fx.isRunning, false);

  // Observe active job (accepted request) -> records only, no effect!
  const runningJob = Object.assign({}, baseDone, {
    phases: [
      { id: "analyze", state: "running" },
      { id: "translate", state: "pending" },
      { id: "assign_voices", state: "pending" },
      { id: "synthesize_audio", state: "pending" },
      { id: "merge_export", state: "pending" },
    ],
    stats: { included_chapters: 2, current_audio_chapters: 0 },
    job: { active: true, status: "running", volume_id: 1, run_number: 1, started_at: "2026-12-05T14:05:00Z" },
  });
  assert.strictEqual(s.fb.observeProjectDetail(runningJob), false);
  assert.strictEqual(s.fx.isRunning, false);

  // Completed with different started_at -> ignored.
  assert.strictEqual(s.fb.observeProjectDetail(baseDone), false);
  assert.strictEqual(s.fx.isRunning, false);

  // Matching active -> completed with fully current stats -> fires ONCE (and invokes onComplete)!
  let completedCbCount = 0;
  const matchingDone = Object.assign({}, baseDone, {
    job: { active: false, status: "completed", volume_id: 1, run_number: 1, started_at: "2026-12-05T14:05:00Z" },
  });
  assert.strictEqual(s.fb.observeProjectDetail(matchingDone, { onComplete: () => { completedCbCount += 1; } }), true);
  assert.strictEqual(completedCbCount, 1);
  assert.strictEqual(s.fx.isRunning, true);
  s.drainFrames(30, 20);
  assert.strictEqual(s.fx.isRunning, false);

  // Repeated poll of same completed job -> NEVER repeats!
  assert.strictEqual(s.fb.observeProjectDetail(matchingDone, { onComplete: () => { completedCbCount += 1; } }), false);
  assert.strictEqual(completedCbCount, 1);
  assert.strictEqual(s.fx.isRunning, false);

  // 4) Dynamic prefers-reduced-motion toggle mid-effect -> immediately clears & removes canvas!
  assert.strictEqual(s.fb.onImportSuccess({ mode: "append" }), true);
  assert.strictEqual(s.fx.isRunning, true);
  assert.ok(s.fx.canvas !== null);
  s.mql.setMatches(true);
  assert.strictEqual(s.fx.calm, true);
  assert.strictEqual(s.fx.isRunning, false);
  assert.strictEqual(s.fx.activeCount, 0);
  assert.strictEqual(s.fx.canvas, null);
  assert.strictEqual(s.body.children.length, 0);
  assert.ok(s.getCanceledRafs() >= 1);

  // 5) Clean unmount disposal removes audio listeners and global alias.
  s.fb.dispose();
  assert.strictEqual((s.audioEl.listeners.playing || []).length, 0);
  assert.strictEqual((s.audioEl.listeners.error || []).length, 0);
  assert.strictEqual(window.StoryAudiobookFX, undefined);

  // Scenario B: prefers-reduced-motion initially ON -> zero canvas ever created!
  const r = runScenario(true);
  assert.strictEqual(r.fx.calm, true);
  assert.strictEqual(r.fb.onImportSuccess({ mode: "import" }), false);
  r.audioEl.src = "/api/projects/p1/chapters/1/audio";
  r.fb.armPlayback(r.audioEl, { key: "p1:1", src: r.audioEl.src, kind: "chapter", playPromise: Promise.resolve() });
  r.audioEl.dispatch("playing");
  assert.strictEqual(r.createdCanvases.length, 0);
  assert.strictEqual(r.fx.canvas, null);
  assert.strictEqual(r.fx.isRunning, false);
  assert.strictEqual(r.rafQueue.size, 0);
  r.fb.dispose();

  console.log("RICH_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    res_rich = subprocess.run(
        [node_bin, "-e", rich_script, str(fx_path), str(fb_module_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res_rich.returncode == 0 and "RICH_OK" in res_rich.stdout, (
        f"Node rich harness failed:\nSTDOUT:\n{res_rich.stdout}\nSTDERR:\n{res_rich.stderr}"
    )


def test_sakuga_headless_chrome_csp_import_playback_and_reduced_motion(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "audio-demo"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Truyện Nghe Thử")
        proj.set_setting("conversion_mode", "quick")
        proj.set_setting("target_language", TARGET)
        src = tmp_path / "seed.txt"
        src.write_text("Chương một có âm thanh.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Chương 1", "Chương một có âm thanh.")])
        ch = proj.chapters()[0]
        audio_path = proj.audio_path(ch.id, TARGET)
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes(_build_silent_mp3_bytes(80))
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
                (ch.id, TARGET, "fp-demo", 1),
            )
            proj.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch.id, "audio", TARGET, "done"),
            )

    epub_file = tmp_path / "SachMoi.epub"
    epub_file.write_bytes(_build_epub_bytes("Sách Sakuga", [("Chương 1", "Nội dung chương đầu tiên.")]))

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
            E2E_SCRIPTS_DIR / "sakuga_vfx_check.mjs",
            [chrome_bin, server.url, str(epub_file), artifact_dir],
            timeout=60,
        )
        assert proc.returncode == 0 and "CHROME_SAKUGA_OK" in proc.stdout, (
            f"Headless Chrome Sakuga check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def test_sakuga_components_headless_chrome(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    lib_dir = tmp_path / "lib"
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
            E2E_SCRIPTS_DIR / "sakuga_components_check.mjs",
            [chrome_bin, server.url, artifact_dir],
            timeout=60,
        )
        assert proc.returncode == 0 and "COMPONENTS_E2E_OK" in proc.stdout, (
            f"Headless Chrome Sakuga components check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def test_sakuga_select_studio_dropdowns_headless_chrome(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "select-studio"
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / "model.onnx").write_bytes(b"stub")
    tts_cfg = TtsConfig("kokoro", Path(sys.executable), model_dir, "cpu")
    identity = model_identity(tts_cfg)
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Học Viện Trên Mây")
        proj.set_setting("conversion_mode", "quick")
        proj.set_setting("target_language", TARGET)
        v1 = tmp_path / "Hành trình huyền thoại phương Bắc rất dài vượt qua rừng sương mù.txt"
        v1_text = "Ánh nắng sớm chiếu qua khung cửa sổ."
        v1.write_text(v1_text, encoding="utf-8")
        proj.append_volume(v1, [DraftChapter("Chương 1: Khởi hành", v1_text)])
        v2 = tmp_path / "Biên niên sử thành phố nổi trên mây xanh biếc.txt"
        v2_text = "Gió mùa thu thổi qua thư viện cổ."
        v2.write_text(v2_text, encoding="utf-8")
        proj.append_volume(v2, [DraftChapter("Chương 2: Lời hẹn", v2_text)])
        with proj.script_transaction():
            linh = register_character(proj, "Linh Đan", gender="female")
            for ch, text in zip(proj.chapters(), (v1_text, v2_text), strict=True):
                proj.apply_analysis(ch.id, 0, len(text), [AnalysisSpan(0, len(text), "character", linh)], [], {})
                proj.db.execute("UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE chapter=?", (linh, ch.id))
        proj.set_voice(TARGET, voice_role(proj, linh), identity, "vi_nu_tre", False)
        with proj.script_transaction():
            for ch in proj.chapters():
                ap = proj.audio_path(ch.id, TARGET)
                ap.parent.mkdir(parents=True, exist_ok=True)
                ap.write_bytes(_build_silent_mp3_bytes(80))
                proj.db.execute(
                    "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
                    (ch.id, TARGET, f"fp-{ch.id}", 1),
                )
                proj.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "audio", TARGET, "done"),
                )
        project_runs.new_run(proj)
        project_runs.select_run(proj, 1)

    catalog = [
        Voice("vi_nam_tram", "Nam trầm kể chuyện cổ tích miền Bắc (VieNeu v3 Turbo)", "vi"),
        Voice("vi_nu_tre", "Nữ trẻ trong trẻo cho nhân vật chính (VieNeu v3 Turbo)", "vi"),
        *(
            Voice(f"vi_mau_{i:02d}", f"Giọng đọc mẫu số {i:02d} — Phong cách truyện dài tiếng Việt", "vi")
            for i in range(1, 13)
        ),
    ]
    machine = _FakeMachine(
        {
            "tts/engine": "kokoro",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(model_dir),
            "tts/profiles/kokoro/device": "cpu",
        }
    )
    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _: {},
        which_fn=lambda _: "ffmpeg",
        get_secret_fn=lambda _: "",
        set_secret_fn=lambda _u, _v: None,
    )
    controller = WebStudioController(svc, load_catalog_fn=lambda _c, _l: list(catalog))
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=controller)
    artifact_dir = resolve_artifact_dir(tmp_path)

    with running_web_server(server):
        # Pre-warm voice catalog cache via API so #voice-dialog-select has 14 Vietnamese options
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        try:
            conn.request(
                "POST",
                "/api/projects/select-studio/voices/catalog/refresh",
                body=b'{"expected_run_number": 1}',
                headers={
                    "Content-Type": "application/json",
                    "X-CSRF-Token": server.csrf_token,
                    "Origin": server.url,
                },
            )
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 200
        finally:
            conn.close()

        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "sakuga_select_check.mjs",
            [chrome_bin, server.url, artifact_dir],
            timeout=60,
        )
        assert proc.returncode == 0 and "SELECT_STUDIO_E2E_OK" in proc.stdout, (
            f"Headless Chrome Studio select check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
