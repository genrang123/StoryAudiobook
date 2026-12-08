// Real Chromium/Edge CDP end-to-end regression suite for Vietnamese/English Studio UI localization.
// Covers:
// 1. Blocked localStorage resilience (boots cleanly in default vi, switches to en in-memory, 0 errors).
// 2. Empty library + invalid/outdated localStorage fallback -> safe vi default, VI<->EN empty states,
//    Settings tabs, explicit X-Studio-Locale header, reload persistence, no reload/mutation on switch.
// 3. Working multi-project, multi-volume, multi-chapter Studio with distinctive authored Vietnamese data
//    (title & character literally "Đang chạy", chapter titles "Chương Đang chạy — Mở đầu" & "Đã hoàn tất ở Bến Sông"):
//    - Unsaved Settings drafts, AI scope radio, TTS engine/device, focus & open dialog survive switch.
//    - Selected project, volume, chapter, phase tab survive switch; 0 POST/PATCH/DELETE/AI/install/download on switch.
//    - Authored Vietnamese data is preserved verbatim while system UI chrome, ARIA labels, and dynamic dialogs
//      (Project Context Menu, Rename Dialog + validation, Chapter Skip/Restore, Voice Selection Dialog, TTS Installer)
//      localize cleanly between Vietnamese and English.
//    - Reload persistence (document.documentElement.lang + localStorage story_audiobook_ui_locale + X-Studio-Locale).
//    - Responsive 0px horizontal overflow in English across Desktop (1440px), Phone (390px), and Compact Phone (320px).
//    - Switch back EN -> VI cleanly without reload and restore Vietnamese labels; 0 console/CSP/runtime errors.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);

const LOCALE_STORAGE_KEY = "story_audiobook_ui_locale";
const VI_DIACRITIC_RE =
  /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;
const BROKEN_I18N_TOKEN_RE =
  /(\{\{[^}]+\}\}|\{[a-zA-Z0-9_]+\}|\bundefined\b|\bNaN\b|^[a-z0-9_]+(\.[a-z0-9_]+){2,}$)/;

function stripAuthoredStrings(text, allowAuthored = []) {
  let out = String(text || "");
  const sorted = [...allowAuthored].filter(Boolean).sort((a, b) => b.length - a.length);
  for (const snippet of sorted) {
    out = out.split(snippet).join(" ");
  }
  return out;
}

function hasVietnameseDiacritics(text) {
  return VI_DIACRITIC_RE.test(String(text || ""));
}

function assertPlausibleEnglish(text, label, { viBaseline = null, allowAuthored = [] } = {}) {
  const raw = String(text || "").trim();
  assert.ok(raw.length > 0, `[${label}] Expected non-empty English label, got empty string`);
  const cleaned = stripAuthoredStrings(raw, allowAuthored).trim();
  assert.equal(
    BROKEN_I18N_TOKEN_RE.test(cleaned),
    false,
    `[${label}] Rendered text looks like an uninterpolated/broken i18n key: ${JSON.stringify(raw)}`,
  );
  assert.ok(
    /[A-Za-z]{2,}/.test(cleaned),
    `[${label}] Expected plausible English words, got: ${JSON.stringify(raw)}`,
  );
  assert.equal(
    hasVietnameseDiacritics(cleaned),
    false,
    `[${label}] Expected English UI copy without leftover Vietnamese diacritics (excluding authored data), got: ${JSON.stringify(raw)}`,
  );
  if (typeof viBaseline === "string" && viBaseline.trim()) {
    const cleanedVi = stripAuthoredStrings(viBaseline, allowAuthored).trim();
    if (hasVietnameseDiacritics(cleanedVi)) {
      assert.notEqual(
        raw,
        viBaseline.trim(),
        `[${label}] Expected UI copy to change from Vietnamese baseline ${JSON.stringify(viBaseline)} when switched to English`,
      );
    }
  }
}

function assertRestoredVietnamese(text, viBaseline, label) {
  const actual = String(text || "").trim();
  const expected = String(viBaseline || "").trim();
  assert.equal(
    actual,
    expected,
    `[${label}] Expected label to restore Vietnamese baseline ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`,
  );
}

async function installFetchSpy(session) {
  await session.evalJs(`(() => {
    if (window.__i18nFetchSpyInstalled) {
      window.__i18nFetchLog = [];
      return true;
    }
    const origFetch = window.fetch;
    window.__i18nFetchLog = [];
    window.__i18nInflightCount = 0;
    window.__i18nFetchSpyInstalled = true;
    const readLocaleHeader = (headers) => {
      if (!headers) return null;
      if (typeof Headers !== "undefined" && headers instanceof Headers) {
        return headers.get("X-Studio-Locale");
      }
      if (Array.isArray(headers)) {
        for (const pair of headers) {
          if (Array.isArray(pair) && String(pair[0] || "").toLowerCase() === "x-studio-locale") {
            return String(pair[1] ?? "");
          }
        }
        return null;
      }
      if (typeof headers === "object") {
        for (const [k, v] of Object.entries(headers)) {
          if (k.toLowerCase() === "x-studio-locale") return String(v ?? "");
        }
      }
      return null;
    };
    window.fetch = function(input, init) {
      const url = typeof input === "string" ? input : (input && input.url ? String(input.url) : String(input));
      const method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
      let localeHeader = readLocaleHeader(init && init.headers);
      if (localeHeader === null && input && typeof input === "object" && input.headers) {
        localeHeader = readLocaleHeader(input.headers);
      }
      window.__i18nFetchLog.push({ method, url, localeHeader });
      window.__i18nInflightCount += 1;
      return Promise.resolve(origFetch.apply(this, arguments)).finally(() => {
        window.__i18nInflightCount = Math.max(0, window.__i18nInflightCount - 1);
      });
    };
    return true;
  })()`);
}

async function clearFetchSpy(session) {
  await session.evalJs(`window.__i18nFetchLog = []; true`);
}

async function readFetchSpy(session) {
  return session.evalJs(`Array.isArray(window.__i18nFetchLog) ? window.__i18nFetchLog.slice() : []`);
}

function assertNoForbiddenRequestsDuringSwitch(fetchLog, label) {
  const mutating = fetchLog.filter((entry) => !["GET", "HEAD"].includes(entry.method));
  assert.deepEqual(
    mutating,
    [],
    `[${label}] Language switch must never emit POST/PATCH/DELETE requests: ${JSON.stringify(mutating)}`,
  );
  const dangerousUrls = fetchLog.filter((entry) =>
    /\/(run|consent|tts\/install|audio\/|export)|[?&]download=1/i.test(entry.url),
  );
  assert.deepEqual(
    dangerousUrls,
    [],
    `[${label}] Language switch must never trigger AI jobs, installs, or downloads: ${JSON.stringify(dangerousUrls)}`,
  );
}

async function waitForStudioReady(session, extraCondition = "true", label = "Studio bootstrap") {
  await session.waitFor(
    `document.readyState === "complete" && Boolean(document.querySelector('meta[name="csrf-token"]')?.getAttribute("content")) && Boolean(customElements.get("sakuga-button")) && (${extraCondition})`,
    { timeoutMs: 12000, label },
  );
}

const SETTINGS_PAGE_OPEN_EXPR = `(() => {
  const page = document.getElementById("settings-page");
  const studio = document.getElementById("studio");
  if (!page || page.hidden) return false;
  const r = page.getBoundingClientRect();
  return getComputedStyle(page).display !== "none"
    && r.width > 0
    && r.height > 0
    && (!studio || studio.hidden)
    && /^#settings(?:\\/(ai|tts|overview))?$/.test(window.location.hash || "");
})()`;

const SETTINGS_PAGE_CLOSED_EXPR = `(() => {
  const page = document.getElementById("settings-page");
  const studio = document.getElementById("studio");
  return Boolean(page && page.hidden)
    && Boolean(!studio || !studio.hidden)
    && !(window.location.hash || "").startsWith("#settings");
})()`;

async function openSettingsPage(session, { mobile = false } = {}) {
  const alreadyOpen = await session.evalJs(SETTINGS_PAGE_OPEN_EXPR);
  if (!alreadyOpen) {
    const btnId = mobile ? "mobile-setup-btn" : "open-setup-btn";
    await session.evalJs(`document.getElementById(${JSON.stringify(btnId)}).click()`);
    await session.waitFor(SETTINGS_PAGE_OPEN_EXPR, {
      timeoutMs: 8000,
      label: "Settings page opens",
    });
  }
  const semantic = await session.evalJs(`(() => {
    const page = document.getElementById("settings-page");
    const studio = document.getElementById("studio");
    const closeBtn = document.getElementById("setup-close-btn");
    const studioRect = studio ? studio.getBoundingClientRect() : { width: 0, height: 0 };
    const tabbableInStudio = studio
      ? Array.from(studio.querySelectorAll('a[href],button,input,select,textarea,[tabindex]:not([tabindex="-1"])'))
        .filter((el) => el.getClientRects().length > 0 && !el.disabled)
        .length
      : 0;
    return {
      legacyDialogAbsent: !document.getElementById("setup-dialog"),
      pageNotDialog: Boolean(page && page.tagName !== "DIALOG"),
      outsideStudio: Boolean(page && (!studio || !studio.contains(page))),
      studioHidden: Boolean(!studio || (studio.hidden && studioRect.width === 0 && studioRect.height === 0)),
      tabbableInStudio,
      hasCloseControl: Boolean(closeBtn && page && page.contains(closeBtn) && (closeBtn.tagName === "BUTTON" || closeBtn.tagName === "A")),
      toastOnBody: document.getElementById("toast-banner")?.parentElement === document.body,
    };
  })()`);
  assert.equal(semantic.legacyDialogAbsent, true, "Legacy #setup-dialog must not exist");
  assert.equal(semantic.pageNotDialog, true, "#settings-page must not be a <dialog>");
  assert.equal(semantic.outsideStudio, true, "#settings-page must live outside #studio");
  assert.equal(semantic.studioHidden, true, "#studio must be hidden while Settings page is open");
  assert.equal(semantic.tabbableInStudio, 0, "Background #studio controls must not be tabbable while Settings page is open");
  assert.equal(semantic.hasCloseControl, true, "#setup-close-btn must exist inside #settings-page");
  assert.equal(semantic.toastOnBody, true, "#toast-banner must stay on document.body on dedicated Settings page");
}

async function closeSettingsPage(session) {
  const isOpen = await session.evalJs(SETTINGS_PAGE_OPEN_EXPR);
  if (isOpen) {
    await session.waitFor(`!document.getElementById("setup-close-btn")?.disabled`, {
      timeoutMs: 8000,
      label: "Settings back/close button enabled",
    });
    await session.evalJs(`document.getElementById("setup-close-btn").click()`);
    await session.waitFor(SETTINGS_PAGE_CLOSED_EXPR, {
      timeoutMs: 5000,
      label: "Settings page closes back to Studio",
    });
  }
}

/**
 * Locate and reveal native <select id="ui-language-select"> inside #settings-page.
 * Does not assume which Settings tab hosts it; activates its panel tab if nested in a hidden tabpanel.
 */
async function revealLanguageSelect(session) {
  const info = await session.evalJs(`(() => {
    const page = document.getElementById("settings-page");
    const sel = document.getElementById("ui-language-select");
    if (!page || page.hidden || getComputedStyle(page).display === "none") {
      return { error: "Settings page (#settings-page) is not open" };
    }
    if (!sel) {
      return { error: "Foundation integration missing: native <select id=\\"ui-language-select\\"> not found in #settings-page" };
    }
    if (!page.contains(sel)) {
      return { error: "#ui-language-select must live inside #settings-page" };
    }
    if (sel.tagName !== "SELECT") {
      return { error: "#ui-language-select must be a native <select>, got <" + sel.tagName.toLowerCase() + ">" };
    }
    const panel = sel.closest('[role="tabpanel"]');
    if (panel && panel.hidden && panel.id) {
      const tab = page.querySelector('[role="tab"][aria-controls="' + panel.id + '"]');
      if (tab) tab.click();
    }
    const labelFor = sel.id ? document.querySelector('label[for="' + sel.id + '"]') : null;
    const labelledBy = (sel.getAttribute("aria-labelledby") || "")
      .split(/\\s+/)
      .map((id) => document.getElementById(id)?.textContent?.trim() || "")
      .filter(Boolean)
      .join(" ");
    const accessibleName = (
      sel.getAttribute("aria-label") ||
      labelledBy ||
      (labelFor ? labelFor.textContent.trim() : "") ||
      Array.from(sel.labels || []).map((l) => l.textContent.trim()).filter(Boolean).join(" ")
    ).trim();
    const rect = sel.getBoundingClientRect();
    const options = Array.from(sel.options).map((opt) => ({
      value: opt.value,
      label: opt.textContent.trim(),
    }));
    return {
      error: null,
      value: sel.value,
      disabled: Boolean(sel.disabled),
      visible: rect.width > 0 && rect.height > 0,
      accessibleName,
      options,
    };
  })()`);
  assert.equal(info.error, null, info.error || "Failed to locate #ui-language-select");
  assert.equal(info.disabled, false, "#ui-language-select must be enabled");
  assert.equal(info.visible, true, "#ui-language-select must be visible inside Settings");
  assert.ok(info.accessibleName.length > 0, "#ui-language-select must have an accessible name (label/aria-label)");
  const values = info.options.map((o) => o.value);
  assert.ok(values.includes("vi") && values.includes("en"), `#ui-language-select must offer vi and en options, got ${JSON.stringify(info.options)}`);
  return info;
}

/**
 * Switch language via real keyboard navigation on focused native #ui-language-select (no reload, no mutations).
 */
async function switchLocaleViaKeyboard(session, targetLocale, { expectFocusPreserved = true, label = `switch->${targetLocale}` } = {}) {
  await revealLanguageSelect(session);
  await clearFetchSpy(session);

  const navBefore = await session.evalJs(`(() => {
    window.__i18nNoReloadSentinel = "alive_${Date.now()}_${Math.random()}";
    const sel = document.getElementById("ui-language-select");
    sel.focus();
    const targetIdx = Array.from(sel.options).findIndex((opt) => opt.value === ${JSON.stringify(targetLocale)});
    return {
      sentinel: window.__i18nNoReloadSentinel,
      navCount: performance.getEntriesByType("navigation").length,
      historyLen: window.history.length,
      hashBefore: window.location.hash,
      currentIdx: sel.selectedIndex,
      targetIdx,
      focusedId: document.activeElement?.id || "",
    };
  })()`);
  assert.ok(navBefore.targetIdx >= 0, `[${label}] Target locale option "${targetLocale}" not found`);
  assert.equal(navBefore.focusedId, "ui-language-select", `[${label}] #ui-language-select must accept keyboard focus`);

  const delta = navBefore.targetIdx - navBefore.currentIdx;
  const key = delta >= 0 ? "ArrowDown" : "ArrowUp";
  const vk = delta >= 0 ? 40 : 38;
  for (let i = 0; i < Math.abs(delta); i += 1) {
    await session.send("Input.dispatchKeyEvent", {
      type: "rawKeyDown",
      key,
      code: key,
      windowsVirtualKeyCode: vk,
      nativeVirtualKeyCode: vk,
    });
    await session.send("Input.dispatchKeyEvent", {
      type: "keyUp",
      key,
      code: key,
      windowsVirtualKeyCode: vk,
      nativeVirtualKeyCode: vk,
    });
  }

  // Verify native keyboard arrow selection actually drove the <select> and updated document.documentElement.lang.
  await session.waitFor(
    `document.getElementById("ui-language-select")?.value === ${JSON.stringify(targetLocale)} && document.documentElement.lang.toLowerCase().startsWith(${JSON.stringify(targetLocale)})`,
    { timeoutMs: 5000, label: `${label} updates select value and document.documentElement.lang` },
  );

  // Brief settle window to catch any stray async mutation requests triggered by the switch.
  await new Promise((r) => setTimeout(r, 150));

  const after = await session.evalJs(`(() => {
    const page = document.getElementById("settings-page");
    const studio = document.getElementById("studio");
    return {
      sentinel: window.__i18nNoReloadSentinel,
      navCount: performance.getEntriesByType("navigation").length,
      historyLen: window.history.length,
      hashAfter: window.location.hash,
      pageOpen: Boolean(page && !page.hidden && getComputedStyle(page).display !== "none" && (!studio || studio.hidden)),
      activeId: document.activeElement?.id || "",
      lang: document.documentElement.lang,
      selectValue: document.getElementById("ui-language-select")?.value || "",
    };
  })()`);
  const fetchLog = await readFetchSpy(session);

  assert.equal(after.sentinel, navBefore.sentinel, `[${label}] Switching language must NOT reload the page`);
  assert.equal(after.navCount, navBefore.navCount, `[${label}] Navigation entry count must not increase`);
  assert.equal(after.historyLen, navBefore.historyLen, `[${label}] Switching language must not push duplicate history entries`);
  assert.equal(after.hashAfter, navBefore.hashBefore, `[${label}] Switching language must preserve current Settings route hash`);
  assert.equal(after.pageOpen, true, `[${label}] Settings page must remain open on language switch`);
  assert.equal(after.selectValue, targetLocale, `[${label}] #ui-language-select value must equal ${targetLocale}`);
  assert.ok(after.lang.toLowerCase().startsWith(targetLocale), `[${label}] document.documentElement.lang must start with ${targetLocale}, got ${after.lang}`);
  if (expectFocusPreserved) {
    assert.equal(after.activeId, "ui-language-select", `[${label}] Focus must remain on #ui-language-select after switch`);
  }
  assertNoForbiddenRequestsDuringSwitch(fetchLog, label);
  return { after, fetchLog };
}

async function readRuntimeCatalogSummary(session) {
  return session.evalJs(`(() => {
    const candidates = [window.StoryAudiobookI18n, window.StudioI18n, window.__STUDIO_I18N__].filter(Boolean);
    for (const api of candidates) {
      if (api && typeof api === "object") {
        return {
          present: true,
          locale: typeof api.getLocale === "function" ? api.getLocale() : (api.locale || null),
          hasT: typeof api.t === "function",
          locales: Array.isArray(api.SUPPORTED_LOCALES)
            ? api.SUPPORTED_LOCALES
            : (Array.isArray(api.supportedLocales) ? api.supportedLocales : null),
          conflicts: typeof api.getConflicts === "function" ? api.getConflicts() : null,
        };
      }
    }
    return { present: false };
  })()`);
}

async function snapshotEmptyWorkspace(session) {
  return session.evalJs(`(() => ({
    lang: document.documentElement.lang,
    title: document.title.trim(),
    readerSubtitle: document.getElementById("reader-subtitle")?.textContent.trim() || "",
    readerEmpty: document.getElementById("reader-empty")?.textContent.trim() || "",
    chapterListEmpty: document.getElementById("chapter-list-empty")?.textContent.trim() || "",
    voicesEmpty: document.getElementById("voices-empty")?.textContent.trim() || "",
    voicesHeading: document.getElementById("voices-heading")?.textContent.trim() || "",
    primaryActionLabel: document.getElementById("primary-action-label")?.textContent.trim() || "",
    createBtnAria: document.getElementById("create-project-btn")?.getAttribute("aria-label") || "",
    setupBtnAria: document.getElementById("open-setup-btn")?.getAttribute("aria-label") || "",
    projectRailAria: document.getElementById("project-rail")?.getAttribute("aria-label") || "",
    chapterPaneAria: document.getElementById("chapter-pane")?.getAttribute("aria-label") || "",
    outputPaneAria: document.getElementById("output-pane")?.getAttribute("aria-label") || "",
    railToggleText: document.getElementById("rail-toggle-btn")?.textContent.trim() || "",
    mobileOutputText: document.getElementById("mobile-output-btn")?.textContent.trim() || "",
    mobileSetupText: document.getElementById("mobile-setup-btn")?.textContent.trim() || "",
    setupTitle: document.getElementById("setup-title")?.textContent.trim() || "",
    tabAi: document.getElementById("settings-tab-ai")?.textContent.trim() || "",
    tabTts: document.getElementById("settings-tab-tts")?.textContent.trim() || "",
    tabOverview: document.getElementById("settings-tab-overview")?.textContent.trim() || "",
    saveBtn: document.getElementById("settings-save-btn")?.textContent.trim() || "",
    closeBtn: document.getElementById("setup-close-btn")?.textContent.trim() || "",
    refreshBtn: document.getElementById("setup-refresh-btn")?.textContent.trim() || "",
    headStyles: document.querySelectorAll("head style").length,
    bodyStyles: document.querySelectorAll("body style").length,
  }))()`);
}

async function snapshotWorkingStudio(session) {
  return session.evalJs(`(() => {
    const strip = document.getElementById("phase-strip");
    const phaseTabs = strip?.shadowRoot
      ? Array.from(strip.shadowRoot.querySelectorAll('button[role="tab"]')).map((b) => b.textContent.trim())
      : [];
    const activeTile = document.querySelector('#project-list .rail-project-tile[aria-selected="true"]');
    const activeChapter = document.querySelector('#chapter-list .chapter-item[aria-current="true"]');
    const chapterTitles = Array.from(document.querySelectorAll("#chapter-list .chapter-item-title")).map((e) => e.textContent.trim());
    const voiceRows = Array.from(document.querySelectorAll("#voice-list .voice-row")).map((row) => ({
      role: row.dataset.role || "",
      name: row.querySelector(".voice-name")?.textContent.trim() || "",
      assigned: row.querySelector(".voice-assigned")?.textContent.trim() || "",
      actionText: row.querySelector("button")?.textContent.trim() || "",
      actionAria: row.querySelector("button")?.getAttribute("aria-label") || "",
    }));
    const cards = Array.from(document.querySelectorAll("#reader-cards .reader-card")).map((card) => ({
      speaker: card.querySelector(".speaker-pill-text")?.textContent.trim() || "",
      text: card.querySelector(".reader-card-text")?.textContent.trim() || "",
      playAria: card.querySelector(".card-play-btn")?.getAttribute("aria-label") || "",
    }));
    return {
      lang: document.documentElement.lang,
      title: document.title.trim(),
      projectTitle: document.getElementById("project-title")?.textContent.trim() || "",
      readerSubtitle: document.getElementById("reader-subtitle")?.textContent.trim() || "",
      activeProjectId: activeTile?.dataset.projectId || "",
      activeProjectTitle: activeTile?.dataset.projectTitle || "",
      selectedVolume: document.getElementById("volume-select")?.value || "",
      activeChapterId: activeChapter?.dataset.chapterId || "",
      chapterTitles,
      phaseSelected: strip?.value || "",
      phaseTabs,
      primaryActionLabel: document.getElementById("primary-action-label")?.textContent.trim() || "",
      voicesHeading: document.getElementById("voices-heading")?.textContent.trim() || "",
      voiceRows,
      cards,
      aria: {
        createBtn: document.getElementById("create-project-btn")?.getAttribute("aria-label") || "",
        setupBtn: document.getElementById("open-setup-btn")?.getAttribute("aria-label") || "",
        projectRail: document.getElementById("project-rail")?.getAttribute("aria-label") || "",
        chapterPane: document.getElementById("chapter-pane")?.getAttribute("aria-label") || "",
        outputPane: document.getElementById("output-pane")?.getAttribute("aria-label") || "",
        openFolder: document.getElementById("open-audio-folder-btn")?.getAttribute("aria-label") || "",
        playPause: document.getElementById("play-pause-btn")?.getAttribute("aria-label") || "",
        seekBack: document.getElementById("seek-back-btn")?.getAttribute("aria-label") || "",
        seekFwd: document.getElementById("seek-fwd-btn")?.getAttribute("aria-label") || "",
        seekRange: document.getElementById("seek-range")?.getAttribute("aria-label") || "",
        volumeToggle: document.getElementById("volume-toggle-btn")?.getAttribute("aria-label") || "",
        downloadLink: document.getElementById("player-download-link")?.getAttribute("aria-label") || "",
      },
      dockHidden: Boolean(document.getElementById("listening-dock")?.hidden),
      headStyles: document.querySelectorAll("head style").length,
      bodyStyles: document.querySelectorAll("body style").length,
    };
  })()`);
}

async function runBlockedStorageSession() {
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false },
      reducedMotion: true,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "i18n-blocked-storage",
    },
    async (session) => {
      // Simulate restricted/blocked Web Storage before document scripts load.
      await session.send("Page.addScriptToEvaluateOnNewDocument", {
        source: `(() => {
          const throwBlocked = () => { throw new DOMException("Storage disabled in test", "SecurityError"); };
          try {
            Object.defineProperty(Storage.prototype, "getItem", { value: throwBlocked, configurable: true });
            Object.defineProperty(Storage.prototype, "setItem", { value: throwBlocked, configurable: true });
            Object.defineProperty(Storage.prototype, "removeItem", { value: throwBlocked, configurable: true });
          } catch (_e) {
            // Fallback: replace window.localStorage getter if Storage.prototype is non-configurable.
            Object.defineProperty(window, "localStorage", { get: throwBlocked, configurable: true });
          }
        })();`,
      });

      await session.navigate(cfg.emptyBaseUrl);
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "blocked-storage bootstrap");
      await installFetchSpy(session);

      const viEmpty = await snapshotEmptyWorkspace(session);
      assert.ok(viEmpty.lang.toLowerCase().startsWith("vi"), `Blocked storage must fall back safely to vi, got ${viEmpty.lang}`);

      await openSettingsPage(session);
      await switchLocaleViaKeyboard(session, "en", { label: "blocked-storage vi->en" });

      const enEmpty = await snapshotEmptyWorkspace(session);
      assertPlausibleEnglish(enEmpty.setupTitle, "blocked-storage setupTitle", { viBaseline: viEmpty.setupTitle });
      assertPlausibleEnglish(enEmpty.readerEmpty, "blocked-storage readerEmpty", { viBaseline: viEmpty.readerEmpty });

      await closeSettingsPage(session);
      session.assertNoErrors("i18n-blocked-storage");
    },
  );
}

async function runEmptyAndFallbackSession() {
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: true,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "i18n-empty",
    },
    async (session) => {
      // 1. Default clean load -> Vietnamese default
      await session.navigate(cfg.emptyBaseUrl);
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "empty library clean load");

      const initialState = await session.evalJs(`({
        lang: document.documentElement.lang,
        stored: window.localStorage.getItem(${JSON.stringify(LOCALE_STORAGE_KEY)}),
        headStyles: document.querySelectorAll("head style").length,
        bodyStyles: document.querySelectorAll("body style").length,
      })`);
      assert.equal(initialState.headStyles, 0, "Zero inline <style> in <head>");
      assert.equal(initialState.bodyStyles, 0, "Zero inline <style> in <body>");
      assert.ok(initialState.lang.toLowerCase().startsWith("vi"), `Default document.lang must be vi, got ${initialState.lang}`);
      assert.ok(
        initialState.stored === null || initialState.stored === "vi",
        `Default ${LOCALE_STORAGE_KEY} must be unset or "vi", got ${JSON.stringify(initialState.stored)}`,
      );

      // 2. Outdated / invalid localStorage value falls back safely to "vi"
      await session.evalJs(`window.localStorage.setItem(${JSON.stringify(LOCALE_STORAGE_KEY)}, "fr-LEGACY-invalid"); true`);
      await session.reload();
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "outdated storage fallback reload");

      const fallbackLang = await session.evalJs(`document.documentElement.lang`);
      assert.ok(fallbackLang.toLowerCase().startsWith("vi"), `Invalid stored locale must fall back to vi, got ${fallbackLang}`);

      await openSettingsPage(session);
      const selInfo = await revealLanguageSelect(session);
      assert.equal(selInfo.value, "vi", "Invalid stored locale must show vi selected in #ui-language-select");

      const viSnap = await snapshotEmptyWorkspace(session);
      const catalogInfo = await readRuntimeCatalogSummary(session);
      if (catalogInfo.present && catalogInfo.locale) {
        assert.equal(catalogInfo.locale, "vi");
      }

      // 3. Switch vi -> en via keyboard on native #ui-language-select (no reload, no mutations)
      await installFetchSpy(session);
      await switchLocaleViaKeyboard(session, "en", { label: "empty-lib vi->en" });

      const storedAfterEn = await session.evalJs(`window.localStorage.getItem(${JSON.stringify(LOCALE_STORAGE_KEY)})`);
      assert.equal(storedAfterEn, "en", `${LOCALE_STORAGE_KEY} must persist "en"`);

      const enSnap = await snapshotEmptyWorkspace(session);
      assert.equal(enSnap.headStyles, 0, "Zero inline <style> in <head> after switch");
      assert.equal(enSnap.bodyStyles, 0, "Zero inline <style> in <body> after switch");

      for (const field of [
        "title",
        "readerSubtitle",
        "readerEmpty",
        "chapterListEmpty",
        "voicesEmpty",
        "voicesHeading",
        "primaryActionLabel",
        "createBtnAria",
        "setupBtnAria",
        "projectRailAria",
        "chapterPaneAria",
        "outputPaneAria",
        "railToggleText",
        "mobileOutputText",
        "mobileSetupText",
        "setupTitle",
        "tabAi",
        "tabTts",
        "tabOverview",
        "saveBtn",
        "closeBtn",
        "refreshBtn",
      ]) {
        assertPlausibleEnglish(enSnap[field], `empty.${field}`, { viBaseline: viSnap[field] });
      }

      // 4. Trigger Settings Refresh (GET /api/settings + /api/status) and verify explicit X-Studio-Locale: en
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("setup-refresh-btn").click()`);
      await session.waitFor(
        `Array.isArray(window.__i18nFetchLog) && window.__i18nFetchLog.some((r) => /(?:^|\\/)api\\//.test(r.url)) && !document.getElementById("setup-refresh-btn")?.disabled && Boolean(document.getElementById("settings-save-status")?.textContent?.trim())`,
        { timeoutMs: 8000, label: "settings refresh finishes and issues API GET with X-Studio-Locale" },
      );
      const refreshLog = await readFetchSpy(session);
      const apiCalls = refreshLog.filter((r) => /(?:^|\/)api\//.test(r.url));
      assert.ok(apiCalls.length > 0, "Expected at least one /api/ request on Settings refresh");
      for (const req of apiCalls) {
        assert.equal(
          (req.localeHeader || "").toLowerCase(),
          "en",
          `Expected explicit X-Studio-Locale: en header on ${req.method} ${req.url}, got ${JSON.stringify(req.localeHeader)}`,
        );
      }

      // 5. Close Settings, reload (F5), confirm English persists across reload & reopen Settings
      await closeSettingsPage(session);
      await session.reload();
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "empty library English reload");

      const afterReload = await session.evalJs(`({
        lang: document.documentElement.lang,
        stored: window.localStorage.getItem(${JSON.stringify(LOCALE_STORAGE_KEY)}),
        readerEmpty: document.getElementById("reader-empty")?.textContent.trim() || "",
      })`);
      assert.ok(afterReload.lang.toLowerCase().startsWith("en"), `document.lang must persist "en" after reload, got ${afterReload.lang}`);
      assert.equal(afterReload.stored, "en");
      assertPlausibleEnglish(afterReload.readerEmpty, "empty.readerEmpty.afterReload", { viBaseline: viSnap.readerEmpty });

      await openSettingsPage(session);
      const selReloaded = await revealLanguageSelect(session);
      assert.equal(selReloaded.value, "en", "#ui-language-select must reopen with en selected");
      await closeSettingsPage(session);

      session.assertNoErrors("i18n-empty");
    },
  );
}

async function runWorkingStudioSession() {
  const authored = cfg.authored;
  const allowAuthored = [
    authored.project1Title,
    authored.project2Title,
    authored.chapter1Title,
    authored.chapter2Title,
    authored.chapter3Title,
    authored.characterName,
    authored.translatedSnippet,
  ];

  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: true,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "i18n-studio",
    },
    async (session) => {
      // 1. Load seeded Studio in default Vietnamese and explicitly select authored project "Đang chạy"
      await session.navigate(cfg.studioBaseUrl);
      await waitForStudioReady(
        session,
        `document.querySelectorAll("#project-list .rail-project-tile").length >= 2`,
        "seeded Studio project list loaded",
      );

      // Select primary project ("Đang chạy") explicitly so order of library listing never matters
      await session.evalJs(`(() => {
        const tiles = Array.from(document.querySelectorAll("#project-list .rail-project-tile"));
        const target = tiles.find((t) => (t.dataset.projectTitle || "") === ${JSON.stringify(authored.project1Title)});
        if (!target) throw new Error("Authored project tile 'Đang chạy' not found");
        if (target.getAttribute("aria-selected") !== "true") target.click();
      })()`);
      await session.waitFor(
        `document.getElementById("project-title").textContent.includes(${JSON.stringify(authored.project1Title)}) && !document.getElementById("volume-select").disabled`,
        { timeoutMs: 10000, label: "primary authored project active" },
      );

      // Explicitly switch volume scope to Volume 1 (which has 2 audio-ready chapters) so we verify scope survival too
      await session.evalJs(`(() => {
        const vol = document.getElementById("volume-select");
        if (vol.value !== "1") {
          vol.value = "1";
          vol.dispatchEvent(new Event("change", { bubbles: true }));
        }
      })()`);
      await session.waitFor(
        `document.getElementById("volume-select").value === "1" && document.querySelectorAll("#chapter-list .chapter-item").length >= 2 && document.querySelectorAll("#reader-cards .reader-card").length >= 2 && document.querySelectorAll("#voice-list .voice-row").length >= 2`,
        { timeoutMs: 10000, label: "Volume 1 active with 2 chapters, reader cards, and voices" },
      );

      // Select non-default Chapter 2 ("Đã hoàn tất ở Bến Sông") & Phase 2 tab ("translate")
      await session.evalJs(`(() => {
        const items = Array.from(document.querySelectorAll("#chapter-list .chapter-item"));
        const ch2 = items.find((btn) => btn.textContent.includes(${JSON.stringify(authored.chapter2Title)}));
        if (!ch2) throw new Error("Chapter 2 not found");
        ch2.click();
      })()`);
      await session.waitFor(
        `document.querySelector('#chapter-list .chapter-item[aria-current="true"]')?.textContent?.includes(${JSON.stringify(authored.chapter2Title)}) && document.querySelectorAll("#reader-cards .reader-card").length >= 2`,
        { timeoutMs: 8000, label: "Chapter 2 selected with translated reader cards" },
      );
      await session.evalJs(`(() => {
        const strip = document.getElementById("phase-strip");
        const tab = strip?.shadowRoot?.querySelector('button[data-value="translate"]');
        if (tab) tab.click();
      })()`);

      const viStudio = await snapshotWorkingStudio(session);
      assert.equal(viStudio.headStyles, 0);
      assert.equal(viStudio.bodyStyles, 0);
      assert.ok(viStudio.lang.toLowerCase().startsWith("vi"));
      assert.equal(viStudio.dockHidden, false, "Listening dock must be visible on chapter with audio");
      assert.equal(viStudio.phaseTabs.length, 5, "Expected 5 phase tabs");

      // 2. Open Settings, inspect tabs in VI, populate unsaved drafts across AI + TTS tabs + view VieNeu installer
      await installFetchSpy(session);
      await openSettingsPage(session);
      const viSettings = await session.evalJs(`(() => {
        const activate = (tabId, panelId) => {
          document.getElementById(tabId).click();
          return {
            selected: document.getElementById(tabId).getAttribute("aria-selected") === "true",
            visible: !document.getElementById(panelId).hidden,
            text: document.getElementById(panelId).innerText.trim(),
          };
        };
        const ai = activate("settings-tab-ai", "settings-panel-ai");
        const setVal = (id, val) => {
          const el = document.getElementById(id);
          el.value = val;
          el.dispatchEvent(new Event("input", { bubbles: true }));
          el.dispatchEvent(new Event("change", { bubbles: true }));
        };
        const scopeGlobal = document.getElementById("settings-scope-global");
        const scopeBoxVisible = !document.getElementById("settings-scope-box")?.hidden;
        if (scopeBoxVisible && scopeGlobal) {
          scopeGlobal.checked = true;
          scopeGlobal.dispatchEvent(new Event("change", { bubbles: true }));
        }
        setVal("settings-base-url", "http://127.0.0.1:19090/v1");
        setVal("settings-model", "i18n-draft-model");
        document.getElementById("settings-ai-advanced").open = true;
        setVal("settings-reasoning", "high");
        setVal("settings-concurrency", "4");
        const tts = activate("settings-tab-tts", "settings-panel-tts");
        setVal("settings-tts-engine", "vieneu");
        document.getElementById("settings-tts-advanced").open = true;
        setVal("settings-tts-device", "cuda");
        const overview = activate("settings-tab-overview", "settings-panel-overview");
        activate("settings-tab-tts", "settings-panel-tts");
        return {
          title: document.getElementById("setup-title").textContent.trim(),
          tabAi: document.getElementById("settings-tab-ai").textContent.trim(),
          tabTts: document.getElementById("settings-tab-tts").textContent.trim(),
          tabOverview: document.getElementById("settings-tab-overview").textContent.trim(),
          scopeBoxVisible,
          aiVisible: ai.selected && ai.visible,
          ttsVisible: tts.selected && tts.visible,
          overviewVisible: overview.selected && overview.visible,
          overviewHeading: document.querySelector("#settings-panel-overview .usage-section .sub-heading")?.textContent.trim() || "",
          usageHeaders: Array.from(document.querySelectorAll("#settings-panel-overview .usage-table th")).map((th) => th.textContent.trim()),
        };
      })()`);
      assert.equal(viSettings.aiVisible, true);
      assert.equal(viSettings.ttsVisible, true);
      assert.equal(viSettings.overviewVisible, true);

      // Wait for VieNeu TTS installer card in Settings -> TTS tab (configured as missing in fixture)
      await session.waitFor(
        `!document.getElementById("settings-tts-install").hidden && Boolean(document.querySelector('#settings-tts-install [data-tts-install-action="install"]'))`,
        { timeoutMs: 8000, label: "Settings TTS installer card renders for unconfigured VieNeu" },
      );
      const viInstaller = await session.evalJs(`(() => {
        const slot = document.getElementById("settings-tts-install");
        const btn = slot.querySelector('[data-tts-install-action="install"]');
        return {
          text: slot.innerText.trim(),
          btnText: btn ? btn.textContent.trim() : "",
        };
      })()`);
      assert.ok(viInstaller.btnText.includes("VieNeu"), `Expected VieNeu install CTA in VI, got: ${viInstaller.btnText}`);

      // Ensure initial Settings open fetches have settled (preserving our pre-hydration drafts)
      // before switching locale and auditing language-switch requests.
      await session.waitFor(
        `!document.getElementById("settings-save-btn")?.disabled && document.getElementById("settings-tts-engine")?.value === "vieneu" && window.__i18nInflightCount === 0`,
        { timeoutMs: 8000, label: "Settings initial open settles preserving VieNeu draft before locale switch" },
      );

      // 3. Switch vi -> en via keyboard on native #ui-language-select while unsaved drafts are live!
      await switchLocaleViaKeyboard(session, "en", { label: "studio vi->en" });

      // Assert drafts, scope radio, engine/device selections, and localized Settings tabs & TTS installer all survived!
      const enSettingsAfter = await session.evalJs(`(() => {
        const prevPanel = document.querySelector('#settings-page [role="tabpanel"]:not([hidden])')?.id || "";
        const inspectTab = (tabId, panelId) => {
          document.getElementById(tabId).click();
          const panel = document.getElementById(panelId);
          return {
            selected: document.getElementById(tabId).getAttribute("aria-selected") === "true",
            visible: !panel.hidden,
          };
        };
        const aiTabRes = inspectTab("settings-tab-ai", "settings-panel-ai");
        const drafts = {
          baseUrl: document.getElementById("settings-base-url").value,
          model: document.getElementById("settings-model").value,
          reasoning: document.getElementById("settings-reasoning").value,
          concurrency: document.getElementById("settings-concurrency").value,
          scopeGlobalChecked: Boolean(document.getElementById("settings-scope-global")?.checked),
        };
        const ttsTabRes = inspectTab("settings-tab-tts", "settings-panel-tts");
        const ttsDrafts = {
          engine: document.getElementById("settings-tts-engine").value,
          device: document.getElementById("settings-tts-device").value,
          installerHidden: Boolean(document.getElementById("settings-tts-install")?.hidden),
          installerText: document.getElementById("settings-tts-install")?.innerText.trim() || "",
          installerBtnText: document.querySelector('#settings-tts-install [data-tts-install-action="install"]')?.textContent.trim() || "",
        };
        const overviewTabRes = inspectTab("settings-tab-overview", "settings-panel-overview");
        const overviewHeading = document.querySelector("#settings-panel-overview .usage-section .sub-heading")?.textContent.trim() || "";
        const usageHeaders = Array.from(document.querySelectorAll("#settings-panel-overview .usage-table th")).map((th) => th.textContent.trim());
        const page = document.getElementById("settings-page");
        const pageOverflow = page.scrollWidth - page.clientWidth;
        const docOverflow = document.documentElement.scrollWidth - window.innerWidth;
        return {
          prevPanel,
          title: document.getElementById("setup-title").textContent.trim(),
          tabAi: document.getElementById("settings-tab-ai").textContent.trim(),
          tabTts: document.getElementById("settings-tab-tts").textContent.trim(),
          tabOverview: document.getElementById("settings-tab-overview").textContent.trim(),
          aiTabRes,
          ttsTabRes,
          overviewTabRes,
          drafts,
          ttsDrafts,
          overviewHeading,
          usageHeaders,
          pageOverflow,
          docOverflow,
        };
      })()`);

      assert.equal(enSettingsAfter.prevPanel, "settings-panel-tts", "Active Settings tab must be preserved across language switch");
      assert.equal(enSettingsAfter.drafts.baseUrl, "http://127.0.0.1:19090/v1", "Unsaved AI base_url draft must survive language switch");
      assert.equal(enSettingsAfter.drafts.model, "i18n-draft-model", "Unsaved AI model draft must survive language switch");
      assert.equal(enSettingsAfter.drafts.reasoning, "high", "Unsaved AI reasoning selection must survive language switch");
      assert.equal(enSettingsAfter.drafts.concurrency, "4", "Unsaved AI concurrency draft must survive language switch");
      if (viSettings.scopeBoxVisible) {
        assert.equal(enSettingsAfter.drafts.scopeGlobalChecked, true, "Selected AI scope radio must survive language switch");
      }
      assert.equal(enSettingsAfter.ttsDrafts.engine, "vieneu", "Selected TTS engine must survive language switch");
      assert.equal(enSettingsAfter.ttsDrafts.device, "cuda", "Selected TTS device must survive language switch");
      assert.ok(enSettingsAfter.pageOverflow <= 2, `Settings page horizontal overflow in EN: ${enSettingsAfter.pageOverflow}px`);
      assert.ok(enSettingsAfter.docOverflow <= 1, `Document horizontal overflow with Settings page in EN: ${enSettingsAfter.docOverflow}px`);

      assertPlausibleEnglish(enSettingsAfter.title, "settings.title", { viBaseline: viSettings.title });
      assertPlausibleEnglish(enSettingsAfter.tabAi, "settings.tabAi", { viBaseline: viSettings.tabAi });
      assertPlausibleEnglish(enSettingsAfter.tabTts, "settings.tabTts", { viBaseline: viSettings.tabTts });
      assertPlausibleEnglish(enSettingsAfter.tabOverview, "settings.tabOverview", { viBaseline: viSettings.tabOverview });
      assertPlausibleEnglish(enSettingsAfter.overviewHeading, "settings.overviewHeading", { viBaseline: viSettings.overviewHeading });
      for (const [idx, header] of enSettingsAfter.usageHeaders.entries()) {
        assertPlausibleEnglish(header, `settings.usageHeader[${idx}]`, { viBaseline: viSettings.usageHeaders[idx] });
      }
      assert.equal(enSettingsAfter.ttsDrafts.installerHidden, false, "TTS installer card must stay visible in EN");
      assert.ok(enSettingsAfter.ttsDrafts.installerBtnText.includes("VieNeu"), `Installer CTA must preserve engine name VieNeu: ${enSettingsAfter.ttsDrafts.installerBtnText}`);
      assertPlausibleEnglish(enSettingsAfter.ttsDrafts.installerBtnText, "settings.ttsInstallerBtn", { viBaseline: viInstaller.btnText });
      assertPlausibleEnglish(enSettingsAfter.ttsDrafts.installerText, "settings.ttsInstallerText", { viBaseline: viInstaller.text });

      // Close Settings WITHOUT saving -> check working Studio preserved selection + authored data + English chrome!
      await closeSettingsPage(session);
      const enStudio = await snapshotWorkingStudio(session);

      // Scope & selection survival
      assert.equal(enStudio.activeProjectId, viStudio.activeProjectId, "Selected project must survive language switch");
      assert.equal(enStudio.selectedVolume, viStudio.selectedVolume, "Selected volume scope must survive language switch");
      assert.equal(enStudio.activeChapterId, viStudio.activeChapterId, "Selected chapter must survive language switch");
      assert.equal(enStudio.phaseSelected, viStudio.phaseSelected, "Selected phase tab must survive language switch");

      // Authored Vietnamese data must NEVER be accidentally translated!
      assert.ok(
        enStudio.projectTitle.includes(authored.project1Title),
        `Project title must preserve authored "${authored.project1Title}" verbatim, got: ${enStudio.projectTitle}`,
      );
      assert.equal(enStudio.activeProjectTitle, authored.project1Title, "Active project rail title must preserve authored Vietnamese verbatim");
      assert.ok(
        enStudio.chapterTitles.includes(authored.chapter1Title) && enStudio.chapterTitles.includes(authored.chapter2Title),
        `Chapter list must preserve authored Vietnamese titles verbatim, got: ${JSON.stringify(enStudio.chapterTitles)}`,
      );
      const enHeroRow = enStudio.voiceRows.find((r) => r.role.startsWith("character:"));
      const enNarratorRow = enStudio.voiceRows.find((r) => r.role === "narrator");
      const viHeroRow = viStudio.voiceRows.find((r) => r.role.startsWith("character:"));
      const viNarratorRow = viStudio.voiceRows.find((r) => r.role === "narrator");
      assert.ok(enHeroRow && enNarratorRow && viHeroRow && viNarratorRow, "Expected narrator + character voice rows");
      assert.equal(enHeroRow.name, authored.characterName, `Character name "${authored.characterName}" must NOT be translated`);
      assert.ok(
        enStudio.cards.some((c) => c.speaker === authored.characterName),
        `Reader dialogue card must preserve character name "${authored.characterName}" verbatim`,
      );
      assert.ok(
        enStudio.cards.some((c) => c.text.includes(authored.translatedSnippet)),
        `Reader translated story text must stay untouched verbatim: ${JSON.stringify(enStudio.cards)}`,
      );

      const softFailures = [];
      const check = (fn) => {
        try {
          fn();
        } catch (err) {
          softFailures.push(err && err.message ? err.message : String(err));
        }
      };

      // System UI chrome & ARIA labels MUST be localized in English!
      check(() => assertPlausibleEnglish(enStudio.title, "studio.documentTitle", { viBaseline: viStudio.title, allowAuthored }));
      check(() => assertPlausibleEnglish(enStudio.projectTitle, "studio.projectTitleChrome", { allowAuthored }));
      const viVoicesPrefix = viStudio.voicesHeading.split("·")[0].trim();
      const enVoicesPrefix = enStudio.voicesHeading.split("·")[0].trim();
      const viVoicesSuffix = viStudio.voicesHeading.includes("·")
        ? viStudio.voicesHeading.split("·").slice(1).join("·").trim()
        : "";
      const enVoicesSuffix = enStudio.voicesHeading.includes("·")
        ? enStudio.voicesHeading.split("·").slice(1).join("·").trim()
        : "";
      check(() => assertPlausibleEnglish(enVoicesPrefix, "studio.voicesHeading", { viBaseline: viVoicesPrefix }));
      if (viVoicesSuffix) {
        check(() =>
          assert.equal(
            enVoicesSuffix,
            viVoicesSuffix,
            `Voices heading authored scope suffix must stay unchanged: ${JSON.stringify(enStudio.voicesHeading)}`,
          ),
        );
      }
      check(() => assertPlausibleEnglish(enStudio.primaryActionLabel, "studio.primaryActionLabel", { viBaseline: viStudio.primaryActionLabel }));
      for (const [idx, tabText] of enStudio.phaseTabs.entries()) {
        check(() => assertPlausibleEnglish(tabText, `studio.phaseTab[${idx}]`, { viBaseline: viStudio.phaseTabs[idx] }));
      }
      check(() => assertPlausibleEnglish(enNarratorRow.name, "studio.narratorRowName", { viBaseline: viNarratorRow.name }));
      check(() => assertPlausibleEnglish(enNarratorRow.actionText, "studio.narratorActionText", { viBaseline: viNarratorRow.actionText }));
      check(() => assertPlausibleEnglish(enHeroRow.actionText, "studio.heroActionText", { viBaseline: viHeroRow.actionText }));
      check(() => assert.ok(enHeroRow.actionAria.includes(authored.characterName), `Voice action aria-label must preserve authored character name: ${enHeroRow.actionAria}`));
      check(() => assertPlausibleEnglish(enHeroRow.actionAria, "studio.heroActionAria", { viBaseline: viHeroRow.actionAria, allowAuthored }));

      const enNarratorCard = enStudio.cards.find((c) => c.speaker !== authored.characterName);
      const viNarratorCard = viStudio.cards.find((c) => c.speaker !== authored.characterName);
      assert.ok(enNarratorCard && viNarratorCard, "Expected narrator card in reader");
      check(() => assertPlausibleEnglish(enNarratorCard.speaker, "studio.readerNarratorSpeaker", { viBaseline: viNarratorCard.speaker }));
      check(() => assertPlausibleEnglish(enNarratorCard.playAria, "studio.readerCardPlayAria", { viBaseline: viNarratorCard.playAria }));

      for (const [key, val] of Object.entries(enStudio.aria)) {
        check(() => assertPlausibleEnglish(val, `studio.aria.${key}`, { viBaseline: viStudio.aria[key], allowAuthored }));
      }

      // 4. Dynamic Dialog A: Project Context Menu + Project Rename Dialog in English
      await session.evalJs(`(() => {
        const activeTile = document.querySelector('#project-list .rail-project-tile[aria-selected="true"]');
        activeTile.focus();
        activeTile.dispatchEvent(new KeyboardEvent("keydown", { key: "F10", shiftKey: true, bubbles: true, cancelable: true }));
      })()`);
      await session.waitFor(`!document.getElementById("project-context-menu").hidden`, {
        timeoutMs: 5000,
        label: "project context menu opens via Shift+F10",
      });
      const ctxMenuEn = await session.evalJs(`({
        ariaLabel: document.getElementById("project-context-menu").getAttribute("aria-label") || "",
        title: document.getElementById("project-context-menu-title").textContent.trim(),
        renameBtn: document.getElementById("project-context-rename-btn").textContent.trim(),
        deleteBtn: document.getElementById("project-context-delete-btn").textContent.trim(),
      })`);
      assert.equal(ctxMenuEn.title, authored.project1Title, "Context menu header must preserve authored title verbatim");
      assertPlausibleEnglish(ctxMenuEn.ariaLabel, "contextMenu.ariaLabel");
      assertPlausibleEnglish(ctxMenuEn.renameBtn, "contextMenu.renameBtn");
      assertPlausibleEnglish(ctxMenuEn.deleteBtn, "contextMenu.deleteBtn");

      await session.evalJs(`document.getElementById("project-context-rename-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("project-rename-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "project rename dialog opens",
      });
      const renameEn = await session.evalJs(`(() => {
        const inp = document.getElementById("project-rename-input");
        return {
          title: document.getElementById("project-rename-title").textContent.trim(),
          inputVal: inp.value,
          inputLabel: inp.getAttribute("label") || "",
          cancelBtn: document.getElementById("project-rename-cancel-btn").textContent.trim(),
          saveBtn: document.getElementById("project-rename-save-btn").textContent.trim(),
        };
      })()`);
      assert.equal(renameEn.inputVal, authored.project1Title, "Rename input must keep authored Vietnamese project title verbatim");
      assertPlausibleEnglish(renameEn.title, "renameDialog.title");
      assertPlausibleEnglish(renameEn.inputLabel, "renameDialog.inputLabel");
      assertPlausibleEnglish(renameEn.cancelBtn, "renameDialog.cancelBtn");
      assertPlausibleEnglish(renameEn.saveBtn, "renameDialog.saveBtn");

      // Submit blank title -> English client-side validation error (no PATCH emitted)
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const inp = document.getElementById("project-rename-input");
        inp.value = "   ";
        inp.dispatchEvent(new Event("input", { bubbles: true }));
        document.getElementById("project-rename-save-btn").click();
      })()`);
      await session.waitFor(`!document.getElementById("project-rename-error").hidden`, {
        timeoutMs: 4000,
        label: "empty rename shows localized validation error",
      });
      const renameErrText = await session.evalJs(`document.getElementById("project-rename-error").textContent.trim()`);
      assertPlausibleEnglish(renameErrText, "renameDialog.emptyValidationError");
      assertNoForbiddenRequestsDuringSwitch(await readFetchSpy(session), "renameDialog.emptyValidation");

      await session.evalJs(`document.getElementById("project-rename-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("project-rename-dialog").open`, {
        timeoutMs: 4000,
        label: "project rename dialog closes",
      });

      // 5. Dynamic Action B: Chapter Skip / Restore in English
      await session.evalJs(`document.getElementById("reader-chapter-title-btn").click()`);
      await session.waitFor(`!document.getElementById("reader-chapter-inclusion").hidden`, {
        timeoutMs: 4000,
        label: "chapter inclusion controls reveal",
      });
      const skipBtnBefore = await session.evalJs(`document.getElementById("reader-chapter-inclusion-btn").textContent.trim()`);
      assertPlausibleEnglish(skipBtnBefore, "chapterInclusion.skipBtn", { viBaseline: "Bỏ qua chương" });

      await session.evalJs(`document.getElementById("reader-chapter-inclusion-btn").click()`);
      await session.waitFor(
        `!document.getElementById("reader-chapter-excluded-pill").hidden && Boolean((document.getElementById("toast-banner").shadowRoot?.querySelector(".msg")?.textContent || document.getElementById("toast-banner").textContent || "").trim())`,
        { timeoutMs: 8000, label: "chapter skipped pill and toast appear" },
      );
      const afterSkip = await session.evalJs(`({
        pill: document.getElementById("reader-chapter-excluded-pill").textContent.trim(),
        btn: document.getElementById("reader-chapter-inclusion-btn").textContent.trim(),
        toast: (document.getElementById("toast-banner").shadowRoot?.querySelector(".msg")?.textContent || document.getElementById("toast-banner").textContent || "").trim(),
      })`);
      assertPlausibleEnglish(afterSkip.pill, "chapterInclusion.excludedPill", { viBaseline: "Đã bỏ qua" });
      assertPlausibleEnglish(afterSkip.btn, "chapterInclusion.restoreBtn");
      assert.notEqual(afterSkip.btn, skipBtnBefore, "Chapter inclusion button label must toggle after skip");
      assert.ok(afterSkip.toast.includes(authored.chapter2Title), `Skip toast must preserve authored chapter title: ${afterSkip.toast}`);
      assertPlausibleEnglish(afterSkip.toast, "chapterInclusion.skipToast", { allowAuthored });

      // Restore chapter inclusion cleanly so fixture state stays clean
      await session.evalJs(`document.getElementById("reader-chapter-inclusion-btn").click()`);
      await session.waitFor(`document.getElementById("reader-chapter-excluded-pill").hidden`, {
        timeoutMs: 8000,
        label: "chapter inclusion restored",
      });

      // 6. Dynamic Dialog C: Voice Selection Dialog in English (for character literally named "Đang chạy")
      await session.evalJs(`document.querySelector('#voice-list .voice-row[data-role^="character:"] button').click()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "voice selection dialog opens in English",
      });
      const voiceDlgEn = await session.evalJs(`(() => {
        const dlg = document.getElementById("voice-dialog");
        return {
          title: document.getElementById("voice-dialog-title").textContent.trim(),
          desc: document.getElementById("voice-dialog-desc").textContent.trim(),
          roleName: document.querySelector("#voice-dialog-role-info .voice-name")?.textContent.trim() || "",
          refreshBtn: document.getElementById("voice-refresh-catalog-btn").textContent.trim(),
          cancelBtn: document.getElementById("voice-dialog-cancel-btn").textContent.trim(),
          saveBtn: document.getElementById("voice-dialog-save-btn").textContent.trim(),
          overflow: dlg.scrollWidth - dlg.clientWidth,
        };
      })()`);
      assert.equal(voiceDlgEn.roleName, authored.characterName, "Voice dialog role info must preserve character name 'Đang chạy'");
      assert.ok(voiceDlgEn.title.includes(authored.characterName), `Voice dialog title must preserve character name: ${voiceDlgEn.title}`);
      assertPlausibleEnglish(voiceDlgEn.title, "voiceDialog.title", { allowAuthored });
      assertPlausibleEnglish(voiceDlgEn.desc, "voiceDialog.desc");
      assertPlausibleEnglish(voiceDlgEn.refreshBtn, "voiceDialog.refreshBtn");
      assertPlausibleEnglish(voiceDlgEn.cancelBtn, "voiceDialog.cancelBtn");
      assertPlausibleEnglish(voiceDlgEn.saveBtn, "voiceDialog.saveBtn");
      assert.ok(voiceDlgEn.overflow <= 2, `Voice dialog horizontal overflow in EN: ${voiceDlgEn.overflow}px`);

      await session.evalJs(`document.getElementById("voice-dialog-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("voice-dialog").open`, { timeoutMs: 4000, label: "voice dialog closes" });

      // 7. Full reload (F5) persistence + X-Studio-Locale: en on project navigation
      await session.reload();
      await waitForStudioReady(
        session,
        `document.getElementById("project-title").textContent.includes(${JSON.stringify(authored.project1Title)}) && document.querySelectorAll("#voice-list .voice-row").length >= 2`,
        "Studio reload preserves English locale",
      );
      const reloadedEn = await snapshotWorkingStudio(session);
      assert.ok(reloadedEn.lang.toLowerCase().startsWith("en"), `document.lang must stay en after reload, got ${reloadedEn.lang}`);
      assertPlausibleEnglish(
        reloadedEn.voicesHeading.split("·")[0].trim(),
        "studio.reloadedVoicesHeading",
        { viBaseline: viStudio.voicesHeading.split("·")[0].trim() },
      );

      await installFetchSpy(session);
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const tiles = Array.from(document.querySelectorAll("#project-list .rail-project-tile"));
        const other = tiles.find((t) => (t.dataset.projectTitle || "") === ${JSON.stringify(authored.project2Title)});
        if (!other) throw new Error("Secondary project tile not found");
        other.click();
      })()`);
      await session.waitFor(
        `document.getElementById("project-title").textContent.includes(${JSON.stringify(authored.project2Title)})`,
        { timeoutMs: 8000, label: "switched to secondary project in EN" },
      );
      const navLogEn = (await readFetchSpy(session)).filter((r) => /(?:^|\/)api\//.test(r.url));
      assert.ok(navLogEn.length > 0, "Expected API requests when switching projects");
      for (const req of navLogEn) {
        assert.equal(
          (req.localeHeader || "").toLowerCase(),
          "en",
          `Expected X-Studio-Locale: en on ${req.method} ${req.url}, got ${JSON.stringify(req.localeHeader)}`,
        );
      }

      // Switch back to primary project ("Đang chạy") before responsive overflow checks
      await session.evalJs(`(() => {
        const tiles = Array.from(document.querySelectorAll("#project-list .rail-project-tile"));
        const primary = tiles.find((t) => (t.dataset.projectTitle || "") === ${JSON.stringify(authored.project1Title)});
        primary.click();
      })()`);
      await session.waitFor(
        `document.getElementById("project-title").textContent.includes(${JSON.stringify(authored.project1Title)}) && document.querySelectorAll("#reader-cards .reader-card").length >= 2`,
        { timeoutMs: 8000, label: "returned to primary project before responsive checks" },
      );

      // 8. Responsive overflow checks in English: Desktop 1440px, Phone 390px, Compact Phone 320px
      for (const vp of [
        { width: 1440, height: 900, mobile: false, label: "en-desktop-1440" },
        { width: 390, height: 844, mobile: true, label: "en-phone-390" },
        { width: 320, height: 568, mobile: true, label: "en-phone-320" },
      ]) {
        await session.setViewport({ width: vp.width, height: vp.height, deviceScaleFactor: vp.mobile ? 2 : 1, mobile: vp.mobile });
        await session.waitFor(`window.innerWidth === ${vp.width}`, { timeoutMs: 5000, label: `viewport ${vp.label}` });

        const mainOverflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
        assert.ok(mainOverflow <= 1, `[${vp.label}] Horizontal overflow on main view: ${mainOverflow}px`);

        if (vp.mobile) {
          const topbarCheck = await session.evalJs(`({
            railText: document.getElementById("rail-toggle-btn").textContent.trim(),
            outText: document.getElementById("mobile-output-btn").textContent.trim(),
            setupText: document.getElementById("mobile-setup-btn").textContent.trim(),
            topbarOverflow: document.getElementById("mobile-topbar").scrollWidth - document.getElementById("mobile-topbar").clientWidth,
          })`);
          check(() => assertPlausibleEnglish(topbarCheck.railText, `${vp.label}.railBtn`));
          check(() => assertPlausibleEnglish(topbarCheck.outText, `${vp.label}.outputBtn`));
          check(() => assertPlausibleEnglish(topbarCheck.setupText, `${vp.label}.setupBtn`));
          check(() => assert.ok(topbarCheck.topbarOverflow <= 1, `[${vp.label}] Mobile topbar overflow: ${topbarCheck.topbarOverflow}px`));

          // Check Output drawer in English
          await session.evalJs(`document.getElementById("mobile-output-btn").click()`);
          await session.waitFor(`document.getElementById("output-pane").classList.contains("is-drawer-open")`, {
            timeoutMs: 4000,
            label: `${vp.label} output drawer opens`,
          });
          const drawerOverflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
          assert.ok(drawerOverflow <= 1, `[${vp.label}] Horizontal overflow with Output drawer open: ${drawerOverflow}px`);
          await session.evalJs(`document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }))`);
          await session.waitFor(`!document.getElementById("output-pane").classList.contains("is-drawer-open")`, {
            timeoutMs: 4000,
            label: `${vp.label} output drawer closes`,
          });
        }

        // Open dedicated Settings page at this viewport and verify full-page layout with zero horizontal overflow
        await openSettingsPage(session, { mobile: vp.mobile });
        await revealLanguageSelect(session);
        const settingsOverflow = await session.evalJs(`(() => {
          const page = document.getElementById("settings-page");
          return {
            docOverflow: document.documentElement.scrollWidth - window.innerWidth,
            pageOverflow: page.scrollWidth - page.clientWidth,
            pageWidth: page.getBoundingClientRect().width,
            vw: window.innerWidth,
          };
        })()`);
        assert.ok(settingsOverflow.docOverflow <= 1, `[${vp.label}] Document overflow with Settings page open: ${settingsOverflow.docOverflow}px`);
        assert.ok(settingsOverflow.pageOverflow <= 2, `[${vp.label}] Settings page overflow: ${settingsOverflow.pageOverflow}px`);
        assert.ok(settingsOverflow.pageWidth >= settingsOverflow.vw - 2, `[${vp.label}] Settings page must fill viewport width (${settingsOverflow.pageWidth}/${settingsOverflow.vw})`);
        await closeSettingsPage(session);
      }

      // 9. Switch back EN -> VI on desktop without reload and confirm Vietnamese restores cleanly
      await session.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
      await session.waitFor(`window.innerWidth === 1440`, { timeoutMs: 5000, label: "restore desktop 1440px" });
      await session.evalJs(`document.getElementById("phase-strip").shadowRoot.querySelector('[data-value="translate"]').click()`);
      await session.waitFor(`document.querySelector(".pt-row-speaker")?.textContent === "Narrator"`, {
        label: "English comparison loaded before switching back",
      });
      const narratorAvatar = `document.querySelector('#voice-list [data-role="narrator"] svg').outerHTML`;
      const originalAvatar = await session.evalJs(narratorAvatar);
      assert.equal(await session.evalJs(`document.querySelector(".speaker-pill-text").textContent`), "Narrator");
      assert.equal(await session.evalJs(`document.getElementById("playback-speed-select").getAttribute("label")`), "Playback speed");
      await openSettingsPage(session);
      await switchLocaleViaKeyboard(session, "vi", { label: "studio en->vi" });

      const storedVi = await session.evalJs(`window.localStorage.getItem(${JSON.stringify(LOCALE_STORAGE_KEY)})`);
      assert.equal(storedVi, "vi", `${LOCALE_STORAGE_KEY} must update back to "vi"`);
      await closeSettingsPage(session);

      const viRestored = await snapshotWorkingStudio(session);
      assert.ok(viRestored.lang.toLowerCase().startsWith("vi"));
      const restoredLabels = await session.evalJs(`({
        narrator: document.querySelector(".speaker-pill-text").textContent,
        comparisonSpeaker: document.querySelector(".pt-row-speaker").textContent,
        translationLanguage: Array.from(document.querySelectorAll(".pt-lang-tag")).at(-1).textContent,
        playbackSpeed: document.getElementById("playback-speed-select").getAttribute("label"),
      })`);
      assert.deepEqual(restoredLabels, {
        narrator: "Người kể chuyện", comparisonSpeaker: "Người kể chuyện",
        translationLanguage: "Tiếng Việt", playbackSpeed: "Tốc độ phát",
      });
      assert.equal(await session.evalJs(narratorAvatar), originalAvatar, "The system narrator keeps the same avatar across locales");
      assertRestoredVietnamese(viRestored.voicesHeading, viStudio.voicesHeading, "restored.voicesHeading");
      assertRestoredVietnamese(viRestored.primaryActionLabel, viStudio.primaryActionLabel, "restored.primaryActionLabel");
      for (const [idx, tabText] of viRestored.phaseTabs.entries()) {
        assertRestoredVietnamese(tabText, viStudio.phaseTabs[idx], `restored.phaseTab[${idx}]`);
      }

      await session.captureScreenshot("studio-i18n-complete");
      const consoleErrors = session.getErrors();
      if (consoleErrors.length > 0) {
        softFailures.push(`Console/CSP/runtime errors (${consoleErrors.length}): ${consoleErrors.join(" | ")}`);
      }
      if (softFailures.length > 0) {
        throw new Error(`Studio i18n assertion failures (${softFailures.length}):\n- ${softFailures.join("\n- ")}`);
      }
    },
  );
}

async function run() {
  const failures = [];
  const sessions = [
    ["blocked-storage", runBlockedStorageSession],
    ["empty-and-fallback", runEmptyAndFallbackSession],
    ["working-studio", runWorkingStudioSession],
  ];
  for (const [name, fn] of sessions) {
    try {
      await fn();
      console.log(`SESSION_OK: ${name}`);
    } catch (err) {
      failures.push(`[${name}] ${err && err.stack ? err.stack : String(err)}`);
    }
  }
  if (failures.length > 0) {
    throw new Error(`${failures.length}/${sessions.length} i18n E2E session(s) failed:\n\n${failures.join("\n\n---\n\n")}`);
  }
  console.log("STUDIO_I18N_E2E_OK");
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
