"""Tests for upstream Sakuga progress orchestration and common 5-tab workspace sync."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project
from story_audiobook.web import WebService, create_server

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    build_silent_mp3_bytes,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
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


def test_phase_progress_and_workspace_orchestration_via_node(tmp_path: Path) -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")

    reader_js = WEB_ASSETS_DIR / "reader.js"
    player_js = WEB_ASSETS_DIR / "player.js"
    app_js = WEB_ASSETS_DIR / "app.js"

    harness = r"""
const fs = require("fs");
const assert = require("assert");

class FakeClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...names) { names.forEach((n) => this.set.add(n)); }
  remove(...names) { names.forEach((n) => this.set.delete(n)); }
  toggle(name, force) {
    const on = force === undefined ? !this.set.has(name) : Boolean(force);
    if (on) this.set.add(name); else this.set.delete(name);
    return on;
  }
  contains(name) { return this.set.has(name); }
}

class FakeElement {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = "";
    this.selected = 0;
    this.open = false;
    this.href = "";
    this.src = "";
    this.currentSrc = "";
    this.title = "";
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._textContent = "";
    this.classList = new FakeClassList(this);
    this.volume = 1;
    this.muted = false;
    this.paused = true;
    this.playbackRate = 1;
    this.currentTime = 0;
    this.duration = 10;
  }
  get className() { return Array.from(this.classList.set).join(" "); }
  set className(v) { this.classList.set = new Set(String(v || "").split(/\s+/).filter(Boolean)); }
  get textContent() {
    if (!this.children.length) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) { this._textContent = String(v ?? ""); this.children = []; }
  appendChild(c) {
    if (c && c._isFragment) { for (const x of c.children) this.children.push(x); return c; }
    this.children.push(c); return c;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k] ?? null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, evt = {}) { for (const fn of (this.listeners[type] || [])) fn(evt); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return null; }
  click() { this.dispatch("click", { preventDefault() {}, stopPropagation() {} }); }
  showModal() { this.open = true; }
  close() { this.open = false; }
  pause() { this.paused = true; }
  load() {}
  play() { this.paused = false; return Promise.resolve(); }
}

const elementIds = [
  "import-file-input", "append-file-input", "toast-banner", "mobile-topbar", "studio",
  "rail-toggle-btn", "mobile-output-btn", "mobile-setup-btn", "mobile-readiness-dot",
  "drawer-backdrop", "library-drawer", "project-rail", "create-project-btn",
  "project-list", "open-setup-btn", "readiness-dot", "chapter-pane", "volume-select",
  "append-volume-btn", "chapter-list-empty", "chapter-list", "reader-pane",
  "reader-scroll", "phase-progress-wrap", "phase-progress",
  "phase-translation-view", "phase-voices-view",
  "project-title", "reader-subtitle", "output-toggle-btn", "run-picker-wrap",
  "run-select", "phase-strip-row", "phase-strip", "phase-panels",
  "phase-panel-analyze", "phase-panel-translate", "phase-panel-assign_voices",
  "phase-panel-synthesize_audio", "phase-panel-merge_export",
  "reader-blocker-bar", "reader-empty", "reader-spacer-top", "reader-cards",
  "reader-spacer-bottom", "listening-dock", "audio-player", "player-title",
  "waveform-wrap", "waveform-canvas", "seek-range", "seek-back-btn", "play-pause-btn",
  "play-icon-svg", "pause-icon-svg", "seek-fwd-btn", "player-time", "volume-toggle-btn",
  "volume-popover", "player-volume-slider", "player-download-link", "playback-speed-select",
  "auto-scroll-select", "output-pane", "primary-action-sk",
  "primary-action-btn", "primary-action-label", "phase-auto-toggle",
  "open-audio-folder-btn", "play-merged-btn", "job-status-box", "job-status-text",
  "job-status-actions", "job-logs-details", "job-logs-list", "voices-heading",
  "voices-empty", "voice-list", "create-dialog", "create-dropzone", "create-upload-hint",
  "create-dialog-cancel-btn", "create-choose-file-btn", "voice-dialog", "voice-dialog-form",
  "voice-dialog-title", "voice-dialog-role-info", "voice-refresh-catalog-btn",
  "voice-dialog-select", "voice-dialog-impact", "voice-dialog-lock", "voice-dialog-error",
  "voice-dialog-cancel-btn", "voice-dialog-save-btn", "delete-dialog", "delete-project-title",
  "delete-project-error", "delete-project-cancel-btn", "delete-project-confirm-btn",
  "consent-dialog", "consent-data-notice", "consent-project-name", "consent-run-label",
  "consent-run", "consent-scope-label", "consent-scope", "consent-phase-label",
  "consent-phase", "consent-endpoint", "consent-model", "consent-cost-notice",
  "consent-cancel-btn", "consent-confirm-btn", "uncertain-dialog", "uncertain-target",
  "uncertain-items-list", "uncertain-reason", "uncertain-cancel-btn", "uncertain-confirm-btn",
  "settings-page", "setup-title", "settings-content", "settings-form", "settings-tabs", "settings-legacy-badge",
  "settings-tab-ai", "settings-tab-tts", "settings-tab-overview",
  "settings-panel-ai", "settings-panel-tts", "settings-panel-overview",
  "settings-ai-pill", "settings-ai-detail", "settings-scope-box", "settings-scope-hint",
  "settings-scope-project", "settings-scope-project-label", "settings-scope-global",
  "settings-project-busy-note", "settings-also-global-wrap", "settings-also-global",
  "settings-base-url", "settings-model", "settings-api-key-state", "settings-api-key",
  "settings-clear-api-key", "settings-probe-ai-btn", "settings-probe-ai-result",
  "settings-mode", "settings-reasoning", "settings-concurrency", "settings-streaming",
  "settings-input-rate", "settings-output-rate", "settings-tts-pill", "settings-tts-detail",
  "settings-bundle-folder", "settings-detect-bundle-btn", "settings-detect-bundle-result",
  "settings-tts-engine", "settings-probe-tts-btn", "settings-tts-guidance",
  "settings-probe-tts-result", "settings-ffmpeg-detail", "settings-ffmpeg-pill",
  "settings-probe-ffmpeg-btn", "settings-probe-ffmpeg-result", "settings-ffmpeg-install",
  "settings-ffmpeg-cmd", "settings-tts-python", "settings-tts-model",
  "settings-tts-hf-cache-row", "settings-tts-hf-cache", "settings-tts-device",
  "settings-tts-autodetect-btn", "setup-summary", "setup-components", "setup-note",
  "usage-totals", "usage-rows-wrap", "usage-rows-tbody", "settings-save-status",
  "setup-refresh-btn", "setup-close-btn", "settings-save-btn",
];

const byId = new Map();
for (const id of elementIds) byId.set(id, new FakeElement("div", id));
byId.get("settings-page").hidden = true;
byId.get("phase-auto-toggle").checked = true;

// Instrument mock <sakuga-progress id="phase-progress"> + quiet snapshot hook
const progEl = byId.get("phase-progress");
const progCalls = [];
progEl.p = 0;
progEl.goal = 0;
progEl.done = false;
progEl.set = (n, instant = false) => {
  progEl.goal = n;
  if (instant) progEl.p = n;
  progCalls.push({ kind: "set", n, instant: Boolean(instant) });
};
progEl.reset = () => {
  progEl.p = 0;
  progEl.goal = 0;
  progEl.done = false;
  progCalls.push({ kind: "reset" });
};

const quietSnapshots = [];
const translationSyncs = [];
const voicesSyncs = [];

const scheduledTimeouts = [];
const store = new Map();
global.window = {
  location: {
    origin: "http://127.0.0.1:8765",
    pathname: "/",
    search: "",
    hash: "",
    href: "http://127.0.0.1:8765/",
  },
  history: {
    length: 1,
    state: null,
    pushState(_s, _t, u) {
      if (typeof u === "string") {
        const idx = u.indexOf("#");
        global.window.location.hash = idx >= 0 ? u.slice(idx) : "";
      }
    },
    replaceState(_s, _t, u) {
      if (typeof u === "string") {
        const idx = u.indexOf("#");
        global.window.location.hash = idx >= 0 ? u.slice(idx) : "";
      }
    },
    back() {},
    forward() {},
  },
  scrollTo: () => {},
  localStorage: {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  },
  setTimeout: (fn) => { scheduledTimeouts.push(fn); return scheduledTimeouts.length; },
  clearTimeout: () => {},
  requestAnimationFrame: () => 1,
  cancelAnimationFrame: () => {},
  addEventListener: () => {},
  matchMedia: () => ({ matches: true, addEventListener: () => {} }),
  SakugaFX: {
    setProgressSnapshot(el, n) {
      if (el !== progEl) return false;
      progEl.p = n;
      progEl.goal = n;
      progEl.done = n >= 1;
      quietSnapshots.push({ n });
      progCalls.push({ kind: "quiet", n });
      return true;
    },
  },
  StoryPhaseTranslation: {
    sync(args) { translationSyncs.push(args); },
  },
  StoryPhaseVoices: {
    sync(args) { voicesSyncs.push(args); },
  },
};

global.document = {
  body: new FakeElement("body"),
  documentElement: new FakeElement("html"),
  activeElement: null,
  getElementById: (id) => byId.get(id) || null,
  querySelector: (sel) => {
    if (sel === 'meta[name="csrf-token"]') return { getAttribute: () => "tok-test" };
    return null;
  },
  querySelectorAll: () => [],
  createElement: (tag) => new FakeElement(tag),
  createElementNS: (_ns, tag) => new FakeElement(tag),
  createDocumentFragment: () => ({ _isFragment: true, children: [], appendChild(c) { this.children.push(c); return c; } }),
  addEventListener: () => {},
};

const requests = [];
let customHandler = null;
const jsonResp = (obj, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => obj });

function makePhases(overrides = {}) {
  const base = {
    analyze: { id: "analyze", index: 1, label: "1. Phân tích", state: "pending", done_units: 0, total_units: 4, can_run: true, blockers: [] },
    translate: { id: "translate", index: 2, label: "2. Dịch", state: "blocked", done_units: 0, total_units: 4, can_run: false, blockers: [] },
    assign_voices: { id: "assign_voices", index: 3, label: "3. Gán giọng", state: "blocked", done_units: 0, total_units: 2, can_run: false, blockers: [] },
    synthesize_audio: { id: "synthesize_audio", index: 4, label: "4. Tạo audio", state: "blocked", done_units: 0, total_units: 4, can_run: false, blockers: [] },
    merge_export: { id: "merge_export", index: 5, label: "5. Ghép", state: "blocked", done_units: 0, total_units: 1, can_run: false, blockers: [] },
  };
  for (const [k, v] of Object.entries(overrides)) Object.assign(base[k], v);
  return Object.values(base);
}

function makeDetail(id, { run = 1, vol = 1, phases = makePhases(), job = null, next_phase = "analyze" } = {}) {
  return {
    id,
    title: id === "proj-a" ? "Dự án A" : "Dự án B",
    active_run_number: run,
    selected_volume_id: vol,
    supports_pipeline: true,
    scope_revision: `rev-${run}`,
    next_phase,
    volumes: [{ id: 1, label: "Tập 1", chapter_count: 4 }],
    chapters: [
      { id: 101, volume_id: vol, index: 1, title: "Chương 1", included: true, translation_state: "complete", audio_ready: false },
      { id: 102, volume_id: vol, index: 2, title: "Chương 2", included: true, translation_state: "none", audio_ready: false },
    ],
    phases,
    consent: { required: false, granted: true, endpoint: "http://127.0.0.1:18080/v1", model: "m1" },
    stats: { included_chapters: 4, current_audio_chapters: 0, merged_only_chapters: 0 },
    merged_audio: { available: false },
    dialogue_narrator_issues: [],
    job: job || { active: false, status: "idle", job_id: "", phase: null, mode: "", volume_id: vol, run_number: run, progress_done: 0, progress_total: 0, changed_chapter_ids: [] },
  };
}

let currentDetailA = makeDetail("proj-a");
let currentDetailB = makeDetail("proj-b", {
  phases: makePhases({
    analyze: { state: "done", done_units: 4, total_units: 4 },
    translate: { state: "done", done_units: 4, total_units: 4 },
    assign_voices: { state: "done", done_units: 2, total_units: 2 },
    synthesize_audio: { state: "done", done_units: 4, total_units: 4 },
    merge_export: { state: "done", done_units: 1, total_units: 1 },
  }),
  next_phase: null,
  job: { active: false, status: "completed", job_id: "hist-b", phase: null, mode: "continue", volume_id: 1, run_number: 1, changed_chapter_ids: [] },
});

global.fetch = async (url, opts = {}) => {
  const rec = { url, method: (opts.method || "GET").toUpperCase(), body: opts.body ? JSON.parse(opts.body) : null };
  requests.push(rec);
  if (customHandler) {
    const out = await customHandler(rec);
    if (out) return out;
  }
  if (url === "/api/status") return jsonResp({ max_upload_mb: 100, readiness: { ready: true, components: [] } });
  if (url === "/api/projects") {
    return jsonResp({
      projects: [
        { id: "proj-a", title: "Dự án A", job_active: Boolean(currentDetailA.job && currentDetailA.job.active) },
        { id: "proj-b", title: "Dự án B", job_active: false },
      ],
    });
  }
  if (url.startsWith("/api/projects/proj-a/voices")) return jsonResp({ roles: [{ role: "narrator", label: "Người kể", assigned: true, valid_in_catalog: true, model_matches: true }], catalog_loaded: true, catalog: [] });
  if (url.startsWith("/api/projects/proj-b/voices")) return jsonResp({ roles: [{ role: "narrator", label: "Người kể", assigned: true, valid_in_catalog: true, model_matches: true }], catalog_loaded: true, catalog: [] });
  if (url.includes("/runs")) return jsonResp({ runs: [{ number: 1, active: true, main: true }], active_run_number: 1 });
  if (url.includes("/reader")) return jsonResp({ translation_state: "complete", cards: [], total_count: 0, reader_revision: "r1" });
  if (url.startsWith("/api/projects/proj-a/job")) return jsonResp({ job: currentDetailA.job });
  if (url.startsWith("/api/projects/proj-a")) return jsonResp(currentDetailA);
  if (url.startsWith("/api/projects/proj-b")) return jsonResp(currentDetailB);
  return jsonResp({});
};

const flush = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };

eval(fs.readFileSync(process.argv[2], "utf8"));
eval(fs.readFileSync(process.argv[3], "utf8"));
eval(fs.readFileSync(process.argv[4], "utf8"));

(async () => {
  await flush();

  // 1) Initial pending phase: Vietnamese label, resting 0 quietly, normal reader visible
  assert.strictEqual(byId.get("phase-progress-wrap").hidden, false);
  assert.strictEqual(progEl.getAttribute("label"), "Tiến độ bước 1: Phân tích");
  assert.strictEqual(byId.get("reader-scroll").classList.contains("is-specialty-phase"), false);
  assert.strictEqual(byId.get("phase-translation-view").hidden, true);
  assert.strictEqual(byId.get("phase-voices-view").hidden, true);

  // 2) Normal background polling: only updates .set() when units actually change (including jumps 0->1->3->4), ignores repeats
  progCalls.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({ analyze: { state: "running", done_units: 0, total_units: 4, can_run: false } }),
    job: { active: true, status: "running", job_id: "job-1", phase: "analyze", mode: "continue", volume_id: 1, run_number: 1, progress_done: 0, progress_total: 4, changed_chapter_ids: [] },
  });
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.ok(progCalls.some((c) => c.kind === "reset"), "New running job must reset progress");
  assert.strictEqual(progCalls.filter((c) => c.kind === "set" && !c.instant).length, 0, "0/4 running should stay cleanly at 0");

  // Poll 1: 1/4 -> live set(0.25)
  progCalls.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({ analyze: { state: "running", done_units: 1, total_units: 4, can_run: false } }),
    job: { active: true, status: "running", job_id: "job-1", phase: "analyze", mode: "continue", volume_id: 1, run_number: 1, progress_done: 1, progress_total: 4, updated_at: "t1", changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.deepStrictEqual(progCalls, [{ kind: "set", n: 0.25, instant: false }]);

  // Poll 2: repeated 1/4 -> NO .set() call!
  progCalls.length = 0;
  await scheduledTimeouts.pop()();
  await flush();
  assert.strictEqual(progCalls.length, 0, "Repeated identical poll counts must not re-call .set()");

  // Poll 3: jump 1/4 -> 3/4 -> live set(0.75)
  progCalls.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({ analyze: { state: "running", done_units: 3, total_units: 4, can_run: false } }),
    job: { active: true, status: "running", job_id: "job-1", phase: "analyze", mode: "continue", volume_id: 1, run_number: 1, progress_done: 3, progress_total: 4, updated_at: "t3", changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.deepStrictEqual(progCalls, [{ kind: "set", n: 0.75, instant: false }]);

  // Poll 4: analyze completes & backend Auto/continue moves to translate -> live set(1), tab stays on analyze UNTIL sakuga:done!
  progCalls.length = 0;
  const postsBeforeDone = requests.filter((r) => r.method === "POST").length;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4, can_run: false },
      translate: { state: "running", done_units: 0, total_units: 4, can_run: false },
    }),
    next_phase: "translate",
    job: { active: true, status: "running", job_id: "job-1", phase: "translate", mode: "continue", volume_id: 1, run_number: 1, progress_done: 0, progress_total: 4, updated_at: "t4", changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.deepStrictEqual(progCalls, [{ kind: "set", n: 1, instant: false }]);
  assert.strictEqual(byId.get("phase-strip").selected, 0, "Auto-follow must wait until sakuga:done lands before advancing tab");

  // Real sakuga:done lands -> Auto ON follows analyze -> translate with 0 POSTs, activates translation specialty view, hides ordinary reader!
  progCalls.length = 0;
  translationSyncs.length = 0;
  progEl.dispatch("sakuga:done");
  await flush();
  assert.strictEqual(requests.filter((r) => r.method === "POST").length, postsBeforeDone, "sakuga:done must NEVER POST");
  assert.strictEqual(byId.get("phase-strip").selected, 1, "Auto ON must advance tab to translate after sakuga:done lands");
  assert.strictEqual(progEl.getAttribute("label"), "Tiến độ bước 2: Dịch kịch bản");
  assert.ok(progCalls.some((c) => c.kind === "reset"), "Advancing to next phase must reset progress bar");
  assert.strictEqual(byId.get("phase-translation-view").hidden, false, "Translation view must be shown on translate tab");
  assert.strictEqual(byId.get("reader-scroll").classList.contains("is-specialty-phase"), true, "Ordinary reader must be hidden when translation specialty view is active");
  const lastTrans = translationSyncs[translationSyncs.length - 1];
  assert.strictEqual(lastTrans.active, true);
  assert.strictEqual(lastTrans.host, byId.get("phase-translation-view"));
  assert.strictEqual(typeof lastTrans.apiRequest, "function");
  assert.strictEqual(lastTrans.chapter.id, 101);

  // Chapter change while on translate -> invokes StoryPhaseTranslation.sync with new chapter!
  translationSyncs.length = 0;
  byId.get("chapter-list").children[1].click();
  await flush();
  assert.strictEqual(translationSyncs[translationSyncs.length - 1].chapter.id, 102);

  // 3) Auto OFF: manual completion stays on completed phase; assign_voices roster gated until sakuga:done lands!
  byId.get("phase-auto-toggle").checked = false;
  byId.get("phase-auto-toggle").dispatch("change");
  assert.strictEqual(window.isPhaseAutoEnabled(), false);

  // Switch manually to assign_voices while running
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4 },
      translate: { state: "done", done_units: 4, total_units: 4 },
      assign_voices: { state: "running", done_units: 0, total_units: 2, can_run: false },
    }),
    next_phase: "assign_voices",
    job: { active: true, status: "running", job_id: "job-v1", phase: "assign_voices", mode: "single", volume_id: 1, run_number: 1, changed_chapter_ids: [] },
  });
  byId.get("phase-strip").selected = 2;
  byId.get("phase-strip").value = "assign_voices";
  byId.get("phase-strip").dispatch("change", { detail: { index: 2, value: "assign_voices" } });
  await scheduledTimeouts.pop()();
  await flush();
  assert.strictEqual(progEl.getAttribute("label"), "Tiến độ bước 3: Gán giọng đọc");
  assert.strictEqual(byId.get("phase-voices-view").hidden, true, "Voices roster must stay hidden while assign_voices is running");

  // assign_voices completes in backend (2/2 done) -> bar calls set(1), roster STILL hidden until sakuga:done!
  voicesSyncs.length = 0;
  progCalls.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4 },
      translate: { state: "done", done_units: 4, total_units: 4 },
      assign_voices: { state: "done", done_units: 2, total_units: 2 },
      synthesize_audio: { state: "pending", done_units: 0, total_units: 4, can_run: true },
    }),
    next_phase: "synthesize_audio",
    job: { active: false, status: "completed", job_id: "job-v1", phase: null, mode: "single", volume_id: 1, run_number: 1, changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.deepStrictEqual(progCalls, [{ kind: "set", n: 1, instant: false }]);
  assert.strictEqual(byId.get("phase-voices-view").hidden, true, "Voices roster MUST stay hidden until sakuga:done lands");
  assert.strictEqual(voicesSyncs[voicesSyncs.length - 1].active, false);

  // sakuga:done fires -> reveals voices roster AND with Auto OFF stays on assign_voices (index 2)!
  voicesSyncs.length = 0;
  progEl.dispatch("sakuga:done");
  await flush();
  assert.strictEqual(byId.get("phase-strip").selected, 2, "Auto OFF must stay on completed phase after sakuga:done");
  assert.strictEqual(byId.get("phase-voices-view").hidden, false, "Voices roster MUST reveal after sakuga:done lands");
  assert.strictEqual(byId.get("reader-scroll").classList.contains("is-specialty-phase"), true);
  const lastVoice = voicesSyncs[voicesSyncs.length - 1];
  assert.strictEqual(lastVoice.active, true);
  assert.strictEqual(typeof lastVoice.openVoiceDialog, "function");
  assert.strictEqual(typeof lastVoice.showToast, "function");

  // App-level helper syncPhaseWorkspaces() works when called externally (e.g. by voice worker on loadVoices)
  voicesSyncs.length = 0;
  window.StoryAudiobookStudio.syncPhaseWorkspaces();
  assert.strictEqual(voicesSyncs.length, 1);
  assert.strictEqual(voicesSyncs[0].active, true);

  // 4) Rerun of previously completed phase (same project/run/volume, NEW job_id, even with old done_units===total_units still in DB):
  //    resets to 0 first, avoids immediate duplicate historic done, hides roster until rerun finishes & lands once!
  progCalls.length = 0;
  voicesSyncs.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4 },
      translate: { state: "done", done_units: 4, total_units: 4 },
      assign_voices: { state: "running", done_units: 2, total_units: 2, can_run: false },
    }),
    next_phase: "assign_voices",
    job: { active: true, status: "running", job_id: "job-v2-rerun", phase: "assign_voices", mode: "single", volume_id: 1, run_number: 1, changed_chapter_ids: [] },
  });
  await window.StoryAudiobookStudio.startStudioRun({ detail: currentDetailA, mode: "single", phase: "assign_voices", rerun: true });
  await flush();
  assert.ok(progCalls.some((c) => c.kind === "reset"), "Rerun with new job_id must reset bar to 0 first");
  assert.strictEqual(progCalls.some((c) => c.kind === "set" && c.n >= 1), false, "Rerun while running must NOT immediately jump to 1.0 even if old done_units===total_units");
  assert.strictEqual(byId.get("phase-voices-view").hidden, true, "Rerun of assign_voices must hide roster until rerun lands");

  // Rerun finishes -> calls live set(1), then sakuga:done reveals roster once
  progCalls.length = 0;
  currentDetailA = makeDetail("proj-a", {
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4 },
      translate: { state: "done", done_units: 4, total_units: 4 },
      assign_voices: { state: "done", done_units: 2, total_units: 2 },
    }),
    next_phase: "synthesize_audio",
    job: { active: false, status: "completed", job_id: "job-v2-rerun", phase: null, mode: "single", volume_id: 1, run_number: 1, changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.deepStrictEqual(progCalls, [{ kind: "set", n: 1, instant: false }]);
  progEl.dispatch("sakuga:done");
  await flush();
  assert.strictEqual(byId.get("phase-voices-view").hidden, false);

  // 5) Reopen completed scope (proj-b): quiet historical hydration, NO live set(1), shows ordinary reader on merge_export, and historical done on assign_voices reveals immediately!
  progCalls.length = 0;
  quietSnapshots.length = 0;
  byId.get("project-list").children[1].children[0].click();
  await flush();
  assert.strictEqual(byId.get("phase-strip").selected, 4, "Completed scope opens on merge_export");
  assert.strictEqual(progEl.getAttribute("label"), "Tiến độ bước 5: Ghép và xuất MP3");
  assert.strictEqual(quietSnapshots.length >= 1 && quietSnapshots[quietSnapshots.length - 1].n === 1, true, "Historical completed scope must hydrate quietly");
  assert.strictEqual(progCalls.some((c) => c.kind === "set" && !c.instant), false, "Historical completed scope must never replay live completion");
  assert.strictEqual(byId.get("reader-scroll").classList.contains("is-specialty-phase"), false, "merge_export must show ordinary translated reader");

  // Switch to assign_voices on historical completed scope -> quietly 100% AND reveals voices roster immediately!
  progCalls.length = 0;
  quietSnapshots.length = 0;
  byId.get("phase-strip").selected = 2;
  byId.get("phase-strip").value = "assign_voices";
  byId.get("phase-strip").dispatch("change", { detail: { index: 2, value: "assign_voices" } });
  await flush();
  assert.strictEqual(quietSnapshots.length, 1);
  assert.strictEqual(byId.get("phase-voices-view").hidden, false, "Historical done assign_voices must reveal roster immediately");
  assert.strictEqual(byId.get("reader-scroll").classList.contains("is-specialty-phase"), true);

  // 6) Auto ON must NOT steal a manual tab choice when live phase finishes in background
  byId.get("phase-auto-toggle").checked = true;
  byId.get("phase-auto-toggle").dispatch("change");
  currentDetailA = makeDetail("proj-a", {
    run: 2,
    phases: makePhases({
      analyze: { state: "running", done_units: 1, total_units: 4, can_run: false },
    }),
    job: { active: true, status: "running", job_id: "job-manual-guard", phase: "analyze", mode: "continue", volume_id: 1, run_number: 2, changed_chapter_ids: [] },
  });
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.strictEqual(byId.get("phase-strip").selected, 0);
  // User manually clicks phase 4 (synthesize_audio) while analyze is running
  byId.get("phase-strip").selected = 3;
  byId.get("phase-strip").value = "synthesize_audio";
  byId.get("phase-strip").dispatch("change", { detail: { index: 3, value: "synthesize_audio" } });
  await flush();
  assert.strictEqual(progEl.getAttribute("label"), "Tiến độ bước 4: Tạo audio chương");
  // Now analyze finishes and backend moves to translate
  currentDetailA = makeDetail("proj-a", {
    run: 2,
    phases: makePhases({
      analyze: { state: "done", done_units: 4, total_units: 4 },
      translate: { state: "running", done_units: 0, total_units: 4, can_run: false },
    }),
    next_phase: "translate",
    job: { active: true, status: "running", job_id: "job-manual-guard", phase: "translate", mode: "continue", volume_id: 1, run_number: 2, changed_chapter_ids: [] },
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.strictEqual(byId.get("phase-strip").selected, 3, "Auto ON must NEVER steal user's manual tab selection");

  // 7) Multi-volume concrete-only picker & per-project browser persistence (0 POSTs),
  //    seeded 'all' migration, single->multi transition, obsolete invalid_volume guard,
  //    and foreign/whole-project rerun job counter isolation.
  const twoVols = [
    { id: 1, title: "Tập 1", chapter_count: 3 },
    { id: 2, title: "Tập 2", chapter_count: 2 },
  ];
  const makeMv = (vol, overrides = {}) => Object.assign(
    makeDetail("proj-a", {
      run: 3,
      vol,
      phases: makePhases({ analyze: { state: "pending", done_units: 0, total_units: vol === 1 ? 3 : (vol === 2 ? 2 : 5), can_run: true } }),
      job: { active: false, status: "idle", job_id: "", phase: null, mode: "", volume_id: null, run_number: 3, progress_done: 0, progress_total: 0, changed_chapter_ids: [] },
    }),
    {
      volumes: twoVols,
      chapters: vol === 2
        ? [
            { id: 201, volume_id: 2, index: 1, title: "V2-1", included: true, translation_state: "none", audio_ready: false },
            { id: 202, volume_id: 2, index: 2, title: "V2-2", included: true, translation_state: "none", audio_ready: false },
          ]
        : [
            { id: 101, volume_id: 1, index: 1, title: "V1-1", included: true, translation_state: "none", audio_ready: false },
            { id: 102, volume_id: 1, index: 2, title: "V1-2", included: true, translation_state: "none", audio_ready: false },
            { id: 103, volume_id: 1, index: 3, title: "V1-3", included: true, translation_state: "none", audio_ready: false },
          ],
    },
    overrides,
  );
  customHandler = async (rec) => {
    if (rec.url === "/api/projects/proj-a") return jsonResp(makeMv(2));
    if (rec.url === "/api/projects/proj-a?volume_id=1") return jsonResp(makeMv(1));
    if (rec.url === "/api/projects/proj-a?volume_id=2") return jsonResp(makeMv(2));
    if (rec.url === "/api/projects/proj-a?volume_id=all") {
      throw new Error("Studio volume navigation must never request ?volume_id=all");
    }
    return null;
  };
  byId.get("project-list").children[1].children[0].click();
  await flush();
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.deepStrictEqual(
    byId.get("volume-select").children.map((o) => o.value),
    ["1", "2"],
    "Volume picker must only list actual numeric volumes without 'all'",
  );
  assert.strictEqual(
    byId.get("volume-select").children.some((o) => String(o.textContent || "").includes("Tất cả")),
    false,
    "Volume picker must not show 'Tất cả (N tập)'",
  );
  assert.strictEqual(byId.get("volume-select").value, "2");
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false, "Default open must not pin a browser override");

  // Manual older volume 1 persists per-project key with 0 POSTs and restores when re-selecting project.
  requests.length = 0;
  byId.get("volume-select").value = "1";
  byId.get("volume-select").dispatch("change");
  await flush();
  assert.strictEqual(store.get("story_audiobook_volume:proj-a"), "1");
  assert.strictEqual(requests.filter((r) => r.method === "POST").length, 0, "Manual volume navigation must emit 0 POSTs");
  assert.strictEqual(byId.get("chapter-list").children.length, 3);
  byId.get("project-list").children[1].children[0].click();
  await flush();
  requests.length = 0;
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.ok(requests.some((r) => r.url === "/api/projects/proj-a?volume_id=1"), "Reopening project must restore remembered Vol 1");
  assert.strictEqual(requests.filter((r) => r.method === "POST").length, 0, "Reopening concrete volume must emit 0 POSTs");
  assert.strictEqual(byId.get("volume-select").value, "1");

  // Invalid / blank / old 'all' picker selections must be ignored without requests, POSTs, or persisting aggregate.
  requests.length = 0;
  for (const badPick of ["all", "", "abc", "99"]) {
    byId.get("volume-select").value = badPick;
    byId.get("volume-select").dispatch("change");
    await flush();
    assert.strictEqual(byId.get("volume-select").value, "1", `Invalid picker value '${badPick}' must restore current concrete volume`);
    assert.strictEqual(store.get("story_audiobook_volume:proj-a"), "1", `Invalid picker value '${badPick}' must not overwrite cached volume`);
  }
  assert.strictEqual(requests.length, 0, "Invalid picker values must emit 0 requests");

  // Legacy seeded 'all' in per-project storage must be ignored/cleared and open server default (not aggregate) with 0 POSTs.
  byId.get("project-list").children[1].children[0].click();
  await flush();
  store.set("story_audiobook_volume:proj-a", "all");
  requests.length = 0;
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.ok(requests.some((r) => r.url === "/api/projects/proj-a"), "Seeded 'all' must fall back to default project GET");
  assert.strictEqual(requests.some((r) => r.url.includes("volume_id=all")), false, "Seeded 'all' must never request ?volume_id=all");
  assert.strictEqual(requests.filter((r) => r.method === "POST").length, 0, "Migrating seeded 'all' must emit 0 POSTs");
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false, "Seeded 'all' must be cleared from browser storage");
  assert.strictEqual(byId.get("volume-select").value, "2");
  assert.strictEqual(byId.get("chapter-list").children.length, 2);

  // Single-volume project becoming multi-volume in another tab: same-project click and run-switch resolve concrete volume,
  // never request ?volume_id=all, never store 'all', and never bind aggregate null to a concrete picker option.
  let becameMulti = false;
  const singleProjDetail = Object.assign(
    makeDetail("proj-a", {
      run: 3,
      vol: null,
      phases: makePhases({ analyze: { state: "pending", done_units: 0, total_units: 3, can_run: true } }),
      job: { active: false, status: "idle", job_id: "", phase: null, mode: "", volume_id: null, run_number: 3, progress_done: 0, progress_total: 0, changed_chapter_ids: [] },
    }),
    {
      volumes: [{ id: 1, title: "Tập 1", chapter_count: 3 }],
      chapters: [
        { id: 101, volume_id: 1, index: 1, title: "V1-1", included: true, translation_state: "none", audio_ready: false },
        { id: 102, volume_id: 1, index: 2, title: "V1-2", included: true, translation_state: "none", audio_ready: false },
        { id: 103, volume_id: 1, index: 3, title: "V1-3", included: true, translation_state: "none", audio_ready: false },
      ],
    },
  );
  let runSwitchBodies = [];
  customHandler = async (rec) => {
    if (rec.url === "/api/projects/proj-a?volume_id=all") {
      throw new Error("Single->multi reload must never request ?volume_id=all");
    }
    if (rec.url === "/api/projects/proj-a") return jsonResp(becameMulti ? makeMv(2) : singleProjDetail);
    if (rec.url === "/api/projects/proj-a?volume_id=2") return jsonResp(makeMv(2));
    if (rec.url === "/api/projects/proj-a/runs/select" && rec.method === "POST") {
      runSwitchBodies.push(rec.body);
      return jsonResp({ active_run_number: 2, runs: [{ number: 2, active: true }], detail: makeMv(null) });
    }
    return null;
  };
  byId.get("project-list").children[1].children[0].click();
  await flush();
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.strictEqual(byId.get("volume-select").value, "1");
  becameMulti = true;
  requests.length = 0;
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.ok(requests.some((r) => r.url === "/api/projects/proj-a"), "Same-project click from single-volume must query default endpoint");
  assert.strictEqual(requests.filter((r) => r.method === "POST").length, 0);
  assert.strictEqual(byId.get("volume-select").value, "2");
  assert.strictEqual(byId.get("chapter-list").children.length, 2);
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false);

  // Coming from single-volume and switching run when run-select returns null for multivolume must not store 'all' or request ?volume_id=all.
  becameMulti = false;
  byId.get("project-list").children[1].children[0].click();
  await flush();
  byId.get("project-list").children[0].children[0].click();
  await flush();
  becameMulti = true;
  runSwitchBodies = [];
  byId.get("run-select").value = "2";
  byId.get("run-select").dispatch("change");
  await flush();
  assert.strictEqual(runSwitchBodies.length, 1);
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false, "Run-switch returning null must never store 'all'");
  assert.strictEqual(byId.get("volume-select").value, "2");

  // Even if an endpoint returns aggregate selected_volume_id=null on a multi-volume detail, picker must NOT bind it to a concrete volume.
  customHandler = async (rec) => {
    if (rec.url === "/api/projects/proj-a") return jsonResp(makeMv(null));
    return null;
  };
  byId.get("project-list").children[1].children[0].click();
  await flush();
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.strictEqual(byId.get("volume-select").value, "", "Aggregate null detail on multivolume must not bind to a concrete picker option");
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false);

  // Obsolete invalid_volume must NOT clear cached key or retry over a newer project switch; active invalid_volume DOES fall back.
  store.set("story_audiobook_volume:proj-a", "9");
  let resolveStaleVol;
  const staleVolPromise = new Promise((r) => { resolveStaleVol = r; });
  customHandler = async (rec) => {
    if (rec.url === "/api/projects/proj-a?volume_id=9") return await staleVolPromise;
    if (rec.url === "/api/projects/proj-a") return jsonResp(makeMv(2));
    return null;
  };
  byId.get("project-list").children[1].children[0].click();
  await flush();
  requests.length = 0;
  byId.get("project-list").children[0].children[0].click();
  byId.get("project-list").children[1].children[0].click();
  await flush();
  resolveStaleVol(jsonResp({ error: "Invalid volume", code: "invalid_volume" }, 400));
  await flush();
  assert.strictEqual(store.get("story_audiobook_volume:proj-a"), "9", "Obsolete invalid_volume must not clear cached volume");
  assert.strictEqual(requests.some((r) => r.url === "/api/projects/proj-a"), false, "Obsolete invalid_volume must not retry over newer navigation");

  customHandler = async (rec) => {
    if (rec.url === "/api/projects/proj-a?volume_id=9") return jsonResp({ error: "Invalid volume", code: "invalid_volume" }, 400);
    if (rec.url === "/api/projects/proj-a") return jsonResp(makeMv(2));
    return null;
  };
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.strictEqual(store.has("story_audiobook_volume:proj-a"), false, "Active invalid_volume must clear stale cached volume");
  assert.strictEqual(byId.get("volume-select").value, "2");

  // Whole-project rerun viewed on Vol 2: foreign raw progress_done=2/5 & Vol-1 changed_chapter_ids=[101,102] must NOT leak into Vol 2 bar;
  // only Vol-2 chapter 201 moves bar to 1/2 = 0.5!
  let rerunV2 = makeMv(2, {
    phases: makePhases({ analyze: { state: "running", done_units: 2, total_units: 2, can_run: false } }),
    job: {
      active: true, status: "running", job_id: "job-all-rerun", phase: "analyze", rerun: true,
      mode: "single", volume_id: null, run_number: 3, progress_done: 2, progress_total: 5,
      changed_chapter_ids: [101, 102], updated_at: "r1",
    },
  });
  customHandler = async (rec) => {
    if (rec.url.startsWith("/api/projects/proj-a/job")) return jsonResp({ job: rerunV2.job });
    if (rec.url.startsWith("/api/projects/proj-a") && !rec.url.includes("/voices") && !rec.url.includes("/runs") && !rec.url.includes("/reader")) {
      return jsonResp(rerunV2);
    }
    return null;
  };
  progCalls.length = 0;
  byId.get("project-list").children[0].children[0].click();
  await flush();
  assert.strictEqual(
    progCalls.some((c) => c.kind === "set" && c.n > 0),
    false,
    "Foreign Vol-1 changed_chapter_ids and whole-project 2/5 must not leak into Vol 2 rerun progress",
  );
  progCalls.length = 0;
  rerunV2 = Object.assign({}, rerunV2, {
    job: Object.assign({}, rerunV2.job, { progress_done: 3, changed_chapter_ids: [101, 102, 201], updated_at: "r2" }),
  });
  await scheduledTimeouts.pop()();
  await flush();
  assert.ok(
    progCalls.some((c) => c.kind === "set" && Math.abs(c.n - 0.5) < 0.001),
    "Scoped Vol 2 chapter 201 completion must advance Vol 2 rerun progress to 0.5",
  );
  customHandler = null;

  console.log("PHASE_PROGRESS_ORCHESTRATION_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    harness_path = tmp_path / "phase_progress_harness.js"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        [node_bin, str(harness_path), str(reader_js), str(player_js), str(app_js)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0 and "PHASE_PROGRESS_ORCHESTRATION_OK" in proc.stdout, (
        f"Phase progress orchestration harness failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_sakuga_progress_headless_chrome(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "prog-demo"
    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Truyện Tiến Độ")
        proj.set_setting("conversion_mode", "quick")
        proj.set_setting("target_language", TARGET)
        src = tmp_path / "seed.txt"
        src.write_text("Chương một thử nghiệm tiến độ.", encoding="utf-8")
        proj.append_volume(src, [DraftChapter("Chương 1", "Chương một thử nghiệm tiến độ.")])
        ch = proj.chapters()[0]
        audio_path = proj.audio_path(ch.id, TARGET)
        audio_path.parent.mkdir(parents=True, exist_ok=True)
        audio_path.write_bytes(build_silent_mp3_bytes(80))
        with proj.script_transaction():
            proj.db.execute(
                "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
                (ch.id, TARGET, "fp-prog", 1),
            )
            proj.db.execute(
                "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                (ch.id, "audio", TARGET, "done"),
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
            E2E_SCRIPTS_DIR / "sakuga_progress_check.mjs",
            [chrome_bin, server.url, artifact_dir],
            timeout=60,
        )
        assert proc.returncode == 0 and "SAKUGA_PROGRESS_BROWSER_OK" in proc.stdout, (
            f"Headless Chrome Sakuga progress check failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
