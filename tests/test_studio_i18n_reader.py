"""Focused unit/Node-harness tests for Studio i18n across reader, player, Phase 2/3, and Sakuga shadow adapters."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

WEB_ASSETS_DIR = Path(__file__).resolve().parent.parent / "src" / "story_audiobook" / "web" / "assets"

_VENDOR_SHA256 = {
    "button.js": "a44b5b453915ab99dc8f325f51cc11c1d1847fef1f207b6c11f14dbbab3d0fc8",
    "toast.js": "4280e2b7ddf444a8676c2df52afcc2fcedc680e8694855434fbd7673fd90c0ff",
    "tabs.js": "58bfdfa6c72ee78fc3704d6a63015b1d4f9f5f895ebb7261651f8509e5cc8682",
    "progress.js": "195ee9641c1267fc159f48dae178dba67b46d779719bd40fbfaf6958274d55b3",
}


def _run_node(script: str, args: list[Path]) -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")
    proc = subprocess.run(
        [node_bin, "-e", script, *(str(p) for p in args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Node harness failed (exit {proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def test_vendored_sakuga_bytes_and_core_sync_preserved() -> None:
    for name, expected in _VENDOR_SHA256.items():
        actual = hashlib.sha256((WEB_ASSETS_DIR / name).read_bytes()).hexdigest()
        assert actual == expected, f"Vendored asset {name} must stay unmodified"
    assert (WEB_ASSETS_DIR / "sakuga-fx.js").read_bytes() == (
        WEB_ASSETS_DIR / "components" / "sakuga-core.js"
    ).read_bytes()


def test_i18n_reader_catalog_and_standalone_fallback() -> None:
    script = r"""
const fs = require("fs");
const assert = require("assert");

const catalogPath = process.argv[1];
const catalogSrc = fs.readFileSync(catalogPath, "utf8");

// 1) Loading without StudioI18n must be a safe no-op
global.window = {};
eval(catalogSrc);

// 2) Loading with StudioI18n.register registers clean Vietnamese -> English entries
let registered = null;
global.window = {
  StudioI18n: {
    register(map) {
      registered = Object.assign({}, registered || {}, map);
    },
  },
};
eval(catalogSrc);
assert.ok(registered && Object.keys(registered).length >= 50, "Expected populated i18n-reader catalog");

const phRe = /\{([a-zA-Z0-9_]+)\}/g;
const extractPlaceholders = (str) => {
  const out = new Set();
  for (const m of String(str).matchAll(phRe)) out.add(m[1]);
  return Array.from(out).sort();
};

for (const [msgid, value] of Object.entries(registered)) {
  assert.ok(typeof msgid === "string" && msgid.length > 0, "Empty msgid");
  const srcPh = extractPlaceholders(msgid);
  if (typeof value === "string") {
    assert.ok(value.trim().length > 0, `Empty translation for ${msgid}`);
    assert.deepStrictEqual(extractPlaceholders(value), srcPh, `Placeholder mismatch for ${msgid}`);
  } else {
    assert.ok(value && typeof value === "object", `Invalid entry for ${msgid}`);
    assert.ok(typeof value.one === "string" && value.one.trim().length > 0, `Missing .one for ${msgid}`);
    assert.ok(typeof value.other === "string" && value.other.trim().length > 0, `Missing .other for ${msgid}`);
    assert.deepStrictEqual(extractPlaceholders(value.one), srcPh, `Placeholder mismatch (.one) for ${msgid}`);
    assert.deepStrictEqual(extractPlaceholders(value.other), srcPh, `Placeholder mismatch (.other) for ${msgid}`);
  }
}
"""
    _run_node(script, [WEB_ASSETS_DIR / "i18n-reader.js"])


def test_reader_player_phase2_phase3_i18n_and_locale_invariance() -> None:
    script = r"""
const fs = require("fs");
const assert = require("assert");

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...xs) { xs.forEach((x) => this.set.add(x)); }
  remove(...xs) { xs.forEach((x) => this.set.delete(x)); }
  toggle(x, force) {
    const on = force === undefined ? !this.set.has(x) : Boolean(force);
    if (on) this.set.add(x); else this.set.delete(x);
    return on;
  }
  contains(x) { return this.set.has(x); }
}

class FakeEl {
  constructor(tag, id = "") {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.hidden = false;
    this.disabled = false;
    this.value = "";
    this.title = "";
    this.src = "";
    this.currentSrc = "";
    this.href = "";
    this.volume = 1;
    this.muted = false;
    this.paused = true;
    this.ended = false;
    this.currentTime = 0;
    this.duration = 60;
    this.playbackRate = 1;
    this.scrollTop = 0;
    this.clientHeight = 600;
    this.scrollHeight = 1200;
    this.children = [];
    this.parentNode = null;
    this.attributes = {};
    this.dataset = {};
    this.style = {};
    this.listeners = {};
    this._text = "";
    this.classList = new FakeClassList();
    this.loadCount = 0;
    this.playCount = 0;
    this.pauseCount = 0;
  }
  get className() { return Array.from(this.classList.set).join(" "); }
  set className(v) { this.classList.set = new Set(String(v || "").split(/\s+/).filter(Boolean)); }
  get textContent() {
    if (!this.children.length) return this._text;
    return this._text + this.children.map((c) => c.textContent).join("");
  }
  set textContent(v) {
    this._text = String(v ?? "");
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
  }
  appendChild(c) {
    if (c && c._isFrag) {
      for (const x of c.children) this.appendChild(x);
      return c;
    }
    if (c.parentNode && c.parentNode !== this && c.parentNode.removeChild) {
      c.parentNode.removeChild(c);
    }
    c.parentNode = this;
    this.children.push(c);
    return c;
  }
  insertBefore(c, ref) {
    if (c.parentNode && c.parentNode.removeChild) c.parentNode.removeChild(c);
    c.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, c);
    else this.children.push(c);
    return c;
  }
  removeChild(c) {
    const idx = this.children.indexOf(c);
    if (idx >= 0) this.children.splice(idx, 1);
    c.parentNode = null;
    return c;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k); }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, evt = {}) { (this.listeners[type] || []).forEach((fn) => fn(evt)); }
  matchesSelector(sel) {
    if (sel.startsWith("#")) return this.id === sel.slice(1);
    if (sel.startsWith(".")) {
      const cls = sel.slice(1).split(".");
      return cls.every((c) => this.classList.contains(c));
    }
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const ch of node.children) {
        if (ch.matchesSelector(sel)) out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (cur.matchesSelector(sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  play() { this.paused = false; this.playCount += 1; return Promise.resolve(); }
  pause() { this.paused = true; this.pauseCount += 1; }
  load() { this.loadCount += 1; }
  focus() {}
}

const byId = new Map();
const mk = (tag, id) => { const e = new FakeEl(tag, id); byId.set(id, e); return e; };
const readerScroll = mk("section", "reader-scroll");
readerScroll.appendChild(mk("section", "phase-translation-view"));
readerScroll.appendChild(mk("section", "phase-voices-view"));
readerScroll.appendChild(mk("div", "reader-blocker-bar"));
readerScroll.appendChild(mk("div", "reader-empty"));
readerScroll.appendChild(mk("div", "reader-spacer-top"));
readerScroll.appendChild(mk("div", "reader-cards"));
readerScroll.appendChild(mk("div", "reader-spacer-bottom"));
mk("section", "listening-dock");
mk("audio", "audio-player");
mk("span", "player-title");
mk("div", "waveform-wrap");
mk("canvas", "waveform-canvas");
mk("input", "seek-range");
mk("button", "seek-back-btn");
mk("button", "play-pause-btn");
mk("svg", "play-icon-svg");
mk("svg", "pause-icon-svg");
mk("button", "seek-fwd-btn");
mk("span", "player-time");
mk("button", "volume-toggle-btn");
mk("div", "volume-popover");
mk("sakuga-slider", "player-volume-slider");
mk("a", "player-download-link");
mk("sakuga-select", "playback-speed-select");
mk("sakuga-select", "auto-scroll-select");

const windowListeners = {};
const catalog = {};
let currentLocale = "vi";

const StudioI18n = {
  get locale() { return currentLocale; },
  register(map) { Object.assign(catalog, map); },
  number(val, opts) {
    const n = Number(val);
    if (!Number.isFinite(n)) return String(val ?? "");
    return new Intl.NumberFormat(currentLocale === "en" ? "en-US" : "vi-VN", opts).format(n);
  },
  t(source, params = {}) {
    let tpl = String(source ?? "");
    if (currentLocale === "en" && Object.prototype.hasOwnProperty.call(catalog, tpl)) {
      const entry = catalog[tpl];
      if (typeof entry === "string") {
        tpl = entry;
      } else if (entry && typeof entry === "object") {
        tpl = Number(params.count) === 1 ? entry.one : entry.other;
      }
    }
    return tpl.replace(/\{([a-zA-Z0-9_]+)\}/g, (m, k) => (
      Object.prototype.hasOwnProperty.call(params, k) && params[k] !== undefined && params[k] !== null
        ? String(params[k])
        : m
    ));
  },
  setLocale(code) {
    currentLocale = code === "en" ? "en" : "vi";
    (windowListeners["studio:localechange"] || []).forEach((fn) => fn({ detail: { locale: currentLocale } }));
  },
};

global.window = {
  StudioI18n,
  addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
  removeEventListener() {},
  requestAnimationFrame(fn) { fn(); return 1; },
  devicePixelRatio: 1,
};

global.document = {
  body: new FakeEl("body"),
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeEl(tag),
  createElementNS: (_ns, tag) => new FakeEl(tag),
  createDocumentFragment: () => ({ _isFrag: true, children: [], appendChild(c) { this.children.push(c); return c; } }),
  addEventListener() {},
};

const [i18nReaderPath, readerPath, playerPath, ptPath, pvPath] = process.argv.slice(1);
eval(fs.readFileSync(i18nReaderPath, "utf8"));
eval(fs.readFileSync(readerPath, "utf8"));
eval(fs.readFileSync(playerPath, "utf8"));
eval(fs.readFileSync(ptPath, "utf8"));
eval(fs.readFileSync(pvPath, "utf8"));

(async () => {
  // === 1) reader.js ===
  let readerRequests = 0;
  const readerApi = async () => {
    readerRequests += 1;
    return {
      reader_revision: "rev-1",
      translation_state: "complete",
      translated_count: 3,
      total_count: 3,
      cards: [
        {
          ordinal: 0,
          span_id: 10,
          role: "narrator",
          speaker_id: "SYS_NARRATOR",
          speaker_label: "Người kể chuyện",
          is_narrator: true,
          text: "Chưa gán giọng là tên một kỹ thuật cổ trong truyện.",
        },
        {
          ordinal: 1,
          span_id: 11,
          role: "character:7",
          speaker_id: "char_7",
          speaker_label: "Người kể chuyện",
          is_narrator: false,
          text: "Hoàn tất ✓ — câu thoại giữ nguyên văn.",
        },
        {
          ordinal: 2,
          span_id: 12,
          role: "crowd",
          speaker_id: "SYS_CROWD",
          speaker_label: "Đám đông",
          is_narrator: false,
          text: "Mọi người reo hò.",
        },
      ],
    };
  };

  window.StoryAudiobookReader.init({ apiRequest: readerApi });
  await window.StoryAudiobookReader.loadChapter({
    projectId: "p1",
    chapter: {
      id: 1,
      title: "Chương 1",
      blocker: {
        code: "dialogue_narrator_speaker",
        message: "Có 2 đoạn thoại đang gắn SYS_NARRATOR.",
        flagged_spans: [10, 11],
      },
    },
    audioAvailable: true,
    timingAvailable: true,
    cues: [{ span_id: 10, ordinal: 0, start_ms: 0, end_ms: 1500 }],
  });
  assert.strictEqual(readerRequests, 1);
  readerScroll.scrollTop = 245;

  const cardsBefore = byId.get("reader-cards").querySelectorAll(".reader-card");
  assert.strictEqual(cardsBefore[0].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
  assert.strictEqual(cardsBefore[0].querySelector(".card-play-btn").getAttribute("aria-label"), "Phát câu 1");
  assert.strictEqual(cardsBefore[0].querySelector(".card-play-btn").title, "Phát đúng đoạn này");
  assert.strictEqual(cardsBefore[1].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
  assert.strictEqual(cardsBefore[2].querySelector(".speaker-pill-text").textContent, "Đám đông");
  assert.strictEqual(byId.get("reader-blocker-bar").querySelector(".reader-blocker-btn").textContent, "Sửa người nói chương này");

  // Switch to English -> refreshes in place with 0 requests and exact scrollTop
  StudioI18n.setLocale("en");
  assert.strictEqual(readerRequests, 1, "Locale switch must NOT refetch reader pages");
  assert.strictEqual(readerScroll.scrollTop, 245, "Locale switch must NOT reset reader scrollTop");
  const cardsEn = byId.get("reader-cards").querySelectorAll(".reader-card");
  assert.strictEqual(cardsEn[0].querySelector(".speaker-pill-text").textContent, "Narrator");
  assert.strictEqual(cardsEn[0].querySelector(".card-play-btn").getAttribute("aria-label"), "Play line 1");
  assert.strictEqual(cardsEn[0].querySelector(".card-play-btn").title, "Play this segment");
  assert.strictEqual(cardsEn[1].querySelector(".card-play-btn").title, "Play chapter audio");
  // User character matching UI phrase MUST stay verbatim!
  assert.strictEqual(cardsEn[1].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
  assert.strictEqual(cardsEn[0].querySelector(".reader-card-text").textContent, "Chưa gán giọng là tên một kỹ thuật cổ trong truyện.");
  assert.strictEqual(cardsEn[1].querySelector(".reader-card-text").textContent, "Hoàn tất ✓ — câu thoại giữ nguyên văn.");
  assert.strictEqual(cardsEn[2].querySelector(".speaker-pill-text").textContent, "Crowd");
  assert.strictEqual(
    byId.get("reader-blocker-bar").querySelector(".reader-blocker-copy").textContent,
    "2 dialogue segments are assigned to SYS_NARRATOR.",
  );
  assert.strictEqual(
    byId.get("reader-blocker-bar").querySelector(".reader-blocker-btn").textContent,
    "Repair speakers for this chapter",
  );

  // Switch back to Vietnamese
  StudioI18n.setLocale("vi");
  assert.strictEqual(cardsEn[0].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
  assert.strictEqual(cardsEn[0].querySelector(".card-play-btn").getAttribute("aria-label"), "Phát câu 1");

  // Empty library view localizes live
  window.StoryAudiobookReader.renderEmptyLibrary(100);
  assert.strictEqual(byId.get("reader-empty").querySelector(".reader-empty-title").textContent, "Bắt đầu dự án sách nói đầu tiên");
  StudioI18n.setLocale("en");
  assert.strictEqual(byId.get("reader-empty").querySelector(".reader-empty-title").textContent, "Start your first audiobook project");
  assert.strictEqual(byId.get("reader-empty").querySelector(".reader-empty-action-btn").textContent, "+ New project");

  // === 2) player.js ===
  StudioI18n.setLocale("vi");
  let lastPlayerErr = "";
  let timelineFetches = 0;
  window.StoryAudiobookPlayer.init({
    apiRequest: async () => { timelineFetches += 1; return { peaks: [20, 40], cues: [], timing_available: false, duration_ms: 60000 }; },
    onError: (msg) => { lastPlayerErr = msg; },
  });
  const audioEl = byId.get("audio-player");
  assert.strictEqual(byId.get("play-pause-btn").getAttribute("aria-label"), "Phát");
  window.StoryAudiobookPlayer.loadTrack({
    kind: "chapter",
    key: "p1:1",
    projectId: "p1",
    chapterId: 1,
    title: "Chương 1: Người kể chuyện",
    audioUrl: "/api/projects/p1/chapters/1/audio",
    timelineUrl: "/api/projects/p1/chapters/1/timeline",
    audioRevision: "a1",
  }, { autoplay: true });
  audioEl.currentTime = 18.5;
  const loadsBefore = audioEl.loadCount;
  const playsBefore = audioEl.playCount;
  assert.strictEqual(byId.get("play-pause-btn").getAttribute("aria-label"), "Tạm dừng");

  StudioI18n.setLocale("en");
  assert.strictEqual(byId.get("play-pause-btn").getAttribute("aria-label"), "Pause");
  assert.strictEqual(byId.get("player-title").textContent, "Chương 1: Người kể chuyện", "User chapter title must stay verbatim");
  assert.strictEqual(audioEl.paused, false, "Locale switch must NOT pause playing audio");
  assert.strictEqual(audioEl.currentTime, 18.5, "Locale switch must NOT reset audio currentTime");
  assert.strictEqual(audioEl.loadCount, loadsBefore, "Locale switch must NOT reload audio");
  assert.strictEqual(audioEl.playCount, playsBefore, "Locale switch must NOT restart playback");
  assert.strictEqual(timelineFetches, 1, "Locale switch must NOT refetch timeline");

  audioEl.setAttribute("src", "/api/projects/p1/chapters/1/audio");
  audioEl.dispatch("error");
  assert.strictEqual(lastPlayerErr, "Could not play this MP3 file.");

  window.StoryAudiobookPlayer.clearTrack();
  assert.strictEqual(byId.get("player-title").textContent, "No chapter selected for playback");

  // === 3) phase-translation.js ===
  StudioI18n.setLocale("vi");
  let ptRequests = 0;
  const ptHost = byId.get("phase-translation-view");
  const ptDetail = { id: "p1", active_run_number: 1, selected_volume_id: 1, scope_revision: "s1" };
  const ptChapter = { id: 2, volume_id: 1, title: "Ch 2", included: true, translation_state: "partial", translated_count: 1, total_span_count: 95 };
  const ptApi = async (url) => {
    ptRequests += 1;
    const isPage2 = url.includes("offset=40");
    return {
      project_id: "p1",
      chapter_id: 2,
      active_run_number: 1,
      included: true,
      source_mode: "spans",
      analysis_complete: true,
      translation_state: "partial",
      source_language: "en",
      source_language_label: "Tiếng Anh",
      target_language: "vi",
      target_language_label: "Tiếng Việt",
      reader_revision: "cr1",
      offset: isPage2 ? 40 : 0,
      total_count: 95,
      translated_count: 41,
      stale_count: 1,
      rows: [
        {
          ordinal: isPage2 ? 40 : 0,
          span_id: 100,
          row_key: "span:100",
          role: "narrator",
          speaker_id: "SYS_NARRATOR",
          speaker_label: "Người kể chuyện",
          is_narrator: true,
          source_text: "Original English text stays verbatim.",
          translated_text: "Bản dịch tiếng Việt giữ nguyên văn.",
          translation_status: "translated",
        },
        {
          ordinal: isPage2 ? 41 : 1,
          span_id: 101,
          row_key: "span:101",
          role: "character:3",
          speaker_id: "char_3",
          speaker_label: "Người kể chuyện",
          is_narrator: false,
          source_text: "Stale source text.",
          translated_text: null,
          translation_status: "stale",
        },
      ],
    };
  };

  await window.StoryPhaseTranslation.sync({ host: ptHost, active: true, detail: ptDetail, chapter: ptChapter, apiRequest: ptApi });
  assert.strictEqual(ptRequests, 1);
  // Go to page 2
  const nextBtnVi = ptHost.querySelectorAll(".pt-btn").find((b) => b.dataset.ptAction === "next");
  nextBtnVi.dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(ptRequests, 2);
  assert.ok(ptHost.querySelector(".pt-pager-status").textContent.includes("Trang 2 / 3"));
  readerScroll.scrollTop = 310;

  // Switch to English -> stays on page 2, 0 requests, exact scrollTop, book text/langs preserved
  StudioI18n.setLocale("en");
  assert.strictEqual(ptRequests, 2, "Locale switch must NOT refetch Phase 2 comparison");
  assert.strictEqual(readerScroll.scrollTop, 310, "Locale switch must preserve scroll position");
  assert.strictEqual(ptHost.querySelector(".pt-pager-status").textContent, "Page 2 / 3 (41–42 / 95)");
  assert.strictEqual(ptHost.querySelector(".pt-meta").textContent, "Segments 41–42 / 95 · Translated 41/95 · 1 needs retranslation");
  const colTitles = ptHost.querySelectorAll(".pt-col-title").map((n) => n.textContent);
  const langTags = ptHost.querySelectorAll(".pt-lang-tag").map((n) => n.textContent);
  assert.deepStrictEqual(colTitles, ["Original", "Translation"]);
  assert.deepStrictEqual(langTags, ["English", "Vietnamese"]);
  const speakers = ptHost.querySelectorAll(".pt-row-speaker").map((n) => n.textContent);
  assert.deepStrictEqual(speakers, ["Narrator", "Người kể chuyện"]);
  assert.strictEqual(ptHost.querySelector(".pt-target").textContent, "Bản dịch tiếng Việt giữ nguyên văn.");
  assert.strictEqual(ptHost.querySelector(".pt-target").getAttribute("lang"), "vi");
  const placeholder = ptHost.querySelector(".pt-placeholder");
  assert.strictEqual(placeholder.textContent, "Needs retranslation");
  assert.strictEqual(placeholder.getAttribute("lang"), "en");

  // === 4) phase-voices.js ===
  StudioI18n.setLocale("vi");
  let pvPosts = 0;
  const pvHost = byId.get("phase-voices-view");
  const pvDetail = { id: "p1", active_run_number: 1, selected_volume_id: 1, volumes: [{ id: 1 }] };
  const pvVoices = {
    project_id: "p1",
    active_run_number: 1,
    selected_volume_id: 1,
    engine: "vieneu",
    tts_ready: true,
    catalog_loaded: true,
    voice_revision: "vr1",
    roles: [
      {
        role: "narrator",
        label: "Người kể chuyện",
        traits: "Trầm ấm",
        gender: "narrator",
        in_scope: true,
        assigned: true,
        voice_id: "vn_male_01",
        voice_label: "Giọng Nam Trầm",
        model_matches: true,
        valid_in_catalog: true,
        locked: true,
        preview_mode: "synthesize",
      },
      {
        role: "character:9",
        label: "Người kể chuyện",
        traits: "Nhân vật trùng tên vai hệ thống",
        gender: "female",
        in_scope: true,
        assigned: false,
        voice_id: "",
        voice_label: "",
        model_matches: false,
        valid_in_catalog: false,
        locked: false,
        preview_mode: "unavailable",
        preview_reason: "Vai này chưa được gán giọng đọc.",
      },
    ],
  };

  window.StoryPhaseVoices.sync({
    host: pvHost,
    active: true,
    detail: pvDetail,
    voices: pvVoices,
    openVoiceDialog: () => {},
    apiRequest: async () => {
      pvPosts += 1;
      return { audio_url: "/api/projects/p1/voices/preview/tok1", source: "synthesized" };
    },
  });

  // Expand narrator & start preview
  const cardsPv = pvHost.querySelectorAll(".pv-card");
  cardsPv[0].querySelector(".pv-avatar-btn").dispatch("click");
  cardsPv[0].querySelector(".pv-preview-btn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  assert.strictEqual(pvPosts, 1);
  assert.strictEqual(window.StoryPhaseVoices.getState().previewStatus, "playing");
  assert.strictEqual(window.StoryPhaseVoices.getState().expandedRole, "narrator");
  const avatarBefore = cardsPv[0].querySelector(".pv-avatar-host").children[0];

  // Switch locale to English while preview is playing!
  StudioI18n.setLocale("en");
  assert.strictEqual(pvPosts, 1, "Locale switch must NOT trigger new voice preview POST");
  assert.strictEqual(window.StoryPhaseVoices.getState().previewStatus, "playing", "Locale switch must NOT stop playing preview");
  assert.strictEqual(window.StoryPhaseVoices.getState().expandedRole, "narrator", "Locale switch must keep card expanded");
  assert.strictEqual(cardsPv[0].querySelector(".pv-avatar-host").children[0], avatarBefore, "Locale switch must NOT rebuild avatar SVG");

  assert.strictEqual(pvHost.querySelector(".pv-title").textContent, "Cast & Voices");
  assert.strictEqual(pvHost.querySelector(".pv-count-chip").textContent, "1/2 roles assigned");
  assert.strictEqual(pvHost.querySelector(".pv-engine-chip").textContent, "VieNeu");
  assert.strictEqual(cardsPv[0].querySelector(".pv-role-name").textContent, "Narrator");
  assert.strictEqual(cardsPv[0].querySelector(".pv-voice-pill").textContent, "Giọng Nam Trầm");
  assert.strictEqual(cardsPv[0].querySelector(".pv-role-traits").textContent, "Trầm ấm");
  assert.strictEqual(cardsPv[0].querySelector(".pv-chip-locked").textContent, "Keep on rerun");
  assert.strictEqual(cardsPv[0].querySelector(".pv-preview-btn").getAttribute("aria-label"), "Stop voice preview for Narrator");
  assert.strictEqual(cardsPv[0].querySelector(".pv-edit-btn").getAttribute("aria-label"), "Change voice for Narrator");
  assert.strictEqual(cardsPv[0].querySelector(".pv-role-note").textContent, "Playing local voice sample: Giọng Nam Trầm");

  // Character with role="character:9" named "Người kể chuyện" MUST stay verbatim!
  assert.strictEqual(cardsPv[1].querySelector(".pv-role-name").textContent, "Người kể chuyện");
  assert.strictEqual(cardsPv[1].querySelector(".pv-voice-pill").textContent, "No voice assigned");
  assert.strictEqual(cardsPv[1].querySelector(".pv-edit-btn").getAttribute("aria-label"), "Assign voice for Người kể chuyện");

  window.StoryPhaseVoices.stop();
})();
"""
    _run_node(
        script,
        [
            WEB_ASSETS_DIR / "i18n-reader.js",
            WEB_ASSETS_DIR / "reader.js",
            WEB_ASSETS_DIR / "player.js",
            WEB_ASSETS_DIR / "phase-translation.js",
            WEB_ASSETS_DIR / "phase-voices.js",
        ],
    )


def test_sakuga_shadow_adapters_localize_quietly_without_effects() -> None:
    script = r"""
const fs = require("fs");
const assert = require("assert");

class FakeNode {
  constructor(tag = "div") {
    this.tagName = String(tag).toUpperCase();
    this.nodeType = 1;
    this.isConnected = true;
    this.attributes = {};
    this.dataset = {};
    this.style = {
      setProperty(k, v) { this[k] = String(v); },
      removeProperty(k) { delete this[k]; },
    };
    this.children = [];
    this.listeners = {};
    this.textContent = "";
    this.classList = { add() {}, remove() {}, toggle() {}, contains() { return false; } };
    this.offsetLeft = 0;
    this.offsetWidth = 80;
    this.tabIndex = 0;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k); }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); }
  removeEventListener() {}
  dispatchEvent(ev) { (this.listeners[ev.type] || []).forEach((fn) => fn(ev)); return true; }
  getBoundingClientRect() { return { left: 0, top: 0, right: 200, bottom: 24, width: 200, height: 24 }; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  appendChild(c) { this.children.push(c); return c; }
  prepend(c) { this.children.unshift(c); return c; }
}

const definedElements = new Map();
const windowListeners = {};
let rafCalls = 0;
const catalog = {};
let locale = "vi";

const StudioI18n = {
  get locale() { return locale; },
  register(map) { Object.assign(catalog, map); },
  number(v) { return String(v); },
  t(source) {
    if (locale === "en" && typeof catalog[source] === "string") return catalog[source];
    return source;
  },
  setLocale(code) {
    locale = code === "en" ? "en" : "vi";
    (windowListeners["studio:localechange"] || []).forEach((fn) => fn({ detail: { locale } }));
  },
};

global.HTMLElement = FakeNode;
global.CustomEvent = class CustomEvent {
  constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
};
global.Path2D = class Path2D {};
global.ResizeObserver = class ResizeObserver { observe() {} disconnect() {} };
global.customElements = {
  define(tag, cls) { definedElements.set(tag, cls); },
  get(tag) { return definedElements.get(tag); },
};
global.window = {
  StudioI18n,
  innerWidth: 1280,
  innerHeight: 800,
  scrollX: 0,
  scrollY: 0,
  devicePixelRatio: 1,
  matchMedia: () => ({ matches: false, addEventListener() {} }),
  requestAnimationFrame: () => { rafCalls += 1; return rafCalls; },
  cancelAnimationFrame: () => {},
  addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
  removeEventListener() {},
};
global.document = {
  readyState: "complete",
  visibilityState: "visible",
  body: new FakeNode("body"),
  documentElement: new FakeNode("html"),
  addEventListener() {},
  createElement(tag) {
    const n = new FakeNode(tag);
    if (String(tag).toLowerCase() === "canvas") {
      n.getContext = () => ({
        setTransform() {}, clearRect() {}, translate() {}, save() {}, restore() {},
        beginPath() {}, rect() {}, clip() {}, moveTo() {}, lineTo() {}, stroke() {}, fill() {},
      });
    }
    return n;
  },
  querySelectorAll() { return []; },
};

const [i18nReaderPath, corePath, progressPath, toastPath, tabsPath] = process.argv.slice(1);
eval(fs.readFileSync(i18nReaderPath, "utf8"));
eval(fs.readFileSync(corePath, "utf8"));
eval(fs.readFileSync(progressPath, "utf8"));
eval(fs.readFileSync(toastPath, "utf8"));
eval(fs.readFileSync(tabsPath, "utf8"));

// 1) <sakuga-progress>: done-label observed & localized quietly on hydration and locale switch
const ProgressCls = definedElements.get("sakuga-progress");
assert.ok(ProgressCls.observedAttributes.includes("done-label"), "vendorProgressAdapter must observe done-label");
const prog = new ProgressCls();
prog.tagName = "SAKUGA-PROGRESS";
prog.setAttribute("label", "Tiến độ bước 1: Phân tích");
prog.setAttribute("done-label", "Hoàn tất ✓");
const progBox = new FakeNode("div");
const progBar = new FakeNode("div");
const progPct = new FakeNode("span");
prog.root = {
  innerHTML: "",
  querySelector: (s) => ({ ".prog": progBox, ".bar": progBar, ".pct": progPct }[s] || null),
  querySelectorAll: () => [],
};
let doneEvents = 0;
prog.addEventListener("sakuga:done", () => { doneEvents += 1; });
prog.connectedCallback();

// Hydrate quietly at 100% -> Vietnamese done label, 0 RAF, 0 sakuga:done
assert.strictEqual(window.SakugaFX.setProgressSnapshot(prog, 1), true);
assert.strictEqual(progPct.textContent, "Hoàn tất ✓");
assert.strictEqual(doneEvents, 0);
assert.strictEqual(rafCalls, 0);
assert.strictEqual(window.SakugaFX.activeFrames, 0);

// Switch to English -> shadow .pct updates quietly to "Done ✓" with 0 RAF and 0 sakuga:done
StudioI18n.setLocale("en");
assert.strictEqual(progPct.textContent, "Done ✓");
assert.strictEqual(doneEvents, 0, "Locale switch must NOT fire sakuga:done");
assert.strictEqual(rafCalls, 0, "Locale switch must NOT start RAF");
assert.strictEqual(window.SakugaFX.activeFrames, 0);

// Updating done-label attribute explicitly also updates shadow .pct quietly without overwriting aria-label
prog.setAttribute("done-label", "Complete ✓");
prog.attributeChangedCallback("done-label", "Hoàn tất ✓", "Complete ✓");
assert.strictEqual(progPct.textContent, "Complete ✓");
assert.notStrictEqual(progBox.getAttribute("aria-label"), "Complete ✓");
assert.strictEqual(doneEvents, 0);
assert.strictEqual(rafCalls, 0);

// Progress at 45% stays 45% cleanly
window.SakugaFX.setProgressSnapshot(prog, 0.45);
assert.strictEqual(progPct.textContent, "45%");
StudioI18n.setLocale("vi");
assert.strictEqual(progPct.textContent, "45%");
assert.strictEqual(rafCalls, 0);

// 2) <sakuga-toast>: shadow close button aria-label localized quietly
const ToastCls = definedElements.get("sakuga-toast");
const toast = new ToastCls();
toast.tagName = "SAKUGA-TOAST";
const toastEl = new FakeNode("div");
const msgEl = new FakeNode("span");
const closeBtn = new FakeNode("button");
closeBtn.setAttribute("aria-label", "Dismiss");
toast.root = {
  innerHTML: "",
  querySelector: (s) => ({ ".toast": toastEl, ".msg": msgEl, ".x": closeBtn }[s] || null),
  querySelectorAll: () => [],
};
toast.connectedCallback();
assert.strictEqual(closeBtn.getAttribute("aria-label"), "Đóng thông báo");
StudioI18n.setLocale("en");
assert.strictEqual(closeBtn.getAttribute("aria-label"), "Dismiss");
assert.strictEqual(rafCalls, 0);

// 3) <sakuga-tabs>: label attribute & light-DOM option updates mirror quietly into shadow DOM
const TabsCls = definedElements.get("sakuga-tabs");
assert.ok(TabsCls.observedAttributes.includes("label"), "vendorTabsAdapter must observe label");
const tabs = new TabsCls();
tabs.tagName = "SAKUGA-TABS";
tabs.setAttribute("label", "Tiến trình 5 bước");
const opt0 = new FakeNode("option"); opt0.value = "analyze"; opt0.textContent = "Phân tích";
const opt1 = new FakeNode("option"); opt1.value = "translate"; opt1.textContent = "Dịch";
tabs.querySelectorAll = (s) => (s === "option" ? [opt0, opt1] : []);
const tabList = new FakeNode("div");
const ind = new FakeNode("span");
const btn0 = new FakeNode("button"); btn0.dataset.value = "analyze"; btn0.textContent = "Phân tích";
const btn1 = new FakeNode("button"); btn1.dataset.value = "translate"; btn1.textContent = "Dịch";
tabs.root = {
  innerHTML: "",
  querySelector: (s) => ({ ".tabs": tabList, ".ind": ind }[s] || null),
  querySelectorAll: (s) => (s === "button[role=tab]" ? [btn0, btn1] : []),
};
let tabChangeEvents = 0;
tabs.addEventListener("change", () => { tabChangeEvents += 1; });
tabs.connectedCallback();
tabs.selected = 1;
assert.strictEqual(tabs.selected, 1);

opt0.textContent = "Analyze";
opt1.textContent = "Translate";
tabs.setAttribute("label", "5-step progress");
tabs.attributeChangedCallback("label", "Tiến trình 5 bước", "5-step progress");
StudioI18n.setLocale("en");
assert.strictEqual(tabList.getAttribute("aria-label"), "5-step progress");
assert.strictEqual(btn0.textContent, "Analyze");
assert.strictEqual(btn1.textContent, "Translate");
assert.strictEqual(tabs.selected, 1, "Updating tab labels must NOT reset selected tab");
assert.strictEqual(tabChangeEvents, 0, "Updating tab labels must NOT emit change event");
assert.strictEqual(rafCalls, 0, "Updating tab labels must NOT start RAF");
"""
    _run_node(
        script,
        [
            WEB_ASSETS_DIR / "i18n-reader.js",
            WEB_ASSETS_DIR / "components" / "sakuga-core.js",
            WEB_ASSETS_DIR / "progress.js",
            WEB_ASSETS_DIR / "toast.js",
            WEB_ASSETS_DIR / "tabs.js",
        ],
    )
