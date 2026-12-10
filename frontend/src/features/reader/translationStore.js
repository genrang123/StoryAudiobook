import {
  getSentenceGeneratedCandidate,
  isOriginalModeValue,
  isSentenceEdited,
  isSentenceNeedsReview,
} from "./sentenceHelpers.js";

export const TRANSLATION_PAGE_SIZE = 40;

export function extractEditionLanguage(detail) {
  return detail && detail.edition && typeof detail.edition.language === "string"
    ? detail.edition.language.trim().toLowerCase()
    : "";
}

export function extractEditionMode(detail) {
  return detail && detail.edition && typeof detail.edition.mode === "string"
    ? detail.edition.mode.trim().toLowerCase()
    : "";
}

export function buildScopeKey(detail, chapter) {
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

export function buildRefreshSig(detail, chapter) {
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

export function isOriginalModePayload(data, editionMode = "") {
  const mode = (data && data.mode) || editionMode || "";
  return isOriginalModeValue(mode);
}

export function isRowEditable(row, data, editionLanguage = "") {
  if (!row || row.span_id === null || row.span_id === undefined) return false;
  if (!data || data.included === false || data.editable === false || row.editable === false) return false;
  return Boolean(
    editionLanguage ||
    data.editable === true ||
    isSentenceNeedsReview(row, { checkTranslationStatus: true }) ||
    isSentenceEdited(row),
  );
}

export function resolveRowTargetText(row, data, editionMode = "") {
  if (!row) return "";
  if (typeof row.translated_text === "string" && row.translated_text.trim().length > 0) {
    return row.translated_text;
  }
  if (typeof row.manual_text === "string" && row.manual_text.trim().length > 0) {
    return row.manual_text;
  }
  if (isOriginalModePayload(data, editionMode) && typeof row.text === "string" && row.text.trim().length > 0) {
    return row.text;
  }
  if (isOriginalModePayload(data, editionMode) && typeof row.source_text === "string") {
    return row.source_text;
  }
  return "";
}

export function createRowLabelsGetter(i18n) {
  let cachedLocale = "";
  let cachedLabels = null;

  function clearCache() {
    cachedLocale = "";
    cachedLabels = null;
  }

  function getRowLabels() {
    const loc = i18n.uiLocale();
    if (cachedLabels && cachedLocale === loc) {
      return cachedLabels;
    }
    cachedLocale = loc;
    cachedLabels = {
      sourcePrefix: i18n.t("Bản gốc: "),
      translationPrefix: i18n.t("Bản dịch: "),
      editAriaLabel: i18n.t("Chỉnh sửa nội dung câu"),
      saving: i18n.t("Đang lưu…"),
      save: i18n.t("Lưu câu"),
      stopPreview: i18n.t("Dừng nghe câu"),
      previewDraft: i18n.t("Nghe câu đã sửa"),
      cancel: i18n.t("Hủy"),
      reviewNote: i18n.t("Nguyên tác của câu này đã thay đổi sau lần sửa tay. Chọn giữ bản sửa hoặc nhận bản dịch mới."),
      keepEdit: i18n.t("Giữ bản sửa"),
      acceptGenerated: i18n.t("Nhận bản dịch mới"),
      needsReviewChip: i18n.t("Cần xem lại"),
      editedChip: i18n.t("Đã sửa tay"),
      rebuildChip: i18n.t("Cần tạo lại"),
      edit: i18n.t("Sửa câu"),
      previewLoading: i18n.t("Đang tạo mẫu…"),
      preview: i18n.t("Nghe thử câu"),
    };
    return cachedLabels;
  }

  return { getRowLabels, clearCache };
}

export function buildRowViewModel(row, srcLang, tgtLang, data, state, previewState, i18n) {
  const status = String((row && row.translation_status) || "pending");
  const spanId = row ? row.span_id : null;
  const hasSpanId = spanId !== null && spanId !== undefined;
  const needsReview = isSentenceNeedsReview(row, { checkTranslationStatus: true });
  const edited = isSentenceEdited(row);
  const cellStatus = needsReview ? "needs-review" : status;
  const isEditing = hasSpanId && state.editingSpanId === spanId;
  const isSaving = hasSpanId && state.savingSpanId === spanId;
  const targetText = resolveRowTargetText(row, data, state.editionMode);
  const hasFresh = (
    status === "translated" ||
    needsReview ||
    edited ||
    isOriginalModePayload(data, state.editionMode)
  ) && targetText.trim().length > 0;
  const editable = isRowEditable(row, data, state.editionLanguage);
  const candidate = needsReview && !isEditing ? getSentenceGeneratedCandidate(row) : "";
  const isPreviewing = hasSpanId && previewState.previewSpanId === spanId && previewState.previewStatus !== "idle";
  const rowError = hasSpanId ? (state.rowErrors.get(spanId) || "") : "";

  return {
    row,
    rowKey: String((row && row.row_key) || `row:${row && row.ordinal}`),
    ordinal: row ? row.ordinal : 0,
    spanId,
    hasSpanId,
    status,
    cellStatus,
    speaker: i18n.formatRowSpeakerLabel(row),
    srcLang,
    tgtLang,
    placeholderLang: i18n.uiLocale(),
    targetText,
    hasFresh,
    placeholderText: status === "stale" ? i18n.t("Chờ dịch lại") : i18n.t("Chờ dịch"),
    isEditing,
    editingDraft: isEditing ? state.editingDraft : "",
    isSaving,
    needsReview,
    edited,
    editable,
    audioRebuild: Boolean(row && (row.audio_stale || row.must_rebuild || row.needs_rebuild)),
    candidate,
    candidateLabel: candidate ? i18n.t("Bản dịch mới: {text}", { text: candidate }) : "",
    isPreviewing,
    previewStatus: isPreviewing ? previewState.previewStatus : "idle",
    rowError,
  };
}

export function buildStatusNote(data, state, i18n) {
  if (state.noticeKey) return { tone: "info", text: i18n.t(state.noticeKey) };
  if (data.included === false) return { tone: "warning", text: i18n.t("Chương đang bỏ qua.") };
  if (isOriginalModePayload(data, state.editionMode)) {
    return { tone: "info", text: i18n.t("Chế độ đọc nguyên tác — giữ nguyên chính tả và chữ viết gốc.") };
  }
  if (data.source_mode === "raw_source") {
    return { tone: "info", text: i18n.t("Chưa phân tích — đang hiển thị nguyên văn.") };
  }
  if (data.source_mode === "spans" && data.analysis_complete === false) {
    return { tone: "warning", text: i18n.t("Phân tích chương chưa phủ hết nguyên văn.") };
  }
  return null;
}

export function buildMessageViewProps(state, i18n, onRetry) {
  const msg = state.messageState;
  if (!msg) return null;
  const displayText = msg.key ? i18n.t(msg.key) : msg.rawText;
  return {
    text: displayText,
    tone: msg.tone || "",
    retry: Boolean(msg.retry),
    retryLabel: i18n.t("Thử lại"),
    onRetry,
  };
}

export function buildCompareViewProps(data, state, previewState, i18n, labels, handlers) {
  if (!data) return null;
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const totalCount = Number(data.total_count || 0);
  const translatedCount = Number(data.translated_count || 0);
  const staleCount = Number(data.stale_count || 0);
  const sourceMode = String(data.source_mode || "empty");
  const translationState = String(data.translation_state || "none");
  const note = buildStatusNote(data, state, i18n);
  const isEmpty = sourceMode === "empty" || totalCount === 0 || rows.length === 0;

  if (isEmpty) {
    return {
      projectId: String(data.project_id || ""),
      chapterId: String(data.chapter_id || ""),
      runNumber: String(data.active_run_number || ""),
      sourceMode,
      translationState,
      currentPage: state.currentPage,
      totalPages: state.totalPages,
      note,
      isEmpty: true,
      emptyText: i18n.t("Chương chưa có nội dung văn bản."),
      rows: [],
      labels,
      handlers,
    };
  }

  const startNum = Number(data.offset || 0) + 1;
  const endNum = startNum + rows.length - 1;
  const metaParts = [
    i18n.t("Đoạn {start}–{end} / {total}", {
      start: i18n.uiNumber(startNum),
      end: i18n.uiNumber(endNum),
      total: i18n.uiNumber(totalCount),
    }),
  ];
  if (sourceMode === "spans") {
    metaParts.push(
      i18n.t("Đã dịch {translated}/{total}", {
        translated: i18n.uiNumber(translatedCount),
        total: i18n.uiNumber(totalCount),
      }),
    );
    if (staleCount > 0) {
      metaParts.push(i18n.t("{count} cần dịch lại", { count: staleCount }));
    }
  }

  const srcLang = i18n.safeLang(data.source_language, "");
  const tgtLang = i18n.safeLang(data.target_language, "vi");
  const rowModels = rows.map((row) => buildRowViewModel(row, srcLang, tgtLang, data, state, previewState, i18n));

  const pagerStatusText = state.totalPages > 1
    ? i18n.t("Trang {page} / {totalPages} ({start}–{end} / {total})", {
      page: i18n.uiNumber(state.currentPage + 1),
      totalPages: i18n.uiNumber(state.totalPages),
      start: i18n.uiNumber(startNum),
      end: i18n.uiNumber(endNum),
      total: i18n.uiNumber(totalCount),
    })
    : "";

  return {
    projectId: String(data.project_id || ""),
    chapterId: String(data.chapter_id || ""),
    runNumber: String(data.active_run_number || ""),
    sourceMode,
    translationState,
    currentPage: state.currentPage,
    totalPages: state.totalPages,
    note,
    isEmpty: false,
    emptyText: "",
    sourceColTitle: i18n.t("Bản gốc"),
    sourceLangLabel: i18n.formatCompareLanguageLabel(data.source_language, data.source_language_label),
    targetColTitle: isOriginalModePayload(data, state.editionMode) ? i18n.t("Bản đọc") : i18n.t("Bản dịch"),
    targetLangLabel: i18n.formatCompareLanguageLabel(
      data.target_language || state.editionLanguage || "vi",
      data.target_language_label,
    ),
    metaText: metaParts.join(" · "),
    listAriaLabel: i18n.t("Danh sách đoạn đối chiếu bản gốc và bản dịch"),
    rows: rowModels,
    pagerAriaLabel: i18n.t("Phân trang đối chiếu bản dịch"),
    prevLabel: i18n.t("Trang trước"),
    nextLabel: i18n.t("Trang sau"),
    pagerStatusText,
    labels,
    handlers,
  };
}

export function createTranslationStore() {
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
    editingSpanId: null,
    editingDraft: "",
    savingSpanId: null,
    rowErrors: new Map(),
    localeVersion: 0,
  };

  const listeners = new Set();
  let version = 0;
  let snapshot = { version, localeVersion: 0 };

  function bumpSnapshot() {
    version += 1;
    snapshot = { version, localeVersion: state.localeVersion };
    return snapshot;
  }

  function notify() {
    bumpSnapshot();
    for (const listener of Array.from(listeners)) {
      listener();
    }
  }

  function subscribe(listener) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  function getSnapshot() {
    return snapshot;
  }

  function getPublicState() {
    return {
      active: state.active,
      projectId: state.projectId,
      chapterId: state.chapterId,
      runNumber: state.runNumber,
      currentPage: state.currentPage,
      totalPages: state.totalPages,
      hasLoaded: state.hasLoaded,
      loading: state.loading,
      readerRevision: state.readerRevision,
    };
  }

  function clearListeners() {
    listeners.clear();
  }

  return {
    state,
    subscribe,
    getSnapshot,
    bumpSnapshot,
    notify,
    getPublicState,
    clearListeners,
  };
}
