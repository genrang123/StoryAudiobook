import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { runSyncCommit } from "../shared/react/syncCommit.js";
import {
  BATCH_CATALOG,
  CATALOGS,
  CATALOG_NAMES,
  DEFAULT_CATALOG_NAMES,
  READER_CATALOG,
  SETTINGS_CATALOG,
  SHELL_CATALOG,
  WORKSPACE_CATALOG,
  getCatalog,
  resolveCatalogSpecs,
} from "./catalogs/index.js";
import {
  BASE_LANGUAGE_KEYS,
  CANONICAL_EDITION_LANGUAGES,
  EDITION_LANGUAGE_KEYS,
  SOURCE_PRESET_CODES,
  defaultTtsEnginesForLanguage,
  filterCompatibleCatalogVoices,
  formatCompareLanguageLabel,
  formatEditionLanguageLabel,
  formatSourceLanguageLabel,
  formatVoiceLanguageTagBadges,
  getEditableOmniLanguageTags,
  getVoiceLanguageTags,
  languageMatchesVoice,
  normalizeCanonicalSupportedLanguages,
  normalizePrimaryLanguage,
  normalizeReadSupportedLanguages,
  voiceSupportsLanguage,
} from "./languages.js";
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
  syncDocumentLang,
  writeStoredLocale,
} from "./prepaint.js";
import {
  STANDALONE_FALLBACK,
  createI18n,
  createStandaloneFallback,
  formatDate,
  formatNumber,
  interpolate,
  normalizeI18nKey,
  syncSakugaProgressDoneLabel,
  syncSakugaSelectShadow,
  syncSakugaStudioTabsShadow,
  syncSakugaTabsShadow,
} from "./runtime.js";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

function safeFlushSync(fn) {
  return runSyncCommit(fn, { allowFlush: true });
}

/**
 * Compose React 19 callback refs (with cleanup return values) and ref objects
 * into a single callback ref while retaining every caller's ref behavior.
 */
export function composeRefs(...refs) {
  const active = refs.filter(Boolean);
  if (active.length === 0) return undefined;
  if (active.length === 1) return active[0];
  return (node) => {
    const cleanups = [];
    for (const ref of active) {
      if (typeof ref === "function") {
        const cleanup = ref(node);
        if (typeof cleanup === "function") {
          cleanups.push(cleanup);
        }
      } else if (ref && typeof ref === "object" && "current" in ref) {
        ref.current = node;
      }
    }
    if (cleanups.length === 0) {
      return () => {
        for (const ref of active) {
          if (ref && typeof ref === "object" && "current" in ref) {
            ref.current = null;
          }
        }
      };
    }
    return () => {
      for (const cleanup of cleanups) {
        cleanup();
      }
      for (const ref of active) {
        if (ref && typeof ref === "object" && "current" in ref) {
          ref.current = null;
        }
      }
    };
  };
}

export const StudioI18nContext = createContext(STANDALONE_FALLBACK);
StudioI18nContext.displayName = "StudioI18nContext";

/**
 * Returns the active i18n runtime instance from React context,
 * or STANDALONE_FALLBACK when rendered outside a StudioI18nProvider.
 */
export function useI18nInstance(overrideInstance) {
  const ctxInstance = useContext(StudioI18nContext);
  return overrideInstance || ctxInstance || STANDALONE_FALLBACK;
}

/**
 * Subscribes a React component to an i18n runtime via useSyncExternalStore.
 * Uses getServerSnapshot() for immutable VI SSR & mismatch-free hydration,
 * then immediately reconciles to the client snapshot (including persisted EN)
 * and re-renders on live locale changes or dynamic catalog registrations.
 */
export function useI18nSnapshot(overrideInstance) {
  const instance = useI18nInstance(overrideInstance);

  const subscribeStore = useCallback(
    (onStoreChange) => instance.subscribe(onStoreChange, { includeCatalogChanges: true }),
    [instance]
  );

  const getSnapshot = useCallback(() => instance.getSnapshot(), [instance]);
  const getServerSnapshot = useCallback(
    () =>
      typeof instance.getServerSnapshot === "function"
        ? instance.getServerSnapshot()
        : instance.getSnapshot(),
    [instance]
  );

  return useSyncExternalStore(subscribeStore, getSnapshot, getServerSnapshot);
}

/**
 * Returns the active UI locale ("vi" | "en") reactively.
 */
export function useLocale(overrideInstance) {
  return useI18nSnapshot(overrideInstance).locale;
}

/**
 * Primary React hook exposing locale state and bound translation/formatting
 * methods without reading any global singleton.
 */
export function useI18n(overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);

  return useMemo(
    () => ({
      i18n: instance,
      locale: snapshot.locale,
      intlLocale: snapshot.intlLocale,
      isDefault: snapshot.isDefault,
      revision: snapshot.revision,
      localeGeneration: snapshot.localeGeneration,
      t: (source, params) =>
        typeof instance.translateForLocale === "function"
          ? instance.translateForLocale(snapshot.locale, source, params)
          : instance.t(source, params),
      number: (value, options) => formatNumber(value, snapshot.locale, options),
      date: (value, options) => formatDate(value, snapshot.locale, options),
      setLocale: (code, options) => instance.setLocale(code, options),
      apply: (root) => instance.apply(root),
      has: (source, locale) => instance.has(source, locale),
      register: (a, b, c) => instance.register(a, b, c),
      registerCatalog: (spec, options) => instance.registerCatalog(spec, options),
      getLocaleHeader: () => instance.getLocaleHeader(),
    }),
    [instance, snapshot]
  );
}

export const useTranslation = useI18n;

function DocumentI18nSync({ instance, enabled }) {
  const snapshot = useI18nSnapshot(instance);

  useIsomorphicLayoutEffect(() => {
    if (!enabled || !instance || typeof instance.apply !== "function") return;
    const targetDoc =
      instance.document || (typeof document !== "undefined" ? document : null);
    if (targetDoc) {
      instance.apply(targetDoc);
    }
  }, [instance, enabled, snapshot.locale, snapshot.revision]);

  return null;
}

/**
 * Production and test React provider for Studio i18n.
 *
 * - Pass an externally managed `i18n` instance (e.g. created in main.jsx) so
 *   the app entry controls bootstrap & `.dispose()`.
 * - Or omit `i18n` and pass optional `services` so the provider creates and
 *   disposes its own isolated instance automatically on unmount.
 * - When `applyDocument` is true (default), synchronously applies DOM & shadow
 *   localization in useLayoutEffect after hydration and on locale/catalog updates,
 *   clearing `i18n-pending` before paint with zero SSR hydration mismatch.
 */
export function StudioI18nProvider({
  i18n: providedI18n,
  services,
  applyDocument = true,
  children,
}) {
  const [, setOwnedGeneration] = useState(0);
  const ownedRef = useRef(null);
  if (!providedI18n && (!ownedRef.current || ownedRef.current.isDisposed())) {
    ownedRef.current = createI18n(services);
  }
  const instance = providedI18n || ownedRef.current;

  useIsomorphicLayoutEffect(() => {
    if (providedI18n) return undefined;
    if (!ownedRef.current || ownedRef.current.isDisposed()) {
      ownedRef.current = createI18n(services);
      setOwnedGeneration((gen) => gen + 1);
    }
    const owned = ownedRef.current;
    return () => {
      owned.dispose();
    };
  }, [providedI18n]);

  useIsomorphicLayoutEffect(() => {
    if (!instance || typeof instance.setFlushSync !== "function") return undefined;
    return instance.setFlushSync(safeFlushSync);
  }, [instance]);

  return (
    <StudioI18nContext.Provider value={instance}>
      {children}
      {applyDocument ? <DocumentI18nSync instance={instance} enabled /> : null}
    </StudioI18nContext.Provider>
  );
}

/**
 * Registers a React-owned subtree root element with the active i18n runtime
 * so imperative `apply(document)` skips whole-tree DOM text/attr rewrites for
 * React-localized components while keeping external/demo/document-title sync intact.
 */
export function useLocalizedRootRef(externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const isLive = Boolean(instance && !instance.__studioI18nFallback);

  const registerRef = useCallback(
    (node) => {
      if (!node || !isLive || typeof instance.registerReactRoot !== "function") {
        return undefined;
      }
      return instance.registerReactRoot(node);
    },
    [instance, isLive]
  );

  return useMemo(() => composeRefs(externalRef, registerRef), [externalRef, registerRef]);
}

/**
 * Localizes static default text on a DOM element whose text may also be mutated
 * dynamically at runtime by imperative controllers or React portals (e.g.
 * `#voices-heading`, `#primary-action-label`, `#player-title`).
 *
 * Keeps the SSR Vietnamese default in JSX children so React never clobbers
 * dynamic text on re-render and never triggers hydration mismatches, while
 * updating from `useI18n()` whenever the DOM still holds the last localized default.
 */
export function useLocalizedDefaultText(sourceKey, externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);
  const isLive = Boolean(instance && !instance.__studioI18nFallback);

  const nodeRef = useRef(null);
  const lastWrittenRef = useRef(normalizeI18nKey(sourceKey));
  const hadDataI18nRef = useRef(false);

  const localRef = useCallback(
    (node) => {
      nodeRef.current = node;
      if (!node) return undefined;
      hadDataI18nRef.current =
        typeof node.hasAttribute === "function" && node.hasAttribute("data-i18n");
      if (isLive && typeof instance.registerReactNode === "function") {
        return instance.registerReactNode(node);
      }
      return undefined;
    },
    [instance, isLive]
  );

  useIsomorphicLayoutEffect(() => {
    if (!isLive) return;
    const el = nodeRef.current;
    if (!el || typeof el.textContent === "undefined") return;
    if (el.children && el.children.length > 0) return;
    if (
      hadDataI18nRef.current &&
      typeof el.hasAttribute === "function" &&
      !el.hasAttribute("data-i18n")
    ) {
      // Element was taken over by a portal host (e.g. player.jsx #player-title).
      return;
    }

    const currentText = normalizeI18nKey(el.textContent);
    if (currentText !== lastWrittenRef.current) {
      // Dynamic value set elsewhere; preserve it.
      return;
    }

    const translated =
      typeof instance.translateForLocale === "function"
        ? instance.translateForLocale(snapshot.locale, sourceKey)
        : instance.t(sourceKey);
    if (el.textContent !== translated) {
      el.textContent = translated;
    }
    lastWrittenRef.current = normalizeI18nKey(translated);
  }, [instance, isLive, snapshot.locale, snapshot.revision, sourceKey]);

  return useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);
}

/**
 * Localizes static default attributes on a DOM element whose attributes may
 * also be mutated dynamically at runtime (e.g. `#play-pause-btn`,
 * `#open-audio-folder-btn`, `#player-download-link`, `#phase-progress`).
 */
export function useLocalizedDefaultAttrs(attrKeyMap, externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);
  const isLive = Boolean(instance && !instance.__studioI18nFallback);

  const nodeRef = useRef(null);
  const attrEntries = Object.entries(attrKeyMap || {});
  const attrSignature = attrEntries.map(([k, v]) => `${k}=${v}`).join("\u0000");

  const lastWrittenRef = useRef(null);
  if (!lastWrittenRef.current) {
    const initial = new Map();
    for (const [attrName, sourceKey] of attrEntries) {
      initial.set(attrName, normalizeI18nKey(sourceKey));
    }
    lastWrittenRef.current = initial;
  }

  const localRef = useCallback(
    (node) => {
      nodeRef.current = node;
      if (!node) return undefined;
      if (isLive && typeof instance.registerReactNode === "function") {
        return instance.registerReactNode(node);
      }
      return undefined;
    },
    [instance, isLive]
  );

  useIsomorphicLayoutEffect(() => {
    if (!isLive) return;
    const el = nodeRef.current;
    if (!el || typeof el.getAttribute !== "function" || typeof el.setAttribute !== "function") {
      return;
    }
    const lastMap = lastWrittenRef.current;
    for (const [attrName, sourceKey] of attrEntries) {
      const currentVal = el.getAttribute(attrName);
      if (currentVal === null || currentVal === undefined) continue;
      const expected = lastMap.has(attrName)
        ? lastMap.get(attrName)
        : normalizeI18nKey(sourceKey);
      if (normalizeI18nKey(currentVal) !== expected) {
        // Dynamic attribute updated elsewhere; preserve it.
        continue;
      }
      const translated =
        typeof instance.translateForLocale === "function"
          ? instance.translateForLocale(snapshot.locale, sourceKey)
          : instance.t(sourceKey);
      if (currentVal !== translated) {
        el.setAttribute(attrName, translated);
      }
      lastMap.set(attrName, normalizeI18nKey(translated));
      if (attrName === "done-label") {
        syncSakugaProgressDoneLabel(el, translated);
      }
    }
  }, [instance, isLive, snapshot.locale, snapshot.revision, attrSignature]);

  return useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);
}

/**
 * Synchronously mirrors React-updated <option> labels inside a <sakuga-select>
 * into its shadow <select> whenever locale or catalogs change.
 */
export function useLocalizedSakugaSelectRef(externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);
  const nodeRef = useRef(null);

  const localRef = useCallback((node) => {
    nodeRef.current = node;
  }, []);

  useIsomorphicLayoutEffect(() => {
    syncSakugaSelectShadow(nodeRef.current);
  }, [instance, snapshot.locale, snapshot.revision]);

  return useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);
}

/**
 * Synchronously mirrors React-updated `label` and <option> labels inside a
 * vendor <sakuga-tabs> host into its shadow root on locale or catalog changes.
 */
export function useLocalizedSakugaTabsRef(externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);
  const isLive = Boolean(instance && !instance.__studioI18nFallback);
  const nodeRef = useRef(null);

  const localRef = useCallback(
    (node) => {
      nodeRef.current = node;
      if (!node || !isLive || typeof instance.registerReactRoot !== "function") {
        return undefined;
      }
      return instance.registerReactRoot(node);
    },
    [instance, isLive]
  );

  useIsomorphicLayoutEffect(() => {
    syncSakugaTabsShadow(nodeRef.current);
  }, [instance, snapshot.locale, snapshot.revision]);

  return useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);
}

/**
 * Synchronously snaps the <sakuga-studio-tabs> ink indicator when its slotted
 * tab labels change length on a locale switch.
 */
export function useLocalizedSakugaStudioTabsRef(externalRef, overrideInstance) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);
  const nodeRef = useRef(null);

  const localRef = useCallback((node) => {
    nodeRef.current = node;
  }, []);

  useIsomorphicLayoutEffect(() => {
    syncSakugaStudioTabsShadow(nodeRef.current);
  }, [instance, snapshot.locale, snapshot.revision]);

  return useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);
}

/**
 * Applies imperative data-i18n / shadow-control localization to a specific DOM
 * subtree ref whenever locale or registered catalogs change.
 */
export function StudioI18nDomSync({ rootRef, enabled = true, i18n: overrideInstance }) {
  const instance = useI18nInstance(overrideInstance);
  const snapshot = useI18nSnapshot(instance);

  useIsomorphicLayoutEffect(() => {
    if (!enabled || !rootRef || !rootRef.current) return;
    instance.apply(rootRef.current);
  }, [instance, rootRef, enabled, snapshot.locale, snapshot.revision]);

  return null;
}

/**
 * Declarative translated text component:
 *   <LocalizedText id="Cài đặt" />
 *   <T params={{ count: 3 }}>{"{count} chương"}</T>
 */
export function LocalizedText({ id, params, children, i18n: overrideInstance }) {
  const { t } = useI18n(overrideInstance);
  const source = id !== undefined ? id : children;
  return t(source, params);
}

export const T = LocalizedText;

/**
 * Controlled native <select> locale switcher compatible with Studio Settings
 * contract (#ui-language-select, form="", no name attr, immutable vi/en labels).
 */
export function LocaleSelect({
  id = "ui-language-select",
  className = "ui-locale-select",
  titleKey = "Chỉ đổi ngôn ngữ giao diện Studio, không đổi ngôn ngữ sách nói",
  onLocaleChange,
  i18n: overrideInstance,
  ref: externalRef,
  ...rest
}) {
  const { i18n: instance, locale, t, setLocale } = useI18n(overrideInstance);
  const isLive = Boolean(instance && !instance.__studioI18nFallback);
  const selectNodeRef = useRef(null);

  const handleChange = useCallback(
    (event) => {
      if (!isLive) return;
      const targetVal = event && event.target ? event.target.value : locale;
      const next = setLocale(targetVal);
      if (typeof onLocaleChange === "function") {
        onLocaleChange(next, event);
      }
    },
    [isLive, locale, setLocale, onLocaleChange]
  );

  const localRef = useCallback(
    (node) => {
      selectNodeRef.current = node;
      if (!node || !isLive) return undefined;
      const cleanups = [];
      if (typeof instance.registerReactNode === "function") {
        cleanups.push(instance.registerReactNode(node));
      }
      if (typeof node.addEventListener === "function") {
        const onNativeChange = (nativeEvent) => {
          if (nativeEvent && nativeEvent.bubbles) return;
          handleChange(nativeEvent);
        };
        node.addEventListener("change", onNativeChange);
        cleanups.push(() => {
          if (typeof node.removeEventListener === "function") {
            node.removeEventListener("change", onNativeChange);
          }
        });
      }
      return () => {
        for (const fn of cleanups) fn();
      };
    },
    [instance, isLive, handleChange]
  );

  useIsomorphicLayoutEffect(() => {
    if (!isLive) return;
    const node = selectNodeRef.current;
    if (node && node.value !== locale) {
      node.value = locale;
    }
  }, [isLive, locale]);

  const mergedRef = useMemo(() => composeRefs(externalRef, localRef), [externalRef, localRef]);

  return (
    <select
      ref={mergedRef}
      id={id}
      className={className}
      form=""
      defaultValue={DEFAULT_LOCALE}
      title={t(titleKey)}
      data-i18n-attrs="title"
      onChange={isLive ? handleChange : undefined}
      {...rest}
    >
      <option value="vi" lang="vi">
        Tiếng Việt
      </option>
      <option value="en" lang="en">
        English
      </option>
    </select>
  );
}

export {
  // Core factory & fallback
  createI18n,
  createStandaloneFallback,
  STANDALONE_FALLBACK,
  interpolate,
  formatNumber,
  formatDate,
  normalizeI18nKey,
  syncSakugaSelectShadow,
  syncSakugaTabsShadow,
  syncSakugaStudioTabsShadow,
  syncSakugaProgressDoneLabel,
  // Constants & pre-paint helpers
  STORAGE_KEY,
  DEFAULT_LOCALE,
  SUPPORTED_LOCALES,
  EVENT_NAME,
  INTL_LOCALE_TAGS,
  PENDING_PAINT_CLASS,
  normalizeLocale,
  readStoredLocale,
  writeStoredLocale,
  syncDocumentLang,
  clearPendingPaintClass,
  applyPrepaintLocale,
  // Catalogs & catalog helpers
  CATALOG_NAMES,
  DEFAULT_CATALOG_NAMES,
  CATALOGS,
  SHELL_CATALOG,
  WORKSPACE_CATALOG,
  SETTINGS_CATALOG,
  READER_CATALOG,
  BATCH_CATALOG,
  getCatalog,
  resolveCatalogSpecs,
  // Edition/source language & TTS fallback helpers
  CANONICAL_EDITION_LANGUAGES,
  SOURCE_PRESET_CODES,
  EDITION_LANGUAGE_KEYS,
  BASE_LANGUAGE_KEYS,
  normalizePrimaryLanguage,
  normalizeCanonicalSupportedLanguages,
  normalizeReadSupportedLanguages,
  languageMatchesVoice,
  getVoiceLanguageTags,
  getEditableOmniLanguageTags,
  voiceSupportsLanguage,
  filterCompatibleCatalogVoices,
  formatVoiceLanguageTagBadges,
  formatEditionLanguageLabel,
  formatSourceLanguageLabel,
  formatCompareLanguageLabel,
  defaultTtsEnginesForLanguage,
};
