"use strict";

/*
 * StoryAudiobook Phase 2 Read-Only Bilingual Comparison (phase-translation.js)
 *
 * - Renders aligned per-span (or pre-analysis canonical source) Bản gốc vs Bản dịch rows
 *   strictly for the currently selected project/run/volume/chapter.
 * - Never substitutes original text as translation; untranslated/stale cells show one
 *   concise pending placeholder.
 * - Bounded 40 rows/page pagination, AbortController cancellation, strict run pinning,
 *   and CSP-safe DOM creation (zero innerHTML, zero inline styles).
 */
(() => {
  const PAGE_SIZE = 40;
  const BCP47_RE = /^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$/;
  const LANGUAGE_LABELS = {
    vi: "Tiếng Việt", en: "Tiếng Anh", zh: "Tiếng Trung", ja: "Tiếng Nhật", ko: "Tiếng Hàn",
  };
  const SYSTEM_ROLE_LABELS = {
    narrator: "Người kể chuyện",
    crowd: "Đám đông",
    extra_male: "Vai phụ nam",
    extra_female: "Vai phụ nữ",
  };
  const SYSTEM_SPEAKER_LABELS = {
    SYS_NARRATOR: "Người kể chuyện",
    SYS_CROWD: "Đám đông",
    SYS_EXTRA_MALE: "Vai phụ nam",
    SYS_EXTRA_FEMALE: "Vai phụ nữ",
  };

  function getI18n() {
    return typeof window !== "undefined" && window.StudioI18n ? window.StudioI18n : null;
  }

  function uiLocale() {
    const i18n = getI18n();
    return i18n && i18n.locale === "en" ? "en" : "vi";
  }

  function formatTemplate(source, params) {
    if (!params || typeof source !== "string") return String(source ?? "");
    return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
      Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : match
    ));
  }

  function t(source, params) {
    const i18n = getI18n();
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return formatTemplate(source, params);
  }

  function uiNumber(value, options) {
    const i18n = getI18n();
    if (i18n && typeof i18n.number === "function") {
      return i18n.number(value, options);
    }
    const num = Number(value);
    if (!Number.isFinite(num)) return String(value ?? "");
    try {
      return new Intl.NumberFormat("vi-VN", options).format(num);
    } catch (_err) {
      return String(num);
    }
  }

  function formatCompareLanguageLabel(code, label = "") {
    const base = String(code || "").toLowerCase().split("-")[0];
    if (Object.hasOwn(LANGUAGE_LABELS, base)) return t(LANGUAGE_LABELS[base]);
    return label || code || "";
  }

  function formatRowSpeakerLabel(row) {
    const rawLabel = row && row.speaker_label != null ? String(row.speaker_label).trim() : "";
    if (!rawLabel) return "";
    const roleKey = row && typeof row.role === "string" ? row.role : "";
    const speakerId = row && typeof row.speaker_id === "string" ? row.speaker_id : "";
    const isNarrator = Boolean(row && row.is_narrator);
    const isCharacterRole = roleKey.startsWith("character:");

    if (!isCharacterRole) {
      const sysSource = SYSTEM_ROLE_LABELS[roleKey] || SYSTEM_SPEAKER_LABELS[speakerId] || "";
      if (sysSource && (!speakerId || Object.hasOwn(SYSTEM_SPEAKER_LABELS, speakerId) || rawLabel === sysSource)) {
        return t(sysSource);
      }
      if (isNarrator && rawLabel === "Người kể chuyện") {
        return t("Người kể chuyện");
      }
    }
    return rawLabel;
  }

  const state = {
    host: null,
    active: false,
    apiRequest: null,
    projectId: null,
    runNumber: null,
    chapterVolumeId: null,
    chapterId: null,
    scopeKey: "",
    refreshSig: "",
    readerRevision: "",
    currentPage: 0,
    totalPages: 0,
    hasLoaded: false,
    loading: false,
    noticeKey: "",
    messageState: null,
    lastPayload: null,
    abortController: null,
    requestSeq: 0,
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeLang(raw, fallback = "") {
    const cleaned = String(raw || "").trim();
    return cleaned && BCP47_RE.test(cleaned) ? cleaned : fallback;
  }

  function resolveHost(explicitHost) {
    if (explicitHost) return explicitHost;
    if (state.host) return state.host;
    if (typeof document !== "undefined" && typeof document.getElementById === "function") {
      return document.getElementById("phase-translation-view");
    }
    return null;
  }

  function ensureHostA11y(host) {
    if (!host || typeof host.getAttribute !== "function" || typeof host.setAttribute !== "function") return;
    if (!host.getAttribute("aria-label") && !host.getAttribute("aria-labelledby")) {
      host.setAttribute("aria-label", t("So sánh bản gốc và bản dịch"));
      if (host.dataset) host.dataset.ptDefaultAriaLabel = "1";
    } else if (host.dataset && host.dataset.ptDefaultAriaLabel === "1") {
      host.setAttribute("aria-label", t("So sánh bản gốc và bản dịch"));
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
    state.readerRevision = "";
    state.currentPage = 0;
    state.totalPages = 0;
    state.hasLoaded = false;
    state.loading = false;
    state.noticeKey = "";
    state.messageState = null;
    state.lastPayload = null;
  }

  function clearDom(host) {
    if (!host) return;
    host.textContent = "";
    if (typeof host.removeAttribute === "function") {
      host.removeAttribute("aria-busy");
    }
  }

  function buildScopeKey(detail, chapter) {
    if (!detail || !detail.id) return "";
    const runPart = Number.isInteger(detail.active_run_number) ? String(detail.active_run_number) : "1";
    const selVol = detail.selected_volume_id === null || detail.selected_volume_id === undefined
      ? "all"
      : String(detail.selected_volume_id);
    if (!chapter || chapter.id === null || chapter.id === undefined) {
      return `${detail.id}|${runPart}|${selVol}|none`;
    }
    const chVol = chapter.volume_id === null || chapter.volume_id === undefined ? "" : String(chapter.volume_id);
    return `${detail.id}|${runPart}|${selVol}|${chVol}|${chapter.id}`;
  }

  function buildRefreshSig(detail, chapter) {
    if (!detail || !detail.id || !chapter) return "";
    return [
      detail.scope_revision || "",
      chapter.title || "",
      chapter.included === false ? "0" : "1",
      chapter.has_text === false ? "0" : "1",
      chapter.analyze_state || "",
      chapter.translate_state || "",
      chapter.translation_state || "",
      String(chapter.translated_count ?? ""),
      String(chapter.total_span_count ?? ""),
    ].join("|");
  }

  function scrollTop(host) {
    const scroller = host && typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
    if (scroller && typeof scroller.scrollTop === "number") {
      scroller.scrollTop = 0;
    }
  }

  function renderMessage(host, text, { tone = "", retry = false, key = "" } = {}) {
    if (!host) return;
    state.messageState = {
      key: key || "",
      rawText: key ? "" : String(text ?? ""),
      tone: tone || "",
      retry: Boolean(retry),
    };
    ensureHostA11y(host);
    if (tone === "loading") {
      host.setAttribute("aria-busy", "true");
    } else if (typeof host.removeAttribute === "function") {
      host.removeAttribute("aria-busy");
    }
    host.textContent = "";

    const shell = el("div", "pt-shell");
    const box = el("div", "pt-message" + (tone ? ` is-${tone}` : ""));
    if (tone === "error") {
      box.setAttribute("role", "alert");
    } else {
      box.setAttribute("role", "status");
      box.setAttribute("aria-live", "polite");
    }
    const displayText = key ? t(key) : text;
    box.appendChild(el("p", "pt-message-text", displayText));

    if (retry) {
      const btn = el("button", "pt-btn", t("Thử lại"));
      btn.type = "button";
      btn.addEventListener("click", () => {
        if (state.active && state.projectId && state.chapterId) {
          fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: true });
        }
      });
      const retryWrap = el("sakuga-action");
      retryWrap.setAttribute("variant", "secondary");
      retryWrap.setAttribute("size", "sm");
      retryWrap.appendChild(btn);
      box.appendChild(retryWrap);
    }

    shell.appendChild(box);
    host.appendChild(shell);
  }

  function renderColumnHead(title, langLabel) {
    const col = el("div", "pt-col-head");
    col.appendChild(el("span", "pt-col-title", title));
    if (langLabel) {
      col.appendChild(el("span", "pt-lang-tag", langLabel));
    }
    return col;
  }

  function renderCell(kind, text, lang, status) {
    const isSource = kind === "source";
    const cell = el(
      "div",
      isSource ? "pt-cell pt-cell-source" : `pt-cell pt-cell-translation is-${status}`,
    );
    cell.appendChild(el("span", "sr-only", isSource ? t("Bản gốc: ") : t("Bản dịch: ")));

    if (isSource) {
      const p = el("p", "pt-text pt-source", text || "");
      p.setAttribute("lang", lang);
      cell.appendChild(p);
      return cell;
    }

    const hasFresh = status === "translated" && typeof text === "string" && text.trim().length > 0;
    if (hasFresh) {
      const p = el("p", "pt-text pt-target", text);
      p.setAttribute("lang", lang);
      cell.appendChild(p);
    } else {
      const placeholderText = status === "stale" ? t("Chờ dịch lại") : t("Chờ dịch");
      const p = el("p", `pt-placeholder is-${status}`, placeholderText);
      p.setAttribute("lang", uiLocale());
      cell.appendChild(p);
    }
    return cell;
  }

  function buildStatusNote(data) {
    if (state.noticeKey) return { tone: "info", text: t(state.noticeKey) };
    if (data.included === false) return { tone: "warning", text: t("Chương đang bỏ qua.") };
    if (data.source_mode === "raw_source") return { tone: "info", text: t("Chưa phân tích — đang hiển thị nguyên văn.") };
    if (data.source_mode === "spans" && data.analysis_complete === false) {
      return { tone: "warning", text: t("Phân tích chương chưa phủ hết nguyên văn.") };
    }
    return null;
  }

  function renderPayload(host, data) {
    if (!host) return;
    state.messageState = null;
    ensureHostA11y(host);
    if (typeof host.removeAttribute === "function") {
      host.removeAttribute("aria-busy");
    }
    host.textContent = "";

    const rows = Array.isArray(data.rows) ? data.rows : [];
    const totalCount = Number(data.total_count || 0);
    const translatedCount = Number(data.translated_count || 0);
    const staleCount = Number(data.stale_count || 0);
    const sourceMode = String(data.source_mode || "empty");
    const translationState = String(data.translation_state || "none");

    const shell = el("div", "pt-shell");
    shell.dataset.projectId = String(data.project_id || "");
    shell.dataset.chapterId = String(data.chapter_id || "");
    shell.dataset.runNumber = String(data.active_run_number || "");
    shell.dataset.sourceMode = sourceMode;
    shell.dataset.translationState = translationState;
    shell.dataset.page = String(state.currentPage);
    shell.dataset.totalPages = String(state.totalPages);

    const note = buildStatusNote(data);
    if (note) {
      const noteEl = el("p", `pt-note is-${note.tone}`, note.text);
      noteEl.setAttribute("role", "status");
      noteEl.setAttribute("aria-live", "polite");
      shell.appendChild(noteEl);
    }

    if (sourceMode === "empty" || totalCount === 0 || rows.length === 0) {
      shell.appendChild(el("div", "pt-message", t("Chương chưa có nội dung văn bản.")));
      host.appendChild(shell);
      return;
    }

    // Compact header with aligned column titles and span progress range
    const header = el("div", "pt-head");
    const colsHead = el("div", "pt-columns-head");
    colsHead.setAttribute("aria-hidden", "true");
    colsHead.appendChild(renderColumnHead(t("Bản gốc"), formatCompareLanguageLabel(data.source_language, data.source_language_label)));
    colsHead.appendChild(
      renderColumnHead(t("Bản dịch"), formatCompareLanguageLabel(data.target_language || "vi", data.target_language_label)),
    );
    header.appendChild(colsHead);

    const startNum = Number(data.offset || 0) + 1;
    const endNum = startNum + rows.length - 1;
    const metaParts = [
      t("Đoạn {start}–{end} / {total}", {
        start: uiNumber(startNum),
        end: uiNumber(endNum),
        total: uiNumber(totalCount),
      }),
    ];
    if (sourceMode === "spans") {
      metaParts.push(
        t("Đã dịch {translated}/{total}", {
          translated: uiNumber(translatedCount),
          total: uiNumber(totalCount),
        }),
      );
      if (staleCount > 0) {
        metaParts.push(t("{count} cần dịch lại", { count: staleCount }));
      }
    }
    const metaEl = el("div", "pt-meta", metaParts.join(" · "));
    metaEl.setAttribute("aria-live", "polite");
    header.appendChild(metaEl);
    shell.appendChild(header);

    // Aligned per-span rows (strictly <= PAGE_SIZE in DOM)
    const list = el("div", "pt-rows");
    list.setAttribute("role", "list");
    list.setAttribute("aria-label", t("Danh sách đoạn đối chiếu bản gốc và bản dịch"));

    const srcLang = safeLang(data.source_language, "");
    const tgtLang = safeLang(data.target_language, "vi");

    const frag = document.createDocumentFragment();
    for (const row of rows) {
      const status = String(row.translation_status || "pending");
      const article = el("article", `pt-row is-${status}`);
      article.setAttribute("role", "listitem");
      article.dataset.ordinal = String(row.ordinal);
      article.dataset.rowKey = String(row.row_key || `row:${row.ordinal}`);
      article.dataset.translationStatus = status;
      if (row.span_id !== null && row.span_id !== undefined) {
        article.dataset.spanId = String(row.span_id);
      }

      const speaker = formatRowSpeakerLabel(row);
      if (speaker) {
        article.appendChild(el("div", "pt-row-speaker", speaker));
      }

      const grid = el("div", "pt-row-grid");
      grid.appendChild(renderCell("source", row.source_text, srcLang, status));
      grid.appendChild(renderCell("translation", row.translated_text, tgtLang, status));
      article.appendChild(grid);
      frag.appendChild(article);
    }
    list.appendChild(frag);
    shell.appendChild(list);

    // Bounded pagination controls
    if (state.totalPages > 1) {
      const pager = el("nav", "pt-pager");
      pager.setAttribute("aria-label", t("Phân trang đối chiếu bản dịch"));

      const prevBtn = el("button", "pt-btn", t("Trang trước"));
      prevBtn.type = "button";
      prevBtn.dataset.ptAction = "prev";
      prevBtn.disabled = state.currentPage <= 0;
      prevBtn.addEventListener("click", () => {
        if (state.currentPage > 0) {
          fetchPage(state.currentPage - 1, { useRevision: true, scrollToTop: true });
        }
      });

      const statusEl = el(
        "span",
        "pt-pager-status",
        t("Trang {page} / {totalPages} ({start}–{end} / {total})", {
          page: uiNumber(state.currentPage + 1),
          totalPages: uiNumber(state.totalPages),
          start: uiNumber(startNum),
          end: uiNumber(endNum),
          total: uiNumber(totalCount),
        }),
      );

      const nextBtn = el("button", "pt-btn", t("Trang sau"));
      nextBtn.type = "button";
      nextBtn.dataset.ptAction = "next";
      nextBtn.disabled = state.currentPage + 1 >= state.totalPages;
      nextBtn.addEventListener("click", () => {
        if (state.currentPage + 1 < state.totalPages) {
          fetchPage(state.currentPage + 1, { useRevision: true, scrollToTop: true });
        }
      });

      const prevWrap = el("sakuga-action");
      prevWrap.setAttribute("variant", "secondary");
      prevWrap.setAttribute("size", "sm");
      prevWrap.appendChild(prevBtn);

      const nextWrap = el("sakuga-action");
      nextWrap.setAttribute("variant", "secondary");
      nextWrap.setAttribute("size", "sm");
      nextWrap.appendChild(nextBtn);

      pager.appendChild(prevWrap);
      pager.appendChild(statusEl);
      pager.appendChild(nextWrap);
      shell.appendChild(pager);
    }

    host.appendChild(shell);
  }

  function buildRequestUrl(pageIdx, useRevision) {
    const offset = Math.max(0, pageIdx) * PAGE_SIZE;
    const params = new URLSearchParams();
    params.set("offset", String(offset));
    params.set("limit", String(PAGE_SIZE));
    if (offset > 0 && useRevision && state.readerRevision) {
      params.set("reader_revision", state.readerRevision);
    }
    if (Number.isInteger(state.runNumber) && state.runNumber > 0) {
      params.set("expected_run_number", String(state.runNumber));
    }
    if (Number.isInteger(state.chapterVolumeId) && state.chapterVolumeId > 0) {
      params.set("volume_id", String(state.chapterVolumeId));
    }
    return `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/translation-compare?${params.toString()}`;
  }

  async function fetchPage(
    pageIdx,
    { useRevision = true, clearBeforeLoad = false, isRetry = false, scrollToTop = false } = {},
  ) {
    const host = resolveHost();
    if (!host || !state.active || !state.projectId || !state.chapterId) return null;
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
    } else if (typeof host.setAttribute === "function") {
      host.setAttribute("aria-busy", "true");
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    state.abortController = controller;

    try {
      const url = buildRequestUrl(pageIdx, useRevision);
      const data = await state.apiRequest(url, { signal: controller ? controller.signal : undefined });
      if (seq !== state.requestSeq || !state.active || state.scopeKey !== targetScopeKey) {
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
      const totalPages = totalCount > 0 ? Math.max(1, Math.ceil(totalCount / PAGE_SIZE)) : 0;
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
      if (seq !== state.requestSeq || !state.active || state.scopeKey !== targetScopeKey) {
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

  function sync(opts = {}) {
    const host = resolveHost(opts.host);
    state.host = host;
    if (typeof opts.apiRequest === "function") {
      state.apiRequest = opts.apiRequest;
    }

    const active = Boolean(opts.active);
    const detail = opts.detail || null;
    const chapter = opts.chapter || null;
    const nextScopeKey = buildScopeKey(detail, chapter);
    const nextRefreshSig = buildRefreshSig(detail, chapter);
    const scopeChanged = nextScopeKey !== state.scopeKey;

    if (!active) {
      abortPending();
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
        clearData();
        clearDom(host);
      }
      if (host) host.hidden = true;
      return Promise.resolve(null);
    }

    state.active = true;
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
    if (!state.active) return;
    const host = resolveHost();
    if (!host) return;
    const scroller = typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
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

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("studio:localechange", refreshLocale);
  }

  window.StoryPhaseTranslation = { sync, refreshLocale };
})();
