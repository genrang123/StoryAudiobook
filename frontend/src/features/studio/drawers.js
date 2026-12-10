import { DELEGATING_SHADOW_TAGS } from "./constants.js";
import {
  deriveDrawersViewModel,
  deriveReadinessViewModel,
} from "./presentation/index.js";
import { patchCreateProjectDialogModel } from "../settings/presentation/updaters.js";

export function createDrawersModule(ctx) {
  const { state, els, core, workspacePresentation } = ctx;

  function isNodeRenderedVisible(node) {
    if (!node || node.isConnected === false || node.hidden) return false;
    if (typeof node.closest === "function" && (node.closest("[hidden]") || node.closest("[inert]"))) {
      return false;
    }
    const win = core.getWin();
    if (win && typeof win.getComputedStyle === "function") {
      try {
        const cs = win.getComputedStyle(node);
        if (cs && (cs.display === "none" || cs.visibility === "hidden")) return false;
      } catch (_err) {
        // Ignore stub DOMs.
      }
    }
    if (typeof node.getClientRects === "function") {
      const rects = node.getClientRects();
      if (!rects || rects.length === 0) return false;
    } else if (typeof node.getBoundingClientRect === "function") {
      const rect = node.getBoundingClientRect();
      if (rect && rect.width === 0 && rect.height === 0) return false;
    }
    return true;
  }

  function isTabbableControl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (
      el.disabled === true ||
      (typeof el.hasAttribute === "function" && el.hasAttribute("disabled")) ||
      (typeof el.getAttribute === "function" && el.getAttribute("aria-disabled") === "true")
    ) {
      return false;
    }
    const tag = String(el.tagName || "").toUpperCase();
    if (DELEGATING_SHADOW_TAGS.has(tag)) {
      if (!isNodeRenderedVisible(el)) return false;
      if (el.shadowRoot && typeof el.shadowRoot.querySelector === "function") {
        const inner = el.shadowRoot.querySelector('button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
        if (
          inner &&
          (inner.disabled ||
            (typeof inner.getAttribute === "function" && inner.getAttribute("aria-disabled") === "true"))
        ) {
          return false;
        }
      }
      return true;
    }
    if (tag === "A") {
      if (typeof el.hasAttribute === "function" && !el.hasAttribute("href")) return false;
      if (typeof el.getAttribute === "function" && el.getAttribute("tabindex") === "-1") return false;
      return isNodeRenderedVisible(el);
    }
    if (tag === "BUTTON" || tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") {
      if (tag === "INPUT" && String(el.type || "").toLowerCase() === "hidden") return false;
      if (
        (typeof el.getAttribute === "function" && el.getAttribute("tabindex") === "-1") ||
        (typeof el.tabIndex === "number" && el.tabIndex < 0)
      ) {
        return false;
      }
      return isNodeRenderedVisible(el);
    }
    if (tag === "SUMMARY") {
      return isNodeRenderedVisible(el);
    }
    if (typeof el.hasAttribute === "function" && el.hasAttribute("tabindex")) {
      const ti = Number(el.getAttribute("tabindex"));
      if (!Number.isNaN(ti) && ti >= 0) return isNodeRenderedVisible(el);
    }
    return false;
  }

  function getDrawerTabbables(drawerEl) {
    if (!drawerEl || typeof drawerEl.querySelectorAll !== "function") return [];
    const selector = [
      "a[href]",
      "button",
      "input",
      "select",
      "textarea",
      "summary",
      "[tabindex]",
      "sakuga-button",
      "sakuga-toggle",
      "sakuga-select",
      "sakuga-input",
      "sakuga-checkbox",
      "sakuga-slider",
      "sakuga-tabs",
    ].join(",");
    const candidates = drawerEl.querySelectorAll(selector);
    const out = [];
    for (const el of candidates) {
      if (isTabbableControl(el)) out.push(el);
    }
    return out;
  }

  function getActiveDrawer() {
    const active = workspacePresentation ? workspacePresentation.getSlice("drawers").activeDrawer : null;
    if (active === "library" && els.libraryDrawer) return els.libraryDrawer;
    if (active === "output" && els.outputPane) return els.outputPane;
    if (els.libraryDrawer && els.libraryDrawer.classList && els.libraryDrawer.classList.contains("is-drawer-open")) {
      return els.libraryDrawer;
    }
    if (els.outputPane && els.outputPane.classList && els.outputPane.classList.contains("is-drawer-open")) {
      return els.outputPane;
    }
    return null;
  }

  function hasTopLayerOverlayOverDrawer() {
    const doc = core.getDoc();
    if (doc && typeof doc.querySelector === "function" && doc.querySelector("dialog[open]")) {
      return true;
    }
    if (els.projectContextMenu && !els.projectContextMenu.hidden) {
      return true;
    }
    return false;
  }

  function setDrawerBackgroundInert(activeDrawer) {
    const mode = activeDrawer === els.libraryDrawer
      ? "library"
      : (activeDrawer === els.outputPane ? "output" : null);
    if (workspacePresentation) {
      workspacePresentation.setSlice("drawers", deriveDrawersViewModel(mode));
    }
  }

  function focusFirstInDrawer(drawerEl) {
    if (!drawerEl) return;
    const tabbables = getDrawerTabbables(drawerEl);
    if (tabbables.length > 0) {
      core.safeFocus(tabbables[0]);
    } else {
      core.safeFocus(drawerEl);
    }
  }

  function closeDrawers({ restoreFocus = false } = {}) {
    if (workspacePresentation) {
      workspacePresentation.setSlice("drawers", deriveDrawersViewModel(null));
    }
    const opener = state.drawerOpener;
    state.drawerOpener = null;
    if (restoreFocus && opener) {
      core.safeFocus(opener);
    }
  }

  function toggleLibraryDrawer(opener) {
    if (!els.libraryDrawer) return;
    const curActive = workspacePresentation ? workspacePresentation.getSlice("drawers").activeDrawer : null;
    const willOpen = curActive !== "library";
    const player = core.playerApi();
    if (willOpen && player && typeof player.setVolumePopoverOpen === "function") {
      player.setVolumePopoverOpen(false);
    }
    closeDrawers({ restoreFocus: !willOpen });
    if (willOpen) {
      state.drawerOpener = opener || els.railToggleBtn;
      if (workspacePresentation) {
        workspacePresentation.setSlice("drawers", deriveDrawersViewModel("library"));
      }
      focusFirstInDrawer(els.libraryDrawer);
    }
  }

  function toggleOutputDrawer(opener) {
    if (!els.outputPane) return;
    const curActive = workspacePresentation ? workspacePresentation.getSlice("drawers").activeDrawer : null;
    const willOpen = curActive !== "output";
    const player = core.playerApi();
    if (willOpen && player && typeof player.setVolumePopoverOpen === "function") {
      player.setVolumePopoverOpen(false);
    }
    closeDrawers({ restoreFocus: !willOpen });
    if (willOpen) {
      state.drawerOpener = opener || els.outputToggleBtn || els.mobileOutputBtn;
      if (workspacePresentation) {
        workspacePresentation.setSlice("drawers", deriveDrawersViewModel("output"));
      }
      focusFirstInDrawer(els.outputPane);
    }
  }

  function renderGlobalReadiness() {
    const status = state.status;
    if (!status || !status.readiness) return;
    const vm = deriveReadinessViewModel(status, core);
    if (workspacePresentation) {
      workspacePresentation.setSlice("readiness", vm);
    }
    if (vm.uploadHintText) {
      patchCreateProjectDialogModel(ctx.settingsPresentation, {
        uploadHint: vm.uploadHintText,
      });
    }
  }

  return {
    isNodeRenderedVisible,
    isTabbableControl,
    getDrawerTabbables,
    getActiveDrawer,
    hasTopLayerOverlayOverDrawer,
    setDrawerBackgroundInert,
    focusFirstInDrawer,
    closeDrawers,
    toggleLibraryDrawer,
    toggleOutputDrawer,
    renderGlobalReadiness,
  };
}
