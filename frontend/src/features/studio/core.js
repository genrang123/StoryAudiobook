import { createLocalizedLabels } from "./constants.js";
import { loadPhaseAutoPreference, savePhaseAutoPreference } from "./state.js";
import {
  routeInlineFeedbackToModel,
  setFooterStatusInModel,
} from "../settings/presentation/updaters.js";

export function createCoreModule(ctx) {
  const { services, state, els, actions, dialogOpeners, lifecycle, notify } = ctx;

  function getWin() {
    if (services && services.window) return services.window;
    return typeof window !== "undefined" ? window : null;
  }

  function getDoc() {
    if (services && services.document) return services.document;
    return typeof document !== "undefined" ? document : null;
  }

  function studioI18n() {
    return (services && services.i18n) || null;
  }

  function uiLocale() {
    const i18n = studioI18n();
    const raw = i18n && typeof i18n.locale === "string"
      ? i18n.locale.trim().toLowerCase()
      : (i18n && typeof i18n.getLocale === "function"
        ? String(i18n.getLocale() || "").trim().toLowerCase()
        : "");
    return raw === "en" ? "en" : "vi";
  }

  function uiLocaleTag() {
    return uiLocale() === "en" ? "en-US" : "vi-VN";
  }

  function interpolateFallback(source, params) {
    const text = String(source ?? "");
    if (!params || typeof params !== "object") return text;
    return text.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => {
      if (Object.prototype.hasOwnProperty.call(params, key)) {
        const val = params[key];
        if (val !== undefined && val !== null) return String(val);
      }
      return match;
    });
  }

  function t(source, params = {}) {
    const i18n = studioI18n();
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return interpolateFallback(source, params);
  }

  function uiNumber(value, options) {
    const i18n = studioI18n();
    if (i18n && typeof i18n.number === "function") {
      return i18n.number(value, options);
    }
    const num = Number(value || 0);
    if (!Number.isFinite(num)) return String(value ?? "");
    try {
      return options ? num.toLocaleString("vi-VN", options) : num.toLocaleString("vi-VN");
    } catch (_err) {
      return String(num);
    }
  }

  const labels = createLocalizedLabels(t);

  function feedbackFx() {
    return (services && services.feedback) || null;
  }

  function readerApi() {
    return (services && services.reader) || null;
  }

  function playerApi() {
    return (services && services.player) || null;
  }

  function avatarApi() {
    return (services && services.avatars) || null;
  }

  function translationApi() {
    return (services && services.translation) || null;
  }

  function voicesApi() {
    return (services && services.voices) || null;
  }

  function batchApi() {
    return (services && services.batch) || null;
  }

  function presentationApi() {
    return (services && services.presentation) || null;
  }

  function sakugaApi() {
    if (services && services.sakuga) return services.sakuga;
    if (services && services.feedback && services.feedback.sakuga) return services.feedback.sakuga;
    const win = getWin();
    return win && win.SakugaFX ? win.SakugaFX : null;
  }

  function isPhaseAutoEnabled() {
    return Boolean(state.phaseAutoEnabled);
  }

  function safeFocus(node) {
    if (node && typeof node.focus === "function") {
      try {
        node.focus();
      } catch (_err) {
        // Ignore focus errors in mock/detached environments.
      }
    }
  }

  function setButtonDisabled(btn, disabled) {
    if (!btn) return;
    const isOff = Boolean(disabled);
    if ("disabled" in btn) {
      btn.disabled = isOff;
    } else if (typeof btn.toggleAttribute === "function") {
      btn.toggleAttribute("disabled", isOff);
    }
    const host = typeof btn.closest === "function"
      ? btn.closest("sakuga-studio-button, sakuga-button")
      : null;
    if (host && host !== btn) {
      host.disabled = isOff;
    }
  }

  let toastCloseDialog = null;

  function detachToastCloseListener() {
    const dialog = toastCloseDialog;
    toastCloseDialog = null;
    if (dialog && typeof dialog.removeEventListener === "function") {
      dialog.removeEventListener("close", handleToastHostDialogClose);
    }
  }

  function handleToastHostDialogClose() {
    detachToastCloseListener();
    syncToastHost();
  }

  if (lifecycle && typeof lifecycle.registerCleanup === "function") {
    lifecycle.registerCleanup(detachToastCloseListener);
  }

  function resolveToastHost() {
    const doc = getDoc();
    if (doc && typeof doc.querySelectorAll === "function") {
      const dialogs = doc.querySelectorAll("dialog[open]");
      if (dialogs && dialogs.length) {
        let topDialog = null;
        for (let i = dialogs.length - 1; i >= 0; i -= 1) {
          const d = dialogs[i];
          if (!d || d.isConnected === false) continue;
          try {
            if (typeof d.matches === "function" && d.matches(":modal")) {
              topDialog = d;
              break;
            }
          } catch (_err) {
            // Ignore environments without :modal selector support.
          }
          if (!topDialog) topDialog = d;
        }
        if (topDialog) return topDialog;
      }
    }
    return doc ? (doc.body || null) : null;
  }

  function syncToastHost(options = null) {
    if (state.disposed || (options && options.detachOnly === true)) {
      detachToastCloseListener();
      return;
    }
    const el = els.toastBanner;
    if (!el || el.isConnected === false || typeof el.parentNode === "undefined") {
      detachToastCloseListener();
      return;
    }
    const host = resolveToastHost();
    if (!host) {
      detachToastCloseListener();
      return;
    }
    if (toastCloseDialog && toastCloseDialog !== host) {
      detachToastCloseListener();
    }
    if (el.parentNode !== host && typeof host.appendChild === "function") {
      host.appendChild(el);
    }
    if (host.tagName === "DIALOG" && typeof host.addEventListener === "function") {
      if (toastCloseDialog !== host) {
        detachToastCloseListener();
        host.addEventListener("close", handleToastHostDialogClose, { once: true });
        toastCloseDialog = host;
      }
    } else {
      detachToastCloseListener();
    }
  }

  function showToast(message, tone = "info", durationMs = 0) {
    if (state.disposed) return;
    const el = els.toastBanner;
    if (!el || el.isConnected === false) return;
    syncToastHost();
    if (!message) {
      if (typeof el.hide === "function") {
        el.hide();
      } else {
        el.hidden = true;
        el.textContent = "";
      }
      return;
    }
    const cleanTone = tone === "error" || tone === "success" ? tone : "info";
    el.setAttribute("tone", cleanTone);
    if (typeof el.show === "function") {
      if (el.hidden) el.hidden = false;
      if (Number.isFinite(durationMs) && durationMs > 0) {
        el.setAttribute("duration", String(durationMs / 1000));
        el.setAttribute("data-app-duration", "1");
      } else if (typeof el.hasAttribute === "function" && el.hasAttribute("data-app-duration")) {
        el.removeAttribute("duration");
        el.removeAttribute("data-app-duration");
      }
      el.show(String(message), { tone: cleanTone, durationMs });
    } else {
      el.hidden = false;
      el.textContent = message;
      el.className = "studio-toast" + (cleanTone === "error" ? " is-error" : cleanTone === "success" ? " is-success" : "");
    }
  }

  function openModalWithReturnFocus(dialogEl, { opener = null, initialFocus = null } = {}) {
    if (!dialogEl) return;
    const doc = getDoc();
    const trigger = opener || (doc ? doc.activeElement : null);
    if (trigger && (!doc || trigger !== doc.body)) {
      dialogOpeners.set(dialogEl, trigger);
    }
    if (!dialogEl.open && typeof dialogEl.showModal === "function") {
      dialogEl.showModal();
    }
    syncToastHost();
    if (initialFocus) {
      safeFocus(initialFocus);
    }
  }

  function restoreModalOpenerFocus(dialogEl) {
    const opener = dialogOpeners.get(dialogEl);
    dialogOpeners.delete(dialogEl);
    if (opener && opener.isConnected !== false && !opener.hidden && !opener.disabled) {
      safeFocus(opener);
    }
  }

  function closeModalAndRestoreFocus(dialogEl, { restoreFocus = true } = {}) {
    if (!dialogEl) return;
    if (dialogEl.open && typeof dialogEl.close === "function") {
      dialogEl.close();
    }
    syncToastHost();
    if (restoreFocus) {
      restoreModalOpenerFocus(dialogEl);
    } else {
      dialogOpeners.delete(dialogEl);
    }
  }

  function formatDurationMs(ms) {
    if (!Number.isFinite(ms) || ms <= 0) return "";
    const totalSec = Math.round(ms / 1000);
    const hrs = Math.floor(totalSec / 3600);
    const mins = Math.floor((totalSec % 3600) / 60);
    const secs = totalSec % 60;
    const mm = String(mins).padStart(2, "0");
    const ss = String(secs).padStart(2, "0");
    return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function formatWordCount(words) {
    const n = Number(words || 0);
    if (n <= 0) return "";
    if (n >= 1000) {
      const compact = uiNumber(n / 1000, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
      return t("{count}k từ", { count: compact });
    }
    return t("{count} từ", { count: n });
  }

  function shortProjectCode(title) {
    const clean = String(title || "").trim();
    if (!clean) return "BOOK";
    if (clean.length <= 7) return clean;
    const words = clean.split(/[\s_-]+/).filter(Boolean);
    if (words.length >= 3) {
      return words.slice(0, 5).map((w) => w[0]).join("").toUpperCase();
    }
    return clean.slice(0, 6);
  }

  function normalizeEndpoint(url) {
    return String(url || "").trim().replace(/\/+$/, "").toLowerCase();
  }

  function formatTimeShort(isoString) {
    if (!isoString) return "";
    const date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleTimeString(uiLocaleTag(), { hour12: false });
  }

  function describeScope(detailOrVolumes, volumeId) {
    const volumes = Array.isArray(detailOrVolumes)
      ? detailOrVolumes
      : (detailOrVolumes && Array.isArray(detailOrVolumes.volumes) ? detailOrVolumes.volumes : []);
    if (volumeId === null || volumeId === undefined) {
      return volumes.length > 1 ? t("Tất cả ({count} tập)", { count: volumes.length }) : t("Toàn bộ truyện");
    }
    const match = volumes.find((v) => v.id === volumeId);
    return match
      ? t("Tập {id}: {title}", { id: match.id, title: match.title })
      : t("Tập {id}", { id: volumeId });
  }

  function getSettingsDialogReact() {
    return presentationApi();
  }

  function renderSettingsDialogView(host, viewName, props) {
    if (!host) return false;
    const sr = getSettingsDialogReact();
    if (!sr || !sr.React || !sr.views || typeof sr.render !== "function") {
      throw new Error(`Studio presentation runtime is required to render ${viewName}.`);
    }
    const View = sr.views[viewName];
    if (typeof View !== "function" && (typeof View !== "object" || View === null)) {
      throw new Error(`Studio presentation view "${viewName}" is not registered.`);
    }
    sr.render(host, sr.React.createElement(View, props));
    return true;
  }

  function clearSettingsDialogHost(host) {
    if (!host) return;
    const sr = getSettingsDialogReact();
    if (sr && typeof sr.clear === "function") {
      sr.clear(host);
    } else {
      host.textContent = "";
    }
  }

  function setInlineFeedback(el, message, tone = "info", options) {
    routeInlineFeedbackToModel(ctx.settingsPresentation, els, el, message, tone, options);
  }

  function setFooterStatus(message, tone = "info", options) {
    setFooterStatusInModel(ctx.settingsPresentation, message, tone, options);
  }

  function setPhaseAutoEnabled(enabled) {
    state.phaseAutoEnabled = Boolean(enabled);
    savePhaseAutoPreference(state.phaseAutoEnabled, getWin());
    notify();
    if (typeof actions.renderOutputPane === "function") {
      actions.renderOutputPane(state.projectDetail);
    }
  }

  return Object.assign(ctx.labels, labels, {
    getWin,
    getDoc,
    studioI18n,
    uiLocale,
    uiLocaleTag,
    interpolateFallback,
    t,
    uiNumber,
    feedbackFx,
    readerApi,
    playerApi,
    avatarApi,
    translationApi,
    voicesApi,
    batchApi,
    presentationApi,
    sakugaApi,
    isPhaseAutoEnabled,
    loadPhaseAutoPreference: () => loadPhaseAutoPreference(getWin()),
    savePhaseAutoPreference: (enabled) => savePhaseAutoPreference(enabled, getWin()),
    setPhaseAutoEnabled,
    safeFocus,
    setButtonDisabled,
    resolveToastHost,
    syncToastHost,
    showToast,
    openModalWithReturnFocus,
    restoreModalOpenerFocus,
    closeModalAndRestoreFocus,
    formatDurationMs,
    formatWordCount,
    shortProjectCode,
    normalizeEndpoint,
    formatTimeShort,
    describeScope,
    getSettingsDialogReact,
    renderSettingsDialogView,
    clearSettingsDialogHost,
    setInlineFeedback,
    setFooterStatus,
    lifecycle,
  });
}
