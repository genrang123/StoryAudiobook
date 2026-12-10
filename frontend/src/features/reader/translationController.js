import { createI18nHelpers, subscribeLocaleChanges } from "./i18n.js";
import { createPresentationBridge, resolveDocument, resolveWindow } from "./presentation.js";
import { createSentencePreviewController } from "./sentenceHelpers.js";
import {
  TRANSLATION_PAGE_SIZE,
  buildCompareViewProps,
  buildMessageViewProps,
  buildRefreshSig,
  buildScopeKey,
  createRowLabelsGetter,
  createTranslationStore,
  extractEditionLanguage,
  extractEditionMode,
} from "./translationStore.js";
import { createTranslationMutations } from "./translationMutations.js";

function resolveServiceApiRequest(services = {}) {
  if (typeof services.apiRequest === "function") return services.apiRequest;
  if (services.api && typeof services.api.request === "function") return services.api.request;
  return null;
}

function resolveServiceShowToast(services = {}) {
  if (typeof services.showToast === "function") return services.showToast;
  if (services.toast && typeof services.toast.show === "function") return services.toast.show;
  if (services.feedback && typeof services.feedback.showToast === "function") return services.feedback.showToast;
  return null;
}

export function createTranslationController(services = {}, renderComponentElement = null) {
  const i18n = createI18nHelpers(services);
  const presentation = createPresentationBridge(services);
  const win = resolveWindow(services);
  const doc = resolveDocument(services);
  const store = createTranslationStore();
  const { state } = store;
  const labelCache = createRowLabelsGetter(i18n);

  state.apiRequest = resolveServiceApiRequest(services);
  state.showToast = resolveServiceShowToast(services);

  let disposed = false;
  let componentMountedCount = 0;
  let componentHost = null;
  let mountedPortalHost = null;

  const preview = createSentencePreviewController({
    className: "pt-preview-audio",
    services,
    getAudioParent: () => {
      const host = resolveHost();
      return (host && typeof host.closest === "function" && host.closest("#reader-scroll"))
        || (host && host.parentNode)
        || (typeof document !== "undefined" ? document.body : null);
    },
    onUpdate: () => {
      rerenderCurrentPayload();
    },
    onError: (spanId, message) => {
      state.rowErrors.set(spanId, message);
      rerenderCurrentPayload();
    },
    isStillActive: () => !disposed && state.active,
    t: i18n.t,
  });

  function isOwnedByComponent() {
    return componentMountedCount > 0;
  }

  function resolveHost(explicitHost) {
    if (explicitHost) return explicitHost;
    if (state.host) return state.host;
    if (componentHost) return componentHost;
    const activeDoc = doc || (typeof document !== "undefined" ? document : null);
    if (activeDoc && typeof activeDoc.getElementById === "function") {
      return activeDoc.getElementById("phase-translation-view");
    }
    return null;
  }

  function ensureHostA11y(host) {
    if (!host || typeof host.getAttribute !== "function" || typeof host.setAttribute !== "function") return;
    if (!host.getAttribute("aria-label") && !host.getAttribute("aria-labelledby")) {
      host.setAttribute("aria-label", i18n.t("So sánh bản gốc và bản dịch"));
      if (host.dataset) host.dataset.ptDefaultAriaLabel = "1";
    } else if (host.dataset && host.dataset.ptDefaultAriaLabel === "1") {
      host.setAttribute("aria-label", i18n.t("So sánh bản gốc và bản dịch"));
    }
  }

  function flushStore() {
    presentation.flushSyncSafe(() => {
      store.notify();
    });
  }

  function commitHostRender(host) {
    if (!host && !isOwnedByComponent()) return;
    if (isOwnedByComponent() && (!host || !componentHost || host === componentHost)) {
      flushStore();
      return;
    }
    if (!host) return;
    const hasChildren = Boolean(host.childNodes && host.childNodes.length > 0);
    if (mountedPortalHost === host && hasChildren && presentation.hasPortal(host)) {
      flushStore();
      return;
    }
    if (mountedPortalHost && mountedPortalHost !== host) {
      presentation.clearHost(mountedPortalHost);
    }
    store.bumpSnapshot();
    if (typeof renderComponentElement === "function") {
      presentation.renderHost(host, renderComponentElement(host));
      mountedPortalHost = host;
    }
  }

  function clearDom(host) {
    const target = host || mountedPortalHost;
    if (!isOwnedByComponent() && target) {
      presentation.clearHost(target);
      if (mountedPortalHost === target) mountedPortalHost = null;
    } else if (isOwnedByComponent()) {
      flushStore();
    }
    if (target && typeof target.removeAttribute === "function") {
      target.removeAttribute("aria-busy");
    }
  }

  function abortPending() {
    if (!state.abortController) return;
    try {
      state.abortController.abort();
    } catch (_err) {
      // Ignore abort errors.
    }
    state.abortController = null;
  }

  function clearData() {
    preview.stop();
    state.readerRevision = "";
    state.currentPage = 0;
    state.totalPages = 0;
    state.hasLoaded = false;
    state.loading = false;
    state.noticeKey = "";
    state.messageState = null;
    state.lastPayload = null;
    state.editingSpanId = null;
    state.editingDraft = "";
    state.savingSpanId = null;
    state.rowErrors.clear();
  }

  function scrollTop(host) {
    const scroller = host && typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
    if (scroller && typeof scroller.scrollTop === "number") {
      scroller.scrollTop = 0;
    }
  }

  function renderMessage(host, text, { tone = "", retry = false, key = "" } = {}) {
    if (!host && !isOwnedByComponent()) return;
    state.messageState = {
      key: key || "",
      rawText: key ? "" : String(text ?? ""),
      tone: tone || "",
      retry: Boolean(retry),
    };
    if (host) {
      ensureHostA11y(host);
      if (tone === "loading") {
        host.setAttribute("aria-busy", "true");
      } else if (typeof host.removeAttribute === "function") {
        host.removeAttribute("aria-busy");
      }
    }
    commitHostRender(host);
  }

  function renderPayload(host, data) {
    if (!host && !isOwnedByComponent()) return;
    state.messageState = null;
    state.lastPayload = data;
    if (host) {
      ensureHostA11y(host);
      if (typeof host.removeAttribute === "function") {
        host.removeAttribute("aria-busy");
      }
    }
    commitHostRender(host);
  }

  function rerenderCurrentPayload() {
    const host = resolveHost();
    if ((!host && !isOwnedByComponent()) || !state.active || !state.lastPayload) return;
    const scroller = host && typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
    const prevScrollTop = scroller && typeof scroller.scrollTop === "number" ? scroller.scrollTop : null;
    renderPayload(host, state.lastPayload);
    if (scroller && prevScrollTop !== null) {
      scroller.scrollTop = prevScrollTop;
    }
  }

  function handleRetry() {
    if (state.active && state.projectId && state.chapterId) {
      fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: true });
    }
  }

  function buildRequestUrl(pageIdx, useRevision) {
    const offset = Math.max(0, pageIdx) * TRANSLATION_PAGE_SIZE;
    const params = new URLSearchParams();
    params.set("offset", String(offset));
    params.set("limit", String(TRANSLATION_PAGE_SIZE));
    if (offset > 0 && useRevision && state.readerRevision) {
      params.set("reader_revision", state.readerRevision);
    }
    if (Number.isInteger(state.runNumber) && state.runNumber > 0) {
      params.set("expected_run_number", String(state.runNumber));
    }
    if (Number.isInteger(state.chapterVolumeId) && state.chapterVolumeId > 0) {
      params.set("volume_id", String(state.chapterVolumeId));
    }
    if (state.editionLanguage) {
      params.set("language", state.editionLanguage);
    }
    return `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/translation-compare?${params.toString()}`;
  }

  async function fetchPage(
    pageIdx,
    { useRevision = true, clearBeforeLoad = false, isRetry = false, scrollToTop = false } = {},
  ) {
    const host = resolveHost();
    if ((!host && !isOwnedByComponent()) || !state.active || !state.projectId || !state.chapterId || disposed) {
      return null;
    }
    if (typeof state.apiRequest !== "function") {
      renderMessage(host, "", { key: "Thiếu kết nối API cục bộ. Hãy tải lại trang.", tone: "error" });
      return null;
    }

    abortPending();
    const seq = ++state.requestSeq;
    const targetProjectId = state.projectId;
    const targetChapterId = state.chapterId;
    const targetRunNumber = state.runNumber;
    const targetScopeKey = state.scopeKey;

    state.loading = true;
    if (clearBeforeLoad) {
      renderMessage(host, "", { key: "Đang tải đối chiếu…", tone: "loading" });
    } else if (host && typeof host.setAttribute === "function") {
      host.setAttribute("aria-busy", "true");
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    state.abortController = controller;

    try {
      const url = buildRequestUrl(pageIdx, useRevision);
      const data = await state.apiRequest(url, { signal: controller ? controller.signal : undefined });
      if (disposed || seq !== state.requestSeq || !state.active || state.scopeKey !== targetScopeKey) {
        return null;
      }
      if (!data || data.project_id !== targetProjectId || Number(data.chapter_id) !== Number(targetChapterId)) {
        return null;
      }
      if (
        Number.isInteger(targetRunNumber) &&
        targetRunNumber > 0 &&
        Number(data.active_run_number) !== targetRunNumber
      ) {
        return null;
      }

      const totalCount = Number(data.total_count || 0);
      const totalPages = totalCount > 0 ? Math.max(1, Math.ceil(totalCount / TRANSLATION_PAGE_SIZE)) : 0;
      if (totalPages > 0 && pageIdx >= totalPages && !isRetry) {
        return fetchPage(totalPages - 1, {
          useRevision: false,
          clearBeforeLoad: false,
          isRetry: true,
          scrollToTop,
        });
      }

      if (!isRetry) state.noticeKey = "";
      state.readerRevision = String(data.reader_revision || "");
      state.totalPages = totalPages;
      state.currentPage = totalPages > 0 ? Math.min(pageIdx, totalPages - 1) : 0;
      state.hasLoaded = true;
      state.loading = false;
      state.lastPayload = data;
      renderPayload(host, data);
      if (scrollToTop) scrollTop(host);
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") return null;
      if (disposed || seq !== state.requestSeq || !state.active || state.scopeKey !== targetScopeKey) {
        return null;
      }
      if (err && err.code === "stale_revision" && !isRetry) {
        state.readerRevision = "";
        state.currentPage = 0;
        state.noticeKey = "Nội dung chương vừa cập nhật.";
        return fetchPage(0, {
          useRevision: false,
          clearBeforeLoad: false,
          isRetry: true,
          scrollToTop: true,
        });
      }

      state.loading = false;
      state.lastPayload = null;
      const code = (err && err.code) || "";
      if (code === "stale_run" || code === "stale_scope") {
        renderMessage(host, "", {
          key: "Phiên bản hoặc phạm vi dự án đã thay đổi. Hãy bấm Làm mới để đồng bộ.",
          tone: "error",
          retry: false,
        });
        return null;
      }
      const errMsg = err && err.message ? String(err.message) : "";
      renderMessage(
        host,
        errMsg,
        errMsg
          ? { tone: "error", retry: true }
          : { key: "Không tải được đối chiếu bản dịch.", tone: "error", retry: true },
      );
      return null;
    } finally {
      if (state.abortController === controller) {
        state.abortController = null;
      }
    }
  }

  const mutations = createTranslationMutations({
    state,
    i18n,
    preview,
    isDisposed: () => disposed,
    rerenderCurrentPayload,
    fetchPage,
  });

  function sync(opts = {}) {
    disposed = false;
    ensureGlobalListeners();
    const host = resolveHost(opts.host);
    state.host = host;
    if (typeof opts.apiRequest === "function") {
      state.apiRequest = opts.apiRequest;
    }
    if (typeof opts.showToast === "function") {
      state.showToast = opts.showToast;
    }
    if (typeof opts.onSentenceMutated === "function") {
      state.onSentenceMutated = opts.onSentenceMutated;
    }

    const active = Boolean(opts.active);
    const detail = opts.detail || null;
    const chapter = opts.chapter || null;
    const nextEditionLang = extractEditionLanguage(detail);
    const nextEditionMode = extractEditionMode(detail);
    const nextScopeKey = buildScopeKey(detail, chapter);
    const nextRefreshSig = buildRefreshSig(detail, chapter);
    const scopeChanged = nextScopeKey !== state.scopeKey;

    if (!active) {
      abortPending();
      preview.stop();
      state.requestSeq += 1;
      state.active = false;
      state.loading = false;
      if (scopeChanged) {
        state.scopeKey = nextScopeKey;
        state.refreshSig = nextRefreshSig;
        state.projectId = detail && detail.id ? detail.id : null;
        state.runNumber = detail && Number.isInteger(detail.active_run_number) ? detail.active_run_number : null;
        state.chapterVolumeId = chapter && Number.isInteger(chapter.volume_id) ? chapter.volume_id : null;
        state.chapterId = chapter && chapter.id !== undefined ? chapter.id : null;
        state.editionLanguage = nextEditionLang;
        state.editionMode = nextEditionMode;
        clearData();
        clearDom(host);
      }
      if (host) host.hidden = true;
      return Promise.resolve(null);
    }

    state.active = true;
    state.editionLanguage = nextEditionLang;
    state.editionMode = nextEditionMode;
    if (host) host.hidden = false;

    if (!detail || !detail.id) {
      abortPending();
      state.requestSeq += 1;
      state.scopeKey = "";
      state.refreshSig = "";
      state.projectId = null;
      state.runNumber = null;
      state.chapterVolumeId = null;
      state.chapterId = null;
      clearData();
      renderMessage(host, "", { key: "Chọn hoặc tạo dự án để xem đối chiếu." });
      return Promise.resolve(null);
    }

    if (!chapter || chapter.id === null || chapter.id === undefined) {
      abortPending();
      state.requestSeq += 1;
      state.scopeKey = nextScopeKey;
      state.refreshSig = "";
      state.projectId = detail.id;
      state.runNumber = Number.isInteger(detail.active_run_number) ? detail.active_run_number : null;
      state.chapterVolumeId = null;
      state.chapterId = null;
      clearData();
      renderMessage(host, "", { key: "Chọn một chương để xem đối chiếu." });
      return Promise.resolve(null);
    }

    if (scopeChanged) {
      abortPending();
      state.projectId = detail.id;
      state.runNumber = Number.isInteger(detail.active_run_number) ? detail.active_run_number : null;
      state.chapterVolumeId = Number.isInteger(chapter.volume_id) ? chapter.volume_id : null;
      state.chapterId = chapter.id;
      state.scopeKey = nextScopeKey;
      state.refreshSig = nextRefreshSig;
      clearData();
      return fetchPage(0, { useRevision: false, clearBeforeLoad: true, scrollToTop: true });
    }

    if (nextRefreshSig !== state.refreshSig) {
      state.refreshSig = nextRefreshSig;
      return fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: !state.hasLoaded });
    }

    if (!state.hasLoaded && !state.loading) {
      return fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: true });
    }

    if (host && host.children && host.children.length === 0 && state.lastPayload) {
      renderPayload(host, state.lastPayload);
    }

    return Promise.resolve(state.lastPayload);
  }

  function refreshLocale() {
    if (disposed) return;
    labelCache.clearCache();
    state.localeVersion += 1;
    if (!state.active) return;
    const host = resolveHost();
    if (!host && !isOwnedByComponent()) return;
    const scroller = host && typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
    const prevScrollTop = scroller && typeof scroller.scrollTop === "number" ? scroller.scrollTop : null;
    if (state.lastPayload) {
      renderPayload(host, state.lastPayload);
      if (scroller && prevScrollTop !== null) {
        scroller.scrollTop = prevScrollTop;
      }
      return;
    }
    if (state.messageState) {
      renderMessage(host, state.messageState.rawText, {
        key: state.messageState.key,
        tone: state.messageState.tone,
        retry: state.messageState.retry,
      });
    }
  }

  let unsubLocale = null;
  let pagehideBound = false;

  function onPageHide() {
    preview.stop();
  }

  function ensureGlobalListeners() {
    if (!unsubLocale) {
      unsubLocale = subscribeLocaleChanges(services, refreshLocale);
    }
    if (!pagehideBound && win && typeof win.addEventListener === "function") {
      win.addEventListener("pagehide", onPageHide);
      pagehideBound = true;
    }
  }

  function removeGlobalListeners() {
    if (unsubLocale) {
      unsubLocale();
      unsubLocale = null;
    }
    if (pagehideBound && win && typeof win.removeEventListener === "function") {
      win.removeEventListener("pagehide", onPageHide);
    }
    pagehideBound = false;
  }

  ensureGlobalListeners();

  function registerComponentMount(hostEl) {
    componentMountedCount += 1;
    if (hostEl) componentHost = hostEl;
    disposed = false;
    ensureGlobalListeners();
    return () => {
      componentMountedCount = Math.max(0, componentMountedCount - 1);
      if (componentMountedCount === 0 && componentHost === hostEl) {
        componentHost = null;
      }
    };
  }

  function dispose() {
    disposed = true;
    abortPending();
    preview.dispose();
    removeGlobalListeners();
    state.requestSeq += 1;
    state.active = false;
    clearData();
    clearDom(resolveHost());
    state.host = null;
    componentHost = null;
    mountedPortalHost = null;
    store.clearListeners();
  }

  function getRenderProps() {
    if (state.messageState) {
      return {
        kind: "message",
        messageProps: buildMessageViewProps(state, i18n, handleRetry),
        compareProps: null,
      };
    }
    if (state.lastPayload) {
      return {
        kind: "compare",
        messageProps: null,
        compareProps: buildCompareViewProps(
          state.lastPayload,
          state,
          preview.getState(),
          i18n,
          labelCache.getRowLabels(),
          mutations.compareHandlers,
        ),
      };
    }
    return {
      kind: "empty",
      messageProps: null,
      compareProps: null,
    };
  }

  return {
    store,
    sync,
    refreshLocale,
    stopPreview: () => preview.stop(),
    getState: store.getPublicState,
    dispose,
    registerComponentMount,
    getRenderProps,
  };
}
