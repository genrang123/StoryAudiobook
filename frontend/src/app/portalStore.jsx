import React, { useLayoutEffect, useEffect, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import {
  enterReactLifecycle,
  exitReactLifecycle,
  isReactCommitActive,
  runSyncCommit,
} from "../shared/react/syncCommit.js";

const EMPTY_LIST = Object.freeze([]);
const DEFAULT_RUNTIME = Object.freeze({
  ready: false,
  EventsProvider: null,
  session: null,
  I18nProvider: null,
  i18n: null,
  applyI18nDocument: true,
});
const EMPTY_SNAPSHOT = Object.freeze({
  portals: EMPTY_LIST,
  subtrees: EMPTY_LIST,
  runtime: DEFAULT_RUNTIME,
});

const scheduleMicrotask =
  typeof queueMicrotask === "function"
    ? queueMicrotask
    : (fn) => Promise.resolve().then(fn);

export function emptyContainer(host) {
  if (!host || typeof host !== "object") return;
  if (typeof host.replaceChildren === "function") {
    host.replaceChildren();
  } else if ("textContent" in host) {
    host.textContent = "";
  }
}

function isPortalHost(host) {
  if (!host || typeof host !== "object") return false;
  // Standard DOM Element (1), Document (9), or DocumentFragment (11)
  return host.nodeType === 1 || host.nodeType === 9 || host.nodeType === 11;
}

/**
 * Single-root React 19 portal and feature-subtree store.
 *
 * Replaces per-host createRoot() roots with one external store rendered through
 * <PortalOutlets /> and <FeatureSubtrees /> inside the single Studio React tree.
 *
 * Guarantees:
 * - Stable immutable snapshots for useSyncExternalStore (no tear / infinite loop).
 * - Stable monotonic React keys per DOM host (reconciles in place, preserves focus/state).
 * - Synchronous DOM commits via flushSync when called outside React render/commit.
 * - Automatic reentrancy & lifecycle guards so nested/effect updates never trigger
 *   reentrant flushSync warnings or crashes.
 */
export function createPortalStore(options = {}) {
  const listeners = new Set();
  const portals = new Map();
  const subtrees = new Map();
  const hostKeys = new WeakMap();
  const activeLifecycleTokens = new Set();

  let nextHostId = 1;
  let flushDepth = 0;
  let mountedOutlets = 0;
  let disposed = false;

  let runtimeState = Object.freeze({
    ready: Boolean(options.initialReady),
    EventsProvider: options.EventsProvider || null,
    session: options.session || null,
    I18nProvider: options.I18nProvider || null,
    i18n: options.i18n || null,
    applyI18nDocument: options.applyI18nDocument !== false,
  });

  let portalsSnapshot = EMPTY_LIST;
  let subtreesSnapshot = EMPTY_LIST;
  let snapshot = Object.freeze({
    portals: portalsSnapshot,
    subtrees: subtreesSnapshot,
    runtime: runtimeState,
  });

  function rebuildSnapshot({ portalsChanged = false, subtreesChanged = false } = {}) {
    if (portalsChanged) {
      portalsSnapshot =
        portals.size > 0 ? Object.freeze(Array.from(portals.values())) : EMPTY_LIST;
    }
    if (subtreesChanged) {
      subtreesSnapshot =
        subtrees.size > 0 ? Object.freeze(Array.from(subtrees.values())) : EMPTY_LIST;
    }
    snapshot = Object.freeze({
      portals: portalsSnapshot,
      subtrees: subtreesSnapshot,
      runtime: runtimeState,
    });
  }

  function emitListeners() {
    if (listeners.size === 0) return;
    for (const listener of Array.from(listeners)) {
      try {
        listener();
      } catch (_err) {
        // Keep remaining subscribers synchronized.
      }
    }
  }

  function isInLifecycle() {
    return flushDepth > 0 || activeLifecycleTokens.size > 0 || isReactCommitActive();
  }

  function runWithFlushGuard(fn, { allowFlush = true } = {}) {
    if (typeof fn !== "function") return undefined;
    const canFlush =
      allowFlush &&
      (mountedOutlets > 0 || listeners.size > 0) &&
      !isInLifecycle();

    if (!canFlush) {
      return fn();
    }

    flushDepth += 1;
    try {
      return runSyncCommit(fn, { allowFlush: true });
    } finally {
      flushDepth = Math.max(0, flushDepth - 1);
    }
  }

  function commitChange({ sync = true, portalsChanged = false, subtreesChanged = false } = {}) {
    rebuildSnapshot({ portalsChanged, subtreesChanged });
    if (listeners.size === 0) return;
    runWithFlushGuard(emitListeners, { allowFlush: sync });
  }

  function getHostKey(host) {
    let key = hostKeys.get(host);
    if (!key) {
      key = `studio-portal-${nextHostId}`;
      nextHostId += 1;
      hostKeys.set(host, key);
    }
    return key;
  }

  function subscribe(listener) {
    if (typeof listener !== "function") {
      return () => {};
    }
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  function getSnapshot() {
    return snapshot;
  }

  function getServerSnapshot() {
    return EMPTY_SNAPSHOT;
  }

  function getPortalsSnapshot() {
    return portalsSnapshot;
  }

  function getServerPortalsSnapshot() {
    return EMPTY_LIST;
  }

  function getSubtreesSnapshot() {
    return subtreesSnapshot;
  }

  function getServerSubtreesSnapshot() {
    return EMPTY_LIST;
  }

  function getRuntimeSnapshot() {
    return runtimeState;
  }

  function getServerRuntimeSnapshot() {
    return DEFAULT_RUNTIME;
  }

  /**
   * Render a React element into `host` via the single root's createPortal outlet.
   * Synchronously commits when called outside an active React lifecycle/flush.
   */
  function render(host, element, renderOptions = {}) {
    if (disposed || !host || typeof host !== "object") {
      return null;
    }
    const existing = portals.get(host);
    if (!existing) {
      // Clear any pre-existing SSR placeholder or non-React children before the
      // first portal mounts into this container so createPortal does not duplicate them.
      if (!hostKeys.has(host) && host.childNodes?.length) {
        emptyContainer(host);
      }
      const key = getHostKey(host);
      portals.set(host, Object.freeze({ host, key, element }));
      commitChange({ sync: renderOptions.sync !== false, portalsChanged: true });
      return key;
    }

    if (Object.is(existing.element, element)) {
      return existing.key;
    }

    portals.set(host, Object.freeze({ host, key: existing.key, element }));
    commitChange({ sync: renderOptions.sync !== false, portalsChanged: true });
    return existing.key;
  }

  /**
   * Unmount any portal mounted on `host` and guarantee `host` is left empty.
   */
  function clear(host, clearOptions = {}) {
    if (!host || typeof host !== "object") {
      return;
    }
    const hadPortal = portals.delete(host);
    if (hadPortal) {
      // React removes the portal's children at commit, including deferred clears.
      commitChange({ sync: clearOptions.sync !== false, portalsChanged: true });
    } else if (!hostKeys.has(host) && host.childNodes?.length) {
      emptyContainer(host);
    }
  }

  /**
   * Mount or update a persistent feature React subtree (e.g., feature.Component)
   * inside the same single React root.
   */
  function setSubtree(id, element, subtreeOptions = {}) {
    if (disposed || !id) return null;
    const key = String(id);
    if (element === null || element === undefined) {
      removeSubtree(key, subtreeOptions);
      return null;
    }
    const existing = subtrees.get(key);
    if (existing && Object.is(existing.element, element)) {
      return key;
    }
    subtrees.set(key, Object.freeze({ key, element }));
    commitChange({ sync: subtreeOptions.sync !== false, subtreesChanged: true });
    return key;
  }

  function removeSubtree(id, subtreeOptions = {}) {
    if (!id) return;
    const key = String(id);
    if (subtrees.delete(key)) {
      commitChange({ sync: subtreeOptions.sync !== false, subtreesChanged: true });
    }
  }

  /**
   * Update runtime provider metadata ({ ready, EventsProvider, session,
   * I18nProvider, i18n, applyI18nDocument }) attached to the single React tree
   * after SSR shell hydration.
   */
  function setRuntime(partial, runtimeOptions = {}) {
    if (disposed || !partial || typeof partial !== "object") return runtimeState;
    const nextReady =
      Object.prototype.hasOwnProperty.call(partial, "ready")
        ? Boolean(partial.ready)
        : runtimeState.ready;
    const nextProvider =
      Object.prototype.hasOwnProperty.call(partial, "EventsProvider")
        ? partial.EventsProvider || null
        : runtimeState.EventsProvider;
    const nextSession =
      Object.prototype.hasOwnProperty.call(partial, "session")
        ? partial.session || null
        : runtimeState.session;
    const nextI18nProvider =
      Object.prototype.hasOwnProperty.call(partial, "I18nProvider")
        ? partial.I18nProvider || null
        : runtimeState.I18nProvider;
    const nextI18n =
      Object.prototype.hasOwnProperty.call(partial, "i18n")
        ? partial.i18n || null
        : runtimeState.i18n;
    const nextApplyI18nDocument =
      Object.prototype.hasOwnProperty.call(partial, "applyI18nDocument")
        ? Boolean(partial.applyI18nDocument)
        : runtimeState.applyI18nDocument;

    if (
      nextReady === runtimeState.ready &&
      nextProvider === runtimeState.EventsProvider &&
      nextSession === runtimeState.session &&
      nextI18nProvider === runtimeState.I18nProvider &&
      nextI18n === runtimeState.i18n &&
      nextApplyI18nDocument === runtimeState.applyI18nDocument
    ) {
      return runtimeState;
    }

    runtimeState = Object.freeze({
      ready: nextReady,
      EventsProvider: nextProvider,
      session: nextSession,
      I18nProvider: nextI18nProvider,
      i18n: nextI18n,
      applyI18nDocument: nextApplyI18nDocument,
    });
    commitChange({ sync: runtimeOptions.sync !== false });
    return runtimeState;
  }

  function clearAll({ sync = true } = {}) {
    const hadPortals = portals.size > 0;
    const hadSubtrees = subtrees.size > 0;
    portals.clear();
    subtrees.clear();
    if (hadPortals || hadSubtrees) {
      commitChange({ sync, portalsChanged: hadPortals, subtreesChanged: hadSubtrees });
    }
  }

  function dispose() {
    if (disposed) return;
    clearAll({ sync: true });
    runtimeState = DEFAULT_RUNTIME;
    rebuildSnapshot({ portalsChanged: true, subtreesChanged: true });
    emitListeners();
    disposed = true;
    listeners.clear();
    activeLifecycleTokens.clear();
  }

  function _registerOutlet() {
    mountedOutlets += 1;
    return () => {
      mountedOutlets = Math.max(0, mountedOutlets - 1);
    };
  }

  function _enterFlush() {
    flushDepth += 1;
  }

  function _exitFlush() {
    flushDepth = Math.max(0, flushDepth - 1);
  }

  function _enterLifecycle() {
    const token = enterReactLifecycle();
    activeLifecycleTokens.add(token);
    scheduleMicrotask(() => {
      activeLifecycleTokens.delete(token);
    });
    return token;
  }

  function _exitLifecycle(token) {
    if (token) {
      activeLifecycleTokens.delete(token);
      exitReactLifecycle(token);
    }
  }

  return {
    subscribe,
    getSnapshot,
    getServerSnapshot,
    getPortalsSnapshot,
    getServerPortalsSnapshot,
    getSubtreesSnapshot,
    getServerSubtreesSnapshot,
    getRuntimeSnapshot,
    getServerRuntimeSnapshot,
    render,
    setPortal: render,
    clear,
    removePortal: clear,
    setSubtree,
    removeSubtree,
    setRuntime,
    clearAll,
    dispose,
    hasPortal: (host) => portals.has(host),
    getPortalCount: () => portals.size,
    getSubtreeCount: () => subtrees.size,
    isMounted: () => mountedOutlets > 0,
    isDisposed: () => disposed,
    isInLifecycle,
    runWithFlushGuard,
    _registerOutlet,
    _enterFlush,
    _exitFlush,
    _enterLifecycle,
    _exitLifecycle,
  };
}

export function usePortalStoreSnapshot(store) {
  return useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getServerSnapshot,
  );
}

export function usePortalRuntime(store) {
  return useSyncExternalStore(
    store.subscribe,
    store.getRuntimeSnapshot,
    store.getServerRuntimeSnapshot,
  );
}

/**
 * Marks the beginning of a sibling React commit/effect phase so nested
 * presentation.render() calls inside feature hooks avoid reentrant flushSync.
 */
export function LifecyclePhaseStart({ store, tokenRef }) {
  useLayoutEffect(() => {
    if (!store || !tokenRef) return;
    tokenRef.current.layout = store._enterLifecycle();
  });

  useEffect(() => {
    if (!store || !tokenRef) return;
    tokenRef.current.passive = store._enterLifecycle();
  });

  return null;
}

export function LifecyclePhaseEnd({ store, tokenRef }) {
  useLayoutEffect(() => {
    if (!store || !tokenRef) return;
    store._exitLifecycle(tokenRef.current.layout);
    tokenRef.current.layout = null;
  });

  useEffect(() => {
    if (!store || !tokenRef) return;
    store._exitLifecycle(tokenRef.current.passive);
    tokenRef.current.passive = null;
  });

  return null;
}

/**
 * Renders every registered feature .Component subtree inside the single root.
 */
export function FeatureSubtrees({ store }) {
  const subtrees = useSyncExternalStore(
    store.subscribe,
    store.getSubtreesSnapshot,
    store.getServerSubtreesSnapshot,
  );
  if (!subtrees.length) {
    return null;
  }
  return subtrees.map((entry) => (
    <React.Fragment key={entry.key}>{entry.element}</React.Fragment>
  ));
}

/**
 * Renders every dynamic feature view into its target DOM host via React 19
 * createPortal inside the single mounted React root.
 */
export function PortalOutlets({ store }) {
  const portals = useSyncExternalStore(
    store.subscribe,
    store.getPortalsSnapshot,
    store.getServerPortalsSnapshot,
  );

  useLayoutEffect(() => {
    if (!store || typeof store._registerOutlet !== "function") {
      return undefined;
    }
    return store._registerOutlet();
  }, [store]);

  if (!portals.length) {
    return null;
  }

  return portals.map((entry) =>
    isPortalHost(entry.host)
      ? createPortal(entry.element, entry.host, entry.key)
      : null,
  );
}

/**
 * Builds the `services.presentation` contract consumed by Studio features and
 * isolated fixture tests. Backed exclusively by the single-root portal store.
 */
export function createPresentationService({ views = {}, portalStore = null, store = null } = {}) {
  const activeStore = portalStore || store || createPortalStore();
  return {
    React,
    views: { ...views },
    store: activeStore,
    render(host, element, options) {
      return activeStore.render(host, element, options);
    },
    clear(host, options) {
      activeStore.clear(host, options);
    },
    setSubtree(id, element, options) {
      return activeStore.setSubtree(id, element, options);
    },
    removeSubtree(id, options) {
      activeStore.removeSubtree(id, options);
    },
    dispose() {
      activeStore.dispose();
    },
  };
}
