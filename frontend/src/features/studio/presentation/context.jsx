import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useSyncExternalStore,
} from "react";
import { useStudioEvents } from "../StudioEvents.jsx";
import { DEFAULT_WORKSPACE_SNAPSHOT } from "./store.js";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

const NOOP_SUBSCRIBE = () => () => {};
const GET_DEFAULT_SNAPSHOT = () => DEFAULT_WORKSPACE_SNAPSHOT;

export const WorkspacePresentationContext = createContext(null);
WorkspacePresentationContext.displayName = "WorkspacePresentationContext";

/**
 * Explicit provider for the per-app workspace presentation store.
 *
 * Components inside `<StudioEventsProvider session={session}>` also automatically
 * inherit `session.workspacePresentation` when no explicit provider wraps them,
 * while SSR (`renderToString(<StudioShell />)`) resolves `null` and renders
 * immutable SSR defaults with zero hydration mismatch.
 */
export function WorkspacePresentationProvider({ store = null, children }) {
  return (
    <WorkspacePresentationContext.Provider value={store || null}>
      {children}
    </WorkspacePresentationContext.Provider>
  );
}

/**
 * Resolve the active per-app workspace presentation store from explicit context
 * or from the active StudioEventsProvider session. Returns `null` during SSR.
 */
export function useWorkspacePresentationStore(overrideStore = null) {
  const ctxStore = useContext(WorkspacePresentationContext);
  const studioEvents = useStudioEvents();
  if (overrideStore) return overrideStore;
  if (ctxStore) return ctxStore;
  const session = studioEvents && studioEvents.session ? studioEvents.session : null;
  if (session) {
    if (session.workspacePresentation) {
      return session.workspacePresentation;
    }
    if (session.actions && typeof session.actions.getWorkspacePresentation === "function") {
      return session.actions.getWorkspacePresentation();
    }
  }
  return null;
}

/**
 * Subscribe to the full workspace presentation snapshot.
 */
export function useWorkspaceSnapshot(overrideStore = null) {
  const store = useWorkspacePresentationStore(overrideStore);

  useIsomorphicLayoutEffect(() => {
    if (!store || typeof store._registerConsumer !== "function") return undefined;
    return store._registerConsumer();
  }, [store]);

  const subscribe = useCallback(
    (listener) => (store ? store.subscribe(listener) : NOOP_SUBSCRIBE(listener)),
    [store],
  );
  const getSnapshot = useCallback(
    () => (store ? store.getSnapshot() : DEFAULT_WORKSPACE_SNAPSHOT),
    [store],
  );
  const getServerSnapshot = useCallback(
    () =>
      store && typeof store.getServerSnapshot === "function"
        ? store.getServerSnapshot()
        : GET_DEFAULT_SNAPSHOT(),
    [store],
  );

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

/**
 * Subscribe to a single immutable slice of the workspace presentation store so
 * each shell region re-renders only when its own view model changes.
 */
export function useWorkspaceSlice(sliceName, overrideStore = null) {
  const store = useWorkspacePresentationStore(overrideStore);

  useIsomorphicLayoutEffect(() => {
    if (!store || typeof store._registerConsumer !== "function") return undefined;
    return store._registerConsumer();
  }, [store]);

  const subscribe = useCallback(
    (listener) => (store ? store.subscribe(listener) : NOOP_SUBSCRIBE(listener)),
    [store],
  );
  const getSnapshot = useCallback(() => {
    const snap = store ? store.getSnapshot() : DEFAULT_WORKSPACE_SNAPSHOT;
    return snap[sliceName];
  }, [store, sliceName]);
  const getServerSnapshot = useCallback(() => {
    const snap =
      store && typeof store.getServerSnapshot === "function"
        ? store.getServerSnapshot()
        : DEFAULT_WORKSPACE_SNAPSHOT;
    return snap[sliceName];
  }, [store, sliceName]);

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

/**
 * Subscribe with a custom selector over the workspace presentation snapshot.
 * Selector must return a referentially stable value (e.g. primitive or frozen slice).
 */
export function useWorkspaceSelector(selector, overrideStore = null) {
  const store = useWorkspacePresentationStore(overrideStore);

  useIsomorphicLayoutEffect(() => {
    if (!store || typeof store._registerConsumer !== "function") return undefined;
    return store._registerConsumer();
  }, [store]);

  const subscribe = useCallback(
    (listener) => (store ? store.subscribe(listener) : NOOP_SUBSCRIBE(listener)),
    [store],
  );
  const getSnapshot = useCallback(
    () => selector(store ? store.getSnapshot() : DEFAULT_WORKSPACE_SNAPSHOT),
    [store, selector],
  );
  const getServerSnapshot = useCallback(
    () =>
      selector(
        store && typeof store.getServerSnapshot === "function"
          ? store.getServerSnapshot()
          : DEFAULT_WORKSPACE_SNAPSHOT,
      ),
    [store, selector],
  );

  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}
