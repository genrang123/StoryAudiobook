"""Focused unit/Node-harness tests for Studio i18n across reader, player, Phase 2/3, and Sakuga shadow adapters."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from _frontend_esm_support import (
    FRONTEND_SRC_DIR,
    check_frontend_files_syntax,
    run_frontend_esm,
)
from _studio_browser_harness import run_studio_browser_unit
from _web_e2e_support import WEB_ASSETS_DIR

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


def test_vendored_sakuga_bytes_preserved() -> None:
    for name, expected in _VENDOR_SHA256.items():
        actual = hashlib.sha256((WEB_ASSETS_DIR / name).read_bytes()).hexdigest()
        assert actual == expected, f"Vendored asset {name} must stay unmodified"


def test_i18n_reader_catalog_and_standalone_fallback() -> None:
    check_frontend_files_syntax(
        [
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "reader.json",
            FRONTEND_SRC_DIR / "features" / "reader" / "i18n.js",
            FRONTEND_SRC_DIR / "features" / "reader" / "reader.jsx",
            FRONTEND_SRC_DIR / "features" / "reader" / "translation.jsx",
            FRONTEND_SRC_DIR / "features" / "player" / "player.jsx",
            FRONTEND_SRC_DIR / "features" / "voices" / "voices.jsx",
        ]
    )

    script = r"""
import assert from "node:assert/strict";
import { READER_CATALOG, createI18n, createStandaloneFallback } from "./frontend/src/i18n/index.jsx";
import { createI18nHelpers } from "./frontend/src/features/reader/i18n.js";

// 1) Standalone fallback without injected i18n service must be a safe VI no-op with interpolation
const soloHelpers = createI18nHelpers({});
assert.equal(soloHelpers.uiLocale(), "vi");
assert.equal(soloHelpers.t("Phát câu {n}", { n: 3 }), "Phát câu 3");
assert.equal(soloHelpers.formatCompareLanguageLabel("en"), "Tiếng Anh");
assert.equal(
  soloHelpers.formatCardSpeakerText({ role: "narrator", speaker_id: "SYS_NARRATOR", speaker_label: "Người kể chuyện", is_narrator: true }),
  "Người kể chuyện",
);
const soloI18n = createStandaloneFallback("vi");
assert.equal(soloI18n.t("Hoàn tất ✓"), "Hoàn tất ✓");

// 2) READER_CATALOG has clean Vietnamese -> English entries with exact placeholder parity & zero conflicts
assert.ok(READER_CATALOG && Object.keys(READER_CATALOG).length >= 50, "Expected populated reader.json catalog");

const phRe = /\{([a-zA-Z0-9_]+)\}/g;
const extractPlaceholders = (str) => {
  const out = new Set();
  for (const m of String(str).matchAll(phRe)) out.add(m[1]);
  return Array.from(out).sort();
};

for (const [msgid, value] of Object.entries(READER_CATALOG)) {
  assert.ok(typeof msgid === "string" && msgid.length > 0, "Empty msgid");
  const srcPh = extractPlaceholders(msgid);
  if (typeof value === "string") {
    assert.ok(value.trim().length > 0, `Empty translation for ${msgid}`);
    assert.deepEqual(extractPlaceholders(value), srcPh, `Placeholder mismatch for ${msgid}`);
  } else {
    assert.ok(value && typeof value === "object", `Invalid entry for ${msgid}`);
    assert.ok(typeof value.one === "string" && value.one.trim().length > 0, `Missing .one for ${msgid}`);
    assert.ok(typeof value.other === "string" && value.other.trim().length > 0, `Missing .other for ${msgid}`);
    assert.deepEqual(extractPlaceholders(value.one), srcPh, `Placeholder mismatch (.one) for ${msgid}`);
    assert.deepEqual(extractPlaceholders(value.other), srcPh, `Placeholder mismatch (.other) for ${msgid}`);
  }
}

const i18n = createI18n({
  window: null,
  document: null,
  storage: null,
  prepaint: false,
  exposeGlobal: false,
});
assert.deepEqual(i18n.getConflicts(), [], "Built-in catalogs must have zero conflicts with reader.json");
i18n.dispose();
console.log("READER_CATALOG_OK", Object.keys(READER_CATALOG).length);
"""
    proc = run_frontend_esm(script, loader="js")
    assert "READER_CATALOG_OK" in proc.stdout


def test_reader_player_phase2_phase3_i18n_and_locale_invariance(tmp_path: Path) -> None:
    body_html = """
<section id="reader-scroll" style="height:220px;overflow:auto;">
  <section id="phase-translation-view"></section>
  <section id="phase-voices-view"></section>
  <div id="reader-blocker-bar"></div>
  <div id="reader-empty"></div>
  <div id="reader-spacer-top"></div>
  <div id="reader-cards"></div>
  <div id="reader-spacer-bottom" style="height:1200px;"></div>
</section>
<div id="listening-dock-host"></div>
"""
    post_setup_js = r"""
window.__studioTest.stubAllAudio();
window.__readerFixture = window.__studioFixture.mountFeatureFixture({
  features: ["i18n", "reader", "player", "translation", "voices"],
  i18nOptions: { catalogs: ["reader"], prepaint: false },
  exposeGlobals: true,
});
"""
    test_js = r"""
const { assert, flush, byId, dispatch } = window.__studioTest;
const StudioI18n = window.StudioI18n;
const readerScroll = byId("reader-scroll");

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
await flush();
assert.strictEqual(readerRequests, 1);
byId("reader-spacer-bottom").style.height = "1200px";
readerScroll.scrollTop = 245;

const cardsBefore = Array.from(byId("reader-cards").querySelectorAll(".reader-card"));
assert.strictEqual(cardsBefore[0].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
assert.strictEqual(cardsBefore[0].querySelector(".card-play-btn").getAttribute("aria-label"), "Phát câu 1");
assert.strictEqual(cardsBefore[0].querySelector(".card-play-btn").title, "Phát đúng đoạn này");
assert.strictEqual(cardsBefore[1].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
assert.strictEqual(cardsBefore[2].querySelector(".speaker-pill-text").textContent, "Đám đông");
assert.strictEqual(byId("reader-blocker-bar").querySelector(".reader-blocker-btn").textContent, "Sửa người nói chương này");

// Switch to English -> refreshes in place with 0 requests and exact scrollTop
StudioI18n.setLocale("en");
await flush();
assert.strictEqual(readerRequests, 1, "Locale switch must NOT refetch reader pages");
assert.strictEqual(readerScroll.scrollTop, 245, "Locale switch must NOT reset reader scrollTop");
const cardsEn = Array.from(byId("reader-cards").querySelectorAll(".reader-card"));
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
  byId("reader-blocker-bar").querySelector(".reader-blocker-copy").textContent,
  "2 dialogue segments are assigned to SYS_NARRATOR.",
);
assert.strictEqual(
  byId("reader-blocker-bar").querySelector(".reader-blocker-btn").textContent,
  "Repair speakers for this chapter",
);

// Switch back to Vietnamese
StudioI18n.setLocale("vi");
await flush();
const cardsViBack = Array.from(byId("reader-cards").querySelectorAll(".reader-card"));
assert.strictEqual(cardsViBack[0].querySelector(".speaker-pill-text").textContent, "Người kể chuyện");
assert.strictEqual(cardsViBack[0].querySelector(".card-play-btn").getAttribute("aria-label"), "Phát câu 1");

// Empty library view localizes live
window.StoryAudiobookReader.renderEmptyLibrary(100);
await flush();
assert.strictEqual(byId("reader-empty").querySelector(".reader-empty-title").textContent, "Bắt đầu dự án sách nói đầu tiên");
StudioI18n.setLocale("en");
await flush();
assert.strictEqual(byId("reader-empty").querySelector(".reader-empty-title").textContent, "Start your first audiobook project");
assert.strictEqual(byId("reader-empty").querySelector(".reader-empty-action-btn").textContent, "+ New project");

// === 2) player.js (real React <ListeningDock /> bound via PlayerFeatureContext) ===
StudioI18n.setLocale("vi");
await flush();
let lastPlayerErr = "";
let timelineFetches = 0;
assert.strictEqual(document.querySelectorAll("#listening-dock").length, 1, "Isolated fixture must mount exactly one real #listening-dock");
assert.strictEqual(byId("listening-dock").hidden, true, "Idle ListeningDock must start hidden");
assert.strictEqual(document.body.classList.contains("has-listening-dock"), false, "Idle ListeningDock must not set body.has-listening-dock");
assert.strictEqual(byId("play-pause-btn").disabled, true, "Idle play/pause button must be disabled");
window.StoryAudiobookPlayer.init({
  apiRequest: async () => { timelineFetches += 1; return { peaks: [20, 40], cues: [], timing_available: false, duration_ms: 60000 }; },
  onError: (msg) => { lastPlayerErr = msg; },
});
const audioEl = byId("audio-player");
assert.strictEqual(byId("play-pause-btn").getAttribute("aria-label"), "Phát");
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
await flush();
assert.strictEqual(byId("listening-dock").hidden, false, "Loaded track must reveal real #listening-dock");
assert.strictEqual(document.body.classList.contains("has-listening-dock"), true, "Loaded track must toggle body.has-listening-dock");
assert.strictEqual(byId("play-pause-btn").disabled, false, "Loaded track must enable play/pause button");
audioEl.currentTime = 18.5;
const loadsBefore = audioEl.loadCount;
const playsBefore = audioEl.playCount;
assert.strictEqual(byId("play-pause-btn").getAttribute("aria-label"), "Tạm dừng");

StudioI18n.setLocale("en");
await flush();
assert.strictEqual(byId("play-pause-btn").getAttribute("aria-label"), "Pause");
assert.strictEqual(byId("player-title").textContent, "Chương 1: Người kể chuyện", "User chapter title must stay verbatim");
assert.strictEqual(audioEl.paused, false, "Locale switch must NOT pause playing audio");
assert.strictEqual(audioEl.currentTime, 18.5, "Locale switch must NOT reset audio currentTime");
assert.strictEqual(audioEl.loadCount, loadsBefore, "Locale switch must NOT reload audio");
assert.strictEqual(audioEl.playCount, playsBefore, "Locale switch must NOT restart playback");
assert.strictEqual(timelineFetches, 1, "Locale switch must NOT refetch timeline");

// Real <ListeningDock /> controls: volume popover open/Escape focus restore & speed/auto-scroll selects
const volToggleBtn = byId("volume-toggle-btn");
const volPopover = byId("volume-popover");
assert.strictEqual(volPopover.hidden, true);
assert.strictEqual(volToggleBtn.getAttribute("aria-expanded"), "false");
volToggleBtn.click();
await flush();
assert.strictEqual(volPopover.hidden, false, "Clicking volume toggle must open #volume-popover");
assert.strictEqual(volToggleBtn.getAttribute("aria-expanded"), "true");
volPopover.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
await flush();
assert.strictEqual(volPopover.hidden, true, "Escape must close #volume-popover");
assert.strictEqual(volToggleBtn.getAttribute("aria-expanded"), "false");
assert.strictEqual(document.activeElement, volToggleBtn, "Escape on #volume-popover must restore focus to #volume-toggle-btn");

const speedSel = byId("playback-speed-select");
speedSel.value = "1.5";
dispatch(speedSel, "change");
assert.strictEqual(window.StoryAudiobookPlayer.getState().playbackRate, 1.5);
assert.strictEqual(audioEl.playbackRate, 1.5);

const autoScrollSel = byId("auto-scroll-select");
autoScrollSel.value = "off";
dispatch(autoScrollSel, "change");
assert.strictEqual(window.StoryAudiobookPlayer.getState().autoScroll, false);

audioEl.setAttribute("src", "/api/projects/p1/chapters/1/audio");
dispatch(audioEl, "error");
assert.strictEqual(lastPlayerErr, "Could not play this MP3 file.");

window.StoryAudiobookPlayer.clearTrack();
assert.strictEqual(byId("player-title").textContent, "No chapter selected for playback");
assert.strictEqual(byId("listening-dock").hidden, true, "clearTrack must hide #listening-dock");
assert.strictEqual(document.body.classList.contains("has-listening-dock"), false, "clearTrack must remove body.has-listening-dock");

// === 3) phase-translation.js ===
StudioI18n.setLocale("vi");
await flush();
let ptRequests = 0;
const ptHost = byId("phase-translation-view");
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
await flush();
assert.strictEqual(ptRequests, 1);
// Go to page 2
const nextBtnVi = ptHost.querySelector('.pt-btn[data-pt-action="next"]');
assert.ok(nextBtnVi, "Expected Next page button");
nextBtnVi.click();
await flush(8);
assert.strictEqual(ptRequests, 2);
assert.ok(ptHost.querySelector(".pt-pager-status").textContent.includes("Trang 2 / 3"));
byId("reader-spacer-bottom").style.height = "1200px";
readerScroll.scrollTop = 310;

// Switch to English -> stays on page 2, 0 requests, exact scrollTop, book text/langs preserved
StudioI18n.setLocale("en");
await flush();
assert.strictEqual(ptRequests, 2, "Locale switch must NOT refetch Phase 2 comparison");
assert.strictEqual(readerScroll.scrollTop, 310, "Locale switch must preserve scroll position");
assert.strictEqual(ptHost.querySelector(".pt-pager-status").textContent, "Page 2 / 3 (41–42 / 95)");
assert.strictEqual(ptHost.querySelector(".pt-meta").textContent, "Segments 41–42 / 95 · Translated 41/95 · 1 needs retranslation");
const colTitles = Array.from(ptHost.querySelectorAll(".pt-col-title")).map((n) => n.textContent);
const langTags = Array.from(ptHost.querySelectorAll(".pt-lang-tag")).map((n) => n.textContent);
assert.deepStrictEqual(colTitles, ["Original", "Translation"]);
assert.deepStrictEqual(langTags, ["English", "Vietnamese"]);
const speakers = Array.from(ptHost.querySelectorAll(".pt-row-speaker")).map((n) => n.textContent);
assert.deepStrictEqual(speakers, ["Narrator", "Người kể chuyện"]);
assert.strictEqual(ptHost.querySelector(".pt-target").textContent, "Bản dịch tiếng Việt giữ nguyên văn.");
assert.strictEqual(ptHost.querySelector(".pt-target").getAttribute("lang"), "vi");
const placeholder = ptHost.querySelector(".pt-placeholder");
assert.strictEqual(placeholder.textContent, "Needs retranslation");
assert.strictEqual(placeholder.getAttribute("lang"), "en");

// === 4) phase-voices.js ===
StudioI18n.setLocale("vi");
await flush();
let pvPosts = 0;
const pvHost = byId("phase-voices-view");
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
await flush();

// Expand narrator & start preview
let cardsPv = Array.from(pvHost.querySelectorAll(".pv-card"));
cardsPv[0].querySelector(".pv-avatar-btn").click();
await flush();
cardsPv = Array.from(pvHost.querySelectorAll(".pv-card"));
cardsPv[0].querySelector(".pv-preview-btn").click();
await flush(8);
assert.strictEqual(pvPosts, 1);
assert.strictEqual(window.StoryPhaseVoices.getState().previewStatus, "playing");
assert.strictEqual(window.StoryPhaseVoices.getState().expandedRole, "narrator");
const avatarBefore = pvHost.querySelectorAll(".pv-card")[0].querySelector(".pv-avatar-host").firstElementChild;
assert.ok(avatarBefore, "Expected avatar SVG element inside .pv-avatar-host");

// Switch locale to English while preview is playing!
StudioI18n.setLocale("en");
await flush();
assert.strictEqual(pvPosts, 1, "Locale switch must NOT trigger new voice preview POST");
assert.strictEqual(window.StoryPhaseVoices.getState().previewStatus, "playing", "Locale switch must NOT stop playing preview");
assert.strictEqual(window.StoryPhaseVoices.getState().expandedRole, "narrator", "Locale switch must keep card expanded");
cardsPv = Array.from(pvHost.querySelectorAll(".pv-card"));
assert.strictEqual(cardsPv[0].querySelector(".pv-avatar-host").firstElementChild, avatarBefore, "Locale switch must NOT rebuild avatar SVG");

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
window.__readerFixture.dispose();
assert.strictEqual(byId("listening-dock"), null, "Disposing isolated fixture must unmount #listening-dock");
assert.strictEqual(document.body.classList.contains("has-listening-dock"), false, "Disposing isolated fixture must clear body.has-listening-dock");
"""
    run_studio_browser_unit(
        session_label="studio-i18n-reader-unit",
        tmp_path=tmp_path,
        cases=[
            {
                "name": "reader-player-phase2-phase3-i18n",
                "bodyMode": "custom",
                "bodyHtml": body_html,
                "postReactSetupJs": post_setup_js,
                "testJs": test_js,
            }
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

const [readerCatalogPath, corePath, progressPath, toastPath, tabsPath] = process.argv.slice(1);
StudioI18n.register(JSON.parse(fs.readFileSync(readerCatalogPath, "utf8")));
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
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "reader.json",
            WEB_ASSETS_DIR / "components" / "sakuga-core.js",
            WEB_ASSETS_DIR / "progress.js",
            WEB_ASSETS_DIR / "toast.js",
            WEB_ASSETS_DIR / "tabs.js",
        ],
    )


def test_avatar_svg_react_dom_parity_and_first_party_views(tmp_path: Path) -> None:
    check_frontend_files_syntax(
        [
            FRONTEND_SRC_DIR / "features" / "reader" / "avatars.js",
            FRONTEND_SRC_DIR / "features" / "studio" / "components" / "WorkspaceSidebar.jsx",
            FRONTEND_SRC_DIR / "features" / "voices" / "components" / "DialogVoice.jsx",
            FRONTEND_SRC_DIR / "features" / "voices" / "components" / "VoicesRoleCard.jsx",
            FRONTEND_SRC_DIR / "features" / "voices" / "components" / "VoicesView.jsx",
            FRONTEND_SRC_DIR / "features" / "studio" / "components" / "OutputPane.jsx",
            FRONTEND_SRC_DIR / "features" / "studio" / "presentation" / "store.js",
            FRONTEND_SRC_DIR / "features" / "studio" / "presentation" / "viewModels.js",
            FRONTEND_SRC_DIR / "features" / "studio" / "output.js",
            FRONTEND_SRC_DIR / "features" / "voices" / "voiceDialogs.js",
            FRONTEND_SRC_DIR / "features" / "voices" / "voices.jsx",
            FRONTEND_SRC_DIR / "features" / "voices" / "voicesModel.js",
        ]
    )

    body_html = """
<div id="parity-react-host"></div>
<ul id="sidebar-host"></ul>
<div id="dialog-host" class="voice-dialog-role-info"></div>
<ul id="pv-card-host"></ul>
"""

    test_js = r"""
const { assert, flush } = window.__studioTest;
const {
  React,
  views,
  AvatarSvg,
  createAvatarSvg,
  initialsFor,
  createMountedPresentation,
} = window.__studioFixture;

// Ensure first-party UI views do NOT depend on window.StoryAudiobookAvatars
delete window.StoryAudiobookAvatars;
assert.strictEqual(window.StoryAudiobookAvatars, undefined);
assert.strictEqual(typeof AvatarSvg, "function", "AvatarSvg must be a React function component");
assert.strictEqual(typeof createAvatarSvg, "function", "createAvatarSvg DOM adapter must be preserved");
assert.strictEqual(initialsFor("Nguyễn An"), "NA");
assert.strictEqual(initialsFor("Lan"), "LA");
assert.strictEqual(initialsFor(""), "?");

const presentation = createMountedPresentation({ label: "avatar-parity" });

function serializeSvgTree(wrapEl) {
  assert.ok(wrapEl, "Avatar wrapper missing");
  assert.strictEqual(wrapEl.tagName, "SPAN");
  assert.strictEqual(wrapEl.className, "avatar-circle");
  const svg = wrapEl.firstElementChild;
  assert.ok(svg, "Expected <svg> inside .avatar-circle");
  assert.strictEqual(svg.tagName.toLowerCase(), "svg");
  assert.strictEqual(svg.namespaceURI, "http://www.w3.org/2000/svg");
  assert.strictEqual(wrapEl.children.length, 1);

  const attrsOf = (el) =>
    Array.from(el.attributes)
      .map((a) => [a.name, a.value])
      .sort((a, b) => a[0].localeCompare(b[0]));

  return {
    svgAttrs: attrsOf(svg),
    children: Array.from(svg.children).map((child) => ({
      tag: child.tagName.toLowerCase(),
      ns: child.namespaceURI,
      attrs: attrsOf(child),
    })),
  };
}

const reactHost = document.getElementById("parity-react-host");

// 1) Rendered DOM parity check for narrator, female, and male across sizes 32, 36, 42
const parityCases = [
  { label: "narrator-vi-32", name: "Người kể chuyện", gender: "narrator", size: 32, role: "narrator", expectedShapes: 17 },
  { label: "narrator-en-36", name: "Narrator", gender: "narrator", size: 36, role: "narrator", expectedShapes: 17 },
  { label: "narrator-42", name: "Người kể chuyện", gender: "narrator", size: 42, role: "narrator", expectedShapes: 17 },
  { label: "female-32", name: "Lan", gender: "female", size: 32, role: "character:1", expectedShapes: 20 },
  { label: "female-36", name: "Lan", gender: "female", size: 36, role: "character:1", expectedShapes: 20 },
  { label: "female-42", name: "Lan", gender: "female", size: 42, role: "character:1", expectedShapes: 20 },
  { label: "male-32", name: "Hùng", gender: "male", size: 32, role: "character:2", expectedShapes: 17 },
  { label: "male-36", name: "Hùng", gender: "male", size: 36, role: "character:2", expectedShapes: 17 },
  { label: "male-42", name: "Hùng", gender: "male", size: 42, role: "character:2", expectedShapes: 17 },
];

for (const tc of parityCases) {
  presentation.render(
    reactHost,
    React.createElement(AvatarSvg, {
      name: tc.name,
      gender: tc.gender,
      size: tc.size,
      role: tc.role,
    }),
  );
  await flush();
  const reactWrap = reactHost.firstElementChild;
  const domWrap = createAvatarSvg(tc.name, tc.gender, tc.size, tc.role);

  const reactTree = serializeSvgTree(reactWrap);
  const domTree = serializeSvgTree(domWrap);
  assert.strictEqual(
    reactTree.children.length,
    tc.expectedShapes,
    `Unexpected SVG shape count for ${tc.label}`,
  );
  assert.deepStrictEqual(
    reactTree,
    domTree,
    `React AvatarSvg and DOM createAvatarSvg must render identical SVG DOM for ${tc.label}`,
  );
}

// Narrator seed stays invariant across vi/en labels when role="narrator"
const narratorVi = serializeSvgTree(createAvatarSvg("Người kể chuyện", "narrator", 36, "narrator"));
const narratorEn = serializeSvgTree(createAvatarSvg("Narrator", "narrator", 36, "narrator"));
assert.deepStrictEqual(narratorVi, narratorEn, "Narrator SVG must match across localized labels");

// 2) First-party views render React AvatarSvg with exact wrapper shapes/classes and NO createAvatarSvg/avatars props
const sidebarHost = document.getElementById("sidebar-host");
presentation.render(
  sidebarHost,
  React.createElement(views.WorkspaceSidebarVoicesList, {
    rows: [
      {
        role: "narrator",
        roleLabel: "Người kể chuyện",
        avatarGender: "narrator",
        voiceText: "Giọng Nam Trầm",
        voiceTone: "assigned",
        assignedValid: true,
        traitsText: "Trầm ấm",
        actionLabel: "Đổi giọng",
        actionAria: "Đổi giọng cho Người kể chuyện",
        rawItem: { role: "narrator" },
      },
      {
        role: "character:1",
        roleLabel: "Lan",
        avatarGender: "female",
        voiceText: "Chưa gán giọng",
        voiceTone: "unassigned",
        assignedValid: false,
        traitsText: "Nữ · Nhẹ nhàng",
        actionLabel: "Gán giọng",
        actionAria: "Gán giọng cho Lan",
        rawItem: { role: "character:1" },
      },
      {
        role: "character:2",
        roleLabel: "Hùng",
        avatarGender: "male",
        voiceText: "Giọng Nam",
        voiceTone: "assigned",
        assignedValid: true,
        traitsText: "Nam",
        actionLabel: "Đổi giọng",
        actionAria: "Đổi giọng cho Hùng",
        rawItem: { role: "character:2" },
      },
    ],
    onOpenVoiceDialog: () => {},
  }),
);
await flush();

const sidebarRows = Array.from(sidebarHost.querySelectorAll("li.voice-row"));
assert.strictEqual(sidebarRows.length, 3);
assert.deepStrictEqual(
  serializeSvgTree(sidebarRows[0].firstElementChild),
  serializeSvgTree(createAvatarSvg("Người kể chuyện", "narrator", 32, "narrator")),
);
assert.deepStrictEqual(
  serializeSvgTree(sidebarRows[1].firstElementChild),
  serializeSvgTree(createAvatarSvg("Lan", "female", 32, "character:1")),
);
assert.deepStrictEqual(
  serializeSvgTree(sidebarRows[2].firstElementChild),
  serializeSvgTree(createAvatarSvg("Hùng", "male", 32, "character:2")),
);
assert.strictEqual(sidebarRows[0].querySelector(".voice-name").getAttribute("title"), "Người kể chuyện");

const dialogHost = document.getElementById("dialog-host");
presentation.render(
  dialogHost,
  React.createElement(views.DialogVoiceRoleInfo, {
    roleLabel: "Lan",
    roleKey: "character:1",
    avatarGender: "female",
    voiceText: "Giọng Nữ",
    voiceTone: "assigned",
    traitsText: "Nữ · Nhẹ nhàng",
  }),
);
await flush();
const dialogSlot = dialogHost.querySelector(".voice-dialog-avatar-slot");
assert.ok(dialogSlot, "DialogVoiceRoleInfo must keep .voice-dialog-avatar-slot wrapper");
assert.strictEqual(dialogSlot.style.display, "contents");
assert.deepStrictEqual(
  serializeSvgTree(dialogSlot.firstElementChild),
  serializeSvgTree(createAvatarSvg("Lan", "female", 36, "character:1")),
);

const pvCardHost = document.getElementById("pv-card-host");
presentation.render(
  pvCardHost,
  React.createElement(views.VoicesRoleCard, {
    roleKey: "character:2",
    rawRoleLabel: "Hùng",
    roleLabel: "Hùng",
    avatarGender: "male",
    drawerId: "pv-drawer-character_2",
    isExpanded: false,
    isLoading: false,
    isPlaying: false,
    avatarAriaLabel: "Mở Nghe thử và đổi giọng cho Hùng",
    avatarTitle: "Chọn để nghe thử hoặc đổi giọng cho Hùng",
    narratorBadge: "",
    lockedBadge: "",
    lockedBadgeTitle: "",
    rightsBadge: null,
    voiceText: "Giọng Nam",
    voiceTone: "assigned",
    traitsText: "Mạnh mẽ",
    previewDisabled: false,
    previewBtnLabel: "Nghe thử",
    previewAriaLabel: "Nghe thử giọng của Hùng",
    editDisabled: false,
    editBtnLabel: "Đổi giọng",
    editAriaLabel: "Đổi giọng cho Hùng",
    noteText: "",
    noteTone: "",
    noteRole: "",
    onToggleExpand: () => {},
    onCollapseRole: () => {},
    onPreviewClick: () => {},
    onEditClick: () => {},
    onRegisterCardRefs: () => {},
  }),
);
await flush();
const pvAvatarHost = pvCardHost.querySelector(".pv-avatar-host");
assert.ok(pvAvatarHost, "VoicesRoleCard must keep .pv-avatar-host wrapper");
assert.deepStrictEqual(
  serializeSvgTree(pvAvatarHost.firstElementChild),
  serializeSvgTree(createAvatarSvg("Hùng", "male", 42, "character:2")),
);
assert.strictEqual(
  pvCardHost.querySelector(".pv-avatar-btn").getAttribute("title"),
  "Chọn để nghe thử hoặc đổi giọng cho Hùng",
);

presentation.dispose();
"""

    run_studio_browser_unit(
        session_label="avatar-parity-unit",
        tmp_path=tmp_path,
        cases=[
            {
                "name": "avatar-svg-dom-parity",
                "bodyMode": "custom",
                "bodyHtml": body_html,
                "testJs": test_js,
            }
        ],
    )
