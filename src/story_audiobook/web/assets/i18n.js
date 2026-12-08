"use strict";

/*
 * StoryAudiobook Local Studio i18n Engine (assets/i18n.js)
 *
 * Canonical Vietnamese gettext-style source templates serve as stable msgids.
 * Local JS catalogs register translations via StudioI18n.register({ ... }).
 * No network calls, no reload on switch, no MutationObserver, and no storage
 * writes during initial hydration.
 */
(() => {
  const globalObj = typeof window !== "undefined" ? window : globalThis;
  if (!globalObj) return;
  if (globalObj.StudioI18n && globalObj.StudioI18n.__studioI18nEngine) return;

  const STORAGE_KEY = "story_audiobook_ui_locale";
  const DEFAULT_LOCALE = "vi";
  const SUPPORTED_LOCALES = Object.freeze(["vi", "en"]);
  const EVENT_NAME = "studio:localechange";
  const INTL_LOCALE_TAGS = Object.freeze({
    vi: "vi-VN",
    en: "en-US",
  });
  const PLACEHOLDER_RE = /\{([a-zA-Z0-9_]+)\}/g;

  const catalogs = {
    vi: new Map(),
    en: new Map(),
  };
  const conflicts = [];
  const subscribers = new Set();
  const textState = new WeakMap();
  const attrState = new WeakMap();
  const boundSelects = new WeakSet();
  const pluralRulesCache = new Map();

  let titleState = null;
  let documentApplied = false;

  function normalizeLocale(code) {
    if (typeof code !== "string") return DEFAULT_LOCALE;
    const cleaned = code.trim().toLowerCase();
    if (cleaned === "en") return "en";
    if (cleaned === "vi") return "vi";
    return DEFAULT_LOCALE;
  }

  function readStoredLocale() {
    try {
      const storage = globalObj.localStorage;
      if (!storage || typeof storage.getItem !== "function") return DEFAULT_LOCALE;
      const raw = storage.getItem(STORAGE_KEY);
      if (raw === null || raw === undefined) return DEFAULT_LOCALE;
      return normalizeLocale(raw);
    } catch (_err) {
      return DEFAULT_LOCALE;
    }
  }

  function writeStoredLocale(locale) {
    try {
      const storage = globalObj.localStorage;
      if (!storage || typeof storage.setItem !== "function") return false;
      storage.setItem(STORAGE_KEY, locale);
      return true;
    } catch (_err) {
      return false;
    }
  }

  function normalizeKey(raw) {
    return String(raw ?? "").replace(/\s+/g, " ").trim();
  }

  function entrySignature(value) {
    if (typeof value === "string") return `s:${value}`;
    if (value && typeof value === "object") {
      const keys = Object.keys(value).sort();
      return `o:${keys.map((k) => `${k}=${String(value[k])}`).join("|")}`;
    }
    return `u:${String(value)}`;
  }

  function isValidEntry(value) {
    if (typeof value === "string") return true;
    if (value && typeof value === "object" && !Array.isArray(value)) {
      return typeof value.other === "string" || typeof value.one === "string";
    }
    return false;
  }

  function getCatalog(locale) {
    const target = normalizeLocale(locale);
    if (!catalogs[target]) catalogs[target] = new Map();
    return catalogs[target];
  }

  function register(entriesOrLocale, maybeEntriesOrOptions, maybeOptions) {
    let targetLocale = "en";
    let entries = entriesOrLocale;
    let options = maybeEntriesOrOptions;

    if (typeof entriesOrLocale === "string") {
      targetLocale = normalizeLocale(entriesOrLocale);
      entries = maybeEntriesOrOptions;
      options = maybeOptions;
    } else if (maybeEntriesOrOptions && typeof maybeEntriesOrOptions === "object" && typeof maybeEntriesOrOptions.locale === "string") {
      targetLocale = normalizeLocale(maybeEntriesOrOptions.locale);
    }

    if (!entries || typeof entries !== "object") return api;
    const allowOverride = Boolean(options && options.override);
    const catalog = getCatalog(targetLocale);

    for (const key of Object.keys(entries)) {
      const val = entries[key];
      if (!key || !isValidEntry(val)) continue;
      const stored = typeof val === "string" ? val : Object.freeze({ ...val });
      if (catalog.has(key)) {
        const existing = catalog.get(key);
        if (entrySignature(existing) !== entrySignature(stored)) {
          if (allowOverride) {
            catalog.set(key, stored);
          } else {
            conflicts.push({
              locale: targetLocale,
              key,
              existing,
              incoming: stored,
            });
            if (typeof console !== "undefined" && typeof console.warn === "function") {
              console.warn(`[StudioI18n] Conflicting duplicate key for "${targetLocale}": ${key}`);
            }
          }
        }
        continue;
      }
      catalog.set(key, stored);
    }
    return api;
  }

  function getPluralRule(locale) {
    const tag = INTL_LOCALE_TAGS[locale] || locale;
    if (pluralRulesCache.has(tag)) return pluralRulesCache.get(tag);
    let pr = null;
    try {
      if (typeof Intl !== "undefined" && typeof Intl.PluralRules === "function") {
        pr = new Intl.PluralRules(tag);
      }
    } catch (_err) {
      pr = null;
    }
    pluralRulesCache.set(tag, pr);
    return pr;
  }

  function selectPluralForm(entry, params, locale) {
    const rawCount = params && Object.prototype.hasOwnProperty.call(params, "count")
      ? Number(params.count)
      : NaN;
    if (Number.isFinite(rawCount)) {
      if (rawCount === 0 && typeof entry.zero === "string") {
        return entry.zero;
      }
      const pr = getPluralRule(locale);
      const category = pr ? pr.select(rawCount) : (rawCount === 1 ? "one" : "other");
      if (typeof entry[category] === "string") return entry[category];
    }
    if (typeof entry.other === "string") return entry.other;
    if (typeof entry.one === "string") return entry.one;
    return "";
  }

  function interpolate(template, params) {
    if (!params || typeof params !== "object") return template;
    return template.replace(PLACEHOLDER_RE, (match, name) => {
      if (Object.prototype.hasOwnProperty.call(params, name)) {
        const val = params[name];
        if (val !== undefined && val !== null) return String(val);
      }
      return match;
    });
  }

  let currentLocale = readStoredLocale();

  function t(source, params = {}) {
    if (source === null || source === undefined) return "";
    const key = String(source);
    let template = key;

    const catalog = catalogs[currentLocale];
    if (catalog && catalog.has(key)) {
      const entry = catalog.get(key);
      if (typeof entry === "string") {
        template = entry;
      } else if (entry && typeof entry === "object") {
        template = selectPluralForm(entry, params, currentLocale) || key;
      }
    }
    return interpolate(template, params);
  }

  function number(value, options) {
    const num = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(num)) return String(value ?? "");
    const tag = INTL_LOCALE_TAGS[currentLocale] || currentLocale;
    try {
      if (typeof Intl !== "undefined" && typeof Intl.NumberFormat === "function") {
        return new Intl.NumberFormat(tag, options).format(num);
      }
    } catch (_err) {
      // Fallback below.
    }
    return String(num);
  }

  function date(value, options) {
    const d = value instanceof Date ? value : new Date(value);
    if (!(d instanceof Date) || Number.isNaN(d.getTime())) {
      return String(value ?? "");
    }
    const tag = INTL_LOCALE_TAGS[currentLocale] || currentLocale;
    try {
      if (typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function") {
        return new Intl.DateTimeFormat(tag, options).format(d);
      }
    } catch (_err) {
      // Fallback below.
    }
    return d.toISOString();
  }

  function syncDocumentLang() {
    if (typeof document === "undefined" || !document) return;
    const html = document.documentElement;
    if (!html) return;
    try {
      if (typeof html.setAttribute === "function") {
        html.setAttribute("lang", currentLocale);
      } else {
        html.lang = currentLocale;
      }
      if (html.dataset) {
        html.dataset.uiLocale = currentLocale;
      }
    } catch (_err) {
      // Ignore in minimal document stubs.
    }
  }

  function clearPendingPaintClass() {
    if (typeof document === "undefined" || !document) return;
    const html = document.documentElement;
    if (html && html.classList && typeof html.classList.remove === "function") {
      html.classList.remove("i18n-pending");
    }
  }

  function applyTextElement(el, explicitKey) {
    if (!el || typeof el.textContent === "undefined") return false;
    // Never wipe child elements (icons, inputs, code spans, etc.)
    if (el.children && el.children.length > 0) return false;

    const currentText = normalizeKey(el.textContent);
    let record = textState.get(el);
    if (!record) {
      const key = explicitKey ? normalizeKey(explicitKey) : currentText;
      if (!key) return false;
      record = { key, lastWritten: currentText };
      textState.set(el, record);
    } else if (currentText !== record.lastWritten) {
      // App code dynamically changed this element's text; preserve dynamic value.
      return false;
    }

    const translated = t(record.key);
    if (el.textContent !== translated) {
      el.textContent = translated;
    }
    record.lastWritten = normalizeKey(translated);
    return true;
  }

  function applyElementAttributes(el, attrNames) {
    if (!el || typeof el.getAttribute !== "function" || typeof el.setAttribute !== "function") return;
    let map = attrState.get(el);
    if (!map) {
      map = new Map();
      attrState.set(el, map);
    }

    for (const rawName of attrNames) {
      const attrName = rawName.trim();
      if (!attrName) continue;
      const currentVal = el.getAttribute(attrName);
      let record = map.get(attrName);
      if (!record) {
        if (currentVal === null || currentVal === undefined || !currentVal.trim()) continue;
        record = { key: normalizeKey(currentVal), lastWritten: normalizeKey(currentVal) };
        map.set(attrName, record);
      } else if (normalizeKey(currentVal) !== record.lastWritten) {
        // App code dynamically updated this attribute; preserve dynamic value.
        continue;
      }

      const translated = t(record.key);
      if (currentVal !== translated) {
        el.setAttribute(attrName, translated);
      }
      record.lastWritten = normalizeKey(translated);

      // Keep already-finished <sakuga-progress> done badge in sync on live switch.
      if (attrName === "done-label" && el.tagName === "SAKUGA-PROGRESS" && el.done && el.pct) {
        el.lastPct = translated;
        el.pct.textContent = translated;
      }
    }
  }

  function syncShadowTabs(tabsEl) {
    if (!tabsEl) return;
    applyElementAttributes(tabsEl, ["label"]);

    const options = typeof tabsEl.querySelectorAll === "function"
      ? Array.from(tabsEl.querySelectorAll("option"))
      : [];
    const byValue = new Map();
    options.forEach((opt, idx) => {
      applyTextElement(opt);
      const val = opt.getAttribute("value") || String(idx);
      byValue.set(val, opt.textContent);
    });

    const sr = tabsEl.shadowRoot;
    if (!sr || typeof sr.querySelector !== "function") return;
    const tablist = sr.querySelector('[role="tablist"]');
    const labelAttr = typeof tabsEl.getAttribute === "function" ? tabsEl.getAttribute("label") : "";
    if (tablist && labelAttr && typeof tablist.setAttribute === "function") {
      tablist.setAttribute("aria-label", labelAttr);
    }
    const buttons = typeof sr.querySelectorAll === "function"
      ? Array.from(sr.querySelectorAll('button[role="tab"]'))
      : [];
    buttons.forEach((btn, idx) => {
      const val = btn.dataset && btn.dataset.value !== undefined ? btn.dataset.value : String(idx);
      const nextText = byValue.has(val) ? byValue.get(val) : (options[idx] ? options[idx].textContent : null);
      if (nextText !== null && nextText !== undefined && btn.textContent !== nextText) {
        btn.textContent = nextText;
      }
    });
    if (typeof tabsEl.go === "function" && Array.isArray(tabsEl.tabs) && tabsEl.tabs.length > 0) {
      const curIdx = Number.isFinite(tabsEl.selected) && tabsEl.selected >= 0 ? tabsEl.selected : 0;
      tabsEl.go(curIdx, true);
    }
  }

  function syncDocumentTitle(root) {
    if (typeof document === "undefined" || !document || root !== document) return;
    const titleEl = typeof document.querySelector === "function"
      ? document.querySelector("title[data-i18n]")
      : null;
    const rawCurrent = typeof document.title === "string" ? document.title : (titleEl ? titleEl.textContent : "");
    const normalizedCurrent = normalizeKey(rawCurrent);

    if (!titleState) {
      const attrKey = titleEl && typeof titleEl.getAttribute === "function"
        ? normalizeKey(titleEl.getAttribute("data-i18n"))
        : "";
      const key = attrKey || normalizedCurrent;
      if (!key) return;
      titleState = { key, lastWritten: normalizedCurrent };
    } else if (normalizedCurrent && normalizedCurrent !== titleState.lastWritten) {
      // Dynamic title set elsewhere; preserve it.
      return;
    }

    const translated = t(titleState.key);
    if (titleEl && titleEl.textContent !== translated) {
      titleEl.textContent = translated;
    }
    if (typeof document.title === "string" && document.title !== translated) {
      document.title = translated;
    }
    titleState.lastWritten = normalizeKey(translated);
  }

  function bindAndSyncLocaleSelect(root) {
    if (!root) return;
    let selectEl = null;
    if (typeof root.getElementById === "function") {
      selectEl = root.getElementById("ui-language-select");
    } else if (typeof root.querySelector === "function") {
      selectEl = root.querySelector("#ui-language-select");
    }
    if (!selectEl) return;

    if (!boundSelects.has(selectEl) && typeof selectEl.addEventListener === "function") {
      boundSelects.add(selectEl);
      selectEl.addEventListener("change", () => {
        setLocale(selectEl.value);
      });
    }
    if (selectEl.value !== currentLocale) {
      selectEl.value = currentLocale;
    }
  }

  function apply(root) {
    const target = root || (typeof document !== "undefined" ? document : null);
    syncDocumentLang();

    if (!target) {
      clearPendingPaintClass();
      return api;
    }

    if (typeof target.querySelectorAll !== "function") {
      bindAndSyncLocaleSelect(target);
      if (target === (typeof document !== "undefined" ? document : null)) {
        syncDocumentTitle(target);
        clearPendingPaintClass();
      }
      return api;
    }

    const touchedSelects = new Set();
    const touchedStudioTabs = new Set();

    const collectMatches = (selector) => {
      const list = [];
      if (typeof target.matches === "function" && target.matches(selector)) {
        list.push(target);
      }
      const found = target.querySelectorAll(selector);
      for (const node of found) list.push(node);
      return list;
    };

    // 1) Explicit text nodes: [data-i18n]
    const textNodes = collectMatches("[data-i18n]");
    for (const el of textNodes) {
      if (el.tagName === "TITLE") continue;
      const explicitKey = typeof el.getAttribute === "function" ? el.getAttribute("data-i18n") : "";
      const changed = applyTextElement(el, explicitKey);
      if (changed && el.tagName === "OPTION") {
        const parentSelect = el.parentElement;
        if (parentSelect && typeof parentSelect._syncOptionsIfNeeded === "function") {
          touchedSelects.add(parentSelect);
        }
      }
      if (changed && typeof el.closest === "function") {
        const studioTabs = el.closest("sakuga-studio-tabs");
        if (studioTabs) touchedStudioTabs.add(studioTabs);
      }
    }

    // 2) Explicit parent-scoped text targets: [data-i18n-targets]
    const targetContainers = collectMatches("[data-i18n-targets]");
    for (const container of targetContainers) {
      const rawSelectors = typeof container.getAttribute === "function"
        ? container.getAttribute("data-i18n-targets") || ""
        : "";
      for (const selector of rawSelectors.split(",")) {
        const trimmed = selector.trim();
        if (!trimmed || typeof container.querySelector !== "function") continue;
        const child = container.querySelector(trimmed);
        if (child) applyTextElement(child);
      }
    }

    // 3) Explicit attribute markers: [data-i18n-attrs]
    const attrNodes = collectMatches("[data-i18n-attrs]");
    for (const el of attrNodes) {
      const rawAttrs = typeof el.getAttribute === "function"
        ? el.getAttribute("data-i18n-attrs") || ""
        : "";
      if (!rawAttrs) continue;
      applyElementAttributes(el, rawAttrs.split(","));
    }

    // 4) Explicit shadow-backed <sakuga-tabs> targets: [data-i18n-tabs]
    const tabHosts = collectMatches("[data-i18n-tabs]");
    for (const host of tabHosts) {
      const id = typeof host.getAttribute === "function"
        ? (host.getAttribute("data-i18n-tabs") || "").trim()
        : "";
      let tabsEl = null;
      if (id && typeof document !== "undefined" && typeof document.getElementById === "function") {
        tabsEl = document.getElementById(id);
      }
      if (!tabsEl && typeof host.querySelector === "function") {
        tabsEl = host.querySelector("sakuga-tabs");
      }
      if (tabsEl) syncShadowTabs(tabsEl);
    }

    // 5) Synchronously flush shadow <sakuga-select> options and <sakuga-studio-tabs> ink bar
    for (const sel of touchedSelects) {
      sel._syncOptionsIfNeeded();
    }
    for (const tabsEl of touchedStudioTabs) {
      if (tabsEl.ready && typeof tabsEl._selectByKey === "function") {
        tabsEl._selectByKey(tabsEl.value, { user: false, focusTab: false });
      }
    }

    // 6) Sync native #ui-language-select control and document title
    bindAndSyncLocaleSelect(target);
    if (typeof document !== "undefined" && target === document) {
      documentApplied = true;
      syncDocumentTitle(target);
      clearPendingPaintClass();
    }

    return api;
  }

  function dispatchLocaleChange(next, prev) {
    for (const listener of Array.from(subscribers)) {
      try {
        listener(next, prev);
      } catch (_err) {
        // Keep other listeners running.
      }
    }

    if (typeof globalObj.dispatchEvent === "function") {
      try {
        let ev;
        if (typeof globalObj.CustomEvent === "function") {
          ev = new globalObj.CustomEvent(EVENT_NAME, {
            detail: { locale: next, previousLocale: prev },
          });
        } else if (typeof CustomEvent === "function") {
          ev = new CustomEvent(EVENT_NAME, {
            detail: { locale: next, previousLocale: prev },
          });
        } else if (typeof Event === "function") {
          ev = new Event(EVENT_NAME);
          ev.detail = { locale: next, previousLocale: prev };
        } else {
          ev = { type: EVENT_NAME, detail: { locale: next, previousLocale: prev } };
        }
        globalObj.dispatchEvent(ev);
      } catch (_err) {
        // Ignore in minimal event stubs.
      }
    }
  }

  function setLocale(code, options = {}) {
    const prev = currentLocale;
    const next = normalizeLocale(code);
    currentLocale = next;

    if (!options || options.persist !== false) {
      writeStoredLocale(next);
    }

    if (typeof document !== "undefined" && document) {
      apply(document);
    } else {
      syncDocumentLang();
    }

    if (next !== prev || (options && options.force)) {
      dispatchLocaleChange(next, prev);
    }
    return currentLocale;
  }

  function subscribe(listener) {
    if (typeof listener !== "function") return () => {};
    subscribers.add(listener);
    return () => {
      subscribers.delete(listener);
    };
  }

  function has(source, locale = "en") {
    const catalog = catalogs[normalizeLocale(locale)];
    return Boolean(catalog && catalog.has(String(source ?? "")));
  }

  function getConflicts() {
    return conflicts.map((item) => ({ ...item }));
  }

  const api = {
    __studioI18nEngine: true,
    STORAGE_KEY,
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    EVENT_NAME,
    get locale() {
      return currentLocale;
    },
    set locale(code) {
      setLocale(code);
    },
    t,
    number,
    date,
    register,
    setLocale,
    apply,
    subscribe,
    has,
    getConflicts,
  };

  globalObj.StudioI18n = api;

  // Immediate pre-paint setup: set <html lang> and prevent obvious flash if saved EN.
  // Never writes to localStorage during hydration.
  syncDocumentLang();
  if (typeof document !== "undefined" && document) {
    const html = document.documentElement;
    if (
      currentLocale !== DEFAULT_LOCALE &&
      document.readyState === "loading" &&
      html &&
      html.classList &&
      typeof html.classList.add === "function"
    ) {
      html.classList.add("i18n-pending");
    }

    if (typeof document.addEventListener === "function") {
      if (document.readyState === "loading") {
        document.addEventListener(
          "DOMContentLoaded",
          () => {
            if (!documentApplied) {
              apply(document);
            } else {
              clearPendingPaintClass();
            }
          },
          { once: true }
        );
      } else {
        clearPendingPaintClass();
      }
    }
  }
})();
