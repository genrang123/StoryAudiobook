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

from story_audiobook.web.middleware import CSP
from story_audiobook.web.routers.static import STATIC_ASSETS
from _frontend_esm_support import (
    FRONTEND_SRC_DIR,
    check_frontend_files_syntax,
    run_frontend_esm,
)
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
_STATIC_ASSETS: dict[str, str] = dict(STATIC_ASSETS)
_CSP: str = CSP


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


def test_i18n_js_syntax_and_static_asset_manifest() -> None:
    check_frontend_files_syntax(
        [
            FRONTEND_SRC_DIR / "i18n" / "index.jsx",
            FRONTEND_SRC_DIR / "i18n" / "runtime.js",
            FRONTEND_SRC_DIR / "i18n" / "prepaint.js",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "index.js",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "shell.json",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "workspace.json",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "settings.json",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "reader.json",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "batch.json",
        ]
    )

    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node binary not installed")

    bundle_path = WEB_ASSETS_DIR / "studio-react.js"
    assert bundle_path.is_file(), f"Missing shipped React bundle {bundle_path}"
    proc = subprocess.run(
        [node_bin, "--check", str(bundle_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed for studio-react.js:\n{proc.stderr}"

    assert _STATIC_ASSETS.get("studio-react.js") == "text/javascript; charset=utf-8"
    retired_assets = (
        "i18n.js",
        "i18n-shell.js",
        "i18n-workspace.js",
        "i18n-settings.js",
        "i18n-reader.js",
        "i18n-components.js",
        "app.js",
        "reader.js",
        "phase-translation.js",
        "player.js",
        "phase-voices.js",
        "omni-batch.js",
    )
    for retired in retired_assets:
        assert retired not in _STATIC_ASSETS, f"Retired legacy script {retired} must not be in _STATIC_ASSETS"


def test_index_html_i18n_script_order_annotations_and_catalog_coverage() -> None:
    html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
    parser = _StaticI18nHtmlAuditParser()
    parser.feed(html)

    # 1) Normal single-local-script React bootstrap in <head>, zero inline scripts, zero legacy scripts
    script_srcs = [src for src, _defer, _in_head in parser.scripts]
    assert "" not in script_srcs, "No inline <script> allowed under strict CSP"
    assert script_srcs == ["/assets/studio-react.js"], (
        f"Expected single local React entry script /assets/studio-react.js, got: {script_srcs}"
    )
    entry_script = parser.scripts[0]
    assert entry_script[2] is True, (
        "studio-react.js should load in <head> for synchronous pre-paint anti-flash and hydration"
    )
    for retired_src in (
        "/assets/i18n.js",
        "/assets/i18n-shell.js",
        "/assets/i18n-workspace.js",
        "/assets/i18n-settings.js",
        "/assets/i18n-reader.js",
        "/assets/i18n-components.js",
        "/assets/app.js",
        "/assets/reader.js",
        "/assets/phase-translation.js",
        "/assets/player.js",
        "/assets/phase-voices.js",
        "/assets/omni-batch.js",
    ):
        assert retired_src not in script_srcs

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

    # 4) Every annotated key in index.html exists in frontend/src/i18n/catalogs/shell.json with zero conflicting duplicates
    all_keys = sorted(set(parser.text_keys) | {val for _, _, val in parser.attr_keys})
    assert len(all_keys) > 80

    harness = r"""
import assert from "node:assert/strict";
import { createI18n } from "./frontend/src/i18n/index.jsx";

const keys = JSON.parse(__TEST_ARGS__[0]);

const shellOnly = createI18n({
  window: null,
  document: null,
  storage: null,
  catalogs: ["shell"],
  prepaint: false,
  exposeGlobal: false,
});
assert.deepEqual(
  shellOnly.getConflicts(),
  [],
  "Conflicting duplicate keys in shell catalog: " + JSON.stringify(shellOnly.getConflicts()),
);
const missing = keys.filter((k) => !shellOnly.has(k, "en"));
assert.deepEqual(
  missing,
  [],
  "Missing EN translations for index.html keys: " + JSON.stringify(missing),
);
shellOnly.setLocale("en", { persist: false });
const untranslated = keys.filter((k) => {
  const out = shellOnly.t(k);
  return !out || out === k;
});
assert.deepEqual(
  untranslated,
  [],
  "EN translation identical to VI source: " + JSON.stringify(untranslated),
);
shellOnly.dispose();

// Also verify all 5 built-in catalogs load together with zero key conflicts
const allCatalogs = createI18n({
  window: null,
  document: null,
  storage: null,
  prepaint: false,
  exposeGlobal: false,
});
assert.deepEqual(
  allCatalogs.getConflicts(),
  [],
  "Conflicting duplicate keys across built-in catalogs: " + JSON.stringify(allCatalogs.getConflicts()),
);
allCatalogs.dispose();
console.log("SHELL_CATALOG_COVERAGE_OK", keys.length);
"""
    proc = run_frontend_esm(harness, json.dumps(all_keys, ensure_ascii=False), loader="js")
    assert "SHELL_CATALOG_COVERAGE_OK" in proc.stdout


def test_i18n_engine_contract_persistence_plurals_and_stubs() -> None:
    harness = r"""
import assert from "node:assert/strict";
import {
  STANDALONE_FALLBACK,
  createI18n,
  createStandaloneFallback,
} from "./frontend/src/i18n/index.jsx";

function makeInstance(opts = {}) {
  const calls = { get: [], set: [], events: [], warns: [] };
  const store = new Map(Object.entries(opts.initialStorage || {}));
  const localStorage = opts.throwStorage
    ? {
        getItem() { throw new Error("SecurityError: blocked"); },
        setItem() { throw new Error("SecurityError: blocked"); },
      }
    : opts.noStorage
    ? null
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

  const fakeWin = {
    CustomEvent: class CustomEvent {
      constructor(type, init) { this.type = type; this.detail = init ? init.detail : undefined; }
    },
    localStorage,
    dispatchEvent(ev) { calls.events.push(ev); },
  };
  const fakeDoc = opts.minimalDoc
    ? { createElement() { return {}; } }
    : {
        readyState: opts.readyState || "loading",
        documentElement: docEl,
        title: "StoryAudiobook — Studio cục bộ",
        addEventListener() {},
        removeEventListener() {},
      };

  const api = createI18n({
    window: fakeWin,
    document: fakeDoc,
    storage: localStorage,
    catalogs: opts.loadShell ? ["shell"] : null,
    exposeGlobal: false,
    console: {
      log: console.log,
      warn(msg) { calls.warns.push(String(msg)); },
    },
  });
  return { api, calls, store, docEl, fakeWin, fakeDoc };
}

// 1) First launch defaults to vi with ZERO storage writes at hydration
{
  const { api, calls, docEl } = makeInstance();
  assert.equal(api.locale, "vi");
  assert.equal(docEl.lang, "vi");
  assert.equal(docEl.classes.has("i18n-pending"), false);
  assert.equal(calls.set.length, 0, "No storage writes during hydration");
  assert.equal(api.getServerSnapshot().locale, "vi", "SSR server snapshot must remain immutable vi");
  api.dispose();
}

// 2) Invalid stored value falls back to vi with ZERO writes at hydration
{
  const { api, calls, docEl } = makeInstance({ initialStorage: { story_audiobook_ui_locale: "fr-FR" } });
  assert.equal(api.locale, "vi");
  assert.equal(docEl.lang, "vi");
  assert.equal(calls.set.length, 0);
  // Explicit invalid setLocale normalizes & persists safe vi default
  assert.equal(api.setLocale("bogus"), "vi");
  assert.deepEqual(calls.set, [["story_audiobook_ui_locale", "vi"]]);
  api.dispose();
}

// 3) Blocked storage never throws and works in memory
{
  const { api, docEl } = makeInstance({ throwStorage: true });
  assert.equal(api.locale, "vi");
  api.register({ "Xin chào {name}": "Hello {name}" });
  assert.equal(api.setLocale("en"), "en");
  assert.equal(docEl.lang, "en");
  assert.equal(api.t("Xin chào {name}", { name: "Minh" }), "Hello Minh");
  api.dispose();
}

// 4) Saved EN sets anti-flash class while document is loading
{
  const { api, calls, docEl } = makeInstance({ initialStorage: { story_audiobook_ui_locale: "en" }, readyState: "loading" });
  assert.equal(api.locale, "en");
  assert.equal(docEl.lang, "en");
  assert.equal(docEl.classes.has("i18n-pending"), true);
  assert.equal(calls.set.length, 0);
  assert.equal(api.getServerSnapshot().locale, "vi");
  assert.equal(api.getSnapshot().locale, "en");
  api.apply(undefined);
  assert.equal(docEl.classes.has("i18n-pending"), false);
  api.dispose();
}

// 5) Minimal Node doc stub fallback (no querySelectorAll, no documentElement, no localStorage)
{
  const { api } = makeInstance({ minimalDoc: true, noStorage: true, loadShell: true });
  assert.equal(api.locale, "vi");
  assert.equal(api.t("Cài đặt"), "Cài đặt");
  api.setLocale("en");
  assert.equal(api.t("Cài đặt"), "Settings");
  api.dispose();
}

// 6) Interpolation safety (verbatim names/paths/URLs/$&/{nested}), plural rules, Intl number & date, conflicts, events
{
  const { api, calls } = makeInstance();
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
  const gen0 = api.getLocaleGeneration();

  assert.equal(api.t("Gán giọng cho {name}", { name: "Lan $& {other}" }), "Gán giọng cho Lan $& {other}");
  assert.equal(api.setLocale("en"), "en");
  assert.ok(api.getLocaleGeneration() > gen0);
  assert.equal(api.isCurrentLocaleGeneration(gen0), false);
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
  api.dispose();
}

// 7) Per-instance isolation, dispose lifecycle, and standalone fallback contract
{
  const a = makeInstance({ loadShell: true });
  const b = makeInstance({ loadShell: true });
  assert.equal(typeof globalThis.StudioI18n, "undefined", "createI18n must not leak onto globalThis");
  a.api.setLocale("en", { persist: false });
  assert.equal(a.api.locale, "en");
  assert.equal(b.api.locale, "vi", "Sibling i18n instances must remain isolated");
  assert.equal(a.api.t("Cài đặt"), "Settings");
  assert.equal(b.api.t("Cài đặt"), "Cài đặt");

  a.api.dispose();
  assert.equal(a.api.isDisposed(), true);
  assert.equal(a.api.setLocale("vi", { persist: false }), "en", "Disposed instance ignores setLocale");
  b.api.dispose();

  const solo = createStandaloneFallback("vi");
  assert.equal(solo.locale, "vi");
  assert.equal(solo.t("Xin chào {name}", { name: "An" }), "Xin chào An");
  assert.equal(STANDALONE_FALLBACK.locale, "vi");
  assert.equal(STANDALONE_FALLBACK.number(1234), "1.234");
}

console.log("I18N_ENGINE_CONTRACT_OK");
"""
    proc = run_frontend_esm(harness, loader="js")
    assert "I18N_ENGINE_CONTRACT_OK" in proc.stdout


def test_static_html_browser_qa_both_locales_and_mobile(tmp_path: Path) -> None:
    """Independent headless browser QA of single-bundle index.html in VI and EN across desktop & phone."""
    node_bin, chrome_bin = require_browser_prereqs()

    recorded_requests: list[tuple[str, str]] = []

    def _mock_status(locale: str) -> dict[str, Any]:
        return {
            "max_upload_mb": 100,
            "readiness": {
                "all_configured": False,
                "all_verified": False,
                "tts_engine": "vieneu",
                "summary": "Missing local voice model." if locale == "en" else "Thiếu bộ giọng đọc cục bộ.",
                "setup_note": "Open Settings to configure." if locale == "en" else "Mở Cài đặt để thiết lập.",
                "components": [],
            },
            "usage": {"incoming": 0, "outgoing": 0, "total": 0, "missing": 0, "rows": []},
        }

    def _mock_settings(locale: str) -> dict[str, Any]:
        return {
            "migrated_from_legacy": False,
            "scope": "global",
            "project": None,
            "ai": {
                "base_url": "",
                "model": "",
                "mode": "prompt",
                "reasoning_effort": "medium",
                "chapter_concurrency": 3,
                "streaming": False,
                "input_rate": 0,
                "output_rate": 0,
                "has_api_key": False,
            },
            "global_ai": {"base_url": "", "model": "", "has_api_key": False},
            "tts": {
                "engine": "vieneu",
                "profiles": {
                    "vieneu": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                    "omnivoice": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                    "kokoro": {"python": "", "model": "", "device": "cpu", "hf_cache": ""},
                },
                "installed": {},
                "guidance": {"vieneu": "", "kokoro": "", "omnivoice": ""},
                "install": {"engine": "vieneu", "state": "idle", "needed": False, "available": True, "message": ""},
                "installs": {},
            },
            "ffmpeg": {
                "state": "verified",
                "state_label": "Verified" if locale == "en" else "Đã kiểm tra",
                "detail": "FFmpeg ready" if locale == "en" else "FFmpeg sẵn sàng",
                "install_command": "winget install Gyan.FFmpeg",
            },
            "readiness": _mock_status(locale)["readiness"],
            "usage": {"incoming": 0, "outgoing": 0, "total": 0, "missing": 0, "rows": []},
        }

    class _StaticQaHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _send_headers(self, content_type: str, length: int) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Content-Security-Policy", _CSP)
            self.send_header("Cache-Control", "no-cache")

        def _send_json(self, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self._send_headers("application/json; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            recorded_requests.append(("GET", path))
            locale = (self.headers.get("X-Studio-Locale") or "vi").strip().lower()
            if path in {"/", "/index.html"}:
                html = (WEB_ASSETS_DIR / "index.html").read_text(encoding="utf-8")
                body = html.replace("{{CSRF_TOKEN}}", "static-qa-token").encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_headers("text/html; charset=utf-8", len(body))
                self.end_headers()
                self.wfile.write(body)
                return

            if path == "/api/status":
                self._send_json(_mock_status(locale))
                return
            if path == "/api/projects":
                self._send_json({"projects": []})
                return
            if path == "/api/settings":
                self._send_json(_mock_settings(locale))
                return
            if path == "/api/tts/voices":
                self._send_json(
                    {
                        "engine": "vieneu",
                        "tts_ready": True,
                        "catalog_loaded": True,
                        "voices": [],
                        "voice_revision": "qa-v1",
                    }
                )
                return
            if path == "/api/tts/install":
                self._send_json(
                    {
                        "engine": "vieneu",
                        "state": "idle",
                        "needed": False,
                        "available": True,
                        "message": "",
                    }
                )
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/") :]
                ctype = _STATIC_ASSETS.get(rel)
                if ctype is None:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.end_headers()
                    return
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
    await session.waitFor(
      `document.readyState === "complete" && Boolean(window.StudioI18n) && Boolean(customElements.get("sakuga-tabs")) && Boolean(document.getElementById("phase-strip")?.shadowRoot?.querySelector("button[role=tab]"))`,
      {{ timeoutMs: 12000 }},
    );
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

    // 2) Open dedicated Settings page via real UI click, install listener, switch native #ui-language-select to EN
    await session.evalJs(`(() => {{
      window.__qaLocaleEvents = [];
      window.addEventListener("studio:localechange", (e) => window.__qaLocaleEvents.push(e.detail));
      document.getElementById("open-setup-btn").click();
      return true;
    }})()`);
    await session.waitFor(`document.getElementById("settings-page")?.hidden === false`, {{ timeoutMs: 8000 }});

    const switchedEn = await session.evalJs(`(async () => {{
      const studio = document.getElementById("studio");
      const page = document.getElementById("settings-page");
      const pageRect = page.getBoundingClientRect();
      const closeBtn = document.getElementById("setup-close-btn");
      const closeRect = closeBtn ? closeBtn.getBoundingClientRect() : null;
      const sel = document.getElementById("ui-language-select");
      const rectBefore = sel.getBoundingClientRect();
      sel.value = "en";
      sel.dispatchEvent(new Event("change", {{ bubbles: true }}));
      await new Promise((r) => setTimeout(r, 80));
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
        events: window.__qaLocaleEvents,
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
    assert.equal(switchedEn.title, "Settings — StoryAudiobook");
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

    // 4) Dynamic overwrite protection: app-mutated [data-i18n] text / [data-i18n-attrs] attr must NOT be clobbered on locale switch
    const dynamicGuard = await session.evalJs(`(async () => {{
      const heading = document.getElementById("create-dialog-title");
      const dropzone = document.getElementById("create-dropzone");
      heading.textContent = "Custom Dialog · Vol 1";
      dropzone.setAttribute("aria-label", "Custom Dropzone Label");
      window.StudioI18n.setLocale("vi");
      await new Promise((r) => setTimeout(r, 80));
      return {{
        headingAfterVi: heading.textContent,
        dropzoneAriaAfterVi: dropzone.getAttribute("aria-label"),
        setupTitleAfterVi: document.getElementById("setup-title")?.textContent,
      }};
    }})()`);
    assert.equal(dynamicGuard.headingAfterVi, "Custom Dialog · Vol 1");
    assert.equal(dynamicGuard.dropzoneAriaAfterVi, "Custom Dropzone Label");
    assert.equal(dynamicGuard.setupTitleAfterVi, "Cài đặt & Thống kê token");

    // 5) Reload with saved EN renders EN cleanly from first upgrade & clears i18n-pending
    await session.evalJs(`window.StudioI18n.setLocale("en")`);
    await session.setViewport({{ width: 1280, height: 800, deviceScaleFactor: 1, mobile: false }});
    await session.navigate(cfg.baseUrl + "/");
    await session.waitFor(
      `document.readyState === "complete" && Boolean(window.StudioI18n) && Boolean(document.getElementById("phase-strip")?.shadowRoot?.querySelector("button[role=tab]"))`,
      {{ timeoutMs: 12000 }},
    );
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
    await session.waitFor(`document.readyState === "complete" && Boolean(window.StudioI18n)`, {{ timeoutMs: 12000 }});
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
        # Ensure only the single local React bundle JS was fetched (zero legacy controller HTTP requests)
        js_gets = sorted({path for method, path in recorded_requests if method == "GET" and path.endswith(".js")})
        assert js_gets == ["/assets/studio-react.js"], (
            f"Expected only /assets/studio-react.js to be fetched, got: {js_gets}"
        )
    finally:
        server.shutdown()
        server.server_close()
