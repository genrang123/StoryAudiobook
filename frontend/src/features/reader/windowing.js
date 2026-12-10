export const PAGE_SIZE = 50;
export const MAX_MOUNTED_PAGES = 3;
export const MAX_CACHED_PAGES = 6;
export const DEFAULT_CARD_HEIGHT = 112;
export const PRELOAD_MARGIN_MIN = 320;

export function isReducedMotion() {
  return Boolean(
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
}

export function pageRange(start, end) {
  return Array.from({ length: Math.max(0, end - start + 1) }, (_, i) => start + i);
}

export function isContiguousWindow(pages) {
  return (
    Array.isArray(pages) &&
    pages.length > 0 &&
    pages.length <= MAX_MOUNTED_PAGES &&
    pages.every((p, i) => i === 0 || p === pages[i - 1] + 1)
  );
}

export function samePages(a, b) {
  return a.length === b.length && a.every((p, i) => p === b[i]);
}

export function cachePageLRU(pagesMap, pageIdx, cards, mountedPages = [], pinnedPages = []) {
  const entry = cards !== undefined ? { cards, count: cards.length } : (pagesMap.get(pageIdx) || null);
  if (!entry) return null;
  pagesMap.delete(pageIdx);
  pagesMap.set(pageIdx, entry);
  if (pagesMap.size > MAX_CACHED_PAGES) {
    const pinned = new Set([...mountedPages, ...pinnedPages]);
    for (const key of Array.from(pagesMap.keys())) {
      if (pagesMap.size <= MAX_CACHED_PAGES) break;
      if (!pinned.has(key)) pagesMap.delete(key);
    }
  }
  return entry;
}

export function planWindow(totalPages, mountedPages, reqFirst, reqLast, centerPage, visFirst = reqFirst, visLast = reqLast) {
  if (totalPages <= 0) return [];
  const centered = (target) => {
    const c = Math.max(0, Math.min(totalPages - 1, target));
    const size = Math.min(MAX_MOUNTED_PAGES, totalPages);
    const end = Math.min(totalPages - 1, Math.max(0, c - Math.floor(size / 2)) + size - 1);
    return pageRange(Math.max(0, end - size + 1), end);
  };
  let first = Math.max(0, Math.min(totalPages - 1, reqFirst));
  let last = Math.max(first, Math.min(totalPages - 1, reqLast));
  if (last - first + 1 > MAX_MOUNTED_PAGES) {
    const cWin = centered(centerPage);
    first = cWin[0];
    last = cWin[cWin.length - 1];
  }
  if (!isContiguousWindow(mountedPages)) return centered(centerPage);
  const curFirst = mountedPages[0];
  const curLast = mountedPages[mountedPages.length - 1];
  if (curFirst <= first && curLast >= last) return mountedPages.slice();
  if (curFirst <= last + 1 && first <= curLast + 1) {
    const uStart = Math.min(curFirst, first);
    const uEnd = Math.max(curLast, last);
    const next = (uEnd - uStart + 1 <= MAX_MOUNTED_PAGES)
      ? pageRange(uStart, uEnd)
      : (last > curLast
        ? pageRange(Math.max(0, last - MAX_MOUNTED_PAGES + 1), last)
        : pageRange(first, Math.min(totalPages - 1, first + MAX_MOUNTED_PAGES - 1)));
    if (visFirst >= next[0] && visLast <= next[next.length - 1]) return next;
  }
  return centered(centerPage);
}

export function cachedContiguousRun(pagesMap, pages, anchorPage) {
  const sorted = Array.from(new Set(pages || [])).sort((a, b) => a - b);
  if (sorted.length === 0) return [];
  const seed = pagesMap.has(anchorPage) ? anchorPage : sorted.find((p) => pagesMap.has(p));
  if (seed === undefined) return [];
  let start = seed;
  let end = seed;
  while (start - 1 >= sorted[0] && pagesMap.has(start - 1) && (end - start + 2) <= MAX_MOUNTED_PAGES) start -= 1;
  while (end + 1 <= sorted[sorted.length - 1] && pagesMap.has(end + 1) && (end - start + 2) <= MAX_MOUNTED_PAGES) end += 1;
  return pageRange(start, end);
}

export function estimatePageHeight(pageIdx, { pageHeights, pages, totalCount, avgCardHeight }) {
  const measured = pageHeights.get(pageIdx);
  if (typeof measured === "number" && measured > 0) return measured;
  const cached = pages.get(pageIdx);
  const count = (cached && Array.isArray(cached.cards) && cached.cards.length > 0)
    ? cached.cards.length
    : Math.min(PAGE_SIZE, Math.max(1, totalCount - pageIdx * PAGE_SIZE));
  return count * avgCardHeight;
}

export function locatePageAtY(y, metrics) {
  const { totalPages } = metrics;
  const clampedY = Math.max(0, y);
  let top = 0;
  for (let p = 0; p < totalPages; p += 1) {
    const height = estimatePageHeight(p, metrics);
    if (clampedY < top + height || p === totalPages - 1) {
      return { page: p, top, height };
    }
    top += height;
  }
  return { page: 0, top: 0, height: estimatePageHeight(0, metrics) };
}

export function scrollCardIntoCenter(scrollEl, cardEl, { smooth = false } = {}) {
  if (!scrollEl || !cardEl) return;
  const reduced = isReducedMotion();
  if (typeof cardEl.getBoundingClientRect === "function" && typeof scrollEl.getBoundingClientRect === "function") {
    const sRect = scrollEl.getBoundingClientRect();
    const cRect = cardEl.getBoundingClientRect();
    if (sRect.height > 0 && cRect.height > 0) {
      const maxScroll = Math.max(0, (scrollEl.scrollHeight || 0) - (scrollEl.clientHeight || sRect.height));
      const rawTop = scrollEl.scrollTop + (cRect.top - sRect.top) - Math.max(0, (sRect.height - cRect.height) / 2);
      const targetTop = Math.max(0, Math.min(maxScroll, Math.round(rawTop)));
      if (smooth && !reduced && Math.abs(targetTop - scrollEl.scrollTop) <= sRect.height * 2 && typeof scrollEl.scrollTo === "function") {
        scrollEl.scrollTo({ top: targetTop, behavior: "smooth" });
      } else {
        scrollEl.scrollTop = targetTop;
      }
      return;
    }
  }
  if (typeof cardEl.scrollIntoView === "function") {
    try {
      cardEl.scrollIntoView({ behavior: (smooth && !reduced) ? "smooth" : "auto", block: "center" });
    } catch (_err) {
      cardEl.scrollIntoView();
    }
  }
}

export function captureScrollAnchor(scrollEl, cardsHost, keepSet) {
  if (!scrollEl || !cardsHost || typeof scrollEl.getBoundingClientRect !== "function") return null;
  const sRect = scrollEl.getBoundingClientRect();
  let bestDist = Infinity;
  let anchor = null;
  for (const grp of Array.from(cardsHost.children || [])) {
    const pIdx = grp && grp.dataset ? Number(grp.dataset.page) : NaN;
    if (!keepSet.has(pIdx) || typeof grp.getBoundingClientRect !== "function") continue;
    const r = grp.getBoundingClientRect();
    if (r.bottom > sRect.top && r.top < sRect.bottom) {
      return { el: grp, beforeTop: r.top };
    }
    const dist = Math.min(Math.abs(r.top - sRect.top), Math.abs(r.bottom - sRect.top));
    if (dist < bestDist) {
      bestDist = dist;
      anchor = { el: grp, beforeTop: r.top };
    }
  }
  return anchor;
}

export function restoreScrollPosition(scrollEl, cardsHost, anchor, targetPage, targetFrac) {
  if (!scrollEl) return;
  if (anchor && anchor.el && anchor.el.isConnected !== false && typeof anchor.el.getBoundingClientRect === "function") {
    const delta = anchor.el.getBoundingClientRect().top - anchor.beforeTop;
    if (Number.isFinite(delta) && Math.abs(delta) > 0.5) {
      scrollEl.scrollTop = Math.max(0, scrollEl.scrollTop + delta);
    }
    return;
  }
  if (
    targetPage !== null &&
    cardsHost &&
    typeof scrollEl.getBoundingClientRect === "function" &&
    typeof cardsHost.getBoundingClientRect === "function"
  ) {
    const sRect = scrollEl.getBoundingClientRect();
    const cRect = cardsHost.getBoundingClientRect();
    if (sRect.height > 0 && cRect.height > 0 && (cRect.bottom <= sRect.top + 24 || cRect.top >= sRect.bottom - 24)) {
      const domGroups = Array.from(cardsHost.children || []);
      const targetEl = domGroups.find((n) => n && n.dataset && Number(n.dataset.page) === targetPage) || domGroups[0];
      if (targetEl && typeof targetEl.getBoundingClientRect === "function") {
        const tRect = targetEl.getBoundingClientRect();
        const groupTop = scrollEl.scrollTop + (tRect.top - sRect.top);
        const frac = Number.isFinite(targetFrac) ? Math.max(0, Math.min(0.95, targetFrac)) : 0;
        const maxScroll = Math.max(0, (scrollEl.scrollHeight || 0) - (scrollEl.clientHeight || 0));
        scrollEl.scrollTop = Math.max(0, Math.min(maxScroll, Math.round(groupTop + frac * tRect.height)));
      }
    }
  }
}

export function captureFocusedSpanId(cardsHost) {
  if (
    typeof document === "undefined" ||
    !cardsHost ||
    !document.activeElement ||
    typeof cardsHost.contains !== "function" ||
    !cardsHost.contains(document.activeElement) ||
    typeof document.activeElement.closest !== "function"
  ) {
    return null;
  }
  return document.activeElement.closest(".reader-card")?.dataset?.spanId ?? null;
}

export function restoreCardFocus(cardsHost, focusedSpanId, editingSpanId, forceRebuild) {
  if (
    focusedSpanId === null ||
    typeof document === "undefined" ||
    !cardsHost ||
    typeof cardsHost.contains !== "function" ||
    cardsHost.contains(document.activeElement) ||
    typeof cardsHost.querySelector !== "function"
  ) {
    return;
  }
  const isEditingFocused = editingSpanId !== null && String(editingSpanId) === String(focusedSpanId);
  const focusSelector = isEditingFocused
    ? `.reader-card[data-span-id="${focusedSpanId}"] .reader-edit-textarea`
    : `.reader-card[data-span-id="${focusedSpanId}"] .card-play-btn`;
  const targetFocusEl = cardsHost.querySelector(focusSelector)
    || (forceRebuild ? cardsHost.querySelector(`.reader-card[data-span-id="${focusedSpanId}"] .card-play-btn`) : null);
  if (targetFocusEl && typeof targetFocusEl.focus === "function") {
    try {
      targetFocusEl.focus({ preventScroll: true });
    } catch (_err) {
      targetFocusEl.focus();
    }
  }
}
