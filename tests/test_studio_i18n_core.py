"""Foundation tests for Studio i18n engine, static shell catalog, HTML annotations, and browser static QA."""

from __future__ import annotations

from html.parser import HTMLParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import subprocess
import threading
from typing import Any

import pytest

from story_audiobook.web import http_server as web_http_server
from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    find_node_binary,
    require_browser_prereqs,
)

_VIETNAMESE_DIACRITICS_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ"
    r"ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]"
)
_STATIC_ASSETS: dict[str, str] = dict(getattr(web_http_server, "_STATIC_ASSETS"))
_CSP: str = str(getattr(web_http_server, "_CSP"))


class _StaticI18nHtmlAuditParser(HTMLParser):
    """Parse index.html to extract all explicit i18n markers and unannotated Vietnamese strings."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[dict[str, Any]] = []
        self.text_keys: list[str] = []
        self.attr_keys: list[tuple[str, str, str]] = []
        self.unannotated_vi_text: list[tuple[str, str]] = []
        self.unannotated_vi_attrs: list[tuple[str, str, str]] = []
        self.scripts: list[tuple[str, bool, bool]] = []
        self.in_head = False
        self.ui_locale_select: dict[str, Any] | None = None
        self.ui_locale_options: list[tuple[str, str]] = []
        self.ui_locale_label_for = False
        self.has_setup_dialog = False
        self.in_studio = False
        self.in_settings_page = False
        self.settings_page_tag: str | None = None
        self.settings_page_outside_studio = False
        self.settings_page_hidden = False
        self.ui_locale_in_settings_page = False
        self.setup_close_btn_tag: str | None = None
        self.setup_close_btn_in_settings_page = False
        self._in_ui_locale_select = False
        self._current_option_value: str | None = None
        self._current_option_buf: list[str] = []

    def _active_target_ids(self) -> set[str]:
        ids: set[str] = set()
        for entry in self.stack:
            ids.update(entry["target_ids"])
        return ids

    def _active_tabs_ids(self) -> set[str]:
        ids: set[str] = set()
        for entry in self.stack:
            if entry["tabs_id"]:
                ids.add(entry["tabs_id"])
        return ids

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v or "") for k, v in attrs}
        attr_names = {k for k, _ in attrs}
        elem_id = attr_map.get("id", "")

        if tag == "head":
            self.in_head = True
        elif elem_id == "setup-dialog":
            self.has_setup_dialog = True
        elif elem_id == "studio":
            self.in_studio = True
        elif elem_id == "settings-page":
            self.in_settings_page = True
            self.settings_page_tag = tag
            self.settings_page_outside_studio = not self.in_studio
            self.settings_page_hidden = "hidden" in attr_names
        elif elem_id == "setup-close-btn":
            self.setup_close_btn_tag = tag
            self.setup_close_btn_in_settings_page = self.in_settings_page
        elif tag == "script":
            src = attr_map.get("src", "")
            self.scripts.append((src, "defer" in attr_names, self.in_head))
        elif tag == "label" and attr_map.get("for") == "ui-language-select":
            self.ui_locale_label_for = True
        elif tag == "select" and elem_id == "ui-language-select":
            self.ui_locale_select = dict(attr_map)
            self.ui_locale_in_settings_page = self.in_settings_page
            self._in_ui_locale_select = True
        elif tag == "option" and self._in_ui_locale_select:
            self._current_option_value = attr_map.get("value", "")
            self._current_option_buf = []

        target_ids: set[str] = set()
        if "data-i18n-targets" in attr_names:
            for sel in attr_map["data-i18n-targets"].split(","):
                s = sel.strip()
                if s.startswith("#"):
                    target_ids.add(s[1:])

        tabs_id = attr_map.get("data-i18n-tabs", "").strip() if "data-i18n-tabs" in attr_names else ""
        parent_tabs = self._active_tabs_ids()
        is_tabs_host = tag == "sakuga-tabs" and bool(elem_id) and elem_id in parent_tabs
        in_tabs_option = tag == "option" and any(e["is_tabs_host"] for e in self.stack)

        i18n_attrs: set[str] = set()
        if "data-i18n-attrs" in attr_names:
            i18n_attrs = {a.strip() for a in attr_map["data-i18n-attrs"].split(",") if a.strip()}
        if is_tabs_host:
            i18n_attrs.add("label")

        for a_name in sorted(i18n_attrs):
            val = " ".join(attr_map.get(a_name, "").split())
            if val:
                self.attr_keys.append((tag, a_name, val))

        for a_name, a_val in attrs:
            if a_val and a_name not in i18n_attrs and not a_name.startswith("data-i18n"):
                if _VIETNAMESE_DIACRITICS_RE.search(a_val):
                    self.unannotated_vi_attrs.append((tag, a_name, a_val))

        is_text_annotated = (
            "data-i18n" in attr_names
            or (bool(elem_id) and elem_id in self._active_target_ids())
            or in_tabs_option
        )
        explicit_key = " ".join(attr_map.get("data-i18n", "").split()) if "data-i18n" in attr_names else ""

        self.stack.append(
            {
                "tag": tag,
                "id": elem_id,
                "is_text_annotated": is_text_annotated,
                "explicit_key": explicit_key,
                "target_ids": target_ids,
                "tabs_id": tabs_id,
                "is_tabs_host": is_tabs_host,
                "is_ui_locale_option": tag == "option" and self._in_ui_locale_select,
                "text_buf": [],
            }
        )

    def handle_data(self, data: str) -> None:
        if self._current_option_value is not None:
            self._current_option_buf.append(data)
        if self.stack:
            self.stack[-1]["text_buf"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "head":
            self.in_head = False
        if tag == "option" and self._current_option_value is not None:
            self.ui_locale_options.append(
                (self._current_option_value, " ".join("".join(self._current_option_buf).split()))
            )
            self._current_option_value = None
            self._current_option_buf = []
        if tag == "select" and self._in_ui_locale_select:
            self._in_ui_locale_select = False

        while self.stack:
            entry = self.stack.pop()
            if entry["id"] == "studio":
                self.in_studio = False
            elif entry["id"] == "settings-page":
                self.in_settings_page = False
            raw_text = " ".join("".join(entry["text_buf"]).split())
            if entry["is_text_annotated"]:
                key = entry["explicit_key"] or raw_text
                if key:
                    self.text_keys.append(key)
            elif raw_text and not entry["is_ui_locale_option"]:
                if _VIETNAMESE_DIACRITICS_RE.search(raw_text):
                    self.unannotated_vi_text.append((entry["tag"], raw_text))
            if entry["tag"] == tag:
                break


def _run_node(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node binary not installed")
    return subprocess.run(
        [node_bin, "-e", script, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )


def test_i18n_js_syntax_and_static_asset_manifest() -> None:
    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node binary not installed")

    for filename in ("i18n.js", "i18n-shell.js"):
        asset_path = WEB_ASSETS_DIR / filename
        assert asset_path.is_file(), f"Missing asset {asset_path}"
        proc = subprocess.run(
            [node_bin, "--check", str(asset_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {filename}:\n{proc.stderr}"

    expected_i18n_assets = (
        "i18n.js",
        "i18n-shell.js",
        "i18n-workspace.js",
        "i18n-settings.js",
        "i18n-reader.js",
    )
    for asset_name in expected_i18n_assets:
        assert _STATIC_ASSETS.get(asset_name) == "text/javascript; charset=utf-8"
    assert "i18n-components.js" not in _STATIC_ASSETS


def test_index_html_i18n_script_order_annotations_and_catalog_coverage() -> None:
    html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    parser = _StaticI18nHtmlAuditParser()
    parser.feed(html)

    # 1) Script preload order and no i18n-components.js 404 reference
    script_srcs = [src for src, _defer, _in_head in parser.scripts]
    assert "" not in script_srcs, "No inline <script> allowed under strict CSP"
    assert "/assets/i18n-components.js" not in script_srcs

    expected_prefix = [
        "/assets/i18n.js",
        "/assets/i18n-shell.js",
        "/assets/i18n-workspace.js",
        "/assets/i18n-settings.js",
        "/assets/i18n-reader.js",
        "/assets/components/sakuga-core.js",
    ]
    indices = [script_srcs.index(src) for src in expected_prefix]
    assert indices == sorted(indices), f"Unexpected script order: {script_srcs}"
    # i18n.js loads in <head> for pre-paint anti-flash; catalogs load deferred before sakuga-core.
    i18n_entry = next(item for item in parser.scripts if item[0] == "/assets/i18n.js")
    assert i18n_entry[2] is True, "i18n.js should load in <head> to prevent first-paint flash"
    for cat in expected_prefix[1:5]:
        entry = next(item for item in parser.scripts if item[0] == cat)
        assert entry[1] is True, f"{cat} should be deferred"

    # 2) Dedicated #settings-page outside #studio + native #ui-language-select outside save machinery
    assert parser.has_setup_dialog is False, "Legacy <dialog id='setup-dialog'> must be replaced by #settings-page"
    assert parser.settings_page_tag is not None and parser.settings_page_tag != "dialog"
    assert parser.settings_page_outside_studio is True, "#settings-page must live outside #studio"
    assert parser.settings_page_hidden is True, "#settings-page must start hidden in static HTML"
    assert parser.setup_close_btn_tag in {"button", "a"} and parser.setup_close_btn_in_settings_page is True
    assert parser.ui_locale_select is not None
    assert parser.ui_locale_in_settings_page is True
    assert parser.ui_locale_label_for is True
    assert parser.ui_locale_select.get("form") == ""
    assert "name" not in parser.ui_locale_select
    assert parser.ui_locale_options == [("vi", "Tiếng Việt"), ("en", "English")]

    # 3) Zero unannotated author-owned Vietnamese text/attributes left in index.html
    assert parser.unannotated_vi_text == [], f"Unannotated VI text: {parser.unannotated_vi_text}"
    assert parser.unannotated_vi_attrs == [], f"Unannotated VI attrs: {parser.unannotated_vi_attrs}"

    # 4) Every annotated key in index.html exists in i18n-shell.js with zero conflicting duplicates
    all_keys = sorted(set(parser.text_keys) | {val for _, _, val in parser.attr_keys})
    assert len(all_keys) > 80

    harness = r"""
const fs = require("node:fs");
const vm = require("node:vm");
const [i18nPath, shellPath, keysJson] = process.argv.slice(1);
const keys = JSON.parse(keysJson);

const sandbox = {
  window: {},
  document: { documentElement: { setAttribute() {}, dataset: {} }, readyState: "complete" },
  console,
  Intl,
};
sandbox.globalThis = sandbox;
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(i18nPath, "utf8"), sandbox);
vm.runInContext(fs.readFileSync(shellPath, "utf8"), sandbox);

const api = sandbox.StudioI18n;
const conflicts = api.getConflicts();
if (conflicts.length !== 0) {
  throw new Error("Conflicting duplicate keys: " + JSON.stringify(conflicts));
}
const missing = keys.filter((k) => !api.has(k, "en"));
if (missing.length !== 0) {
  throw new Error("Missing EN translations for index.html keys: " + JSON.stringify(missing));
}
api.setLocale("en", { persist: false });
const untranslated = keys.filter((k) => {
  const out = api.t(k);
  return !out || out === k;
});
if (untranslated.length !== 0) {
  throw new Error("EN translation identical to VI source: " + JSON.stringify(untranslated));
}
console.log("SHELL_CATALOG_COVERAGE_OK", keys.length);
"""
    proc = _run_node(
        harness,
        str(WEB_ASSETS_DIR / "i18n.js"),
        str(WEB_ASSETS_DIR / "i18n-shell.js"),
        json.dumps(all_keys, ensure_ascii=False),
    )
    assert proc.returncode == 0, f"Catalog coverage check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "SHELL_CATALOG_COVERAGE_OK" in proc.stdout


def test_i18n_engine_contract_persistence_plurals_and_stubs() -> None:
    harness = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const [i18nPath, shellPath] = process.argv.slice(1);
const i18nSrc = fs.readFileSync(i18nPath, "utf8");
const shellSrc = fs.readFileSync(shellPath, "utf8");

function makeSandbox(opts = {}) {
  const calls = { get: [], set: [], events: [], warns: [] };
  const store = new Map(Object.entries(opts.initialStorage || {}));
  const localStorage = opts.throwStorage
    ? {
        getItem() { throw new Error("SecurityError: blocked"); },
        setItem() { throw new Error("SecurityError: blocked"); },
      }
    : opts.noStorage
    ? undefined
    : {
        getItem(k) { calls.get.push(k); return store.has(k) ? store.get(k) : null; },
        setItem(k, v) { calls.set.push([k, v]); store.set(k, String(v)); },
      };

  const docEl = {
    lang: "vi",
    dataset: {},
    attrs: new Map(),
    classes: new Set(),
    setAttribute(k, v) { this.attrs.set(k, v); if (k === "lang") this.lang = v; },
    classList: {
      add(c) { docEl.classes.add(c); },
      remove(c) { docEl.classes.delete(c); },
      contains(c) { return docEl.classes.has(c); },
    },
  };

  const sandbox = {
    Intl,
    CustomEvent: class CustomEvent {
      constructor(type, init) { this.type = type; this.detail = init ? init.detail : undefined; }
    },
    console: {
      log: console.log,
      warn(msg) { calls.warns.push(String(msg)); },
    },
    localStorage,
    dispatchEvent(ev) { calls.events.push(ev); },
    document: opts.minimalDoc
      ? { createElement() { return {}; } }
      : {
          readyState: opts.readyState || "loading",
          documentElement: docEl,
          title: "StoryAudiobook — Studio cục bộ",
          addEventListener() {},
        },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(i18nSrc, sandbox);
  if (opts.loadShell) vm.runInContext(shellSrc, sandbox);
  return { sandbox, api: sandbox.StudioI18n, calls, store, docEl };
}

// 1) First launch defaults to vi with ZERO storage writes at hydration
{
  const { api, calls, docEl } = makeSandbox();
  assert.equal(api.locale, "vi");
  assert.equal(docEl.lang, "vi");
  assert.equal(docEl.classes.has("i18n-pending"), false);
  assert.equal(calls.set.length, 0, "No storage writes during hydration");
}

// 2) Invalid stored value falls back to vi with ZERO writes at hydration
{
  const { api, calls, docEl } = makeSandbox({ initialStorage: { story_audiobook_ui_locale: "fr-FR" } });
  assert.equal(api.locale, "vi");
  assert.equal(docEl.lang, "vi");
  assert.equal(calls.set.length, 0);
  // Explicit invalid setLocale normalizes & persists safe vi default
  assert.equal(api.setLocale("bogus"), "vi");
  assert.deepEqual(calls.set, [["story_audiobook_ui_locale", "vi"]]);
}

// 3) Blocked storage never throws and works in memory
{
  const { api, docEl } = makeSandbox({ throwStorage: true });
  assert.equal(api.locale, "vi");
  api.register({ "Xin chào {name}": "Hello {name}" });
  assert.equal(api.setLocale("en"), "en");
  assert.equal(docEl.lang, "en");
  assert.equal(api.t("Xin chào {name}", { name: "Minh" }), "Hello Minh");
}

// 4) Saved EN sets anti-flash class while document is loading
{
  const { api, calls, docEl } = makeSandbox({ initialStorage: { story_audiobook_ui_locale: "en" }, readyState: "loading" });
  assert.equal(api.locale, "en");
  assert.equal(docEl.lang, "en");
  assert.equal(docEl.classes.has("i18n-pending"), true);
  assert.equal(calls.set.length, 0);
  api.apply(api ? undefined : null);
  assert.equal(docEl.classes.has("i18n-pending"), false);
}

// 5) Minimal Node doc stub fallback (no querySelectorAll, no documentElement, no localStorage)
{
  const { api } = makeSandbox({ minimalDoc: true, noStorage: true, loadShell: true });
  assert.equal(api.locale, "vi");
  assert.equal(api.t("Cài đặt"), "Cài đặt");
  api.setLocale("en");
  assert.equal(api.t("Cài đặt"), "Settings");
}

// 6) Interpolation safety (verbatim names/paths/URLs/$&/{nested}), plural rules, Intl number & date, conflicts, events
{
  const { api, calls } = makeSandbox();
  api.register({
    "Gán giọng cho {name}": "Assign voice for {name}",
    "{count} chương": { one: "{count} chapter", other: "{count} chapters" },
    "Tệp {file} tại {url}": "File {file} at {url}",
    "Đếm {count}": { zero: "No items", one: "1 item", other: "{count} items" },
  });
  // Idempotent duplicate does NOT create conflict
  api.register({ "Gán giọng cho {name}": "Assign voice for {name}" });
  assert.equal(api.getConflicts().length, 0);
  // Conflicting duplicate keeps first entry and logs warning/conflict
  api.register({ "Gán giọng cho {name}": "Different {name}" });
  assert.equal(api.getConflicts().length, 1);
  assert.equal(calls.warns.length, 1);

  const subEvents = [];
  const unsub = api.subscribe((next, prev) => subEvents.push([next, prev]));

  assert.equal(api.t("Gán giọng cho {name}", { name: "Lan $& {other}" }), "Gán giọng cho Lan $& {other}");
  assert.equal(api.setLocale("en"), "en");
  assert.equal(api.t("Gán giọng cho {name}", { name: "Lan $& {other}" }), "Assign voice for Lan $& {other}");
  assert.equal(api.t("Tệp {file} tại {url}", { file: "C:\\books\\a.epub", url: "http://127.0.0.1:8765" }), "File C:\\books\\a.epub at http://127.0.0.1:8765");
  assert.equal(api.t("{count} chương", { count: 1 }), "1 chapter");
  assert.equal(api.t("{count} chương", { count: 0 }), "0 chapters");
  assert.equal(api.t("{count} chương", { count: 5 }), "5 chapters");
  assert.equal(api.t("Đếm {count}", { count: 0 }), "No items");
  assert.equal(api.t("Đếm {count}", { count: 1 }), "1 item");
  assert.equal(api.t("Đếm {count}", { count: 3 }), "3 items");
  // Missing key falls back to source template with interpolation
  assert.equal(api.t("Chưa đăng ký {x}", { x: 42 }), "Chưa đăng ký 42");

  // Intl number and date formatting
  assert.equal(api.number(12345), "12,345");
  assert.equal(api.number("not-a-number"), "not-a-number");
  const enDate = api.date("2026-01-15T00:00:00Z", { timeZone: "UTC", month: "long", year: "numeric" });
  assert.match(enDate, /January/i);

  assert.deepEqual(subEvents, [["en", "vi"]]);
  assert.equal(calls.events.length, 1);
  assert.equal(calls.events[0].type, "studio:localechange");
  assert.equal(calls.events[0].detail.locale, "en");
  assert.equal(calls.events[0].detail.previousLocale, "vi");

  unsub();
  api.setLocale("vi");
  assert.deepEqual(subEvents, [["en", "vi"]]);
  assert.equal(api.number(12345), "12.345");
  const viDate = api.date("2026-01-15T00:00:00Z", { timeZone: "UTC", month: "long", year: "numeric" });
  assert.match(viDate, /tháng 1/i);
}

console.log("I18N_ENGINE_CONTRACT_OK");
"""
    proc = _run_node(
        harness,
        str(WEB_ASSETS_DIR / "i18n.js"),
        str(WEB_ASSETS_DIR / "i18n-shell.js"),
    )
    assert proc.returncode == 0, f"Engine contract test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "I18N_ENGINE_CONTRACT_OK" in proc.stdout


def test_static_html_browser_qa_both_locales_and_mobile(tmp_path: Path) -> None:
    """Independent headless browser QA of static index.html in VI and EN across desktop & phone."""
    node_bin, chrome_bin = require_browser_prereqs()

    recorded_requests: list[tuple[str, str]] = []
    # Serve static assets ONLY (returning empty JS for app.js and not-yet-integrated sibling catalogs)
    # so this foundation QA verifies static HTML + Sakuga components + i18n.js/i18n-shell.js in isolation.
    stub_js_assets = {
        "i18n-workspace.js",
        "i18n-settings.js",
        "i18n-reader.js",
        "app.js",
    }

    class _StaticQaHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_headers(self, content_type: str, length: int) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("Cache-Control", "no-cache")

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            recorded_requests.append(("GET", path))
            if path in {"/", "/index.html"}:
                html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
                body = html.replace("{{CSRF_TOKEN}}", "static-qa-token").encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_headers("text/html; charset=utf-8", len(body))
                self.end_headers()
                self.wfile.write(body)
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/") :]
                ctype = _STATIC_ASSETS.get(rel)
                if ctype is None:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.end_headers()
                    return
                if rel in stub_js_assets:
                    payload = b"/* static QA stub */\n"
                else:
                    file_path = WEB_ASSETS_DIR / rel
                    if not file_path.is_file():
                        self.send_response(HTTPStatus.NOT_FOUND)
                        self.end_headers()
                        return
                    payload = file_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self._send_headers(ctype, len(payload))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(HTTPStatus.NOT_FOUND)
            self.end_headers()

        def do_POST(self) -> None:
            recorded_requests.append(("POST", self.path))
            self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _StaticQaHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    script_path = tmp_path / "static_i18n_qa.mjs"
    cdp_harness_url = (E2E_SCRIPTS_DIR / "cdp_harness.mjs").as_uri()
    script_path.write_text(
        f"""
import assert from "node:assert/strict";
import {{ withBrowserSession }} from {json.dumps(cdp_harness_url)};

const cfg = JSON.parse(process.argv[2]);

async function run() {{
  await withBrowserSession(
    {{
      chromeBin: cfg.chromeBin,
      viewport: {{ width: 1280, height: 800, deviceScaleFactor: 1, mobile: false }},
      reducedMotion: true,
      sessionLabel: "studio-i18n-static-qa",
    }},
    async (session) => {{
    // 1) Initial load defaults to VI with zero storage writes and zero CSP/console errors
    await session.navigate(cfg.baseUrl + "/");
    await session.waitFor(`document.readyState === "complete" && Boolean(window.StudioI18n)`, {{ timeoutMs: 10000 }});
    const initial = await session.evalJs(`(() => ({{
      lang: document.documentElement.lang,
      pendingClass: document.documentElement.classList.contains("i18n-pending"),
      title: document.title,
      locale: window.StudioI18n.locale,
      stored: window.localStorage.getItem("story_audiobook_ui_locale"),
      selectVal: document.getElementById("ui-language-select")?.value,
      selectForm: document.getElementById("ui-language-select")?.form === null,
      options: Array.from(document.getElementById("ui-language-select")?.options || []).map((o) => [o.value, o.textContent]),
      inlineStyles: document.querySelectorAll("head style, body style").length,
      phaseTabTexts: Array.from(document.getElementById("phase-strip")?.shadowRoot?.querySelectorAll("button[role=tab]") || []).map((b) => b.textContent),
      phaseTabLabel: document.getElementById("phase-strip")?.shadowRoot?.querySelector("[role=tablist]")?.getAttribute("aria-label"),
      settingsTabTexts: ["settings-tab-ai", "settings-tab-tts", "settings-tab-overview"].map((id) => document.getElementById(id)?.textContent),
      baseUrlLabel: document.getElementById("settings-base-url")?.shadowRoot?.querySelector(".in-label")?.textContent,
      clearKeyLabel: document.getElementById("settings-clear-api-key")?.shadowRoot?.querySelector(".cb-text")?.textContent,
      voiceLockLabel: document.getElementById("voice-dialog-lock")?.shadowRoot?.querySelector(".tg-text")?.textContent,
      modeOptions: Array.from(document.getElementById("settings-mode")?.shadowRoot?.querySelectorAll("option") || []).map((o) => o.textContent),
      ffmpegCmd: document.getElementById("settings-ffmpeg-cmd")?.textContent,
    }}))()`);

    assert.equal(initial.lang, "vi");
    assert.equal(initial.pendingClass, false);
    assert.equal(initial.title, "StoryAudiobook — Studio cục bộ");
    assert.equal(initial.locale, "vi");
    assert.equal(initial.stored, null, "Hydration must not write to localStorage");
    assert.equal(initial.selectVal, "vi");
    assert.equal(initial.selectForm, true, "#ui-language-select must be outside #settings-form");
    assert.deepEqual(initial.options, [["vi", "Tiếng Việt"], ["en", "English"]]);
    assert.equal(initial.inlineStyles, 0);
    assert.deepEqual(initial.phaseTabTexts, ["Phân tích", "Dịch", "Gán giọng", "Tạo audio", "Ghép"]);
    assert.equal(initial.phaseTabLabel, "Tiến trình 5 bước");
    assert.deepEqual(initial.settingsTabTexts, ["Kết nối AI", "Giọng đọc & FFmpeg", "Trạng thái & Token"]);
    assert.equal(initial.baseUrlLabel, "Địa chỉ máy chủ AI");
    assert.equal(initial.clearKeyLabel, "Xóa khóa API đã lưu cho máy chủ này");
    assert.equal(initial.voiceLockLabel, "Giữ giọng này khi chạy lại bước Gán giọng");
    assert.equal(initial.modeOptions[0], "prompt (tương thích rộng)");
    assert.equal(initial.ffmpegCmd, "winget install Gyan.FFmpeg");

    // 2) Reveal dedicated Settings page, install listener, switch native #ui-language-select to EN
    const switchedEn = await session.evalJs(`(() => {{
      const events = [];
      window.addEventListener("studio:localechange", (e) => events.push(e.detail));
      const studio = document.getElementById("studio");
      const mobileTopbar = document.getElementById("mobile-topbar");
      const page = document.getElementById("settings-page");
      if (studio) studio.hidden = true;
      if (mobileTopbar) mobileTopbar.hidden = true;
      page.hidden = false;
      const pageRect = page.getBoundingClientRect();
      const closeBtn = document.getElementById("setup-close-btn");
      const closeRect = closeBtn ? closeBtn.getBoundingClientRect() : null;
      const sel = document.getElementById("ui-language-select");
      const rectBefore = sel.getBoundingClientRect();
      sel.value = "en";
      sel.dispatchEvent(new Event("change", {{ bubbles: true }}));
      const rectAfter = sel.getBoundingClientRect();
      const viRe = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]/;
      const remainingVi = [];
      for (const el of document.querySelectorAll("[data-i18n]")) {{
        if (viRe.test(el.textContent || "")) remainingVi.push(el.textContent);
      }}
      for (const el of document.querySelectorAll("[data-i18n-attrs]")) {{
        for (const a of (el.getAttribute("data-i18n-attrs") || "").split(",")) {{
          const v = el.getAttribute(a.trim()) || "";
          if (viRe.test(v)) remainingVi.push(a + "=" + v);
        }}
      }}
      return {{
        events,
        legacyDialogAbsent: !document.getElementById("setup-dialog"),
        pageNotDialog: Boolean(page && page.tagName !== "DIALOG"),
        pageOutsideStudio: Boolean(page && studio && !studio.contains(page)),
        pageVisible: pageRect.width >= window.innerWidth - 2 && pageRect.height > 200,
        closeVisible: Boolean(closeRect && closeRect.width > 0 && closeRect.height > 0),
        visible: rectBefore.width > 40 && rectBefore.height >= 28 && rectAfter.width > 40,
        lang: document.documentElement.lang,
        title: document.title,
        stored: window.localStorage.getItem("story_audiobook_ui_locale"),
        setupTitle: document.getElementById("setup-title")?.textContent,
        localeLabel: document.querySelector('label[for="ui-language-select"]')?.textContent,
        options: Array.from(sel.options).map((o) => [o.value, o.textContent]),
        phaseTabTexts: Array.from(document.getElementById("phase-strip")?.shadowRoot?.querySelectorAll("button[role=tab]") || []).map((b) => b.textContent),
        phaseTabLabel: document.getElementById("phase-strip")?.shadowRoot?.querySelector("[role=tablist]")?.getAttribute("aria-label"),
        settingsTabTexts: ["settings-tab-ai", "settings-tab-tts", "settings-tab-overview"].map((id) => document.getElementById(id)?.textContent),
        baseUrlLabel: document.getElementById("settings-base-url")?.shadowRoot?.querySelector(".in-label")?.textContent,
        baseUrlPh: document.getElementById("settings-base-url")?.shadowRoot?.querySelector("input")?.getAttribute("placeholder"),
        clearKeyLabel: document.getElementById("settings-clear-api-key")?.shadowRoot?.querySelector(".cb-text")?.textContent,
        voiceLockLabel: document.getElementById("voice-dialog-lock")?.shadowRoot?.querySelector(".tg-text")?.textContent,
        voiceSaveText: document.getElementById("voice-dialog-save-btn")?.textContent,
        voiceCancelText: document.getElementById("voice-dialog-cancel-btn")?.textContent,
        primaryActionText: document.getElementById("primary-action-label")?.textContent,
        sliderAria: document.getElementById("player-volume-slider")?.shadowRoot?.querySelector("input")?.getAttribute("aria-label"),
        modeOptions: Array.from(document.getElementById("settings-mode")?.shadowRoot?.querySelectorAll("option") || []).map((o) => o.textContent),
        ffmpegCopy: document.querySelector(".install-guide-copy")?.textContent?.replace(/\\\\s+/g, " ").trim(),
        ffmpegCmd: document.getElementById("settings-ffmpeg-cmd")?.textContent,
        remainingVi,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        pageOverflow: page.scrollWidth - page.clientWidth,
      }};
    }})()`);

    assert.deepEqual(switchedEn.events, [{{ locale: "en", previousLocale: "vi" }}]);
    assert.equal(switchedEn.legacyDialogAbsent, true);
    assert.equal(switchedEn.pageNotDialog, true);
    assert.equal(switchedEn.pageOutsideStudio, true);
    assert.equal(switchedEn.pageVisible, true);
    assert.equal(switchedEn.closeVisible, true);
    assert.equal(switchedEn.visible, true);
    assert.equal(switchedEn.lang, "en");
    assert.equal(switchedEn.title, "StoryAudiobook — Local Studio");
    assert.equal(switchedEn.stored, "en");
    assert.equal(switchedEn.setupTitle, "Settings & Token usage");
    assert.equal(switchedEn.localeLabel, "Interface language");
    assert.deepEqual(switchedEn.options, [["vi", "Tiếng Việt"], ["en", "English"]]);
    assert.deepEqual(switchedEn.phaseTabTexts, ["Analyze", "Translate", "Assign voices", "Audio", "Merge"]);
    assert.equal(switchedEn.phaseTabLabel, "5-step progress");
    assert.deepEqual(switchedEn.settingsTabTexts, ["AI Connection", "Voices & FFmpeg", "Status & Tokens"]);
    assert.equal(switchedEn.baseUrlLabel, "AI server URL");
    assert.equal(switchedEn.baseUrlPh, "https://api.example.com/v1 or http://127.0.0.1:8080/v1");
    assert.equal(switchedEn.clearKeyLabel, "Delete saved API key for this server");
    assert.equal(switchedEn.voiceLockLabel, "Keep this voice when re-running Assign voices");
    assert.equal(switchedEn.voiceSaveText, "Save voice");
    assert.equal(switchedEn.voiceCancelText, "Cancel");
    assert.equal(switchedEn.primaryActionText, "Start");
    assert.equal(switchedEn.sliderAria, "Volume");
    assert.equal(switchedEn.modeOptions[0], "prompt (broad compatibility)");
    assert.equal(switchedEn.ffmpegCmd, "winget install Gyan.FFmpeg");
    assert.equal(switchedEn.ffmpegCopy, "Run winget install Gyan.FFmpeg then restart the web server.");
    assert.deepEqual(switchedEn.remainingVi, []);
    assert.ok(switchedEn.overflow <= 0, `Desktop EN overflow: ${{switchedEn.overflow}}`);
    assert.ok(switchedEn.pageOverflow <= 1, `Desktop EN settings page overflow: ${{switchedEn.pageOverflow}}`);

    // 3) Mobile 390x844 and 320x844: Settings page header + #ui-language-select visible, zero horizontal overflow
    for (const vp of [{{ width: 390, height: 844 }}, {{ width: 320, height: 844 }}]) {{
      await session.setViewport({{ width: vp.width, height: vp.height, deviceScaleFactor: 2, mobile: true }});
      const mob = await session.evalJs(`(() => {{
        const page = document.getElementById("settings-page");
        const sel = document.getElementById("ui-language-select");
        const rect = sel.getBoundingClientRect();
        return {{
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          pageOverflow: page.scrollWidth - page.clientWidth,
          rect: {{ left: rect.left, right: rect.right, width: rect.width, height: rect.height }},
          vw: window.innerWidth,
        }};
      }})()`);
      assert.ok(mob.overflow <= 0, `Phone ${{vp.width}}px overflow: ${{mob.overflow}}`);
      assert.ok(mob.pageOverflow <= 1, `Phone ${{vp.width}}px settings page overflow: ${{mob.pageOverflow}}`);
      assert.ok(mob.rect.width > 60 && mob.rect.height >= 34, `Phone ${{vp.width}}px select size: ${{JSON.stringify(mob.rect)}}`);
      assert.ok(mob.rect.left >= 0 && mob.rect.right <= mob.vw + 1, `Phone ${{vp.width}}px select clipped: ${{JSON.stringify(mob.rect)}}`);
    }}

    // 4) Dynamic overwrite protection: app-mutated text/attr must NOT be clobbered on locale switch
    const dynamicGuard = await session.evalJs(`(() => {{
      const heading = document.getElementById("voices-heading");
      const playBtn = document.getElementById("play-pause-btn");
      heading.textContent = "Voices · Vol 1";
      playBtn.setAttribute("aria-label", "Pause");
      window.StudioI18n.setLocale("vi");
      return {{
        headingAfterVi: heading.textContent,
        playAriaAfterVi: playBtn.getAttribute("aria-label"),
        setupTitleAfterVi: document.getElementById("setup-title")?.textContent,
      }};
    }})()`);
    assert.equal(dynamicGuard.headingAfterVi, "Voices · Vol 1");
    assert.equal(dynamicGuard.playAriaAfterVi, "Pause");
    assert.equal(dynamicGuard.setupTitleAfterVi, "Cài đặt & Thống kê token");

    // 5) Reload with saved EN renders EN cleanly from first upgrade & clears i18n-pending
    await session.evalJs(`window.StudioI18n.setLocale("en")`);
    await session.setViewport({{ width: 1280, height: 800, deviceScaleFactor: 1, mobile: false }});
    await session.navigate(cfg.baseUrl + "/");
    await session.waitFor(`document.readyState === "complete" && Boolean(window.StudioI18n)`, {{ timeoutMs: 10000 }});
    const reloadedEn = await session.evalJs(`(() => ({{
      lang: document.documentElement.lang,
      pendingClass: document.documentElement.classList.contains("i18n-pending"),
      title: document.title,
      selectVal: document.getElementById("ui-language-select")?.value,
      phaseTabTexts: Array.from(document.getElementById("phase-strip")?.shadowRoot?.querySelectorAll("button[role=tab]") || []).map((b) => b.textContent),
      phaseTabLabel: document.getElementById("phase-strip")?.shadowRoot?.querySelector("[role=tablist]")?.getAttribute("aria-label"),
    }}))()`);
    assert.equal(reloadedEn.lang, "en");
    assert.equal(reloadedEn.pendingClass, false);
    assert.equal(reloadedEn.title, "StoryAudiobook — Local Studio");
    assert.equal(reloadedEn.selectVal, "en");
    assert.deepEqual(reloadedEn.phaseTabTexts, ["Analyze", "Translate", "Assign voices", "Audio", "Merge"]);
    assert.equal(reloadedEn.phaseTabLabel, "5-step progress");

    // 6) Invalid localStorage value reloads cleanly as VI without writing to localStorage
    await session.evalJs(`window.localStorage.setItem("story_audiobook_ui_locale", "invalid-lang")`);
    await session.navigate(cfg.baseUrl + "/");
    await session.waitFor(`document.readyState === "complete" && Boolean(window.StudioI18n)`, {{ timeoutMs: 10000 }});
    const invalidReload = await session.evalJs(`(() => ({{
      lang: document.documentElement.lang,
      locale: window.StudioI18n.locale,
      stored: window.localStorage.getItem("story_audiobook_ui_locale"),
      selectVal: document.getElementById("ui-language-select")?.value,
    }}))()`);
    assert.equal(invalidReload.lang, "vi");
    assert.equal(invalidReload.locale, "vi");
    assert.equal(invalidReload.stored, "invalid-lang", "Hydration must not mutate localStorage");
    assert.equal(invalidReload.selectVal, "vi");

    session.assertNoErrors();
    console.log("STATIC_I18N_BROWSER_QA_OK");
    }}
  );
}}

run().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
""",
        encoding="utf-8",
    )

    try:
        payload = json.dumps({"chromeBin": chrome_bin, "baseUrl": f"http://127.0.0.1:{port}"})
        proc = subprocess.run(
            [node_bin, str(script_path), payload],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
            check=False,
        )
        assert proc.returncode == 0, f"Browser static QA failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        assert "STATIC_I18N_BROWSER_QA_OK" in proc.stdout
        # Ensure zero POSTs were ever issued during locale switching
        posts = [req for req in recorded_requests if req[0] == "POST"]
        assert posts == [], f"Unexpected POST requests during locale QA: {posts}"
    finally:
        server.shutdown()
        server.server_close()
