import {
  DEFAULT_CARD_HEIGHT,
  PAGE_SIZE,
  PRELOAD_MARGIN_MIN,
  cachePageLRU,
  cachedContiguousRun,
  captureFocusedSpanId,
  captureScrollAnchor,
  estimatePageHeight,
  isContiguousWindow,
  isReducedMotion,
  locatePageAtY,
  planWindow,
  restoreCardFocus,
  restoreScrollPosition,
  samePages,
  scrollCardIntoCenter,
} from "./windowing.js";

export function createReaderViewport({
  state,
  els,
  isDisposed,
  ensureCardsMounted,
  clearCardsDom,
  fetchPage,
}) {
  function getMetrics() {
    return {
      pageHeights: state.pageHeights,
      pages: state.pages,
      totalCount: state.totalCount,
      totalPages: state.totalPages,
      avgCardHeight: state.avgCardHeight,
    };
  }

  function updateSpacersAndMetrics() {
    if (!els.cardsHost || !els.spacerTop || !els.spacerBottom) return;
    let totalH = 0;
    let totalCards = 0;
    for (const grp of Array.from(els.cardsHost.children || [])) {
      const pIdx = grp && grp.dataset ? Number(grp.dataset.page) : NaN;
      if (!Number.isInteger(pIdx) || pIdx < 0 || typeof grp.getBoundingClientRect !== "function") continue;
      const rect = grp.getBoundingClientRect();
      if (rect && rect.height > 0) state.pageHeights.set(pIdx, rect.height);
      if (rect && rect.width > 0) state.lastMeasureWidth = rect.width;
    }
    for (const [pIdx, h] of state.pageHeights.entries()) {
      if (!(h > 0)) continue;
      const cnt = Math.min(PAGE_SIZE, Math.max(1, state.totalCount - pIdx * PAGE_SIZE));
      totalH += h;
      totalCards += cnt;
    }
    state.avgCardHeight = (totalCards > 0 && totalH > 0) ? (totalH / totalCards) : DEFAULT_CARD_HEIGHT;

    if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
      state.spacerTopPx = 0;
      state.spacerBottomPx = 0;
      els.spacerTop.style.height = "0px";
      els.spacerBottom.style.height = "0px";
      return;
    }
    const metrics = getMetrics();
    let topH = 0;
    for (let p = 0; p < state.mountedPages[0]; p += 1) topH += estimatePageHeight(p, metrics);
    let bottomH = 0;
    for (let p = state.mountedPages[state.mountedPages.length - 1] + 1; p < state.totalPages; p += 1) {
      bottomH += estimatePageHeight(p, metrics);
    }
    state.spacerTopPx = Math.round(topH);
    state.spacerBottomPx = Math.round(bottomH);
    els.spacerTop.style.height = `${state.spacerTopPx}px`;
    els.spacerBottom.style.height = `${state.spacerBottomPx}px`;
  }

  function renderMountedWindow({
    preserveScroll = false,
    targetPage = null,
    targetFrac = null,
    forceRebuild = false,
    updateSpacers = true,
  } = {}) {
    if (!els.cardsHost || !els.spacerTop || !els.spacerBottom) return;
    if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
      clearCardsDom();
      return;
    }

    state.mountedPages.sort((a, b) => a - b);
    if (!isContiguousWindow(state.mountedPages)) {
      state.mountedPages = cachedContiguousRun(state.pages, state.mountedPages, targetPage ?? state.mountedPages[0]);
      if (state.mountedPages.length === 0) {
        clearCardsDom();
        return;
      }
    }

    const keepSet = new Set(state.mountedPages);
    const anchor = preserveScroll ? captureScrollAnchor(els.scroll, els.cardsHost, keepSet) : null;
    const focusedSpanId = captureFocusedSpanId(els.cardsHost);

    for (const pageIdx of state.mountedPages) {
      cachePageLRU(state.pages, pageIdx, undefined, state.mountedPages, state.mountedPages);
    }

    ensureCardsMounted();

    if (updateSpacers) {
      updateSpacersAndMetrics();
    }

    if (preserveScroll && els.scroll) {
      restoreScrollPosition(els.scroll, els.cardsHost, anchor, targetPage, targetFrac);
    }

    restoreCardFocus(els.cardsHost, focusedSpanId, state.editingSpanId, forceRebuild);
  }

  function computeScrollPlan() {
    if (!els.scroll || els.scroll.hidden || (els.scroll.classList && els.scroll.classList.contains("is-specialty-phase"))) {
      return null;
    }
    const clientH = els.scroll.clientHeight || 0;
    if (clientH <= 0) return null;
    let listOriginY = typeof els.spacerTop?.offsetTop === "number" ? els.spacerTop.offsetTop : 0;
    if (
      els.spacerTop &&
      typeof els.spacerTop.getBoundingClientRect === "function" &&
      typeof els.scroll.getBoundingClientRect === "function"
    ) {
      const sRect = els.scroll.getBoundingClientRect();
      if (sRect.height <= 0 || sRect.width <= 0) return null;
      listOriginY = (els.spacerTop.getBoundingClientRect().top - sRect.top) + els.scroll.scrollTop;
    }
    const metrics = getMetrics();
    const viewTop = Math.max(0, els.scroll.scrollTop - listOriginY);
    const viewBottom = viewTop + clientH;
    const preload = Math.max(PRELOAD_MARGIN_MIN, Math.round(clientH * 0.75));
    const visFirst = locatePageAtY(viewTop, metrics).page;
    const visLast = locatePageAtY(Math.max(viewTop, viewBottom - 1), metrics).page;
    const center = locatePageAtY(viewTop + clientH * 0.5, metrics);
    const nearFirst = locatePageAtY(Math.max(0, viewTop - preload), metrics).page;
    const nearLast = locatePageAtY(viewBottom + preload, metrics).page;
    const pages = planWindow(state.totalPages, state.mountedPages, nearFirst, nearLast, center.page, visFirst, visLast);
    const targetFrac = center.height > 0 ? Math.max(0, Math.min(0.95, (viewTop - center.top) / center.height)) : 0;
    return { pages, centerPage: center.page, changed: !samePages(pages, state.mountedPages), targetFrac };
  }

  async function mountWindow(targetPages, { centerPage, preserveScroll = true, targetFrac = null, forceRebuild = false } = {}) {
    if (!Array.isArray(targetPages) || targetPages.length === 0) return false;
    const seq = state.loadSeq;
    const wSeq = ++state.windowSeq;
    const signal = state.abortController ? state.abortController.signal : undefined;
    const missing = targetPages.filter((p) => !state.pages.has(p));
    if (missing.length > 0) {
      await Promise.all(missing.map((p) => fetchPage(p, { seq, signal, pinnedPages: targetPages })));
      if (isDisposed() || seq !== state.loadSeq || wSeq !== state.windowSeq) return false;
    }
    const ready = cachedContiguousRun(state.pages, targetPages, centerPage);
    if (ready.length === 0) return false;
    const changed = forceRebuild || !samePages(ready, state.mountedPages);
    state.mountedPages = ready;
    if (changed) {
      renderMountedWindow({ preserveScroll, targetPage: centerPage, targetFrac, forceRebuild });
    }
    return true;
  }

  function handleScroll(isFollowup = false) {
    if (isDisposed() || state.scrollScheduled || !els.scroll || state.translationState !== "complete" || state.totalPages <= 1) {
      return;
    }
    if (!isFollowup) state.scrollFollowupCount = 0;
    state.scrollScheduled = true;
    const run = async () => {
      state.scrollScheduled = false;
      state.scrollRafId = null;
      if (isDisposed() || state.translationState !== "complete" || state.totalPages <= 1) return;
      const plan = computeScrollPlan();
      if (!plan || !plan.changed) {
        state.scrollFollowupCount = 0;
        return;
      }
      const seq = state.loadSeq;
      const applied = await mountWindow(plan.pages, {
        centerPage: plan.centerPage,
        preserveScroll: true,
        targetFrac: plan.targetFrac,
      });
      if (isDisposed() || !applied || seq !== state.loadSeq) return;
      if (state.scrollFollowupCount < 2 && computeScrollPlan()?.changed) {
        state.scrollFollowupCount += 1;
        handleScroll(true);
      } else {
        state.scrollFollowupCount = 0;
      }
    };
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      state.scrollRafId = window.requestAnimationFrame(run);
    } else {
      run();
    }
  }

  function handleContainerResize() {
    if (isDisposed() || state.resizeScheduled || !els.cardsHost || state.translationState !== "complete" || state.mountedPages.length === 0) {
      return;
    }
    if (typeof els.cardsHost.getBoundingClientRect !== "function") return;
    const width = els.cardsHost.getBoundingClientRect().width;
    if (!(width > 0) || Math.abs(width - state.lastMeasureWidth) < 4) return;
    state.resizeScheduled = true;
    const run = () => {
      state.resizeScheduled = false;
      state.resizeRafId = null;
      if (isDisposed() || !els.cardsHost || state.translationState !== "complete" || state.mountedPages.length === 0) return;
      const curWidth = els.cardsHost.getBoundingClientRect().width;
      if (!(curWidth > 0) || Math.abs(curWidth - state.lastMeasureWidth) < 4) return;
      const mountedSet = new Set(state.mountedPages);
      for (const pIdx of Array.from(state.pageHeights.keys())) {
        if (!mountedSet.has(pIdx)) state.pageHeights.delete(pIdx);
      }
      updateSpacersAndMetrics();
      handleScroll(false);
    };
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      state.resizeRafId = window.requestAnimationFrame(run);
    } else {
      run();
    }
  }

  function setTimelineMeta({ chapterId, audioAvailable, timingAvailable, cues } = {}) {
    if (isDisposed() || chapterId !== state.chapterId) return;
    state.audioAvailable = Boolean(audioAvailable);
    state.timingAvailable = Boolean(timingAvailable);
    state.cuesBySpanId = new Map();
    for (const cue of cues || []) {
      state.cuesBySpanId.set(cue.span_id, cue);
    }
    if (state.translationState === "complete" && state.mountedPages.length > 0) {
      renderMountedWindow({ preserveScroll: false, updateSpacers: false });
    }
  }

  async function jumpToOrdinal(ordinal, { smooth = false, focus = false } = {}) {
    if (isDisposed() || !els.cardsHost || state.translationState !== "complete" || state.totalCount <= 0) {
      return null;
    }
    const clampedOrd = Math.max(0, Math.min(state.totalCount - 1, Math.floor(Number(ordinal) || 0)));
    const targetPage = Math.floor(clampedOrd / PAGE_SIZE);
    const seq = state.loadSeq;
    const wasMounted = state.mountedPages.includes(targetPage) && isContiguousWindow(state.mountedPages);

    if (!wasMounted) {
      const ok = await mountWindow(
        planWindow(state.totalPages, state.mountedPages, targetPage, targetPage, targetPage),
        { centerPage: targetPage, preserveScroll: false },
      );
      if (isDisposed() || !ok || seq !== state.loadSeq) return null;
    } else {
      state.windowSeq += 1;
    }

    const cardEl = typeof els.cardsHost.querySelector === "function"
      ? els.cardsHost.querySelector(`.reader-card[data-ordinal="${clampedOrd}"]`)
      : null;
    if (!cardEl) return null;

    scrollCardIntoCenter(els.scroll, cardEl, { smooth: Boolean(smooth && wasMounted) });
    if (focus) {
      const playBtn = typeof cardEl.querySelector === "function" ? cardEl.querySelector(".card-play-btn") : null;
      const focusTarget = (playBtn && !playBtn.disabled) ? playBtn : cardEl;
      if (focusTarget && typeof focusTarget.focus === "function") {
        try {
          focusTarget.focus({ preventScroll: true });
        } catch (_err) {
          focusTarget.focus();
        }
      }
    }
    return cardEl;
  }

  async function setActiveCue(cue, { autoScroll = true } = {}) {
    if (isDisposed()) return;
    const nextSpanId = cue ? cue.span_id : null;
    if (nextSpanId === state.activeSpanId && !autoScroll) return;
    state.activeSpanId = nextSpanId;
    const cueSeq = ++state.cueSeq;
    const seq = state.loadSeq;

    if (!els.cardsHost || state.translationState !== "complete") return;

    if (!cue) {
      renderMountedWindow({ preserveScroll: false, updateSpacers: false });
      return;
    }

    const targetPage = Math.floor(Number(cue.ordinal || 0) / PAGE_SIZE);
    const wasMounted = state.mountedPages.includes(targetPage) && isContiguousWindow(state.mountedPages);
    if (!wasMounted && targetPage >= 0 && targetPage < state.totalPages) {
      if (!autoScroll) {
        renderMountedWindow({ preserveScroll: false, updateSpacers: false });
        return;
      }
      const ok = await mountWindow(
        planWindow(state.totalPages, state.mountedPages, targetPage, targetPage, targetPage),
        { centerPage: targetPage, preserveScroll: false, forceRebuild: true },
      );
      if (isDisposed() || !ok || seq !== state.loadSeq || cueSeq !== state.cueSeq) return;
    } else {
      if (autoScroll) {
        state.windowSeq += 1;
      }
      renderMountedWindow({ preserveScroll: false, updateSpacers: false });
    }

    const activeCard = els.cardsHost.querySelector(`.reader-card[data-span-id="${cue.span_id}"]`);
    if (activeCard && autoScroll) {
      scrollCardIntoCenter(els.scroll, activeCard, { smooth: wasMounted && !isReducedMotion() });
    }
  }

  return {
    updateSpacersAndMetrics,
    renderMountedWindow,
    handleScroll,
    handleContainerResize,
    setTimelineMeta,
    jumpToOrdinal,
    setActiveCue,
  };
}
