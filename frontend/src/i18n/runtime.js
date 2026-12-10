/*
 * StoryAudiobook Local Studio i18n Runtime Engine (frontend/src/i18n/runtime.js)
 *
 * Per-instance, zero-global-singleton i18n runtime preserving StudioI18n
 * semantics: canonical Vietnamese gettext-style msgids, Intl pluralization,
 * number/date formatting, dynamic catalog registration (including batch),
 * DOM & shadow custom-control apply(), React useSyncExternalStore snapshot/
 * subscribe contract, locale generation staleness guards, pre-paint anti-flash,
 * and deterministic .dispose() cleanup.
 */

import { resolveCatalogSpecs } from "./catalogs/index.js";
import {
  DEFAULT_LOCALE,
  EVENT_NAME,
  INTL_LOCALE_TAGS,
  PENDING_PAINT_CLASS,
  STORAGE_KEY,
  SUPPORTED_LOCALES,
  applyPrepaintLocale,
  clearPendingPaintClass,
  normalizeLocale,
  readStoredLocale,
  resolveDocument,
  resolveStorage,
  resolveWindow,
  syncDocumentLang,
  writeStoredLocale,
} from "./prepaint.js";

const PLACEHOLDER_RE = /\{([a-zA-Z0-9_]+)\}/g;

export function normalizeI18nKey(raw) {
  return String(raw ?? "").replace(/\s+/g, " ").trim();
}

const normalizeKey = normalizeI18nKey;

/**
 * Synchronously flush light-DOM <option> text/label updates into a
 * <sakuga-select> shadow root (supports both React-backed and legacy builds).
 */
export function syncSakugaSelectShadow(selectEl) {
  if (!selectEl) return;
  if (selectEl._bridge && typeof selectEl._bridge.syncOptionsIfNeeded === "function") {
    selectEl._bridge.syncOptionsIfNeeded(false);
  } else if (typeof selectEl._syncOptionsIfNeeded === "function") {
    selectEl._syncOptionsIfNeeded();
  }
}

/**
 * Mirror light-DOM label and <option> labels into a vendor <sakuga-tabs>
 * shadow root and snap its active indicator without mutating light DOM.
 */
export function syncSakugaTabsShadow(tabsEl) {
  if (!tabsEl) return;
  const sr = tabsEl.shadowRoot;
  if (!sr || typeof sr.querySelector !== "function") return;
  const tablist = sr.querySelector('[role="tablist"]');
  const labelAttr = typeof tabsEl.getAttribute === "function" ? tabsEl.getAttribute("label") : "";
  if (tablist && labelAttr && typeof tablist.setAttribute === "function") {
    tablist.setAttribute("aria-label", labelAttr);
  }
  const options =
    typeof tabsEl.querySelectorAll === "function"
      ? Array.from(tabsEl.querySelectorAll("option"))
      : [];
  const byValue = new Map();
  options.forEach((opt, idx) => {
    const val =
      (typeof opt.getAttribute === "function" ? opt.getAttribute("value") : "") || String(idx);
    byValue.set(val, opt.textContent);
  });
  const buttons =
    typeof sr.querySelectorAll === "function"
      ? Array.from(sr.querySelectorAll('button[role="tab"]'))
      : [];
  buttons.forEach((btn, idx) => {
    const val = btn.dataset && btn.dataset.value !== undefined ? btn.dataset.value : String(idx);
    const nextText = byValue.has(val)
      ? byValue.get(val)
      : options[idx]
        ? options[idx].textContent
        : null;
    if (nextText !== null && nextText !== undefined && btn.textContent !== nextText) {
      btn.textContent = nextText;
    }
  });
  if (typeof tabsEl.go === "function" && Array.isArray(tabsEl.tabs) && tabsEl.tabs.length > 0) {
    const curIdx = Number.isFinite(tabsEl.selected) && tabsEl.selected >= 0 ? tabsEl.selected : 0;
    tabsEl.go(curIdx, true);
  }
}

/**
 * Synchronously re-measure and snap the ink indicator on <sakuga-studio-tabs>
 * after its light-DOM tab labels change length on a locale switch.
 */
export function syncSakugaStudioTabsShadow(tabsEl) {
  if (!tabsEl || !tabsEl.ready) return;
  if (tabsEl._bridge && typeof tabsEl._bridge.selectByKey === "function") {
    tabsEl._bridge.selectByKey(tabsEl.value, { user: false, focusTab: false });
  } else if (typeof tabsEl._selectByKey === "function") {
    tabsEl._selectByKey(tabsEl.value, { user: false, focusTab: false });
  }
}

/**
 * Keep an already-completed vendor <sakuga-progress> done badge in sync when
 * `done-label` changes on a live locale switch.
 */
export function syncSakugaProgressDoneLabel(progEl, doneLabel) {
  if (
    progEl &&
    progEl.tagName === "SAKUGA-PROGRESS" &&
    progEl.done &&
    progEl.pct &&
    doneLabel !== undefined &&
    doneLabel !== null
  ) {
    const text = String(doneLabel);
    progEl.lastPct = text;
    progEl.pct.textContent = text;
  }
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

export function interpolate(template, params) {
  if (!params || typeof params !== "object") return String(template ?? "");
  return String(template ?? "").replace(PLACEHOLDER_RE, (match, name) => {
    if (Object.prototype.hasOwnProperty.call(params, name)) {
      const val = params[name];
      if (val !== undefined && val !== null) return String(val);
    }
    return match;
  });
}

export function formatNumber(value, locale = DEFAULT_LOCALE, options) {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return String(value ?? "");
  const normalized = normalizeLocale(locale);
  const tag = INTL_LOCALE_TAGS[normalized] || normalized;
  try {
    if (typeof Intl !== "undefined" && typeof Intl.NumberFormat === "function") {
      return new Intl.NumberFormat(tag, options).format(num);
    }
  } catch (_err) {
    // Fallback below.
  }
  return String(num);
}

export function formatDate(value, locale = DEFAULT_LOCALE, options) {
  const d = value instanceof Date ? value : new Date(value);
  if (!(d instanceof Date) || Number.isNaN(d.getTime())) {
    return String(value ?? "");
  }
  const normalized = normalizeLocale(locale);
  const tag = INTL_LOCALE_TAGS[normalized] || normalized;
  try {
    if (typeof Intl !== "undefined" && typeof Intl.DateTimeFormat === "function") {
      return new Intl.DateTimeFormat(tag, options).format(d);
    }
  } catch (_err) {
    // Fallback below.
  }
  return d.toISOString();
}

function makeSnapshot(locale, revision, localeGeneration, version) {
  const normalized = normalizeLocale(locale);
  return Object.freeze({
    locale: normalized,
    intlLocale: INTL_LOCALE_TAGS[normalized] || normalized,
    isDefault: normalized === DEFAULT_LOCALE,
    revision,
    localeGeneration,
    version,
  });
}

/**
 * Pure, stateless standalone fallback usable in isolated tests or components
 * rendered outside a StudioI18nProvider without relying on any global singleton.
 */
export function createStandaloneFallback(locale = DEFAULT_LOCALE) {
  const fixedLocale = normalizeLocale(locale);
  const fixedSnapshot = makeSnapshot(fixedLocale, 0, 0, 0);
  const noopUnsub = () => {};

  const fallback = {
    __studioI18nEngine: false,
    __studioI18nFallback: true,
    STORAGE_KEY,
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    EVENT_NAME,
    get locale() {
      return fixedLocale;
    },
    t(source, params = {}) {
      if (source === null || source === undefined) return "";
      return interpolate(String(source), params);
    },
    translateForLocale(_locale, source, params = {}) {
      if (source === null || source === undefined) return "";
      return interpolate(String(source), params);
    },
    number(value, options) {
      return formatNumber(value, fixedLocale, options);
    },
    date(value, options) {
      return formatDate(value, fixedLocale, options);
    },
    register() {
      return fallback;
    },
    registerCatalog() {
      return fallback;
    },
    setLocale() {
      return fixedLocale;
    },
    apply() {
      return fallback;
    },
    syncDocumentMeta() {
      return fallback;
    },
    registerReactRoot() {
      return noopUnsub;
    },
    registerReactNode() {
      return noopUnsub;
    },
    isReactManaged() {
      return false;
    },
    setFlushSync() {
      return noopUnsub;
    },
    subscribe() {
      return noopUnsub;
    },
    getSnapshot() {
      return fixedSnapshot;
    },
    getServerSnapshot() {
      return fixedSnapshot;
    },
    has() {
      return false;
    },
    getConflicts() {
      return [];
    },
    getCatalogEntries() {
      return {};
    },
    getLocaleGeneration() {
      return 0;
    },
    isCurrentLocaleGeneration(gen) {
      return gen === 0;
    },
    getLocaleHeader() {
      return { "X-Studio-Locale": fixedLocale };
    },
    prepaint() {
      return { locale: fixedLocale, pendingApplied: false, clearPending() {} };
    },
    dispose() {},
    isDisposed() {
      return false;
    },
  };

  return Object.freeze(fallback);
}

export const STANDALONE_FALLBACK = createStandaloneFallback(DEFAULT_LOCALE);

/**
 * Create an isolated per-instance Studio i18n runtime.
 *
 * @param {object} [services]
 * @param {Window|null} [services.window] Host window or event target (pass null to isolate).
 * @param {Document|null} [services.document] Host document (pass null for headless/SSR).
 * @param {Storage|null} [services.storage] Persistence storage (defaults safely to window.localStorage).
 * @param {Console|null} [services.console] Logger for conflict warnings.
 * @param {string} [services.initialLocale] Explicit initial locale (skips storage read if given).
 * @param {string} [services.serverLocale] Snapshot locale used by getServerSnapshot() during SSR/hydration (default "vi").
 * @param {Array|object|string|boolean|null} [services.catalogs] Initial catalogs to load (default: all 5 built-in catalogs).
 * @param {boolean} [services.prepaint] Apply immediate pre-paint <html lang> & anti-flash class (default: true).
 * @param {boolean} [services.exposeGlobal] Attach instance to services.window.StudioI18n and clean up on dispose (default: false).
 * @param {boolean} [services.autoBindSelect] Bind #ui-language-select inside apply() (default: true).
 */
export function createI18n(services = {}) {
  const opts = services && typeof services === "object" ? services : {};
  const win = resolveWindow(opts);
  const doc = resolveDocument(opts, win);
  const storage = resolveStorage(opts, win);
  const logger = Object.prototype.hasOwnProperty.call(opts, "console")
    ? opts.console
    : typeof console !== "undefined"
      ? console
      : null;

  const autoBindSelect = opts.autoBindSelect !== false;
  const serverLocale = normalizeLocale(opts.serverLocale ?? DEFAULT_LOCALE);
  const serverSnapshot = makeSnapshot(serverLocale, 0, 0, 0);

  const catalogs = {
    vi: new Map(),
    en: new Map(),
  };
  const conflicts = [];
  const localeSubscribers = new Set();
  const catalogSubscribers = new Set();
  const textState = new WeakMap();
  const attrState = new WeakMap();
  const reactManagedRoots = new WeakSet();
  const reactManagedNodes = new WeakSet();
  const boundSelectListeners = new Map();
  const pluralRulesCache = new Map();

  let titleState = null;
  let documentApplied = false;
  let disposed = false;
  let pendingPaintOwned = false;
  let domContentLoadedHandler = null;
  let exposedOnWindow = false;
  let flushSyncRunner = null;
  let flushingLocale = false;

  let currentLocale =
    opts.initialLocale !== undefined
      ? normalizeLocale(opts.initialLocale)
      : readStoredLocale(storage);
  let catalogRevision = 0;
  let localeGeneration = 0;
  let snapshotVersion = 0;
  let currentSnapshot = makeSnapshot(
    currentLocale,
    catalogRevision,
    localeGeneration,
    snapshotVersion
  );

  function refreshSnapshot() {
    snapshotVersion += 1;
    currentSnapshot = makeSnapshot(
      currentLocale,
      catalogRevision,
      localeGeneration,
      snapshotVersion
    );
    return currentSnapshot;
  }

  function getCatalogMap(locale) {
    const target = normalizeLocale(locale);
    if (!catalogs[target]) catalogs[target] = new Map();
    return catalogs[target];
  }

  function notifyCatalogSubscribers() {
    const notify = () => {
      for (const listener of Array.from(catalogSubscribers)) {
        try {
          listener(currentLocale, currentLocale);
        } catch (_err) {
          // Keep other listeners running.
        }
      }
    };
    if (flushSyncRunner && !flushingLocale) {
      flushingLocale = true;
      try {
        flushSyncRunner(notify);
      } finally {
        flushingLocale = false;
      }
    } else {
      notify();
    }
  }

  function register(entriesOrLocale, maybeEntriesOrOptions, maybeOptions) {
    if (disposed) return api;

    let targetLocale = "en";
    let entries = entriesOrLocale;
    let regOptions = maybeEntriesOrOptions;

    if (typeof entriesOrLocale === "string") {
      targetLocale = normalizeLocale(entriesOrLocale);
      entries = maybeEntriesOrOptions;
      regOptions = maybeOptions;
    } else if (
      maybeEntriesOrOptions &&
      typeof maybeEntriesOrOptions === "object" &&
      typeof maybeEntriesOrOptions.locale === "string"
    ) {
      targetLocale = normalizeLocale(maybeEntriesOrOptions.locale);
    }

    if (!entries || typeof entries !== "object") return api;
    const allowOverride = Boolean(regOptions && regOptions.override);
    const catalog = getCatalogMap(targetLocale);
    let mutated = false;

    for (const key of Object.keys(entries)) {
      const val = entries[key];
      if (!key || !isValidEntry(val)) continue;
      const stored = typeof val === "string" ? val : Object.freeze({ ...val });
      if (catalog.has(key)) {
        const existing = catalog.get(key);
        if (entrySignature(existing) !== entrySignature(stored)) {
          if (allowOverride) {
            catalog.set(key, stored);
            mutated = true;
          } else {
            conflicts.push({
              locale: targetLocale,
              key,
              existing,
              incoming: stored,
            });
            if (logger && typeof logger.warn === "function") {
              logger.warn(`[StudioI18n] Conflicting duplicate key for "${targetLocale}": ${key}`);
            }
          }
        }
        continue;
      }
      catalog.set(key, stored);
      mutated = true;
    }

    if (mutated) {
      catalogRevision += 1;
      refreshSnapshot();
      notifyCatalogSubscribers();
    }
    return api;
  }

  function registerCatalog(spec, regOptions = {}) {
    if (disposed) return api;
    const items = resolveCatalogSpecs(spec);
    for (const item of items) {
      register(item.locale, item.entries, {
        override: Boolean(regOptions.override || item.override),
      });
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
    const rawCount =
      params && Object.prototype.hasOwnProperty.call(params, "count")
        ? Number(params.count)
        : NaN;
    if (Number.isFinite(rawCount)) {
      if (rawCount === 0 && typeof entry.zero === "string") {
        return entry.zero;
      }
      const pr = getPluralRule(locale);
      const category = pr ? pr.select(rawCount) : rawCount === 1 ? "one" : "other";
      if (typeof entry[category] === "string") return entry[category];
    }
    if (typeof entry.other === "string") return entry.other;
    if (typeof entry.one === "string") return entry.one;
    return "";
  }

  function translateForLocale(locale, source, params = {}) {
    if (source === null || source === undefined) return "";
    const key = String(source);
    const targetLocale = normalizeLocale(locale);
    let template = key;

    const catalog = catalogs[targetLocale];
    if (catalog && catalog.has(key)) {
      const entry = catalog.get(key);
      if (typeof entry === "string") {
        template = entry;
      } else if (entry && typeof entry === "object") {
        template = selectPluralForm(entry, params, targetLocale) || key;
      }
    }
    return interpolate(template, params);
  }

  function t(source, params = {}) {
    return translateForLocale(currentLocale, source, params);
  }

  function number(value, formatOptions) {
    return formatNumber(value, currentLocale, formatOptions);
  }

  function date(value, formatOptions) {
    return formatDate(value, currentLocale, formatOptions);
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
    if (!el || typeof el.getAttribute !== "function" || typeof el.setAttribute !== "function") {
      return;
    }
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
      if (attrName === "done-label") {
        syncSakugaProgressDoneLabel(el, translated);
      }
    }
  }

  function registerReactRoot(node) {
    if (!node || typeof node !== "object") return () => {};
    reactManagedRoots.add(node);
    return () => {
      reactManagedRoots.delete(node);
    };
  }

  function registerReactNode(node) {
    if (!node || typeof node !== "object") return () => {};
    reactManagedNodes.add(node);
    return () => {
      reactManagedNodes.delete(node);
    };
  }

  function isReactManaged(node) {
    if (!node || typeof node !== "object") return false;
    if (reactManagedNodes.has(node) || reactManagedRoots.has(node)) return true;
    if (
      (typeof node.getAttribute === "function" &&
        node.getAttribute("data-i18n-react-controlled") === "true") ||
      Boolean(node.dataset && node.dataset.i18nReactControlled === "true")
    ) {
      return true;
    }
    let cur = node.parentNode;
    while (cur) {
      if (reactManagedRoots.has(cur)) return true;
      cur = cur.parentNode;
    }
    return false;
  }

  function setFlushSync(runner) {
    const fn = typeof runner === "function" ? runner : null;
    flushSyncRunner = fn;
    return () => {
      if (flushSyncRunner === fn) {
        flushSyncRunner = null;
      }
    };
  }

  function syncShadowTabs(tabsEl) {
    if (!tabsEl) return;
    if (!isReactManaged(tabsEl)) {
      applyElementAttributes(tabsEl, ["label"]);

      const options =
        typeof tabsEl.querySelectorAll === "function"
          ? Array.from(tabsEl.querySelectorAll("option"))
          : [];
      options.forEach((opt) => {
        if (!isReactManaged(opt)) {
          applyTextElement(opt);
        }
      });
    }

    syncSakugaTabsShadow(tabsEl);
  }

  function syncDocumentTitle(root) {
    if (!doc || root !== doc) return;
    const titleEl =
      typeof doc.querySelector === "function" ? doc.querySelector("title[data-i18n]") : null;
    const rawCurrent =
      typeof doc.title === "string" ? doc.title : titleEl ? titleEl.textContent : "";
    const normalizedCurrent = normalizeKey(rawCurrent);

    if (!titleState) {
      const attrKey =
        titleEl && typeof titleEl.getAttribute === "function"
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
    if (typeof doc.title === "string" && doc.title !== translated) {
      doc.title = translated;
    }
    titleState.lastWritten = normalizeKey(translated);
  }

  function bindAndSyncLocaleSelect(root) {
    if (!root || !autoBindSelect) return;
    let selectEl = null;
    if (typeof root.getElementById === "function") {
      selectEl = root.getElementById("ui-language-select");
    } else if (typeof root.querySelector === "function") {
      selectEl = root.querySelector("#ui-language-select");
    }
    if (!selectEl) return;

    const isReactControlled = isReactManaged(selectEl);

    if (
      !isReactControlled &&
      !boundSelectListeners.has(selectEl) &&
      typeof selectEl.addEventListener === "function"
    ) {
      const onChange = () => {
        if (!disposed) {
          setLocale(selectEl.value);
        }
      };
      boundSelectListeners.set(selectEl, onChange);
      selectEl.addEventListener("change", onChange);
    }

    if (!isReactControlled && selectEl.value !== currentLocale) {
      selectEl.value = currentLocale;
    }
  }

  function clearPending() {
    clearPendingPaintClass(doc);
    pendingPaintOwned = false;
  }

  function syncDocumentMeta() {
    if (disposed) return api;
    syncDocumentLang(doc, currentLocale);
    if (doc) {
      documentApplied = true;
      syncDocumentTitle(doc);
    }
    clearPending();
    return api;
  }

  function apply(root) {
    if (disposed) return api;
    const target = root || doc;
    syncDocumentLang(doc, currentLocale);

    if (!target) {
      clearPending();
      return api;
    }

    if (typeof target.querySelectorAll !== "function") {
      bindAndSyncLocaleSelect(target);
      if (target === doc) {
        documentApplied = true;
        syncDocumentTitle(target);
        clearPending();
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

    // 1) Explicit text nodes: [data-i18n] (skipping React-owned subtrees)
    const textNodes = collectMatches("[data-i18n]");
    for (const el of textNodes) {
      if (el.tagName === "TITLE" || isReactManaged(el)) continue;
      const explicitKey = typeof el.getAttribute === "function" ? el.getAttribute("data-i18n") : "";
      const changed = applyTextElement(el, explicitKey);
      if (changed && el.tagName === "OPTION") {
        const parentSelect = el.parentElement;
        if (
          parentSelect &&
          (typeof parentSelect._syncOptionsIfNeeded === "function" ||
            (parentSelect._bridge && typeof parentSelect._bridge.syncOptionsIfNeeded === "function"))
        ) {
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
      if (isReactManaged(container)) continue;
      const rawSelectors =
        typeof container.getAttribute === "function"
          ? container.getAttribute("data-i18n-targets") || ""
          : "";
      for (const selector of rawSelectors.split(",")) {
        const trimmed = selector.trim();
        if (!trimmed || typeof container.querySelector !== "function") continue;
        const child = container.querySelector(trimmed);
        if (child && !isReactManaged(child)) applyTextElement(child);
      }
    }

    // 3) Explicit attribute markers: [data-i18n-attrs]
    const attrNodes = collectMatches("[data-i18n-attrs]");
    for (const el of attrNodes) {
      if (isReactManaged(el)) continue;
      const rawAttrs =
        typeof el.getAttribute === "function" ? el.getAttribute("data-i18n-attrs") || "" : "";
      if (!rawAttrs) continue;
      applyElementAttributes(el, rawAttrs.split(","));
    }

    // 4) Explicit shadow-backed <sakuga-tabs> targets: [data-i18n-tabs]
    const tabHosts = collectMatches("[data-i18n-tabs]");
    for (const host of tabHosts) {
      const id =
        typeof host.getAttribute === "function"
          ? (host.getAttribute("data-i18n-tabs") || "").trim()
          : "";
      let tabsEl = null;
      if (id && typeof target.getElementById === "function") {
        tabsEl = target.getElementById(id);
      }
      if (!tabsEl && id && doc && typeof doc.getElementById === "function") {
        tabsEl = doc.getElementById(id);
      }
      if (!tabsEl && typeof host.querySelector === "function") {
        tabsEl = host.querySelector("sakuga-tabs");
      }
      if (tabsEl && !isReactManaged(tabsEl)) syncShadowTabs(tabsEl);
    }

    // 5) Synchronously flush shadow <sakuga-select> options and <sakuga-studio-tabs> ink bar
    for (const sel of touchedSelects) {
      syncSakugaSelectShadow(sel);
    }
    for (const tabsEl of touchedStudioTabs) {
      syncSakugaStudioTabsShadow(tabsEl);
    }

    // 6) Sync native #ui-language-select control and document title
    bindAndSyncLocaleSelect(target);
    if (doc && target === doc) {
      documentApplied = true;
      syncDocumentTitle(target);
      clearPending();
    }

    return api;
  }

  function dispatchLocaleChange(next, prev) {
    const notifySubscribers = () => {
      const notified = new Set();
      for (const listener of Array.from(localeSubscribers)) {
        notified.add(listener);
        try {
          listener(next, prev);
        } catch (_err) {
          // Keep other listeners running.
        }
      }
      for (const listener of Array.from(catalogSubscribers)) {
        if (notified.has(listener)) continue;
        try {
          listener(next, prev);
        } catch (_err) {
          // Keep other listeners running.
        }
      }
    };

    if (flushSyncRunner && !flushingLocale) {
      flushingLocale = true;
      try {
        flushSyncRunner(notifySubscribers);
      } finally {
        flushingLocale = false;
      }
    } else {
      notifySubscribers();
    }

    if (win && typeof win.dispatchEvent === "function") {
      try {
        let ev;
        if (typeof win.CustomEvent === "function") {
          ev = new win.CustomEvent(EVENT_NAME, {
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
        win.dispatchEvent(ev);
      } catch (_err) {
        // Ignore in minimal event stubs.
      }
    }
  }

  function setLocale(code, setOptions = {}) {
    if (disposed) return currentLocale;
    const prev = currentLocale;
    const next = normalizeLocale(code);
    const shouldNotify = next !== prev || Boolean(setOptions && setOptions.force);

    currentLocale = next;
    if (shouldNotify) {
      localeGeneration += 1;
      refreshSnapshot();
    }

    if (!setOptions || setOptions.persist !== false) {
      writeStoredLocale(storage, next);
    }

    if (doc) {
      apply(doc);
    } else {
      syncDocumentLang(doc, currentLocale);
    }

    if (shouldNotify) {
      dispatchLocaleChange(next, prev);
    }
    return currentLocale;
  }

  function subscribe(listener, subOptions) {
    if (disposed || typeof listener !== "function") return () => {};
    const includeCatalogChanges = Boolean(subOptions && subOptions.includeCatalogChanges);
    localeSubscribers.add(listener);
    if (includeCatalogChanges) {
      catalogSubscribers.add(listener);
    }
    return () => {
      localeSubscribers.delete(listener);
      catalogSubscribers.delete(listener);
    };
  }

  function getSnapshot() {
    return currentSnapshot;
  }

  function getServerSnapshot() {
    return serverSnapshot;
  }

  function has(source, locale = "en") {
    const catalog = catalogs[normalizeLocale(locale)];
    return Boolean(catalog && catalog.has(String(source ?? "")));
  }

  function getConflicts() {
    return conflicts.map((item) => ({ ...item }));
  }

  function getCatalogEntries(locale = "en") {
    const catalog = catalogs[normalizeLocale(locale)];
    const out = {};
    if (catalog) {
      for (const [k, v] of catalog.entries()) {
        out[k] = v;
      }
    }
    return out;
  }

  function getLocaleGeneration() {
    return localeGeneration;
  }

  function isCurrentLocaleGeneration(gen) {
    return gen === localeGeneration;
  }

  function getLocaleHeader() {
    return { "X-Studio-Locale": currentLocale };
  }

  function detachDomContentLoaded() {
    if (doc && domContentLoadedHandler && typeof doc.removeEventListener === "function") {
      try {
        doc.removeEventListener("DOMContentLoaded", domContentLoadedHandler);
      } catch (_err) {
        // Ignore in minimal document stubs.
      }
    }
    domContentLoadedHandler = null;
  }

  function prepaint(prepaintOptions = {}) {
    if (disposed) {
      return { locale: currentLocale, pendingApplied: false, clearPending() {} };
    }
    const result = applyPrepaintLocale({
      window: win,
      document: doc,
      storage,
      initialLocale: currentLocale,
      markPending: prepaintOptions.markPending,
      clearIfReady: prepaintOptions.clearIfReady,
    });
    if (result.pendingApplied) {
      pendingPaintOwned = true;
    }

    if (doc && typeof doc.addEventListener === "function") {
      if (doc.readyState === "loading") {
        detachDomContentLoaded();
        domContentLoadedHandler = () => {
          domContentLoadedHandler = null;
          if (disposed) return;
          if (!documentApplied) {
            apply(doc);
          } else {
            clearPending();
          }
        };
        doc.addEventListener("DOMContentLoaded", domContentLoadedHandler, { once: true });
      } else if (prepaintOptions.clearIfReady !== false) {
        clearPending();
      }
    }

    return result;
  }

  function dispose() {
    if (disposed) return;
    disposed = true;

    detachDomContentLoaded();

    for (const [selectEl, handler] of boundSelectListeners.entries()) {
      if (selectEl && typeof selectEl.removeEventListener === "function") {
        try {
          selectEl.removeEventListener("change", handler);
        } catch (_err) {
          // Ignore in minimal DOM stubs.
        }
      }
    }
    boundSelectListeners.clear();

    localeSubscribers.clear();
    catalogSubscribers.clear();
    flushSyncRunner = null;

    if (pendingPaintOwned) {
      clearPending();
    }

    if (exposedOnWindow && win && win.StudioI18n === api) {
      try {
        delete win.StudioI18n;
      } catch (_err) {
        win.StudioI18n = undefined;
      }
    }
    exposedOnWindow = false;
  }

  function isDisposed() {
    return disposed;
  }

  const api = {
    __studioI18nEngine: true,
    STORAGE_KEY,
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    EVENT_NAME,
    PENDING_PAINT_CLASS,
    get locale() {
      return currentLocale;
    },
    set locale(code) {
      setLocale(code);
    },
    get document() {
      return doc;
    },
    get window() {
      return win;
    },
    t,
    translateForLocale,
    number,
    date,
    register,
    registerCatalog,
    setLocale,
    apply,
    syncDocumentMeta,
    registerReactRoot,
    registerReactNode,
    isReactManaged,
    setFlushSync,
    subscribe,
    getSnapshot,
    getServerSnapshot,
    has,
    getConflicts,
    getCatalogEntries,
    getLocaleGeneration,
    isCurrentLocaleGeneration,
    getLocaleHeader,
    prepaint,
    dispose,
    isDisposed,
  };

  // Load initial catalogs synchronously without triggering spurious locale events.
  registerCatalog(opts.catalogs);

  if (opts.exposeGlobal === true && win) {
    win.StudioI18n = api;
    exposedOnWindow = true;
  }

  // Immediate pre-paint setup: set <html lang> and anti-flash class if persisted non-default.
  // Never writes to localStorage during hydration.
  if (opts.prepaint !== false) {
    prepaint();
  }

  return api;
}
