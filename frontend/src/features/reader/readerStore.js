import { DEFAULT_CARD_HEIGHT, cachePageLRU } from "./windowing.js";
import {
  getSentenceGeneratedCandidate,
  isOriginalModeValue,
  isSentenceEdited,
  isSentenceNeedsReview,
} from "./sentenceHelpers.js";

export function getDetailEditionLanguage(detail) {
  return detail && detail.edition && typeof detail.edition.language === "string"
    ? detail.edition.language.trim().toLowerCase()
    : "";
}

export function getDetailEditionMode(detail) {
  return detail && detail.edition && typeof detail.edition.mode === "string"
    ? detail.edition.mode.trim().toLowerCase()
    : "";
}

export function isCardEditable(card, editionLanguage) {
  if (!card || card.span_id === null || card.span_id === undefined) return false;
  if (card.editable === false) return false;
  return Boolean(
    editionLanguage ||
    card.editable === true ||
    isSentenceNeedsReview(card) ||
    isSentenceEdited(card),
  );
}

export function createCardLabelsGetter(i18n) {
  let cachedLocale = "";
  let cachedLabels = null;

  function clearCache() {
    cachedLocale = "";
    cachedLabels = null;
  }

  function getCardLabels() {
    const loc = i18n.uiLocale();
    if (cachedLabels && cachedLocale === loc) {
      return cachedLabels;
    }
    cachedLocale = loc;
    cachedLabels = {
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

  return { getCardLabels, clearCache };
}

export function buildCardViewModel(card, state, previewState, i18n) {
  const spanId = card.span_id;
  const hasSpanId = spanId !== null && spanId !== undefined;
  const hasCue = state.timingAvailable && state.cuesBySpanId.has(spanId);
  const isEditing = hasSpanId && state.editingSpanId === spanId;
  const isSaving = hasSpanId && state.savingSpanId === spanId;
  const needsReview = isSentenceNeedsReview(card);
  const edited = isSentenceEdited(card);
  const editable = isCardEditable(card, state.editionLanguage);
  const candidate = needsReview && !isEditing ? getSentenceGeneratedCandidate(card) : "";
  const isPreviewing = hasSpanId && previewState.previewSpanId === spanId && previewState.previewStatus !== "idle";
  const cardError = hasSpanId ? (state.cardErrors.get(spanId) || "") : "";
  const textLang = (card && card.language) || state.editionLanguage || "";

  return {
    key: hasSpanId ? `span:${spanId}` : `ord:${card.ordinal}`,
    card,
    spanId,
    ordinal: card.ordinal,
    isActiveCue: state.activeSpanId !== null && spanId === state.activeSpanId,
    playAriaLabel: i18n.t("Phát câu {index}", { index: i18n.uiNumber(card.ordinal + 1) }),
    playDisabled: !hasCue && !state.audioAvailable,
    playTitle: hasCue
      ? i18n.t("Phát đúng đoạn này")
      : (state.audioAvailable ? i18n.t("Phát âm thanh chương") : i18n.t("Chưa có âm thanh cho chương này")),
    speakerText: i18n.formatCardSpeakerText(card),
    textLang,
    isEditing,
    editingDraft: isEditing ? state.editingDraft : "",
    isSaving,
    needsReview,
    edited,
    editable,
    audioRebuild: Boolean(card.audio_stale || card.must_rebuild || card.needs_rebuild),
    candidate,
    candidateLabel: candidate ? i18n.t("Bản dịch mới: {text}", { text: candidate }) : "",
    isPreviewing,
    previewStatus: isPreviewing ? previewState.previewStatus : "idle",
    cardError,
  };
}

export function buildMountedPagesModels(state, previewState, i18n) {
  if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
    return [];
  }
  const pages = [];
  for (const pageIdx of state.mountedPages) {
    const entry = cachePageLRU(state.pages, pageIdx, undefined, state.mountedPages, state.mountedPages);
    if (!entry || !Array.isArray(entry.cards)) continue;
    pages.push({
      pageIndex: pageIdx,
      cards: entry.cards.map((card) => buildCardViewModel(card, state, previewState, i18n)),
    });
  }
  return pages;
}

export function buildBlockerProps(state, i18n, callbacks, useSakugaHost) {
  const chapter = state.chapter;
  const blocker = chapter && chapter.blocker;
  if (!blocker || blocker.code !== "dialogue_narrator_speaker") {
    return null;
  }
  const projectId = state.projectId;
  const chapterId = chapter.id;
  return {
    message: i18n.formatBlockerMessage(blocker),
    actionLabel: i18n.t("Sửa người nói chương này"),
    useSakugaHost,
    onRepair: () => {
      if (typeof callbacks.onRepairSpeakers === "function" && projectId && chapter) {
        callbacks.onRepairSpeakers(projectId, chapterId);
      }
    },
  };
}

export function buildEmptyViewProps(state, i18n, callbacks, useSakugaHost) {
  const emptyView = state.emptyView;
  if (!emptyView) return null;

  if (emptyView.kind === "library") {
    const maxUploadMb = emptyView.maxUploadMb ?? 100;
    return {
      title: i18n.t("Bắt đầu dự án sách nói đầu tiên"),
      copy: i18n.t(
        "Bấm nút + Tạo ở cột trái để nhập tệp .epub hoặc .pdf có lớp văn bản (tối đa {maxUploadMb} MB). Tệp được xử lý cục bộ và không tự động gửi tới AI.",
        { maxUploadMb: i18n.uiNumber(maxUploadMb) },
      ),
      actionLabel: i18n.t("+ Tạo dự án mới"),
      useSakugaHost,
      onAction: () => {
        if (typeof callbacks.onOpenCreate === "function") callbacks.onOpenCreate();
      },
    };
  }

  if (emptyView.kind === "no_chapter") {
    return {
      title: i18n.t("Chưa chọn chương"),
      copy: i18n.t("Chọn một chương ở cột bên trái để xem kịch bản bản dịch và nghe âm thanh."),
      actionLabel: "",
      useSakugaHost,
      onAction: null,
    };
  }

  if (emptyView.kind === "untranslated") {
    if (isOriginalModeValue(state.editionMode)) {
      return {
        title: i18n.t("Chưa sẵn sàng kịch bản nguyên tác"),
        copy: i18n.t("Hoàn tất bước 1 (Phân tích) để chia câu và phân vai cho chương này ở chế độ đọc nguyên tác."),
        actionLabel: i18n.t("Tạo sách nói"),
        useSakugaHost,
        onAction: () => {
          if (typeof callbacks.onRunContinue === "function") callbacks.onRunContinue();
        },
      };
    }
    const isPartial = state.translationState === "partial";
    const copy = isPartial
      ? i18n.t(
        "Đã dịch {translated}/{total} đoạn — hoàn tất bước 2 (Dịch) để xem đầy đủ bản dịch của chương này.",
        { translated: i18n.uiNumber(state.translatedCount), total: i18n.uiNumber(state.totalCount) },
      )
      : i18n.t("Chưa có bản dịch cho chương này. Khung đọc chỉ hiển thị sau khi hoàn tất bước 2 (Dịch) để không trộn nguyên văn thô.");
    return {
      title: isPartial ? i18n.t("Bản dịch chương chưa hoàn tất") : i18n.t("Chưa có bản dịch cho chương này"),
      copy,
      actionLabel: i18n.t("Tạo sách nói"),
      useSakugaHost,
      onAction: () => {
        if (typeof callbacks.onRunContinue === "function") callbacks.onRunContinue();
      },
    };
  }

  if (emptyView.kind === "error") {
    return {
      title: i18n.t("Không tải được bản dịch chương"),
      copy: emptyView.message || i18n.t("Đã xảy ra lỗi khi đọc kịch bản chương."),
      actionLabel: "",
      useSakugaHost,
      onAction: null,
    };
  }

  return null;
}

export function createReaderStore() {
  const state = {
    projectId: null,
    chapterId: null,
    chapter: null,
    detail: null,
    editionLanguage: "",
    editionMode: "",
    readerRevision: "",
    translationState: "none",
    translatedCount: 0,
    totalCount: 0,
    totalPages: 0,
    pages: new Map(), // LRU-bounded pageIndex -> { cards: [], count: number }
    pageHeights: new Map(), // pageIndex -> measured DOM height (px)
    avgCardHeight: DEFAULT_CARD_HEIGHT,
    lastMeasureWidth: 0,
    mountedPages: [], // sorted contiguous list of mounted page indices (max 3)
    inFlightPages: new Map(), // pageIndex -> Promise<entry|null>
    abortController: null,
    loadSeq: 0,
    windowSeq: 0,
    cueSeq: 0,
    reloadingRevision: false,
    activeSpanId: null,
    timingAvailable: false,
    audioAvailable: false,
    cuesBySpanId: new Map(),
    scrollScheduled: false,
    scrollRafId: null,
    scrollFollowupCount: 0,
    resizeObserver: null,
    resizeScheduled: false,
    resizeRafId: null,
    emptyView: null,
    editingSpanId: null,
    editingDraft: "",
    savingSpanId: null,
    cardErrors: new Map(),
    localeVersion: 0,
    spacerTopPx: 0,
    spacerBottomPx: 0,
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
      projectId: state.projectId,
      chapterId: state.chapterId,
      translationState: state.translationState,
      totalCount: state.totalCount,
      totalPages: state.totalPages,
      mountedPages: state.mountedPages.slice(),
      cachedPagesCount: state.pages.size,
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
