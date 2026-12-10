/*
 * StoryAudiobook Local Studio i18n — Constants, Storage & Pre-paint Helpers
 *
 * Pure ES module with zero import-time side effects. Safe for browser pre-paint,
 * React 19 SSR, and isolated unit tests with minimal or blocked DOM/storage stubs.
 */

export const STORAGE_KEY = "story_audiobook_ui_locale";
export const DEFAULT_LOCALE = "vi";
export const SUPPORTED_LOCALES = Object.freeze(["vi", "en"]);
export const EVENT_NAME = "studio:localechange";
export const PENDING_PAINT_CLASS = "i18n-pending";
export const INTL_LOCALE_TAGS = Object.freeze({
  vi: "vi-VN",
  en: "en-US",
});

export function normalizeLocale(code) {
  if (typeof code !== "string") return DEFAULT_LOCALE;
  const cleaned = code.trim().toLowerCase();
  if (cleaned === "en") return "en";
  if (cleaned === "vi") return "vi";
  return DEFAULT_LOCALE;
}

export function resolveWindow(services = {}) {
  if (services && Object.prototype.hasOwnProperty.call(services, "window")) {
    return services.window || null;
  }
  return typeof window !== "undefined" ? window : null;
}

export function resolveDocument(services = {}, win = resolveWindow(services)) {
  if (services && Object.prototype.hasOwnProperty.call(services, "document")) {
    return services.document || null;
  }
  if (win && typeof win === "object" && "document" in win) {
    return win.document || null;
  }
  return typeof document !== "undefined" ? document : null;
}

export function resolveStorage(services = {}, win = resolveWindow(services)) {
  if (services && Object.prototype.hasOwnProperty.call(services, "storage")) {
    return services.storage || null;
  }
  if (!win) return null;
  try {
    return win.localStorage || null;
  } catch (_err) {
    // Accessing window.localStorage itself can throw SecurityError when blocked.
    return null;
  }
}

export function readStoredLocale(storage) {
  try {
    if (!storage || typeof storage.getItem !== "function") return DEFAULT_LOCALE;
    const raw = storage.getItem(STORAGE_KEY);
    if (raw === null || raw === undefined) return DEFAULT_LOCALE;
    return normalizeLocale(raw);
  } catch (_err) {
    return DEFAULT_LOCALE;
  }
}

export function writeStoredLocale(storage, locale) {
  try {
    if (!storage || typeof storage.setItem !== "function") return false;
    storage.setItem(STORAGE_KEY, normalizeLocale(locale));
    return true;
  } catch (_err) {
    return false;
  }
}

export function syncDocumentLang(doc, locale) {
  if (!doc) return;
  const html = doc.documentElement;
  if (!html) return;
  const normalized = normalizeLocale(locale);
  try {
    if (typeof html.setAttribute === "function") {
      html.setAttribute("lang", normalized);
    } else {
      html.lang = normalized;
    }
    if (html.dataset) {
      html.dataset.uiLocale = normalized;
    }
  } catch (_err) {
    // Ignore in minimal document stubs.
  }
}

export function clearPendingPaintClass(doc) {
  if (!doc) return;
  const html = doc.documentElement;
  if (html && html.classList && typeof html.classList.remove === "function") {
    html.classList.remove(PENDING_PAINT_CLASS);
  }
}

/**
 * Synchronous pre-paint locale preparation before hydration/paint:
 * - Reads persisted locale (or explicit initialLocale) WITHOUT writing to storage.
 * - Sets <html lang> and data-ui-locale immediately.
 * - Adds `i18n-pending` when a non-default locale is active while the document is
 *   still loading (or when markPending is true) so CSS hides body until localized.
 */
export function applyPrepaintLocale(services = {}) {
  const win = resolveWindow(services);
  const doc = resolveDocument(services, win);
  const storage = resolveStorage(services, win);
  const locale =
    services && services.initialLocale !== undefined
      ? normalizeLocale(services.initialLocale)
      : readStoredLocale(storage);

  syncDocumentLang(doc, locale);

  let pendingApplied = false;
  if (doc) {
    const html = doc.documentElement;
    const shouldHide =
      locale !== DEFAULT_LOCALE &&
      (services.markPending === true ||
        (services.markPending !== false && doc.readyState === "loading"));
    if (shouldHide && html && html.classList && typeof html.classList.add === "function") {
      html.classList.add(PENDING_PAINT_CLASS);
      pendingApplied = true;
    } else if (doc.readyState !== "loading" && services.clearIfReady !== false) {
      clearPendingPaintClass(doc);
    }
  }

  return {
    locale,
    pendingApplied,
    clearPending() {
      clearPendingPaintClass(doc);
    },
  };
}
