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
    showToast: null,
    onSentenceMutated: null,
    projectId: null,
    runNumber: null,
    chapterVolumeId: null,
    chapterId: null,
    editionLanguage: "",
    editionMode: "",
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
    // Inline sentence edit & preview state
    editingSpanId: null,
    editingDraft: "",
    savingSpanId: null,
    rowErrors: new Map(),
    previewSpanId: null,
    previewStatus: "idle", // "idle" | "loading" | "playing"
    previewReqSeq: 0,
    previewAbort: null,
    previewAudioEl: null,
    mainAudioBound: false,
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

  function ensurePreviewAudioElement() {
    if (state.previewAudioEl) return state.previewAudioEl;
    if (typeof document === "undefined") return null;
    const audio = document.createElement("audio");
    audio.className = "pt-preview-audio";
    audio.preload = "none";
    audio.hidden = true;
    state.previewAudioEl = audio;
    return audio;
  }

  function pauseMainPlayerIfPlaying() {
    if (typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore pause errors.
      }
    }
  }

  function bindMainAudioGuard() {
    if (state.mainAudioBound || typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (!mainAudio || typeof mainAudio.addEventListener !== "function") return;
    mainAudio.addEventListener("play", () => {
      if (state.previewStatus !== "idle") {
        stopSentencePreview();
        rerenderCurrentPayload();
      }
    });
    state.mainAudioBound = true;
  }

  function stopSentencePreview() {
    state.previewReqSeq += 1;
    if (state.previewAbort) {
      try {
        state.previewAbort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      state.previewAbort = null;
    }
    if (state.previewAudioEl) {
      try {
        if (typeof state.previewAudioEl.pause === "function") state.previewAudioEl.pause();
        if (typeof state.previewAudioEl.removeAttribute === "function") {
          state.previewAudioEl.removeAttribute("src");
        } else {
          state.previewAudioEl.src = "";
        }
        if (typeof state.previewAudioEl.load === "function") state.previewAudioEl.load();
      } catch (_err) {
        // Ignore reset errors.
      }
    }
    state.previewSpanId = null;
    state.previewStatus = "idle";
  }

  function clearData() {
    stopSentencePreview();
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

  function clearDom(host) {
    if (!host) return;
    host.textContent = "";
    if (typeof host.removeAttribute === "function") {
      host.removeAttribute("aria-busy");
    }
  }

  function extractEditionLanguage(detail) {
    const raw = detail && detail.edition && typeof detail.edition.language === "string"
      ? detail.edition.language.trim().toLowerCase()
      : "";
    return raw;
  }

  function extractEditionMode(detail) {
    const raw = detail && detail.edition && typeof detail.edition.mode === "string"
      ? detail.edition.mode.trim().toLowerCase()
      : "";
    return raw;
  }

  function buildScopeKey(detail, chapter) {
    if (!detail || !detail.id) return "";
    const runPart = Number.isInteger(detail.active_run_number) ? String(detail.active_run_number) : "1";
    const selVol = detail.selected_volume_id === null || detail.selected_volume_id === undefined
      ? "all"
      : String(detail.selected_volume_id);
    const edLang = extractEditionLanguage(detail);
    const langSuffix = edLang ? `|${edLang}` : "";
    if (!chapter || chapter.id === null || chapter.id === undefined) {
      return `${detail.id}|${runPart}|${selVol}|none${langSuffix}`;
    }
    const chVol = chapter.volume_id === null || chapter.volume_id === undefined ? "" : String(chapter.volume_id);
    return `${detail.id}|${runPart}|${selVol}|${chVol}|${chapter.id}${langSuffix}`;
  }

  function buildRefreshSig(detail, chapter) {
    if (!detail || !detail.id || !chapter) return "";
    return [
      detail.scope_revision || "",
      extractEditionLanguage(detail),
      extractEditionMode(detail),
      chapter.title || "",
      chapter.included === false ? "0" : "1",
      chapter.has_text === false ? "0" : "1",
      chapter.analyze_state || "",
      chapter.translate_state || "",
      chapter.translation_state || "",
      String(chapter.translated_count ?? ""),
      String(chapter.total_span_count ?? ""),
      String(chapter.review_count ?? ""),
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

  function isRowNeedsReview(row) {
    if (!row || typeof row !== "object") return false;
    return Boolean(
      row.needs_review ||
      row.manual_stale ||
      row.stale_manual ||
      row.review_required ||
      row.review_state === "needs_review" ||
      row.translation_status === "needs_review" ||
      (row.edited && row.stale),
    );
  }

  function isRowEdited(row) {
    if (!row || typeof row !== "object") return false;
    return Boolean(
      row.edited ||
      row.is_edited ||
      row.is_manual ||
      row.manual_edit ||
      row.source === "manual",
    );
  }

  function getRowGeneratedCandidate(row) {
    if (!row || typeof row !== "object") return "";
    const raw = row.generated_text ?? row.candidate_text ?? row.new_text ?? "";
    return typeof raw === "string" ? raw.trim() : "";
  }

  function isOriginalModePayload(data) {
    const mode = String((data && data.mode) || state.editionMode || "").trim().toLowerCase();
    return mode === "original" || mode === "read_original" || mode === "source";
  }

  function isRowEditable(row, data) {
    if (!row || row.span_id === null || row.span_id === undefined) return false;
    if (!data || data.included === false || data.editable === false || row.editable === false) return false;
    return Boolean(state.editionLanguage || data.editable === true || isRowNeedsReview(row) || isRowEdited(row));
  }

  function resolveRowTargetText(row, data) {
    if (!row) return "";
    if (typeof row.translated_text === "string" && row.translated_text.trim().length > 0) {
      return row.translated_text;
    }
    if (typeof row.manual_text === "string" && row.manual_text.trim().length > 0) {
      return row.manual_text;
    }
    if (isOriginalModePayload(data) && typeof row.text === "string" && row.text.trim().length > 0) {
      return row.text;
    }
    if (isOriginalModePayload(data) && typeof row.source_text === "string") {
      return row.source_text;
    }
    return "";
  }

  function rerenderCurrentPayload() {
    const host = resolveHost();
    if (!host || !state.active || !state.lastPayload) return;
    const scroller = typeof host.closest === "function" ? host.closest("#reader-scroll") : null;
    const prevScrollTop = scroller && typeof scroller.scrollTop === "number" ? scroller.scrollTop : null;
    renderPayload(host, state.lastPayload);
    if (scroller && prevScrollTop !== null) {
      scroller.scrollTop = prevScrollTop;
    }
  }

  async function mutateSentence(row, action, explicitText = undefined) {
    if (!state.active || !state.projectId || !state.chapterId || !row || row.span_id === null || row.span_id === undefined) {
      return null;
    }
    if (typeof state.apiRequest !== "function" || state.savingSpanId !== null) return null;

    const spanId = row.span_id;
    const targetLang = state.editionLanguage || (state.lastPayload && state.lastPayload.target_language) || "vi";
    const body = {
      language: targetLang,
      action,
      expected_revision: (row && row.edit_revision) || state.readerRevision || "",
      expected_run_number: Number.isInteger(state.runNumber) && state.runNumber > 0 ? state.runNumber : 1,
    };
    if (Number.isInteger(state.chapterVolumeId) && state.chapterVolumeId > 0) {
      body.volume_id = state.chapterVolumeId;
    }
    if (action === "save") {
      const nextText = String(explicitText !== undefined ? explicitText : state.editingDraft).trim();
      if (!nextText) {
        state.rowErrors.set(spanId, t("Nội dung câu không được để trống."));
        rerenderCurrentPayload();
        return null;
      }
      body.text = nextText;
    }

    state.savingSpanId = spanId;
    state.rowErrors.delete(spanId);
    rerenderCurrentPayload();

    try {
      const resp = await state.apiRequest(
        `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/sentences/${encodeURIComponent(String(spanId))}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      state.savingSpanId = null;
      if (state.editingSpanId === spanId) {
        state.editingSpanId = null;
        state.editingDraft = "";
      }
      if (resp && typeof resp.compare_revision === "string" && resp.compare_revision) {
        state.readerRevision = resp.compare_revision;
      } else if (resp && typeof resp.reader_revision === "string" && resp.reader_revision) {
        state.readerRevision = resp.reader_revision;
      }
      const updatedRow = (resp && (resp.row || resp.sentence)) || null;
      const flatPatch = !updatedRow && resp && typeof resp === "object" ? resp : null;
      if (state.lastPayload && Array.isArray(state.lastPayload.rows)) {
        const idx = state.lastPayload.rows.findIndex((r) => r && r.span_id === spanId);
        if (idx >= 0) {
          const prevRow = state.lastPayload.rows[idx];
          const patched = Object.assign({}, prevRow, updatedRow || {});
          if (flatPatch) {
            if (typeof flatPatch.text === "string") {
              patched.translated_text = flatPatch.text;
              patched.translation_status = flatPatch.stale ? "stale" : "translated";
            }
            if (typeof flatPatch.edited === "boolean") {
              patched.edited = flatPatch.edited;
              patched.is_manual = flatPatch.edited;
            }
            if (typeof flatPatch.stale === "boolean") {
              patched.stale = flatPatch.stale;
              patched.needs_review = Boolean(patched.edited && flatPatch.stale);
              patched.manual_stale = Boolean(patched.edited && flatPatch.stale);
            }
            if (flatPatch.generated_text !== undefined) {
              patched.generated_text = flatPatch.generated_text;
            }
            if (typeof flatPatch.edit_revision === "string" && flatPatch.edit_revision) {
              patched.edit_revision = flatPatch.edit_revision;
            }
            if (typeof flatPatch.audio_stale === "boolean") {
              patched.audio_stale = flatPatch.audio_stale;
            }
          }
          if (action === "save" && !flatPatch && (!updatedRow || updatedRow.translated_text === undefined)) {
            patched.translated_text = body.text;
            patched.translation_status = "translated";
            patched.edited = true;
            patched.is_manual = true;
            patched.needs_review = false;
            patched.manual_stale = false;
            patched.stale = false;
            patched.audio_stale = true;
          } else if (action === "keep" && !flatPatch && (!updatedRow || updatedRow.needs_review === undefined)) {
            patched.needs_review = false;
            patched.manual_stale = false;
            patched.stale = false;
            patched.translation_status = "translated";
            patched.edited = true;
            if (!patched.translated_text && prevRow.manual_text) patched.translated_text = prevRow.manual_text;
          } else if (action === "generated" && !flatPatch && (!updatedRow || updatedRow.needs_review === undefined)) {
            patched.needs_review = false;
            patched.manual_stale = false;
            patched.stale = false;
            patched.edited = false;
            patched.is_manual = false;
            patched.translation_status = "translated";
            const candidate = getRowGeneratedCandidate(prevRow);
            if (candidate) patched.translated_text = candidate;
            patched.audio_stale = true;
          }
          if (updatedRow && typeof updatedRow.text === "string" && updatedRow.translated_text === undefined) {
            patched.translated_text = updatedRow.text;
          }
          state.lastPayload.rows[idx] = patched;
        }
        if (resp && Number.isInteger(resp.translated_count)) {
          state.lastPayload.translated_count = resp.translated_count;
        }
        if (resp && Number.isInteger(resp.stale_count)) {
          state.lastPayload.stale_count = resp.stale_count;
        }
      }
      rerenderCurrentPayload();
      if (typeof state.showToast === "function") {
        const toastMsg = action === "keep"
          ? t("Đã giữ bản sửa tay cho câu này.")
          : (action === "generated"
            ? t("Đã áp dụng bản dịch mới cho câu này.")
            : t("Đã lưu câu đã sửa. Chương được đánh dấu Cần tạo lại audio."));
        state.showToast(toastMsg, "success");
      }
      if (typeof state.onSentenceMutated === "function") {
        state.onSentenceMutated(resp);
      }
      return resp;
    } catch (err) {
      state.savingSpanId = null;
      if (err && (err.code === "stale_revision" || err.code === "stale_run" || err.code === "stale_language")) {
        state.rowErrors.set(
          spanId,
          err.message || t("Nội dung chương vừa thay đổi. Đang đồng bộ lại trước khi lưu."),
        );
        if (err.code === "stale_revision") {
          fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: false });
        } else {
          rerenderCurrentPayload();
        }
        return null;
      }
      state.rowErrors.set(
        spanId,
        (err && err.message) || t("Không thể cập nhật câu này."),
      );
      rerenderCurrentPayload();
      return null;
    }
  }

  async function previewSentence(row, data) {
    if (!state.active || !state.projectId || !state.chapterId || !row || row.span_id === null || row.span_id === undefined) {
      return;
    }
    if (typeof state.apiRequest !== "function") return;
    const spanId = row.span_id;
    if (state.previewSpanId === spanId && state.previewStatus !== "idle") {
      stopSentencePreview();
      rerenderCurrentPayload();
      return;
    }

    const textToHear = state.editingSpanId === spanId
      ? String(state.editingDraft || "").trim()
      : resolveRowTargetText(row, data).trim();
    if (!textToHear) {
      state.rowErrors.set(spanId, t("Chưa có nội dung để nghe thử câu này."));
      rerenderCurrentPayload();
      return;
    }

    stopSentencePreview();
    state.rowErrors.delete(spanId);
    const reqSeq = ++state.previewReqSeq;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    state.previewAbort = ctrl;
    state.previewSpanId = spanId;
    state.previewStatus = "loading";
    rerenderCurrentPayload();

    const targetLang = state.editionLanguage || (data && data.target_language) || "vi";
    const body = {
      language: targetLang,
      text: textToHear,
      expected_revision: (row && row.edit_revision) || state.readerRevision || "",
      expected_run_number: Number.isInteger(state.runNumber) && state.runNumber > 0 ? state.runNumber : 1,
    };
    if (Number.isInteger(state.chapterVolumeId) && state.chapterVolumeId > 0) {
      body.volume_id = state.chapterVolumeId;
    }

    let payload = null;
    try {
      payload = await state.apiRequest(
        `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/sentences/${encodeURIComponent(String(spanId))}/preview`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: ctrl ? ctrl.signal : undefined,
        },
      );
    } catch (err) {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewAbort = null;
      if (err && err.name === "AbortError") return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.rowErrors.set(spanId, (err && err.message) || t("Không thể tạo âm thanh nghe thử cho câu này."));
      rerenderCurrentPayload();
      return;
    }

    if (reqSeq !== state.previewReqSeq || !state.active) return;
    state.previewAbort = null;

    const audioUrl = payload && typeof payload.audio_url === "string"
      ? payload.audio_url
      : (payload && typeof payload.url === "string" ? payload.url : "");
    if (!audioUrl || !audioUrl.startsWith("/api/")) {
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.rowErrors.set(spanId, t("Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ."));
      rerenderCurrentPayload();
      return;
    }

    const audio = ensurePreviewAudioElement();
    if (!audio) {
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.rowErrors.set(spanId, t("Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ."));
      rerenderCurrentPayload();
      return;
    }

    const host = resolveHost();
    if (host && audio.parentNode !== host && typeof host.appendChild === "function") {
      host.appendChild(audio);
    }
    pauseMainPlayerIfPlaying();
    bindMainAudioGuard();

    audio.onended = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      rerenderCurrentPayload();
    };
    audio.onerror = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.rowErrors.set(spanId, t("Không phát được âm thanh nghe thử của câu này."));
      rerenderCurrentPayload();
    };

    audio.src = audioUrl;
    state.previewStatus = "playing";
    rerenderCurrentPayload();

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (reqSeq !== state.previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      stopSentencePreview();
      state.rowErrors.set(spanId, t("Trình duyệt không thể phát âm thanh nghe thử câu này."));
      rerenderCurrentPayload();
    }
  }

  function renderCell(kind, row, lang, status, data) {
    const isSource = kind === "source";
    const needsReview = !isSource && isRowNeedsReview(row);
    const edited = !isSource && isRowEdited(row);
    const cellStatus = needsReview ? "needs-review" : status;
    const cell = el(
      "div",
      isSource ? "pt-cell pt-cell-source" : `pt-cell pt-cell-translation is-${cellStatus}`,
    );
    cell.appendChild(el("span", "sr-only", isSource ? t("Bản gốc: ") : t("Bản dịch: ")));

    if (isSource) {
      const p = el("p", "pt-text pt-source", (row && row.source_text) || "");
      p.setAttribute("lang", lang);
      cell.appendChild(p);
      return cell;
    }

    const spanId = row ? row.span_id : null;
    const isEditingThis = spanId !== null && spanId !== undefined && state.editingSpanId === spanId;
    const isSavingThis = spanId !== null && spanId !== undefined && state.savingSpanId === spanId;
    const targetText = resolveRowTargetText(row, data);
    const hasFresh = (status === "translated" || needsReview || edited || isOriginalModePayload(data)) && targetText.trim().length > 0;

    if (isEditingThis) {
      const editorWrap = el("div", "pt-edit-box");
      const textarea = el("textarea", "pt-edit-textarea");
      textarea.rows = 3;
      textarea.value = state.editingDraft;
      textarea.disabled = isSavingThis;
      textarea.setAttribute("lang", lang);
      textarea.setAttribute("aria-label", t("Chỉnh sửa nội dung câu"));
      textarea.addEventListener("input", () => {
        state.editingDraft = textarea.value;
      });
      editorWrap.appendChild(textarea);

      const editActions = el("div", "pt-edit-actions");
      const saveBtn = el("button", "pt-sentence-btn is-primary", isSavingThis ? t("Đang lưu…") : t("Lưu câu"));
      saveBtn.type = "button";
      saveBtn.dataset.ptSentenceAction = "save";
      saveBtn.disabled = isSavingThis;
      saveBtn.addEventListener("click", () => {
        mutateSentence(row, "save", textarea.value);
      });

      const previewDraftBtn = el(
        "button",
        "pt-sentence-btn",
        state.previewSpanId === spanId && state.previewStatus !== "idle"
          ? t("Dừng nghe câu")
          : t("Nghe câu đã sửa"),
      );
      previewDraftBtn.type = "button";
      previewDraftBtn.dataset.ptSentenceAction = "preview";
      previewDraftBtn.disabled = isSavingThis;
      previewDraftBtn.addEventListener("click", () => {
        previewSentence(row, data);
      });

      const cancelBtn = el("button", "pt-sentence-btn", t("Hủy"));
      cancelBtn.type = "button";
      cancelBtn.dataset.ptSentenceAction = "cancel";
      cancelBtn.disabled = isSavingThis;
      cancelBtn.addEventListener("click", () => {
        state.editingSpanId = null;
        state.editingDraft = "";
        state.rowErrors.delete(spanId);
        rerenderCurrentPayload();
      });

      editActions.appendChild(saveBtn);
      editActions.appendChild(previewDraftBtn);
      editActions.appendChild(cancelBtn);
      editorWrap.appendChild(editActions);
      cell.appendChild(editorWrap);
    } else if (hasFresh) {
      const p = el("p", "pt-text pt-target", targetText);
      p.setAttribute("lang", lang);
      cell.appendChild(p);
    } else {
      const placeholderText = status === "stale" ? t("Chờ dịch lại") : t("Chờ dịch");
      const p = el("p", `pt-placeholder is-${status}`, placeholderText);
      p.setAttribute("lang", uiLocale());
      cell.appendChild(p);
    }

    if (needsReview && !isEditingThis) {
      const reviewBox = el("div", "pt-review-box");
      reviewBox.setAttribute("role", "status");
      reviewBox.appendChild(
        el(
          "p",
          "pt-review-note",
          t("Nguyên tác của câu này đã thay đổi sau lần sửa tay. Chọn giữ bản sửa hoặc nhận bản dịch mới."),
        ),
      );
      const candidate = getRowGeneratedCandidate(row);
      if (candidate) {
        const candEl = el("p", "pt-review-candidate", t("Bản dịch mới: {text}", { text: candidate }));
        candEl.setAttribute("lang", lang);
        reviewBox.appendChild(candEl);
      }
      const reviewBtns = el("div", "pt-review-actions");
      const keepBtn = el("button", "pt-sentence-btn is-primary", t("Giữ bản sửa"));
      keepBtn.type = "button";
      keepBtn.dataset.ptSentenceAction = "keep";
      keepBtn.disabled = isSavingThis;
      keepBtn.addEventListener("click", () => mutateSentence(row, "keep"));

      const acceptBtn = el("button", "pt-sentence-btn", t("Nhận bản dịch mới"));
      acceptBtn.type = "button";
      acceptBtn.dataset.ptSentenceAction = "generated";
      acceptBtn.disabled = isSavingThis;
      acceptBtn.addEventListener("click", () => mutateSentence(row, "generated"));

      reviewBtns.appendChild(keepBtn);
      reviewBtns.appendChild(acceptBtn);
      reviewBox.appendChild(reviewBtns);
      cell.appendChild(reviewBox);
    }

    if (isRowEditable(row, data) && !isEditingThis) {
      const bar = el("div", "pt-row-actions");
      if (needsReview) {
        bar.appendChild(el("span", "pt-status-chip is-review", t("Cần xem lại")));
      } else if (edited) {
        bar.appendChild(el("span", "pt-status-chip is-edited", t("Đã sửa tay")));
      }
      if (row.audio_stale || row.must_rebuild || row.needs_rebuild) {
        bar.appendChild(el("span", "pt-status-chip is-rebuild", t("Cần tạo lại")));
      }

      const editBtn = el("button", "pt-sentence-btn", t("Sửa câu"));
      editBtn.type = "button";
      editBtn.dataset.ptSentenceAction = "edit";
      editBtn.disabled = isSavingThis;
      editBtn.addEventListener("click", () => {
        state.editingSpanId = spanId;
        state.editingDraft = targetText;
        state.rowErrors.delete(spanId);
        rerenderCurrentPayload();
      });
      bar.appendChild(editBtn);

      if (hasFresh) {
        const isPreviewingThis = state.previewSpanId === spanId && state.previewStatus !== "idle";
        const previewBtn = el(
          "button",
          "pt-sentence-btn",
          isPreviewingThis
            ? (state.previewStatus === "loading" ? t("Đang tạo mẫu…") : t("Dừng nghe câu"))
            : t("Nghe thử câu"),
        );
        previewBtn.type = "button";
        previewBtn.dataset.ptSentenceAction = "preview";
        previewBtn.disabled = isSavingThis;
        previewBtn.addEventListener("click", () => previewSentence(row, data));
        bar.appendChild(previewBtn);
      }

      cell.appendChild(bar);
    }

    const rowErr = spanId !== null && spanId !== undefined ? state.rowErrors.get(spanId) : "";
    if (rowErr) {
      const errEl = el("p", "pt-row-error", rowErr);
      errEl.setAttribute("role", "alert");
      cell.appendChild(errEl);
    }
    return cell;
  }

  function buildStatusNote(data) {
    if (state.noticeKey) return { tone: "info", text: t(state.noticeKey) };
    if (data.included === false) return { tone: "warning", text: t("Chương đang bỏ qua.") };
    if (isOriginalModePayload(data)) return { tone: "info", text: t("Chế độ đọc nguyên tác — giữ nguyên chính tả và chữ viết gốc.") };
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
      renderColumnHead(
        isOriginalModePayload(data) ? t("Bản đọc") : t("Bản dịch"),
        formatCompareLanguageLabel(data.target_language || state.editionLanguage || "vi", data.target_language_label),
      ),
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
      grid.appendChild(renderCell("source", row, srcLang, status, data));
      grid.appendChild(renderCell("translation", row, tgtLang, status, data));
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
      stopSentencePreview();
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
    window.addEventListener("pagehide", stopSentencePreview);
  }

  window.StoryPhaseTranslation = { sync, refreshLocale, stopPreview: stopSentencePreview };
})();
