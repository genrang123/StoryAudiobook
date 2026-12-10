export function resolveService(services, key) {
  if (!services || typeof services !== "object") return null;
  const val = services[key];
  if (typeof val === "function") {
    return val() || null;
  }
  return val || null;
}

export function createExternalStore(createInitialSnapshot, runtime) {
  let snapshot = createInitialSnapshot();
  const listeners = new Set();

  function getSnapshot() {
    return snapshot;
  }

  function subscribe(listener) {
    if (typeof listener !== "function") return () => {};
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  function notify() {
    for (const listener of Array.from(listeners)) {
      listener();
    }
  }

  function update(partialOrFn) {
    const patch = typeof partialOrFn === "function" ? partialOrFn(snapshot) : partialOrFn;
    if (!patch || typeof patch !== "object") return false;
    let changed = false;
    for (const key of Object.keys(patch)) {
      if (!Object.is(snapshot[key], patch[key])) {
        changed = true;
        break;
      }
    }
    if (!changed) return false;
    snapshot = Object.assign({}, snapshot, patch);
    notify();
    return true;
  }

  function reset() {
    snapshot = createInitialSnapshot();
    notify();
  }

  return {
    getSnapshot,
    subscribe,
    update,
    reset,
    runtime,
  };
}

/**
 * Explicit single-root presentation interface over `services.presentation`
 * (backed by `frontend/src/app/portalStore.jsx`).
 *
 * Never creates per-feature fallback roots and never re-invokes a throwing
 * callback after `flushSync`.
 */
export function createPresentationClient(services = {}) {
  function getPresentation() {
    return resolveService(services, "presentation");
  }

  function getView(name, fallback) {
    const pres = getPresentation();
    return (pres && pres.views && pres.views[name]) || fallback;
  }

  function runSync(fn) {
    if (typeof fn !== "function") return undefined;
    const portalStore = getPresentation()?.store;
    if (portalStore && typeof portalStore.runWithFlushGuard === "function") {
      return portalStore.runWithFlushGuard(fn);
    }
    return fn();
  }

  function render(host, element, options) {
    if (!host || typeof host !== "object") return null;
    const pres = getPresentation();
    if (!pres || typeof pres.render !== "function") return null;
    return pres.render(host, element, options);
  }

  function clear(host, options) {
    if (!host || typeof host !== "object") return;
    const pres = getPresentation();
    if (pres && typeof pres.clear === "function") {
      pres.clear(host, options);
    }
  }

  function setSubtree(id, element, options) {
    if (!id) return null;
    const pres = getPresentation();
    if (!pres || typeof pres.setSubtree !== "function") return null;
    return pres.setSubtree(id, element, options);
  }

  function removeSubtree(id, options) {
    if (!id) return;
    const pres = getPresentation();
    if (pres && typeof pres.removeSubtree === "function") {
      pres.removeSubtree(id, options);
    }
  }

  return {
    getPresentation,
    getView,
    runSync,
    render,
    clear,
    setSubtree,
    removeSubtree,
  };
}

export function subscribeLocaleChanges(i18n, listener) {
  if (typeof listener !== "function") return () => {};
  if (i18n && typeof i18n.subscribe === "function") {
    const unsub = i18n.subscribe(listener);
    return typeof unsub === "function" ? unsub : () => {};
  }
  if (typeof globalThis !== "undefined" && typeof globalThis.addEventListener === "function") {
    globalThis.addEventListener("studio:localechange", listener);
    return () => {
      if (typeof globalThis.removeEventListener === "function") {
        globalThis.removeEventListener("studio:localechange", listener);
      }
    };
  }
  return () => {};
}
