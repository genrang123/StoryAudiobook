export function resolveWindow(services = {}) {
  if (services && typeof services === "object" && Object.prototype.hasOwnProperty.call(services, "window")) {
    return services.window || null;
  }
  return typeof window !== "undefined" ? window : null;
}

export function resolveDocument(services = {}) {
  if (services && typeof services === "object" && Object.prototype.hasOwnProperty.call(services, "document")) {
    return services.document || null;
  }
  const win = resolveWindow(services);
  if (win && win.document) return win.document;
  return typeof document !== "undefined" ? document : null;
}

export function hasSakugaButtonHost(win = null) {
  const targetWin = win || (typeof window !== "undefined" ? window : null);
  return Boolean(
    targetWin &&
    targetWin.customElements &&
    typeof targetWin.customElements.get === "function" &&
    targetWin.customElements.get("sakuga-button"),
  );
}

export function createPresentationBridge(services = {}) {
  function getPresentation() {
    if (!services || typeof services !== "object") return null;
    if (typeof services.presentation === "function") {
      return services.presentation() || null;
    }
    return services.presentation || null;
  }

  function flushSyncSafe(fn) {
    if (typeof fn !== "function") return;
    const store = getPresentation()?.store;
    return store ? store.runWithFlushGuard(fn) : fn();
  }

  function hasPortal(host) {
    if (!host || typeof host !== "object") return false;
    const pres = getPresentation();
    const portalStore = pres && pres.store;
    if (portalStore && typeof portalStore.hasPortal === "function") {
      return Boolean(portalStore.hasPortal(host));
    }
    return Boolean(host.childNodes && host.childNodes.length > 0);
  }

  function renderHost(host, element) {
    if (!host || typeof host !== "object") return null;
    return getPresentation().render(host, element);
  }

  function clearHost(host) {
    if (!host || typeof host !== "object") return;
    getPresentation()?.clear(host);
  }

  return {
    getPresentation,
    flushSyncSafe,
    hasPortal,
    renderHost,
    clearHost,
  };
}
