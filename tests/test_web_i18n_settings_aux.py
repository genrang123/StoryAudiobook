"""Focused Node/VM tests for i18n-settings.js and app.js settings/install/aux i18n & live locale refresh."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

_ASSETS_DIR = Path(__file__).resolve().parents[1] / "src" / "story_audiobook" / "web" / "assets"


def _require_node() -> str:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")
    return node_bin


def _run_node(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    node_bin = _require_node()
    proc = subprocess.run(
        [node_bin, "-", *args],
        input=script,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, (
        f"Node check failed (exit {proc.returncode}):\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return proc


def test_i18n_settings_catalog_integrity_and_coverage() -> None:
    node_bin = _require_node()
    for name in ("i18n-settings.js", "app.js"):
        chk = subprocess.run(
            [node_bin, "--check", str(_ASSETS_DIR / name)],
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert chk.returncode == 0, f"node --check failed for {name}: {chk.stderr}"

    script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const dir = process.argv[2];
const ctx = {
  window: {},
  console: { warn: () => {}, log: console.log, error: console.error },
};
ctx.window = ctx;
ctx.globalThis = ctx;

for (const file of ["i18n.js", "i18n-shell.js", "i18n-workspace.js", "i18n-reader.js"]) {
  vm.runInNewContext(fs.readFileSync(path.join(dir, file), "utf8"), ctx, { filename: file });
}
const beforeConflicts = ctx.StudioI18n.getConflicts ? ctx.StudioI18n.getConflicts().length : 0;
vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-settings.js"), "utf8"), ctx, {
  filename: "i18n-settings.js",
});
const afterConflicts = ctx.StudioI18n.getConflicts ? ctx.StudioI18n.getConflicts() : [];
assert.equal(
  afterConflicts.length,
  beforeConflicts,
  `i18n-settings.js introduced conflicting duplicate keys: ${JSON.stringify(afterConflicts.slice(beforeConflicts))}`,
);

// Inspect entries registered by i18n-settings.js and i18n-shell.js
const settingsEntries = {};
vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-settings.js"), "utf8"), {
  window: { StudioI18n: { register(obj) { Object.assign(settingsEntries, obj); } } },
});
const shellEntries = {};
vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-shell.js"), "utf8"), {
  window: { StudioI18n: { register(obj) { Object.assign(shellEntries, obj); } } },
});

// Verify placeholder parity for all string and plural entries
const phRe = /\{([a-zA-Z0-9_]+)\}/g;
const phOf = (s) => [...new Set([...String(s).matchAll(phRe)].map((m) => m[1]))].sort().join(",");
for (const [key, val] of Object.entries(settingsEntries)) {
  const expected = phOf(key);
  if (typeof val === "string") {
    assert.equal(phOf(val), expected, `Placeholder mismatch for "${key}" -> "${val}"`);
  } else {
    assert.equal(typeof val.one, "string", `Plural entry missing .one for "${key}"`);
    assert.equal(typeof val.other, "string", `Plural entry missing .other for "${key}"`);
    assert.equal(phOf(val.one), expected, `Placeholder mismatch in .one for "${key}"`);
    assert.equal(phOf(val.other), expected, `Placeholder mismatch in .other for "${key}"`);
  }
}

// Verify 100% coverage of keys used in app.js from async function refreshStatus() onward
const appText = fs.readFileSync(path.join(dir, "app.js"), "utf8");
const startIdx = appText.indexOf("  async function refreshStatus()");
assert.ok(startIdx > 0, "Could not locate async function refreshStatus() in app.js");
const slice = appText.slice(startIdx);

const usedKeys = new Set();
for (const m of slice.matchAll(/\bt\(\s*(["'])((?:\\.|(?!\1).)*)\1/g)) {
  usedKeys.add(m[2].replace(/\\"/g, '"').replace(/\\'/g, "'"));
}
for (const m of slice.matchAll(/i18nKey:\s*(["'])((?:\\.|(?!\1).)*)\1/g)) {
  usedKeys.add(m[2].replace(/\\"/g, '"').replace(/\\'/g, "'"));
}
for (const m of slice.matchAll(/savedKey\s*=[\s\S]*?;/g)) {
  for (const sm of m[0].matchAll(/"([^"]+)"/g)) usedKeys.add(sm[1]);
}
for (const m of slice.matchAll(/TTS_INSTALL_PHASE_LABELS\s*=\s*\{([\s\S]*?)\};/g)) {
  for (const sm of m[1].matchAll(/:\s*"([^"]+)"/g)) usedKeys.add(sm[1]);
}
const missing = [...usedKeys].filter((k) => !(k in settingsEntries) && !(k in shellEntries));
assert.deepEqual(missing, [], `Missing keys in i18n-settings.js / i18n-shell.js: ${JSON.stringify(missing)}`);

// Verify pluralization in EN vs VI
const i18n = ctx.StudioI18n;
i18n.setLocale("en");
assert.equal(
  i18n.t("Đã nạp {count} giọng đọc cục bộ.", { count: 1 }),
  "Loaded 1 local voice.",
);
assert.equal(
  i18n.t("Đã nạp {count} giọng đọc cục bộ.", { count: 4 }),
  "Loaded 4 local voices.",
);
assert.equal(
  i18n.t(" · {count} yêu cầu thiếu số liệu", { count: 1 }),
  " · 1 request missing usage data",
);
assert.equal(
  i18n.t(" · {count} yêu cầu thiếu số liệu", { count: 3 }),
  " · 3 requests missing usage data",
);
assert.equal(
  i18n.t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {count} chương có vai này.", { count: 1 }),
  "Switching to a new voice will mark 1 chapter using this role to regenerate its MP3.",
);
assert.equal(
  i18n.t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {count} chương có vai này.", { count: 2 }),
  "Switching to a new voice will mark 2 chapters using this role to regenerate their MP3s.",
);

i18n.setLocale("vi");
assert.equal(
  i18n.t("Đã nạp {count} giọng đọc cục bộ.", { count: 1 }),
  "Đã nạp 1 giọng đọc cục bộ.",
);

console.log("CATALOG_INTEGRITY_OK");
"""
    res = _run_node(script, str(_ASSETS_DIR))
    assert "CATALOG_INTEGRITY_OK" in res.stdout


def test_aux_dialogs_settings_live_locale_refresh_and_async_races() -> None:
    script = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const dir = process.argv[2];

function makeDomEnv({ withI18n = true, fetchImpl }) {
  const byId = new Map();
  let activeElement = null;
  const windowListeners = new Map();
  const docListeners = new Map();
  const storageMap = new Map();
  const sessionMap = new Map();
  const timers = new Map();
  let nextTimerId = 1;

  class ClassList {
    constructor(el) { this.el = el; this.set = new Set(); }
    add(...cls) { for (const c of cls) if (c) this.set.add(c); this.el._className = [...this.set].join(" "); }
    remove(...cls) { for (const c of cls) this.set.delete(c); this.el._className = [...this.set].join(" "); }
    contains(c) { return this.set.has(c); }
    toggle(c, force) {
      if (force === undefined) {
        if (this.set.has(c)) { this.set.delete(c); return false; }
        this.set.add(c); return true;
      }
      if (force) this.set.add(c); else this.set.delete(c);
      this.el._className = [...this.set].join(" ");
      return Boolean(force);
    }
  }

  class FakeEl {
    constructor(tagName = "DIV", id = "") {
      this.tagName = String(tagName).toUpperCase();
      this.id = id;
      this.parentNode = null;
      this.children = [];
      this.attrs = new Map();
      this.dataset = {};
      this.listeners = new Map();
      this.classList = new ClassList(this);
      this._className = "";
      this._textContent = "";
      this.hidden = false;
      this.disabled = false;
      this.checked = false;
      this.value = "";
      this.open = false;
      this.title = "";
      this.tabIndex = 0;
      this.isConnected = true;
      this.selected = 0;
      if (id) byId.set(id, this);
    }
    get className() { return this._className; }
    set className(v) {
      this._className = String(v || "");
      this.classList.set = new Set(this._className.split(/\s+/).filter(Boolean));
    }
    get textContent() {
      if (this.children.length > 0) {
        return this._textContent + this.children.map((c) => c.textContent).join("");
      }
      return this._textContent;
    }
    set textContent(v) {
      this._textContent = v === null || v === undefined ? "" : String(v);
      this.children = [];
    }
    appendChild(child) {
      if (!child) return child;
      if (child.parentNode && child.parentNode !== this) {
        const idx = child.parentNode.children.indexOf(child);
        if (idx >= 0) child.parentNode.children.splice(idx, 1);
      }
      child.parentNode = this;
      this.children.push(child);
      return child;
    }
    removeChild(child) {
      const idx = this.children.indexOf(child);
      if (idx >= 0) {
        this.children.splice(idx, 1);
        child.parentNode = null;
      }
      return child;
    }
    insertBefore(child, ref) {
      if (child.parentNode) child.parentNode.removeChild(child);
      child.parentNode = this;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, child);
      else this.children.push(child);
      return child;
    }
    setAttribute(k, v) { this.attrs.set(k, String(v)); if (k === "id") { this.id = String(v); byId.set(this.id, this); } }
    getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
    hasAttribute(k) { return this.attrs.has(k); }
    removeAttribute(k) { this.attrs.delete(k); }
    toggleAttribute(k, force) {
      const on = force === undefined ? !this.attrs.has(k) : Boolean(force);
      if (on) this.attrs.set(k, ""); else this.attrs.delete(k);
      return on;
    }
    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }
    dispatchEvent(evt) {
      const e = evt || { type: "" };
      e.target = e.target || this;
      e.preventDefault = e.preventDefault || (() => { e.defaultPrevented = true; });
      e.stopPropagation = e.stopPropagation || (() => {});
      for (const fn of (this.listeners.get(e.type) || []).slice()) fn(e);
      return !e.defaultPrevented;
    }
    click() { this.dispatchEvent({ type: "click" }); }
    focus() { activeElement = this; }
    showModal() { this.open = true; }
    close() { this.open = false; this.dispatchEvent({ type: "close" }); }
    contains(node) {
      let cur = node;
      while (cur) { if (cur === this) return true; cur = cur.parentNode; }
      return false;
    }
    closest() { return null; }
    querySelector(sel) {
      const walk = (node) => {
        for (const c of node.children) {
          if (sel === "button" && c.tagName === "BUTTON") return c;
          if (sel.startsWith("#") && c.id === sel.slice(1)) return c;
          if (sel.includes('data-tts-install-action="install"') && c.dataset.ttsInstallAction === "install" && (!sel.includes(":not(:disabled)") || !c.disabled)) return c;
          const found = walk(c);
          if (found) return found;
        }
        return null;
      };
      return walk(this);
    }
    querySelectorAll() { return []; }
  }

  const body = new FakeEl("BODY");
  const allIds = [
    ["import-file-input", "INPUT"], ["append-file-input", "INPUT"], ["toast-banner", "DIV"],
    ["mobile-topbar", "DIV"], ["studio", "DIV"], ["rail-toggle-btn", "BUTTON"], ["mobile-output-btn", "BUTTON"],
    ["mobile-setup-btn", "BUTTON"], ["mobile-readiness-dot", "SPAN"], ["drawer-backdrop", "DIV"],
    ["library-drawer", "ASIDE"], ["project-rail", "ASIDE"], ["create-project-btn", "BUTTON"],
    ["project-list", "UL"], ["open-setup-btn", "BUTTON"], ["readiness-dot", "SPAN"],
    ["chapter-pane", "SECTION"], ["volume-select", "SELECT"], ["append-volume-btn", "BUTTON"],
    ["chapter-list-empty", "DIV"], ["chapter-list", "UL"], ["reader-pane", "SECTION"],
    ["reader-scroll", "DIV"], ["phase-progress-wrap", "DIV"], ["phase-progress", "DIV"],
    ["phase-assign-voices-tts-install", "DIV"], ["phase-translation-view", "DIV"],
    ["phase-voices-view", "DIV"], ["project-title", "H1"], ["reader-subtitle", "P"],
    ["reader-chapter-inclusion", "DIV"], ["reader-chapter-excluded-pill", "SPAN"],
    ["reader-chapter-inclusion-btn", "BUTTON"], ["output-toggle-btn", "BUTTON"],
    ["run-picker-wrap", "DIV"], ["run-select", "SELECT"], ["phase-strip-row", "DIV"],
    ["phase-strip", "DIV"], ["phase-panels", "DIV"],
    ["phase-panel-analyze", "DIV"], ["phase-panel-translate", "DIV"],
    ["phase-panel-assign_voices", "DIV"], ["phase-panel-synthesize_audio", "DIV"],
    ["phase-panel-merge_export", "DIV"],
    ["output-pane", "ASIDE"], ["primary-action-sk", "DIV"], ["primary-action-btn", "BUTTON"],
    ["primary-action-label", "SPAN"], ["phase-auto-toggle", "INPUT"],
    ["open-audio-folder-btn", "BUTTON"], ["play-merged-btn", "BUTTON"],
    ["job-status-box", "DIV"], ["job-status-text", "SPAN"], ["job-status-actions", "DIV"],
    ["job-logs-details", "DETAILS"], ["job-logs-list", "UL"], ["voices-heading", "H2"],
    ["sidebar-tts-install", "DIV"], ["voices-empty", "DIV"], ["voice-list", "UL"],
    ["project-context-menu", "DIV"], ["project-context-menu-title", "DIV"],
    ["project-context-rename-btn", "BUTTON"], ["project-context-delete-btn", "BUTTON"],
    ["project-context-menu-busy-note", "P"], ["project-rename-dialog", "DIALOG"],
    ["project-rename-form", "FORM"], ["project-rename-input", "INPUT"],
    ["project-rename-error", "DIV"], ["project-rename-cancel-btn", "BUTTON"],
    ["project-rename-save-btn", "BUTTON"], ["project-delete-dialog", "DIALOG"],
    ["project-delete-form", "FORM"], ["project-delete-project-name", "P"],
    ["project-delete-error", "DIV"], ["project-delete-cancel-btn", "BUTTON"],
    ["project-delete-confirm-btn", "BUTTON"], ["create-dialog", "DIALOG"],
    ["create-dropzone", "DIV"], ["create-upload-hint", "SPAN"],
    ["create-dialog-cancel-btn", "BUTTON"], ["create-choose-file-btn", "BUTTON"],
    ["voice-dialog", "DIALOG"], ["voice-dialog-form", "FORM"], ["voice-dialog-title", "H2"],
    ["voice-dialog-desc", "P"], ["voice-dialog-role-info", "DIV"],
    ["voice-dialog-tts-install", "DIV"], ["voice-dialog-choice-field", "DIV"],
    ["voice-refresh-catalog-btn", "BUTTON"], ["voice-dialog-select", "SELECT"],
    ["voice-dialog-impact", "SPAN"], ["voice-dialog-lock-field", "DIV"],
    ["voice-dialog-lock", "INPUT"], ["voice-dialog-error", "DIV"],
    ["voice-dialog-cancel-btn", "BUTTON"], ["voice-dialog-save-btn", "BUTTON"],
    ["consent-dialog", "DIALOG"], ["consent-data-notice", "P"], ["consent-project-name", "DD"],
    ["consent-run-label", "DT"], ["consent-run", "DD"], ["consent-scope-label", "DT"],
    ["consent-scope", "DD"], ["consent-phase-label", "DT"], ["consent-phase", "DD"],
    ["consent-endpoint", "DD"], ["consent-model", "DD"], ["consent-cost-notice", "DD"],
    ["consent-cancel-btn", "BUTTON"], ["consent-confirm-btn", "BUTTON"],
    ["uncertain-dialog", "DIALOG"], ["uncertain-target", "P"], ["uncertain-items-list", "UL"],
    ["uncertain-reason", "P"], ["uncertain-cancel-btn", "BUTTON"], ["uncertain-confirm-btn", "BUTTON"],
    ["settings-page", "MAIN"], ["setup-title", "H1"], ["settings-content", "DIV"],
    ["settings-form", "FORM"], ["settings-tabs", "DIV"],
    ["settings-legacy-badge", "SPAN"], ["settings-tab-ai", "BUTTON"],
    ["settings-tab-tts", "BUTTON"], ["settings-tab-overview", "BUTTON"],
    ["settings-panel-ai", "SECTION"], ["settings-panel-tts", "SECTION"],
    ["settings-panel-overview", "SECTION"], ["settings-ai-pill", "SPAN"],
    ["settings-ai-detail", "SPAN"], ["settings-scope-box", "DIV"],
    ["settings-scope-hint", "SPAN"], ["settings-scope-project", "INPUT"],
    ["settings-scope-project-label", "SPAN"], ["settings-scope-global", "INPUT"],
    ["settings-project-busy-note", "P"], ["settings-also-global-wrap", "DIV"],
    ["settings-also-global", "INPUT"], ["settings-base-url", "INPUT"],
    ["settings-model", "INPUT"], ["settings-api-key", "INPUT"],
    ["settings-api-key-state", "SPAN"], ["settings-clear-api-key", "INPUT"],
    ["settings-probe-ai-btn", "BUTTON"], ["settings-probe-ai-result", "DIV"],
    ["settings-ai-advanced", "DETAILS"], ["settings-mode", "SELECT"],
    ["settings-reasoning", "SELECT"], ["settings-concurrency", "INPUT"],
    ["settings-streaming", "INPUT"], ["settings-input-rate", "INPUT"],
    ["settings-output-rate", "INPUT"], ["settings-tts-pill", "SPAN"],
    ["settings-tts-detail", "SPAN"], ["settings-bundle-folder", "INPUT"],
    ["settings-detect-bundle-btn", "BUTTON"], ["settings-detect-bundle-result", "DIV"],
    ["settings-tts-engine", "SELECT"], ["settings-probe-tts-btn", "BUTTON"],
    ["settings-tts-guidance", "SPAN"], ["settings-probe-tts-result", "DIV"],
    ["settings-tts-install", "DIV"], ["settings-tts-advanced", "DETAILS"],
    ["settings-tts-python", "INPUT"], ["settings-tts-model", "INPUT"],
    ["settings-tts-hf-cache-row", "DIV"], ["settings-tts-hf-cache", "INPUT"],
    ["settings-tts-device", "SELECT"], ["settings-tts-autodetect-btn", "BUTTON"],
    ["settings-ffmpeg-detail", "P"], ["settings-ffmpeg-pill", "SPAN"],
    ["settings-probe-ffmpeg-btn", "BUTTON"], ["settings-probe-ffmpeg-result", "DIV"],
    ["settings-ffmpeg-install", "DIV"], ["settings-ffmpeg-cmd", "CODE"],
    ["setup-summary", "P"], ["setup-components", "UL"], ["setup-note", "P"],
    ["usage-totals", "DIV"], ["usage-rows-wrap", "DIV"], ["usage-rows-tbody", "TBODY"],
    ["settings-save-status", "DIV"], ["setup-refresh-btn", "BUTTON"],
    ["setup-close-btn", "BUTTON"], ["settings-save-btn", "BUTTON"],
  ];
  for (const [id, tag] of allIds) {
    const el = new FakeEl(tag, id);
    body.appendChild(el);
  }
  byId.get("settings-page").hidden = true;
  byId.get("phase-voices-view").hidden = true;
  byId.get("project-context-menu").hidden = true;

  const readerCalls = [];
  const playerCalls = [];
  const doc = {
    body,
    documentElement: new FakeEl("HTML"),
    title: "StoryAudiobook — Studio cục bộ",
    get activeElement() { return activeElement; },
    getElementById: (id) => byId.get(id) || null,
    createElement: (tag) => new FakeEl(tag),
    createElementNS: (_ns, tag) => new FakeEl(tag),
    querySelector: (sel) => {
      if (sel === 'meta[name="csrf-token"]') return { getAttribute: () => "test-csrf" };
      if (sel === "dialog[open]") {
        for (const el of byId.values()) if (el.tagName === "DIALOG" && el.open) return el;
      }
      return null;
    },
    querySelectorAll: (sel) => {
      if (sel === "dialog[open]") {
        return [...byId.values()].filter((el) => el.tagName === "DIALOG" && el.open);
      }
      return [];
    },
    addEventListener: (type, fn) => {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
  };

  let _hash = "";
  const _historyStack = [{ hash: "", state: null }];
  let _historyIdx = 0;
  const dispatchWinEvent = (type, extra = {}) => {
    const evt = Object.assign({ type }, extra);
    const list = (windowListeners.get(type) || []).slice();
    for (const fn of list) fn(evt);
  };
  const locationObj = {
    origin: "http://127.0.0.1:8765",
    pathname: "/",
    search: "",
    get hash() { return _hash; },
    set hash(v) {
      const next = !v ? "" : (String(v).startsWith("#") ? String(v) : "#" + String(v));
      if (next === _hash) return;
      _hash = next;
      _historyStack.splice(_historyIdx + 1);
      _historyStack.push({ hash: _hash, state: null });
      _historyIdx = _historyStack.length - 1;
      queueMicrotask(() => dispatchWinEvent("hashchange"));
    },
    get href() { return this.origin + this.pathname + this.search + _hash; },
    set href(v) {
      const s = String(v || "");
      const idx = s.indexOf("#");
      this.hash = idx >= 0 ? s.slice(idx) : "";
    },
  };
  const historyObj = {
    get length() { return _historyStack.length; },
    get state() { return _historyStack[_historyIdx]?.state ?? null; },
    pushState(state, _t, u) {
      if (typeof u === "string") {
        const idx = u.indexOf("#");
        _hash = idx >= 0 ? u.slice(idx) : "";
      }
      _historyStack.splice(_historyIdx + 1);
      _historyStack.push({ hash: _hash, state: state ?? null });
      _historyIdx = _historyStack.length - 1;
    },
    replaceState(state, _t, u) {
      if (typeof u === "string") {
        const idx = u.indexOf("#");
        _hash = idx >= 0 ? u.slice(idx) : "";
      }
      _historyStack[_historyIdx] = { hash: _hash, state: state ?? null };
    },
    back() {
      if (_historyIdx > 0) {
        _historyIdx -= 1;
        _hash = _historyStack[_historyIdx].hash;
        queueMicrotask(() => {
          dispatchWinEvent("popstate", { state: _historyStack[_historyIdx].state });
          dispatchWinEvent("hashchange");
        });
      }
    },
    forward() {
      if (_historyIdx < _historyStack.length - 1) {
        _historyIdx += 1;
        _hash = _historyStack[_historyIdx].hash;
        queueMicrotask(() => {
          dispatchWinEvent("popstate", { state: _historyStack[_historyIdx].state });
          dispatchWinEvent("hashchange");
        });
      }
    },
  };

  const win = {
    document: doc,
    location: locationObj,
    history: historyObj,
    scrollTo: () => {},
    console,
    Date,
    Intl,
    Math,
    Number,
    String,
    Array,
    Object,
    Map,
    Set,
    WeakMap,
    WeakSet,
    Promise,
    JSON,
    URLSearchParams,
    encodeURIComponent,
    decodeURIComponent,
    localStorage: {
      getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
      setItem: (k, v) => storageMap.set(k, String(v)),
      removeItem: (k) => storageMap.delete(k),
    },
    sessionStorage: {
      getItem: (k) => (sessionMap.has(k) ? sessionMap.get(k) : null),
      setItem: (k, v) => sessionMap.set(k, String(v)),
      removeItem: (k) => sessionMap.delete(k),
    },
    setTimeout: (fn) => {
      const id = nextTimerId++;
      timers.set(id, fn);
      return id;
    },
    clearTimeout: (id) => { timers.delete(id); },
    addEventListener: (type, fn) => {
      if (!windowListeners.has(type)) windowListeners.set(type, []);
      windowListeners.get(type).push(fn);
    },
    removeEventListener: (type, fn) => {
      const list = windowListeners.get(type) || [];
      const idx = list.indexOf(fn);
      if (idx >= 0) list.splice(idx, 1);
    },
    dispatchEvent: (evt) => {
      const list = (windowListeners.get(evt.type) || []).slice();
      for (const fn of list) fn(evt);
      return true;
    },
    CustomEvent: function CustomEvent(type, init) {
      this.type = type;
      this.detail = init ? init.detail : null;
    },
    matchMedia: () => ({ matches: true, addEventListener: () => {} }),
    fetch: fetchImpl,
    StoryAudiobookReader: {
      init: () => {},
      loadChapter: async (opts) => { readerCalls.push(["loadChapter", opts.chapter && opts.chapter.id]); },
      renderEmptyLibrary: (mb) => { readerCalls.push(["renderEmptyLibrary", mb]); },
      setActiveCue: () => {},
      setTimelineMeta: () => {},
      refreshLocale: () => { readerCalls.push(["refreshLocale"]); },
    },
    StoryAudiobookPlayer: {
      init: () => {},
      getState: () => ({ key: "", playing: false }),
      loadTrack: (opts) => { playerCalls.push(["loadTrack", opts]); },
      clearTrack: () => { playerCalls.push(["clearTrack"]); },
      playSpan: () => {},
      refreshLocale: () => { playerCalls.push(["refreshLocale"]); },
    },
  };
  win.window = win;
  win.globalThis = win;

  const ctx = vm.createContext(win);
  if (withI18n) {
    for (const file of ["i18n.js", "i18n-shell.js", "i18n-workspace.js", "i18n-settings.js"]) {
      vm.runInContext(fs.readFileSync(path.join(dir, file), "utf8"), ctx, { filename: file });
    }
  }
  vm.runInContext(fs.readFileSync(path.join(dir, "app.js"), "utf8"), ctx, { filename: "app.js" });

  return { win, doc, byId, readerCalls, playerCalls, getActiveElement: () => activeElement };
}

function makeFixtureBackend() {
  const calls = [];
  let installState = {
    engine: "vieneu",
    state: "idle",
    needed: true,
    available: true,
    message: "",
    downloaded_bytes: null,
    total_bytes: null,
    estimated_bytes: 1288490188,
    job_id: null,
  };
  let delayGate = null;

  function statusFor(locale) {
    return {
      max_upload_mb: 100,
      readiness: {
        all_configured: false,
        all_verified: false,
        tts_engine: "vieneu",
        summary: locale === "en" ? "Missing local voice model." : "Thiếu bộ giọng đọc cục bộ.",
        setup_note: locale === "en" ? "Open Settings to configure." : "Mở Cài đặt để thiết lập.",
        components: [
          {
            key: "ai",
            name: locale === "en" ? "AI Connection" : "Kết nối AI",
            state: "configured",
            state_label: locale === "en" ? "Configured" : "Đã cấu hình",
            detail: "https://api.example.com/v1",
            action_hint: "",
          },
          {
            key: "tts",
            name: locale === "en" ? "Vietnamese Voices" : "Bộ giọng tiếng Việt",
            state: "missing",
            state_label: locale === "en" ? "Missing" : "Còn thiếu",
            detail: locale === "en" ? "Voice model not installed." : "Chưa cài mô hình giọng đọc.",
            action_hint: "",
          },
        ],
      },
      usage: { incoming: 1200, outgoing: 350, total: 1550, missing: 2, rows: [] },
    };
  }

  function detailFor(locale) {
    return {
      id: "book-1",
      title: "Truyện Kiếm Hiệp",
      active_run_number: 2,
      scope_revision: "rev-2",
      selected_volume_id: 1,
      volumes: [{ id: 1, title: "Tập Một" }, { id: 2, title: "Tập Hai" }],
      chapters: [
        { id: 10, index: 1, volume_id: 1, title: "Khởi Đầu", included: true, translation_state: "done", audio_ready: false },
      ],
      phases: [
        { id: "analyze", label: locale === "en" ? "1. Analyze" : "1. Phân tích", state: "done", done: 1, total: 1, can_run: true, detail: "" },
        { id: "translate", label: locale === "en" ? "2. Translate" : "2. Dịch", state: "pending", done: 0, total: 1, can_run: true, detail: "" },
        { id: "assign_voices", label: locale === "en" ? "3. Assign voices" : "3. Gán giọng", state: "blocked", done: 0, total: 1, can_run: false, detail: "" },
        { id: "synthesize_audio", label: locale === "en" ? "4. Audio" : "4. Tạo audio", state: "pending", done: 0, total: 1, can_run: false, detail: "" },
        { id: "merge_export", label: locale === "en" ? "5. Merge" : "5. Ghép", state: "pending", done: 0, total: 1, can_run: false, detail: "" },
      ],
      next_phase: "translate",
      consent: {
        required: true,
        granted: false,
        endpoint: "https://api.example.com/v1",
        model: "gpt-test",
        data_notice: locale === "en" ? "Server EN data notice." : "Thông báo dữ liệu từ máy chủ VI.",
        cost_notice: locale === "en" ? "Server EN cost notice." : "Thông báo chi phí từ máy chủ VI.",
      },
      readiness: statusFor(locale).readiness,
      job: { active: false, status: "idle" },
    };
  }

  function voicesFor(locale) {
    return {
      engine: "vieneu",
      tts_ready: true,
      can_edit: true,
      catalog_loaded: true,
      voice_revision: "vrev-1",
      catalog_voices: [
        { id: "vn_male_1", label: "Giọng Nam 1" },
        { id: "vn_female_2", label: "Giọng Nữ 2" },
      ],
      roles: [
        {
          role: "narrator",
          label: locale === "en" ? "Narrator" : "Người dẫn chuyện",
          assigned: true,
          model_matches: true,
          valid_in_catalog: true,
          voice_id: "vn_male_1",
          voice_label: "Giọng Nam 1",
          locked: false,
          affected_chapter_count: 1,
        },
        {
          role: "char_1",
          label: "Lâm Phong",
          assigned: false,
          model_matches: true,
          valid_in_catalog: true,
          voice_id: "",
          voice_label: "",
          locked: false,
          affected_chapter_count: 3,
        },
      ],
      tts_install: { ...installState },
    };
  }

  function settingsFor(locale) {
    return {
      migrated_from_legacy: false,
      scope: "project",
      project: {
        id: "book-1",
        title: "Truyện Kiếm Hiệp",
        ai_source: "project",
        job_active: false,
      },
      ai: {
        base_url: "https://api.example.com/v1",
        model: "gpt-test",
        mode: "prompt",
        reasoning_effort: "medium",
        chapter_concurrency: 3,
        streaming: false,
        input_rate: 0,
        output_rate: 0,
        has_api_key: true,
      },
      global_ai: { base_url: "", model: "", has_api_key: false },
      tts: {
        engine: "vieneu",
        profiles: {
          vieneu: { python: "C:\\py.exe", model: "C:\\models\\vieneu", device: "cpu", hf_cache: "C:\\cache" },
          omnivoice: { python: "", model: "", device: "cpu", hf_cache: "" },
          kokoro: { python: "", model: "", device: "cpu", hf_cache: "" },
        },
        installed: {},
        guidance: {
          vieneu: locale === "en" ? "Prepare VieNeu Python env." : "Chuẩn bị môi trường Python VieNeu.",
          kokoro: locale === "en" ? "Prepare Kokoro ONNX env." : "Chuẩn bị môi trường Kokoro ONNX.",
          omnivoice: locale === "en" ? "Prepare OmniVoice env." : "Chuẩn bị môi trường OmniVoice.",
        },
        install: { ...installState },
        installs: {
          vieneu: { ...installState },
          kokoro: { engine: "kokoro", state: "idle", needed: true, available: true, message: "", estimated_bytes: 335544320 },
          omnivoice: { engine: "omnivoice", state: "idle", needed: false, available: true, message: "" },
        },
      },
      ffmpeg: {
        state: "verified",
        state_label: locale === "en" ? "Verified" : "Đã kiểm tra",
        detail: locale === "en" ? "FFmpeg ready" : "FFmpeg sẵn sàng",
        install_command: "winget install Gyan.FFmpeg",
      },
      readiness: statusFor(locale).readiness,
      usage: {
        incoming: 1200,
        outgoing: 350,
        total: 1550,
        missing: 2,
        rows: [{ kind: "translate", requests: 12, incoming: 1000, outgoing: 250, total: 1250 }],
      },
    };
  }

  async function fetchImpl(url, opts = {}) {
    const method = (opts.method || "GET").toUpperCase();
    const headers = opts.headers || {};
    const locale = headers["X-Studio-Locale"] || "vi";
    calls.push({ method, url, locale });

    if (delayGate && delayGate.predicate(url, locale, method)) {
      await delayGate.promise;
    }

    let payload = {};
    if (url === "/api/projects/book-1/run" && method === "POST") {
      return {
        ok: false,
        status: 409,
        json: async () => ({
          code: "uncertain_confirmation_required",
          error: "Server uncertain error text.",
          details: {
            phase: "analyze",
            active_run_number: 2,
            endpoint: "https://api.example.com/v1",
            model: "gpt-test",
            retry_token: "tok-one-use-99",
            items: [{ phase: "analyze", kind: "chapter", chapter_id: 4 }],
          },
        }),
      };
    }
    if (url === "/api/status") payload = statusFor(locale);
    else if (url === "/api/projects") payload = { projects: [{ id: "book-1", title: "Truyện Kiếm Hiệp", chapters: 1 }] };
    else if (url.startsWith("/api/projects/book-1/voices")) payload = voicesFor(locale);
    else if (url.startsWith("/api/projects/book-1/runs")) payload = { active_run_number: 2, runs: [{ number: 1, main: true, active: false }, { number: 2, main: false, active: true }] };
    else if (url.startsWith("/api/projects/book-1")) payload = detailFor(locale);
    else if (url.startsWith("/api/settings")) payload = settingsFor(locale);
    else if (url.startsWith("/api/tts/install")) payload = { ...installState };

    return { ok: true, status: 200, json: async () => payload };
  }

  return {
    calls,
    fetchImpl,
    setInstallState(next) { installState = { ...next }; },
    setDelayGate(gate) { delayGate = gate; },
  };
}

async function flush() {
  for (let i = 0; i < 10; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

(async () => {
  // 1. Standalone VI fallback without window.StudioI18n
  const fbBackend = makeFixtureBackend();
  const fb = makeDomEnv({ withI18n: false, fetchImpl: fbBackend.fetchImpl });
  await flush();
  const fbSidebarText = fb.byId.get("sidebar-tts-install").textContent;
  assert.ok(
    fbSidebarText.includes("1,20 GB"),
    `Expected 1,20 GB in sidebar fallback, got: "${fbSidebarText}", toast: "${fb.byId.get("toast-banner").textContent}", calls: ${JSON.stringify(fbBackend.calls)}`,
  );
  assert.ok(fb.byId.get("sidebar-tts-install").textContent.includes("Cài VieNeu"));

  // 2. Full i18n live locale switching with open Settings, Voice, Consent, Uncertain dialogs
  const backend = makeFixtureBackend();
  const env = makeDomEnv({ withI18n: true, fetchImpl: backend.fetchImpl });
  await flush();

  assert.equal(env.win.StudioI18n.locale, "vi");
  assert.ok(env.byId.get("sidebar-tts-install").textContent.includes("1,20 GB"));

  // Open dedicated Settings page and enter unsaved inputs + password + focus
  env.byId.get("open-setup-btn").click();
  await flush();
  assert.equal(env.byId.get("settings-page").hidden, false);
  assert.equal(env.byId.get("studio").hidden, true);
  assert.match(env.win.location.hash, /^#settings(?:\/(ai|tts|overview))?$/);
  assert.equal(env.byId.get("settings-scope-project-label").textContent, "Dự án: Truyện Kiếm Hiệp");
  assert.equal(env.byId.get("settings-api-key-state").textContent, "Đã lưu trong Credential Manager");
  assert.equal(env.byId.get("usage-totals").textContent, "Vào: 1.200 · Ra: 350 · Tổng: 1.550 · 2 yêu cầu thiếu số liệu");

  // Mutate unsaved form fields, password, engine, details & focus
  env.byId.get("settings-base-url").value = "https://unsaved.local/v1";
  env.byId.get("settings-base-url").dispatchEvent({ type: "input" });
  env.byId.get("settings-api-key").value = "sk-unsaved-secret-123";
  env.byId.get("settings-api-key").dispatchEvent({ type: "input" });
  env.byId.get("settings-bundle-folder").value = "D:\\CustomRuntime";
  env.byId.get("settings-tts-engine").value = "kokoro";
  env.byId.get("settings-tts-engine").dispatchEvent({ type: "change" });
  env.byId.get("settings-tts-advanced").open = true;
  env.byId.get("settings-api-key").focus();

  const callsBeforeSwitch = backend.calls.length;
  env.readerCalls.length = 0;
  env.playerCalls.length = 0;

  // Switch vi -> en while Settings dialog is open
  env.win.StudioI18n.setLocale("en");
  await flush();

  const switchCalls = backend.calls.slice(callsBeforeSwitch);
  assert.ok(switchCalls.length > 0, "Expected safe read-only GETs on locale switch");
  for (const c of switchCalls) {
    assert.equal(c.method, "GET", `Forbidden non-GET call during locale switch: ${JSON.stringify(c)}`);
    assert.equal(c.locale, "en", `Expected X-Studio-Locale: en header on ${c.url}`);
    assert.ok(!c.url.includes("/probe/"), `Must never auto-probe on locale switch: ${c.url}`);
    assert.ok(!c.url.includes("/catalog/refresh"), `Must never refresh catalog on locale switch: ${c.url}`);
  }

  // Preserved unsaved inputs, password, engine, details, settings page route, focus, playback, reader page
  assert.equal(env.byId.get("settings-page").hidden, false);
  assert.equal(env.byId.get("studio").hidden, true);
  assert.match(env.win.location.hash, /^#settings(?:\/(ai|tts|overview))?$/);
  assert.equal(env.byId.get("settings-base-url").value, "https://unsaved.local/v1");
  assert.equal(env.byId.get("settings-api-key").value, "sk-unsaved-secret-123");
  assert.equal(env.byId.get("settings-bundle-folder").value, "D:\\CustomRuntime");
  assert.equal(env.byId.get("settings-tts-engine").value, "kokoro");
  assert.equal(env.byId.get("settings-tts-advanced").open, true);
  assert.equal(env.getActiveElement(), env.byId.get("settings-api-key"));
  assert.equal(env.readerCalls.filter((c) => c[0] === "loadChapter").length, 0);
  assert.equal(env.playerCalls.filter((c) => c[0] === "loadTrack" || c[0] === "clearTrack").length, 0);

  // Localized Settings hints, badges, placeholder, guidance, usage totals, TTS install card
  assert.equal(env.byId.get("settings-scope-project-label").textContent, "Project: Truyện Kiếm Hiệp");
  assert.equal(env.byId.get("settings-api-key-state").textContent, "Saved in Credential Manager");
  assert.equal(env.byId.get("settings-api-key").getAttribute("placeholder"), "Key saved — leave blank to keep current");
  assert.equal(env.byId.get("settings-scope-hint").textContent, "This project uses its own AI configuration.");
  assert.equal(env.byId.get("settings-tts-guidance").textContent, "Prepare Kokoro ONNX env.");
  assert.equal(env.byId.get("usage-totals").textContent, "In: 1,200 · Out: 350 · Total: 1,550 · 2 requests missing usage data");
  assert.ok(env.byId.get("sidebar-tts-install").textContent.includes("1.20 GB"));
  assert.ok(env.byId.get("sidebar-tts-install").textContent.includes("Install VieNeu"));
  assert.ok(env.byId.get("settings-tts-install").textContent.includes("Install Kokoro ONNX"));

  // Close settings page, open Voice Assignment Dialog for Narrator (affected_chapter_count = 1)
  env.byId.get("setup-close-btn").click();
  await flush();
  assert.equal(env.byId.get("settings-page").hidden, true);
  assert.equal(env.byId.get("studio").hidden, false);
  assert.equal(env.win.location.hash.startsWith("#settings"), false);
  const narratorRowBtn = env.byId.get("voice-list").querySelector("button");
  assert.ok(narratorRowBtn, "Expected sidebar voice action button");
  narratorRowBtn.click();
  await flush();
  assert.equal(env.byId.get("voice-dialog").open, true);
  assert.equal(env.byId.get("voice-dialog-title").textContent, "Change voice · Narrator");
  assert.ok(env.byId.get("voice-dialog-impact").textContent.includes("1 chapter using this role"));

  // Unsaved voice selection + lock toggle + focus preserved across en -> vi -> en
  env.byId.get("voice-dialog-select").value = "vn_female_2";
  env.byId.get("voice-dialog-lock").checked = true;
  env.byId.get("voice-dialog-select").focus();
  const beforeVoiceSwitch = backend.calls.length;
  env.win.StudioI18n.setLocale("vi");
  await flush();
  for (const c of backend.calls.slice(beforeVoiceSwitch)) {
    assert.equal(c.method, "GET", `Forbidden non-GET on voice dialog locale switch: ${JSON.stringify(c)}`);
  }
  assert.equal(env.byId.get("voice-dialog").open, true);
  assert.equal(env.byId.get("voice-dialog-select").value, "vn_female_2");
  assert.equal(env.byId.get("voice-dialog-lock").checked, true);
  assert.equal(env.getActiveElement(), env.byId.get("voice-dialog-select"));
  assert.equal(env.byId.get("voice-dialog-title").textContent, "Đổi giọng · Người dẫn chuyện");
  assert.ok(env.byId.get("voice-dialog-impact").textContent.includes("1 chương có vai này"));
  env.byId.get("voice-dialog-cancel-btn").click();

  // Open Consent dialog via startStudioRun (pre-consent, no POST) and switch vi -> en
  env.win.StoryAudiobookStudio.startStudioRun({ mode: "single", phase: "translate", rerun: true });
  await flush();
  assert.equal(env.byId.get("consent-dialog").open, true);
  assert.equal(env.byId.get("consent-run").textContent, "Phiên bản #2");
  assert.equal(env.byId.get("consent-phase").textContent, "Chạy riêng bước: Dịch (chạy lại)");
  assert.equal(env.byId.get("consent-data-notice").textContent, "Thông báo dữ liệu từ máy chủ VI.");

  env.byId.get("consent-confirm-btn").focus();
  const beforeConsentSwitch = backend.calls.length;
  env.win.StudioI18n.setLocale("en");
  await flush();
  for (const c of backend.calls.slice(beforeConsentSwitch)) {
    assert.equal(c.method, "GET", `Forbidden non-GET on consent locale switch: ${JSON.stringify(c)}`);
  }
  assert.equal(env.byId.get("consent-dialog").open, true);
  assert.equal(env.getActiveElement(), env.byId.get("consent-confirm-btn"));
  assert.equal(env.byId.get("consent-run").textContent, "Version #2");
  assert.equal(env.byId.get("consent-phase").textContent, "Run single step: Translate (re-run)");
  assert.equal(env.byId.get("consent-data-notice").textContent, "Server EN data notice.");
  env.byId.get("consent-cancel-btn").click();

  // Open Uncertain Retry dialog via skipPreConsent POST returning 409 uncertain_confirmation_required
  await env.win.StoryAudiobookStudio.startStudioRun({ mode: "single", phase: "analyze", skipPreConsent: true });
  await flush();
  assert.equal(env.byId.get("uncertain-dialog").open, true);
  assert.ok(env.byId.get("uncertain-target").textContent.includes("Project: Truyện Kiếm Hiệp"));
  assert.ok(env.byId.get("uncertain-target").textContent.includes("Version #2"));
  assert.ok(env.byId.get("uncertain-items-list").textContent.includes("Analyze · chapter (chapter #4)"));

  env.win.StudioI18n.setLocale("vi");
  await flush();
  assert.equal(env.byId.get("uncertain-dialog").open, true);
  assert.ok(env.byId.get("uncertain-target").textContent.includes("Dự án: Truyện Kiếm Hiệp"));
  assert.ok(env.byId.get("uncertain-items-list").textContent.includes("Phân tích · chapter (chương #4)"));
  env.byId.get("uncertain-cancel-btn").click();

  // 3. Async switch race: vi -> en (slow) -> vi (fast); stale EN response MUST be discarded
  env.byId.get("open-setup-btn").click();
  await flush();
  let releaseSlowEn;
  const slowEnPromise = new Promise((resolve) => { releaseSlowEn = resolve; });
  backend.setDelayGate({
    predicate: (_url, locale, method) => method === "GET" && locale === "en",
    promise: slowEnPromise,
  });

  env.win.StudioI18n.setLocale("en");
  // Immediately switch back to VI before slow EN GETs settle
  env.win.StudioI18n.setLocale("vi");
  await flush();
  assert.equal(env.byId.get("settings-tts-guidance").textContent, "Chuẩn bị môi trường Python VieNeu.");

  // Now release stale EN responses and confirm VI state is NOT clobbered
  releaseSlowEn();
  backend.setDelayGate(null);
  await flush();
  assert.equal(env.win.StudioI18n.locale, "vi");
  assert.equal(env.byId.get("settings-tts-guidance").textContent, "Chuẩn bị môi trường Python VieNeu.");
  assert.equal(env.byId.get("settings-scope-project-label").textContent, "Dự án: Truyện Kiếm Hiệp");
  assert.equal(env.byId.get("setup-summary").textContent, "Thiếu bộ giọng đọc cục bộ.");

  // 4. Pending/installing TTS install progress preserved across locale switch (no clobber, no POST)
  env.byId.get("setup-close-btn").click();
  await flush();
  assert.equal(env.byId.get("settings-page").hidden, true);
  assert.equal(env.byId.get("studio").hidden, false);
  backend.setInstallState({
    engine: "vieneu",
    state: "installing",
    phase: "downloading",
    needed: true,
    available: true,
    message: "downloading",
    downloaded_bytes: 450 * 1024 * 1024,
    total_bytes: 900 * 1024 * 1024,
    estimated_bytes: 900 * 1024 * 1024,
    job_id: "job-inst-1",
  });
  // Hydrate installing state via locale switch (GET /voices returns installing)
  env.win.StudioI18n.setLocale("en");
  await flush();
  const enCardText = env.byId.get("sidebar-tts-install").textContent;
  assert.ok(enCardText.includes("Installing VieNeu…"), `Expected EN installing CTA, got: ${enCardText}`);
  assert.ok(enCardText.includes("450 MB / 900 MB") || enCardText.includes("450.0 MB"), `Expected EN bytes, got: ${enCardText}`);
  assert.ok(enCardText.includes("Downloading voice model to this computer…"), `Expected EN phase msg, got: ${enCardText}`);

  // Even if server now reports ready, a locale switch MUST NOT POST /voices/catalog/refresh
  backend.setInstallState({
    engine: "vieneu",
    state: "ready",
    needed: false,
    available: true,
    message: "",
    job_id: "job-inst-1",
  });
  const beforeReadySwitch = backend.calls.length;
  env.win.StudioI18n.setLocale("vi");
  await flush();
  for (const c of backend.calls.slice(beforeReadySwitch)) {
    assert.equal(c.method, "GET", `Locale switch must never POST even if install just finished: ${JSON.stringify(c)}`);
  }
  const viCardText = env.byId.get("sidebar-tts-install").textContent;
  assert.ok(viCardText.includes("Đang cài VieNeu…"), `Expected VI installing CTA preserved for poll, got: ${viCardText}`);

  console.log("AUX_LIVE_LOCALE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    res = _run_node(script, str(_ASSETS_DIR))
    assert "AUX_LIVE_LOCALE_OK" in res.stdout
