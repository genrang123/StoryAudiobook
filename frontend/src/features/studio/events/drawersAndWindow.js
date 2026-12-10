import {
  callAction,
  createNativeInteropRef,
  getSessionDoc,
  getSessionState,
  getSessionWin,
  resolveEl,
} from "./shared.js";

/**
 * Detect whether a native `<dialog open>` or native/shadow `<select:open>`
 * top-layer popup is open so global Escape does not steal dismissal from it.
 */
export function hasOpenNativeTopLayerPopup(event, doc) {
  if (!doc) return false;
  if (typeof doc.querySelector === "function" && doc.querySelector("dialog[open]")) {
    return true;
  }
  const isSelectOpen = (node) => {
    if (!node || typeof node.matches !== "function") return false;
    try {
      return node.matches("select:open");
    } catch (_err) {
      return false;
    }
  };
  if (event && typeof event.composedPath === "function") {
    for (const node of event.composedPath()) {
      if (isSelectOpen(node)) return true;
    }
  }
  if (typeof doc.querySelector === "function") {
    try {
      if (doc.querySelector("select:open")) return true;
    } catch (_err) {
      // Ignore environments without :open selector support.
    }
  }
  if (typeof doc.querySelectorAll === "function") {
    const selects = doc.querySelectorAll("sakuga-select");
    for (const host of selects) {
      const inner = host && host.shadowRoot && host.shadowRoot.querySelector("select");
      if (isSelectOpen(inner)) return true;
    }
  }
  return false;
}

/**
 * Feature JSX event bindings for mobile/tablet drawer toggles, drawer backdrop,
 * and skip-to-main navigation link.
 */
export function createDrawerAndChromeEventBindings(session) {
  const handleRailToggleClick = (event) => {
    const btn = resolveEl(session, "railToggleBtn", "rail-toggle-btn", event);
    callAction(session, "toggleLibraryDrawer", btn);
  };

  const handleOutputToggleClick = (event) => {
    const btn = resolveEl(session, "outputToggleBtn", "output-toggle-btn", event);
    callAction(session, "toggleOutputDrawer", btn);
  };

  const handleMobileOutputClick = (event) => {
    const btn = resolveEl(session, "mobileOutputBtn", "mobile-output-btn", event);
    callAction(session, "toggleOutputDrawer", btn);
  };

  const handleDrawerBackdropClick = () => {
    callAction(session, "closeProjectContextMenu");
    callAction(session, "closeDrawers", { restoreFocus: true });
  };

  const handleSkipLinkClick = (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (callAction(session, "isSettingsPageVisible")) {
      const target =
        resolveEl(session, "settingsContent", "settings-content") ||
        resolveEl(session, "setupTitle", "setup-title") ||
        resolveEl(session, "settingsPage", "settings-page");
      callAction(session, "safeFocus", target);
    } else {
      const target =
        resolveEl(session, "readerPane", "reader-pane") ||
        resolveEl(session, "projectTitle", "project-title");
      callAction(session, "safeFocus", target);
    }
  };

  return {
    railToggleBtn: {
      onClick: handleRailToggleClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleRailToggleClick }]),
    },
    outputToggleBtn: {
      onClick: handleOutputToggleClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOutputToggleClick }]),
    },
    mobileOutputBtn: {
      onClick: handleMobileOutputClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleMobileOutputClick }]),
    },
    drawerBackdrop: {
      onClick: handleDrawerBackdropClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleDrawerBackdropClick }]),
    },
    skipLink: {
      onClick: handleSkipLinkClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSkipLinkClick }]),
    },
  };
}

/**
 * Focused browser-only global effect:
 *  - Capture-phase long-press synthetic click suppression & outside-menu close
 *  - Document-level Tab drawer focus trap, focusin guard, and Escape priority chain
 *  - Window resize context menu dismissal
 *  - Responsive `matchMedia` drawer collapse listeners (1020px desktop, 768px tablet)
 *  - Window `popstate` & `hashchange` SPA route synchronization
 *  - Window `pagehide` install poll & voice preview teardown
 *
 * Returns an explicit cleanup function that removes every registered listener.
 */
export function installWindowAndDocumentEffects(session) {
  if (!session) return () => {};
  const doc = getSessionDoc(session);
  const win = getSessionWin(session);
  const cleanups = [];

  if (doc && typeof doc.addEventListener === "function") {
    const suppressSyntheticLongPress = (event) => {
      if (!callAction(session, "isSuppressedLongPressEvent", event)) return;
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (event && typeof event.stopImmediatePropagation === "function") event.stopImmediatePropagation();
      if (event && event.type === "click") {
        const state = getSessionState(session);
        const pending = state ? state.pendingLongPressRelease : null;
        if (pending && pending.el && pending.el.dataset) {
          delete pending.el.dataset.suppressClickUntil;
        }
        if (state) state.pendingLongPressRelease = null;
      }
    };

    const handleOutsideMenuInteraction = (event) => {
      const state = getSessionState(session);
      if (event && event.type === "pointerdown") {
        const pending = state ? state.pendingLongPressRelease : null;
        if (pending && pending.releasedAt > 0) {
          if (pending.el && pending.el.dataset) {
            delete pending.el.dataset.suppressClickUntil;
          }
          state.pendingLongPressRelease = null;
        }
      }
      const contextMenu = resolveEl(session, "projectContextMenu", "project-context-menu");
      if (!contextMenu || contextMenu.hidden) return;
      if (
        event &&
        (event.type === "click" || event.type === "mousedown" || event.type === "mouseup") &&
        callAction(session, "isSuppressedLongPressEvent", event)
      ) {
        return;
      }
      if (event && event.type === "click" && state && Date.now() - state.contextMenuOpenedAt < 180) {
        return;
      }
      const target = event && event.target ? event.target : null;
      if (target && typeof contextMenu.contains === "function" && contextMenu.contains(target)) {
        return;
      }
      callAction(session, "closeProjectContextMenu", { restoreFocus: false });
    };

    const handleDocumentKeyDown = (event) => {
      if (event.key === "Tab" && !event.defaultPrevented) {
        if (callAction(session, "isSettingsPageVisible")) return;
        const activeDrawer = callAction(session, "getActiveDrawer");
        if (!activeDrawer || callAction(session, "hasTopLayerOverlayOverDrawer")) return;
        const tabbables = callAction(session, "getDrawerTabbables", activeDrawer) || [];
        if (tabbables.length === 0) {
          event.preventDefault();
          callAction(session, "safeFocus", activeDrawer);
          return;
        }
        const active = doc.activeElement;
        const idx = tabbables.indexOf(active);
        if (!event.shiftKey) {
          if (idx === -1 || idx === tabbables.length - 1) {
            event.preventDefault();
            callAction(session, "safeFocus", tabbables[0]);
          }
        } else if (idx <= 0) {
          event.preventDefault();
          callAction(session, "safeFocus", tabbables[tabbables.length - 1]);
        }
        return;
      }

      if (event.key === "Escape" && !event.defaultPrevented) {
        if (callAction(session, "isSettingsPageVisible")) return;
        const contextMenu = resolveEl(session, "projectContextMenu", "project-context-menu");
        if (contextMenu && !contextMenu.hidden) {
          event.preventDefault();
          callAction(session, "closeProjectContextMenu", { restoreFocus: true });
          return;
        }
        if (hasOpenNativeTopLayerPopup(event, doc)) return;
        const libraryDrawer = resolveEl(session, "libraryDrawer", "library-drawer");
        const outputPane = resolveEl(session, "outputPane", "output-pane");
        const libOpen = Boolean(libraryDrawer && libraryDrawer.classList.contains("is-drawer-open"));
        const outOpen = Boolean(outputPane && outputPane.classList.contains("is-drawer-open"));
        if (libOpen || outOpen) {
          event.preventDefault();
          callAction(session, "closeDrawers", { restoreFocus: true });
          return;
        }
        const state = getSessionState(session);
        if (state && state.revealedChapterActionKey && state.projectDetail) {
          const activeChapter = callAction(session, "getSelectedChapter", state.projectDetail);
          if (activeChapter && activeChapter.included !== false) {
            state.revealedChapterActionKey = "";
            callAction(session, "syncChapterInclusionBars", state.projectDetail, activeChapter);
          }
        }
      }
    };

    const handleDocumentFocusIn = (event) => {
      if (callAction(session, "isSettingsPageVisible")) return;
      const activeDrawer = callAction(session, "getActiveDrawer");
      if (!activeDrawer || callAction(session, "hasTopLayerOverlayOverDrawer")) return;
      const target = event && event.target ? event.target : null;
      if (!target || typeof activeDrawer.contains !== "function") return;
      if (activeDrawer.contains(target)) return;
      const toastBanner = resolveEl(session, "toastBanner", "toast-banner");
      if (toastBanner && typeof toastBanner.contains === "function" && toastBanner.contains(target)) {
        return;
      }
      callAction(session, "focusFirstInDrawer", activeDrawer);
    };

    doc.addEventListener("mousedown", suppressSyntheticLongPress, true);
    doc.addEventListener("mouseup", suppressSyntheticLongPress, true);
    doc.addEventListener("click", suppressSyntheticLongPress, true);
    doc.addEventListener("pointerdown", handleOutsideMenuInteraction, true);
    doc.addEventListener("click", handleOutsideMenuInteraction, true);
    doc.addEventListener("keydown", handleDocumentKeyDown);
    doc.addEventListener("focusin", handleDocumentFocusIn);

    cleanups.push(() => {
      if (typeof doc.removeEventListener !== "function") return;
      doc.removeEventListener("mousedown", suppressSyntheticLongPress, true);
      doc.removeEventListener("mouseup", suppressSyntheticLongPress, true);
      doc.removeEventListener("click", suppressSyntheticLongPress, true);
      doc.removeEventListener("pointerdown", handleOutsideMenuInteraction, true);
      doc.removeEventListener("click", handleOutsideMenuInteraction, true);
      doc.removeEventListener("keydown", handleDocumentKeyDown);
      doc.removeEventListener("focusin", handleDocumentFocusIn);
    });
  }

  if (win && typeof win.addEventListener === "function") {
    const handleResize = () => {
      callAction(session, "closeProjectContextMenu", { restoreFocus: false });
    };
    const handleRouteChange = () => {
      callAction(session, "handleLocationRouteChange");
    };
    const handlePageHide = () => {
      callAction(session, "stopAllTtsInstallPolls");
      callAction(session, "stopSettingsVoicePreview", { clearError: true });
    };

    win.addEventListener("resize", handleResize);
    win.addEventListener("popstate", handleRouteChange);
    win.addEventListener("hashchange", handleRouteChange);
    win.addEventListener("pagehide", handlePageHide);

    cleanups.push(() => {
      if (typeof win.removeEventListener !== "function") return;
      win.removeEventListener("resize", handleResize);
      win.removeEventListener("popstate", handleRouteChange);
      win.removeEventListener("hashchange", handleRouteChange);
      win.removeEventListener("pagehide", handlePageHide);
    });
  }

  if (win && typeof win.matchMedia === "function") {
    const desktopMq = win.matchMedia("(min-width: 1020px)");
    const handleDesktopMqChange = (evt) => {
      if (evt && evt.matches) callAction(session, "closeDrawers");
    };
    if (desktopMq && typeof desktopMq.addEventListener === "function") {
      desktopMq.addEventListener("change", handleDesktopMqChange);
      cleanups.push(() => {
        if (typeof desktopMq.removeEventListener === "function") {
          desktopMq.removeEventListener("change", handleDesktopMqChange);
        }
      });
    }

    const tabletMq = win.matchMedia("(min-width: 768px)");
    const handleTabletMqChange = (evt) => {
      const libraryDrawer = resolveEl(session, "libraryDrawer", "library-drawer");
      if (evt && evt.matches && libraryDrawer && libraryDrawer.classList.contains("is-drawer-open")) {
        callAction(session, "closeDrawers");
      }
    };
    if (tabletMq && typeof tabletMq.addEventListener === "function") {
      tabletMq.addEventListener("change", handleTabletMqChange);
      cleanups.push(() => {
        if (typeof tabletMq.removeEventListener === "function") {
          tabletMq.removeEventListener("change", handleTabletMqChange);
        }
      });
    }
  }

  return () => {
    for (const cleanup of cleanups) {
      cleanup();
    }
  };
}
