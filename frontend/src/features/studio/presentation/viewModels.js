import {
  DEFAULT_EDITION_LANGUAGE_OPTIONS,
  DEFAULT_PHASE_PANELS,
  DEFAULT_PHASE_TABS,
  DEFAULT_WORKSPACE_SNAPSHOT,
  PHASE_ORDER,
} from "./store.js";

const EMPTY_ARRAY = Object.freeze([]);
const EMPTY_DATASET = Object.freeze({});
const DEFAULT_SOURCE_PRESET_CODES = new Set(["vi", "en", "zh", "ja", "ko"]);

function identityTranslator(source, params) {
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

function resolveHelpers(helpers = {}) {
  const t = typeof helpers.t === "function" ? helpers.t : identityTranslator;
  const uiNumber =
    typeof helpers.uiNumber === "function"
      ? helpers.uiNumber
      : (v) => String(v ?? "");
  const formatDurationMs =
    typeof helpers.formatDurationMs === "function" ? helpers.formatDurationMs : () => "";
  const formatWordCount =
    typeof helpers.formatWordCount === "function" ? helpers.formatWordCount : () => "";
  const shortProjectCode =
    typeof helpers.shortProjectCode === "function"
      ? helpers.shortProjectCode
      : (title) => String(title || "BOOK");
  const describeScope =
    typeof helpers.describeScope === "function" ? helpers.describeScope : () => "";
  const formatTimeShort =
    typeof helpers.formatTimeShort === "function" ? helpers.formatTimeShort : () => "";
  const labels = helpers.labels || {};
  return {
    t,
    uiNumber,
    formatDurationMs,
    formatWordCount,
    shortProjectCode,
    describeScope,
    formatTimeShort,
    labels,
  };
}

export function deriveReadinessViewModel(status, helpers = {}) {
  if (!status || !status.readiness) {
    return DEFAULT_WORKSPACE_SNAPSHOT.readiness;
  }
  const { t, uiNumber } = resolveHelpers(helpers);
  const r = status.readiness;
  const stateCls = !r.all_configured
    ? "state-missing"
    : r.all_verified
      ? "state-verified"
      : "state-configured";
  const uploadHintText = status.max_upload_mb
    ? t("Hỗ trợ .epub và .pdf có lớp văn bản (tối đa {mb} MB).", {
        mb: uiNumber(status.max_upload_mb),
      })
    : "";
  return Object.freeze({
    dotClass: `status-dot rail-status-dot ${stateCls}`,
    mobileDotClass: `status-dot ${stateCls}`,
    uploadHintText,
  });
}

export function deriveDrawersViewModel(activeDrawer) {
  const normalized =
    activeDrawer === "library" || activeDrawer === "output" ? activeDrawer : null;
  const isLib = normalized === "library";
  const isOut = normalized === "output";
  const hasDrawer = isLib || isOut;
  return Object.freeze({
    activeDrawer: normalized,
    backdropHidden: !hasDrawer,
    libraryOpen: isLib,
    outputOpen: isOut,
    railExpanded: isLib ? "true" : "false",
    outputExpanded: isOut ? "true" : "false",
    backgroundInert: hasDrawer,
    libraryInert: isOut,
    outputInert: isLib,
  });
}

export function deriveProjectRailViewModel(
  {
    projects = [],
    selectedProjectId = null,
    pendingProjectId = null,
    projectDetail = null,
    handlers = {},
  } = {},
  helpers = {},
) {
  const { t, shortProjectCode } = resolveHelpers(helpers);
  const committedProjectId = projectDetail
    ? projectDetail.id
    : pendingProjectId
      ? null
      : selectedProjectId;
  const pendingId =
    pendingProjectId && pendingProjectId !== committedProjectId
      ? pendingProjectId
      : null;

  const list = Array.isArray(projects) ? projects : [];
  const items = Object.freeze(
    list.map((item) => {
      const displayTitle = item.title || item.id;
      const isSelected = item.id === committedProjectId;
      const isPending = item.id === pendingId;
      return Object.freeze({
        id: item.id,
        displayTitle,
        code: shortProjectCode(displayTitle),
        titleAttr: isSelected
          ? t("{title} — Đang mở (bấm để tải lại)", { title: displayTitle })
          : displayTitle,
        isSelected,
        isPending,
        jobActive: Boolean(item.job_active),
      });
    }),
  );

  return Object.freeze({
    items,
    handlers: Object.freeze({
      onSelectProject: handlers.onSelectProject || null,
      bindContextTriggers: handlers.bindContextTriggers || null,
      resolveContextTarget: handlers.resolveContextTarget || null,
      onFocusNode: handlers.onFocusNode || null,
    }),
  });
}

export function deriveChapterListViewModel(
  {
    detail = null,
    activeChapter = null,
    revealedChapterActionKey = "",
    buildChapterScopeKey,
    buildChapterInclusionDescriptor,
    formatChapterMeta,
    handlers = {},
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      chapters: EMPTY_ARRAY,
      chapterHandlers: Object.freeze({
        onActivateChapter: handlers.onActivateChapter || null,
        onToggleInclusion: handlers.onToggleInclusion || null,
        onFocusNode: handlers.onFocusNode || null,
      }),
    });
  }

  const chapters = Array.isArray(detail.chapters) ? detail.chapters : [];
  const activeId = activeChapter ? activeChapter.id : null;
  const excludedBadgeText = t("Đã bỏ qua");

  const items = Object.freeze(
    chapters.map((ch) => {
      const scopeKey =
        typeof buildChapterScopeKey === "function"
          ? buildChapterScopeKey(detail, ch.id)
          : `${detail.id}|1|all|${ch.id}`;
      const isCurrent = activeId !== null && ch.id === activeId;
      const isExcluded = ch.included === false;
      const showInclusionBar = Boolean(
        isCurrent && (isExcluded || revealedChapterActionKey === scopeKey),
      );
      const inclusion =
        typeof buildChapterInclusionDescriptor === "function"
          ? buildChapterInclusionDescriptor(detail, ch)
          : Object.freeze({});
      const metaText =
        typeof formatChapterMeta === "function" ? formatChapterMeta(ch) : "";

      return Object.freeze({
        id: ch.id,
        scopeKey,
        isCurrent,
        isExcluded,
        numText: t("Chương {index}", { index: ch.index }),
        excludedBadgeText,
        blockerTitle: ch.blocker ? ch.blocker.message || t("Cần kiểm tra") : null,
        title: ch.title,
        metaText,
        showInclusionBar,
        inclusion: Object.freeze({ ...inclusion }),
      });
    }),
  );

  return Object.freeze({
    chapters: items,
    chapterHandlers: Object.freeze({
      onActivateChapter: handlers.onActivateChapter || null,
      onToggleInclusion: handlers.onToggleInclusion || null,
      onFocusNode: handlers.onFocusNode || null,
    }),
  });
}

export function deriveVolumeAndChaptersViewModel(
  {
    detail = null,
    activeChapter = null,
    busyUpload = false,
    revealedChapterActionKey = "",
    parsePositiveVolumeId,
    buildChapterScopeKey,
    buildChapterInclusionDescriptor,
    formatChapterMeta,
    handlers = {},
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      appendDisabled: true,
      volumeOptions: EMPTY_ARRAY,
      volumeValue: "",
      volumeDisabled: true,
      chapterListEmptyHidden: false,
      chapterListEmptyText: t("Chọn hoặc tạo dự án để xem danh sách chương."),
      chapters: EMPTY_ARRAY,
      chapterHandlers: Object.freeze({
        onActivateChapter: handlers.onActivateChapter || null,
        onToggleInclusion: handlers.onToggleInclusion || null,
        onFocusNode: handlers.onFocusNode || null,
      }),
    });
  }

  const jobActive = Boolean(detail.job && detail.job.active);
  const volumes = Array.isArray(detail.volumes) ? detail.volumes : [];
  const volumeOptions = Object.freeze(
    volumes.map((vol) =>
      Object.freeze({
        value: String(vol.id),
        label:
          volumes.length === 1
            ? t("Tập {id}", { id: vol.id })
            : t("Tập {id}: {title}", { id: vol.id, title: vol.title }),
      }),
    ),
  );
  const selectedVolId =
    typeof parsePositiveVolumeId === "function"
      ? parsePositiveVolumeId(detail.selected_volume_id)
      : null;
  const hasSelectedVol =
    selectedVolId !== null && volumes.some((v) => v && v.id === selectedVolId);
  const volumeValue = hasSelectedVol
    ? String(selectedVolId)
    : detail.selected_volume_id === null && volumes.length === 1 && volumes[0]
      ? String(volumes[0].id)
      : "";

  const chapters = Array.isArray(detail.chapters) ? detail.chapters : [];
  const chapterListEmptyHidden = chapters.length > 0;
  const chapterListEmptyText =
    chapters.length === 0
      ? t("Chưa có chương nào trong phạm vi này.")
      : t("Chọn hoặc tạo dự án để xem danh sách chương.");

  const listSlice = deriveChapterListViewModel(
    {
      detail,
      activeChapter,
      revealedChapterActionKey,
      buildChapterScopeKey,
      buildChapterInclusionDescriptor,
      formatChapterMeta,
      handlers,
    },
    helpers,
  );

  return Object.freeze({
    appendDisabled: Boolean(jobActive || busyUpload),
    volumeOptions,
    volumeValue,
    volumeDisabled: Boolean(jobActive || volumes.length === 0),
    chapterListEmptyHidden,
    chapterListEmptyText,
    chapters: listSlice.chapters,
    chapterHandlers: listSlice.chapterHandlers,
  });
}

export function deriveRunsPickerViewModel(
  { detail = null, runsPayload = null, busyUpload = false } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  const runs = runsPayload && Array.isArray(runsPayload.runs) ? runsPayload.runs : [];
  if (!detail || runs.length <= 1) {
    return Object.freeze({
      runPickerHidden: true,
      runOptions: EMPTY_ARRAY,
      runValue: "",
      runDisabled: false,
    });
  }
  const runOptions = Object.freeze(
    runs.map((r) => {
      const tags = [];
      if (r.main) tags.push(t("chính"));
      if (r.active) tags.push(t("đang mở"));
      return Object.freeze({
        value: String(r.number),
        label: tags.length
          ? t("Bản #{number} ({tags})", { number: r.number, tags: tags.join(", ") })
          : t("Bản #{number}", { number: r.number }),
      });
    }),
  );
  return Object.freeze({
    runPickerHidden: false,
    runOptions,
    runValue: String(runsPayload.active_run_number || detail.active_run_number || 1),
    runDisabled: Boolean((detail.job && detail.job.active) || busyUpload),
  });
}

export function deriveReaderTitle(detail, chapter, helpers = {}) {
  if (!detail) return "Story Audiobook";
  const { t } = resolveHelpers(helpers);
  if (chapter) {
    return t("{project} - Tập {volume} Chương {chapter}", {
      project: detail.title,
      volume: chapter.volume_id,
      chapter: chapter.index,
    });
  }
  return detail.title || "Story Audiobook";
}

export function deriveReaderSubtitleViewModel(
  {
    detail = null,
    chapter = null,
    revealedChapterActionKey = "",
    buildChapterScopeKey,
    onToggleChapterInclusionBar = null,
  } = {},
  helpers = {},
) {
  const { t, formatDurationMs, describeScope } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      subtitlePublished: true,
      subtitle: Object.freeze({
        hasChapter: false,
        text: t("Nhập tệp EPUB hoặc PDF cục bộ để bắt đầu."),
        durationText: "",
        projectId: "",
        chapterId: "",
        chapterText: "",
        titleAttr: "",
        expanded: false,
      }),
      onToggleChapterInclusionBar: null,
    });
  }
  if (!chapter) {
    return Object.freeze({
      subtitlePublished: true,
      subtitle: Object.freeze({
        hasChapter: false,
        text: describeScope(detail, detail.selected_volume_id),
        durationText: "",
        projectId: "",
        chapterId: "",
        chapterText: "",
        titleAttr: "",
        expanded: false,
      }),
      onToggleChapterInclusionBar: null,
    });
  }
  const dur = formatDurationMs(chapter.duration_ms);
  const chapterText = t("Chương {index}: {title}", {
    index: chapter.index,
    title: chapter.title,
  });
  const key =
    typeof buildChapterScopeKey === "function"
      ? buildChapterScopeKey(detail, chapter.id)
      : "";
  const expanded = Boolean(
    chapter.included === false || (key && revealedChapterActionKey === key),
  );
  return Object.freeze({
    subtitlePublished: true,
    subtitle: Object.freeze({
      hasChapter: true,
      text: "",
      durationText: dur || "",
      projectId: detail.id,
      chapterId: chapter.id,
      chapterText,
      titleAttr: t("Bấm để hiện tùy chọn bỏ qua hoặc đưa chương vào lại"),
      expanded,
    }),
    onToggleChapterInclusionBar,
  });
}

export function deriveReaderChapterInclusionViewModel(
  {
    detail = null,
    chapter = null,
    revealedChapterActionKey = "",
    buildChapterScopeKey,
    buildChapterInclusionDescriptor,
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail || !chapter) {
    return Object.freeze({
      hidden: true,
      excludedPillHidden: true,
      excludedPillText: t("Đã bỏ qua"),
      isRestore: false,
      label: t("Bỏ qua chương"),
      disabled: false,
      ariaLabel: undefined,
      title: undefined,
      dataset: EMPTY_DATASET,
    });
  }

  const key =
    typeof buildChapterScopeKey === "function"
      ? buildChapterScopeKey(detail, chapter.id)
      : "";
  const isExcluded = chapter.included === false;
  const isVisible = Boolean(isExcluded || (key && revealedChapterActionKey === key));
  const desc =
    isVisible && typeof buildChapterInclusionDescriptor === "function"
      ? buildChapterInclusionDescriptor(detail, chapter)
      : null;

  return Object.freeze({
    hidden: !isVisible,
    excludedPillHidden: !isExcluded,
    excludedPillText: t("Đã bỏ qua"),
    isRestore: Boolean(desc ? desc.isExcluded : isExcluded),
    label: desc ? desc.label : t("Bỏ qua chương"),
    disabled: Boolean(desc && desc.disabled),
    ariaLabel: desc ? desc.ariaLabel : undefined,
    title: desc ? desc.title : undefined,
    dataset: desc
      ? Object.freeze({
          projectId: desc.projectId,
          chapterId: desc.chapterId,
          runNumber: desc.runNumber,
          volumeId: desc.volumeId,
          scopeVolumeId: desc.scopeVolumeId,
          nextIncludedStr: desc.nextIncludedStr,
          chapterTitle: desc.chapterTitle,
        })
      : EMPTY_DATASET,
  });
}

export function deriveEditionSourceControlsViewModel(
  {
    detail = null,
    edition = null,
    editionBusy = false,
    busyUpload = false,
    prevSourceBar = DEFAULT_WORKSPACE_SNAPSHOT.edition.sourceBar,
    draftSelectValue,
    draftCustomValue,
    isValidSourceBcp47,
  } = {},
  helpers = {},
) {
  if (!detail || !edition) return prevSourceBar;
  const { t } = resolveHelpers(helpers);
  const jobActive = Boolean(detail.job && detail.job.active);
  const controlsDisabled = Boolean(jobActive || editionBusy || busyUpload);
  const rawSrc = typeof edition.source_language === "string" ? edition.source_language.trim() : "";
  const isUnknownSrc =
    !rawSrc || rawSrc.toLowerCase() === "unknown" || rawSrc.toLowerCase() === "und";
  const confirmed = edition.source_confirmed !== false && !isUnknownSrc;

  const selVal = String(
    draftSelectValue !== undefined ? draftSelectValue : prevSourceBar.selectValue || "",
  ).trim();
  const customVal = String(
    draftCustomValue !== undefined ? draftCustomValue : prevSourceBar.customInputValue || "",
  ).trim();
  const isCustom = selVal === "other";
  const validFn =
    typeof isValidSourceBcp47 === "function"
      ? isValidSourceBcp47
      : (raw) => Boolean(String(raw || "").trim());
  const resolvedCode = !selVal
    ? ""
    : isCustom
      ? validFn(customVal)
        ? customVal
        : ""
      : validFn(selVal)
        ? selVal
        : "";
  const sameConfirmed = Boolean(
    confirmed && resolvedCode && resolvedCode.toLowerCase() === rawSrc.toLowerCase(),
  );

  return Object.freeze({
    ...prevSourceBar,
    selectValue: selVal,
    selectDisabled: controlsDisabled,
    customInputHidden: !isCustom,
    customInputDisabled: controlsDisabled,
    customInputValue: customVal,
    confirmText: confirmed ? t("Cập nhật ngôn ngữ gốc") : t("Xác nhận ngôn ngữ gốc"),
    confirmDisabled: Boolean(controlsDisabled || !resolvedCode || sameConfirmed),
  });
}

export function deriveEditionBarViewModel(
  {
    detail = null,
    edition = null,
    editionBusy = false,
    busyUpload = false,
    editionSourceEditorOpen = false,
    prevSourceBar = DEFAULT_WORKSPACE_SNAPSHOT.edition.sourceBar,
    draftSelectValue,
    draftCustomValue,
    forceResetSourceDraft = false,
    getEditionLanguage,
    getEditionLanguageLabel,
    getSourceLanguageLabel,
    isOriginalReadingEdition,
    evaluateEditionRights,
    detailNeedsRebuild,
    isValidSourceBcp47,
    sourcePresetCodes = DEFAULT_SOURCE_PRESET_CODES,
    supertonicLicenseUrl = "",
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail || !edition) {
    return Object.freeze({
      ...DEFAULT_WORKSPACE_SNAPSHOT.edition,
      hidden: true,
      sourceBar: Object.freeze({
        ...prevSourceBar,
        hidden: true,
        serverSource: "",
      }),
      rightsNote: Object.freeze({
        hidden: true,
        className: "edition-rights-note",
        noteText: "",
        disclosureText: "",
        licenseUrl: "",
        licenseLabel: "",
      }),
    });
  }

  const jobActive = Boolean(detail.job && detail.job.active);
  const controlsDisabled = Boolean(jobActive || editionBusy || busyUpload);
  const activeLang =
    (typeof getEditionLanguage === "function" ? getEditionLanguage(detail) : edition.language) ||
    "vi";
  const activeLangLabel =
    typeof getEditionLanguageLabel === "function"
      ? getEditionLanguageLabel(activeLang, edition.language_label || "")
      : activeLang;

  const rawAvail =
    Array.isArray(edition.available_languages) && edition.available_languages.length > 0
      ? edition.available_languages
      : ["vi", "en", "zh"];
  const entries = [];
  const seen = new Set();
  for (const item of rawAvail) {
    const code =
      typeof item === "string"
        ? item.trim().toLowerCase()
        : item && typeof item.code === "string"
          ? item.code.trim().toLowerCase()
          : item && typeof item.language === "string"
            ? item.language.trim().toLowerCase()
            : "";
    if (!code || seen.has(code)) continue;
    seen.add(code);
    const explicitLabel =
      item && typeof item === "object" && typeof item.label === "string"
        ? item.label.trim()
        : "";
    const label =
      typeof getEditionLanguageLabel === "function"
        ? getEditionLanguageLabel(code, explicitLabel)
        : explicitLabel || code;
    entries.push(Object.freeze({ value: code, label }));
  }
  if (!seen.has(activeLang)) {
    entries.unshift(Object.freeze({ value: activeLang, label: activeLangLabel }));
  }
  const languageOptions =
    entries.length > 0 ? Object.freeze(entries) : DEFAULT_EDITION_LANGUAGE_OPTIONS;

  const purpose =
    String(edition.purpose || "personal").trim().toLowerCase() === "commercial"
      ? "commercial"
      : "personal";

  const originalMode =
    typeof isOriginalReadingEdition === "function"
      ? Boolean(isOriginalReadingEdition(edition))
      : false;
  const modeBadge = Object.freeze({
    hidden: false,
    text: originalMode
      ? t("Đọc nguyên tác")
      : t("Dịch sang {language}", { language: activeLangLabel }),
    title: originalMode
      ? t("Giữ nguyên chính tả và chữ viết gốc; bỏ qua bước dịch.")
      : t("Mặc định dịch sang tiếng Anh Mỹ hoặc Quan thoại chữ giản thể."),
    className: `edition-chip is-mode ${originalMode ? "is-original" : "is-translate"}`,
  });

  const rights =
    typeof evaluateEditionRights === "function"
      ? evaluateEditionRights(edition)
      : { purpose: "personal", status: "personal", pillText: t("Cá nhân"), tone: "personal", noteText: "", supertonicDisclosure: false };

  const showRightsPill = rights.purpose === "commercial";
  const rightsPill = Object.freeze({
    hidden: !showRightsPill,
    text: showRightsPill ? rights.pillText : "",
    className: `edition-chip is-rights is-${rights.tone}`,
    rightsState: rights.status,
  });

  const showNote = Boolean(rights.noteText || rights.supertonicDisclosure);
  const rightsNote = Object.freeze({
    hidden: !showNote,
    className: `edition-rights-note is-${rights.tone}`,
    noteText: showNote ? rights.noteText || "" : "",
    disclosureText:
      showNote && rights.supertonicDisclosure
        ? t(
            "Lưu ý Supertonic 3 (chỉ tiếng Anh · chỉ giọng mẫu đăng ký, không áp dụng cho mọi tệp thủ công hay Quan thoại): nhà phát hành phải công bố rõ bản đọc do máy tạo (OpenRAIL mục (e)).",
          )
        : "",
    licenseUrl: showNote && rights.supertonicDisclosure ? supertonicLicenseUrl : "",
    licenseLabel: showNote && rights.supertonicDisclosure ? t("Giấy phép OpenRAIL") : "",
  });

  const needsRebuild =
    typeof detailNeedsRebuild === "function" ? Boolean(detailNeedsRebuild(detail)) : false;
  const rebuildPill = Object.freeze({
    hidden: !needsRebuild,
    text: t("Cần tạo lại"),
  });

  const rawSrc =
    typeof edition.source_language === "string" ? edition.source_language.trim() : "";
  const isUnknownSrc =
    !rawSrc || rawSrc.toLowerCase() === "unknown" || rawSrc.toLowerCase() === "und";
  const confirmed =
    edition.source_confirmation_required !== true &&
    edition.source_confirmed !== false &&
    !isUnknownSrc;
  const controlsVisible = !confirmed || Boolean(editionSourceEditorOpen);

  const lowerSrc = rawSrc.toLowerCase();
  const serverSelectVal = isUnknownSrc
    ? ""
    : sourcePresetCodes.has(lowerSrc)
      ? lowerSrc
      : "other";
  const serverCustomVal = serverSelectVal === "other" ? rawSrc : "";
  const serverChanged =
    Boolean(forceResetSourceDraft) || prevSourceBar.serverSource !== rawSrc || prevSourceBar.hidden;

  const effectiveSelectVal = serverChanged
    ? serverSelectVal
    : draftSelectValue !== undefined
      ? String(draftSelectValue).trim()
      : prevSourceBar.selectValue;
  const effectiveCustomVal = serverChanged
    ? serverCustomVal
    : draftCustomValue !== undefined
      ? String(draftCustomValue)
      : prevSourceBar.customInputValue;

  const sourceLangLabel =
    typeof getSourceLanguageLabel === "function"
      ? getSourceLanguageLabel(rawSrc, edition.source_language_label || "")
      : rawSrc;

  const baseSourceBar = {
    hidden: false,
    className: `edition-source-row ${confirmed ? "is-confirmed" : "is-unconfirmed"}${controlsVisible ? " is-editing" : ""}`,
    statusText: confirmed
      ? t("Ngôn ngữ gốc của tập: {language}", { language: sourceLangLabel })
      : t("Chưa rõ ngôn ngữ gốc của tập này. Chọn và xác nhận trước khi chạy."),
    editToggleHidden: !confirmed,
    editToggleDisabled: controlsDisabled,
    editToggleText: editionSourceEditorOpen ? t("Đóng") : t("Đổi"),
    editToggleExpanded: String(Boolean(editionSourceEditorOpen)),
    editToggleAriaLabel: editionSourceEditorOpen
      ? t("Đóng tùy chọn ngôn ngữ gốc")
      : t("Đổi ngôn ngữ gốc của tập"),
    controlsHidden: !controlsVisible,
    selectValue: effectiveSelectVal,
    selectDisabled: controlsDisabled,
    serverSource: rawSrc,
    serverSourceVersion: serverChanged
      ? (prevSourceBar.serverSourceVersion || 0) + 1
      : prevSourceBar.serverSourceVersion || 0,
    customInputHidden: effectiveSelectVal !== "other",
    customInputDisabled: controlsDisabled,
    customInputValue: effectiveCustomVal,
    confirmVariant: confirmed ? "secondary" : "primary",
    confirmText: confirmed ? t("Cập nhật ngôn ngữ gốc") : t("Xác nhận ngôn ngữ gốc"),
    confirmDisabled: false,
  };

  const sourceBar = deriveEditionSourceControlsViewModel(
    {
      detail,
      edition,
      editionBusy,
      busyUpload,
      prevSourceBar: baseSourceBar,
      draftSelectValue: effectiveSelectVal,
      draftCustomValue: effectiveCustomVal,
      isValidSourceBcp47,
    },
    helpers,
  );

  return Object.freeze({
    hidden: false,
    languageOptions,
    languageValue: activeLang,
    languageDisabled: controlsDisabled,
    purposeValue: purpose,
    purposeDisabled: controlsDisabled,
    modeBadge,
    rightsPill,
    rebuildPill,
    sourceBar,
    rightsNote,
  });
}

export function derivePhaseTabsViewModel(
  { detail = null, classifyPhaseVisualStatus, describePhaseBadge } = {},
  helpers = {},
) {
  const { t, uiNumber, labels } = resolveHelpers(helpers);
  const shortLabels = (labels && labels.PHASE_SHORT_LABELS) || {};
  const panelLabels = (labels && labels.PHASE_PANEL_LABELS) || {};
  const byId = new Map(
    (detail && Array.isArray(detail.phases) ? detail.phases : [])
      .filter((p) => p && p.id)
      .map((p) => [p.id, p]),
  );

  const tabs = Object.freeze(
    PHASE_ORDER.map((pid, idx) => {
      const phase = byId.get(pid) || null;
      const visualStatus =
        typeof classifyPhaseVisualStatus === "function"
          ? classifyPhaseVisualStatus(phase)
          : "pending";
      const badge =
        typeof describePhaseBadge === "function"
          ? describePhaseBadge(phase, visualStatus)
          : "";
      const fallbackTab = DEFAULT_PHASE_TABS[idx];
      const shortLabel = shortLabels[pid] || (fallbackTab ? fallbackTab.label : pid);
      const fullLabel = panelLabels[pid] || (phase && phase.label) || shortLabel;
      const ariaLabel = t("{label} — {badge}", { label: shortLabel, badge });
      const title = phase
        ? t("{label} — {badge} ({done}/{total})", {
            label: fullLabel,
            badge,
            done: uiNumber(phase.done_units || 0),
            total: uiNumber(phase.total_units || 0),
          })
        : shortLabel;
      return Object.freeze({
        value: pid,
        label: shortLabel,
        visualStatus,
        badge,
        ariaLabel,
        title,
      });
    }),
  );

  return Object.freeze({
    stripLabel: t("Tiến trình 5 bước"),
    tabs,
  });
}

export function derivePhasePanelsViewModel(
  {
    detail = null,
    selectedPhaseId = PHASE_ORDER[0],
    buildPhaseScopeKey,
    classifyPhaseVisualStatus,
    describePhaseBadge,
    describePhaseCounts,
    describePhaseDetailText,
    resolvePhaseRerunAction,
    onRerunPhase,
  } = {},
  helpers = {},
) {
  if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
    return DEFAULT_PHASE_PANELS;
  }
  const { labels } = resolveHelpers(helpers);
  const shortLabels = (labels && labels.PHASE_SHORT_LABELS) || {};
  const panelLabels = (labels && labels.PHASE_PANEL_LABELS) || {};
  const activeId = PHASE_ORDER.includes(selectedPhaseId) ? selectedPhaseId : PHASE_ORDER[0];
  const phase = detail.phases.find((p) => p && p.id === activeId) || null;
  const scopeKey = typeof buildPhaseScopeKey === "function" ? buildPhaseScopeKey(detail) : "";

  const panels = {};
  for (const pid of PHASE_ORDER) {
    const defaultPanel = DEFAULT_PHASE_PANELS[pid];
    const isActive = pid === activeId;
    if (!isActive) {
      panels[pid] = Object.freeze({
        phase: pid,
        hidden: true,
        ariaLabel: defaultPanel ? defaultPanel.ariaLabel : pid,
        ariaLabelledBy: undefined,
        viewProps: null,
      });
      continue;
    }

    const visualStatus =
      typeof classifyPhaseVisualStatus === "function"
        ? classifyPhaseVisualStatus(phase)
        : "pending";
    const badgeText =
      typeof describePhaseBadge === "function"
        ? describePhaseBadge(phase, visualStatus)
        : "";
    const countsText =
      phase && typeof describePhaseCounts === "function"
        ? describePhaseCounts(phase, detail)
        : "";
    const detailText =
      typeof describePhaseDetailText === "function"
        ? describePhaseDetailText(phase, detail)
        : "";
    const headingText =
      panelLabels[pid] || (phase && phase.label) || shortLabels[pid] || pid;
    const headingId = `phase-panel-heading-${pid}`;
    const rerunAction =
      typeof resolvePhaseRerunAction === "function"
        ? resolvePhaseRerunAction(phase, detail, pid, headingText)
        : null;

    panels[pid] = Object.freeze({
      phase: pid,
      hidden: false,
      ariaLabel: undefined,
      ariaLabelledBy: headingId,
      viewProps: Object.freeze({
        phaseId: pid,
        headingId,
        headingText,
        visualStatus,
        badgeText,
        countsText,
        detailText,
        rerunAction: rerunAction ? Object.freeze({ ...rerunAction }) : null,
        onRerun:
          typeof onRerunPhase === "function"
            ? (event) => onRerunPhase(pid, scopeKey, event)
            : undefined,
      }),
    });
  }

  return Object.freeze(panels);
}

export function derivePhaseProgressLabels(phaseId, helpers = {}) {
  const { t, labels } = resolveHelpers(helpers);
  const progressLabels = (labels && labels.PHASE_PROGRESS_LABELS) || {};
  const shortLabels = (labels && labels.PHASE_SHORT_LABELS) || {};
  const safeId = PHASE_ORDER.includes(phaseId) ? phaseId : PHASE_ORDER[0];
  return Object.freeze({
    progressLabel:
      progressLabels[safeId] ||
      t("Tiến độ bước {label}", { label: shortLabels[safeId] || safeId }),
    progressDoneLabel: t("Hoàn tất ✓"),
  });
}

export function deriveAudioFolderViewModel(
  { detail = null, busyUpload = false, folderOpenBusy = false } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      disabled: true,
      title: t("Chọn dự án có tệp MP3 để mở thư mục cục bộ."),
      ariaLabel: t("Mở thư mục MP3 cục bộ (chưa chọn dự án)"),
    });
  }
  const folderInfo = detail.audio_folder;
  const hasAudioFolder = folderInfo
    ? Boolean(folderInfo.available)
    : Boolean(
        (detail.merged_audio &&
          (detail.merged_audio.available || detail.merged_audio.all_scope_available)) ||
          (detail.stats &&
            (Number(detail.stats.chapter_audio_chapters || 0) > 0 ||
              Number(detail.stats.current_audio_chapters || 0) > 0)),
      );
  const mp3Count = folderInfo ? Number(folderInfo.mp3_count || 0) : 0;
  const disabled = !hasAudioFolder || Boolean(busyUpload || folderOpenBusy);
  if (hasAudioFolder) {
    const label =
      mp3Count > 0
        ? t("Mở thư mục MP3 cục bộ của dự án hiện tại ({count} tệp MP3)", {
            count: mp3Count,
          })
        : t("Mở thư mục MP3 cục bộ của dự án hiện tại");
    return Object.freeze({
      disabled,
      title: label,
      ariaLabel: label,
    });
  }
  return Object.freeze({
    disabled,
    title: t("Dự án chưa có tệp MP3 nào. Hoàn tất bước 4 (Tạo audio) để tạo MP3."),
    ariaLabel: t("Mở thư mục MP3 cục bộ (chưa có tệp MP3)"),
  });
}

export function deriveMergedActionsViewModel(
  { detail = null, mergedDesc = null, edition = null } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      containerHidden: true,
      downloadHidden: true,
      downloadHref: undefined,
      downloadAttr: undefined,
      downloadText: t("Tải tệp MP3 gộp"),
      downloadAriaLabel: undefined,
      downloadTitle: undefined,
      downloadDataset: EMPTY_DATASET,
      playHidden: true,
      playText: t("Nghe tệp MP3 gộp"),
      playDataset: EMPTY_DATASET,
    });
  }

  const isCommercialPurpose = Boolean(
    edition && String(edition.purpose || "").trim().toLowerCase() === "commercial",
  );
  const commercialExportBlocked = Boolean(
    isCommercialPurpose &&
      ((edition && edition.rights && edition.rights.export_allowed === false) ||
        (detail.merged_audio && detail.merged_audio.commercial_eligible === false)),
  );
  const showMergedDownload = Boolean(
    mergedDesc && mergedDesc.downloadUrl && !commercialExportBlocked,
  );
  const showMergedListen = Boolean(
    mergedDesc &&
      mergedDesc.streamUrl &&
      (mergedDesc.isWholeBookFallback ||
        (detail.stats && detail.stats.merged_only_chapters > 0)),
  );

  const langLabel = (mergedDesc && mergedDesc.editionLanguageLabel) || "";
  const downloadText = showMergedDownload
    ? langLabel
      ? t("Tải MP3 gộp · {language} ({scope})", {
          language: langLabel,
          scope: mergedDesc.scopeLabel,
        })
      : t("Tải MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel })
    : t("Tải tệp MP3 gộp");
  const downloadAria = showMergedDownload
    ? langLabel
      ? t("Tải tệp MP3 gộp · {language} ({scope})", {
          language: langLabel,
          scope: mergedDesc.scopeLabel,
        })
      : t("Tải tệp MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel })
    : undefined;

  const playText = showMergedListen
    ? langLabel
      ? t("Nghe MP3 gộp · {language} ({scope})", {
          language: langLabel,
          scope: mergedDesc.scopeLabel,
        })
      : t("Nghe MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel })
    : t("Nghe tệp MP3 gộp");

  return Object.freeze({
    containerHidden: !(showMergedDownload || showMergedListen),
    downloadHidden: !showMergedDownload,
    downloadHref: showMergedDownload ? mergedDesc.downloadUrl : undefined,
    downloadAttr: showMergedDownload ? mergedDesc.filename || "" : undefined,
    downloadText,
    downloadAriaLabel: downloadAria,
    downloadTitle: downloadAria,
    downloadDataset: showMergedDownload
      ? Object.freeze({
          mergedScope: mergedDesc.scope,
          audioRevision: mergedDesc.audioRevision,
          editionLanguage: mergedDesc.editionLanguage || "",
        })
      : EMPTY_DATASET,
    playHidden: !showMergedListen,
    playText,
    playDataset: showMergedListen
      ? Object.freeze({
          mergedScope: mergedDesc.scope,
          audioRevision: mergedDesc.audioRevision,
          editionLanguage: mergedDesc.editionLanguage || "",
        })
      : EMPTY_DATASET,
  });
}

export function derivePreviousExportViewModel(
  { detail = null, prevDesc = null, needsRebuild = false, edition = null } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  if (!detail || !prevDesc) {
    return Object.freeze({
      hidden: true,
      badgeText: t("Bản xuất trước"),
      rebuildNoteHidden: true,
      rebuildNoteText: t("Cần tạo lại"),
      captionHidden: true,
      captionText: "",
      playHidden: true,
      playText: t("Nghe bản xuất trước"),
      downloadHidden: true,
      downloadHref: undefined,
      downloadAttr: undefined,
      downloadText: t("Tải bản xuất trước"),
      downloadAriaLabel: undefined,
      downloadTitle: undefined,
      downloadDataset: EMPTY_DATASET,
    });
  }

  const isCommercial = Boolean(
    edition && String(edition.purpose || "").trim().toLowerCase() === "commercial",
  );
  const commercialDownloadBlocked = Boolean(
    isCommercial && prevDesc.commercialEligible === false,
  );
  const badgeText = prevDesc.languageLabel
    ? t("Bản xuất trước · {language}", { language: prevDesc.languageLabel })
    : t("Bản xuất trước");
  const captionText = commercialDownloadBlocked
    ? prevDesc.commercialReason ||
      t("Bản xuất trước chưa được xác minh quyền thương mại nên không cho tải ở chế độ Để bán.")
    : needsRebuild
      ? t("Nội dung hoặc giọng đã đổi — bản mới chỉ thay thế bản tải mặc định sau khi tạo và ghép lại.")
      : prevDesc.label || t("Giữ lại bản MP3 đã xuất gần nhất để nghe đối chiếu.");
  const canListen = Boolean(prevDesc.streamUrl);
  const playText =
    canListen && prevDesc.languageLabel
      ? t("Nghe bản xuất trước ({language})", { language: prevDesc.languageLabel })
      : t("Nghe bản xuất trước");
  const canDownload = Boolean(prevDesc.downloadUrl && !commercialDownloadBlocked);
  const downloadLabel =
    canDownload && prevDesc.languageLabel
      ? t("Tải bản xuất trước ({language})", { language: prevDesc.languageLabel })
      : t("Tải bản xuất trước");

  return Object.freeze({
    hidden: false,
    badgeText,
    rebuildNoteHidden: !needsRebuild,
    rebuildNoteText: t("Cần tạo lại"),
    captionHidden: !captionText,
    captionText,
    playHidden: !canListen,
    playText,
    downloadHidden: !canDownload,
    downloadHref: canDownload ? prevDesc.downloadUrl : undefined,
    downloadAttr: canDownload ? prevDesc.filename || "" : undefined,
    downloadText: downloadLabel,
    downloadAriaLabel: canDownload ? downloadLabel : undefined,
    downloadTitle: canDownload ? downloadLabel : undefined,
    downloadDataset: canDownload
      ? Object.freeze({
          editionLanguage: prevDesc.language || "",
          previousExport: "1",
        })
      : EMPTY_DATASET,
  });
}

export function deriveJobStatusViewModel(
  {
    detail = null,
    nextBlockerInfo = null,
    primaryAction = null,
    isJobPausing,
    formatPausingStatusMessage,
    onRunSpeakerRepair,
    onOpenSettingsPage,
  } = {},
  helpers = {},
) {
  const { t, formatTimeShort } = resolveHelpers(helpers);
  if (!detail) {
    return Object.freeze({
      jobStatus: Object.freeze({
        hidden: true,
        className: "job-status-box",
        text: "",
        actionsHidden: true,
        actions: EMPTY_ARRAY,
        logsHidden: true,
        logs: EMPTY_ARRAY,
      }),
      hasVisibleDescription: false,
    });
  }

  const job = detail.job || {};
  const jobActive = Boolean(job.active);
  const pausing = typeof isJobPausing === "function" ? Boolean(isJobPausing(detail)) : false;
  const logs = Array.isArray(job.recent_logs) ? job.recent_logs : [];
  const dialogueIssues = Array.isArray(detail.dialogue_narrator_issues)
    ? detail.dialogue_narrator_issues
    : [];
  const action = primaryAction;

  let show = false;
  let tone = "";
  let text = "";
  const statusActions = [];

  if (jobActive) {
    show = true;
    text = pausing
      ? typeof formatPausingStatusMessage === "function"
        ? formatPausingStatusMessage(detail)
        : t("Đang chờ hoàn tất điểm an toàn để tạm dừng…")
      : job.message || t("Đang chạy nền…");
  } else if (job.status === "error" && job.error) {
    show = true;
    tone = "is-error";
    text = job.error;
  } else if (job.status === "uncertain") {
    show = true;
    tone = "is-warning";
    text =
      job.recovery_hint ||
      t("Có yêu cầu AI chưa rõ kết quả cần xác nhận trước khi gửi lại.");
  } else if (dialogueIssues.length > 0) {
    show = true;
    tone = "is-error";
    text = t("Có {count} đoạn thoại gắn SYS_NARRATOR tại {chapter}.", {
      count: dialogueIssues[0].count,
      chapter: dialogueIssues[0].chapter_title,
    });
    const chapterId = dialogueIssues[0].chapter_id;
    statusActions.push(
      Object.freeze({
        key: `repair-${chapterId}`,
        label: t("Sửa người nói"),
        onClick:
          typeof onRunSpeakerRepair === "function"
            ? () => onRunSpeakerRepair(detail.id, chapterId)
            : undefined,
      }),
    );
  } else if (
    action &&
    action.kind === "settings" &&
    action.blocker &&
    action.blocker.settings_tab
  ) {
    show = true;
    tone = "is-warning";
    text = action.blocker.message || action.desc || t("Thiếu cấu hình để tiếp tục.");
    const tab = action.blocker.settings_tab;
    statusActions.push(
      Object.freeze({
        key: `settings-action-${tab}`,
        label: action.blocker.label || t("Mở Cài đặt"),
        onClick:
          typeof onOpenSettingsPage === "function"
            ? (event) =>
                onOpenSettingsPage(tab, {
                  opener: event && event.currentTarget ? event.currentTarget : null,
                })
            : undefined,
      }),
    );
  } else if (
    nextBlockerInfo &&
    nextBlockerInfo.blocker &&
    nextBlockerInfo.blocker.settings_tab
  ) {
    show = true;
    tone = "is-warning";
    text = nextBlockerInfo.blocker.message || t("Thiếu cấu hình để tiếp tục.");
    const tab = nextBlockerInfo.blocker.settings_tab;
    statusActions.push(
      Object.freeze({
        key: `settings-next-${tab}`,
        label: t("Mở Cài đặt"),
        onClick:
          typeof onOpenSettingsPage === "function"
            ? (event) =>
                onOpenSettingsPage(tab, {
                  opener: event && event.currentTarget ? event.currentTarget : null,
                })
            : undefined,
      }),
    );
  } else if (
    action &&
    (action.kind === "unsupported" ||
      action.kind === "retry" ||
      action.kind === "blocked") &&
    action.desc
  ) {
    show = true;
    tone = "is-warning";
    text = action.desc;
  }

  const hasVisibleDescription = Boolean(show && text);
  if (!show) {
    return Object.freeze({
      jobStatus: Object.freeze({
        hidden: true,
        className: "job-status-box" + (tone ? ` ${tone}` : ""),
        text: "",
        actionsHidden: true,
        actions: EMPTY_ARRAY,
        logsHidden: true,
        logs: EMPTY_ARRAY,
      }),
      hasVisibleDescription: false,
    });
  }

  const logItems =
    logs.length > 0
      ? Object.freeze(
          logs.map((entry, idx) =>
            Object.freeze({
              key: `${entry && entry.at ? entry.at : ""}|${entry && entry.message ? entry.message : ""}|${idx}`,
              timeText: formatTimeShort(entry && entry.at),
              message: (entry && entry.message) || "",
            }),
          ),
        )
      : EMPTY_ARRAY;

  return Object.freeze({
    jobStatus: Object.freeze({
      hidden: false,
      className: "job-status-box" + (tone ? ` ${tone}` : ""),
      text,
      actionsHidden: statusActions.length === 0,
      actions: statusActions.length > 0 ? Object.freeze(statusActions) : EMPTY_ARRAY,
      logsHidden: logItems.length === 0,
      logs: logItems,
    }),
    hasVisibleDescription,
  });
}

export function deriveSidebarEditionEngineViewModel(
  {
    detail = null,
    edition = null,
    editionBusy = false,
    choices = [],
    normalizeTtsEngine,
    getTtsEngineLabel,
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  const list = Array.isArray(choices) ? choices : [];
  if (!detail || !edition || list.length === 0) {
    return Object.freeze({
      editionEngineRowHidden: true,
      editionEngineOptions: EMPTY_ARRAY,
      editionEngineValue: "auto",
      editionEngineDisabled: false,
    });
  }
  const override =
    typeof edition.tts_engine_override === "string"
      ? edition.tts_engine_override.trim().toLowerCase()
      : "";
  const effective =
    typeof normalizeTtsEngine === "function"
      ? normalizeTtsEngine(edition.tts_engine || "")
      : String(edition.tts_engine || "").trim().toLowerCase();
  const effectiveLabel = effective
    ? (typeof getTtsEngineLabel === "function" ? getTtsEngineLabel(effective) : effective) ||
      effective
    : "";
  const autoLabel =
    !override && effectiveLabel
      ? t("Tự động ({engine})", { engine: effectiveLabel })
      : t("Tự động (theo ứng dụng)");
  const desiredVal = override && list.some((c) => c.id === override) ? override : "auto";
  const editionEngineOptions = Object.freeze([
    Object.freeze({ value: "auto", label: autoLabel }),
    ...list.map((ch) => Object.freeze({ value: ch.id, label: ch.label })),
  ]);
  return Object.freeze({
    editionEngineRowHidden: false,
    editionEngineOptions,
    editionEngineValue: desiredVal,
    editionEngineDisabled: Boolean(editionBusy || (detail.job && detail.job.active)),
  });
}

export function deriveVoicesHeading(detail, helpers = {}) {
  const { t, shortProjectCode } = resolveHelpers(helpers);
  if (!detail) return t("Giọng đọc");
  const shortName = detail.title ? shortProjectCode(detail.title) : "";
  return shortName ? t("Giọng đọc · {name}", { name: shortName }) : t("Giọng đọc");
}

export function deriveSidebarVoicesViewModel(
  {
    voicesData = null,
    hasProjectDetail = false,
    prevEmptyText = DEFAULT_WORKSPACE_SNAPSHOT.sidebarVoices.voicesEmptyText,
    onOpenVoiceDialog = null,
    voiceRoleLabel,
    describeSidebarRoleVoice,
    formatVoiceTraits,
  } = {},
  helpers = {},
) {
  const { t } = resolveHelpers(helpers);
  const roles = voicesData && Array.isArray(voicesData.roles) ? voicesData.roles : [];
  const voicesEmptyHidden = roles.length > 0;
  const voicesEmptyText =
    roles.length === 0 && hasProjectDetail
      ? t("Chưa có nhân vật. Chạy bước 1 (Phân tích) để nhận diện nhân vật.")
      : prevEmptyText;

  if (roles.length === 0) {
    return Object.freeze({
      voicesEmptyHidden,
      voicesEmptyText,
      rows: EMPTY_ARRAY,
      onOpenVoiceDialog: null,
    });
  }

  const rows = Object.freeze(
    roles.map((item) => {
      const roleLabel =
        typeof voiceRoleLabel === "function"
          ? voiceRoleLabel(item)
          : item.label || item.role;
      const voiceInfo =
        typeof describeSidebarRoleVoice === "function"
          ? describeSidebarRoleVoice(item, voicesData)
          : { text: t("Chưa gán giọng"), tone: "unassigned", assignedValid: false };
      const traitsText =
        typeof formatVoiceTraits === "function" ? formatVoiceTraits(item) : "";
      const actionLabel = voiceInfo.assignedValid
        ? t("Đổi giọng")
        : t("Gán giọng", { count: 1 });
      const actionAria = voiceInfo.assignedValid
        ? t("Đổi giọng cho {name}", { name: roleLabel })
        : t("Gán giọng cho {name}", { name: roleLabel });
      return Object.freeze({
        role: item.role,
        roleLabel,
        avatarGender: item.role === "narrator" ? "narrator" : item.gender || "unknown",
        voiceText: voiceInfo.text,
        voiceTone: voiceInfo.tone,
        assignedValid: Boolean(voiceInfo.assignedValid),
        traitsText,
        actionLabel,
        actionAria,
        rawItem: item,
      });
    }),
  );

  return Object.freeze({
    voicesEmptyHidden,
    voicesEmptyText,
    rows,
    onOpenVoiceDialog: typeof onOpenVoiceDialog === "function" ? onOpenVoiceDialog : null,
  });
}
