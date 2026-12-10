import React from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { runSyncCommit } from "../shared/react/syncCommit.js";
import {
  createPortalStore,
  createPresentationService,
  emptyContainer,
  FeatureSubtrees,
  LifecyclePhaseEnd,
  LifecyclePhaseStart,
  PortalOutlets,
  usePortalRuntime,
  usePortalStoreSnapshot,
} from "./portalStore.jsx";

export {
  createPortalStore,
  createPresentationService,
  emptyContainer,
  FeatureSubtrees,
  LifecyclePhaseEnd,
  LifecyclePhaseStart,
  PortalOutlets,
  usePortalRuntime,
  usePortalStoreSnapshot,
};

/**
 * Safely execute a React root mount/render/unmount synchronously via flushSync
 * while notifying an optional portal store so nested callbacks never trigger
 * reentrant flushSync.
 */
function runRootSync(fn, portalStore) {
  if (portalStore && typeof portalStore._enterFlush === "function") {
    portalStore._enterFlush();
  }
  try {
    return runSyncCommit(fn, { allowFlush: true });
  } finally {
    if (portalStore && typeof portalStore._exitFlush === "function") {
      portalStore._exitFlush();
    }
  }
}

/**
 * Mount or hydrate ONE lifecycle-owned React 19 root onto `host`.
 *
 * - Uses `hydrateRoot` when `hydrate` is enabled and `host` already contains SSR DOM.
 * - Uses `createRoot` otherwise (empty host, React demo, or isolated fixture mount).
 * - Never wraps in <React.StrictMode> to prevent duplicate mount/effect side effects.
 * - Returns a lifecycle handle `{ root, host, hydrated, update, unmount }`.
 */
export function mountSingleRoot(host, element, options = {}) {
  if (!host || typeof host !== "object") {
    return null;
  }

  const { hydrate = true, portalStore = null, onRecoverableError } = options;
  const hasExistingChildren = Boolean(host.hasChildNodes && host.hasChildNodes());
  const shouldHydrate = Boolean(hydrate && hasExistingChildren);

  let root = null;
  let unmounted = false;

  const rootOptions =
    typeof onRecoverableError === "function" ? { onRecoverableError } : undefined;

  runRootSync(() => {
    if (shouldHydrate) {
      root = hydrateRoot(host, element, rootOptions);
    } else {
      root = createRoot(host, rootOptions);
      root.render(element);
    }
  }, portalStore);

  return {
    root,
    host,
    hydrated: shouldHydrate,
    isUnmounted: () => unmounted,
    update(nextElement) {
      if (unmounted || !root) return;
      runRootSync(() => {
        root.render(nextElement);
      }, portalStore);
    },
    unmount() {
      if (unmounted || !root) return;
      unmounted = true;
      const targetRoot = root;
      root = null;
      runRootSync(() => {
        targetRoot.unmount();
      }, portalStore);
    },
  };
}

/**
 * Convenience helper for isolated fixture tests that want a standalone single
 * React root hosting only <FeatureSubtrees /> + <PortalOutlets /> (no StudioShell).
 */
export function mountPortalHost(host, options = {}) {
  if (!host || typeof host !== "object") {
    return null;
  }
  const portalStore = options.portalStore || createPortalStore({ initialReady: true });
  const tokenRef = { current: { layout: null, passive: null } };

  const tree = (
    <>
      <LifecyclePhaseStart store={portalStore} tokenRef={tokenRef} />
      <FeatureSubtrees store={portalStore} />
      <PortalOutlets store={portalStore} />
      <LifecyclePhaseEnd store={portalStore} tokenRef={tokenRef} />
    </>
  );

  const handle = mountSingleRoot(host, tree, {
    hydrate: false,
    portalStore,
    onRecoverableError: options.onRecoverableError,
  });

  return {
    ...handle,
    portalStore,
    dispose() {
      portalStore.dispose();
      handle?.unmount();
    },
  };
}
