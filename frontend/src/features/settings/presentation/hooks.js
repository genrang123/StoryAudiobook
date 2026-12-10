import { useCallback, useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { useStudioEvents } from "../../studio/StudioEvents.jsx";
import { useI18n } from "../../../i18n/index.jsx";
import {
  INITIAL_SETTINGS_PRESENTATION_STATE,
  getSettingsPresentationModel,
} from "./model.js";
import { resolveFeedbackText } from "./feedback.js";
import { runInReactLifecycle } from "../../../shared/react/syncCommit.js";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

const NOOP_SUBSCRIBE = () => () => {};
const RETURN_INITIAL = () => INITIAL_SETTINGS_PRESENTATION_STATE;

/**
 * Returns the active Studio session from `StudioEventsContext` (or `null` during SSR).
 */
export function useSettingsSession(overrideSession = null) {
  const events = useStudioEvents();
  return overrideSession || (events && events.session) || null;
}

/**
 * Subscribe a React component to a slice of the per-session Settings & Dialogs
 * presentation model using `useSyncExternalStore`.
 *
 * - Returns `{ active, session, model, state }` (or selected slice when `selector` is given).
 * - Outside `StudioEventsProvider` (SSR / initial hydration pass), returns the
 *   frozen `INITIAL_SETTINGS_PRESENTATION_STATE` so SSR and hydration match byte-for-byte.
 */
export function useSettingsPresentation(selector = null, overrideSession = null) {
  const session = useSettingsSession(overrideSession);
  const model = getSettingsPresentationModel(session);

  const subscribe = useCallback(
    (onStoreChange) => (model ? model.subscribe(onStoreChange) : NOOP_SUBSCRIBE(onStoreChange)),
    [model],
  );

  const getSnapshot = useCallback(() => {
    const snap = model ? model.getSnapshot() : INITIAL_SETTINGS_PRESENTATION_STATE;
    return typeof selector === "function" ? selector(snap) : snap;
  }, [model, selector]);

  const getServerSnapshot = useCallback(() => {
    const snap = model ? model.getServerSnapshot() : INITIAL_SETTINGS_PRESENTATION_STATE;
    return typeof selector === "function" ? selector(snap) : snap;
  }, [model, selector]);

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

/**
 * Resolve a localized translator function bound to the active Studio i18n context
 * (falling back to session.actions.t or simple interpolation).
 */
export function useSettingsTranslator(overrideSession = null) {
  const session = useSettingsSession(overrideSession);
  const i18n = useI18n();

  return useCallback(
    (source, params) => {
      if (session && session.actions && typeof session.actions.t === "function") {
        return session.actions.t(source, params);
      }
      if (i18n && typeof i18n.t === "function") {
        return i18n.t(source, params);
      }
      const text = String(source ?? "");
      if (!params || typeof params !== "object") return text;
      return text.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) =>
        Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
          ? String(params[key])
          : match,
      );
    },
    [session, i18n],
  );
}

/**
 * Resolve localized text for a feedback descriptor reactively on locale changes.
 */
export function useFeedbackText(descriptor, overrideSession = null) {
  const t = useSettingsTranslator(overrideSession);
  return resolveFeedbackText(descriptor, t);
}

/**
 * Compose multiple React 19 callback refs (with optional cleanup return values)
 * and ref objects into a single ref callback so presentation refs never clobber
 * sibling event worker refs.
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
        cleanups.push(() => {
          ref.current = null;
        });
      }
    }
    if (cleanups.length === 0) return undefined;
    return () => {
      for (const cleanup of cleanups) {
        cleanup();
      }
    };
  };
}

/**
 * Push a programmatic `.value` update to a `<sakuga-input>`, `<sakuga-select>`,
 * or native `<input>` ONLY when `syncSeq` advances (hydration, scope switch,
 * engine switch, explicit clear/reset, autodetect, dialog open).
 *
 * Guarantees that dirty user input and active IME compositions are NEVER
 * overwritten by locale changes, status refreshes, or sibling re-renders.
 */
export function useSyncedControlValue(value, syncSeq, { disabled = undefined } = {}) {
  const nodeRef = useRef(null);
  const lastSeqRef = useRef(0);

  useIsomorphicLayoutEffect(() => {
    const node = nodeRef.current;
    if (!node) return;
    if (disabled !== undefined && "disabled" in node) {
      const nextDisabled = Boolean(disabled);
      if (node.disabled !== nextDisabled) {
        node.disabled = nextDisabled;
      }
    }
    if (!syncSeq || syncSeq === lastSeqRef.current) return;
    lastSeqRef.current = syncSeq;
    const strVal = value === null || value === undefined ? "" : String(value);
    if (node.value !== strVal) {
      node.value = strVal;
    }
  }, [value, syncSeq, disabled]);

  return nodeRef;
}

/**
 * Push a programmatic `.checked` update to a `<sakuga-checkbox>`, `<sakuga-toggle>`,
 * or native `<input type="checkbox">` ONLY when `syncSeq` advances, while keeping
 * `.disabled` declaratively synchronized.
 */
export function useSyncedControlChecked(checked, syncSeq, { disabled = undefined } = {}) {
  const nodeRef = useRef(null);
  const lastSeqRef = useRef(0);

  useIsomorphicLayoutEffect(() => {
    const node = nodeRef.current;
    if (!node) return;
    if (disabled !== undefined && "disabled" in node) {
      const nextDisabled = Boolean(disabled);
      if (node.disabled !== nextDisabled) {
        node.disabled = nextDisabled;
      }
    }
    if (!syncSeq || syncSeq === lastSeqRef.current) return;
    lastSeqRef.current = syncSeq;
    const nextChecked = Boolean(checked);
    if (node.checked !== nextChecked) {
      node.checked = nextChecked;
    }
  }, [checked, syncSeq, disabled]);

  return nodeRef;
}

/**
 * Synchronize `<sakuga-select>` light-DOM `<option>` children with its shadow
 * `<select>` and apply programmatic `.value` / `.disabled` cleanly.
 */
export function useSyncedSelectOptions(optionsSignature, value, disabled, syncSeq) {
  const nodeRef = useRef(null);
  const lastSeqRef = useRef(0);

  const syncOptionList = (node) => {
    if (!node) return;
    if (node._bridge && typeof node._bridge.syncOptionsIfNeeded === "function") {
      node._bridge.syncOptionsIfNeeded(false);
    } else if (typeof node._syncOptionsIfNeeded === "function") {
      node._syncOptionsIfNeeded();
    }
  };

  const hasPendingSelectCommit = (node) => {
    if (!node) return false;
    if (node._bridge && typeof node._bridge.isOptionsCommitPending === "function") {
      return Boolean(node._bridge.isOptionsCommitPending());
    }
    return Boolean(node._state && (node._state.pendingReconcile || !node._bridge));
  };

  useIsomorphicLayoutEffect(() => {
    const node = nodeRef.current;
    if (!node) return;
    syncOptionList(node);
    const nextDisabled = Boolean(disabled);
    if ("disabled" in node && node.disabled !== nextDisabled) {
      node.disabled = nextDisabled;
    }
    if (syncSeq && syncSeq !== lastSeqRef.current) {
      lastSeqRef.current = syncSeq;
      const desired = value === null || value === undefined ? "" : String(value);
      if (hasPendingSelectCommit(node) || node.value !== desired) {
        node.value = desired;
      }
    }
  }, [optionsSignature, value, disabled, syncSeq]);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node || !syncSeq) return undefined;
    const desired = value === null || value === undefined ? "" : String(value);
    const applyDesired = () => {
      if (lastSeqRef.current !== syncSeq) return;
      syncOptionList(node);
      if (hasPendingSelectCommit(node) || node.value !== desired) {
        node.value = desired;
      }
    };
    if (!hasPendingSelectCommit(node) && node.value === desired) return undefined;
    runInReactLifecycle(applyDesired);
    if (!hasPendingSelectCommit(node) && node.value === desired) return undefined;
    let cancelled = false;
    const retry = () => {
      if (cancelled) return;
      applyDesired();
    };
    if (typeof queueMicrotask === "function") {
      queueMicrotask(retry);
    }
    const timer = typeof setTimeout === "function" ? setTimeout(retry, 0) : null;
    return () => {
      cancelled = true;
      if (timer !== null && typeof clearTimeout === "function") {
        clearTimeout(timer);
      }
    };
  }, [optionsSignature, value, syncSeq]);

  return nodeRef;
}

/**
 * Keep `<sakuga-choice-row>` visually synchronized when a nested radio button's
 * checked state changes programmatically (e.g., switching settings AI scope).
 */
export function useSyncedChoiceRow(checked) {
  const radioRef = useRef(null);

  useIsomorphicLayoutEffect(() => {
    const radio = radioRef.current;
    if (!radio || typeof radio.closest !== "function") return;
    const row = radio.closest("sakuga-choice-row");
    if (row && typeof row.sync === "function") {
      row.sync();
    }
  }, [checked]);

  return radioRef;
}

/**
 * Synchronize `<details open>` ONLY on explicit imperative open/close transitions
 * (e.g., opening Advanced TTS on missing component or save validation error),
 * leaving subsequent user clicks on `<summary>` completely free.
 */
export function useSyncedDetailsOpen(open, openSeq) {
  const detailsRef = useRef(null);
  const lastSeqRef = useRef(0);

  useIsomorphicLayoutEffect(() => {
    const el = detailsRef.current;
    if (!el || !openSeq || openSeq === lastSeqRef.current) return;
    lastSeqRef.current = openSeq;
    el.open = Boolean(open);
  }, [open, openSeq]);

  return detailsRef;
}

/**
 * Synchronize `<sakuga-studio-tabs>` active value & indicator bar cleanly.
 */
export function useSyncedTabsValue(tab, tabSyncSeq) {
  const tabsRef = useRef(null);
  const lastAppliedRef = useRef({ tab: "", seq: 0 });

  useIsomorphicLayoutEffect(() => {
    const el = tabsRef.current;
    if (!el || !tab) return;
    if (lastAppliedRef.current.tab === tab && lastAppliedRef.current.seq === tabSyncSeq) {
      return;
    }
    lastAppliedRef.current = { tab, seq: tabSyncSeq };
    if (el.value !== tab) {
      el.value = tab;
    } else if (tabSyncSeq > 0 && typeof el._selectByKey === "function") {
      el._selectByKey(tab, { user: false, focusTab: false });
    }
  }, [tab, tabSyncSeq]);

  return tabsRef;
}

export { RETURN_INITIAL };
