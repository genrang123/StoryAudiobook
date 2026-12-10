import { createI18nHelpers, subscribeLocaleChanges } from "./i18n.js";
import { createPresentationBridge, hasSakugaButtonHost, resolveDocument, resolveWindow } from "./presentation.js";
import {
  DEFAULT_CARD_HEIGHT,
  MAX_CACHED_PAGES,
  PAGE_SIZE,
  cachePageLRU,
  cachedContiguousRun,
  isContiguousWindow,
  planWindow,
} from "./windowing.js";
import { createSentencePreviewController, isOriginalModeValue } from "./sentenceHelpers.js";
import {
  buildBlockerProps,
  buildEmptyViewProps,
  buildMountedPagesModels,
  createCardLabelsGetter,
  createReaderStore,
  getDetailEditionLanguage,
  getDetailEditionMode,
} from "./readerStore.js";
import { createReaderMutations } from "./readerMutations.js";
import { createReaderViewport } from "./readerViewport.js";

function resolveDefaultCallbacks(services = {}) {
  const apiRequest = typeof services.apiRequest === "function"
    ? services.apiRequest
    : (services.api && typeof services.api.request === "function" ? services.api.request : null);
  const showToast = typeof services.showToast === "function"
    ? services.showToast
    : (services.toast && typeof services.toast.show === "function"
      ? services.toast.show
      : (services.feedback && typeof services.feedback.showToast === "function"
        ? services.feedback.showToast
        : null));
  return {
    apiRequest,
    onPlaySpan: null,
    onRunContinue: null,
    onRepairSpeakers: null,
    onOpenCreate: null,
    onSentenceMutated: null,
    showToast,
  };
}

export function createReaderController(services = {}, slotRenderers = {}) {
  const i18n = createI18nHelpers(services);
  const presentation = createPresentationBridge(services);
  const win = resolveWindow(services);
  const doc = resolveDocument(services);
  const store = createReaderStore();
  const { state } = store;
  const labelCache = createCardLabelsGetter(i18n);

  let callbacks = resolveDefaultCallbacks(services);
  let disposed = false;
  let componentMountedCount = 0;

  const els = {
    scroll: null,
    blockerBar: null,
    emptyBox: null,
    spacerTop: null,
    cardsHost: null,
    spacerBottom: null,
  };

  const mountedSlotHosts = {
    blocker: null,
    empty: null,
    cards: null,
  };

  function isOwnedByComponent() {
    return componentMountedCount > 0;
  }

  function flushStore() {
    presentation.flushSyncSafe(() => {
      store.notify();
    });
  }

  function ensureSlotMounted(slotKey, host, elementFactory) {
    if (!host) return;
    if (isOwnedByComponent()) {
      flushStore();
      return;
    }
    const prevHost = mountedSlotHosts[slotKey];
    const hasChildren = Boolean(host.childNodes && host.childNodes.length > 0);
    if (prevHost === host && hasChildren && presentation.hasPortal(host)) {
      flushStore();
      return;
    }
    if (prevHost && prevHost !== host) {
      presentation.clearHost(prevHost);
    }
    store.bumpSnapshot();
    if (typeof elementFactory === "function") {
      presentation.renderHost(host, elementFactory());
      mountedSlotHosts[slotKey] = host;
    }
  }

  function clearSlot(slotKey, host) {
    const target = host || mountedSlotHosts[slotKey];
    if (!isOwnedByComponent() && target) {
      presentation.clearHost(target);
    }
    mountedSlotHosts[slotKey] = null;
  }

  function abortPending() {
    if (state.abortController) {
      try {
        state.abortController.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      state.abortController = null;
    }
    state.inFlightPages.clear();
    state.reloadingRevision = false;
  }

  function cancelScheduledFrames() {
    if (typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
      if (state.scrollRafId !== null) {
        window.cancelAnimationFrame(state.scrollRafId);
        state.scrollRafId = null;
      }
      if (state.resizeRafId !== null) {
        window.cancelAnimationFrame(state.resizeRafId);
        state.resizeRafId = null;
      }
    }
    state.scrollScheduled = false;
    state.resizeScheduled = false;
  }

  function clearCardsDom() {
    state.spacerTopPx = 0;
    state.spacerBottomPx = 0;
    if (isOwnedByComponent()) {
      flushStore();
    } else {
      clearSlot("cards", els.cardsHost);
    }
    if (els.spacerTop) els.spacerTop.style.height = "0px";
    if (els.spacerBottom) els.spacerBottom.style.height = "0px";
  }

  function renderBlockerBar(chapter) {
    if (!els.blockerBar && !isOwnedByComponent()) return;
    const blocker = chapter && chapter.blocker;
    if (!blocker || blocker.code !== "dialogue_narrator_speaker") {
      clearSlot("blocker", els.blockerBar);
      if (els.blockerBar) els.blockerBar.hidden = true;
      if (isOwnedByComponent()) flushStore();
      return;
    }
    ensureSlotMounted("blocker", els.blockerBar, slotRenderers.renderBlockerSlot);
    if (els.blockerBar) els.blockerBar.hidden = false;
  }

  function renderCurrentEmptyView() {
    if (!state.emptyView) return;
    if (!els.emptyBox && !isOwnedByComponent()) return;
    ensureSlotMounted("empty", els.emptyBox, slotRenderers.renderEmptySlot);
    if (els.emptyBox) els.emptyBox.hidden = false;
  }

  function hideEmptyBox() {
    state.emptyView = null;
    clearSlot("empty", els.emptyBox);
    if (els.emptyBox) els.emptyBox.hidden = true;
    if (isOwnedByComponent()) flushStore();
  }

  async function fetchPage(pageIdx, { seq, signal, pinnedPages = [] }) {
    if (pageIdx < 0 || (state.totalPages > 0 && pageIdx >= state.totalPages)) return null;
    if (state.pages.has(pageIdx)) return cachePageLRU(state.pages, pageIdx, undefined, state.mountedPages, pinnedPages);
    if (state.inFlightPages.has(pageIdx)) return state.inFlightPages.get(pageIdx);
    if (!callbacks.apiRequest || !state.projectId || !state.chapterId) return null;

    const promise = (async () => {
      try {
        const offset = pageIdx * PAGE_SIZE;
        const revQuery = offset > 0 && state.readerRevision
          ? `&reader_revision=${encodeURIComponent(state.readerRevision)}`
          : "";
        const langQuery = state.editionLanguage
          ? `&language=${encodeURIComponent(state.editionLanguage)}`
          : "";
        const url = `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/reader?offset=${offset}&limit=${PAGE_SIZE}${revQuery}${langQuery}`;
        const data = await callbacks.apiRequest(url, { signal });
        if (disposed || seq !== state.loadSeq) return null;
        return cachePageLRU(state.pages, pageIdx, Array.isArray(data.cards) ? data.cards : [], state.mountedPages, pinnedPages);
      } catch (err) {
        if (err && err.name === "AbortError") return null;
        if (!disposed && err && err.code === "stale_revision" && seq === state.loadSeq && state.chapter && !state.reloadingRevision) {
          state.reloadingRevision = true;
          await loadChapter({
            projectId: state.projectId,
            chapter: state.chapter,
            detail: state.detail,
            audioAvailable: state.audioAvailable,
            timingAvailable: state.timingAvailable,
            cues: Array.from(state.cuesBySpanId.values()),
            preserveScroll: true,
          });
        }
        return null;
      } finally {
        if (state.inFlightPages.get(pageIdx) === promise) state.inFlightPages.delete(pageIdx);
      }
    })();

    state.inFlightPages.set(pageIdx, promise);
    return promise;
  }

  const viewport = createReaderViewport({
    state,
    els,
    isDisposed: () => disposed,
    ensureCardsMounted: () => ensureSlotMounted("cards", els.cardsHost, slotRenderers.renderCardsSlot),
    clearCardsDom,
    fetchPage,
  });

  const preview = createSentencePreviewController({
    className: "reader-preview-audio",
    services,
    getAudioParent: () => els.scroll,
    onUpdate: () => {
      viewport.renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    },
    onError: (spanId, message) => {
      state.cardErrors.set(spanId, message);
      viewport.renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    },
    isStillActive: () => !disposed,
    t: i18n.t,
  });

  const mutations = createReaderMutations({
    state,
    services,
    i18n,
    preview,
    getCallbacks: () => callbacks,
    isDisposed: () => disposed,
    renderMountedWindow: viewport.renderMountedWindow,
    reloadChapter: (opts) => loadChapter(opts),
  });

  function renderEmptyLibrary(maxUploadMb = 100) {
    abortPending();
    preview.stop();
    state.loadSeq += 1;
    state.windowSeq += 1;
    state.cueSeq += 1;
    state.projectId = null;
    state.chapterId = null;
    state.chapter = null;
    state.activeSpanId = null;
    state.translationState = "none";
    state.totalPages = 0;
    state.totalCount = 0;
    state.readerRevision = "";
    state.pages.clear();
    state.pageHeights.clear();
    state.avgCardHeight = DEFAULT_CARD_HEIGHT;
    state.mountedPages = [];
    clearCardsDom();
    if (els.blockerBar || isOwnedByComponent()) {
      clearSlot("blocker", els.blockerBar);
      if (els.blockerBar) els.blockerBar.hidden = true;
    }
    state.emptyView = { kind: "library", maxUploadMb };
    renderCurrentEmptyView();
  }

  function refreshLocale() {
    if (disposed) return;
    labelCache.clearCache();
    state.localeVersion += 1;
    const prevScrollTop = els.scroll && typeof els.scroll.scrollTop === "number" ? els.scroll.scrollTop : null;
    if (state.chapter) {
      renderBlockerBar(state.chapter);
    }
    if (state.emptyView && (isOwnedByComponent() || (els.emptyBox && !els.emptyBox.hidden))) {
      renderCurrentEmptyView();
    }
    if (state.translationState === "complete" && state.mountedPages.length > 0) {
      viewport.renderMountedWindow({ preserveScroll: false, updateSpacers: false });
    }
    if (els.scroll && prevScrollTop !== null) {
      els.scroll.scrollTop = prevScrollTop;
    }
  }

  async function loadChapter({
    projectId,
    chapter,
    detail,
    audioAvailable = false,
    timingAvailable = false,
    cues = [],
    preserveScroll = false,
  } = {}) {
    if (disposed) return null;
    const prevProjectId = state.projectId;
    const prevChapterId = state.chapterId;
    const prevEditionLang = state.editionLanguage;
    const nextEditionLang = getDetailEditionLanguage(detail);
    const nextEditionMode = getDetailEditionMode(detail);
    const prevRevision = state.readerRevision;
    const prevTranslationState = state.translationState;
    const prevTotalCount = state.totalCount;
    const prevPages = state.pages;
    const prevMountedPages = state.mountedPages.slice();
    const prevScrollTop = els.scroll ? els.scroll.scrollTop : 0;
    const prevAudioAvailable = state.audioAvailable;
    const prevTimingAvailable = state.timingAvailable;
    const prevCuesBySpanId = state.cuesBySpanId;
    const isSameChapterReload = Boolean(
      preserveScroll &&
      projectId &&
      chapter &&
      prevProjectId === projectId &&
      prevChapterId === chapter.id &&
      prevEditionLang === nextEditionLang,
    );

    abortPending();
    if (!isSameChapterReload) {
      preview.stop();
      state.editingSpanId = null;
      state.editingDraft = "";
      state.savingSpanId = null;
      state.cardErrors.clear();
    }
    const seq = ++state.loadSeq;
    state.windowSeq += 1;
    state.cueSeq += 1;
    state.projectId = projectId;
    state.chapterId = chapter ? chapter.id : null;
    state.chapter = chapter || null;
    state.detail = detail || null;
    state.editionLanguage = nextEditionLang;
    state.editionMode = nextEditionMode;
    state.audioAvailable = Boolean(audioAvailable);
    if (isSameChapterReload && state.audioAvailable && prevAudioAvailable && !timingAvailable && (!cues || cues.length === 0)) {
      state.timingAvailable = prevTimingAvailable;
      state.cuesBySpanId = prevCuesBySpanId;
    } else {
      state.timingAvailable = Boolean(timingAvailable);
      state.cuesBySpanId = new Map();
      for (const cue of cues || []) {
        state.cuesBySpanId.set(cue.span_id, cue);
      }
    }

    if (!isSameChapterReload) {
      state.pages.clear();
      state.pageHeights.clear();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
      state.activeSpanId = null;
    }

    renderBlockerBar(chapter);

    if (!projectId || !chapter) {
      state.pages.clear();
      state.pageHeights.clear();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
      state.activeSpanId = null;
      clearCardsDom();
      state.emptyView = { kind: "no_chapter" };
      renderCurrentEmptyView();
      return null;
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    state.abortController = controller;
    if (!isSameChapterReload) {
      state.emptyView = null;
      if (els.emptyBox) els.emptyBox.hidden = true;
    }

    try {
      const langQuery = state.editionLanguage
        ? `&language=${encodeURIComponent(state.editionLanguage)}`
        : "";
      const url = `/api/projects/${encodeURIComponent(projectId)}/chapters/${chapter.id}/reader?offset=0&limit=${PAGE_SIZE}${langQuery}`;
      const data = await callbacks.apiRequest(url, { signal: controller ? controller.signal : undefined });
      if (disposed || seq !== state.loadSeq) return null;

      if (typeof data.mode === "string" && data.mode.trim()) {
        state.editionMode = data.mode.trim().toLowerCase();
      }
      if (typeof data.language === "string" && data.language.trim() && !state.editionLanguage) {
        state.editionLanguage = data.language.trim().toLowerCase();
      }
      const nextRevision = data.reader_revision || "";
      const nextTranslationState = data.translation_state
        || (isOriginalModeValue(state.editionMode) && Array.isArray(data.cards) && data.cards.length > 0 ? "complete" : "none");
      const nextTranslatedCount = Number(data.translated_count || 0);
      const nextTotalCount = Number(data.total_count || 0);
      state.readerRevision = nextRevision;
      state.translationState = nextTranslationState;
      state.translatedCount = nextTranslatedCount;
      state.totalCount = nextTotalCount;

      const cards = Array.isArray(data.cards) ? data.cards : [];
      const canDisplayCards = Boolean(
        cards.length > 0 && (
          state.translationState === "complete" ||
          data.ready === true ||
          isOriginalModeValue(state.editionMode)
        ),
      );
      if (!canDisplayCards) {
        state.pages.clear();
        state.pageHeights.clear();
        state.avgCardHeight = DEFAULT_CARD_HEIGHT;
        state.mountedPages = [];
        state.totalPages = 0;
        clearCardsDom();
        state.emptyView = { kind: "untranslated" };
        renderCurrentEmptyView();
        return data;
      }

      if (state.translationState !== "complete") {
        state.translationState = "complete";
      }

      hideEmptyBox();
      const nextTotalPages = Math.max(1, Math.ceil(state.totalCount / PAGE_SIZE));
      if (
        isSameChapterReload &&
        prevTranslationState === "complete" &&
        prevRevision &&
        nextRevision === prevRevision &&
        nextTotalCount === prevTotalCount &&
        prevMountedPages.length > 0 &&
        prevPages.size > 0
      ) {
        state.totalPages = nextTotalPages;
        if (state.pages.has(0) || state.mountedPages.includes(0) || state.pages.size < MAX_CACHED_PAGES) {
          cachePageLRU(state.pages, 0, cards, state.mountedPages, state.mountedPages);
        }
        viewport.renderMountedWindow({ preserveScroll: false });
        return data;
      }

      state.totalPages = nextTotalPages;
      state.pages = new Map();
      state.pageHeights = new Map();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      cachePageLRU(state.pages, 0, cards, state.mountedPages, [0]);
      if (isSameChapterReload && prevTranslationState === "complete" && prevMountedPages.length > 0) {
        const filtered = prevMountedPages.filter((p) => p >= 0 && p < state.totalPages);
        const anchorPage = filtered.length > 0
          ? filtered[Math.floor(filtered.length / 2)]
          : Math.max(0, state.totalPages - 1);
        const targetPages = isContiguousWindow(filtered)
          ? filtered
          : planWindow(state.totalPages, state.mountedPages, anchorPage, anchorPage, anchorPage);
        const signal = controller ? controller.signal : undefined;
        await Promise.all(
          targetPages
            .filter((p) => p !== 0)
            .map((p) => fetchPage(p, { seq, signal, pinnedPages: targetPages })),
        );
        if (disposed || seq !== state.loadSeq) return null;
        const readyPages = cachedContiguousRun(state.pages, targetPages, anchorPage);
        state.mountedPages = readyPages.length > 0 ? readyPages : [0];
        viewport.renderMountedWindow({ preserveScroll: false, forceRebuild: true });
        if (els.scroll) {
          const maxScroll = Math.max(0, (els.scroll.scrollHeight || 0) - (els.scroll.clientHeight || 0));
          els.scroll.scrollTop = Math.max(0, Math.min(maxScroll, prevScrollTop));
          if (state.totalPages > 1) {
            viewport.handleScroll(false);
          }
        }
      } else {
        state.mountedPages = [0];
        viewport.renderMountedWindow({ preserveScroll: false, forceRebuild: true });
        if (els.scroll) {
          els.scroll.scrollTop = 0;
        }
      }
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") return null;
      if (disposed || seq !== state.loadSeq) return null;
      clearCardsDom();
      state.emptyView = { kind: "error", message: (err && err.message) || "" };
      renderCurrentEmptyView();
      return null;
    }
  }

  function onScrollEvent() {
    viewport.handleScroll(false);
  }

  function detachDomListeners() {
    if (els.scroll && typeof els.scroll.removeEventListener === "function") {
      els.scroll.removeEventListener("scroll", onScrollEvent);
    }
    if (state.resizeObserver && typeof state.resizeObserver.disconnect === "function") {
      state.resizeObserver.disconnect();
      state.resizeObserver = null;
    }
  }

  function attachDomElements(nextEls) {
    detachDomListeners();
    els.scroll = nextEls.scroll || null;
    els.blockerBar = nextEls.blockerBar || null;
    els.emptyBox = nextEls.emptyBox || null;
    els.spacerTop = nextEls.spacerTop || null;
    els.cardsHost = nextEls.cardsHost || null;
    els.spacerBottom = nextEls.spacerBottom || null;

    if (els.scroll && typeof els.scroll.addEventListener === "function") {
      els.scroll.addEventListener("scroll", onScrollEvent, { passive: true });
    }
    if (els.cardsHost && typeof ResizeObserver === "function") {
      state.resizeObserver = new ResizeObserver(() => viewport.handleContainerResize());
      state.resizeObserver.observe(els.cardsHost);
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

  function init(opts = {}) {
    disposed = false;
    ensureGlobalListeners();
    callbacks = Object.assign({}, callbacks, opts);
    if (!isOwnedByComponent()) {
      const activeDoc = doc || (typeof document !== "undefined" ? document : null);
      attachDomElements({
        scroll: opts.scroll || (activeDoc && activeDoc.getElementById("reader-scroll")),
        blockerBar: opts.blockerBar || (activeDoc && activeDoc.getElementById("reader-blocker-bar")),
        emptyBox: opts.emptyBox || (activeDoc && activeDoc.getElementById("reader-empty")),
        spacerTop: opts.spacerTop || (activeDoc && activeDoc.getElementById("reader-spacer-top")),
        cardsHost: opts.cardsHost || (activeDoc && activeDoc.getElementById("reader-cards")),
        spacerBottom: opts.spacerBottom || (activeDoc && activeDoc.getElementById("reader-spacer-bottom")),
      });
    }
  }

  function registerComponentMount(domRefs) {
    componentMountedCount += 1;
    disposed = false;
    ensureGlobalListeners();
    attachDomElements(domRefs);
    return () => {
      componentMountedCount = Math.max(0, componentMountedCount - 1);
      if (componentMountedCount === 0) {
        detachDomListeners();
        cancelScheduledFrames();
      }
    };
  }

  function dispose() {
    disposed = true;
    abortPending();
    cancelScheduledFrames();
    preview.dispose();
    removeGlobalListeners();
    detachDomListeners();
    state.loadSeq += 1;
    state.windowSeq += 1;
    state.cueSeq += 1;
    clearSlot("cards", els.cardsHost);
    clearSlot("blocker", els.blockerBar);
    clearSlot("empty", els.emptyBox);
    if (els.spacerTop) els.spacerTop.style.height = "0px";
    if (els.spacerBottom) els.spacerBottom.style.height = "0px";
    els.scroll = null;
    els.blockerBar = null;
    els.emptyBox = null;
    els.spacerTop = null;
    els.cardsHost = null;
    els.spacerBottom = null;
    state.pages.clear();
    state.pageHeights.clear();
    state.mountedPages = [];
    state.cardErrors.clear();
    state.emptyView = null;
    store.clearListeners();
  }

  function getRenderProps() {
    const useSakugaHost = hasSakugaButtonHost(win);
    const previewState = preview.getState();
    return {
      blockerProps: buildBlockerProps(state, i18n, callbacks, useSakugaHost),
      emptyProps: buildEmptyViewProps(state, i18n, callbacks, useSakugaHost),
      pages: buildMountedPagesModels(state, previewState, i18n),
      labels: labelCache.getCardLabels(),
      handlers: mutations.cardHandlers,
      spacerTopPx: state.spacerTopPx,
      spacerBottomPx: state.spacerBottomPx,
    };
  }

  return {
    store,
    init,
    loadChapter,
    renderEmptyLibrary,
    setTimelineMeta: viewport.setTimelineMeta,
    setActiveCue: viewport.setActiveCue,
    jumpToOrdinal: viewport.jumpToOrdinal,
    refreshLocale,
    stopPreview: () => preview.stop(),
    getState: store.getPublicState,
    dispose,
    registerComponentMount,
    getRenderProps,
    updateSpacersAndMetrics: viewport.updateSpacersAndMetrics,
  };
}
