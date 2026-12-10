"""Focused catalog and real-Chromium/React tests for settings/install/aux i18n & live locale refresh."""

from __future__ import annotations

import json
from pathlib import Path
import textwrap

from _frontend_esm_support import (
    FRONTEND_SRC_DIR,
    check_frontend_files_syntax,
    run_frontend_esm,
)
from _studio_browser_harness import run_studio_browser_unit

_SETTINGS_AUX_MODULES = (
    "settings/settings.js",
    "settings/ttsInstall.js",
    "voices/voiceCatalog.js",
    "voices/voiceDialogs.js",
    "voices/omniVoices.js",
    "studio/runs.js",
    "studio/workspaceLoader.js",
    "studio/createStudioSession.js",
    "studio/events/settings.js",
)


def test_i18n_settings_catalog_integrity_and_coverage() -> None:
    features_dir = FRONTEND_SRC_DIR / "features"
    check_frontend_files_syntax(
        [
            FRONTEND_SRC_DIR / "i18n" / "index.jsx",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "settings.json",
            FRONTEND_SRC_DIR / "i18n" / "catalogs" / "shell.json",
            features_dir / "studio" / "constants.js",
            *(features_dir / rel for rel in _SETTINGS_AUX_MODULES),
        ]
    )

    script = textwrap.dedent(
        f"""
        import assert from "node:assert/strict";
        import fs from "node:fs";
        import path from "node:path";
        import {{
          SETTINGS_CATALOG,
          SHELL_CATALOG,
          createI18n,
        }} from "./frontend/src/i18n/index.jsx";

        const featuresDir = {json.dumps(str(features_dir))};
        const settingsAuxModules = {json.dumps(list(_SETTINGS_AUX_MODULES))};

        // 1. All built-in catalogs register cleanly with zero conflicting duplicate keys
        const i18n = createI18n({{
          window: null,
          document: null,
          storage: null,
          prepaint: false,
          exposeGlobal: false,
          console: {{ warn: () => {{}}, log: console.log, error: console.error }},
        }});
        assert.deepEqual(
          i18n.getConflicts(),
          [],
          `settings.json introduced conflicting duplicate keys: ${{JSON.stringify(i18n.getConflicts())}}`,
        );

        // 2. Verify placeholder parity for all string and plural entries in settings.json
        const phRe = /\\{{([a-zA-Z0-9_]+)\\}}/g;
        const phOf = (s) => [...new Set([...String(s).matchAll(phRe)].map((m) => m[1]))].sort().join(",");
        for (const [key, val] of Object.entries(SETTINGS_CATALOG)) {{
          const expected = phOf(key);
          if (typeof val === "string") {{
            assert.equal(phOf(val), expected, `Placeholder mismatch for "${{key}}" -> "${{val}}"`);
          }} else {{
            assert.equal(typeof val.one, "string", `Plural entry missing .one for "${{key}}"`);
            assert.equal(typeof val.other, "string", `Plural entry missing .other for "${{key}}"`);
            assert.equal(phOf(val.one), expected, `Placeholder mismatch in .one for "${{key}}"`);
            assert.equal(phOf(val.other), expected, `Placeholder mismatch in .other for "${{key}}"`);
          }}
        }}

        // 3. Verify 100% coverage of keys used across settings/install/voice/omni/runs modules
        const usedKeys = new Set();
        const tCallRe = /\\bt\\(\\s*(["'])((?:\\\\.|(?!\\1).)*)\\1/g;
        const i18nKeyRe = /i18nKey:\\s*(["'])((?:\\\\.|(?!\\1).)*)\\1/g;
        const savedKeyRe = /savedKey\\s*=[\\s\\S]*?;/g;
        const ttsPhaseLabelsRe = /TTS_INSTALL_PHASE_LABELS\\s*=\\s*\\{{([\\s\\S]*?)\\}};/g;

        for (const rel of [...settingsAuxModules, "studio/constants.js"]) {{
          const slice = fs.readFileSync(path.join(featuresDir, rel), "utf8");
          if (rel !== "studio/constants.js") {{
            for (const m of slice.matchAll(tCallRe)) {{
              usedKeys.add(m[2].replace(/\\\\"/g, '"').replace(/\\\\'/g, "'"));
            }}
            for (const m of slice.matchAll(i18nKeyRe)) {{
              usedKeys.add(m[2].replace(/\\\\"/g, '"').replace(/\\\\'/g, "'"));
            }}
            for (const m of slice.matchAll(savedKeyRe)) {{
              for (const sm of m[0].matchAll(/"([^"]+)"/g)) usedKeys.add(sm[1]);
            }}
          }}
          for (const m of slice.matchAll(ttsPhaseLabelsRe)) {{
            for (const sm of m[1].matchAll(/:\\s*"([^"]+)"/g)) usedKeys.add(sm[1]);
          }}
        }}
        assert.ok(usedKeys.size >= 100, `Expected comprehensive settings/aux key scan, got ${{usedKeys.size}}`);
        const missing = [...usedKeys].filter((k) => !(k in SETTINGS_CATALOG) && !(k in SHELL_CATALOG));
        assert.deepEqual(missing, [], `Missing keys in settings.json / shell.json: ${{JSON.stringify(missing)}}`);

        // 4. Verify pluralization in EN vs VI
        i18n.setLocale("en", {{ persist: false }});
        assert.equal(
          i18n.t("Đã nạp {{count}} giọng đọc cục bộ.", {{ count: 1 }}),
          "Loaded 1 local voice.",
        );
        assert.equal(
          i18n.t("Đã nạp {{count}} giọng đọc cục bộ.", {{ count: 4 }}),
          "Loaded 4 local voices.",
        );
        assert.equal(
          i18n.t(" · {{count}} yêu cầu thiếu số liệu", {{ count: 1 }}),
          " · 1 request missing usage data",
        );
        assert.equal(
          i18n.t(" · {{count}} yêu cầu thiếu số liệu", {{ count: 3 }}),
          " · 3 requests missing usage data",
        );
        assert.equal(
          i18n.t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {{count}} chương có vai này.", {{ count: 1 }}),
          "Switching to a new voice will mark 1 chapter using this role to regenerate its MP3.",
        );
        assert.equal(
          i18n.t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {{count}} chương có vai này.", {{ count: 2 }}),
          "Switching to a new voice will mark 2 chapters using this role to regenerate their MP3s.",
        );

        i18n.setLocale("vi", {{ persist: false }});
        assert.equal(
          i18n.t("Đã nạp {{count}} giọng đọc cục bộ.", {{ count: 1 }}),
          "Đã nạp 1 giọng đọc cục bộ.",
        );

        i18n.dispose();
        console.log("CATALOG_INTEGRITY_OK", usedKeys.size);
        """
    )
    res = run_frontend_esm(script, loader="js")
    assert "CATALOG_INTEGRITY_OK" in res.stdout


def test_aux_dialogs_settings_live_locale_refresh_and_async_races(tmp_path: Path) -> None:
    shared_setup_js = r"""
const { byId } = window.__studioTest;

const timers = new Map();
let nextTimerId = 1;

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
    const locale =
      headers instanceof Headers
        ? (headers.get("X-Studio-Locale") || "vi")
        : (headers["X-Studio-Locale"] || headers["x-studio-locale"] || "vi");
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
    else if (url.startsWith("/api/projects/book-1/runs")) {
      payload = {
        active_run_number: 2,
        runs: [
          { number: 1, main: true, active: false },
          { number: 2, main: false, active: true },
        ],
      };
    } else if (url.startsWith("/api/projects/book-1")) payload = detailFor(locale);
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

const backend = makeFixtureBackend();
const readerCalls = [];
const playerCalls = [];

window.fetch = backend.fetchImpl;
const readerSpy = {
  init: () => {},
  loadChapter: async (opts) => { readerCalls.push(["loadChapter", opts.chapter && opts.chapter.id]); },
  renderEmptyLibrary: (mb) => { readerCalls.push(["renderEmptyLibrary", mb]); },
  setActiveCue: () => {},
  setTimelineMeta: () => {},
  refreshLocale: () => { readerCalls.push(["refreshLocale"]); },
  getState: () => ({ chapterId: 10 }),
};
const playerSpy = {
  init: () => {},
  getState: () => ({ key: "", playing: false }),
  loadTrack: (opts) => { playerCalls.push(["loadTrack", opts]); },
  clearTrack: () => { playerCalls.push(["clearTrack"]); },
  releaseForProject: () => {},
  playSpan: () => {},
  refreshLocale: () => { playerCalls.push(["refreshLocale"]); },
};
const translationSpy = {
  sync: () => {},
  refreshLocale: () => {},
};
const voicesSpy = {
  sync: () => {},
  refreshLocale: () => {},
};

window.__auxMount = async function mountAux({ withI18n }) {
  const services = {
    reader: readerSpy,
    player: playerSpy,
    translation: translationSpy,
    voices: voicesSpy,
  };
  if (!withI18n) {
    services.i18n = null;
  }
  await window.__studioFixture.mountStudioFixture({
    services,
    exposeGlobals: true,
    applyI18nDocument: Boolean(withI18n),
    i18nOptions: withI18n
      ? { catalogs: ["shell", "workspace", "settings"], prepaint: false }
      : undefined,
    beforeStart: () => {
      const voiceSelect = byId("voice-dialog-select");
      if (voiceSelect && voiceSelect.tabIndex < 0) {
        voiceSelect.tabIndex = 0;
      }
      window.setTimeout = (fn) => {
        const id = nextTimerId++;
        timers.set(id, fn);
        return id;
      };
      window.clearTimeout = (id) => {
        timers.delete(id);
      };
    },
  });
};

window.__aux = { backend, readerCalls, playerCalls, timers };
"""

    standalone_vi_test_js = r"""
const { assert, flush, byId } = window.__studioTest;
const { backend } = window.__aux;

// 1. Standalone VI fallback without window.StudioI18n
await flush();
assert.equal(typeof window.StudioI18n, "undefined", "Standalone fallback case must run without StudioI18n");
const fbSidebarText = byId("sidebar-tts-install").textContent;
assert.ok(
  fbSidebarText.includes("1,20 GB"),
  `Expected 1,20 GB in sidebar fallback, got: "${fbSidebarText}", toast: "${byId("toast-banner").textContent}", calls: ${JSON.stringify(backend.calls)}`,
);
assert.ok(fbSidebarText.includes("Cài VieNeu"), `Expected Cài VieNeu in sidebar fallback, got: "${fbSidebarText}"`);
"""

    live_locale_and_races_test_js = r"""
const { assert, flush, byId, dispatch } = window.__studioTest;
const { backend, readerCalls, playerCalls } = window.__aux;

// 2. Full i18n live locale switching with open Settings, Voice, Consent, Uncertain dialogs
await flush();

assert.equal(window.StudioI18n.locale, "vi");
assert.ok(byId("sidebar-tts-install").textContent.includes("1,20 GB"));

// Open dedicated Settings page and enter unsaved inputs + password + focus
byId("open-setup-btn").click();
await flush();
assert.equal(byId("settings-page").hidden, false);
assert.equal(byId("studio").hidden, true);
assert.match(window.location.hash, /^#settings(?:\/(ai|tts|overview))?$/);
assert.equal(byId("settings-scope-project-label").textContent, "Dự án: Truyện Kiếm Hiệp");
assert.equal(byId("settings-api-key-state").textContent, "Đã lưu trong Credential Manager");
assert.equal(byId("usage-totals").textContent, "Vào: 1.200 · Ra: 350 · Tổng: 1.550 · 2 yêu cầu thiếu số liệu");

// Mutate unsaved form fields, password, engine, details & focus
byId("settings-bundle-folder").value = "D:\\CustomRuntime";
byId("settings-tts-engine").value = "kokoro";
dispatch(byId("settings-tts-engine"), "change");
byId("settings-tts-advanced").open = true;
// Switch to AI tab so #settings-panel-ai is visible and #settings-api-key can genuinely receive focus
byId("settings-tabs").value = "ai";
dispatch(byId("settings-tabs"), "change");
await flush();
byId("settings-base-url").value = "https://unsaved.local/v1";
dispatch(byId("settings-base-url"), "input");
byId("settings-api-key").value = "sk-unsaved-secret-123";
dispatch(byId("settings-api-key"), "input");
byId("settings-api-key").focus();
assert.equal(document.activeElement, byId("settings-api-key"), "Expected focus on settings-api-key before switch");

const callsBeforeSwitch = backend.calls.length;
readerCalls.length = 0;
playerCalls.length = 0;

// Switch vi -> en while Settings page is open
window.StudioI18n.setLocale("en");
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
assert.equal(byId("settings-page").hidden, false);
assert.equal(byId("studio").hidden, true);
assert.match(window.location.hash, /^#settings(?:\/(ai|tts|overview))?$/);
assert.equal(byId("settings-base-url").value, "https://unsaved.local/v1");
assert.equal(byId("settings-api-key").value, "sk-unsaved-secret-123");
assert.equal(byId("settings-bundle-folder").value, "D:\\CustomRuntime");
assert.equal(byId("settings-tts-engine").value, "kokoro");
assert.equal(byId("settings-tts-advanced").open, true);
assert.equal(document.activeElement, byId("settings-api-key"));
assert.equal(readerCalls.filter((c) => c[0] === "loadChapter").length, 0);
assert.equal(playerCalls.filter((c) => c[0] === "loadTrack" || c[0] === "clearTrack").length, 0);

// Localized Settings hints, badges, placeholder, guidance, usage totals, TTS install card
assert.equal(byId("settings-scope-project-label").textContent, "Project: Truyện Kiếm Hiệp");
assert.equal(byId("settings-api-key-state").textContent, "Saved in Credential Manager");
assert.equal(byId("settings-api-key").getAttribute("placeholder"), "Key saved — leave blank to keep current");
assert.equal(byId("settings-scope-hint").textContent, "This project uses its own AI configuration.");
assert.equal(byId("settings-tts-guidance").textContent, "Prepare Kokoro ONNX env.");
assert.equal(byId("usage-totals").textContent, "In: 1,200 · Out: 350 · Total: 1,550 · 2 requests missing usage data");
assert.ok(byId("sidebar-tts-install").textContent.includes("1.20 GB"));
assert.ok(byId("sidebar-tts-install").textContent.includes("Install VieNeu"));
assert.ok(byId("settings-tts-install").textContent.includes("Install Kokoro ONNX"));

// Close settings page, open Voice Assignment Dialog for Narrator (affected_chapter_count = 1)
byId("setup-close-btn").click();
await flush();
assert.equal(byId("settings-page").hidden, true);
assert.equal(byId("studio").hidden, false);
assert.equal(window.location.hash.startsWith("#settings"), false);
const narratorRowBtn = byId("voice-list").querySelector("button");
assert.ok(narratorRowBtn, "Expected sidebar voice action button");
narratorRowBtn.click();
await flush();
assert.equal(byId("voice-dialog").open, true);
assert.equal(byId("voice-dialog-title").textContent, "Change voice · Narrator");
assert.ok(byId("voice-dialog-impact").textContent.includes("1 chapter using this role"));

// Unsaved voice selection + lock toggle + focus preserved across en -> vi
byId("voice-dialog-select").value = "vn_female_2";
byId("voice-dialog-lock").checked = true;
byId("voice-dialog-select").focus();
assert.equal(document.activeElement, byId("voice-dialog-select"), "Expected focus on voice-dialog-select before switch");
const beforeVoiceSwitch = backend.calls.length;
window.StudioI18n.setLocale("vi");
await flush();
for (const c of backend.calls.slice(beforeVoiceSwitch)) {
  assert.equal(c.method, "GET", `Forbidden non-GET on voice dialog locale switch: ${JSON.stringify(c)}`);
}
assert.equal(byId("voice-dialog").open, true);
assert.equal(byId("voice-dialog-select").value, "vn_female_2");
assert.equal(byId("voice-dialog-lock").checked, true);
assert.equal(document.activeElement, byId("voice-dialog-select"));
assert.equal(byId("voice-dialog-title").textContent, "Đổi giọng · Người dẫn chuyện");
assert.ok(byId("voice-dialog-impact").textContent.includes("1 chương có vai này"));
byId("voice-dialog-cancel-btn").click();
await flush();
assert.equal(byId("voice-dialog").open, false);

// Open Consent dialog via startStudioRun (pre-consent, no POST) and switch vi -> en
window.StoryAudiobookStudio.startStudioRun({ mode: "single", phase: "translate", rerun: true });
await flush();
assert.equal(byId("consent-dialog").open, true);
assert.equal(byId("consent-run").textContent, "Phiên bản #2");
assert.equal(byId("consent-phase").textContent, "Chạy riêng bước: Dịch (chạy lại)");
assert.equal(byId("consent-data-notice").textContent, "Thông báo dữ liệu từ máy chủ VI.");

byId("consent-confirm-btn").focus();
assert.equal(document.activeElement, byId("consent-confirm-btn"), "Expected focus on consent-confirm-btn before switch");
const beforeConsentSwitch = backend.calls.length;
window.StudioI18n.setLocale("en");
await flush();
for (const c of backend.calls.slice(beforeConsentSwitch)) {
  assert.equal(c.method, "GET", `Forbidden non-GET on consent locale switch: ${JSON.stringify(c)}`);
}
assert.equal(byId("consent-dialog").open, true);
assert.equal(document.activeElement, byId("consent-confirm-btn"));
assert.equal(byId("consent-run").textContent, "Version #2");
assert.equal(byId("consent-phase").textContent, "Run single step: Translate (re-run)");
assert.equal(byId("consent-data-notice").textContent, "Server EN data notice.");
byId("consent-cancel-btn").click();
await flush();
assert.equal(byId("consent-dialog").open, false);

// Open Uncertain Retry dialog via skipPreConsent POST returning 409 uncertain_confirmation_required
await window.StoryAudiobookStudio.startStudioRun({ mode: "single", phase: "analyze", skipPreConsent: true });
await flush();
assert.equal(byId("uncertain-dialog").open, true);
assert.ok(byId("uncertain-target").textContent.includes("Project: Truyện Kiếm Hiệp"));
assert.ok(byId("uncertain-target").textContent.includes("Version #2"));
assert.ok(byId("uncertain-items-list").textContent.includes("Analyze · chapter (chapter #4)"));

window.StudioI18n.setLocale("vi");
await flush();
assert.equal(byId("uncertain-dialog").open, true);
assert.ok(byId("uncertain-target").textContent.includes("Dự án: Truyện Kiếm Hiệp"));
assert.ok(byId("uncertain-items-list").textContent.includes("Phân tích · chapter (chương #4)"));
byId("uncertain-cancel-btn").click();
await flush();
assert.equal(byId("uncertain-dialog").open, false);

// 3. Async switch race: vi -> en (slow) -> vi (fast); stale EN response MUST be discarded
byId("open-setup-btn").click();
await flush();
let releaseSlowEn;
const slowEnPromise = new Promise((resolve) => { releaseSlowEn = resolve; });
backend.setDelayGate({
  predicate: (_url, locale, method) => method === "GET" && locale === "en",
  promise: slowEnPromise,
});

window.StudioI18n.setLocale("en");
// Immediately switch back to VI before slow EN GETs settle
window.StudioI18n.setLocale("vi");
await flush();
assert.equal(byId("settings-tts-guidance").textContent, "Chuẩn bị môi trường Python VieNeu.");

// Now release stale EN responses and confirm VI state is NOT clobbered
releaseSlowEn();
backend.setDelayGate(null);
await flush();
assert.equal(window.StudioI18n.locale, "vi");
assert.equal(byId("settings-tts-guidance").textContent, "Chuẩn bị môi trường Python VieNeu.");
assert.equal(byId("settings-scope-project-label").textContent, "Dự án: Truyện Kiếm Hiệp");
assert.equal(byId("setup-summary").textContent, "Thiếu bộ giọng đọc cục bộ.");

// 4. Pending/installing TTS install progress preserved across locale switch (no clobber, no POST)
byId("setup-close-btn").click();
await flush();
assert.equal(byId("settings-page").hidden, true);
assert.equal(byId("studio").hidden, false);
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
window.StudioI18n.setLocale("en");
await flush();
const enCardText = byId("sidebar-tts-install").textContent;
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
window.StudioI18n.setLocale("vi");
await flush();
for (const c of backend.calls.slice(beforeReadySwitch)) {
  assert.equal(c.method, "GET", `Locale switch must never POST even if install just finished: ${JSON.stringify(c)}`);
}
const viCardText = byId("sidebar-tts-install").textContent;
assert.ok(viCardText.includes("Đang cài VieNeu…"), `Expected VI installing CTA preserved for poll, got: ${viCardText}`);

window.__studioFixture.disposeAll();
assert.equal(byId("toast-banner"), null, "Studio unmount after aux dialog/Settings toast reparenting must remove #toast-banner cleanly");
"""

    run_studio_browser_unit(
        session_label="web-i18n-settings-aux",
        tmp_path=tmp_path,
        cases=[
            {
                "name": "standalone-vi-fallback",
                "bodyMode": "index",
                "postReactSetupJs": shared_setup_js + "\nawait window.__auxMount({ withI18n: false });",
                "testJs": standalone_vi_test_js,
            },
            {
                "name": "live-locale-refresh-and-async-races",
                "bodyMode": "index",
                "postReactSetupJs": shared_setup_js + "\nawait window.__auxMount({ withI18n: true });",
                "testJs": live_locale_and_races_test_js,
            },
        ],
    )
