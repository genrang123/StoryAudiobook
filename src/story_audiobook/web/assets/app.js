"use strict";

/*
 * StoryAudiobook 4-Column Light Studio Controller (app.js)
 * Connects the shared Sakuga component UI to the 5-phase Studio HTTP backend.
 */
(() => {
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const CSRF_TOKEN = csrfMeta ? csrfMeta.getAttribute("content") || "" : "";

  function studioI18n() {
    return typeof window !== "undefined" && window.StudioI18n ? window.StudioI18n : null;
  }

  function uiLocale() {
    const i18n = studioI18n();
    const raw = i18n && typeof i18n.locale === "string" ? i18n.locale.trim().toLowerCase() : "";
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

  const PHASE_ORDER = ["analyze", "translate", "assign_voices", "synthesize_audio", "merge_export"];

  const PHASE_SHORT_LABELS = {
    get analyze() { return t("Phân tích"); },
    get translate() { return t("Dịch"); },
    get assign_voices() { return t("Gán giọng"); },
    get synthesize_audio() { return t("Tạo audio"); },
    get merge_export() { return t("Ghép"); },
  };

  const PHASE_PANEL_LABELS = {
    get analyze() { return t("1. Phân tích"); },
    get translate() { return t("2. Dịch"); },
    get assign_voices() { return t("3. Gán giọng"); },
    get synthesize_audio() { return t("4. Tạo audio"); },
    get merge_export() { return t("5. Ghép audio"); },
  };

  const PHASE_STATUS_LABELS = {
    get done() { return t("Đã xong"); },
    get running() { return t("Đang chạy"); },
    get partial() { return t("Đang dở"); },
    get uncertain() { return t("Chờ xác nhận"); },
    get blocked() { return t("Bị chặn"); },
    get pending() { return t("Chờ chạy"); },
  };

  const PHASE_UNIT_LABELS = {
    get analyze() { return t("chương"); },
    get translate() { return t("chương"); },
    get assign_voices() { return t("vai"); },
    get synthesize_audio() { return t("chương"); },
    get merge_export() { return t("tệp gộp"); },
  };

  const PHASE_PROGRESS_LABELS = {
    get analyze() { return t("Tiến độ bước 1: Phân tích"); },
    get translate() { return t("Tiến độ bước 2: Dịch kịch bản"); },
    get assign_voices() { return t("Tiến độ bước 3: Gán giọng đọc"); },
    get synthesize_audio() { return t("Tiến độ bước 4: Tạo audio chương"); },
    get merge_export() { return t("Tiến độ bước 5: Ghép và xuất MP3"); },
  };

  const DEFAULT_DATA_NOTICE =
    "Văn bản các chương đã chọn sẽ được gửi tới máy chủ AI ở các bước có dùng AI (1. Phân tích, 2. Dịch, và tuỳ chọn 3. Gán giọng bằng AI). Các bước 4. Tạo audio và 5. Ghép audio chạy hoàn toàn cục bộ trên máy.";
  const DEFAULT_COST_NOTICE =
    "Các yêu cầu gửi tới máy chủ AI có thể phát sinh chi phí theo biểu giá nhà cung cấp của bạn.";
  const PHASE_AUTO_STORAGE_KEY = "story_audiobook_phase_auto";
  const PROJECT_VOLUME_STORAGE_PREFIX = "story_audiobook_volume:";
  const NORMAL_POLL_MS = 800;
  const PAUSE_FAST_POLL_MS = 200;
  const PAUSE_FAST_POLL_WINDOW_MS = 3500;
  const TTS_INSTALL_ENGINES = ["vieneu", "kokoro", "omnivoice", "espeak", "supertonic"];
  const TTS_CPU_ONLY_ENGINES = new Set(["espeak", "supertonic"]);
  const TTS_ENGINE_LABELS = {
    vieneu: "VieNeu",
    kokoro: "Kokoro ONNX",
    omnivoice: "OmniVoice",
    espeak: "eSpeak NG",
    supertonic: "Supertonic 3",
  };
  const SUPERTONIC_OPENRAIL_LICENSE_URL =
    "https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE";

  function isCpuOnlyTtsEngine(engine) {
    const cleaned = typeof engine === "string" ? engine.trim().toLowerCase() : "";
    return TTS_CPU_ONLY_ENGINES.has(cleaned);
  }
  const SOURCE_PRESET_CODES = new Set(["vi", "en", "zh", "ja", "ko"]);
  const SOURCE_BCP47_RE = /^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$/;
  const TTS_INSTALL_POLL_MS = 700;
  const TTS_INSTALL_ACTIVE_STORAGE_KEY = "story_audiobook_tts_install_active";
  const SETTINGS_VALID_TABS = new Set(["ai", "tts", "overview"]);
  const NAV_PAGE_TOKEN = `sa_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`;

  function loadPhaseAutoPreference() {
    try {
      const raw = window.localStorage.getItem(PHASE_AUTO_STORAGE_KEY);
      if (raw === "0") return false;
      if (raw === "1") return true;
    } catch (_err) {
      // Ignore storage errors.
    }
    return true;
  }

  function savePhaseAutoPreference(enabled) {
    try {
      window.localStorage.setItem(PHASE_AUTO_STORAGE_KEY, enabled ? "1" : "0");
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  const state = {
    status: null,
    projects: [],
    selectedProjectId: null,
    pendingProjectId: null,
    selectedVolumeId: undefined, // undefined -> server default/saved; null -> single/empty project scope; number -> concrete volume id
    selectedChapterId: null,
    projectDetail: null,
    selectedPhaseId: "analyze",
    phaseAutoEnabled: loadPhaseAutoPreference(),
    phaseScopeKey: "",
    phasePanelSignatures: {},
    phaseManualTabSelection: false,
    phaseProgressActiveKey: "",
    phaseProgressLastRatio: null,
    phaseProgressAwaitingDone: null,
    phaseProgressRuns: new Map(),
    scopeTransitioning: false,
    voicesData: null,
    runsData: null,
    busyUpload: false,
    deleteBusy: false,
    renameBusy: false,
    chapterInclusionBusy: false,
    chapterInclusionTargetKey: "",
    chapterInclusionReqSeq: 0,
    revealedChapterActionKey: "",
    contextMenuTarget: null,
    contextMenuOpenedAt: 0,
    pendingLongPressRelease: null,
    pendingRenameProject: null,
    pendingDeleteProject: null,
    projectRenameErrorSource: null,
    projectDeleteErrorSource: null,
    localeEpoch: 0,
    primaryRequestBusy: false,
    folderOpenBusy: false,
    pendingAppendProjectId: null,
    pendingAppendRunNumber: null,
    pollTimer: null,
    pollSeq: 0,
    lastJobPhase: null,
    lastJobStatus: "",
    lastJobId: "",
    lastJobChangedCount: 0,
    lastJobProgressDone: 0,
    lastJobProgressTotal: 0,
    lastJobUpdatedAt: "",
    pendingPauses: new Map(),
    pauseFastPollWindow: null,
    loadRequestSeq: 0,
    voicesSeq: 0,
    pendingConsent: null,
    pendingUncertain: null,
    pendingVoiceRole: null,
    voiceBusy: false,
    voiceActiveReqSeq: 0,
    voiceCloseTimer: null,
    voiceCloseSeq: 0,
    voiceClosing: false,
    ownedPrimaryRuns: new Map(),
    completedPrimaryRuns: new Set(),
    drawerOpener: null,
    lastStaleAudioRefreshKey: "",
    // Top-level view & dedicated Settings page state & draft preservation
    activeView: "studio",
    settingsLoadSeq: 0,
    settingsUserSelectedTab: false,
    settingsReturnSnapshot: null,
    settingsTab: "ai",
    settingsScope: "global",
    settingsProjectId: null,
    settingsProjectRunNumber: null,
    settingsFormTarget: { scope: "global", projectId: null, runNumber: null },
    settingsData: null,
    settingsAiDrafts: { global: null, projects: {} },
    settingsTtsEngine: "vieneu",
    settingsTtsEngineDirty: false,
    settingsTtsDrafts: {},
    settingsBusy: false,
    // Shared local TTS model installation controller state
    ttsInstallByEngine: {},
    ttsInstallSubmitting: {},
    ttsInstallSeq: {},
    ttsInstallPollTimers: {},
    ttsInstallPollErrors: {},
    ttsInstallMutationEpoch: 0,
    ttsInstallCompletedKeys: new Set(),
    ttsInstallJustCompleted: {},
    ttsInstallEndpointSupported: false,
    ttsInstallEndpointUnavailable: false,
    // Common lightweight settings voice catalog, preload & preview controller state
    settingsSavedTtsEngine: "",
    settingsVoiceCatalog: {},
    settingsVoiceCatalogInFlight: {},
    settingsVoiceSelectedByEngine: {},
    settingsVoiceListSig: "",
    settingsVoicePreview: {
      reqSeq: 0,
      abort: null,
      engine: "",
      voiceId: "",
      voiceLabel: "",
      status: "idle",
      source: "",
      audioUrl: "",
      audioEl: null,
      error: null,
      mainAudioBound: false,
    },
    // Grouped OmniVoice detail cache, add/edit & delete dialog state
    omniVoiceDetails: {},
    omniVoiceDetailInFlight: {},
    omniAddVoiceBusy: false,
    omniAddVoiceMode: "create",
    omniAddVoiceOrigin: null,
    omniAddVoiceEditTarget: null,
    omniAddVoiceError: null,
    omniDeleteVoiceBusy: false,
    omniDeleteVoiceTarget: null,
    omniDeleteVoiceError: null,
    // Multilingual edition & single-voice confirmation state
    editionBusy: false,
    editionReqSeq: 0,
    editionSourceEditorOpen: false,
    editionSourceScopeKey: "",
    singleVoiceBusy: false,
    pendingSingleVoice: null,
  };

  const dialogOpeners = new WeakMap();

  const els = {
    skipLink: document.getElementById("skip-link") || (typeof document.querySelector === "function" ? document.querySelector(".skip-link") : null),
    importFileInput: document.getElementById("import-file-input"),
    appendFileInput: document.getElementById("append-file-input"),
    toastBanner: document.getElementById("toast-banner"),
    mobileTopbar: document.getElementById("mobile-topbar"),
    railToggleBtn: document.getElementById("rail-toggle-btn"),
    mobileOutputBtn: document.getElementById("mobile-output-btn"),
    mobileSetupBtn: document.getElementById("mobile-setup-btn"),
    mobileReadinessDot: document.getElementById("mobile-readiness-dot"),
    drawerBackdrop: document.getElementById("drawer-backdrop"),
    studioShell: document.getElementById("studio"),
    libraryDrawer: document.getElementById("library-drawer"),
    projectRail: document.getElementById("project-rail"),
    railProjectsScroll: typeof document.querySelector === "function" ? document.querySelector(".rail-projects-scroll") : null,
    createProjectBtn: document.getElementById("create-project-btn"),
    projectList: document.getElementById("project-list"),
    openSetupBtn: document.getElementById("open-setup-btn"),
    readinessDot: document.getElementById("readiness-dot"),
    chapterPane: document.getElementById("chapter-pane"),
    chapterListWrap: document.getElementById("chapter-list-wrap"),
    volumeSelect: document.getElementById("volume-select"),
    appendVolumeBtn: document.getElementById("append-volume-btn"),
    chapterListEmpty: document.getElementById("chapter-list-empty"),
    chapterList: document.getElementById("chapter-list"),
    readerPane: document.getElementById("reader-pane"),
    readerScroll: document.getElementById("reader-scroll"),
    phaseProgressWrap: document.getElementById("phase-progress-wrap"),
    phaseProgress: document.getElementById("phase-progress"),
    phaseAssignVoicesTtsInstall: document.getElementById("phase-assign-voices-tts-install"),
    phaseTranslationView: document.getElementById("phase-translation-view"),
    phaseVoicesView: document.getElementById("phase-voices-view"),
    projectTitle: document.getElementById("project-title"),
    readerSubtitle: document.getElementById("reader-subtitle"),
    readerChapterInclusion: document.getElementById("reader-chapter-inclusion"),
    readerChapterExcludedPill: document.getElementById("reader-chapter-excluded-pill"),
    readerChapterInclusionBtn: document.getElementById("reader-chapter-inclusion-btn"),
    editionBar: document.getElementById("edition-bar"),
    editionLanguageSelect: document.getElementById("edition-language-select"),
    editionPurposeSelect: document.getElementById("edition-purpose-select"),
    editionModeBadge: document.getElementById("edition-mode-badge"),
    editionRightsPill: document.getElementById("edition-rights-pill"),
    editionRebuildPill: document.getElementById("edition-rebuild-pill"),
    editionSourceBar: document.getElementById("edition-source-bar"),
    editionSourceStatus: document.getElementById("edition-source-status"),
    editionSourceEditToggle: document.getElementById("edition-source-edit-toggle"),
    editionSourceControls: document.getElementById("edition-source-controls"),
    editionSourceSelect: document.getElementById("edition-source-select"),
    editionSourceCustomInput: document.getElementById("edition-source-custom-input"),
    editionSourceConfirmWrap: document.getElementById("edition-source-confirm-wrap"),
    editionSourceConfirmBtn: document.getElementById("edition-source-confirm-btn"),
    editionRightsNote: document.getElementById("edition-rights-note"),
    outputToggleBtn: document.getElementById("output-toggle-btn"),
    runPickerWrap: document.getElementById("run-picker-wrap"),
    runSelect: document.getElementById("run-select"),
    phaseStripRow: document.getElementById("phase-strip-row"),
    phaseStrip: document.getElementById("phase-strip"),
    phasePanelsWrap: document.getElementById("phase-panels"),
    phasePanels: {
      analyze: document.getElementById("phase-panel-analyze"),
      translate: document.getElementById("phase-panel-translate"),
      assign_voices: document.getElementById("phase-panel-assign_voices"),
      synthesize_audio: document.getElementById("phase-panel-synthesize_audio"),
      merge_export: document.getElementById("phase-panel-merge_export"),
    },
    outputPane: document.getElementById("output-pane"),
    primaryActionSk: document.getElementById("primary-action-sk"),
    primaryActionBtn: document.getElementById("primary-action-btn"),
    primaryActionLabel: document.getElementById("primary-action-label"),
    phaseAutoToggle: document.getElementById("phase-auto-toggle"),
    openAudioFolderBtn: document.getElementById("open-audio-folder-btn"),
    outputMergedActions: document.getElementById("output-merged-actions"),
    downloadMergedAction: document.getElementById("download-merged-action"),
    downloadMergedLink: document.getElementById("download-merged-link"),
    playMergedAction: document.getElementById("play-merged-action"),
    playMergedBtn: document.getElementById("play-merged-btn"),
    outputPreviousExport: document.getElementById("output-previous-export"),
    previousExportBadge: document.getElementById("previous-export-badge"),
    previousExportRebuildNote: document.getElementById("previous-export-rebuild-note"),
    previousExportCaption: document.getElementById("previous-export-caption"),
    playPreviousExportAction: document.getElementById("play-previous-export-action"),
    playPreviousExportBtn: document.getElementById("play-previous-export-btn"),
    downloadPreviousExportAction: document.getElementById("download-previous-export-action"),
    downloadPreviousExportLink: document.getElementById("download-previous-export-link"),
    playerDownloadLink: document.getElementById("player-download-link"),
    jobStatusBox: document.getElementById("job-status-box"),
    jobStatusText: document.getElementById("job-status-text"),
    jobStatusActions: document.getElementById("job-status-actions"),
    jobLogsDetails: document.getElementById("job-logs-details"),
    jobLogsList: document.getElementById("job-logs-list"),
    voicesHeading: document.getElementById("voices-heading"),
    sidebarOmniAddVoiceWrap: document.getElementById("sidebar-omni-add-voice-wrap"),
    sidebarOmniAddVoiceBtn: document.getElementById("sidebar-omni-add-voice-btn"),
    sidebarEditionEngineRow: document.getElementById("sidebar-edition-engine-row"),
    editionTtsEngineSelect: document.getElementById("edition-tts-engine-select"),
    sidebarTtsInstall: document.getElementById("sidebar-tts-install"),
    voicesEmpty: document.getElementById("voices-empty"),
    voiceList: document.getElementById("voice-list"),
    // Project context menu & rename/delete dialogs
    projectContextMenu: document.getElementById("project-context-menu"),
    projectContextMenuTitle: document.getElementById("project-context-menu-title"),
    projectContextRenameBtn: document.getElementById("project-context-rename-btn"),
    projectContextDeleteBtn: document.getElementById("project-context-delete-btn"),
    projectContextMenuBusyNote: document.getElementById("project-context-menu-busy-note"),
    projectRenameDialog: document.getElementById("project-rename-dialog"),
    projectRenameForm: document.getElementById("project-rename-form"),
    projectRenameInput: document.getElementById("project-rename-input"),
    projectRenameError: document.getElementById("project-rename-error"),
    projectRenameCancelBtn: document.getElementById("project-rename-cancel-btn"),
    projectRenameSaveBtn: document.getElementById("project-rename-save-btn"),
    projectDeleteDialog: document.getElementById("project-delete-dialog"),
    projectDeleteForm: document.getElementById("project-delete-form"),
    projectDeleteProjectName: document.getElementById("project-delete-project-name"),
    projectDeleteError: document.getElementById("project-delete-error"),
    projectDeleteCancelBtn: document.getElementById("project-delete-cancel-btn"),
    projectDeleteConfirmBtn: document.getElementById("project-delete-confirm-btn"),
    // Create dialog
    createDialog: document.getElementById("create-dialog"),
    createDropzone: document.getElementById("create-dropzone"),
    createUploadHint: document.getElementById("create-upload-hint"),
    createDialogCancelBtn: document.getElementById("create-dialog-cancel-btn"),
    createChooseFileBtn: document.getElementById("create-choose-file-btn"),
    // Voice dialog
    voiceDialog: document.getElementById("voice-dialog"),
    voiceDialogForm: document.getElementById("voice-dialog-form"),
    voiceDialogTitle: document.getElementById("voice-dialog-title"),
    voiceDialogDesc: document.getElementById("voice-dialog-desc"),
    voiceDialogRoleInfo: document.getElementById("voice-dialog-role-info"),
    voiceDialogTtsInstall: document.getElementById("voice-dialog-tts-install"),
    voiceDialogOmniRow: document.getElementById("voice-dialog-omni-row"),
    voiceDialogOmniAddVoiceBtn: document.getElementById("voice-dialog-omni-add-voice-btn"),
    voiceDialogChoiceField: document.getElementById("voice-dialog-choice-field"),
    voiceRefreshCatalogBtn: document.getElementById("voice-refresh-catalog-btn"),
    voiceDialogSelect: document.getElementById("voice-dialog-select"),
    voiceDialogImpact: document.getElementById("voice-dialog-impact"),
    voiceDialogLockField: document.getElementById("voice-dialog-lock-field"),
    voiceDialogLock: document.getElementById("voice-dialog-lock"),
    voiceDialogError: document.getElementById("voice-dialog-error"),
    voiceDialogCancelBtn: document.getElementById("voice-dialog-cancel-btn"),
    voiceDialogSaveBtn: document.getElementById("voice-dialog-save-btn"),
    // Consent dialog
    consentDialog: document.getElementById("consent-dialog"),
    consentDataNotice: document.getElementById("consent-data-notice"),
    consentProjectName: document.getElementById("consent-project-name"),
    consentRunLabel: document.getElementById("consent-run-label"),
    consentRun: document.getElementById("consent-run"),
    consentScopeLabel: document.getElementById("consent-scope-label"),
    consentScope: document.getElementById("consent-scope"),
    consentEditionLabel: document.getElementById("consent-edition-label"),
    consentEdition: document.getElementById("consent-edition"),
    consentPhaseLabel: document.getElementById("consent-phase-label"),
    consentPhase: document.getElementById("consent-phase"),
    consentEndpoint: document.getElementById("consent-endpoint"),
    consentModel: document.getElementById("consent-model"),
    consentCostNotice: document.getElementById("consent-cost-notice"),
    consentCancelBtn: document.getElementById("consent-cancel-btn"),
    consentConfirmBtn: document.getElementById("consent-confirm-btn"),
    // Uncertain dialog
    uncertainDialog: document.getElementById("uncertain-dialog"),
    uncertainTarget: document.getElementById("uncertain-target"),
    uncertainItemsList: document.getElementById("uncertain-items-list"),
    uncertainReason: document.getElementById("uncertain-reason"),
    uncertainCancelBtn: document.getElementById("uncertain-cancel-btn"),
    uncertainConfirmBtn: document.getElementById("uncertain-confirm-btn"),
    // Dedicated Settings page
    settingsPage: document.getElementById("settings-page"),
    settingsContent: document.getElementById("settings-content"),
    setupTitle: document.getElementById("setup-title"),
    settingsForm: document.getElementById("settings-form"),
    settingsTabs: document.getElementById("settings-tabs"),
    settingsLegacyBadge: document.getElementById("settings-legacy-badge"),
    settingsTabAi: document.getElementById("settings-tab-ai"),
    settingsTabTts: document.getElementById("settings-tab-tts"),
    settingsTabOverview: document.getElementById("settings-tab-overview"),
    settingsPanelAi: document.getElementById("settings-panel-ai"),
    settingsPanelTts: document.getElementById("settings-panel-tts"),
    settingsPanelOverview: document.getElementById("settings-panel-overview"),
    settingsAiPill: document.getElementById("settings-ai-pill"),
    settingsAiDetail: document.getElementById("settings-ai-detail"),
    settingsScopeBox: document.getElementById("settings-scope-box"),
    settingsScopeHint: document.getElementById("settings-scope-hint"),
    settingsScopeProject: document.getElementById("settings-scope-project"),
    settingsScopeProjectLabel: document.getElementById("settings-scope-project-label"),
    settingsScopeGlobal: document.getElementById("settings-scope-global"),
    settingsProjectBusyNote: document.getElementById("settings-project-busy-note"),
    settingsAlsoGlobalWrap: document.getElementById("settings-also-global-wrap"),
    settingsAlsoGlobal: document.getElementById("settings-also-global"),
    settingsBaseUrl: document.getElementById("settings-base-url"),
    settingsModel: document.getElementById("settings-model"),
    settingsApiKey: document.getElementById("settings-api-key"),
    settingsApiKeyState: document.getElementById("settings-api-key-state"),
    settingsClearApiKey: document.getElementById("settings-clear-api-key"),
    settingsProbeAiBtn: document.getElementById("settings-probe-ai-btn"),
    settingsProbeAiResult: document.getElementById("settings-probe-ai-result"),
    settingsAiAdvanced: document.getElementById("settings-ai-advanced"),
    settingsMode: document.getElementById("settings-mode"),
    settingsReasoning: document.getElementById("settings-reasoning"),
    settingsConcurrency: document.getElementById("settings-concurrency"),
    settingsStreaming: document.getElementById("settings-streaming"),
    settingsInputRate: document.getElementById("settings-input-rate"),
    settingsOutputRate: document.getElementById("settings-output-rate"),
    settingsTtsPill: document.getElementById("settings-tts-pill"),
    settingsTtsDetail: document.getElementById("settings-tts-detail"),
    settingsBundleFolder: document.getElementById("settings-bundle-folder"),
    settingsDetectBundleBtn: document.getElementById("settings-detect-bundle-btn"),
    settingsDetectBundleResult: document.getElementById("settings-detect-bundle-result"),
    settingsTtsEngine: document.getElementById("settings-tts-engine"),
    settingsProbeTtsBtn: document.getElementById("settings-probe-tts-btn"),
    settingsTtsGuidance: document.getElementById("settings-tts-guidance"),
    settingsTtsLicenseNote: document.getElementById("settings-tts-license-note"),
    settingsProbeTtsResult: document.getElementById("settings-probe-tts-result"),
    settingsTtsInstall: document.getElementById("settings-tts-install"),
    settingsVoiceLibraryBlock: document.getElementById("settings-voice-library-block"),
    settingsVoiceLibraryHeading: document.getElementById("settings-voice-library-heading"),
    settingsVoiceLibrarySummary: document.getElementById("settings-voice-library-summary"),
    settingsVoiceLibraryCount: document.getElementById("settings-voice-library-count"),
    settingsVoicePreviewBtn: document.getElementById("settings-voice-preview-btn"),
    settingsVoiceLibraryState: document.getElementById("settings-voice-library-state"),
    settingsVoiceLibraryList: document.getElementById("settings-voice-library-list"),
    settingsVoicePreviewPlayer: document.getElementById("settings-voice-preview-player"),
    settingsVoicePreviewNow: document.getElementById("settings-voice-preview-now"),
    settingsVoicePreviewStopBtn: document.getElementById("settings-voice-preview-stop-btn"),
    settingsVoicePreviewAudioSlot: document.getElementById("settings-voice-preview-audio-slot"),
    settingsVoicePreviewFeedback: document.getElementById("settings-voice-preview-feedback"),
    settingsOmniVoicesBlock: document.getElementById("settings-omni-voices-block"),
    settingsOmniAddVoiceBtn: document.getElementById("settings-omni-add-voice-btn"),
    settingsOmniBatchVoiceBtn: document.getElementById("settings-omni-batch-voice-btn"),
    settingsOmniVoicesFeedback: document.getElementById("settings-omni-voices-feedback"),
    settingsOmniVoiceDetail: document.getElementById("settings-omni-voice-detail"),
    settingsOmniDetailHeading: document.getElementById("settings-omni-detail-heading"),
    settingsOmniDetailLang: document.getElementById("settings-omni-detail-lang"),
    settingsOmniEditVoiceBtn: document.getElementById("settings-omni-edit-voice-btn"),
    settingsOmniDeleteVoiceBtn: document.getElementById("settings-omni-delete-voice-btn"),
    settingsOmniDetailState: document.getElementById("settings-omni-detail-state"),
    settingsOmniDetailSamples: document.getElementById("settings-omni-detail-samples"),
    settingsOmniDetailNote: document.getElementById("settings-omni-detail-note"),
    settingsTtsAdvanced: document.getElementById("settings-tts-advanced"),
    settingsTtsPython: document.getElementById("settings-tts-python"),
    settingsTtsModel: document.getElementById("settings-tts-model"),
    settingsTtsHfCacheRow: document.getElementById("settings-tts-hf-cache-row"),
    settingsTtsHfCache: document.getElementById("settings-tts-hf-cache"),
    settingsTtsDevice: document.getElementById("settings-tts-device"),
    settingsTtsAutodetectBtn: document.getElementById("settings-tts-autodetect-btn"),
    settingsFfmpegDetail: document.getElementById("settings-ffmpeg-detail"),
    settingsFfmpegPill: document.getElementById("settings-ffmpeg-pill"),
    settingsProbeFfmpegBtn: document.getElementById("settings-probe-ffmpeg-btn"),
    settingsProbeFfmpegResult: document.getElementById("settings-probe-ffmpeg-result"),
    settingsFfmpegInstall: document.getElementById("settings-ffmpeg-install"),
    settingsFfmpegCmd: document.getElementById("settings-ffmpeg-cmd"),
    setupSummary: document.getElementById("setup-summary"),
    setupComponents: document.getElementById("setup-components"),
    setupNote: document.getElementById("setup-note"),
    usageTotals: document.getElementById("usage-totals"),
    usageRowsWrap: document.getElementById("usage-rows-wrap"),
    usageRowsTbody: document.getElementById("usage-rows-tbody"),
    settingsSaveStatus: document.getElementById("settings-save-status"),
    setupRefreshBtn: document.getElementById("setup-refresh-btn"),
    setupCloseBtn: document.getElementById("setup-close-btn"),
    settingsSaveBtn: document.getElementById("settings-save-btn"),
    // Add / Edit grouped OmniVoice voice dialog
    omniAddVoiceDialog: document.getElementById("omni-add-voice-dialog"),
    omniAddVoiceForm: document.getElementById("omni-add-voice-form"),
    omniAddVoiceTitle: document.getElementById("omni-add-voice-title"),
    omniAddVoiceDesc: document.getElementById("omni-add-voice-desc"),
    omniAddVoiceHelp: document.getElementById("omni-add-voice-help"),
    omniVoiceName: document.getElementById("omni-voice-name"),
    omniVoiceBadges: {
      neutral: document.getElementById("omni-voice-badge-neutral"),
      happy: document.getElementById("omni-voice-badge-happy"),
      sad: document.getElementById("omni-voice-badge-sad"),
      angry: document.getElementById("omni-voice-badge-angry"),
    },
    omniVoiceFiles: {
      neutral: document.getElementById("omni-voice-file-neutral"),
      happy: document.getElementById("omni-voice-file-happy"),
      sad: document.getElementById("omni-voice-file-sad"),
      angry: document.getElementById("omni-voice-file-angry"),
    },
    omniVoiceFileStatuses: {
      neutral: document.getElementById("omni-voice-file-status-neutral"),
      happy: document.getElementById("omni-voice-file-status-happy"),
      sad: document.getElementById("omni-voice-file-status-sad"),
      angry: document.getElementById("omni-voice-file-status-angry"),
    },
    omniVoiceClearBtns: {
      neutral: document.getElementById("omni-voice-clear-neutral"),
      happy: document.getElementById("omni-voice-clear-happy"),
      sad: document.getElementById("omni-voice-clear-sad"),
      angry: document.getElementById("omni-voice-clear-angry"),
    },
    omniVoiceExisting: {
      neutral: document.getElementById("omni-voice-existing-neutral"),
      happy: document.getElementById("omni-voice-existing-happy"),
      sad: document.getElementById("omni-voice-existing-sad"),
      angry: document.getElementById("omni-voice-existing-angry"),
    },
    omniVoiceExistingRows: {
      happy: document.getElementById("omni-voice-existing-row-happy"),
      sad: document.getElementById("omni-voice-existing-row-sad"),
      angry: document.getElementById("omni-voice-existing-row-angry"),
    },
    omniVoiceRemoveWraps: {
      happy: document.getElementById("omni-voice-remove-wrap-happy"),
      sad: document.getElementById("omni-voice-remove-wrap-sad"),
      angry: document.getElementById("omni-voice-remove-wrap-angry"),
    },
    omniVoiceRemoveChecks: {
      happy: document.getElementById("omni-voice-remove-happy"),
      sad: document.getElementById("omni-voice-remove-sad"),
      angry: document.getElementById("omni-voice-remove-angry"),
    },
    omniVoicePrimaryNeutralWrap: document.getElementById("omni-voice-primary-neutral-wrap"),
    omniVoicePrimaryNeutral: document.getElementById("omni-voice-primary-neutral"),
    omniVoicePrimaryNeutralHint: document.getElementById("omni-voice-primary-neutral-hint"),
    omniAddVoiceProgress: document.getElementById("omni-add-voice-progress"),
    omniAddVoiceProgressText: document.getElementById("omni-add-voice-progress-text"),
    omniAddVoiceFeedback: document.getElementById("omni-add-voice-feedback"),
    omniAddSwitchBatchWrap: document.getElementById("omni-add-switch-batch-wrap"),
    omniAddSwitchBatchBtn: document.getElementById("omni-add-switch-batch-btn"),
    omniAddVoiceCancelBtn: document.getElementById("omni-add-voice-cancel-btn"),
    omniAddVoiceSubmitBtn: document.getElementById("omni-add-voice-submit-btn"),
    // Delete OmniVoice voice confirmation dialog
    omniDeleteVoiceDialog: document.getElementById("omni-delete-voice-dialog"),
    omniDeleteVoiceForm: document.getElementById("omni-delete-voice-form"),
    omniDeleteVoiceName: document.getElementById("omni-delete-voice-name"),
    omniDeleteVoiceMeta: document.getElementById("omni-delete-voice-meta"),
    omniDeleteVoiceFeedback: document.getElementById("omni-delete-voice-feedback"),
    omniDeleteVoiceCancelBtn: document.getElementById("omni-delete-voice-cancel-btn"),
    omniDeleteVoiceConfirmBtn: document.getElementById("omni-delete-voice-confirm-btn"),
    // Single-voice overwrite confirmation dialog
    singleVoiceDialog: document.getElementById("single-voice-dialog"),
    singleVoiceForm: document.getElementById("single-voice-form"),
    singleVoiceDesc: document.getElementById("single-voice-desc"),
    singleVoiceTargetName: document.getElementById("single-voice-target-name"),
    singleVoiceTargetMeta: document.getElementById("single-voice-target-meta"),
    singleVoiceError: document.getElementById("single-voice-error"),
    singleVoiceCancelBtn: document.getElementById("single-voice-cancel-btn"),
    singleVoiceConfirmBtn: document.getElementById("single-voice-confirm-btn"),
  };

  // ------------------------------------------------------------------
  // Core Helpers
  // ------------------------------------------------------------------

  function isPhaseAutoEnabled() {
    return Boolean(state.phaseAutoEnabled);
  }

  if (typeof window !== "undefined") {
    window.isPhaseAutoEnabled = isPhaseAutoEnabled;
    window.StoryAudiobookStudio = Object.assign(window.StoryAudiobookStudio || {}, {
      isPhaseAutoEnabled,
      startStudioRun,
      syncPhaseWorkspaces: (...args) => syncPhaseWorkspaces(...args),
      getTtsInstallState: () => Object.assign({}, state.ttsInstallByEngine),
      refreshLocale: (...args) => handleLocaleChange(...args),
    });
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

  function openModalWithReturnFocus(dialogEl, { opener = null, initialFocus = null } = {}) {
    if (!dialogEl) return;
    const trigger = opener || (typeof document !== "undefined" ? document.activeElement : null);
    if (trigger && trigger !== document.body) {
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

  function formatNumber(value) {
    return uiNumber(value);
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

  function parsePositiveVolumeId(raw) {
    if (typeof raw === "number") {
      return Number.isSafeInteger(raw) && raw > 0 ? raw : null;
    }
    if (typeof raw === "string" && /^[1-9]\d*$/.test(raw)) {
      const parsed = Number(raw);
      if (Number.isSafeInteger(parsed) && parsed > 0) return parsed;
    }
    return null;
  }

  function buildVolumeQuery(volumeId, language = "") {
    const parts = [];
    const validId = parsePositiveVolumeId(volumeId);
    if (validId !== null) {
      parts.push(`volume_id=${encodeURIComponent(String(validId))}`);
    }
    const cleanLang = typeof language === "string" ? language.trim().toLowerCase() : "";
    if (cleanLang) {
      parts.push(`language=${encodeURIComponent(cleanLang)}`);
    }
    return parts.length > 0 ? `?${parts.join("&")}` : "";
  }

  function getDetailEdition(detail = state.projectDetail) {
    return detail && detail.edition && typeof detail.edition === "object" ? detail.edition : null;
  }

  function getEditionLanguage(detail = state.projectDetail) {
    const ed = getDetailEdition(detail);
    if (!ed || typeof ed.language !== "string") return "";
    return ed.language.trim().toLowerCase();
  }

  function getEditionLanguageLabel(code, fallback = "") {
    const base = String(code || "").trim().toLowerCase().split("-")[0];
    if (base === "vi") return t("Tiếng Việt");
    if (base === "en") return t("Tiếng Anh (Mỹ)");
    if (base === "zh") return t("Quan thoại (Giản thể)");
    if (base === "ja") return t("Tiếng Nhật");
    if (base === "ko") return t("Tiếng Hàn");
    return fallback || code || "";
  }

  function getSourceLanguageLabel(code, fallback = "") {
    const raw = String(code || "").trim();
    const lower = raw.toLowerCase();
    const base = lower.split("-")[0];
    let friendly = "";
    if (base === "vi") friendly = t("Tiếng Việt");
    else if (base === "en") friendly = t("Tiếng Anh");
    else if (base === "zh") friendly = t("Tiếng Trung");
    else if (base === "ja") friendly = t("Tiếng Nhật");
    else if (base === "ko") friendly = t("Tiếng Hàn");
    if (friendly && raw.includes("-")) {
      return `${friendly} (${raw})`;
    }
    if (friendly) return friendly;
    if (fallback && String(fallback).trim()) return String(fallback).trim();
    return raw || t("Chưa rõ");
  }

  function isValidSourceBcp47(raw) {
    const cleaned = String(raw || "").trim();
    if (!cleaned) return false;
    const lower = cleaned.toLowerCase();
    if (lower === "other" || lower === "unknown" || lower === "und") return false;
    return SOURCE_BCP47_RE.test(cleaned);
  }

  function resolveSelectedSourceLanguageCode() {
    const selVal = String((els.editionSourceSelect && els.editionSourceSelect.value) || "").trim();
    if (!selVal) return "";
    if (selVal === "other") {
      const customVal = String((els.editionSourceCustomInput && els.editionSourceCustomInput.value) || "").trim();
      return isValidSourceBcp47(customVal) ? customVal : "";
    }
    return isValidSourceBcp47(selVal) ? selVal : "";
  }

  function syncEditionSourceControlsState(detail = state.projectDetail) {
    const edition = getDetailEdition(detail);
    if (!detail || !edition) return;
    const jobActive = Boolean(detail.job && detail.job.active);
    const controlsDisabled = Boolean(jobActive || state.editionBusy || state.busyUpload);
    const rawSrc = typeof edition.source_language === "string" ? edition.source_language.trim() : "";
    const isUnknownSrc = !rawSrc || rawSrc.toLowerCase() === "unknown" || rawSrc.toLowerCase() === "und";
    const confirmed = edition.source_confirmed !== false && !isUnknownSrc;
    const selVal = String((els.editionSourceSelect && els.editionSourceSelect.value) || "").trim();
    const isCustom = selVal === "other";
    if (els.editionSourceCustomInput) {
      els.editionSourceCustomInput.hidden = !isCustom;
      els.editionSourceCustomInput.disabled = controlsDisabled;
    }
    const resolvedCode = resolveSelectedSourceLanguageCode();
    if (els.editionSourceConfirmBtn) {
      const sameConfirmed = Boolean(confirmed && resolvedCode && resolvedCode.toLowerCase() === rawSrc.toLowerCase());
      els.editionSourceConfirmBtn.textContent = confirmed ? t("Cập nhật ngôn ngữ gốc") : t("Xác nhận ngôn ngữ gốc");
      els.editionSourceConfirmBtn.disabled = controlsDisabled || !resolvedCode || sameConfirmed;
    }
  }

  function isOriginalReadingEdition(edition) {
    if (!edition || typeof edition !== "object") return false;
    const mode = typeof edition.mode === "string" ? edition.mode.trim().toLowerCase() : "";
    if (mode === "original" || mode === "read_original" || mode === "source") return true;
    const src = typeof edition.source_language === "string" ? edition.source_language.trim().toLowerCase().split("-")[0] : "";
    const tgt = typeof edition.language === "string" ? edition.language.trim().toLowerCase().split("-")[0] : "";
    return Boolean(!mode && edition.source_confirmed && src && tgt && src === tgt);
  }

  function evaluateEditionRights(edition) {
    const purpose = edition && String(edition.purpose || "").trim().toLowerCase() === "commercial"
      ? "commercial"
      : "personal";
    if (purpose !== "commercial") {
      return {
        purpose: "personal",
        status: "personal",
        pillText: t("Cá nhân"),
        tone: "personal",
        noteText: "",
      };
    }
    const rightsObj = edition && edition.rights && typeof edition.rights === "object" ? edition.rights : null;
    const rawState = String(
      (rightsObj && (rightsObj.status || rightsObj.state)) ||
      (edition && edition.rights_state) ||
      "",
    ).trim().toLowerCase();
    const blockedStates = new Set([
      "unverified",
      "blocked",
      "ineligible",
      "commercial_blocked",
      "unknown_engine",
      "blocked_non_commercial",
      "unverified_voice_rights",
      "unverified_assets",
      "commercial_voice_ineligible",
      "commercial_rights_unverified",
    ]);
    const explicitlyDenied = Boolean(
      blockedStates.has(rawState) ||
      (rightsObj && (
        rightsObj.export_allowed === false ||
        rightsObj.audio_allowed === false ||
        rightsObj.engine_eligible === false ||
        rightsObj.commercial_ready === false ||
        rightsObj.eligible === false
      )) ||
      (edition && (
        edition.commercial_ready === false ||
        edition.commercial_eligible === false
      )),
    );
    const explicitlyVerified = !explicitlyDenied && Boolean(
      (rightsObj && rightsObj.commercial_ready === true) ||
      (rightsObj && rightsObj.commercial_ready === undefined && rightsObj.eligible === true) ||
      (edition && edition.commercial_ready === true) ||
      (edition && edition.commercial_ready === undefined && edition.commercial_eligible === true) ||
      (!rightsObj && (rawState === "verified" || rawState === "commercial_ready" || rawState === "eligible")),
    );
    const rawReason = String(
      (rightsObj && (rightsObj.message || rightsObj.reason)) ||
      (edition && (edition.rights_message || edition.commercial_reason)) ||
      "",
    ).trim();
    const effectiveEngine = String(
      (edition && (edition.tts_engine || edition.tts_engine_override)) || "",
    ).trim().toLowerCase();
    const supertonicDisclosure = effectiveEngine === "supertonic";
    if (explicitlyVerified) {
      return {
        purpose: "commercial",
        status: "verified",
        pillText: t("Đủ quyền bán"),
        tone: "verified",
        noteText: rawReason,
        supertonicDisclosure,
      };
    }
    return {
      purpose: "commercial",
      status: "unverified",
      pillText: t("Chưa xác minh quyền bán"),
      tone: "unverified",
      noteText: rawReason || t("Bản Để bán yêu cầu tất cả giọng trong MP3 đã được xác minh quyền thương mại. Bạn vẫn có thể dịch và biên tập trước."),
      supertonicDisclosure,
    };
  }

  function resolveEditionEngineChoices(edition) {
    if (!edition || typeof edition !== "object") return [];
    const seen = new Set();
    const out = [];
    const pushEngine = (rawId, meta = null) => {
      const id = normalizeTtsEngine(rawId);
      if (!id || seen.has(id)) return;
      seen.add(id);
      out.push({
        id,
        label: getTtsEngineLabel(id) || id,
        configured: meta && typeof meta.configured === "boolean" ? meta.configured : undefined,
        commercial_supported: meta && typeof meta.commercial_supported === "boolean" ? meta.commercial_supported : undefined,
      });
    };
    if (Array.isArray(edition.tts_engine_choices) && edition.tts_engine_choices.length > 0) {
      for (const item of edition.tts_engine_choices) {
        if (!item || typeof item !== "object" || item.compatible === false) continue;
        pushEngine(item.id || item.engine, item);
      }
    } else {
      const lang = typeof edition.language === "string" ? edition.language.trim().toLowerCase().split("-")[0] : "vi";
      const defaults = lang === "vi"
        ? ["vieneu", "omnivoice"]
        : (lang === "en" || lang === "zh" ? ["kokoro", "espeak", "omnivoice"] : ["omnivoice"]);
      for (const engId of defaults) {
        pushEngine(engId);
      }
      if (edition.tts_engine) pushEngine(edition.tts_engine);
    }
    if (edition.tts_engine_override) {
      pushEngine(edition.tts_engine_override);
    }
    return out;
  }

  function detailNeedsRebuild(detail) {
    if (!detail || typeof detail !== "object") return false;
    const ed = getDetailEdition(detail);
    if (ed && (ed.must_rebuild || ed.needs_rebuild || ed.export_stale || ed.audio_stale)) return true;
    if (detail.must_rebuild || detail.needs_rebuild || detail.export_stale) return true;
    if (detail.merged_audio && (detail.merged_audio.stale || detail.merged_audio.must_rebuild || detail.merged_audio.needs_rebuild)) {
      return true;
    }
    if (Array.isArray(detail.chapters)) {
      return detail.chapters.some((ch) => ch && ch.included !== false && (ch.audio_stale || ch.must_rebuild || ch.needs_rebuild));
    }
    return false;
  }

  function resolvePreviousExportDescriptor(detail) {
    if (!detail || typeof detail !== "object") return null;
    const ed = getDetailEdition(detail);
    const raw = (ed && ed.previous_export && typeof ed.previous_export === "object")
      ? ed.previous_export
      : (detail.previous_export && typeof detail.previous_export === "object" ? detail.previous_export : null);
    if (!raw) return null;
    const streamUrl = raw.stream_url || raw.url || null;
    const downloadUrl = raw.download_url || raw.url || null;
    if (!streamUrl && !downloadUrl) return null;
    const langCode = String(raw.language || (ed && ed.language) || "").trim().toLowerCase();
    const langLabel = langCode ? getEditionLanguageLabel(langCode, raw.language_label || "") : "";
    const scope = raw.scope || (detail.selected_volume_id === null ? "all" : String(detail.selected_volume_id));
    const scopeLabel = raw.scope_label || (scope === "all" ? t("Toàn bộ truyện") : describeScope(detail, detail.selected_volume_id));
    return {
      streamUrl,
      downloadUrl,
      filename: raw.filename || "",
      scope,
      scopeLabel,
      language: langCode,
      languageLabel: langLabel,
      label: raw.label || "",
      audioRevision: raw.audio_revision || "",
      commercialEligible: typeof raw.commercial_eligible === "boolean" ? raw.commercial_eligible : null,
      commercialReason: String(raw.commercial_reason || "").trim(),
      key: `prev-export:${detail.id}:${langCode || "default"}:${scope}:${raw.audio_revision || streamUrl || downloadUrl}`,
    };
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

  function resolveToastHost() {
    if (typeof document !== "undefined" && typeof document.querySelectorAll === "function") {
      const dialogs = document.querySelectorAll("dialog[open]");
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
    return typeof document !== "undefined" ? (document.body || null) : null;
  }

  function syncToastHost() {
    const el = els.toastBanner;
    if (!el || typeof el.parentNode === "undefined") return;
    const host = resolveToastHost();
    if (!host || el.parentNode === host) return;
    if (typeof host.appendChild === "function") {
      host.appendChild(el);
    }
    if (host.tagName === "DIALOG" && typeof host.addEventListener === "function") {
      host.addEventListener("close", syncToastHost, { once: true });
    }
  }

  function showToast(message, tone = "info", durationMs = 0) {
    const el = els.toastBanner;
    if (!el) return;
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
      el.show(String(message));
    } else {
      el.hidden = false;
      el.textContent = message;
      el.className = "studio-toast" + (cleanTone === "error" ? " is-error" : cleanTone === "success" ? " is-success" : "");
    }
  }

  function feedbackFx() {
    return window.StoryAudiobookFX || null;
  }

  function readerApi() {
    return window.StoryAudiobookReader || null;
  }

  function playerApi() {
    return window.StoryAudiobookPlayer || null;
  }

  function avatarApi() {
    return window.StoryAudiobookAvatars || null;
  }

  function parseProjectIdFromApiUrl(url) {
    const raw = String(url || "");
    const match = raw.match(/^\/api\/projects\/([^/?#]+)/);
    if (!match) return null;
    try {
      return decodeURIComponent(match[1]);
    } catch (_err) {
      return match[1];
    }
  }

  function parseQueryParamFromUrl(url, key) {
    const raw = String(url || "");
    const qIdx = raw.indexOf("?");
    if (qIdx < 0) return null;
    const query = raw.slice(qIdx + 1).split("#")[0];
    for (const pair of query.split("&")) {
      if (!pair) continue;
      const eqIdx = pair.indexOf("=");
      const k = eqIdx >= 0 ? pair.slice(0, eqIdx) : pair;
      if (k !== key) continue;
      const v = eqIdx >= 0 ? pair.slice(eqIdx + 1) : "";
      try {
        return decodeURIComponent(v);
      } catch (_err) {
        return v;
      }
    }
    return null;
  }

  function createAbortError() {
    if (typeof DOMException === "function") {
      try {
        return new DOMException("Aborted", "AbortError");
      } catch (_err) {
        // Fallback below.
      }
    }
    const err = new Error("Aborted");
    err.name = "AbortError";
    return err;
  }

  function shouldReissueStaleLocaleRead(url, scopeSnap, options) {
    if (options && options.signal && options.signal.aborted) {
      return false;
    }
    const raw = String(url || "");
    const pathOnly = raw.split("?")[0];

    if (/^\/api\/projects\/[^/]+\/job$/.test(pathOnly) && state.pollSeq !== scopeSnap.pollSeq) {
      return false;
    }

    const urlProjectId = parseProjectIdFromApiUrl(raw);
    if (urlProjectId !== null) {
      const liveProjectId = state.pendingProjectId || state.selectedProjectId || (state.projectDetail && state.projectDetail.id) || null;
      if (liveProjectId && liveProjectId !== urlProjectId) {
        return false;
      }
      if (/^\/api\/projects\/[^/]+\/voices$/.test(pathOnly) && state.voicesSeq !== scopeSnap.voicesSeq) {
        return false;
      }
      if (/^\/api\/projects\/[^/]+(?:\/runs)?$/.test(pathOnly) && state.loadRequestSeq !== scopeSnap.loadRequestSeq) {
        return false;
      }
      const urlVolParam = parseQueryParamFromUrl(raw, "volume_id");
      if (urlVolParam !== null && state.selectedVolumeId !== scopeSnap.selectedVolumeId) {
        return false;
      }
      return true;
    }

    if (pathOnly === "/api/settings") {
      const urlPid = parseQueryParamFromUrl(raw, "project_id");
      if (urlPid !== null && state.selectedProjectId !== scopeSnap.selectedProjectId) {
        return false;
      }
      return true;
    }

    return true;
  }

  const MAX_LOCALE_READ_REISSUES = 3;

  async function apiRequestWithStatus(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const isReadOnly = method === "GET" || method === "HEAD";
    const rawHeaders = options.headers || {};
    const hasExplicitLocale = Object.keys(rawHeaders).some((k) => k.toLowerCase() === "x-studio-locale");
    const allowLocaleReissue = isReadOnly && !hasExplicitLocale;
    const scopeSnap = {
      selectedProjectId: state.selectedProjectId,
      selectedVolumeId: state.selectedVolumeId,
      loadRequestSeq: state.loadRequestSeq,
      voicesSeq: state.voicesSeq,
      pollSeq: state.pollSeq,
    };

    const maxAttempts = allowLocaleReissue ? MAX_LOCALE_READ_REISSUES : 0;
    for (let attempt = 0; attempt <= maxAttempts; attempt += 1) {
      if (options.signal && options.signal.aborted) {
        throw createAbortError();
      }
      const requestLocale = uiLocale();
      const headers = hasExplicitLocale
        ? Object.assign({}, rawHeaders)
        : Object.assign({}, rawHeaders, { "X-Studio-Locale": requestLocale });
      if (!isReadOnly) {
        headers["X-CSRF-Token"] = CSRF_TOKEN;
      }
      const response = await fetch(url, {
        method,
        headers,
        body: options.body,
        signal: options.signal,
        credentials: "same-origin",
      });
      if (allowLocaleReissue && uiLocale() !== requestLocale && attempt < maxAttempts) {
        if (options.signal && options.signal.aborted) {
          throw createAbortError();
        }
        if (shouldReissueStaleLocaleRead(url, scopeSnap, options)) {
          if (response && response.body && typeof response.body.cancel === "function") {
            response.body.cancel().catch(() => {});
          }
          continue;
        }
      }
      let payload = null;
      try {
        payload = await response.json();
      } catch (_err) {
        payload = null;
      }
      if (allowLocaleReissue && uiLocale() !== requestLocale && attempt < maxAttempts) {
        if (options.signal && options.signal.aborted) {
          throw createAbortError();
        }
        if (shouldReissueStaleLocaleRead(url, scopeSnap, options)) {
          continue;
        }
      }
      if (!response.ok) {
        const error = new Error(
          (payload && (payload.error || payload.message)) ||
          t("Yêu cầu thất bại (HTTP {status}).", { status: response.status }),
        );
        error.status = response.status;
        error.code = (payload && payload.code) || "http_error";
        error.details = (payload && payload.details) || {};
        error.payload = payload;
        throw error;
      }
      return { status: response.status, payload };
    }
    return { status: 0, payload: null };
  }

  async function apiRequest(url, options = {}) {
    const { payload } = await apiRequestWithStatus(url, options);
    return payload;
  }

  function rememberProject(projectId) {
    try {
      if (projectId) {
        window.localStorage.setItem("story_audiobook_last_project", projectId);
      } else if (typeof window.localStorage.removeItem === "function") {
        window.localStorage.removeItem("story_audiobook_last_project");
      }
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  function projectVolumeStorageKey(projectId) {
    return `${PROJECT_VOLUME_STORAGE_PREFIX}${projectId}`;
  }

  function loadRememberedVolume(projectId) {
    if (!projectId) return undefined;
    try {
      const raw = window.localStorage.getItem(projectVolumeStorageKey(projectId));
      if (raw === null || raw === undefined) return undefined;
      const validId = parsePositiveVolumeId(raw);
      if (validId !== null) return validId;
      forgetProjectVolume(projectId);
    } catch (_err) {
      // Ignore storage errors.
    }
    return undefined;
  }

  function rememberProjectVolume(projectId, volumeId) {
    if (!projectId) return;
    const validId = parsePositiveVolumeId(volumeId);
    if (validId === null) return;
    try {
      window.localStorage.setItem(
        projectVolumeStorageKey(projectId),
        String(validId),
      );
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  function forgetProjectVolume(projectId) {
    if (!projectId) return;
    const key = projectVolumeStorageKey(projectId);
    try {
      if (typeof window.localStorage.removeItem === "function") {
        window.localStorage.removeItem(key);
      } else if (typeof window.localStorage.setItem === "function") {
        window.localStorage.setItem(key, "");
      }
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  function normalizeVolumeKey(volumeId) {
    return volumeId === null || volumeId === undefined ? "all" : String(volumeId);
  }

  function isSingleVolumeProject(detail) {
    const volumes = detail && Array.isArray(detail.volumes) ? detail.volumes : [];
    return volumes.length <= 1;
  }

  function isMultiVolumeProject(detail, voicesData = null) {
    if (detail && Array.isArray(detail.volumes)) {
      return detail.volumes.length > 1;
    }
    if (voicesData && typeof voicesData.is_multi_volume === "boolean") {
      return voicesData.is_multi_volume;
    }
    return false;
  }

  function resolveJobVolume(detail, job) {
    if (!job) return null;
    if (Number.isInteger(job.chapter_id)) {
      const chapters = Array.isArray(detail && detail.chapters) ? detail.chapters : [];
      const match = chapters.find((c) => c && c.id === job.chapter_id);
      if (match && Number.isInteger(match.volume_id)) return match.volume_id;
    }
    return job.volume_id === undefined ? null : job.volume_id;
  }

  function jobMatchesDetailExactScope(detail, job = null) {
    const j = job || (detail && detail.job) || null;
    if (!detail || !j) return false;
    if (
      Number.isInteger(j.run_number) &&
      Number.isInteger(detail.active_run_number) &&
      j.run_number !== detail.active_run_number
    ) {
      return false;
    }
    if (Number.isInteger(j.chapter_id)) return false;
    if (isSingleVolumeProject(detail)) return true;
    const detailVol = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    const jobVol = j.volume_id === undefined ? null : j.volume_id;
    return detailVol === jobVol;
  }

  function jobAppliesToDetailScope(detail, job = null) {
    const j = job || (detail && detail.job) || null;
    if (!detail || !j) return false;
    if (
      Number.isInteger(j.run_number) &&
      Number.isInteger(detail.active_run_number) &&
      j.run_number !== detail.active_run_number
    ) {
      return false;
    }
    if (isSingleVolumeProject(detail)) return true;
    const detailVol = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    if (detailVol === null) return true;
    if (Number.isInteger(j.chapter_id)) {
      const chapters = Array.isArray(detail.chapters) ? detail.chapters : [];
      if (chapters.length > 0) {
        return chapters.some((c) => c && c.id === j.chapter_id);
      }
    }
    const jobVol = resolveJobVolume(detail, j);
    return jobVol === null || detailVol === jobVol;
  }

  function rememberBoundedMap(map, key, value, maxSize = 32) {
    if (map.size >= maxSize && !map.has(key)) {
      const oldest = map.keys().next().value;
      if (oldest !== undefined) map.delete(oldest);
    }
    map.set(key, value);
  }

  function rememberBoundedSet(set, key, maxSize = 32) {
    if (set.size >= maxSize && !set.has(key)) {
      const oldest = set.values().next().value;
      if (oldest !== undefined) set.delete(oldest);
    }
    set.add(key);
  }

  function buildOwnedPrimaryRunKey(projectId, runNumber, volumeId, jobId) {
    const cleanPid = typeof projectId === "string" ? projectId.trim() : "";
    const cleanJobId = typeof jobId === "string" ? jobId.trim() : "";
    if (!cleanPid || !cleanJobId) return null;
    const runPart = Number.isInteger(runNumber) && runNumber > 0 ? String(runNumber) : "";
    return `${cleanPid}|${runPart}|${normalizeVolumeKey(volumeId)}|${cleanJobId}`;
  }

  function extractDetailOwnedRunKey(detail) {
    if (!detail || !detail.id || !detail.job) return null;
    const job = detail.job;
    const jobId = (typeof job.job_id === "string" && job.job_id.trim())
      || (typeof detail.job_id === "string" && detail.job_id.trim())
      || "";
    if (!jobId) return null;
    const detailVol = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    const jobVol = job.volume_id === undefined ? null : job.volume_id;
    if (detailVol !== jobVol) return null;
    const runNum = Number.isInteger(job.run_number)
      ? job.run_number
      : (Number.isInteger(detail.active_run_number) ? detail.active_run_number : null);
    return buildOwnedPrimaryRunKey(detail.id, runNum, detailVol, jobId);
  }

  function hasTerminalPipelineSuccess(detail, ownedEntry) {
    if (!detail || !detail.job) return false;
    if (detail.job.active === true || detail.job.status !== "completed") return false;
    if (Array.isArray(detail.phases) && detail.phases.length > 0) {
      if (ownedEntry && ownedEntry.mode === "single" && ownedEntry.phase) {
        const targetPhase = detail.phases.find((p) => p && p.id === ownedEntry.phase);
        if (targetPhase && targetPhase.state === "done") return true;
      }
      const mergePhase = detail.phases.find((p) => p && p.id === "merge_export");
      if (mergePhase && mergePhase.state === "done") return true;
      if (detail.phases.length >= 5 && detail.phases.every((p) => p && p.state === "done")) return true;
    }
    if (detail.action === "finished" && detail.stats) {
      const included = Number(detail.stats.included_chapters || 0);
      const current = Number(detail.stats.current_audio_chapters || 0);
      return included > 0 && current >= included;
    }
    return false;
  }

  function trackOwnedPrimaryRun(payload, { projectId, volumeId, runNumber, mode, phase }) {
    if (!payload) return null;
    const job = payload.job || {};
    const jobId = (typeof payload.job_id === "string" && payload.job_id.trim())
      || (typeof job.job_id === "string" && job.job_id.trim())
      || "";
    if (!jobId) return null;
    const effectivePid = payload.id || projectId;
    const effectiveVol = job.volume_id !== undefined
      ? job.volume_id
      : (payload.selected_volume_id !== undefined ? payload.selected_volume_id : volumeId);
    const effectiveRun = Number.isInteger(job.run_number)
      ? job.run_number
      : (Number.isInteger(payload.active_run_number) ? payload.active_run_number : runNumber);
    const key = buildOwnedPrimaryRunKey(effectivePid, effectiveRun, effectiveVol, jobId);
    if (!key || state.completedPrimaryRuns.has(key)) return key;
    rememberBoundedMap(state.ownedPrimaryRuns, key, {
      key,
      projectId: effectivePid,
      runNumber: effectiveRun,
      volumeId: effectiveVol === undefined ? null : effectiveVol,
      jobId,
      mode: mode === "single" ? "single" : "continue",
      phase: phase || null,
    });
    return key;
  }

  function maybeCompleteOwnedPrimaryRun(detail, { live = false } = {}) {
    const key = extractDetailOwnedRunKey(detail);
    if (!key) return false;
    const owned = state.ownedPrimaryRuns.get(key);
    if (!owned) return false;
    const job = detail.job || {};
    if (job.active === true) {
      return false;
    }
    // Terminal state reached for this tab's owned run: consume ownership regardless of outcome.
    state.ownedPrimaryRuns.delete(key);
    if (!live || state.completedPrimaryRuns.has(key)) {
      return false;
    }
    if (!hasTerminalPipelineSuccess(detail, owned)) {
      return false;
    }
    rememberBoundedSet(state.completedPrimaryRuns, key);
    if (
      isViewingScope(detail.id, detail.selected_volume_id) &&
      els.primaryActionBtn &&
      typeof els.primaryActionBtn.done === "function"
    ) {
      els.primaryActionBtn.done();
      return true;
    }
    return false;
  }

  function isViewingScope(projectId, volumeId) {
    if (!state.projectDetail || state.selectedProjectId !== projectId) return false;
    if (volumeId === undefined) return true;
    const activeVol = state.selectedVolumeId !== undefined ? state.selectedVolumeId : state.projectDetail.selected_volume_id;
    return activeVol === volumeId;
  }

  // ------------------------------------------------------------------
  // Responsive Drawers (Tablet 768..1019 & Mobile <= 767)
  // ------------------------------------------------------------------

  const DELEGATING_SHADOW_TAGS = new Set([
    "SAKUGA-BUTTON",
    "SAKUGA-TOGGLE",
    "SAKUGA-SELECT",
    "SAKUGA-INPUT",
    "SAKUGA-CHECKBOX",
    "SAKUGA-SLIDER",
    "SAKUGA-TABS",
  ]);

  function isNodeRenderedVisible(node) {
    if (!node || node.isConnected === false || node.hidden) return false;
    if (typeof node.closest === "function" && (node.closest("[hidden]") || node.closest("[inert]"))) {
      return false;
    }
    if (typeof window !== "undefined" && typeof window.getComputedStyle === "function") {
      try {
        const cs = window.getComputedStyle(node);
        if (cs && (cs.display === "none" || cs.visibility === "hidden")) return false;
      } catch (_err) {
        // Ignore stub DOMs.
      }
    }
    if (typeof node.getClientRects === "function") {
      const rects = node.getClientRects();
      if (!rects || rects.length === 0) return false;
    } else if (typeof node.getBoundingClientRect === "function") {
      const rect = node.getBoundingClientRect();
      if (rect && rect.width === 0 && rect.height === 0) return false;
    }
    return true;
  }

  function isTabbableControl(el) {
    if (!el || el.nodeType !== 1) return false;
    if (
      el.disabled === true ||
      (typeof el.hasAttribute === "function" && el.hasAttribute("disabled")) ||
      (typeof el.getAttribute === "function" && el.getAttribute("aria-disabled") === "true")
    ) {
      return false;
    }
    const tag = String(el.tagName || "").toUpperCase();
    if (DELEGATING_SHADOW_TAGS.has(tag)) {
      if (!isNodeRenderedVisible(el)) return false;
      if (el.shadowRoot && typeof el.shadowRoot.querySelector === "function") {
        const inner = el.shadowRoot.querySelector('button, input, select, textarea, [tabindex]:not([tabindex="-1"])');
        if (
          inner &&
          (inner.disabled ||
            (typeof inner.getAttribute === "function" && inner.getAttribute("aria-disabled") === "true"))
        ) {
          return false;
        }
      }
      return true;
    }
    if (tag === "A") {
      if (typeof el.hasAttribute === "function" && !el.hasAttribute("href")) return false;
      if (typeof el.getAttribute === "function" && el.getAttribute("tabindex") === "-1") return false;
      return isNodeRenderedVisible(el);
    }
    if (tag === "BUTTON" || tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") {
      if (tag === "INPUT" && String(el.type || "").toLowerCase() === "hidden") return false;
      if (
        (typeof el.getAttribute === "function" && el.getAttribute("tabindex") === "-1") ||
        (typeof el.tabIndex === "number" && el.tabIndex < 0)
      ) {
        return false;
      }
      return isNodeRenderedVisible(el);
    }
    if (tag === "SUMMARY") {
      return isNodeRenderedVisible(el);
    }
    if (typeof el.hasAttribute === "function" && el.hasAttribute("tabindex")) {
      const ti = Number(el.getAttribute("tabindex"));
      if (!Number.isNaN(ti) && ti >= 0) return isNodeRenderedVisible(el);
    }
    return false;
  }

  function getDrawerTabbables(drawerEl) {
    if (!drawerEl || typeof drawerEl.querySelectorAll !== "function") return [];
    const selector = [
      "a[href]",
      "button",
      "input",
      "select",
      "textarea",
      "summary",
      "[tabindex]",
      "sakuga-button",
      "sakuga-toggle",
      "sakuga-select",
      "sakuga-input",
      "sakuga-checkbox",
      "sakuga-slider",
      "sakuga-tabs",
    ].join(",");
    const candidates = drawerEl.querySelectorAll(selector);
    const out = [];
    for (const el of candidates) {
      if (isTabbableControl(el)) out.push(el);
    }
    return out;
  }

  function getActiveDrawer() {
    if (els.libraryDrawer && els.libraryDrawer.classList && els.libraryDrawer.classList.contains("is-drawer-open")) {
      return els.libraryDrawer;
    }
    if (els.outputPane && els.outputPane.classList && els.outputPane.classList.contains("is-drawer-open")) {
      return els.outputPane;
    }
    return null;
  }

  function hasTopLayerOverlayOverDrawer() {
    if (typeof document.querySelector === "function" && document.querySelector("dialog[open]")) {
      return true;
    }
    if (els.projectContextMenu && !els.projectContextMenu.hidden) {
      return true;
    }
    return false;
  }

  function setDrawerBackgroundInert(activeDrawer) {
    const isLib = activeDrawer === els.libraryDrawer;
    const isOut = activeDrawer === els.outputPane;
    const hasDrawer = isLib || isOut;

    const setElInert = (el, shouldBeInert) => {
      if (!el) return;
      try {
        el.inert = Boolean(shouldBeInert);
      } catch (_err) {
        // Ignore stub DOMs.
      }
      if (typeof el.setAttribute === "function" && typeof el.removeAttribute === "function") {
        if (shouldBeInert) {
          el.setAttribute("aria-hidden", "true");
        } else {
          el.removeAttribute("aria-hidden");
        }
      }
    };

    setElInert(els.skipLink, hasDrawer);
    setElInert(els.mobileTopbar, hasDrawer);
    setElInert(els.readerPane, hasDrawer);
    setElInert(els.libraryDrawer, isOut);
    setElInert(els.projectRail, isOut);
    setElInert(els.chapterPane, isOut);
    setElInert(els.outputPane, isLib);

    const setDialogAttrs = (el, isOpenModal) => {
      if (!el || typeof el.setAttribute !== "function" || typeof el.removeAttribute !== "function") return;
      if (isOpenModal) {
        el.setAttribute("role", "dialog");
        el.setAttribute("aria-modal", "true");
        if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
      } else {
        el.removeAttribute("role");
        el.removeAttribute("aria-modal");
        el.removeAttribute("tabindex");
      }
    };
    setDialogAttrs(els.libraryDrawer, isLib);
    setDialogAttrs(els.outputPane, isOut);
  }

  function focusFirstInDrawer(drawerEl) {
    if (!drawerEl) return;
    const tabbables = getDrawerTabbables(drawerEl);
    if (tabbables.length > 0) {
      safeFocus(tabbables[0]);
    } else {
      safeFocus(drawerEl);
    }
  }

  function closeDrawers({ restoreFocus = false } = {}) {
    if (els.libraryDrawer) els.libraryDrawer.classList.remove("is-drawer-open");
    if (els.outputPane) els.outputPane.classList.remove("is-drawer-open");
    setDrawerBackgroundInert(null);
    if (els.drawerBackdrop) els.drawerBackdrop.hidden = true;
    if (els.railToggleBtn) els.railToggleBtn.setAttribute("aria-expanded", "false");
    if (els.mobileOutputBtn) els.mobileOutputBtn.setAttribute("aria-expanded", "false");
    if (els.outputToggleBtn) els.outputToggleBtn.setAttribute("aria-expanded", "false");
    const opener = state.drawerOpener;
    state.drawerOpener = null;
    if (restoreFocus && opener) {
      safeFocus(opener);
    }
  }

  function toggleLibraryDrawer(opener) {
    if (!els.libraryDrawer) return;
    const willOpen = !els.libraryDrawer.classList.contains("is-drawer-open");
    const player = playerApi();
    if (willOpen && player && typeof player.setVolumePopoverOpen === "function") {
      player.setVolumePopoverOpen(false);
    }
    closeDrawers({ restoreFocus: !willOpen });
    if (willOpen) {
      state.drawerOpener = opener || els.railToggleBtn;
      els.libraryDrawer.classList.add("is-drawer-open");
      if (els.drawerBackdrop) els.drawerBackdrop.hidden = false;
      if (els.railToggleBtn) els.railToggleBtn.setAttribute("aria-expanded", "true");
      setDrawerBackgroundInert(els.libraryDrawer);
      focusFirstInDrawer(els.libraryDrawer);
    }
  }

  function toggleOutputDrawer(opener) {
    if (!els.outputPane) return;
    const willOpen = !els.outputPane.classList.contains("is-drawer-open");
    const player = playerApi();
    if (willOpen && player && typeof player.setVolumePopoverOpen === "function") {
      player.setVolumePopoverOpen(false);
    }
    closeDrawers({ restoreFocus: !willOpen });
    if (willOpen) {
      state.drawerOpener = opener || els.outputToggleBtn || els.mobileOutputBtn;
      els.outputPane.classList.add("is-drawer-open");
      if (els.drawerBackdrop) els.drawerBackdrop.hidden = false;
      if (els.outputToggleBtn) els.outputToggleBtn.setAttribute("aria-expanded", "true");
      if (els.mobileOutputBtn) els.mobileOutputBtn.setAttribute("aria-expanded", "true");
      setDrawerBackgroundInert(els.outputPane);
      focusFirstInDrawer(els.outputPane);
    }
  }

  // ------------------------------------------------------------------
  // Global Readiness & Project Rail
  // ------------------------------------------------------------------

  function renderGlobalReadiness() {
    const status = state.status;
    if (!status || !status.readiness) return;
    const r = status.readiness;
    const stateCls = !r.all_configured ? "state-missing" : (r.all_verified ? "state-verified" : "state-configured");
    if (els.readinessDot) els.readinessDot.className = `status-dot rail-status-dot ${stateCls}`;
    if (els.mobileReadinessDot) els.mobileReadinessDot.className = `status-dot ${stateCls}`;
    if (status.max_upload_mb && els.createUploadHint) {
      els.createUploadHint.textContent = t("Hỗ trợ .epub và .pdf có lớp văn bản (tối đa {mb} MB).", {
        mb: uiNumber(status.max_upload_mb),
      });
    }
  }

  function createDocSvg() {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("class", "rail-project-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.6");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const p1 = document.createElementNS(NS, "path");
    p1.setAttribute("d", "M5.5 3.5h6.5l3 3v10a1 1 0 0 1-1 1h-8.5a1 1 0 0 1-1-1v-12a1 1 0 0 1 1-1z");
    const p2 = document.createElementNS(NS, "path");
    p2.setAttribute("d", "M7.5 10h5M7.5 13h3.5");
    svg.appendChild(p1);
    svg.appendChild(p2);
    return svg;
  }

  function createPageSvg() {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("class", "chapter-item-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.4");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const rect = document.createElementNS(NS, "rect");
    rect.setAttribute("x", "3");
    rect.setAttribute("y", "2.2");
    rect.setAttribute("width", "10");
    rect.setAttribute("height", "11.6");
    rect.setAttribute("rx", "1.6");
    const line = document.createElementNS(NS, "path");
    line.setAttribute("d", "M5.6 5.5h4.8M5.6 8h4.8M5.6 10.5h3");
    svg.appendChild(rect);
    svg.appendChild(line);
    return svg;
  }

  async function openProjectWithRememberedVolume(projectId, opts = {}) {
    const remembered = loadRememberedVolume(projectId);
    const loadPromise = loadProject(projectId, remembered, opts);
    const attemptSeq = state.loadRequestSeq;
    try {
      return await loadPromise;
    } catch (err) {
      if (attemptSeq !== state.loadRequestSeq) {
        return null;
      }
      if (err && err.code === "invalid_volume" && remembered !== undefined) {
        forgetProjectVolume(projectId);
        return await loadProject(projectId, undefined, opts);
      }
      throw err;
    }
  }

  async function reloadActiveProject(projectId) {
    const preserveVolumeId = state.selectedVolumeId;
    const prevDetail = state.projectDetail;
    const rawTargetVolumeId = preserveVolumeId !== undefined
      ? preserveVolumeId
      : (prevDetail && prevDetail.id === projectId ? prevDetail.selected_volume_id : undefined);
    const targetVolumeId = parsePositiveVolumeId(rawTargetVolumeId) ?? undefined;
    const loadPromise = loadProject(projectId, targetVolumeId, { silent: true, preserveView: true });
    const attemptSeq = state.loadRequestSeq;
    refreshStatus().catch(() => {});
    refreshProjects().catch(() => {});
    try {
      await loadPromise;
    } catch (err) {
      if (attemptSeq !== state.loadRequestSeq) {
        return;
      }
      if (err && err.code === "invalid_volume" && targetVolumeId !== undefined) {
        forgetProjectVolume(projectId);
        try {
          await loadProject(projectId, undefined, { silent: true, preserveView: true });
          return;
        } catch (fallbackErr) {
          showToast((fallbackErr && fallbackErr.message) || t("Không thể tải lại dự án."), "error");
          return;
        }
      }
      showToast((err && err.message) || t("Không thể tải lại dự án."), "error");
    }
  }

  function isProjectBusy(projectId) {
    if (!projectId) return false;
    const summary = state.projects.find((p) => p && p.id === projectId);
    if (summary && summary.job_active) return true;
    if (state.projectDetail && state.projectDetail.id === projectId && state.projectDetail.job && state.projectDetail.job.active) {
      return true;
    }
    if (state.busyUpload && (state.pendingAppendProjectId === projectId || state.selectedProjectId === projectId)) {
      return true;
    }
    return false;
  }

  function resolveProjectContextTarget(projectId, fallbackTitle = "", opener = null) {
    if (!projectId) return null;
    const summary = state.projects.find((p) => p && p.id === projectId);
    const title = (summary && summary.title)
      || (state.projectDetail && state.projectDetail.id === projectId && state.projectDetail.title)
      || fallbackTitle
      || projectId;
    return {
      id: projectId,
      title: String(title),
      opener: opener || null,
    };
  }

  function closeProjectContextMenu({ restoreFocus = false } = {}) {
    const menu = els.projectContextMenu;
    const prev = state.contextMenuTarget;
    state.contextMenuTarget = null;
    if (!menu || menu.hidden) return;
    menu.hidden = true;
    if (restoreFocus && prev && prev.opener && prev.opener.isConnected !== false) {
      safeFocus(prev.opener);
    }
  }

  function positionProjectContextMenu(menu, { clientX = null, clientY = null, anchorEl = null } = {}) {
    if (!menu || !menu.style) return;
    const vw = typeof window !== "undefined" && Number.isFinite(window.innerWidth) ? window.innerWidth : 1280;
    const vh = typeof window !== "undefined" && Number.isFinite(window.innerHeight) ? window.innerHeight : 720;
    const margin = 8;
    const rect = typeof menu.getBoundingClientRect === "function"
      ? menu.getBoundingClientRect()
      : { width: 196, height: 112 };
    const menuW = Math.max(160, Math.min(rect.width || 196, vw - margin * 2));
    const menuH = Math.max(84, Math.min(rect.height || 112, vh - margin * 2));

    let x = margin;
    let y = margin;
    if (Number.isFinite(clientX) && Number.isFinite(clientY) && (clientX > 0 || clientY > 0)) {
      x = clientX;
      y = clientY;
      if (x + menuW > vw - margin) {
        x = Math.max(margin, clientX - menuW);
      }
      if (y + menuH > vh - margin) {
        y = Math.max(margin, clientY - menuH);
      }
    } else if (anchorEl && typeof anchorEl.getBoundingClientRect === "function") {
      const ar = anchorEl.getBoundingClientRect();
      x = ar.right + 6;
      if (x + menuW > vw - margin) {
        x = Math.max(margin, ar.left - menuW - 6);
      }
      y = ar.top;
    }

    const clampedX = Math.max(margin, Math.min(x, Math.max(margin, vw - menuW - margin)));
    const clampedY = Math.max(margin, Math.min(y, Math.max(margin, vh - menuH - margin)));
    menu.style.left = `${Math.round(clampedX)}px`;
    menu.style.top = `${Math.round(clampedY)}px`;
  }

  function syncProjectContextMenuState() {
    const menu = els.projectContextMenu;
    const target = state.contextMenuTarget;
    if (!menu || menu.hidden || !target) return;

    const latest = resolveProjectContextTarget(target.id, target.title, target.opener);
    const existsInList = state.projects.length === 0 || state.projects.some((p) => p && p.id === target.id);
    if (!latest || !existsInList) {
      closeProjectContextMenu({ restoreFocus: false });
      return;
    }
    target.title = latest.title;
    if (typeof menu.setAttribute === "function") {
      menu.setAttribute("aria-label", t("Tùy chọn dự án"));
    }
    if (els.projectContextMenuTitle) {
      els.projectContextMenuTitle.textContent = target.title;
      els.projectContextMenuTitle.title = target.title;
    }
    const targetJobBusy = isProjectBusy(target.id);
    const disabled = Boolean(targetJobBusy || state.renameBusy || state.deleteBusy);
    if (els.projectContextRenameBtn) {
      els.projectContextRenameBtn.disabled = disabled;
      els.projectContextRenameBtn.dataset.projectId = target.id;
      const renameText = t("Đổi tên");
      if (els.projectContextRenameBtn.textContent !== renameText) {
        els.projectContextRenameBtn.textContent = renameText;
      }
    }
    if (els.projectContextDeleteBtn) {
      els.projectContextDeleteBtn.disabled = disabled;
      els.projectContextDeleteBtn.dataset.projectId = target.id;
      const deleteText = t("Xóa dự án");
      if (els.projectContextDeleteBtn.textContent !== deleteText) {
        els.projectContextDeleteBtn.textContent = deleteText;
      }
    }
    if (els.projectContextMenuBusyNote) {
      els.projectContextMenuBusyNote.hidden = !targetJobBusy;
      const busyText = t("Dự án đang chạy tác vụ nền.");
      if (els.projectContextMenuBusyNote.textContent !== busyText) {
        els.projectContextMenuBusyNote.textContent = busyText;
      }
    }
  }

  function openProjectContextMenu({ id, title, opener = null, clientX = null, clientY = null, focusFirst = true } = {}) {
    const menu = els.projectContextMenu;
    if (!menu || !id) return;
    const resolved = resolveProjectContextTarget(id, title, opener);
    if (!resolved) return;

    state.contextMenuTarget = resolved;
    state.contextMenuOpenedAt = Date.now();
    menu.hidden = false;
    menu.dataset.projectId = resolved.id;
    syncProjectContextMenuState();
    positionProjectContextMenu(menu, { clientX, clientY, anchorEl: resolved.opener });

    if (focusFirst) {
      const items = [els.projectContextRenameBtn, els.projectContextDeleteBtn].filter(Boolean);
      const firstEnabled = items.find((item) => !item.disabled);
      if (firstEnabled) {
        safeFocus(firstEnabled);
      } else if (items[0]) {
        if (typeof menu.setAttribute === "function") menu.setAttribute("tabindex", "-1");
        safeFocus(menu);
      }
    }
  }

  function isSuppressedLongPressEvent(event) {
    const pending = state.pendingLongPressRelease;
    if (!pending || !pending.el) return false;
    const now = Date.now();
    const activeHold = pending.releasedAt === 0;
    const withinReleaseWindow = pending.releasedAt > 0 && now <= pending.suppressUntil;
    if (!activeHold && !withinReleaseWindow) {
      state.pendingLongPressRelease = null;
      return false;
    }
    const target = event && event.target ? event.target : null;
    if (!target) return false;
    return Boolean(
      target === pending.el ||
      (typeof pending.el.contains === "function" && pending.el.contains(target)),
    );
  }

  function bindProjectContextTriggers(el, getTarget) {
    if (!el || typeof el.addEventListener !== "function") return;
    let pressTimer = null;
    let startX = 0;
    let startY = 0;
    let activePointerId = null;

    const clearPressTimer = () => {
      if (pressTimer !== null) {
        window.clearTimeout(pressTimer);
        pressTimer = null;
      }
      activePointerId = null;
    };

    const markLongPressReleased = () => {
      const pending = state.pendingLongPressRelease;
      if (pending && pending.el === el && pending.releasedAt === 0) {
        const now = Date.now();
        pending.releasedAt = now;
        pending.suppressUntil = now + 900;
        if (el.dataset) el.dataset.suppressClickUntil = String(now + 900);
      }
    };

    el.addEventListener("contextmenu", (event) => {
      clearPressTimer();
      const target = getTarget();
      if (!target || !target.id) return;
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (event && typeof event.stopPropagation === "function") event.stopPropagation();
      const suppressUntil = Number((el.dataset && el.dataset.suppressClickUntil) || 0);
      const pending = state.pendingLongPressRelease;
      const isDuplicateLongPressMenu = Boolean(
        ((pending && pending.el === el) || suppressUntil > Date.now()) &&
        els.projectContextMenu &&
        !els.projectContextMenu.hidden &&
        state.contextMenuTarget &&
        state.contextMenuTarget.id === target.id,
      );
      if (isDuplicateLongPressMenu) {
        return;
      }
      openProjectContextMenu({
        id: target.id,
        title: target.title,
        opener: el,
        clientX: event ? event.clientX : null,
        clientY: event ? event.clientY : null,
        focusFirst: true,
      });
    });

    el.addEventListener("keydown", (event) => {
      if (!event) return;
      const isContextKey = event.key === "ContextMenu" || (event.key === "F10" && event.shiftKey);
      if (!isContextKey) return;
      const target = getTarget();
      if (!target || !target.id) return;
      if (typeof event.preventDefault === "function") event.preventDefault();
      if (typeof event.stopPropagation === "function") event.stopPropagation();
      openProjectContextMenu({
        id: target.id,
        title: target.title,
        opener: el,
        focusFirst: true,
      });
    });

    el.addEventListener("pointerdown", (event) => {
      if (!event) return;
      const pType = String(event.pointerType || "");
      if (pType !== "touch" && pType !== "pen") return;
      if (event.isPrimary === false) return;
      const target = getTarget();
      if (!target || !target.id) return;
      clearPressTimer();
      startX = Number(event.clientX) || 0;
      startY = Number(event.clientY) || 0;
      activePointerId = event.pointerId;
      pressTimer = window.setTimeout(() => {
        pressTimer = null;
        const heldPointerId = activePointerId;
        activePointerId = null;
        const freshTarget = getTarget();
        if (!freshTarget || !freshTarget.id) return;
        state.pendingLongPressRelease = {
          el,
          pointerId: heldPointerId,
          releasedAt: 0,
          suppressUntil: 0,
        };
        if (el.dataset) el.dataset.suppressClickUntil = String(Date.now() + 2000);
        openProjectContextMenu({
          id: freshTarget.id,
          title: freshTarget.title,
          opener: el,
          clientX: startX,
          clientY: startY,
          focusFirst: true,
        });
      }, 480);
    });

    el.addEventListener("pointermove", (event) => {
      if (pressTimer === null || !event) return;
      if (activePointerId !== null && event.pointerId !== activePointerId) return;
      const dx = (Number(event.clientX) || 0) - startX;
      const dy = (Number(event.clientY) || 0) - startY;
      if (Math.hypot(dx, dy) > 10) {
        clearPressTimer();
      }
    });

    el.addEventListener("touchend", (event) => {
      clearPressTimer();
      const pending = state.pendingLongPressRelease;
      if (pending && pending.el === el) {
        markLongPressReleased();
        if (event && event.cancelable && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
      }
    }, { passive: false });

    el.addEventListener("touchcancel", () => {
      clearPressTimer();
      markLongPressReleased();
    });

    for (const evName of ["pointerup", "pointercancel"]) {
      el.addEventListener(evName, () => {
        clearPressTimer();
        markLongPressReleased();
      });
    }
    el.addEventListener("pointerleave", () => {
      clearPressTimer();
    });
  }

  function setProjectRenameDialogBusy(busy) {
    const isBusy = Boolean(busy);
    setButtonDisabled(els.projectRenameSaveBtn, isBusy);
    setButtonDisabled(els.projectRenameCancelBtn, isBusy);
    if (els.projectRenameInput) els.projectRenameInput.disabled = isBusy;
  }

  function openProjectRenameDialog(target, opener = null) {
    if (!els.projectRenameDialog || !target || !target.id) return;
    if (isProjectBusy(target.id)) {
      showToast(t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi tên."), "error");
      return;
    }
    const resolved = resolveProjectContextTarget(target.id, target.title, opener);
    state.pendingRenameProject = { id: resolved.id, title: resolved.title };
    state.projectRenameErrorSource = null;
    if (els.projectRenameInput) {
      els.projectRenameInput.value = resolved.title;
      els.projectRenameInput.disabled = false;
    }
    if (els.projectRenameError) {
      els.projectRenameError.textContent = "";
      els.projectRenameError.hidden = true;
    }
    setProjectRenameDialogBusy(false);
    openModalWithReturnFocus(els.projectRenameDialog, {
      opener: opener || resolved.opener,
      initialFocus: els.projectRenameInput,
    });
    if (els.projectRenameInput && typeof els.projectRenameInput.select === "function") {
      try {
        els.projectRenameInput.select();
      } catch (_err) {
        // Ignore select errors in non-browser harnesses.
      }
    }
  }

  async function handleProjectRenameSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.renameBusy) return;
    const pending = state.pendingRenameProject;
    if (!pending || !pending.id) return;

    const nextTitle = String((els.projectRenameInput && els.projectRenameInput.value) || "").trim();
    if (!nextTitle) {
      state.projectRenameErrorSource = { key: "Tên dự án không được để trống." };
      if (els.projectRenameError) {
        els.projectRenameError.textContent = t(state.projectRenameErrorSource.key);
        els.projectRenameError.hidden = false;
      }
      safeFocus(els.projectRenameInput);
      return;
    }
    if (isProjectBusy(pending.id)) {
      state.projectRenameErrorSource = {
        key: "Dự án đang chạy tác vụ nền. Hãy đợi hoàn tất hoặc tạm dừng trước khi đổi tên.",
      };
      if (els.projectRenameError) {
        els.projectRenameError.textContent = t(state.projectRenameErrorSource.key);
        els.projectRenameError.hidden = false;
      }
      return;
    }

    state.projectRenameErrorSource = null;
    if (els.projectRenameError) {
      els.projectRenameError.textContent = "";
      els.projectRenameError.hidden = true;
    }
    state.renameBusy = true;
    setProjectRenameDialogBusy(true);

    try {
      const result = await apiRequest(`/api/projects/${encodeURIComponent(pending.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: nextTitle,
          expected_title: pending.title,
        }),
      });
      const savedTitle = (result && typeof result.title === "string" && result.title.trim())
        ? result.title.trim()
        : nextTitle;
      for (const item of state.projects) {
        if (item && item.id === pending.id) {
          item.title = savedTitle;
        }
      }
      renderProjectList();

      if (state.projectDetail && state.projectDetail.id === pending.id && state.selectedProjectId === pending.id) {
        state.projectDetail.title = savedTitle;
        renderReaderHeader(state.projectDetail, getSelectedChapter(state.projectDetail));
      }

      await refreshProjects().catch(() => {});
      if (state.selectedProjectId === pending.id && state.projectDetail && state.projectDetail.id === pending.id) {
        await loadProject(pending.id, state.selectedVolumeId, {
          silent: true,
          background: true,
          preserveView: true,
        }).catch(() => {});
      }

      state.renameBusy = false;
      setProjectRenameDialogBusy(false);
      state.pendingRenameProject = null;
      state.projectRenameErrorSource = null;
      closeModalAndRestoreFocus(els.projectRenameDialog);

      showToast(t('Đã đổi tên dự án thành "{title}".', { title: savedTitle }), "success", 3200);
    } catch (err) {
      const serverMsg = err && err.message;
      state.projectRenameErrorSource = serverMsg ? null : { key: "Không thể đổi tên dự án." };
      const msg = serverMsg || t("Không thể đổi tên dự án.");
      if (els.projectRenameError) {
        els.projectRenameError.textContent = msg;
        els.projectRenameError.hidden = false;
      }
      if (err && (err.code === "stale_title" || err.code === "project_busy" || err.status === 409)) {
        refreshProjects().catch(() => {});
      }
    } finally {
      state.renameBusy = false;
      setProjectRenameDialogBusy(false);
    }
  }

  function setProjectDeleteDialogBusy(busy) {
    const isBusy = Boolean(busy);
    setButtonDisabled(els.projectDeleteConfirmBtn, isBusy);
    setButtonDisabled(els.projectDeleteCancelBtn, isBusy);
  }

  function openProjectDeleteDialog(target, opener = null) {
    if (!els.projectDeleteDialog || !target || !target.id) return;
    if (isProjectBusy(target.id)) {
      showToast(t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi xóa."), "error");
      return;
    }
    const resolved = resolveProjectContextTarget(target.id, target.title, opener);
    state.pendingDeleteProject = { id: resolved.id, title: resolved.title };
    state.projectDeleteErrorSource = null;
    if (els.projectDeleteProjectName) {
      els.projectDeleteProjectName.textContent = resolved.title;
    }
    if (els.projectDeleteError) {
      els.projectDeleteError.textContent = "";
      els.projectDeleteError.hidden = true;
    }
    setProjectDeleteDialogBusy(false);
    openModalWithReturnFocus(els.projectDeleteDialog, {
      opener: opener || resolved.opener,
      initialFocus: els.projectDeleteCancelBtn,
    });
  }

  async function handleProjectDeleteSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.deleteBusy) return;
    const pending = state.pendingDeleteProject;
    if (!pending || !pending.id) return;

    if (isProjectBusy(pending.id)) {
      state.projectDeleteErrorSource = {
        key: "Dự án đang chạy tác vụ nền. Hãy đợi hoàn tất hoặc tạm dừng trước khi xóa.",
      };
      if (els.projectDeleteError) {
        els.projectDeleteError.textContent = t(state.projectDeleteErrorSource.key);
        els.projectDeleteError.hidden = false;
      }
      return;
    }

    state.projectDeleteErrorSource = null;
    if (els.projectDeleteError) {
      els.projectDeleteError.textContent = "";
      els.projectDeleteError.hidden = true;
    }
    state.deleteBusy = true;
    setProjectDeleteDialogBusy(true);
    if (state.projectDetail) {
      renderSelectedPhasePanel(state.projectDetail);
    }

    // Release active MP3 file handles ONLY if the player holds audio for this exact project.
    const player = playerApi();
    if (player && typeof player.releaseForProject === "function") {
      player.releaseForProject(pending.id);
    }

    try {
      await apiRequest(`/api/projects/${encodeURIComponent(pending.id)}`, {
        method: "DELETE",
      });

      const deletedId = pending.id;
      const deletedTitle = pending.title;
      state.pendingDeleteProject = null;
      state.projectDeleteErrorSource = null;

      forgetProjectVolume(deletedId);
      try {
        if (window.localStorage.getItem("story_audiobook_last_project") === deletedId) {
          rememberProject(null);
        }
      } catch (_err) {
        // Ignore storage errors.
      }
      if (state.revealedChapterActionKey && state.revealedChapterActionKey.startsWith(`${deletedId}|`)) {
        state.revealedChapterActionKey = "";
      }

      await refreshProjects();
      state.deleteBusy = false;
      setProjectDeleteDialogBusy(false);
      closeModalAndRestoreFocus(els.projectDeleteDialog, { restoreFocus: false });

      const deletedWasCurrent = Boolean(
        state.selectedProjectId === deletedId ||
        state.pendingProjectId === deletedId ||
        (state.projectDetail && state.projectDetail.id === deletedId),
      );

      if (deletedWasCurrent) {
        stopPolling();
        state.loadRequestSeq += 1;
        state.pollSeq += 1;
        state.projectDetail = null;
        state.selectedProjectId = null;
        state.pendingProjectId = null;
        state.selectedChapterId = null;
        state.selectedVolumeId = undefined;
        state.voicesData = null;
        state.runsData = null;
        if (state.projects.length > 0) {
          const nextId = state.projects[0].id;
          await openProjectWithRememberedVolume(nextId, { silent: true }).catch(() => {});
          const nextEntry = projectRowCache.get(nextId);
          safeFocus((nextEntry && nextEntry.btn) || els.projectTitle || els.createProjectBtn);
        } else {
          renderEmptyWorkspace();
          safeFocus(els.createProjectBtn);
        }
      } else {
        // Non-selected project was deleted: preserve current project/volume/chapter completely.
        const currentEntry = state.selectedProjectId ? projectRowCache.get(state.selectedProjectId) : null;
        safeFocus((currentEntry && currentEntry.btn) || els.createProjectBtn);
      }

      showToast(t('Đã xóa dự án "{title}".', { title: deletedTitle }), "success", 3500);
    } catch (err) {
      const serverMsg = err && err.message;
      state.projectDeleteErrorSource = serverMsg ? null : { key: "Không thể xóa dự án." };
      const msg = serverMsg || t("Không thể xóa dự án.");
      if (els.projectDeleteError) {
        els.projectDeleteError.textContent = msg;
        els.projectDeleteError.hidden = false;
      }
      if (err && err.status === 404) {
        refreshProjects().catch(() => {});
      }
    } finally {
      state.deleteBusy = false;
      setProjectDeleteDialogBusy(false);
      if (state.projectDetail) {
        renderSelectedPhasePanel(state.projectDetail);
        renderVolumeAndChapters(state.projectDetail);
        renderReaderChapterInclusion(state.projectDetail, getSelectedChapter(state.projectDetail));
      }
    }
  }

  function handleProjectTileClick(projectId) {
    if (!projectId) return;
    if (state.deleteBusy && state.pendingDeleteProject && state.pendingDeleteProject.id === projectId) {
      return;
    }
    closeProjectContextMenu();
    const isActiveProject = Boolean(
      state.selectedProjectId === projectId &&
      state.projectDetail &&
      state.projectDetail.id === projectId,
    );
    if (isActiveProject) {
      reloadActiveProject(projectId);
      return;
    }
    openProjectWithRememberedVolume(projectId).catch((err) => showToast(err.message, "error"));
  }

  const projectRowCache = new Map();
  const chapterRowCache = new Map();
  const keyboardBoundContainers = new WeakSet();

  function bindVerticalChoiceKeyboard(container, itemSelector) {
    if (!container || typeof container.addEventListener !== "function" || keyboardBoundContainers.has(container)) {
      return;
    }
    keyboardBoundContainers.add(container);
    container.addEventListener("keydown", (e) => {
      if (!e || (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "Home" && e.key !== "End")) {
        return;
      }
      if (typeof container.querySelectorAll !== "function") return;
      const items = Array.from(container.querySelectorAll(itemSelector)).filter((el) => !el.disabled);
      if (items.length < 2) return;
      const current = e.target && typeof e.target.closest === "function" ? e.target.closest(itemSelector) : null;
      const idx = items.indexOf(current);
      if (idx < 0) return;
      let nextIdx = idx;
      if (e.key === "ArrowDown") nextIdx = (idx + 1) % items.length;
      else if (e.key === "ArrowUp") nextIdx = (idx - 1 + items.length) % items.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = items.length - 1;
      if (nextIdx !== idx) {
        e.preventDefault();
        safeFocus(items[nextIdx]);
      }
    });
  }

  function createProjectChoiceEntry(projectId) {
    const row = document.createElement("sakuga-choice-row");
    row.className = "rail-project-choice";
    row.setAttribute("role", "presentation");
    row.dataset.projectKey = projectId;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rail-project-tile";
    btn.setAttribute("role", "option");
    btn.dataset.projectId = projectId;
    btn.addEventListener("click", (event) => {
      const suppressUntil = Number((btn.dataset && btn.dataset.suppressClickUntil) || 0);
      if (suppressUntil > Date.now()) {
        delete btn.dataset.suppressClickUntil;
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (event && typeof event.stopImmediatePropagation === "function") event.stopImmediatePropagation();
        return;
      }
      const pid = btn.dataset.projectId;
      closeProjectContextMenu();
      closeDrawers();
      handleProjectTileClick(pid);
    });
    bindProjectContextTriggers(btn, () => resolveProjectContextTarget(
      btn.dataset.projectId,
      btn.dataset.projectTitle || btn.dataset.projectId,
      btn,
    ));

    btn.appendChild(createDocSvg());

    const code = document.createElement("span");
    code.className = "rail-project-code";
    btn.appendChild(code);

    row.appendChild(btn);
    return { row, btn, code, runningDot: null };
  }

  function updateProjectChoiceEntry(entry, item, { isSelected, isPending }) {
    const { btn, code } = entry;
    const displayTitle = item.title || item.id;
    const nextClass = isSelected
      ? "rail-project-tile is-active"
      : (isPending ? "rail-project-tile is-pending" : "rail-project-tile");
    if (btn.className !== nextClass) btn.className = nextClass;
    btn.setAttribute("aria-selected", isSelected ? "true" : "false");
    if (isSelected) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
    if (isPending) {
      btn.setAttribute("aria-busy", "true");
    } else {
      btn.removeAttribute("aria-busy");
    }
    btn.setAttribute("aria-label", displayTitle);
    btn.title = isSelected
      ? t("{title} — Đang mở (bấm để tải lại)", { title: displayTitle })
      : displayTitle;
    btn.dataset.projectId = item.id;
    btn.dataset.projectTitle = displayTitle;
    const nextCode = shortProjectCode(displayTitle);
    if (code.textContent !== nextCode) code.textContent = nextCode;

    if (item.job_active) {
      if (!entry.runningDot) {
        const dot = document.createElement("span");
        dot.className = "rail-project-running-dot";
        dot.setAttribute("aria-hidden", "true");
        btn.appendChild(dot);
        entry.runningDot = dot;
      }
    } else if (entry.runningDot) {
      if (entry.runningDot.parentNode && typeof entry.runningDot.parentNode.removeChild === "function") {
        entry.runningDot.parentNode.removeChild(entry.runningDot);
      }
      entry.runningDot = null;
    }
  }

  function renderProjectList() {
    if (!els.projectList) return;
    bindVerticalChoiceKeyboard(els.projectList, ".rail-project-tile");
    const activeEl = typeof document !== "undefined" ? document.activeElement : null;
    const focusedTile = (
      activeEl &&
      typeof activeEl.closest === "function"
    ) ? activeEl.closest("#project-list .rail-project-tile") : null;
    const focusedProjectId = (focusedTile && focusedTile.dataset) ? focusedTile.dataset.projectId : null;

    const committedProjectId = state.projectDetail
      ? state.projectDetail.id
      : (state.pendingProjectId ? null : state.selectedProjectId);
    const pendingId = state.pendingProjectId && state.pendingProjectId !== committedProjectId
      ? state.pendingProjectId
      : null;

    const canReconcile = (
      typeof els.projectList.insertBefore === "function" &&
      typeof els.projectList.removeChild === "function"
    );

    if (!canReconcile) {
      projectRowCache.clear();
      els.projectList.textContent = "";
      for (const item of state.projects) {
        const entry = createProjectChoiceEntry(item.id);
        updateProjectChoiceEntry(entry, item, {
          isSelected: item.id === committedProjectId,
          isPending: item.id === pendingId,
        });
        els.projectList.appendChild(entry.row);
      }
      return;
    }

    const nextIds = new Set();
    const orderedRows = [];
    let focusTarget = null;
    for (const item of state.projects) {
      nextIds.add(item.id);
      let entry = projectRowCache.get(item.id);
      if (!entry) {
        entry = createProjectChoiceEntry(item.id);
        projectRowCache.set(item.id, entry);
      }
      updateProjectChoiceEntry(entry, item, {
        isSelected: item.id === committedProjectId,
        isPending: item.id === pendingId,
      });
      orderedRows.push(entry.row);
      if (focusedProjectId && focusedProjectId === item.id) {
        focusTarget = entry.btn;
      }
    }

    for (const [id, entry] of Array.from(projectRowCache.entries())) {
      if (!nextIds.has(id)) {
        if (entry.row.parentNode === els.projectList) {
          els.projectList.removeChild(entry.row);
        }
        projectRowCache.delete(id);
      }
    }

    for (let i = 0; i < orderedRows.length; i += 1) {
      const desired = orderedRows[i];
      const current = els.projectList.children[i] || null;
      if (current !== desired) {
        els.projectList.insertBefore(desired, current);
      }
    }

    if (focusTarget && typeof document !== "undefined" && document.activeElement !== focusTarget) {
      safeFocus(focusTarget);
    }
    syncProjectContextMenuState();
  }

  // ------------------------------------------------------------------
  // Project Detail, Chapters, 5-Phase Strip & Output Pane Rendering
  // ------------------------------------------------------------------

  function getSelectedChapter(detail) {
    if (!detail || !Array.isArray(detail.chapters) || detail.chapters.length === 0) return null;
    if (state.selectedChapterId !== null) {
      const match = detail.chapters.find((c) => c.id === state.selectedChapterId);
      if (match) return match;
    }
    return detail.chapters[0];
  }

  function formatChapterMeta(ch) {
    const metaParts = [];
    const durStr = formatDurationMs(ch.duration_ms);
    if (durStr) metaParts.push(durStr);
    const wordsStr = formatWordCount(ch.word_count);
    if (wordsStr) metaParts.push(wordsStr);
    if (ch.audio_stale || ch.must_rebuild || ch.needs_rebuild) {
      metaParts.push(t("Cần tạo lại"));
    } else if (!durStr) {
      if (ch.audio_ready) metaParts.push(t("MP3 sẵn sàng"));
      else if (ch.audio_merged_only) metaParts.push(t("Trong MP3 gộp"));
      else if (ch.translation_state === "complete") metaParts.push(t("Đã dịch"));
    }
    if (ch.needs_review || Number(ch.review_count || 0) > 0) {
      metaParts.push(t("Cần xem lại"));
    }
    return metaParts.join(" · ");
  }

  function buildChapterScopeKey(detailOrScope, chapterId) {
    if (!detailOrScope || !Number.isInteger(chapterId)) return "";
    const pid = detailOrScope.id || detailOrScope.projectId || "";
    if (!pid) return "";
    const runNum = Number.isInteger(detailOrScope.active_run_number)
      ? detailOrScope.active_run_number
      : (Number.isInteger(detailOrScope.runNumber) && detailOrScope.runNumber > 0 ? detailOrScope.runNumber : 1);
    const rawVol = detailOrScope.selected_volume_id !== undefined
      ? detailOrScope.selected_volume_id
      : (detailOrScope.scopeVolumeId !== undefined ? detailOrScope.scopeVolumeId : null);
    const volTag = rawVol === null || rawVol === undefined ? "all" : String(rawVol);
    return `${pid}|${runNum}|${volTag}|${chapterId}`;
  }

  function isViewingExactChapterScope({ projectId, runNumber, scopeVolumeId }) {
    const cur = state.projectDetail;
    if (!cur || !projectId || cur.id !== projectId || state.selectedProjectId !== projectId) return false;
    if (state.scopeTransitioning) return false;
    const curRun = Number.isInteger(cur.active_run_number) ? cur.active_run_number : 1;
    const targetRun = Number.isInteger(runNumber) && runNumber > 0 ? runNumber : curRun;
    if (curRun !== targetRun) return false;
    const curVol = state.selectedVolumeId !== undefined
      ? state.selectedVolumeId
      : (cur.selected_volume_id === undefined ? null : cur.selected_volume_id);
    const targetVol = scopeVolumeId === undefined ? null : scopeVolumeId;
    return curVol === targetVol;
  }

  function isChapterInclusionDisabled(detail) {
    if (!detail || !detail.id) return true;
    return Boolean(
      state.scopeTransitioning ||
      state.busyUpload ||
      state.deleteBusy ||
      state.renameBusy ||
      state.chapterInclusionBusy ||
      (detail.job && detail.job.active),
    );
  }

  function configureChapterInclusionControl(btn, actionWrap, { detail, ch }) {
    if (!btn || !detail || !ch) return;
    const isExcluded = ch.included === false;
    const nextIncluded = isExcluded;
    const label = isExcluded ? t("Đưa vào lại") : t("Bỏ qua chương");
    const disabled = isChapterInclusionDisabled(detail);
    const runNum = Number.isInteger(detail.active_run_number) && detail.active_run_number > 0
      ? detail.active_run_number
      : "";
    const chapterVolId = parsePositiveVolumeId(ch.volume_id) ?? parsePositiveVolumeId(detail.selected_volume_id);
    const scopeVolVal = detail.selected_volume_id === null || detail.selected_volume_id === undefined
      ? ""
      : String(detail.selected_volume_id);

    btn.dataset.projectId = detail.id;
    btn.dataset.chapterId = String(ch.id);
    btn.dataset.runNumber = String(runNum);
    btn.dataset.volumeId = chapterVolId !== null ? String(chapterVolId) : "";
    btn.dataset.scopeVolumeId = scopeVolVal;
    btn.dataset.nextIncluded = nextIncluded ? "true" : "false";
    btn.dataset.chapterTitle = ch.title || "";
    if (btn.textContent !== label) btn.textContent = label;
    btn.disabled = disabled;
    const ariaLabel = isExcluded
      ? t("Đưa vào lại Chương {index}: {title}", { index: ch.index, title: ch.title })
      : t("Bỏ qua Chương {index}: {title}", { index: ch.index, title: ch.title });
    btn.setAttribute("aria-label", ariaLabel);
    btn.title = disabled && detail.job && detail.job.active
      ? t("Dự án đang chạy tác vụ nền — hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương.")
      : ariaLabel;
    if (actionWrap && actionWrap.classList) {
      actionWrap.classList.toggle("is-restore", isExcluded);
    }
  }

  function readChapterInclusionTarget(btn) {
    if (!btn || !btn.dataset) return null;
    const projectId = String(btn.dataset.projectId || "").trim();
    const chapterId = Number(btn.dataset.chapterId);
    if (!projectId || !Number.isInteger(chapterId) || chapterId <= 0) return null;
    const rawRun = btn.dataset.runNumber;
    const parsedRun = rawRun && /^\d+$/.test(rawRun) ? Number(rawRun) : null;
    const volumeId = parsePositiveVolumeId(btn.dataset.volumeId);
    const rawScopeVol = btn.dataset.scopeVolumeId;
    const scopeVolumeId = rawScopeVol ? parsePositiveVolumeId(rawScopeVol) : null;
    const included = btn.dataset.nextIncluded === "true";
    return {
      projectId,
      chapterId,
      runNumber: parsedRun,
      volumeId,
      scopeVolumeId,
      included,
      chapterTitle: String(btn.dataset.chapterTitle || ""),
      triggerBtn: btn,
    };
  }

  async function toggleChapterInclusion(target) {
    if (!target || !target.projectId || !Number.isInteger(target.chapterId)) return;
    if (state.chapterInclusionBusy || state.busyUpload || state.deleteBusy || state.renameBusy) return;
    if (!isViewingExactChapterScope(target)) return;
    if (isProjectBusy(target.projectId)) {
      showToast(t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương."), "error");
      return;
    }

    const nextIncluded = Boolean(target.included);
    const key = buildChapterScopeKey(target, target.chapterId);
    const reqSeq = ++state.chapterInclusionReqSeq;
    const activeElBefore = typeof document !== "undefined" ? document.activeElement : null;
    const triggerWasSidebarBtn = Boolean(
      activeElBefore &&
      target.triggerBtn &&
      activeElBefore === target.triggerBtn &&
      typeof activeElBefore.closest === "function" &&
      activeElBefore.closest("#chapter-list"),
    );
    const triggerWasReaderBtn = Boolean(
      activeElBefore &&
      els.readerChapterInclusionBtn &&
      activeElBefore === els.readerChapterInclusionBtn,
    );

    state.chapterInclusionBusy = true;
    state.chapterInclusionTargetKey = key;
    if (isViewingExactChapterScope(target)) {
      renderVolumeAndChapters(state.projectDetail);
      renderReaderChapterInclusion(state.projectDetail, getSelectedChapter(state.projectDetail));
    }

    const body = { included: nextIncluded };
    if (Number.isInteger(target.runNumber) && target.runNumber > 0) {
      body.expected_run_number = target.runNumber;
    }
    if (Number.isInteger(target.volumeId) && target.volumeId > 0) {
      body.volume_id = target.volumeId;
    }

    try {
      const result = await apiRequest(
        `/api/projects/${encodeURIComponent(target.projectId)}/chapters/${encodeURIComponent(String(target.chapterId))}/inclusion`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      const effectiveIncluded = result && typeof result.included === "boolean"
        ? result.included
        : nextIncluded;

      if (reqSeq === state.chapterInclusionReqSeq && isViewingExactChapterScope(target)) {
        if (effectiveIncluded && state.revealedChapterActionKey === key) {
          state.revealedChapterActionKey = "";
        }
        const refreshVol = parsePositiveVolumeId(target.scopeVolumeId) ?? undefined;
        await loadProject(target.projectId, refreshVol, {
          silent: true,
          background: true,
          preserveView: true,
          changedChapterIds: [target.chapterId],
        });
        if (
          effectiveIncluded &&
          reqSeq === state.chapterInclusionReqSeq &&
          isViewingExactChapterScope(target) &&
          state.selectedChapterId === target.chapterId
        ) {
          if (triggerWasSidebarBtn) {
            const entry = chapterRowCache.get(key);
            if (entry && entry.btn) safeFocus(entry.btn);
          } else if (triggerWasReaderBtn) {
            const titleTrigger = els.readerSubtitle && typeof els.readerSubtitle.querySelector === "function"
              ? els.readerSubtitle.querySelector("#reader-chapter-title-btn")
              : null;
            safeFocus(titleTrigger || els.projectTitle);
          }
        }
      }
      refreshProjects().catch(() => {});

      if (reqSeq === state.chapterInclusionReqSeq && isViewingExactChapterScope(target)) {
        const toastMsg = target.chapterTitle
          ? (effectiveIncluded
            ? t('Đã đưa "{title}" vào lại danh sách xử lý.', { title: target.chapterTitle })
            : t('Đã bỏ qua "{title}" khỏi phạm vi xử lý.', { title: target.chapterTitle }))
          : (effectiveIncluded
            ? t("Đã đưa chương #{id} vào lại danh sách xử lý.", { id: target.chapterId })
            : t("Đã bỏ qua chương #{id} khỏi phạm vi xử lý.", { id: target.chapterId }));
        showToast(toastMsg, "success", 3000);
      }
    } catch (err) {
      if (reqSeq === state.chapterInclusionReqSeq) {
        showToast((err && err.message) || t("Không thể cập nhật trạng thái chương."), "error");
        if (
          err &&
          (err.code === "stale_run" || err.code === "project_busy" || err.status === 409) &&
          isViewingExactChapterScope(target)
        ) {
          const refreshVol = parsePositiveVolumeId(target.scopeVolumeId) ?? undefined;
          await loadProject(target.projectId, refreshVol, {
            silent: true,
            background: true,
            preserveView: true,
          }).catch(() => {});
        }
      }
    } finally {
      if (reqSeq === state.chapterInclusionReqSeq) {
        state.chapterInclusionBusy = false;
        state.chapterInclusionTargetKey = "";
      }
      if (state.projectDetail) {
        renderVolumeAndChapters(state.projectDetail);
        renderReaderChapterInclusion(state.projectDetail, getSelectedChapter(state.projectDetail));
      }
    }
  }

  function handleChapterInclusionButtonClick(btn) {
    if (!btn || btn.disabled) return;
    const target = readChapterInclusionTarget(btn);
    if (!target) return;
    toggleChapterInclusion(target);
  }

  function renderReaderChapterInclusion(detail, chapter) {
    if (!els.readerChapterInclusion || !els.readerChapterInclusionBtn) return;
    const titleTrigger = els.readerSubtitle && typeof els.readerSubtitle.querySelector === "function"
      ? els.readerSubtitle.querySelector("#reader-chapter-title-btn")
      : null;

    if (!detail || !chapter) {
      els.readerChapterInclusion.hidden = true;
      if (els.readerChapterExcludedPill) els.readerChapterExcludedPill.hidden = true;
      if (titleTrigger) titleTrigger.setAttribute("aria-expanded", "false");
      return;
    }

    const key = buildChapterScopeKey(detail, chapter.id);
    const isExcluded = chapter.included === false;
    const isVisible = Boolean(isExcluded || state.revealedChapterActionKey === key);
    els.readerChapterInclusion.hidden = !isVisible;
    if (els.readerChapterExcludedPill) {
      els.readerChapterExcludedPill.hidden = !isExcluded;
      const excludedText = t("Đã bỏ qua");
      if (els.readerChapterExcludedPill.textContent !== excludedText) {
        els.readerChapterExcludedPill.textContent = excludedText;
      }
    }
    if (titleTrigger) {
      titleTrigger.setAttribute("aria-expanded", isVisible ? "true" : "false");
    }
    if (isVisible) {
      const actionWrap = typeof els.readerChapterInclusionBtn.closest === "function"
        ? els.readerChapterInclusionBtn.closest("sakuga-action")
        : null;
      configureChapterInclusionControl(els.readerChapterInclusionBtn, actionWrap, { detail, ch: chapter });
    }
  }

  function syncChapterInclusionBars(detail, activeChapter) {
    if (!detail) return;
    const activeId = activeChapter ? activeChapter.id : null;
    for (const ch of Array.isArray(detail.chapters) ? detail.chapters : []) {
      const key = buildChapterScopeKey(detail, ch.id);
      const entry = chapterRowCache.get(key);
      if (!entry) continue;
      const isCurrent = activeId !== null && ch.id === activeId;
      const isExcluded = ch.included === false;
      const showBar = Boolean(isCurrent && (isExcluded || state.revealedChapterActionKey === key));
      if (entry.inclusionBar) {
        entry.inclusionBar.hidden = !showBar;
      }
      if (showBar && entry.inclusionBtn) {
        configureChapterInclusionControl(entry.inclusionBtn, entry.inclusionWrap, { detail, ch });
      }
    }
    renderReaderChapterInclusion(detail, activeChapter);
  }

  function createChapterChoiceEntry(key, chId) {
    const wrap = document.createElement("div");
    wrap.className = "chapter-row-wrap";
    wrap.dataset.chapterKey = key;
    wrap.dataset.chapterId = String(chId);

    const row = document.createElement("sakuga-choice-row");
    row.className = "chapter-choice-row";
    row.dataset.chapterKey = key;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "chapter-item";
    btn.dataset.chapterId = String(chId);

    let keyboardActivated = false;
    btn.addEventListener("keydown", (e) => {
      if (e && (e.key === "Enter" || e.key === " ")) {
        keyboardActivated = true;
      }
    });
    btn.addEventListener("keyup", () => {
      keyboardActivated = false;
    });
    btn.addEventListener("blur", () => {
      keyboardActivated = false;
    });

    const activateChapter = ({ revealAction = false, keepDrawerOpen = false } = {}) => {
      const cid = Number(btn.dataset.chapterId);
      const nextKey = state.projectDetail ? buildChapterScopeKey(state.projectDetail, cid) : "";
      if (revealAction && nextKey) {
        state.revealedChapterActionKey = nextKey;
      } else {
        state.revealedChapterActionKey = "";
      }
      if (!keepDrawerOpen) {
        closeDrawers();
      }
      selectChapter(cid);
    };
    btn.addEventListener("click", (e) => {
      const clickedTitle = Boolean(
        e &&
        e.target &&
        typeof e.target.closest === "function" &&
        e.target.closest(".chapter-item-title"),
      );
      const fromKeyboard = keyboardActivated;
      keyboardActivated = false;
      const shouldReveal = clickedTitle || fromKeyboard;
      activateChapter({ revealAction: shouldReveal, keepDrawerOpen: shouldReveal });
    });
    // Node fake-DOM tests invoke row.click() or wrap.click() directly without a real Event.target.
    row.addEventListener("click", (e) => {
      if (!e || !e.target) activateChapter({ revealAction: false, keepDrawerOpen: false });
    });
    wrap.addEventListener("click", (e) => {
      if (!e || !e.target) activateChapter({ revealAction: false, keepDrawerOpen: false });
    });

    btn.appendChild(createPageSvg());

    const body = document.createElement("div");
    body.className = "chapter-item-body";

    const head = document.createElement("div");
    head.className = "chapter-item-head";
    const num = document.createElement("span");
    num.className = "chapter-item-num";
    head.appendChild(num);

    const excludedBadge = document.createElement("span");
    excludedBadge.className = "chapter-excluded-badge";
    excludedBadge.textContent = t("Đã bỏ qua");
    excludedBadge.hidden = true;
    head.appendChild(excludedBadge);

    const titleEl = document.createElement("span");
    titleEl.className = "chapter-item-title";

    const metaEl = document.createElement("span");
    metaEl.className = "chapter-item-meta";

    body.appendChild(head);
    body.appendChild(titleEl);
    body.appendChild(metaEl);
    btn.appendChild(body);
    row.appendChild(btn);

    const inclusionBar = document.createElement("div");
    inclusionBar.className = "chapter-inclusion-bar";
    inclusionBar.dataset.chapterId = String(chId);
    inclusionBar.hidden = true;

    const inclusionWrap = document.createElement("sakuga-action");
    inclusionWrap.className = "chapter-inclusion-action";
    inclusionWrap.setAttribute("variant", "ghost");
    inclusionWrap.setAttribute("size", "xs");

    const inclusionBtn = document.createElement("button");
    inclusionBtn.type = "button";
    inclusionBtn.className = "chapter-inclusion-btn";
    inclusionBtn.dataset.chapterId = String(chId);
    inclusionBtn.textContent = t("Bỏ qua chương");
    inclusionBtn.addEventListener("click", (e) => {
      if (e && typeof e.stopPropagation === "function") e.stopPropagation();
      handleChapterInclusionButtonClick(inclusionBtn);
    });
    inclusionWrap.appendChild(inclusionBtn);
    inclusionWrap.addEventListener("click", (e) => {
      if (!e || !e.target) {
        handleChapterInclusionButtonClick(inclusionBtn);
      }
    });
    inclusionBar.appendChild(inclusionWrap);

    wrap.appendChild(row);
    wrap.appendChild(inclusionBar);
    return {
      wrap,
      row,
      btn,
      head,
      num,
      excludedBadge,
      blockerDot: null,
      titleEl,
      metaEl,
      inclusionBar,
      inclusionWrap,
      inclusionBtn,
    };
  }

  function updateChapterChoiceEntry(entry, ch, isCurrent, detail) {
    const { wrap, btn, head, num, excludedBadge, titleEl, metaEl, inclusionBar, inclusionWrap, inclusionBtn } = entry;
    const isExcluded = ch.included === false;
    btn.dataset.chapterId = String(ch.id);
    if (wrap) {
      wrap.dataset.chapterId = String(ch.id);
      if (wrap.classList) wrap.classList.toggle("is-excluded", isExcluded);
    }
    if (btn.classList) btn.classList.toggle("is-excluded", isExcluded);
    if (isCurrent) {
      if (btn.getAttribute("aria-current") !== "true") btn.setAttribute("aria-current", "true");
    } else if (btn.getAttribute("aria-current") !== null) {
      btn.removeAttribute("aria-current");
    }
    const nextNum = t("Chương {index}", { index: ch.index });
    if (num.textContent !== nextNum) num.textContent = nextNum;
    if (excludedBadge) {
      const excludedText = t("Đã bỏ qua");
      if (excludedBadge.textContent !== excludedText) excludedBadge.textContent = excludedText;
      excludedBadge.hidden = !isExcluded;
    }
    if (ch.blocker) {
      if (!entry.blockerDot) {
        const dot = document.createElement("span");
        dot.className = "chapter-blocker-dot";
        head.appendChild(dot);
        entry.blockerDot = dot;
      }
      entry.blockerDot.title = ch.blocker.message || t("Cần kiểm tra");
    } else if (entry.blockerDot) {
      if (entry.blockerDot.parentNode && typeof entry.blockerDot.parentNode.removeChild === "function") {
        entry.blockerDot.parentNode.removeChild(entry.blockerDot);
      }
      entry.blockerDot = null;
    }
    if (titleEl.textContent !== ch.title) titleEl.textContent = ch.title;
    const nextMeta = formatChapterMeta(ch);
    if (metaEl.textContent !== nextMeta) metaEl.textContent = nextMeta;

    if (inclusionBar && detail) {
      const key = buildChapterScopeKey(detail, ch.id);
      const showBar = Boolean(isCurrent && (isExcluded || state.revealedChapterActionKey === key));
      inclusionBar.dataset.chapterId = String(ch.id);
      inclusionBar.hidden = !showBar;
      if (inclusionBtn) {
        configureChapterInclusionControl(inclusionBtn, inclusionWrap, { detail, ch });
      }
    }
  }

  function renderVolumeAndChapters(detail) {
    if (!els.volumeSelect || !els.chapterList) return;
    bindVerticalChoiceKeyboard(els.chapterList, ".chapter-item");

    if (!detail) {
      els.volumeSelect.textContent = "";
      els.volumeSelect.disabled = true;
      if (els.appendVolumeBtn) els.appendVolumeBtn.disabled = true;
      chapterRowCache.clear();
      els.chapterList.textContent = "";
      if (els.chapterListEmpty) {
        els.chapterListEmpty.textContent = t("Chọn hoặc tạo dự án để xem danh sách chương.");
        els.chapterListEmpty.hidden = false;
      }
      return;
    }

    const jobActive = Boolean(detail.job && detail.job.active);
    if (els.appendVolumeBtn) {
      els.appendVolumeBtn.disabled = jobActive || state.busyUpload;
    }

    const volumes = Array.isArray(detail.volumes) ? detail.volumes : [];
    els.volumeSelect.textContent = "";
    for (const vol of volumes) {
      const opt = document.createElement("option");
      opt.value = String(vol.id);
      opt.textContent = volumes.length === 1
        ? t("Tập {id}", { id: vol.id })
        : t("Tập {id}: {title}", { id: vol.id, title: vol.title });
      els.volumeSelect.appendChild(opt);
    }
    const selectedVolId = parsePositiveVolumeId(detail.selected_volume_id);
    const hasSelectedVol = selectedVolId !== null && volumes.some((v) => v && v.id === selectedVolId);
    const desiredVal = hasSelectedVol
      ? String(selectedVolId)
      : (detail.selected_volume_id === null && volumes.length === 1 && volumes[0]
        ? String(volumes[0].id)
        : "");
    els.volumeSelect.value = desiredVal;
    if (!desiredVal && "selectedIndex" in els.volumeSelect) {
      els.volumeSelect.selectedIndex = -1;
    }
    els.volumeSelect.disabled = jobActive || volumes.length === 0;

    const chapters = Array.isArray(detail.chapters) ? detail.chapters : [];
    const activeChapter = getSelectedChapter(detail);
    state.selectedChapterId = activeChapter ? activeChapter.id : null;

    if (els.chapterListEmpty) {
      els.chapterListEmpty.hidden = chapters.length > 0;
      if (chapters.length === 0) {
        els.chapterListEmpty.textContent = t("Chưa có chương nào trong phạm vi này.");
      }
    }

    const canReconcile = (
      typeof els.chapterList.insertBefore === "function" &&
      typeof els.chapterList.removeChild === "function"
    );

    if (!canReconcile) {
      chapterRowCache.clear();
      els.chapterList.textContent = "";
      for (const ch of chapters) {
        const key = buildChapterScopeKey(detail, ch.id);
        const entry = createChapterChoiceEntry(key, ch.id);
        updateChapterChoiceEntry(entry, ch, Boolean(activeChapter && ch.id === activeChapter.id), detail);
        els.chapterList.appendChild(entry.wrap);
      }
      return;
    }

    const activeEl = typeof document !== "undefined" ? document.activeElement : null;
    const focusedBtn = (
      activeEl &&
      typeof activeEl.closest === "function"
    ) ? activeEl.closest("#chapter-list .chapter-item") : null;
    const focusedIncBtn = (
      activeEl &&
      typeof activeEl.closest === "function"
    ) ? activeEl.closest("#chapter-list .chapter-inclusion-btn") : null;
    const focusedWrap = (focusedBtn || focusedIncBtn) && typeof (focusedBtn || focusedIncBtn).closest === "function"
      ? (focusedBtn || focusedIncBtn).closest(".chapter-row-wrap")
      : null;
    const focusedKey = (focusedWrap && focusedWrap.dataset) ? focusedWrap.dataset.chapterKey : null;
    const focusedKind = focusedIncBtn ? "inclusion" : (focusedBtn ? "item" : null);

    const nextKeys = new Set();
    const orderedRows = [];
    let focusTarget = null;
    for (const ch of chapters) {
      const key = buildChapterScopeKey(detail, ch.id);
      nextKeys.add(key);
      let entry = chapterRowCache.get(key);
      if (!entry) {
        entry = createChapterChoiceEntry(key, ch.id);
        chapterRowCache.set(key, entry);
      }
      updateChapterChoiceEntry(entry, ch, Boolean(activeChapter && ch.id === activeChapter.id), detail);
      orderedRows.push(entry.wrap);
      if (focusedKey && focusedKey === key) {
        if (focusedKind === "inclusion" && entry.inclusionBar && !entry.inclusionBar.hidden && entry.inclusionBtn) {
          focusTarget = entry.inclusionBtn;
        } else {
          focusTarget = entry.btn;
        }
      }
    }

    for (const [key, entry] of Array.from(chapterRowCache.entries())) {
      if (!nextKeys.has(key)) {
        if (entry.wrap.parentNode === els.chapterList) {
          els.chapterList.removeChild(entry.wrap);
        }
        chapterRowCache.delete(key);
      }
    }

    for (let i = 0; i < orderedRows.length; i += 1) {
      const desired = orderedRows[i];
      const current = els.chapterList.children[i] || null;
      if (current !== desired) {
        els.chapterList.insertBefore(desired, current);
      }
    }

    if (focusTarget && typeof document !== "undefined" && document.activeElement !== focusTarget) {
      safeFocus(focusTarget);
    }
  }

  function buildPhaseScopeKey(detail) {
    if (!detail || !detail.id) return "";
    const runNum = Number.isInteger(detail.active_run_number) ? detail.active_run_number : 1;
    const volTag = detail.selected_volume_id === null || detail.selected_volume_id === undefined
      ? "all"
      : String(detail.selected_volume_id);
    const langTag = getEditionLanguage(detail);
    return langTag ? `${detail.id}:${runNum}:${volTag}:${langTag}` : `${detail.id}:${runNum}:${volTag}`;
  }

  function classifyPhaseVisualStatus(phase) {
    if (!phase) return "pending";
    if (phase.state === "done") return "done";
    if (phase.state === "running") return "running";
    if (phase.state === "uncertain") return "uncertain";
    if (phase.state === "partial") return "partial";
    if (phase.state === "blocked") {
      const blockers = Array.isArray(phase.blockers) ? phase.blockers : [];
      const hasActionableBlocker = blockers.some(
        (b) => b && b.code !== "prerequisite_incomplete" && b.code !== "project_busy",
      );
      return hasActionableBlocker ? "blocked" : "pending";
    }
    return "pending";
  }

  function describePhaseBadge(phase, visualStatus) {
    if (!phase) return PHASE_STATUS_LABELS.pending;
    if (phase.state === "blocked" && visualStatus === "pending") {
      const blockers = Array.isArray(phase.blockers) ? phase.blockers : [];
      if (blockers.some((b) => b && b.code === "project_busy")) return t("Đang chờ nền");
      if (blockers.some((b) => b && b.code === "prerequisite_incomplete")) return t("Chờ bước trước");
    }
    return PHASE_STATUS_LABELS[visualStatus] || PHASE_STATUS_LABELS.pending;
  }

  function formatPhaseCountPair(phaseId, doneUnits, totalUnits) {
    const done = uiNumber(doneUnits);
    const total = uiNumber(totalUnits);
    const count = totalUnits;
    if (phaseId === "analyze" || phaseId === "translate" || phaseId === "synthesize_audio") {
      return t("{done}/{total} chương", { done, total, count });
    }
    if (phaseId === "assign_voices") {
      return t("{done}/{total} vai", { done, total, count });
    }
    if (phaseId === "merge_export") {
      return t("{done}/{total} tệp gộp", { done, total, count });
    }
    return t("{done}/{total} mục", { done, total, count });
  }

  function describePhaseCounts(phase, detail) {
    if (!phase) return "";
    const doneUnits = Number(phase.done_units || 0);
    const totalUnits = Number(phase.total_units || 0);
    const counts = formatPhaseCountPair(phase.id, doneUnits, totalUnits);
    const scopeText = detail ? describeScope(detail, detail.selected_volume_id) : "";
    return scopeText ? `${counts} · ${scopeText}` : counts;
  }

  function getPendingPauseForDetail(detail) {
    if (!detail || !detail.id) return null;
    const entry = state.pendingPauses.get(detail.id);
    if (!entry) return null;
    const job = detail.job || {};
    if (!job.active) return null;
    if (
      Number.isInteger(entry.runNumber) &&
      Number.isInteger(detail.active_run_number) &&
      entry.runNumber !== detail.active_run_number
    ) {
      return null;
    }
    const detailJobId = typeof job.job_id === "string" ? job.job_id : "";
    if (entry.jobId && detailJobId && entry.jobId !== detailJobId) {
      return null;
    }
    return entry;
  }

  function isJobPausing(detail) {
    if (!detail || !detail.job || !detail.job.active) return false;
    return detail.job.status === "pausing" || Boolean(getPendingPauseForDetail(detail));
  }

  function clearPendingPause(projectId, expectedEntry = null) {
    if (!projectId) return;
    const existing = state.pendingPauses.get(projectId);
    if (!existing) return;
    if (expectedEntry && existing !== expectedEntry) return;
    state.pendingPauses.delete(projectId);
  }

  function reconcilePendingPause(detail) {
    if (!detail || !detail.id) return;
    const entry = state.pendingPauses.get(detail.id);
    if (!entry) return;
    const job = detail.job || {};
    const detailJobId = typeof job.job_id === "string" ? job.job_id : "";
    const runMismatch = Boolean(
      Number.isInteger(entry.runNumber) &&
      Number.isInteger(detail.active_run_number) &&
      entry.runNumber !== detail.active_run_number,
    );
    const jobMismatch = Boolean(entry.jobId && detailJobId && entry.jobId !== detailJobId);
    if (!job.active || runMismatch || jobMismatch) {
      state.pendingPauses.delete(detail.id);
    }
  }

  function formatPausingStatusMessage(_detail) {
    return t("Đang chờ hoàn tất điểm an toàn để tạm dừng…");
  }

  function syncPrimaryActionDescribedBy(hasVisibleDescription) {
    if (!els.primaryActionBtn) return;
    if (hasVisibleDescription && els.jobStatusText) {
      els.primaryActionBtn.setAttribute("aria-describedby", "job-status-text");
    } else if (typeof els.primaryActionBtn.removeAttribute === "function") {
      els.primaryActionBtn.removeAttribute("aria-describedby");
    }
  }

  function describePhaseDetailText(phase, detail) {
    if (!phase) return t("Chưa có dữ liệu trạng thái cho bước này.");
    const job = (detail && detail.job) || {};
    const jobActive = Boolean(job.active);
    const firstBlocker = Array.isArray(phase.blockers) && phase.blockers[0] ? phase.blockers[0] : null;
    if (phase.state === "running" && jobActive && jobAppliesToDetailScope(detail, job)) {
      if (isJobPausing(detail)) {
        return formatPausingStatusMessage(detail);
      }
      return job.message || t("Đang xử lý bước này…");
    }
    if (firstBlocker && firstBlocker.message) {
      return firstBlocker.message;
    }
    return "";
  }

  function setPhaseControlsInert(inert) {
    state.scopeTransitioning = Boolean(inert);
    if (!inert) return;
    if (state.projectDetail) {
      renderSelectedPhasePanel(state.projectDetail);
    } else {
      syncPhaseWorkspaces(null, null);
    }
  }

  function resolvePhaseAction(phase, detail) {
    const expectedScopeKey = buildPhaseScopeKey(detail);
    const getLiveDetail = () => {
      if (state.scopeTransitioning || state.busyUpload) return null;
      const cur = state.projectDetail;
      if (!cur || buildPhaseScopeKey(cur) !== expectedScopeKey) return null;
      if (state.selectedProjectId && state.selectedProjectId !== cur.id) return null;
      if (state.selectedVolumeId !== undefined && state.selectedVolumeId !== cur.selected_volume_id) return null;
      return cur;
    };
    const inert = Boolean(state.scopeTransitioning || state.busyUpload);
    if (phase && phase.state === "done") {
      return { kind: "done", label: t("Đã xong"), disabled: true, variant: "secondary", onClick: null };
    }
    if (!detail || !phase || (detail.job?.active && phase.state !== "running")) {
      return { kind: "none", label: t("Chạy bước này"), disabled: true, variant: "secondary", onClick: null };
    }
    const job = detail.job || {};
    const jobActive = Boolean(job.active);
    const firstBlocker = Array.isArray(phase.blockers) && phase.blockers[0] ? phase.blockers[0] : null;

    if (jobActive) {
      const pausing = isJobPausing(detail);
      return {
        kind: "pause",
        label: pausing ? t("Đang tạm dừng…") : t("Tạm dừng"),
        disabled: pausing || inert,
        variant: "danger",
        onClick: () => {
          const cur = getLiveDetail();
          if (cur?.job?.active && cur.job.job_id === job.job_id && cur.job.phase === phase.id && !isJobPausing(cur)) {
            pauseActiveRun(cur);
          }
        },
      };
    }

    if (firstBlocker && firstBlocker.code === "dialogue_narrator_speaker" && firstBlocker.chapter_id) {
      return {
        kind: "repair",
        label: t("Sửa người nói"),
        disabled: inert,
        variant: "secondary",
        onClick: () => {
          const cur = getLiveDetail();
          if (cur) runSpeakerRepair(cur.id, firstBlocker.chapter_id);
        },
      };
    }

    if (firstBlocker && firstBlocker.settings_tab) {
      const targetTab = firstBlocker.settings_tab;
      return {
        kind: "settings",
        label: firstBlocker.label || t("Mở Cài đặt"),
        disabled: inert,
        variant: "secondary",
        onClick: (opener) => {
          if (getLiveDetail()) openSettingsPage(targetTab, { opener });
        },
      };
    }

    if (phase.state === "uncertain") {
      return {
        kind: "retry",
        label: t("Xác nhận gửi lại"),
        disabled: inert || !detail.supports_pipeline,
        variant: "primary",
        onClick: () => {
          const cur = getLiveDetail();
          if (!cur) return;
          startStudioRun({
            detail: cur,
            mode: "single",
            phase: phase.id,
            voiceStrategy: els.phaseVoiceStrategy ? els.phaseVoiceStrategy.value : "ai",
          });
        },
      };
    }

    return {
      kind: "run",
      label: t("Chạy bước này"),
      disabled: inert || !detail.supports_pipeline || !phase.can_run,
      variant: "primary",
      onClick: () => {
        const cur = getLiveDetail();
        if (!cur) return;
        startStudioRun({
          detail: cur,
          mode: "single",
          phase: phase.id,
          voiceStrategy: els.phaseVoiceStrategy ? els.phaseVoiceStrategy.value : "ai",
        });
      },
    };
  }

  function pickInitialPhaseId(detail) {
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
      return PHASE_ORDER[0];
    }
    const byId = new Map(detail.phases.filter((p) => p && p.id).map((p) => [p.id, p]));
    const running = detail.phases.find((p) => p && p.state === "running" && PHASE_ORDER.includes(p.id));
    if (running) return running.id;
    if (detail.next_phase && PHASE_ORDER.includes(detail.next_phase)) {
      const nextEntry = byId.get(detail.next_phase);
      if (nextEntry && nextEntry.state !== "done") return detail.next_phase;
    }
    const firstIncomplete = PHASE_ORDER.find((id) => {
      const p = byId.get(id);
      return p && p.state !== "done";
    });
    if (firstIncomplete) return firstIncomplete;
    for (let i = PHASE_ORDER.length - 1; i >= 0; i -= 1) {
      if (byId.has(PHASE_ORDER[i])) return PHASE_ORDER[i];
    }
    return PHASE_ORDER[0];
  }

  function buildPhaseJobKey(detail) {
    const job = detail && detail.job ? detail.job : null;
    if (!job) return "";
    const id = typeof job.job_id === "string" ? job.job_id.trim() : "";
    if (id) return id;
    const started = typeof job.started_at === "string" ? job.started_at.trim() : "";
    if (started) return `started:${started}`;
    return "";
  }

  function getPhaseRunRecord(scopeKey, phaseId) {
    if (!scopeKey || !phaseId) return null;
    return state.phaseProgressRuns.get(`${scopeKey}|${phaseId}`) || null;
  }

  function hydrateProgressQuiet(prog, ratio) {
    if (!prog) return;
    if (
      ratio >= 1 &&
      typeof window !== "undefined" &&
      window.SakugaFX &&
      typeof window.SakugaFX.setProgressSnapshot === "function" &&
      window.SakugaFX.setProgressSnapshot(prog, ratio)
    ) {
      return;
    }
    if (typeof prog.set === "function") {
      prog.set(ratio, true);
    }
  }

  function resetPhaseProgressDisplay({ hide = true } = {}) {
    state.phaseProgressActiveKey = "";
    state.phaseProgressLastRatio = null;
    state.phaseProgressAwaitingDone = null;
    if (els.phaseProgress && typeof els.phaseProgress.reset === "function") {
      els.phaseProgress.reset();
    }
    if (els.phaseProgressWrap && hide) {
      els.phaseProgressWrap.hidden = true;
    }
  }

  function observeAllPhaseRuns(detail, opts = {}) {
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) return;
    const scopeKey = buildPhaseScopeKey(detail);
    const job = detail.job || {};
    const jobKey = buildPhaseJobKey(detail);
    const jobActive = Boolean(job.active);
    const startedPhase = opts && typeof opts.startedPhase === "string" ? opts.startedPhase : "";
    const startedPrevJobKey = opts && typeof opts.startedPrevJobKey === "string" ? opts.startedPrevJobKey : "";

    for (const p of detail.phases) {
      if (!p || !PHASE_ORDER.includes(p.id)) continue;
      const key = `${scopeKey}|${p.id}`;
      const total = Math.max(0, Number(p.total_units) || 0);
      const done = Math.max(0, Number(p.done_units) || 0);
      let rec = state.phaseProgressRuns.get(key) || null;

      if (p.state === "running") {
        const runJobKey = jobKey || `running:${scopeKey}:${p.id}`;
        if (!rec || rec.jobKey !== runJobKey || !rec.observedRunning) {
          rec = {
            jobKey: runJobKey,
            observedRunning: true,
            startedAtFullUnits: total > 0 && done >= total,
            maxRunningRatio: 0,
            terminalDone: false,
            visualLanded: false,
            autoFollowConsumed: false,
          };
          state.phaseProgressRuns.set(key, rec);
        } else if (rec.startedAtFullUnits && total > 0 && done < total) {
          rec.startedAtFullUnits = false;
        }
      } else if (p.state === "done") {
        if (
          startedPhase === p.id &&
          jobAppliesToDetailScope(detail, job) &&
          jobKey &&
          jobKey !== startedPrevJobKey &&
          (!rec || rec.jobKey !== jobKey)
        ) {
          rec = {
            jobKey,
            observedRunning: true,
            startedAtFullUnits: false,
            maxRunningRatio: 0,
            terminalDone: true,
            visualLanded: state.selectedPhaseId !== p.id,
            autoFollowConsumed: false,
          };
          state.phaseProgressRuns.set(key, rec);
        } else if (rec && rec.observedRunning && !rec.terminalDone) {
          const sameOrCompleted = Boolean(
            (rec.jobKey && jobKey && rec.jobKey === jobKey) ||
            !jobActive ||
            (jobActive && (!jobAppliesToDetailScope(detail, job) || job.phase !== p.id)),
          );
          if (sameOrCompleted) {
            rec.terminalDone = true;
            if (state.selectedPhaseId !== p.id) {
              rec.visualLanded = true;
            }
          }
        }
      } else if (rec && rec.observedRunning && !rec.terminalDone && !jobActive) {
        state.phaseProgressRuns.delete(key);
      }
    }
  }

  function computeLiveRunningRatio(phase, rec, detail) {
    if (!phase) return 0;
    const total = Math.max(0, Number(phase.total_units) || 0);
    const done = Math.max(0, Number(phase.done_units) || 0);
    const job = detail && detail.job ? detail.job : {};
    let ratio = 0;

    if (rec && rec.startedAtFullUnits) {
      if (jobAppliesToDetailScope(detail, job)) {
        const exactScope = jobMatchesDetailExactScope(detail, job);
        const progTotal = exactScope ? Math.max(0, Number(job.progress_total) || 0) : 0;
        const progDone = exactScope ? Math.max(0, Number(job.progress_done) || 0) : 0;
        const rawChanged = Array.isArray(job.changed_chapter_ids) ? job.changed_chapter_ids : [];
        const chapters = Array.isArray(detail && detail.chapters) ? detail.chapters : [];
        const scopedChapterIds = new Set(
          chapters
            .filter((c) => c && Number.isInteger(c.id))
            .map((c) => c.id),
        );
        const changedLen = scopedChapterIds.size > 0
          ? rawChanged.filter((cid) => scopedChapterIds.has(cid)).length
          : (exactScope ? rawChanged.length : 0);
        const isChapterPhase = phase.id === "analyze" || phase.id === "translate" || phase.id === "synthesize_audio";
        if (exactScope && progTotal > 0 && progDone > 0 && progDone < progTotal) {
          ratio = progDone / progTotal;
        } else if (isChapterPhase && total > 0 && changedLen > 0 && changedLen < total) {
          ratio = changedLen / total;
        } else {
          ratio = 0;
        }
      } else {
        ratio = 0;
      }
    } else if (total > 0 && done < total) {
      ratio = done / total;
    } else if (rec) {
      ratio = rec.maxRunningRatio;
    }

    const bounded = Math.max(rec ? rec.maxRunningRatio : 0, Math.min(0.999, Math.max(0, ratio)));
    if (rec) rec.maxRunningRatio = bounded;
    return bounded;
  }

  function isPhaseVisuallyLandedOrHistoricalDone(scopeKey, phaseId, phase) {
    if (!phase || phase.state !== "done") return false;
    const total = Math.max(0, Number(phase.total_units) || 0);
    const done = Math.max(0, Number(phase.done_units) || 0);
    if (total <= 0 || done < total) return false;
    const awaiting = state.phaseProgressAwaitingDone;
    if (awaiting && awaiting.scopeKey === scopeKey && awaiting.phaseId === phaseId) {
      return false;
    }
    const rec = getPhaseRunRecord(scopeKey, phaseId);
    if (!rec || !rec.observedRunning) {
      return true;
    }
    return Boolean(rec.visualLanded);
  }

  function syncPhaseProgress(detail, opts = {}) {
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
      resetPhaseProgressDisplay({ hide: true });
      return;
    }
    observeAllPhaseRuns(detail, opts);

    if (els.phaseProgressWrap) {
      els.phaseProgressWrap.hidden = false;
    }
    const prog = els.phaseProgress;
    if (!prog) return;

    const phaseId = PHASE_ORDER.includes(state.selectedPhaseId) ? state.selectedPhaseId : PHASE_ORDER[0];
    const phase = detail.phases.find((p) => p && p.id === phaseId) || null;
    const scopeKey = buildPhaseScopeKey(detail);
    const expectedLabel = PHASE_PROGRESS_LABELS[phaseId]
      || t("Tiến độ bước {label}", { label: PHASE_SHORT_LABELS[phaseId] || phaseId });
    if (typeof prog.getAttribute === "function" && prog.getAttribute("label") !== expectedLabel) {
      prog.setAttribute("label", expectedLabel);
    }
    const expectedDoneLabel = t("Hoàn tất ✓");
    if (typeof prog.getAttribute === "function" && prog.getAttribute("done-label") !== expectedDoneLabel) {
      prog.setAttribute("done-label", expectedDoneLabel);
      if (prog.done && prog.pct) {
        prog.lastPct = expectedDoneLabel;
        prog.pct.textContent = expectedDoneLabel;
      }
    }

    const rec = getPhaseRunRecord(scopeKey, phaseId);
    const displayKey = `${scopeKey}|${phaseId}|${rec ? rec.jobKey : "rest"}`;
    const displayChanged = displayKey !== state.phaseProgressActiveKey;
    if (displayChanged) {
      state.phaseProgressActiveKey = displayKey;
      state.phaseProgressLastRatio = null;
      state.phaseProgressAwaitingDone = null;
      if (typeof prog.reset === "function") {
        prog.reset();
      }
    }

    if (phase && phase.state === "running") {
      const ratio = computeLiveRunningRatio(phase, rec, detail);
      state.phaseProgressAwaitingDone = null;
      if (state.phaseProgressLastRatio === null) {
        state.phaseProgressLastRatio = ratio;
        if (ratio > 0 && typeof prog.set === "function") {
          prog.set(ratio);
        }
      } else if (Math.abs(ratio - state.phaseProgressLastRatio) > 0.0001) {
        state.phaseProgressLastRatio = ratio;
        if (typeof prog.set === "function") {
          prog.set(ratio);
        }
      }
      return;
    }

    if (phase && phase.state === "done") {
      const liveCompletion = Boolean(rec && rec.observedRunning && rec.terminalDone && !rec.visualLanded);
      if (liveCompletion) {
        state.phaseProgressAwaitingDone = { scopeKey, phaseId, jobKey: rec.jobKey };
        if (state.phaseProgressLastRatio !== 1) {
          state.phaseProgressLastRatio = 1;
          if (typeof prog.set === "function") {
            prog.set(1);
          }
        }
      } else {
        state.phaseProgressAwaitingDone = null;
        if (displayChanged || state.phaseProgressLastRatio !== 1) {
          state.phaseProgressLastRatio = 1;
          hydrateProgressQuiet(prog, 1);
        }
      }
      return;
    }

    state.phaseProgressAwaitingDone = null;
    const total = phase ? Math.max(0, Number(phase.total_units) || 0) : 0;
    const done = phase ? Math.max(0, Number(phase.done_units) || 0) : 0;
    const restingRatio = total > 0 ? Math.max(0, Math.min(0.999, done / total)) : 0;
    if (displayChanged || state.phaseProgressLastRatio === null || Math.abs(restingRatio - state.phaseProgressLastRatio) > 0.0001) {
      state.phaseProgressLastRatio = restingRatio;
      hydrateProgressQuiet(prog, restingRatio);
    }
  }

  function syncPhaseWorkspaces(detailArg, chapterArg) {
    const detail = detailArg !== undefined ? detailArg : state.projectDetail;
    const chapter = chapterArg !== undefined ? chapterArg : getSelectedChapter(detail);
    const hasValidPhases = Boolean(
      detail &&
      Array.isArray(detail.phases) &&
      detail.phases.length > 0 &&
      !state.scopeTransitioning,
    );
    const scopeKey = hasValidPhases ? buildPhaseScopeKey(detail) : "";
    const activePhaseId = hasValidPhases && PHASE_ORDER.includes(state.selectedPhaseId)
      ? state.selectedPhaseId
      : "";
    const assignPhase = hasValidPhases
      ? (detail.phases.find((p) => p && p.id === "assign_voices") || null)
      : null;

    const translationActive = Boolean(hasValidPhases && activePhaseId === "translate");
    const voicesActive = Boolean(
      hasValidPhases &&
      activePhaseId === "assign_voices" &&
      isPhaseVisuallyLandedOrHistoricalDone(scopeKey, "assign_voices", assignPhase),
    );

    const translationMod = typeof window !== "undefined" &&
      window.StoryPhaseTranslation &&
      typeof window.StoryPhaseTranslation.sync === "function"
      ? window.StoryPhaseTranslation
      : null;
    const voicesMod = typeof window !== "undefined" &&
      window.StoryPhaseVoices &&
      typeof window.StoryPhaseVoices.sync === "function"
      ? window.StoryPhaseVoices
      : null;

    const translationShown = Boolean(translationActive && translationMod);
    const voicesShown = Boolean(voicesActive && voicesMod);

    if (els.phaseTranslationView) {
      els.phaseTranslationView.hidden = !translationShown;
    }
    if (els.phaseVoicesView) {
      els.phaseVoicesView.hidden = !voicesShown;
    }
    if (els.readerScroll && els.readerScroll.classList) {
      els.readerScroll.classList.toggle("is-specialty-phase", Boolean(translationShown || voicesShown));
    }

    if (translationMod) {
      try {
        translationMod.sync({
          host: els.phaseTranslationView,
          active: translationActive,
          detail: hasValidPhases ? detail : null,
          chapter: hasValidPhases ? chapter : null,
          apiRequest,
          showToast,
          onSentenceMutated: handleSentenceMutated,
        });
      } catch (_err) {
        // Keep Studio orchestration resilient if translation view throws.
      }
    }

    if (voicesMod) {
      try {
        voicesMod.sync({
          host: els.phaseVoicesView,
          active: voicesActive,
          detail: hasValidPhases ? detail : null,
          voices: hasValidPhases ? state.voicesData : null,
          openVoiceDialog,
          apiRequest,
          showToast,
          ttsInstall: ttsInstallBridge,
          onRequestSingleVoice: requestSingleVoiceAssignment,
          onChangeEditionEngine: handleEditionEngineChange,
        });
      } catch (_err) {
        // Keep Studio orchestration resilient if voices view throws.
      }
    }
    renderPhaseAssignVoicesTtsInstall();
  }

  function resolveAutoFollowTarget(detail, completedPhaseId) {
    if (!detail || !Array.isArray(detail.phases)) return null;
    const curIdx = PHASE_ORDER.indexOf(completedPhaseId);
    if (curIdx < 0 || curIdx >= PHASE_ORDER.length - 1) return null;
    const job = detail.job || {};
    const jobInScope = jobAppliesToDetailScope(detail, job);
    if (job.active && jobInScope && PHASE_ORDER.includes(job.phase)) {
      const liveIdx = PHASE_ORDER.indexOf(job.phase);
      if (liveIdx > curIdx) return job.phase;
    }
    if (jobInScope && (job.active || job.mode === "continue")) {
      if (detail.next_phase && PHASE_ORDER.includes(detail.next_phase)) {
        const nextIdx = PHASE_ORDER.indexOf(detail.next_phase);
        if (nextIdx > curIdx) return detail.next_phase;
      }
      if (job.active) {
        return PHASE_ORDER[curIdx + 1] || null;
      }
      if (job.mode === "continue" && job.status === "completed") {
        const allDone = detail.phases.every((p) => p && p.state === "done");
        if (allDone && completedPhaseId !== PHASE_ORDER[PHASE_ORDER.length - 1]) {
          return PHASE_ORDER[PHASE_ORDER.length - 1];
        }
      }
    }
    return null;
  }

  function handlePhaseProgressDone() {
    const awaiting = state.phaseProgressAwaitingDone;
    state.phaseProgressAwaitingDone = null;
    if (!awaiting) return;

    const detail = state.projectDetail;
    if (!detail || state.scopeTransitioning) return;
    const scopeKey = buildPhaseScopeKey(detail);
    if (scopeKey !== awaiting.scopeKey) return;

    const rec = getPhaseRunRecord(scopeKey, awaiting.phaseId);
    if (!rec || rec.jobKey !== awaiting.jobKey || rec.visualLanded) return;
    rec.visualLanded = true;

    if (state.selectedPhaseId !== awaiting.phaseId) return;

    syncPhaseWorkspaces(detail, getSelectedChapter(detail));

    const autoEnabled = typeof isPhaseAutoEnabled === "function"
      ? Boolean(isPhaseAutoEnabled())
      : Boolean(typeof window !== "undefined" && typeof window.isPhaseAutoEnabled === "function" && window.isPhaseAutoEnabled());

    if (autoEnabled && !state.phaseManualTabSelection && !rec.autoFollowConsumed) {
      const nextPhaseId = resolveAutoFollowTarget(detail, awaiting.phaseId);
      if (nextPhaseId && nextPhaseId !== state.selectedPhaseId) {
        rec.autoFollowConsumed = true;
        state.selectedPhaseId = nextPhaseId;
        const nextIdx = PHASE_ORDER.indexOf(nextPhaseId);
        if (els.phaseStrip && nextIdx >= 0 && els.phaseStrip.selected !== nextIdx) {
          els.phaseStrip.selected = nextIdx;
        }
        renderSelectedPhasePanel(detail);
        renderOutputPane(detail);
      }
    }
  }

  function clearPhaseStripAndPanels() {
    if (els.phaseStripRow) els.phaseStripRow.hidden = true;
    state.phaseScopeKey = "";
    state.selectedPhaseId = PHASE_ORDER[0];
    state.phasePanelSignatures = {};
    state.phaseManualTabSelection = false;
    resetPhaseProgressDisplay({ hide: true });
    for (const pid of PHASE_ORDER) {
      const panel = els.phasePanels && els.phasePanels[pid];
      if (panel) {
        panel.hidden = true;
        panel.textContent = "";
      }
    }
    if (els.phaseAssignVoicesTtsInstall) {
      els.phaseAssignVoicesTtsInstall.hidden = true;
    }
    syncPhaseWorkspaces(null, null);
  }

  function syncPhaseTabButtons(detail) {
    if (!els.phaseStrip) return;
    const stripLabel = t("Tiến trình 5 bước");
    if (typeof els.phaseStrip.getAttribute === "function" && els.phaseStrip.getAttribute("label") !== stripLabel) {
      els.phaseStrip.setAttribute("label", stripLabel);
    }
    if (typeof els.phaseStrip.querySelectorAll === "function") {
      for (const opt of els.phaseStrip.querySelectorAll("option")) {
        const pid = (opt.getAttribute && opt.getAttribute("value")) || opt.value || "";
        const optLabel = PHASE_SHORT_LABELS[pid];
        if (optLabel && opt.textContent !== optLabel) {
          opt.textContent = optLabel;
        }
      }
    }
    if (!els.phaseStrip.shadowRoot) return;
    const tablist = typeof els.phaseStrip.shadowRoot.querySelector === "function"
      ? els.phaseStrip.shadowRoot.querySelector('[role="tablist"]')
      : null;
    if (tablist && typeof tablist.setAttribute === "function") {
      tablist.setAttribute("aria-label", stripLabel);
    }
    const byId = new Map((detail && Array.isArray(detail.phases) ? detail.phases : []).filter((p) => p && p.id).map((p) => [p.id, p]));
    const tabBtns = els.phaseStrip.shadowRoot.querySelectorAll('button[role="tab"]');
    let labelChanged = false;
    for (const tab of tabBtns) {
      const pid = (tab.dataset && tab.dataset.value) || "";
      const phase = byId.get(pid) || null;
      const visualStatus = classifyPhaseVisualStatus(phase);
      const badge = describePhaseBadge(phase, visualStatus);
      const shortLabel = PHASE_SHORT_LABELS[pid] || (tab.textContent || "").trim() || pid;
      if (PHASE_SHORT_LABELS[pid] && tab.textContent !== shortLabel) {
        tab.textContent = shortLabel;
        labelChanged = true;
      }
      const fullLabel = PHASE_PANEL_LABELS[pid] || (phase && phase.label) || shortLabel;
      if (tab.dataset) {
        tab.dataset.status = visualStatus;
      }
      tab.setAttribute("part", `tab status-${visualStatus}`);
      tab.setAttribute("aria-label", t("{label} — {badge}", { label: shortLabel, badge }));
      tab.title = phase
        ? t("{label} — {badge} ({done}/{total})", {
            label: fullLabel,
            badge,
            done: uiNumber(phase.done_units || 0),
            total: uiNumber(phase.total_units || 0),
          })
        : shortLabel;
      const panel = els.phasePanels && els.phasePanels[pid];
      if (panel && "ariaControlsElements" in tab) {
        try {
          tab.ariaControlsElements = [panel];
        } catch (_err) {
          // Ignore browsers without cross-root ARIA element reflection.
        }
      }
    }
    if (labelChanged && typeof els.phaseStrip.go === "function") {
      const curIdx = els.phaseStrip.selected;
      if (Number.isInteger(curIdx) && curIdx >= 0) {
        els.phaseStrip.go(curIdx, true);
      }
    }
  }

  function createPhaseRerunIcon() {
    const NS = "http://www.w3.org/2000/svg";
    const mk = (tag) => (
      typeof document.createElementNS === "function"
        ? document.createElementNS(NS, tag)
        : document.createElement(tag)
    );
    const svg = mk("svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("class", "phase-panel-rerun-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const arc = mk("path");
    arc.setAttribute("d", "M21 12a9 9 0 1 1-2.64-6.36L21 8");
    const head = mk("path");
    head.setAttribute("d", "M21 3v5h-5");
    svg.appendChild(arc);
    svg.appendChild(head);
    return svg;
  }

  let phaseRerunRequestBusy = false;

  function resolvePhaseRerunAction(phase, detail, pid, headingText) {
    const label = t("Chạy lại {heading}", { heading: headingText });
    const inert = Boolean(
      state.scopeTransitioning ||
      state.busyUpload ||
      state.deleteBusy ||
      state.primaryRequestBusy ||
      phaseRerunRequestBusy
    );
    const jobActive = Boolean(detail && detail.job && detail.job.active);
    const supportsPipeline = Boolean(detail && detail.supports_pipeline);
    const hasIncludedChapters = detail && detail.stats
      ? Number(detail.stats.included_chapters) > 0
      : (Number(phase && phase.total_units) || 0) > 0;
    const hasRerunnableData = Boolean(
      phase &&
      (phase.state === "done" || (phase.state === "partial" && (Number(phase.done_units) || 0) > 0))
    );
    const hasBlockingState = Boolean(
      !phase ||
      phase.state === "blocked" ||
      phase.state === "running" ||
      phase.state === "pending" ||
      phase.state === "uncertain" ||
      (Array.isArray(phase.blockers) && phase.blockers.length > 0)
    );
    const missingChapterAudioForMerge = Boolean(
      pid === "merge_export" &&
      detail &&
      detail.stats &&
      Number(detail.stats.merged_only_chapters) > 0
    );
    const disabled = Boolean(
      inert ||
      !detail ||
      !supportsPipeline ||
      jobActive ||
      !hasIncludedChapters ||
      !hasRerunnableData ||
      hasBlockingState ||
      missingChapterAudioForMerge
    );
    const title = missingChapterAudioForMerge
      ? t("{label} (cần tạo lại MP3 từng chương trước)", { label })
      : (pid === "assign_voices" && isMultiVolumeProject(detail, state.voicesData)
        ? t("{label} (giữ nguyên giọng đã gán ở các tập trước, chỉ gán vai mới)", { label })
        : label);
    return { label, title, disabled };
  }

  function renderSelectedPhasePanel(detail, opts = {}) {
    if (!els.phasePanels) return;
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
      clearPhaseStripAndPanels();
      return;
    }
    const activeId = PHASE_ORDER.includes(state.selectedPhaseId) ? state.selectedPhaseId : PHASE_ORDER[0];
    const phase = detail.phases.find((p) => p && p.id === activeId) || null;

    for (const pid of PHASE_ORDER) {
      const panel = els.phasePanels[pid];
      if (!panel) continue;
      const isActive = pid === activeId;
      panel.hidden = !isActive;
      if (!isActive) continue;

      const visualStatus = classifyPhaseVisualStatus(phase);
      const badgeText = describePhaseBadge(phase, visualStatus);
      const countsText = phase ? describePhaseCounts(phase, detail) : "";
      const detailText = describePhaseDetailText(phase, detail);
      const headingText = PHASE_PANEL_LABELS[pid] || (phase && phase.label) || PHASE_SHORT_LABELS[pid] || pid;
      const headingId = `phase-panel-heading-${pid}`;
      const scopeKey = buildPhaseScopeKey(detail);
      const rerunAction = resolvePhaseRerunAction(phase, detail, pid, headingText);
      const sig = JSON.stringify([
        uiLocale(),
        scopeKey,
        pid,
        headingText,
        visualStatus,
        badgeText,
        countsText,
        detailText,
        rerunAction.label,
        rerunAction.title,
        rerunAction.disabled,
        state.scopeTransitioning,
        state.busyUpload,
        state.deleteBusy,
        state.primaryRequestBusy,
        phaseRerunRequestBusy,
      ]);

      panel.setAttribute("aria-labelledby", headingId);
      if (typeof panel.removeAttribute === "function") panel.removeAttribute("aria-label");

      if (state.phasePanelSignatures[pid] === sig && panel.children && panel.children.length > 0) {
        continue;
      }

      const activeEl = typeof document !== "undefined" ? document.activeElement : null;
      const prevActionKind = (
        activeEl &&
        typeof panel.contains === "function" &&
        panel.contains(activeEl) &&
        activeEl.dataset
      ) ? activeEl.dataset.actionKind : null;

      state.phasePanelSignatures[pid] = sig;
      panel.textContent = "";

      const main = document.createElement("div");
      main.className = "phase-panel-main";

      const head = document.createElement("div");
      head.className = "phase-panel-head";

      const titleEl = document.createElement("span");
      titleEl.id = headingId;
      titleEl.className = "phase-panel-title";
      titleEl.textContent = headingText;

      const badgeEl = document.createElement("span");
      badgeEl.className = `phase-panel-badge is-${visualStatus}`;
      badgeEl.textContent = badgeText;

      head.appendChild(titleEl);
      head.appendChild(badgeEl);
      if (countsText) {
        const countsEl = document.createElement("span");
        countsEl.className = "phase-panel-counts";
        countsEl.textContent = countsText;
        head.appendChild(countsEl);
      }
      main.appendChild(head);

      if (detailText) {
        const detailEl = document.createElement("div");
        detailEl.className = "phase-panel-detail";
        if (visualStatus === "uncertain") detailEl.classList.add("is-danger");
        if (visualStatus === "blocked") detailEl.classList.add("is-alert");
        detailEl.textContent = detailText;
        main.appendChild(detailEl);
      }
      panel.appendChild(main);

      const actionsWrap = document.createElement("div");
      actionsWrap.className = "phase-panel-actions";

      const rerunBtn = document.createElement("button");
      rerunBtn.type = "button";
      rerunBtn.className = "phase-panel-btn phase-panel-rerun-btn";
      rerunBtn.dataset.actionKind = "rerun";
      rerunBtn.dataset.phase = pid;
      rerunBtn.disabled = Boolean(rerunAction.disabled);
      rerunBtn.setAttribute("aria-label", rerunAction.label);
      rerunBtn.title = rerunAction.title;
      rerunBtn.appendChild(createPhaseRerunIcon());
      rerunBtn.addEventListener("click", async () => {
        if (rerunBtn.disabled || phaseRerunRequestBusy) return;
        if (state.scopeTransitioning || state.busyUpload || state.deleteBusy || state.primaryRequestBusy) return;
        const live = state.projectDetail;
        if (!live || buildPhaseScopeKey(live) !== scopeKey) return;
        if (state.selectedProjectId && state.selectedProjectId !== live.id) return;
        if (state.selectedVolumeId !== undefined && state.selectedVolumeId !== live.selected_volume_id) return;
        const livePhase = Array.isArray(live.phases) ? live.phases.find((p) => p && p.id === pid) || null : null;
        const liveHeading = PHASE_PANEL_LABELS[pid] || (livePhase && livePhase.label) || PHASE_SHORT_LABELS[pid] || pid;
        if (resolvePhaseRerunAction(livePhase, live, pid, liveHeading).disabled) return;
        phaseRerunRequestBusy = true;
        rerunBtn.disabled = true;
        try {
          await startStudioRun({
            detail: live,
            mode: "single",
            phase: pid,
            rerun: true,
            voiceStrategy: els.phaseVoiceStrategy ? els.phaseVoiceStrategy.value : "ai",
          });
        } finally {
          phaseRerunRequestBusy = false;
          if (state.projectDetail) {
            renderSelectedPhasePanel(state.projectDetail);
          }
        }
      });
      const rerunActionWrap = document.createElement("sakuga-action");
      rerunActionWrap.setAttribute("variant", "icon");
      rerunActionWrap.setAttribute("size", "sm");
      rerunActionWrap.appendChild(rerunBtn);
      actionsWrap.appendChild(rerunActionWrap);

      panel.appendChild(actionsWrap);

      if (prevActionKind === "rerun" && !rerunBtn.disabled && typeof rerunBtn.focus === "function") {
        rerunBtn.focus();
      }
    }

    syncPhaseProgress(detail, opts);
    syncPhaseWorkspaces(detail, opts && opts.chapter !== undefined ? opts.chapter : getSelectedChapter(detail));
  }

  function renderReaderSubtitle(detail, chapter) {
    if (!els.readerSubtitle) return;
    if (!detail) {
      els.readerSubtitle.textContent = t("Nhập tệp EPUB hoặc PDF cục bộ để bắt đầu.");
      return;
    }
    if (!chapter) {
      els.readerSubtitle.textContent = describeScope(detail, detail.selected_volume_id);
      return;
    }
    const dur = formatDurationMs(chapter.duration_ms);
    const chapterText = t("Chương {index}: {title}", { index: chapter.index, title: chapter.title });
    const fullText = dur ? `${dur} · ${chapterText}` : chapterText;
    if (typeof els.readerSubtitle.appendChild !== "function" || typeof document.createElement !== "function") {
      els.readerSubtitle.textContent = fullText;
      return;
    }

    const existingBtn = typeof els.readerSubtitle.querySelector === "function"
      ? els.readerSubtitle.querySelector("#reader-chapter-title-btn")
      : null;
    const hadFocus = Boolean(existingBtn && typeof document !== "undefined" && document.activeElement === existingBtn);

    els.readerSubtitle.textContent = "";
    if (dur) {
      const prefix = document.createElement("span");
      prefix.className = "reader-subtitle-prefix";
      prefix.textContent = `${dur} · `;
      els.readerSubtitle.appendChild(prefix);
    }
    const titleBtn = existingBtn || document.createElement("button");
    titleBtn.type = "button";
    titleBtn.id = "reader-chapter-title-btn";
    titleBtn.className = "reader-subtitle-btn";
    titleBtn.dataset.projectId = detail.id;
    titleBtn.dataset.chapterId = String(chapter.id);
    titleBtn.textContent = chapterText;
    titleBtn.title = t("Bấm để hiện tùy chọn bỏ qua hoặc đưa chương vào lại");
    titleBtn.setAttribute("aria-controls", "reader-chapter-inclusion");
    if (!existingBtn) {
      titleBtn.addEventListener("click", () => {
        const curDetail = state.projectDetail;
        const curChapter = getSelectedChapter(curDetail);
        if (!curDetail || !curChapter) return;
        const key = buildChapterScopeKey(curDetail, curChapter.id);
        if (curChapter.included !== false && state.revealedChapterActionKey === key) {
          state.revealedChapterActionKey = "";
        } else {
          state.revealedChapterActionKey = key;
        }
        syncChapterInclusionBars(curDetail, curChapter);
      });
    }
    els.readerSubtitle.appendChild(titleBtn);
    if (hadFocus && typeof document !== "undefined" && document.activeElement !== titleBtn) {
      safeFocus(titleBtn);
    }
  }

  function renderEditionBar(detail) {
    if (!els.editionBar) return;
    const edition = getDetailEdition(detail);
    if (!detail || !edition) {
      els.editionBar.hidden = true;
      return;
    }

    els.editionBar.hidden = false;
    const jobActive = Boolean(detail.job && detail.job.active);
    const controlsDisabled = Boolean(jobActive || state.editionBusy || state.busyUpload);
    const activeLang = getEditionLanguage(detail) || "vi";
    const activeLangLabel = getEditionLanguageLabel(activeLang, edition.language_label || "");

    if (els.editionLanguageSelect) {
      const rawAvail = Array.isArray(edition.available_languages) && edition.available_languages.length > 0
        ? edition.available_languages
        : ["vi", "en", "zh"];
      const entries = [];
      const seen = new Set();
      for (const item of rawAvail) {
        const code = typeof item === "string"
          ? item.trim().toLowerCase()
          : (item && typeof item.code === "string" ? item.code.trim().toLowerCase() : (item && typeof item.language === "string" ? item.language.trim().toLowerCase() : ""));
        if (!code || seen.has(code)) continue;
        seen.add(code);
        const explicitLabel = item && typeof item === "object" && typeof item.label === "string" ? item.label.trim() : "";
        entries.push({ code, label: getEditionLanguageLabel(code, explicitLabel) });
      }
      if (!seen.has(activeLang)) {
        entries.unshift({ code: activeLang, label: activeLangLabel });
      }
      const nextSig = entries.map((e) => `${e.code}\u0000${e.label}`).join("\u0001");
      if (els.editionLanguageSelect.dataset?.editionLangSig !== nextSig) {
        els.editionLanguageSelect.textContent = "";
        for (const entry of entries) {
          const opt = document.createElement("option");
          opt.value = entry.code;
          opt.textContent = entry.label;
          els.editionLanguageSelect.appendChild(opt);
        }
        if (els.editionLanguageSelect.dataset) {
          els.editionLanguageSelect.dataset.editionLangSig = nextSig;
        }
        if (typeof els.editionLanguageSelect._syncOptionsIfNeeded === "function") {
          els.editionLanguageSelect._syncOptionsIfNeeded();
        }
      }
      if (els.editionLanguageSelect.value !== activeLang) {
        els.editionLanguageSelect.value = activeLang;
      }
      els.editionLanguageSelect.disabled = controlsDisabled;
    }

    const purpose = String(edition.purpose || "personal").trim().toLowerCase() === "commercial" ? "commercial" : "personal";
    if (els.editionPurposeSelect) {
      if (els.editionPurposeSelect.value !== purpose) {
        els.editionPurposeSelect.value = purpose;
      }
      els.editionPurposeSelect.disabled = controlsDisabled;
    }

    if (els.editionModeBadge) {
      const originalMode = isOriginalReadingEdition(edition);
      els.editionModeBadge.hidden = false;
      els.editionModeBadge.textContent = originalMode
        ? t("Đọc nguyên tác")
        : t("Dịch sang {language}", { language: activeLangLabel });
      els.editionModeBadge.title = originalMode
        ? t("Giữ nguyên chính tả và chữ viết gốc; bỏ qua bước dịch.")
        : t("Mặc định dịch sang tiếng Anh Mỹ hoặc Quan thoại chữ giản thể.");
      els.editionModeBadge.className = `edition-chip is-mode ${originalMode ? "is-original" : "is-translate"}`;
    }

    const rights = evaluateEditionRights(edition);
    if (els.editionRightsPill) {
      const showRightsPill = rights.purpose === "commercial";
      els.editionRightsPill.hidden = !showRightsPill;
      els.editionRightsPill.textContent = showRightsPill ? rights.pillText : "";
      els.editionRightsPill.className = `edition-chip is-rights is-${rights.tone}`;
      els.editionRightsPill.dataset.rightsState = rights.status;
    }

    if (els.editionRightsNote) {
      const showNote = Boolean(rights.noteText || rights.supertonicDisclosure);
      els.editionRightsNote.hidden = !showNote;
      els.editionRightsNote.textContent = "";
      els.editionRightsNote.className = `edition-rights-note is-${rights.tone}`;
      if (rights.noteText) {
        const primarySpan = document.createElement("span");
        primarySpan.textContent = rights.noteText;
        els.editionRightsNote.appendChild(primarySpan);
      }
      if (rights.supertonicDisclosure) {
        const discWrap = document.createElement("span");
        discWrap.className = "edition-rights-disclosure";
        if (rights.noteText) {
          discWrap.textContent = ` ${t("Lưu ý Supertonic 3 (chỉ tiếng Anh · chỉ giọng mẫu đăng ký, không áp dụng cho mọi tệp thủ công hay Quan thoại): nhà phát hành phải công bố rõ bản đọc do máy tạo (OpenRAIL mục (e)).")} `;
        } else {
          discWrap.textContent = `${t("Lưu ý Supertonic 3 (chỉ tiếng Anh · chỉ giọng mẫu đăng ký, không áp dụng cho mọi tệp thủ công hay Quan thoại): nhà phát hành phải công bố rõ bản đọc do máy tạo (OpenRAIL mục (e)).")} `;
        }
        const link = document.createElement("a");
        link.className = "inline-license-link";
        link.href = SUPERTONIC_OPENRAIL_LICENSE_URL;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = t("Giấy phép OpenRAIL");
        discWrap.appendChild(link);
        els.editionRightsNote.appendChild(discWrap);
      }
    }

    if (els.editionRebuildPill) {
      const needsRebuild = detailNeedsRebuild(detail);
      els.editionRebuildPill.hidden = !needsRebuild;
      els.editionRebuildPill.textContent = t("Cần tạo lại");
    }

    if (els.editionSourceBar) {
      const rawSrc = typeof edition.source_language === "string" ? edition.source_language.trim() : "";
      const isUnknownSrc = !rawSrc || rawSrc.toLowerCase() === "unknown" || rawSrc.toLowerCase() === "und";
      const confirmed = edition.source_confirmation_required !== true && edition.source_confirmed !== false && !isUnknownSrc;
      const sourceScopeKey = `${detail.id || ""}:${detail.selected_volume_id ?? "all"}:${rawSrc}`;
      if (state.editionSourceScopeKey !== sourceScopeKey) {
        state.editionSourceScopeKey = sourceScopeKey;
        state.editionSourceEditorOpen = false;
      }
      const controlsVisible = !confirmed || state.editionSourceEditorOpen;
      els.editionSourceBar.hidden = false;
      els.editionSourceBar.className = `edition-source-row ${confirmed ? "is-confirmed" : "is-unconfirmed"}${controlsVisible ? " is-editing" : ""}`;
      if (els.editionSourceStatus) {
        els.editionSourceStatus.textContent = confirmed
          ? t("Ngôn ngữ gốc của tập: {language}", {
              language: getSourceLanguageLabel(rawSrc, edition.source_language_label || ""),
            })
          : t("Chưa rõ ngôn ngữ gốc của tập này. Chọn và xác nhận trước khi chạy.");
      }
      if (els.editionSourceEditToggle) {
        els.editionSourceEditToggle.hidden = !confirmed;
        els.editionSourceEditToggle.disabled = controlsDisabled;
        els.editionSourceEditToggle.textContent = state.editionSourceEditorOpen ? t("Đóng") : t("Đổi");
        els.editionSourceEditToggle.setAttribute("aria-expanded", String(Boolean(state.editionSourceEditorOpen)));
        els.editionSourceEditToggle.setAttribute(
          "aria-label",
          state.editionSourceEditorOpen ? t("Đóng tùy chọn ngôn ngữ gốc") : t("Đổi ngôn ngữ gốc của tập"),
        );
      }
      if (els.editionSourceControls) {
        els.editionSourceControls.hidden = !controlsVisible;
      }
      if (els.editionSourceSelect) {
        const lowerSrc = rawSrc.toLowerCase();
        const selectVal = isUnknownSrc ? "" : (SOURCE_PRESET_CODES.has(lowerSrc) ? lowerSrc : "other");
        if (els.editionSourceSelect.dataset?.lastServerSource !== rawSrc) {
          els.editionSourceSelect.value = selectVal;
          if (els.editionSourceSelect.dataset) {
            els.editionSourceSelect.dataset.lastServerSource = rawSrc;
          }
          if (els.editionSourceCustomInput) {
            els.editionSourceCustomInput.value = selectVal === "other" ? rawSrc : "";
          }
        }
        els.editionSourceSelect.disabled = controlsDisabled;
      }
      if (els.editionSourceConfirmWrap) {
        els.editionSourceConfirmWrap.setAttribute("variant", confirmed ? "secondary" : "primary");
      }
      syncEditionSourceControlsState(detail);
    }
  }

  async function patchProjectEdition(patchFields, { toastSuccess = "" } = {}) {
    const detail = state.projectDetail;
    const edition = getDetailEdition(detail);
    if (!detail || !detail.id || !edition || state.editionBusy) return null;
    if (detail.job && detail.job.active) {
      showToast(t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi bản ngôn ngữ."), "error");
      renderEditionBar(detail);
      return null;
    }

    const targetProjectId = detail.id;
    const targetVolumeId = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    const expectedRunNumber = Number.isInteger(detail.active_run_number) && detail.active_run_number > 0
      ? detail.active_run_number
      : 1;
    const expectedLanguage = getEditionLanguage(detail) || "vi";
    const nextLanguage = patchFields && typeof patchFields.language === "string" && patchFields.language.trim()
      ? patchFields.language.trim().toLowerCase()
      : expectedLanguage;
    const reqSeq = ++state.editionReqSeq;

    const body = {
      language: nextLanguage,
      expected_run_number: expectedRunNumber,
      expected_language: expectedLanguage,
    };
    if (targetVolumeId !== null && targetVolumeId !== undefined) {
      body.volume_id = targetVolumeId;
    }
    if (patchFields && patchFields.purpose !== undefined) {
      body.purpose = patchFields.purpose;
    }
    if (patchFields && patchFields.source_language !== undefined) {
      body.source_language = patchFields.source_language;
    }
    if (patchFields && patchFields.source_confirmed !== undefined) {
      body.source_confirmed = Boolean(patchFields.source_confirmed);
    }
    if (patchFields && patchFields.tts_engine !== undefined) {
      body.tts_engine = patchFields.tts_engine;
      const curOverride = typeof edition.tts_engine_override === "string"
        ? edition.tts_engine_override.trim().toLowerCase()
        : "";
      body.expected_tts_engine = curOverride || "auto";
    }

    state.editionBusy = true;
    renderEditionBar(detail);
    renderSidebarEditionEngineControl(detail);
    try {
      const updated = await apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/edition`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (reqSeq !== state.editionReqSeq || state.selectedProjectId !== targetProjectId) {
        return null;
      }
      state.editionBusy = false;
      state.editionSourceEditorOpen = false;
      state.projectDetail = updated;
      state.selectedVolumeId = updated.selected_volume_id === undefined ? null : updated.selected_volume_id;
      state.revealedChapterActionKey = "";
      if (els.editionSourceSelect && els.editionSourceSelect.dataset) {
        delete els.editionSourceSelect.dataset.lastServerSource;
      }
      renderProjectList();
      renderVolumeAndChapters(updated);
      const activeChapter = getSelectedChapter(updated);
      renderReaderHeader(updated, activeChapter);
      renderOutputPane(updated);

      const reader = readerApi();
      if (reader) {
        await reader.loadChapter({
          projectId: updated.id,
          chapter: activeChapter,
          detail: updated,
          audioAvailable: Boolean(activeChapter && activeChapter.audio_ready && !activeChapter.audio_stale),
          preserveScroll: false,
        });
      }
      syncPlayerForChapter(updated, activeChapter, { autoplay: false, preferChapter: true });
      loadVoices(updated.id, updated.selected_volume_id, { language: getEditionLanguage(updated) });

      if (toastSuccess) {
        showToast(toastSuccess, "success");
      }
      return updated;
    } catch (err) {
      if (reqSeq === state.editionReqSeq) {
        state.editionBusy = false;
        if (state.projectDetail) {
          renderEditionBar(state.projectDetail);
          renderSidebarEditionEngineControl(state.projectDetail);
        }
      }
      if (err && (err.code === "stale_run" || err.code === "stale_language" || err.code === "stale_edition" || err.code === "stale_revision")) {
        showToast(err.message || t("Bản ngôn ngữ hoặc phiên bản đã thay đổi. Đang đồng bộ lại…"), "error");
        if (state.selectedProjectId === targetProjectId) {
          await loadProject(targetProjectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
        }
        return null;
      }
      showToast((err && err.message) || t("Không thể cập nhật thiết lập bản ngôn ngữ."), "error");
      return null;
    }
  }

  async function handleEditionEngineChange(nextValue) {
    const detail = state.projectDetail;
    const edition = getDetailEdition(detail);
    if (!detail || !edition || state.editionBusy) return null;
    const cleaned = String(nextValue || "").trim().toLowerCase();
    const desired = !cleaned || cleaned === "auto" ? "auto" : normalizeTtsEngine(cleaned);
    if (!desired) return null;
    const curOverride = typeof edition.tts_engine_override === "string"
      ? edition.tts_engine_override.trim().toLowerCase()
      : "";
    const curValue = curOverride || "auto";
    if (desired === curValue) return null;
    const toastSuccess = desired === "auto"
      ? t("Đã đặt bộ đọc bản này theo Tự động (cài đặt ứng dụng).")
      : t("Đã chọn bộ đọc {engine} cho bản ngôn ngữ này.", { engine: getTtsEngineLabel(desired) || desired });
    return patchProjectEdition({ tts_engine: desired }, { toastSuccess });
  }

  async function handleSentenceMutated(result) {
    const detail = state.projectDetail;
    if (!detail || !detail.id) return;
    if (result && result.detail && result.detail.id === detail.id) {
      state.projectDetail = result.detail;
      renderVolumeAndChapters(result.detail);
      const activeChapter = getSelectedChapter(result.detail);
      renderReaderHeader(result.detail, activeChapter);
      renderOutputPane(result.detail);
      syncPlayerForChapter(result.detail, activeChapter, { autoplay: false });
      return;
    }
    await loadProject(detail.id, state.selectedVolumeId, {
      silent: true,
      background: true,
      preserveView: true,
      skipAuxFetches: true,
      language: getEditionLanguage(detail),
    }).catch(() => {});
  }

  function renderReaderHeader(detail, chapter, opts = {}) {
    if (!detail) {
      if (els.projectTitle) els.projectTitle.textContent = "Story Audiobook";
      renderReaderSubtitle(null, null);
      renderReaderChapterInclusion(null, null);
      renderEditionBar(null);
      clearPhaseStripAndPanels();
      return;
    }

    if (chapter) {
      if (els.projectTitle) {
        els.projectTitle.textContent = t("{project} - Tập {volume} Chương {chapter}", {
          project: detail.title,
          volume: chapter.volume_id,
          chapter: chapter.index,
        });
      }
      renderReaderSubtitle(detail, chapter);
    } else {
      if (els.projectTitle) els.projectTitle.textContent = detail.title;
      renderReaderSubtitle(detail, null);
    }
    renderReaderChapterInclusion(detail, chapter);
    renderEditionBar(detail);

    // Update 5-phase <sakuga-tabs> & selected external phase panel
    if (els.phaseStrip && els.phaseStripRow && Array.isArray(detail.phases) && detail.phases.length > 0) {
      const wasHidden = Boolean(els.phaseStripRow.hidden);
      els.phaseStripRow.hidden = false;

      const scopeKey = buildPhaseScopeKey(detail);
      const scopeChanged = scopeKey !== state.phaseScopeKey;
      if (scopeChanged) {
        state.phaseScopeKey = scopeKey;
        state.selectedPhaseId = pickInitialPhaseId(detail);
        state.phasePanelSignatures = {};
        state.phaseManualTabSelection = false;
      } else if (!PHASE_ORDER.includes(state.selectedPhaseId)) {
        state.selectedPhaseId = pickInitialPhaseId(detail);
      }

      syncPhaseTabButtons(detail);

      const targetIndex = Math.max(0, PHASE_ORDER.indexOf(state.selectedPhaseId));
      if (scopeChanged || wasHidden || els.phaseStrip.selected !== targetIndex) {
        // Quiet programmatic sync: never emits change, never triggers POST/job/consent.
        els.phaseStrip.selected = targetIndex;
      }

      renderSelectedPhasePanel(detail, Object.assign({}, opts, { chapter }));
    } else {
      clearPhaseStripAndPanels();
    }
  }

  function inspectNextPhaseBlocker(detail) {
    if (!detail || !Array.isArray(detail.phases)) return null;
    const nextId = detail.next_phase;
    if (!nextId) return null;
    const phase = detail.phases.find((p) => p.id === nextId);
    if (!phase || !Array.isArray(phase.blockers) || phase.blockers.length === 0) return null;
    return { phase, blocker: phase.blockers[0] };
  }

  function getEffectiveVoiceStrategy() {
    return (els.phaseVoiceStrategy && els.phaseVoiceStrategy.value) || "ai";
  }

  function phaseMayIncurAiCost(phase, voiceStrategy) {
    if (!phase || phase.state === "done") return false;
    if (phase.id === "assign_voices") return voiceStrategy === "ai";
    if (phase.id === "synthesize_audio" || phase.id === "merge_export") return false;
    return Boolean(phase.may_incur_ai_cost);
  }

  function findNextIncompletePhase(detail) {
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) return null;
    if (detail.next_phase) {
      const match = detail.phases.find((p) => p && p.id === detail.next_phase);
      if (match && match.state !== "done") return match;
    }
    return detail.phases.find((p) => p && p.state !== "done") || null;
  }

  function resolvePrimaryOutputAction(detail) {
    const autoOn = isPhaseAutoEnabled();
    const inert = Boolean(state.busyUpload || state.primaryRequestBusy);
    if (!detail) {
      return {
        kind: "none",
        label: t("Bắt đầu"),
        desc: autoOn
          ? t("Chọn hoặc tạo dự án để tự động chạy 5 bước.")
          : t("Chọn hoặc tạo dự án để chạy từng bước một."),
        disabled: true,
        pauseMode: false,
        targetPhase: null,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: autoOn ? "continue" : "single",
      };
    }

    const job = detail.job || {};
    const jobActive = Boolean(job.active);
    const jobInScope = jobAppliesToDetailScope(detail, job);
    if (jobActive) {
      const pausing = isJobPausing(detail);
      const activeLabel = job.phase ? (PHASE_SHORT_LABELS[job.phase] || job.phase) : "";
      const hasForeignVol = Boolean(
        !jobInScope &&
        !isSingleVolumeProject(detail) &&
        Number.isInteger(job.volume_id),
      );
      let desc;
      if (pausing) {
        desc = formatPausingStatusMessage(detail);
      } else if (activeLabel && hasForeignVol) {
        desc = t("Đang chạy bước {label} ở Tập {volume}…", { label: activeLabel, volume: job.volume_id });
      } else if (activeLabel) {
        desc = t("Đang chạy bước {label}…", { label: activeLabel });
      } else if (hasForeignVol) {
        desc = t("Đang xử lý nền ở Tập {volume}…", { volume: job.volume_id });
      } else {
        desc = t("Đang xử lý nền…");
      }
      return {
        kind: "pause",
        label: pausing ? t("Đang tạm dừng…") : t("Tạm dừng"),
        desc,
        disabled: pausing || inert,
        pauseMode: true,
        targetPhase: null,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: job.mode === "single" ? "single" : "continue",
      };
    }

    const edition = getDetailEdition(detail);
    if (edition && (edition.source_confirmed === false || edition.source_confirmation_required === true)) {
      return {
        kind: "blocked",
        label: t("Bắt đầu"),
        desc: t("Hãy xác nhận ngôn ngữ gốc của tập trước khi bắt đầu."),
        disabled: true,
        pauseMode: false,
        targetPhase: null,
        advanceTabToPhaseId: null,
        blocker: { code: "source_language_unconfirmed", message: t("Hãy xác nhận ngôn ngữ gốc của tập trước khi bắt đầu.") },
        mode: autoOn ? "continue" : "single",
      };
    }

    const phases = Array.isArray(detail.phases) ? detail.phases : [];
    if (!detail.supports_pipeline || phases.length === 0) {
      const firstPhase = phases[0] || null;
      const firstBlocker = firstPhase && Array.isArray(firstPhase.blockers) ? firstPhase.blockers[0] : null;
      return {
        kind: "unsupported",
        label: t("Bắt đầu"),
        desc: (firstBlocker && firstBlocker.message) || t("Dự án chưa hỗ trợ chạy quy trình 5 bước trên Studio web."),
        disabled: true,
        pauseMode: false,
        targetPhase: firstPhase,
        advanceTabToPhaseId: null,
        blocker: firstBlocker || null,
        mode: autoOn ? "continue" : "single",
      };
    }

    const allDone = phases.every((p) => p && p.state === "done");
    if (allDone) {
      return {
        kind: "completed",
        label: t("Đã hoàn tất"),
        desc: t("Đã hoàn tất cả 5 bước trong phạm vi hiện tại."),
        disabled: true,
        pauseMode: false,
        targetPhase: null,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: autoOn ? "continue" : "single",
      };
    }

    const hasProgress = Boolean(
      phases.some((p) => p && (p.state === "done" || p.state === "partial" || Number(p.done_units || 0) > 0))
      || (jobInScope && job.status === "paused"),
    );
    const defaultActionLabel = hasProgress ? t("Tiếp tục") : t("Bắt đầu");
    const voiceStrategy = getEffectiveVoiceStrategy();
    const nextPhase = findNextIncompletePhase(detail);

    let targetPhase = nextPhase;
    let advanceTabToPhaseId = null;
    let selectedDoneIndex = null;

    if (!autoOn) {
      const selectedId = PHASE_ORDER.includes(state.selectedPhaseId)
        ? state.selectedPhaseId
        : (nextPhase ? nextPhase.id : PHASE_ORDER[0]);
      const selectedPhase = phases.find((p) => p && p.id === selectedId) || nextPhase;
      if (selectedPhase && selectedPhase.state === "done") {
        targetPhase = nextPhase;
        advanceTabToPhaseId = nextPhase ? nextPhase.id : null;
        selectedDoneIndex = selectedPhase.index;
      } else {
        targetPhase = selectedPhase;
      }
    }

    if (!targetPhase) {
      return {
        kind: "completed",
        label: t("Đã hoàn tất"),
        desc: t("Đã hoàn tất cả 5 bước trong phạm vi hiện tại."),
        disabled: true,
        pauseMode: false,
        targetPhase: null,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: autoOn ? "continue" : "single",
      };
    }

    const firstBlocker = Array.isArray(targetPhase.blockers) && targetPhase.blockers[0] ? targetPhase.blockers[0] : null;
    const shortLabel = PHASE_SHORT_LABELS[targetPhase.id] || targetPhase.label || targetPhase.id;
    const stepTag = t("bước {index}. {label}", { index: targetPhase.index, label: shortLabel });

    if (firstBlocker && firstBlocker.code === "dialogue_narrator_speaker" && firstBlocker.chapter_id) {
      return {
        kind: "repair",
        label: t("Sửa người nói"),
        desc: firstBlocker.message || t("Cần sửa người nói trước khi tiếp tục {step}.", { step: stepTag }),
        disabled: inert,
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId,
        blocker: firstBlocker,
        mode: "single",
      };
    }

    if (firstBlocker && firstBlocker.settings_tab) {
      return {
        kind: "settings",
        label: firstBlocker.label || t("Mở Cài đặt"),
        desc: firstBlocker.message || t("Thiếu cấu hình để chạy {step}.", { step: stepTag }),
        disabled: Boolean(state.busyUpload),
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId: null,
        blocker: firstBlocker,
        mode: autoOn ? "continue" : "single",
      };
    }

    if (targetPhase.state === "uncertain") {
      const uncertainBody = (firstBlocker && firstBlocker.message)
        || t("Có yêu cầu AI chưa rõ kết quả ở {step}.", { step: stepTag });
      const desc = selectedDoneIndex !== null
        ? t("Bước {index} đã xong · {detail}", { index: selectedDoneIndex, detail: uncertainBody })
        : uncertainBody;
      return {
        kind: "retry",
        label: t("Xác nhận gửi lại"),
        desc,
        disabled: inert,
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId,
        blocker: firstBlocker,
        mode: autoOn ? "continue" : "single",
      };
    }

    if (targetPhase.state === "running") {
      return {
        kind: "refreshing",
        label: defaultActionLabel,
        desc: "",
        disabled: true,
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: autoOn ? "continue" : "single",
      };
    }

    if (targetPhase.state === "blocked" || !targetPhase.can_run) {
      return {
        kind: "blocked",
        label: defaultActionLabel,
        desc: (firstBlocker && firstBlocker.message) || t("Chưa đủ điều kiện để chạy {step}.", { step: stepTag }),
        disabled: true,
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId: null,
        blocker: firstBlocker,
        mode: autoOn ? "continue" : "single",
      };
    }

    if (autoOn) {
      const remainingAi = phases.some((p) => p && p.state !== "done" && phaseMayIncurAiCost(p, voiceStrategy));
      const desc = hasProgress
        ? (remainingAi
          ? t("Đã bật chế độ tự động · Chạy tiếp từ {step} tới bước 5 (có thể dùng AI)", { step: stepTag })
          : t("Đã bật chế độ tự động · Chạy tiếp từ {step} tới bước 5 (cục bộ, 0 phí AI)", { step: stepTag }))
        : (remainingAi
          ? t("Đã bật chế độ tự động · Tự động chạy 5 bước từ {step} tới Ghép MP3 (có thể dùng AI)", { step: stepTag })
          : t("Đã bật chế độ tự động · Tự động chạy 5 bước từ {step} tới Ghép MP3 (cục bộ, 0 phí AI)", { step: stepTag }));
      return {
        kind: "run",
        label: defaultActionLabel,
        desc,
        disabled: inert,
        pauseMode: false,
        targetPhase,
        advanceTabToPhaseId: null,
        blocker: null,
        mode: "continue",
      };
    }

    const singleAi = phaseMayIncurAiCost(targetPhase, voiceStrategy);
    const singleDesc = singleAi
      ? t("Đã tắt chế độ tự động · Chạy riêng {step} (có thể dùng AI)", { step: stepTag })
      : t("Đã tắt chế độ tự động · Chạy riêng {step} (cục bộ, 0 phí AI)", { step: stepTag });
    const desc = selectedDoneIndex !== null
      ? t("Bước {index} đã xong · {detail}", { index: selectedDoneIndex, detail: singleDesc })
      : singleDesc;
    return {
      kind: "run",
      label: defaultActionLabel,
      desc,
      disabled: inert,
      pauseMode: false,
      targetPhase,
      advanceTabToPhaseId,
      blocker: null,
      mode: "single",
    };
  }

  function resolveMergedAudioDescriptor(detail) {
    const merged = detail && detail.merged_audio;
    if (!merged || typeof merged !== "object") return null;
    const ed = getDetailEdition(detail);
    const edLang = ed ? getEditionLanguage(detail) : "";
    const edLangLabel = edLang ? getEditionLanguageLabel(edLang, ed.language_label || "") : "";
    const keyLangPart = edLang ? `:${edLang}` : "";

    if (merged.available && (merged.stream_url || merged.download_url)) {
      const scope = detail.selected_volume_id === null ? "all" : String(detail.selected_volume_id);
      const scopeLabel = detail.selected_volume_id === null
        ? t("Toàn bộ truyện")
        : (merged.scope_label || describeScope(detail, detail.selected_volume_id));
      return {
        isWholeBookFallback: false,
        scope,
        scopeLabel,
        editionLanguage: edLang,
        editionLanguageLabel: edLangLabel,
        filename: merged.filename || "",
        audioRevision: merged.audio_revision || "",
        streamUrl: merged.stream_url || null,
        downloadUrl: merged.download_url || null,
        timelineUrl: merged.timeline_url || null,
        key: `merged:${detail.id}${keyLangPart}:${scope}`,
      };
    }

    const wb = merged.whole_book;
    if (
      detail.selected_volume_id !== null &&
      merged.all_scope_available &&
      wb &&
      typeof wb === "object" &&
      wb.available !== false &&
      (wb.stream_url || wb.download_url)
    ) {
      const rawLabel = typeof wb.scope_label === "string" ? wb.scope_label.trim() : "";
      const scopeLabel = (!rawLabel || rawLabel === "Toàn bộ truyện" || rawLabel === "Entire book")
        ? t("Toàn bộ truyện")
        : rawLabel;
      return {
        isWholeBookFallback: true,
        scope: "all",
        scopeLabel,
        editionLanguage: edLang,
        editionLanguageLabel: edLangLabel,
        filename: wb.filename || "",
        audioRevision: wb.audio_revision || "",
        streamUrl: wb.stream_url || null,
        downloadUrl: wb.download_url || null,
        timelineUrl: wb.timeline_url || null,
        key: `merged:${detail.id}${keyLangPart}:all`,
      };
    }

    return null;
  }

  function renderPreviousExportBox(detail) {
    if (!els.outputPreviousExport) return;
    const prevDesc = resolvePreviousExportDescriptor(detail);
    if (!detail || !prevDesc) {
      els.outputPreviousExport.hidden = true;
      if (els.playPreviousExportAction) els.playPreviousExportAction.hidden = true;
      if (els.playPreviousExportBtn) els.playPreviousExportBtn.hidden = true;
      if (els.downloadPreviousExportAction) els.downloadPreviousExportAction.hidden = true;
      if (els.downloadPreviousExportLink) {
        els.downloadPreviousExportLink.hidden = true;
        if (typeof els.downloadPreviousExportLink.removeAttribute === "function") {
          els.downloadPreviousExportLink.removeAttribute("href");
          els.downloadPreviousExportLink.removeAttribute("download");
        }
      }
      return;
    }

    const needsRebuild = detailNeedsRebuild(detail);
    const ed = getDetailEdition(detail);
    const isCommercial = Boolean(ed && String(ed.purpose || "").trim().toLowerCase() === "commercial");
    const commercialDownloadBlocked = Boolean(isCommercial && prevDesc.commercialEligible === false);
    els.outputPreviousExport.hidden = false;
    if (els.previousExportBadge) {
      els.previousExportBadge.textContent = prevDesc.languageLabel
        ? t("Bản xuất trước · {language}", { language: prevDesc.languageLabel })
        : t("Bản xuất trước");
    }
    if (els.previousExportRebuildNote) {
      els.previousExportRebuildNote.hidden = !needsRebuild;
      els.previousExportRebuildNote.textContent = t("Cần tạo lại");
    }
    if (els.previousExportCaption) {
      const cap = commercialDownloadBlocked
        ? (prevDesc.commercialReason || t("Bản xuất trước chưa được xác minh quyền thương mại nên không cho tải ở chế độ Để bán."))
        : (needsRebuild
          ? t("Nội dung hoặc giọng đã đổi — bản mới chỉ thay thế bản tải mặc định sau khi tạo và ghép lại.")
          : (prevDesc.label || t("Giữ lại bản MP3 đã xuất gần nhất để nghe đối chiếu.")));
      els.previousExportCaption.textContent = cap;
      els.previousExportCaption.hidden = !cap;
    }

    const canListen = Boolean(prevDesc.streamUrl);
    if (els.playPreviousExportBtn) {
      els.playPreviousExportBtn.hidden = !canListen;
      if (els.playPreviousExportAction) els.playPreviousExportAction.hidden = !canListen;
      if (canListen) {
        els.playPreviousExportBtn.textContent = prevDesc.languageLabel
          ? t("Nghe bản xuất trước ({language})", { language: prevDesc.languageLabel })
          : t("Nghe bản xuất trước");
      }
    }

    const canDownload = Boolean(prevDesc.downloadUrl && !commercialDownloadBlocked);
    if (els.downloadPreviousExportLink) {
      els.downloadPreviousExportLink.hidden = !canDownload;
      if (els.downloadPreviousExportAction) els.downloadPreviousExportAction.hidden = !canDownload;
      if (canDownload) {
        els.downloadPreviousExportLink.href = prevDesc.downloadUrl;
        const dlLabel = prevDesc.languageLabel
          ? t("Tải bản xuất trước ({language})", { language: prevDesc.languageLabel })
          : t("Tải bản xuất trước");
        els.downloadPreviousExportLink.textContent = dlLabel;
        if (typeof els.downloadPreviousExportLink.setAttribute === "function") {
          els.downloadPreviousExportLink.setAttribute("download", prevDesc.filename || "");
          els.downloadPreviousExportLink.setAttribute("aria-label", dlLabel);
          els.downloadPreviousExportLink.setAttribute("title", dlLabel);
        }
        if (els.downloadPreviousExportLink.dataset) {
          els.downloadPreviousExportLink.dataset.editionLanguage = prevDesc.language || "";
          els.downloadPreviousExportLink.dataset.previousExport = "1";
        }
      } else if (typeof els.downloadPreviousExportLink.removeAttribute === "function") {
        els.downloadPreviousExportLink.removeAttribute("href");
        els.downloadPreviousExportLink.removeAttribute("download");
      }
    }
  }

  function renderAudioFolderButton(detail) {
    const btn = els.openAudioFolderBtn;
    if (!btn) return;
    if (!detail) {
      btn.disabled = true;
      btn.title = t("Chọn dự án có tệp MP3 để mở thư mục cục bộ.");
      btn.setAttribute("aria-label", t("Mở thư mục MP3 cục bộ (chưa chọn dự án)"));
      return;
    }
    const folderInfo = detail.audio_folder;
    const hasAudioFolder = folderInfo
      ? Boolean(folderInfo.available)
      : Boolean(
          (detail.merged_audio && (detail.merged_audio.available || detail.merged_audio.all_scope_available)) ||
          (detail.stats && (Number(detail.stats.chapter_audio_chapters || 0) > 0 || Number(detail.stats.current_audio_chapters || 0) > 0)),
        );
    const mp3Count = folderInfo ? Number(folderInfo.mp3_count || 0) : 0;
    btn.disabled = !hasAudioFolder || Boolean(state.busyUpload || state.folderOpenBusy);
    if (hasAudioFolder) {
      const label = mp3Count > 0
        ? t("Mở thư mục MP3 cục bộ của dự án hiện tại ({count} tệp MP3)", { count: mp3Count })
        : t("Mở thư mục MP3 cục bộ của dự án hiện tại");
      btn.title = label;
      btn.setAttribute("aria-label", label);
    } else {
      btn.title = t("Dự án chưa có tệp MP3 nào. Hoàn tất bước 4 (Tạo audio) để tạo MP3.");
      btn.setAttribute("aria-label", t("Mở thư mục MP3 cục bộ (chưa có tệp MP3)"));
    }
  }

  function renderOutputPane(detail) {
    if (els.phaseAutoToggle) {
      const desiredAuto = isPhaseAutoEnabled();
      if (Boolean(els.phaseAutoToggle.checked) !== desiredAuto) {
        els.phaseAutoToggle.checked = desiredAuto;
      }
    }

    const action = resolvePrimaryOutputAction(detail);
    if (els.primaryActionBtn && els.primaryActionBtn.classList) {
      if (action.pauseMode) {
        els.primaryActionBtn.classList.add("is-pause-mode");
      } else {
        els.primaryActionBtn.classList.remove("is-pause-mode");
      }
    }
    if (els.primaryActionLabel) {
      els.primaryActionLabel.textContent = action.label;
    }
    if (els.primaryActionBtn) {
      if (action.desc) {
        els.primaryActionBtn.title = action.desc;
      } else if (typeof els.primaryActionBtn.removeAttribute === "function") {
        els.primaryActionBtn.removeAttribute("title");
      } else {
        els.primaryActionBtn.title = "";
      }
    }
    setButtonDisabled(els.primaryActionBtn, action.disabled);
    renderAudioFolderButton(detail);

    if (!detail) {
      if (els.outputMergedActions) els.outputMergedActions.hidden = true;
      if (els.downloadMergedAction) els.downloadMergedAction.hidden = true;
      if (els.downloadMergedLink) {
        els.downloadMergedLink.hidden = true;
        if (typeof els.downloadMergedLink.removeAttribute === "function") {
          els.downloadMergedLink.removeAttribute("href");
          els.downloadMergedLink.removeAttribute("download");
        }
        if (els.downloadMergedLink.dataset) {
          delete els.downloadMergedLink.dataset.mergedScope;
          delete els.downloadMergedLink.dataset.audioRevision;
        }
      }
      if (els.playMergedAction) els.playMergedAction.hidden = true;
      if (els.playMergedBtn) els.playMergedBtn.hidden = true;
      renderPreviousExportBox(null);
      renderJobStatusBox(null, null, action);
      if (els.voicesHeading) els.voicesHeading.textContent = t("Giọng đọc");
      if (els.sidebarOmniAddVoiceWrap) els.sidebarOmniAddVoiceWrap.hidden = true;
      if (els.sidebarEditionEngineRow) els.sidebarEditionEngineRow.hidden = true;
      if (els.voiceList) els.voiceList.textContent = "";
      if (els.voicesEmpty) {
        els.voicesEmpty.textContent = t("Chọn hoặc tạo dự án để xem danh sách giọng đọc.");
        els.voicesEmpty.hidden = false;
      }
      return;
    }

    const nextBlockerInfo = inspectNextPhaseBlocker(detail);
    const mergedDesc = resolveMergedAudioDescriptor(detail);
    const editionObj = getDetailEdition(detail);
    const isCommercialPurpose = Boolean(editionObj && String(editionObj.purpose || "").trim().toLowerCase() === "commercial");
    const commercialExportBlocked = Boolean(
      isCommercialPurpose && (
        (editionObj && editionObj.rights && editionObj.rights.export_allowed === false) ||
        (detail.merged_audio && detail.merged_audio.commercial_eligible === false)
      ),
    );
    const showMergedDownload = Boolean(mergedDesc && mergedDesc.downloadUrl && !commercialExportBlocked);
    const showMergedListen = Boolean(
      mergedDesc &&
      mergedDesc.streamUrl &&
      (mergedDesc.isWholeBookFallback || (detail.stats && detail.stats.merged_only_chapters > 0)),
    );

    if (els.downloadMergedLink) {
      els.downloadMergedLink.hidden = !showMergedDownload;
      if (els.downloadMergedAction) els.downloadMergedAction.hidden = !showMergedDownload;
      if (showMergedDownload) {
        const langLabel = mergedDesc.editionLanguageLabel || "";
        const dlText = langLabel
          ? t("Tải MP3 gộp · {language} ({scope})", { language: langLabel, scope: mergedDesc.scopeLabel })
          : t("Tải MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel });
        const dlAria = langLabel
          ? t("Tải tệp MP3 gộp · {language} ({scope})", { language: langLabel, scope: mergedDesc.scopeLabel })
          : t("Tải tệp MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel });
        els.downloadMergedLink.href = mergedDesc.downloadUrl;
        if (typeof els.downloadMergedLink.setAttribute === "function") {
          els.downloadMergedLink.setAttribute("download", mergedDesc.filename || "");
          els.downloadMergedLink.setAttribute("aria-label", dlAria);
          els.downloadMergedLink.setAttribute("title", dlAria);
        }
        els.downloadMergedLink.textContent = dlText;
        if (els.downloadMergedLink.dataset) {
          els.downloadMergedLink.dataset.mergedScope = mergedDesc.scope;
          els.downloadMergedLink.dataset.audioRevision = mergedDesc.audioRevision;
          els.downloadMergedLink.dataset.editionLanguage = mergedDesc.editionLanguage || "";
        }
      } else {
        if (typeof els.downloadMergedLink.removeAttribute === "function") {
          els.downloadMergedLink.removeAttribute("href");
          els.downloadMergedLink.removeAttribute("download");
        }
        if (els.downloadMergedLink.dataset) {
          delete els.downloadMergedLink.dataset.mergedScope;
          delete els.downloadMergedLink.dataset.audioRevision;
          delete els.downloadMergedLink.dataset.editionLanguage;
        }
      }
    }

    if (els.playMergedBtn) {
      els.playMergedBtn.hidden = !showMergedListen;
      if (els.playMergedAction) els.playMergedAction.hidden = !showMergedListen;
      if (showMergedListen) {
        const langLabel = mergedDesc.editionLanguageLabel || "";
        els.playMergedBtn.textContent = langLabel
          ? t("Nghe MP3 gộp · {language} ({scope})", { language: langLabel, scope: mergedDesc.scopeLabel })
          : t("Nghe MP3 gộp ({scope})", { scope: mergedDesc.scopeLabel });
        if (els.playMergedBtn.dataset) {
          els.playMergedBtn.dataset.mergedScope = mergedDesc.scope;
          els.playMergedBtn.dataset.audioRevision = mergedDesc.audioRevision;
          els.playMergedBtn.dataset.editionLanguage = mergedDesc.editionLanguage || "";
        }
      } else if (els.playMergedBtn.dataset) {
        delete els.playMergedBtn.dataset.mergedScope;
        delete els.playMergedBtn.dataset.audioRevision;
        delete els.playMergedBtn.dataset.editionLanguage;
      }
    }

    if (els.outputMergedActions) {
      els.outputMergedActions.hidden = !(showMergedDownload || showMergedListen);
    }

    renderPreviousExportBox(detail);

    // Compact Job / Blocker Status Box (strictly hidden at rest!)
    renderJobStatusBox(detail, nextBlockerInfo, action);

    // Voices heading
    if (els.voicesHeading) {
      const shortName = detail.title ? shortProjectCode(detail.title) : "";
      els.voicesHeading.textContent = shortName
        ? t("Giọng đọc · {name}", { name: shortName })
        : t("Giọng đọc");
    }
    renderSidebarEditionEngineControl(detail);
  }

  function renderSidebarEditionEngineControl(detail) {
    if (!els.sidebarEditionEngineRow || !els.editionTtsEngineSelect) return;
    const edition = getDetailEdition(detail);
    if (!detail || !edition) {
      els.sidebarEditionEngineRow.hidden = true;
      return;
    }
    const choices = resolveEditionEngineChoices(edition);
    if (choices.length === 0) {
      els.sidebarEditionEngineRow.hidden = true;
      return;
    }
    const override = typeof edition.tts_engine_override === "string"
      ? edition.tts_engine_override.trim().toLowerCase()
      : "";
    const effective = normalizeTtsEngine(edition.tts_engine || "");
    const effectiveLabel = effective ? (getTtsEngineLabel(effective) || effective) : "";
    const autoLabel = !override && effectiveLabel
      ? t("Tự động ({engine})", { engine: effectiveLabel })
      : t("Tự động (theo ứng dụng)");
    const desiredVal = override && choices.some((c) => c.id === override) ? override : "auto";
    const sig = `${autoLabel}\u0001${choices.map((c) => `${c.id}\u0000${c.label}`).join("\u0001")}`;
    const select = els.editionTtsEngineSelect;
    if (select.dataset?.editionEngineSig !== sig) {
      select.textContent = "";
      const autoOpt = document.createElement("option");
      autoOpt.value = "auto";
      autoOpt.textContent = autoLabel;
      select.appendChild(autoOpt);
      for (const ch of choices) {
        const opt = document.createElement("option");
        opt.value = ch.id;
        opt.textContent = ch.label;
        select.appendChild(opt);
      }
      if (select.dataset) select.dataset.editionEngineSig = sig;
    }
    if (select.value !== desiredVal) {
      select.value = desiredVal;
    }
    select.disabled = Boolean(state.editionBusy || (detail.job && detail.job.active));
    els.sidebarEditionEngineRow.hidden = false;
  }

  function renderJobStatusBox(detail, nextBlockerInfo, primaryAction = null) {
    if (!els.jobStatusBox) return false;
    if (!detail) {
      els.jobStatusBox.hidden = true;
      els.jobStatusBox.className = "job-status-box";
      if (els.jobStatusText) els.jobStatusText.textContent = "";
      syncPrimaryActionDescribedBy(false);
      return false;
    }
    const job = detail.job || {};
    const jobActive = Boolean(job.active);
    const pausing = isJobPausing(detail);
    const logs = Array.isArray(job.recent_logs) ? job.recent_logs : [];
    const dialogueIssues = Array.isArray(detail.dialogue_narrator_issues) ? detail.dialogue_narrator_issues : [];
    const action = primaryAction || resolvePrimaryOutputAction(detail);

    let show = false;
    let tone = "";
    let text = "";
    const actions = [];

    if (jobActive) {
      show = true;
      text = pausing ? formatPausingStatusMessage(detail) : (job.message || t("Đang chạy nền…"));
    } else if (job.status === "error" && job.error) {
      show = true;
      tone = "is-error";
      text = job.error;
    } else if (job.status === "uncertain") {
      show = true;
      tone = "is-warning";
      text = job.recovery_hint || t("Có yêu cầu AI chưa rõ kết quả cần xác nhận trước khi gửi lại.");
    } else if (dialogueIssues.length > 0) {
      show = true;
      tone = "is-error";
      text = t("Có {count} đoạn thoại gắn SYS_NARRATOR tại {chapter}.", {
        count: dialogueIssues[0].count,
        chapter: dialogueIssues[0].chapter_title,
      });
      actions.push({
        label: t("Sửa người nói"),
        onClick: () => runSpeakerRepair(detail.id, dialogueIssues[0].chapter_id),
      });
    } else if (action && action.kind === "settings" && action.blocker && action.blocker.settings_tab) {
      show = true;
      tone = "is-warning";
      text = action.blocker.message || action.desc || t("Thiếu cấu hình để tiếp tục.");
      const tab = action.blocker.settings_tab;
      actions.push({
        label: action.blocker.label || t("Mở Cài đặt"),
        onClick: (event) => openSettingsPage(tab, { opener: event && event.currentTarget ? event.currentTarget : null }),
      });
    } else if (nextBlockerInfo && nextBlockerInfo.blocker && nextBlockerInfo.blocker.settings_tab) {
      show = true;
      tone = "is-warning";
      text = nextBlockerInfo.blocker.message || t("Thiếu cấu hình để tiếp tục.");
      const tab = nextBlockerInfo.blocker.settings_tab;
      actions.push({
        label: t("Mở Cài đặt"),
        onClick: (event) => openSettingsPage(tab, { opener: event && event.currentTarget ? event.currentTarget : null }),
      });
    } else if (
      action &&
      (action.kind === "unsupported" || action.kind === "retry" || action.kind === "blocked") &&
      action.desc
    ) {
      show = true;
      tone = "is-warning";
      text = action.desc;
    }

    els.jobStatusBox.hidden = !show;
    els.jobStatusBox.className = "job-status-box" + (tone ? ` ${tone}` : "");
    syncPrimaryActionDescribedBy(show && Boolean(text));
    if (!show) {
      if (els.jobStatusText) els.jobStatusText.textContent = "";
      return false;
    }

    if (els.jobStatusText) els.jobStatusText.textContent = text;

    if (els.jobStatusActions) {
      els.jobStatusActions.textContent = "";
      els.jobStatusActions.hidden = actions.length === 0;
      for (const act of actions) {
        const sk = document.createElement("sakuga-studio-button");
        sk.setAttribute("variant", "secondary");
        sk.setAttribute("size", "sm");
        sk.setAttribute("sfx", "none");
        const b = document.createElement("button");
        b.type = "button";
        b.textContent = act.label;
        b.addEventListener("click", act.onClick);
        sk.appendChild(b);
        els.jobStatusActions.appendChild(sk);
      }
    }

    if (els.jobLogsDetails && els.jobLogsList) {
      els.jobLogsList.textContent = "";
      els.jobLogsDetails.hidden = logs.length === 0;
      for (const entry of logs) {
        const li = document.createElement("li");
        const ts = document.createElement("span");
        ts.className = "job-log-time";
        ts.textContent = formatTimeShort(entry.at);
        const msg = document.createElement("span");
        msg.textContent = entry.message || "";
        li.appendChild(ts);
        li.appendChild(msg);
        els.jobLogsList.appendChild(li);
      }
    }
    return true;
  }

  function describeSidebarRoleVoice(roleItem, voicesData) {
    if (!roleItem || !roleItem.assigned) {
      return {
        text: t("Chưa gán giọng"),
        tone: "unassigned",
        assignedValid: false,
      };
    }
    const label = roleItem.voice_label || roleItem.voice_id || t("Chưa rõ");
    if (!roleItem.model_matches) {
      return {
        text: t("Khác mô hình ({label})", { label }),
        tone: "warning",
        assignedValid: false,
      };
    }
    if (voicesData && voicesData.catalog_loaded && !roleItem.valid_in_catalog) {
      return {
        text: t("Ngoài danh mục ({label})", { label }),
        tone: "warning",
        assignedValid: false,
      };
    }
    return {
      text: label,
      tone: "assigned",
      assignedValid: true,
    };
  }

  function voiceRoleLabel(item) {
    return window.StoryPhaseVoices?.resolveRoleLabel?.(item) || item.label || item.role;
  }

  function formatVoiceTraits(roleItem) {
    if (!roleItem) return "";
    const rawTraits = typeof roleItem.traits === "string" ? roleItem.traits.trim() : "";
    const gender = typeof roleItem.gender === "string" ? roleItem.gender.trim().toLowerCase() : "";
    let genderLabel = "";
    if (gender === "male") genderLabel = t("Nam");
    else if (gender === "female") genderLabel = t("Nữ");
    else if (gender && gender !== "unknown" && gender !== "narrator") genderLabel = roleItem.gender.trim();

    if (genderLabel && rawTraits) return `${genderLabel} · ${rawTraits}`;
    if (rawTraits) return rawTraits;
    if (genderLabel) return genderLabel;
    return "";
  }

  function renderVoicesList(voicesData) {
    renderSidebarTtsInstall(voicesData);
    renderSidebarOmniAddVoice(voicesData);
    if (!els.voiceList) {
      if (typeof syncPhaseWorkspaces === "function") syncPhaseWorkspaces();
      return;
    }
    const focusedRole = document.activeElement?.closest?.("#voice-list .voice-row")?.dataset?.role;
    const prevDialogOpener = els.voiceDialog ? dialogOpeners.get(els.voiceDialog) : null;
    const dialogOpenedFromSidebar = Boolean(
      prevDialogOpener && (
        (typeof els.voiceList.contains === "function" && els.voiceList.contains(prevDialogOpener)) ||
        (prevDialogOpener.dataset && prevDialogOpener.dataset.voiceOpener === "sidebar")
      ),
    );
    els.voiceList.textContent = "";
    const roles = (voicesData && Array.isArray(voicesData.roles)) ? voicesData.roles : [];
    if (els.voicesEmpty) {
      els.voicesEmpty.hidden = roles.length > 0;
      if (roles.length === 0 && state.projectDetail) {
        els.voicesEmpty.textContent = t("Chưa có nhân vật. Chạy bước 1 (Phân tích) để nhận diện nhân vật.");
      }
    }
    if (roles.length > 0) {
      const avatars = avatarApi();
      for (const item of roles) {
        const li = document.createElement("li");
        li.className = "voice-row";
        li.dataset.role = item.role;

        const roleLabel = voiceRoleLabel(item);
        const voiceInfo = describeSidebarRoleVoice(item, voicesData);
        const traitsText = formatVoiceTraits(item);

        if (avatars && typeof avatars.createAvatarSvg === "function") {
          const avatarGender = item.role === "narrator" ? "narrator" : (item.gender || "unknown");
          li.appendChild(avatars.createAvatarSvg(roleLabel, avatarGender, 32, item.role));
        }

        const info = document.createElement("div");
        info.className = "voice-info";
        const nameEl = document.createElement("div");
        nameEl.className = "voice-name";
        nameEl.textContent = roleLabel;
        nameEl.title = roleLabel;

        const assignedEl = document.createElement("div");
        assignedEl.className = `voice-assigned is-${voiceInfo.tone}`;
        assignedEl.textContent = voiceInfo.text;
        assignedEl.title = voiceInfo.text;

        info.appendChild(nameEl);
        info.appendChild(assignedEl);
        if (traitsText) {
          const descEl = document.createElement("div");
          descEl.className = "voice-desc";
          descEl.textContent = traitsText;
          descEl.title = traitsText;
          info.appendChild(descEl);
        }
        li.appendChild(info);

        const actionLabel = voiceInfo.assignedValid ? t("Đổi giọng") : t("Gán giọng", { count: 1 });
        const actionAria = voiceInfo.assignedValid
          ? t("Đổi giọng cho {name}", { name: roleLabel })
          : t("Gán giọng cho {name}", { name: roleLabel });
        const actionBtn = document.createElement("button");
        actionBtn.type = "button";
        actionBtn.dataset.voiceOpener = "sidebar";
        actionBtn.className = voiceInfo.assignedValid
          ? "voice-action-btn"
          : "voice-action-btn is-assign";
        actionBtn.textContent = actionLabel;
        actionBtn.setAttribute("aria-label", actionAria);
        actionBtn.title = actionAria;
        actionBtn.addEventListener("click", () => {
          openVoiceDialog(item, actionBtn);
        });
        const actionWrap = document.createElement("sakuga-action");
        actionWrap.className = "voice-row-action";
        actionWrap.setAttribute("size", "xs");
        actionWrap.setAttribute("variant", voiceInfo.assignedValid ? "secondary" : "primary");
        actionWrap.appendChild(actionBtn);
        actionWrap.addEventListener("click", (evt) => {
          if (!evt || !evt.target) {
            actionBtn.click();
          }
        });
        li.appendChild(actionWrap);
        els.voiceList.appendChild(li);
        // The save and its background refresh both replace the sidebar role's original button.
        if (dialogOpenedFromSidebar && els.voiceDialog?.open && state.pendingVoiceRole?.role === item.role) {
          dialogOpeners.set(els.voiceDialog, actionBtn);
        } else if (focusedRole && focusedRole === item.role) {
          safeFocus(actionBtn);
        }
      }
    }
    if (typeof syncPhaseWorkspaces === "function") {
      syncPhaseWorkspaces();
    }
  }

  function renderRunsPicker(runsPayload) {
    if (!els.runPickerWrap || !els.runSelect) return;
    const runs = (runsPayload && Array.isArray(runsPayload.runs)) ? runsPayload.runs : [];
    const detail = state.projectDetail;
    if (!detail || runs.length <= 1) {
      els.runPickerWrap.hidden = true;
      return;
    }
    els.runPickerWrap.hidden = false;
    els.runSelect.textContent = "";
    for (const r of runs) {
      const opt = document.createElement("option");
      opt.value = String(r.number);
      const tags = [];
      if (r.main) tags.push(t("chính"));
      if (r.active) tags.push(t("đang mở"));
      opt.textContent = tags.length
        ? t("Bản #{number} ({tags})", { number: r.number, tags: tags.join(", ") })
        : t("Bản #{number}", { number: r.number });
      els.runSelect.appendChild(opt);
    }
    els.runSelect.value = String(runsPayload.active_run_number || detail.active_run_number || 1);
    els.runSelect.disabled = Boolean(detail.job && detail.job.active) || state.busyUpload;
  }

  // ------------------------------------------------------------------
  // Chapter Selection & Sync with Reader + Player
  // ------------------------------------------------------------------

  function buildMergedPlayerTrack(detail, mergedDesc) {
    const langLabel = mergedDesc.editionLanguageLabel || "";
    return {
      kind: "merged",
      key: mergedDesc.key,
      projectId: detail.id,
      chapterId: null,
      scope: mergedDesc.scope,
      scopeLabel: mergedDesc.scopeLabel,
      isWholeBookFallback: mergedDesc.isWholeBookFallback,
      isPreviousExport: false,
      editionLanguage: mergedDesc.editionLanguage || "",
      editionLanguageLabel: langLabel,
      filename: mergedDesc.filename || "",
      title: langLabel
        ? t("MP3 gộp · {language} · {scope}", { language: langLabel, scope: mergedDesc.scopeLabel })
        : t("MP3 gộp · {scope}", { scope: mergedDesc.scopeLabel }),
      audioUrl: mergedDesc.streamUrl,
      downloadUrl: mergedDesc.downloadUrl,
      timelineUrl: mergedDesc.timelineUrl,
      audioRevision: mergedDesc.audioRevision || "",
    };
  }

  function buildPreviousExportPlayerTrack(detail, prevDesc) {
    const langLabel = prevDesc.languageLabel || "";
    return {
      kind: "merged",
      key: prevDesc.key,
      projectId: detail.id,
      chapterId: null,
      scope: prevDesc.scope,
      scopeLabel: prevDesc.scopeLabel,
      isWholeBookFallback: prevDesc.scope === "all",
      isPreviousExport: true,
      editionLanguage: prevDesc.language || "",
      editionLanguageLabel: langLabel,
      filename: prevDesc.filename || "",
      title: langLabel
        ? t("Bản xuất trước · {language}", { language: langLabel })
        : t("Bản xuất trước"),
      audioUrl: prevDesc.streamUrl,
      downloadUrl: prevDesc.downloadUrl,
      timelineUrl: null,
      audioRevision: prevDesc.audioRevision || "",
    };
  }

  function playPreviousExportAudio(detail) {
    const prevDesc = resolvePreviousExportDescriptor(detail);
    const player = playerApi();
    if (!player || !prevDesc || !prevDesc.streamUrl) {
      showToast(t("Chưa có bản xuất trước khả dụng cho phạm vi này."), "error");
      return;
    }
    player.loadTrack(buildPreviousExportPlayerTrack(detail, prevDesc), { autoplay: true });
  }

  function syncPlayerForChapter(detail, chapter, { autoplay = false, preferChapter = false } = {}) {
    const player = playerApi();
    if (!player) return;
    if (!detail || !chapter) {
      player.clearTrack();
      return;
    }
    const ed = getDetailEdition(detail);
    const edLang = ed ? getEditionLanguage(detail) : "";
    const edLangLabel = edLang ? getEditionLanguageLabel(edLang, ed.language_label || "") : "";
    const mergedDesc = resolveMergedAudioDescriptor(detail);
    const prevDesc = resolvePreviousExportDescriptor(detail);
    const curTrack = player.getState().track;
    const keepingActivePrevious = Boolean(
      !preferChapter &&
      prevDesc &&
      prevDesc.streamUrl &&
      curTrack &&
      curTrack.isPreviousExport &&
      curTrack.projectId === detail.id &&
      curTrack.key === prevDesc.key,
    );
    if (keepingActivePrevious) {
      player.loadTrack(buildPreviousExportPlayerTrack(detail, prevDesc), { autoplay });
      return;
    }
    const keepingActiveMerged = Boolean(
      !preferChapter &&
      mergedDesc &&
      mergedDesc.streamUrl &&
      curTrack &&
      curTrack.kind === "merged" &&
      !curTrack.isPreviousExport &&
      curTrack.projectId === detail.id &&
      curTrack.key === mergedDesc.key,
    );
    if (keepingActiveMerged) {
      player.loadTrack(buildMergedPlayerTrack(detail, mergedDesc), { autoplay });
      return;
    }
    if (chapter.audio_ready && chapter.audio_url && !chapter.audio_stale) {
      const key = edLang ? `${detail.id}:${edLang}:${chapter.id}` : `${detail.id}:${chapter.id}`;
      player.loadTrack(
        {
          kind: "chapter",
          key,
          projectId: detail.id,
          chapterId: chapter.id,
          title: chapter.title,
          editionLanguage: edLang,
          editionLanguageLabel: edLangLabel,
          isPreviousExport: false,
          filename: chapter.filename || "",
          audioUrl: chapter.audio_url,
          downloadUrl: chapter.download_url,
          timelineUrl: chapter.timeline_url,
          audioRevision: chapter.audio_revision || "",
        },
        { autoplay },
      );
      return;
    }
    if (mergedDesc && mergedDesc.streamUrl && chapter.audio_merged_only) {
      player.loadTrack(buildMergedPlayerTrack(detail, mergedDesc), { autoplay });
      return;
    }
    player.clearTrack();
  }

  async function selectChapter(chapterId, { forceReaderReload = false } = {}) {
    const detail = state.projectDetail;
    if (!detail) return;
    const ch = (detail.chapters || []).find((c) => c.id === chapterId) || (detail.chapters || [])[0] || null;
    const prevChapterId = state.selectedChapterId;
    state.selectedChapterId = ch ? ch.id : null;

    // Highlight in chapter list
    if (els.chapterList && typeof els.chapterList.querySelectorAll === "function") {
      for (const item of els.chapterList.querySelectorAll(".chapter-item")) {
        if (ch && Number(item.dataset.chapterId) === ch.id) {
          item.setAttribute("aria-current", "true");
        } else {
          item.removeAttribute("aria-current");
        }
      }
    }

    renderReaderHeader(detail, ch);
    syncChapterInclusionBars(detail, ch);
    syncPlayerForChapter(detail, ch, { autoplay: false, preferChapter: true });

    const reader = readerApi();
    if (reader && (forceReaderReload || prevChapterId !== state.selectedChapterId || reader.getState().chapterId !== state.selectedChapterId)) {
      await reader.loadChapter({
        projectId: detail.id,
        chapter: ch,
        detail,
        audioAvailable: Boolean(ch && ch.audio_ready && !ch.audio_stale),
      });
    }
  }

  function playMergedAudio(detail) {
    const mergedDesc = resolveMergedAudioDescriptor(detail);
    const player = playerApi();
    if (!player || !mergedDesc || !mergedDesc.streamUrl) {
      showToast(t("Chưa có tệp MP3 gộp hiện hành cho phạm vi này."), "error");
      return;
    }
    player.loadTrack(buildMergedPlayerTrack(detail, mergedDesc), { autoplay: true });
  }

  async function handleGuardedAudioDownloadClick(anchorEl, event) {
    if (!anchorEl || !event) return;
    if (
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      (typeof event.button === "number" && event.button !== 0)
    ) {
      return;
    }
    if (anchorEl.dataset && anchorEl.dataset.bypassDownloadGuard === "1") {
      return;
    }
    const href = typeof anchorEl.getAttribute === "function" ? anchorEl.getAttribute("href") : anchorEl.href;
    if (
      !href ||
      anchorEl.hidden ||
      (typeof anchorEl.getAttribute === "function" && anchorEl.getAttribute("aria-disabled") === "true")
    ) {
      if (typeof event.preventDefault === "function") event.preventDefault();
      return;
    }
    if (typeof fetch !== "function") {
      return;
    }
    if (typeof event.preventDefault === "function") event.preventDefault();
    try {
      const resp = await fetch(href, {
        method: "HEAD",
        credentials: "same-origin",
        headers: { "X-Studio-Locale": uiLocale() },
      });
      if (resp.ok || resp.status === 405) {
        const contentType = String(resp.headers && resp.headers.get ? (resp.headers.get("content-type") || "") : "").toLowerCase();
        if (resp.status !== 405 && contentType.includes("application/json")) {
          throw Object.assign(new Error("stale"), { status: 409 });
        }
        if (anchorEl.dataset) anchorEl.dataset.bypassDownloadGuard = "1";
        try {
          anchorEl.click();
        } finally {
          if (anchorEl.dataset) delete anchorEl.dataset.bypassDownloadGuard;
        }
        return;
      }
      if (resp.status === 409 || resp.status === 404) {
        showToast(t("Liên kết MP3 đã cũ hoặc không còn hiệu lực. Đang tải lại trạng thái mới nhất…"), "error");
        if (state.selectedProjectId) {
          loadProject(state.selectedProjectId, state.selectedVolumeId, { silent: true, preserveView: true }).catch(() => {});
        }
        return;
      }
      showToast(t("Không thể tải tệp MP3 lúc này."), "error");
    } catch (_err) {
      showToast(t("Liên kết MP3 đã cũ hoặc không còn hiệu lực. Đang tải lại trạng thái mới nhất…"), "error");
      if (state.selectedProjectId) {
        loadProject(state.selectedProjectId, state.selectedVolumeId, { silent: true, preserveView: true }).catch(() => {});
      }
    }
  }

  async function handleStaleOrBrokenAudioTrack(track, { isAudioError = false } = {}) {
    const key = track ? `${track.projectId || ""}:${track.key || ""}:${track.audioRevision || ""}:${track.audioUrl || ""}` : "";
    let isStale = !isAudioError;
    if (isAudioError && track && track.audioUrl && typeof fetch === "function") {
      try {
        const resp = await fetch(track.audioUrl, {
          method: "HEAD",
          credentials: "same-origin",
          headers: { "X-Studio-Locale": uiLocale() },
        });
        if (resp.status === 409 || resp.status === 404) {
          isStale = true;
        }
      } catch (_err) {
        // Network error — keep default playback error message.
      }
    }
    if (isStale) {
      showToast(t("Liên kết MP3 đã cũ hoặc không còn hiệu lực. Đang tải lại trạng thái mới nhất…"), "error");
      if (key && state.lastStaleAudioRefreshKey !== key && state.selectedProjectId) {
        state.lastStaleAudioRefreshKey = key;
        loadProject(state.selectedProjectId, state.selectedVolumeId, { silent: true, preserveView: true }).catch(() => {});
      }
      return;
    }
    showToast(t("Không phát được tệp MP3 này."), "error");
  }

  // ------------------------------------------------------------------
  // Data Loading & Lightweight GET P/job Polling
  // ------------------------------------------------------------------

  function stopPolling() {
    if (state.pollTimer !== null) {
      window.clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function getPollingDelayMs() {
    const detail = state.projectDetail;
    if (detail && detail.job && detail.job.active && isJobPausing(detail)) {
      const entry = getPendingPauseForDetail(detail);
      const jobKey = `${detail.id}:${detail.active_run_number || 0}:${detail.job.job_id || ""}`;
      let startedAt = entry ? entry.startedAt : 0;
      if (!startedAt) {
        if (!state.pauseFastPollWindow || state.pauseFastPollWindow.key !== jobKey) {
          state.pauseFastPollWindow = { key: jobKey, startedAt: Date.now() };
        }
        startedAt = state.pauseFastPollWindow.startedAt;
      }
      if (Date.now() - startedAt < PAUSE_FAST_POLL_WINDOW_MS) {
        return PAUSE_FAST_POLL_MS;
      }
    } else {
      state.pauseFastPollWindow = null;
    }
    return NORMAL_POLL_MS;
  }

  function schedulePolling() {
    stopPolling();
    const detail = state.projectDetail;
    const jobActive = Boolean(detail && detail.job && detail.job.active);
    const otherActive = state.projects.some((p) => p.job_active);
    if (!jobActive && !otherActive) {
      state.pauseFastPollWindow = null;
      return;
    }
    const delayMs = getPollingDelayMs();
    state.pollTimer = window.setTimeout(async () => {
      try {
        const selectedSummary = state.projects.find((p) => p.id === state.selectedProjectId);
        const selectedRunning = Boolean(
          (state.projectDetail && state.projectDetail.job && state.projectDetail.job.active)
          || (selectedSummary && selectedSummary.job_active),
        );
        if (state.projectDetail && state.selectedProjectId && selectedRunning) {
          await pollActiveProjectJob();
        } else {
          await refreshProjects();
        }
      } catch (_err) {
        // Keep polling resilient on transient errors.
      }
      schedulePolling();
    }, delayMs);
  }

  async function pollActiveProjectJob() {
    const detail = state.projectDetail;
    if (!detail) return;
    const pid = detail.id;
    const pollId = ++state.pollSeq;
    const pollLocaleEpoch = state.localeEpoch;
    const runParam = Number.isInteger(detail.active_run_number) ? `?expected_run_number=${detail.active_run_number}` : "";
    let pollData = null;
    try {
      pollData = await apiRequest(`/api/projects/${encodeURIComponent(pid)}/job${runParam}`);
    } catch (err) {
      if (pollId !== state.pollSeq || pollLocaleEpoch !== state.localeEpoch) return;
      if (err && err.code === "stale_run" && state.selectedProjectId === pid) {
        clearPendingPause(pid);
        await loadProject(pid, state.selectedVolumeId, { silent: true, liveProgress: true });
      }
      return;
    }
    if (
      pollId !== state.pollSeq ||
      pollLocaleEpoch !== state.localeEpoch ||
      !pollData ||
      !pollData.job ||
      state.selectedProjectId !== pid ||
      !state.projectDetail ||
      state.projectDetail.id !== pid
    ) {
      return;
    }
    const nextJob = pollData.job;
    const prevPhase = state.lastJobPhase;
    const prevStatus = state.lastJobStatus;
    const prevJobId = state.lastJobId;
    const prevProgressDone = state.lastJobProgressDone;
    const prevProgressTotal = state.lastJobProgressTotal;
    const prevUpdatedAt = state.lastJobUpdatedAt;
    const changedIds = Array.isArray(nextJob.changed_chapter_ids) ? nextJob.changed_chapter_ids : [];
    const nextJobId = typeof nextJob.job_id === "string" ? nextJob.job_id : "";
    const nextStatus = typeof nextJob.status === "string" ? nextJob.status : "";
    const nextProgressDone = Number(nextJob.progress_done) || 0;
    const nextProgressTotal = Number(nextJob.progress_total) || 0;
    const nextUpdatedAt = typeof nextJob.updated_at === "string" ? nextJob.updated_at : "";

    const phaseChanged = nextJob.phase !== prevPhase;
    const statusChanged = nextStatus !== prevStatus;
    const jobChanged = Boolean(nextJobId && nextJobId !== prevJobId);
    const chaptersGrew = changedIds.length > state.lastJobChangedCount;
    const progressChanged = nextProgressDone !== prevProgressDone || nextProgressTotal !== prevProgressTotal;
    const updatedWhileActive = Boolean(nextJob.active && nextUpdatedAt && nextUpdatedAt !== prevUpdatedAt);
    const finishedNow = !nextJob.active;

    state.lastJobPhase = nextJob.phase;
    state.lastJobStatus = nextStatus;
    state.lastJobId = nextJobId;
    state.lastJobChangedCount = changedIds.length;
    state.lastJobProgressDone = nextProgressDone;
    state.lastJobProgressTotal = nextProgressTotal;
    state.lastJobUpdatedAt = nextUpdatedAt;

    // Update lightweight status immediately without touching reader scroll or audio playback!
    state.projectDetail.job = nextJob;
    if (finishedNow && nextStatus === "uncertain" && jobMatchesDetailExactScope(state.projectDetail, nextJob)) {
      // Show the retry action as soon as /job settles, while the full phase plan is loading.
      const phase = state.projectDetail.phases?.find((item) => item.id === nextJob.phase);
      if (phase) phase.state = "uncertain";
    }
    reconcilePendingPause(state.projectDetail);
    const pausingNow = isJobPausing(state.projectDetail);

    if (finishedNow || statusChanged) {
      renderOutputPane(state.projectDetail);
      renderSelectedPhasePanel(state.projectDetail);
    } else {
      renderJobStatusBox(
        state.projectDetail,
        inspectNextPhaseBlocker(state.projectDetail),
        resolvePrimaryOutputAction(state.projectDetail),
      );
    }

    if (phaseChanged || jobChanged || chaptersGrew || finishedNow) {
      await Promise.all([
        refreshProjects().catch(() => {}),
        loadProject(pid, state.selectedVolumeId, {
          silent: true,
          background: true,
          liveProgress: true,
          changedChapterIds: changedIds,
        }),
      ]);
    } else if ((!pausingNow && nextJob.active) || progressChanged || updatedWhileActive) {
      await loadProject(pid, state.selectedVolumeId, {
        silent: true,
        background: true,
        liveProgress: true,
        changedChapterIds: changedIds,
        skipAuxFetches: true,
      });
    }
  }

  function refreshOpenProjectDialogsForLocale() {
    if (
      els.projectRenameDialog &&
      els.projectRenameDialog.open &&
      els.projectRenameError &&
      !els.projectRenameError.hidden &&
      state.projectRenameErrorSource &&
      state.projectRenameErrorSource.key
    ) {
      els.projectRenameError.textContent = t(
        state.projectRenameErrorSource.key,
        state.projectRenameErrorSource.params || {},
      );
    }
    if (
      els.projectDeleteDialog &&
      els.projectDeleteDialog.open &&
      els.projectDeleteError &&
      !els.projectDeleteError.hidden &&
      state.projectDeleteErrorSource &&
      state.projectDeleteErrorSource.key
    ) {
      els.projectDeleteError.textContent = t(
        state.projectDeleteErrorSource.key,
        state.projectDeleteErrorSource.params || {},
      );
    }
  }

  function refreshModuleLocales() {
    const reader = readerApi();
    if (reader) {
      try {
        if (typeof reader.refreshLocale === "function") {
          reader.refreshLocale();
        } else if (typeof reader.onLocaleChange === "function") {
          reader.onLocaleChange();
        } else if (!state.projectDetail && typeof reader.renderEmptyLibrary === "function") {
          reader.renderEmptyLibrary((state.status && state.status.max_upload_mb) || 100);
        }
      } catch (_err) {
        // Keep Studio locale switch resilient if reader refresh throws.
      }
    }

    const player = playerApi();
    if (player) {
      try {
        if (typeof player.refreshLocale === "function") {
          player.refreshLocale();
        } else if (typeof player.onLocaleChange === "function") {
          player.onLocaleChange();
        }
      } catch (_err) {
        // Keep Studio locale switch resilient if player refresh throws.
      }
    }

    const translationMod = typeof window !== "undefined" ? window.StoryPhaseTranslation : null;
    if (translationMod) {
      try {
        if (typeof translationMod.refreshLocale === "function") {
          translationMod.refreshLocale();
        } else if (typeof translationMod.onLocaleChange === "function") {
          translationMod.onLocaleChange();
        }
      } catch (_err) {
        // Keep Studio locale switch resilient if translation view refresh throws.
      }
    }

    const voicesMod = typeof window !== "undefined" ? window.StoryPhaseVoices : null;
    if (voicesMod) {
      try {
        if (typeof voicesMod.refreshLocale === "function") {
          voicesMod.refreshLocale();
        } else if (typeof voicesMod.onLocaleChange === "function") {
          voicesMod.onLocaleChange();
        }
      } catch (_err) {
        // Keep Studio locale switch resilient if voices view refresh throws.
      }
    }
  }

  function handleLocaleChange(event) {
    state.localeEpoch += 1;
    state.pollSeq += 1;
    syncViewAccessibilityMeta();
    if (!state.pendingProjectId && !state.scopeTransitioning) {
      state.loadRequestSeq += 1;
      state.voicesSeq += 1;
    }
    state.phasePanelSignatures = {};

    // Unique workspace-owned state refreshes (project context menu, open rename/delete dialogs, empty chapter/run panes).
    syncProjectContextMenuState();
    refreshOpenProjectDialogsForLocale();
    if (!state.projectDetail) {
      renderVolumeAndChapters(null);
      renderRunsPicker(null);
      if (!state.status) {
        renderReaderHeader(null, null);
        renderOutputPane(null);
      }
    }

    // Sibling modules (reader, player, phase-translation, phase-voices) subscribe directly to studio:localechange.
    // Only invoke their hooks manually when handleLocaleChange() is called programmatically without an event.
    if (!event) {
      refreshModuleLocales();
    }

    if (typeof refreshLocalizedAuxiliaryUi === "function") {
      try {
        const auxResult = refreshLocalizedAuxiliaryUi();
        if (auxResult && typeof auxResult.catch === "function") {
          auxResult.catch(() => {});
        }
      } catch (_err) {
        // Keep Studio locale switch resilient if auxiliary refresh throws.
      }
      return;
    }

    // Fallback when refreshLocalizedAuxiliaryUi is absent (e.g., partial harness).
    renderGlobalReadiness();
    renderProjectList();
    if (state.projectDetail) {
      const detail = state.projectDetail;
      const activeChapter = getSelectedChapter(detail);
      renderVolumeAndChapters(detail);
      renderRunsPicker(state.runsData);
      renderReaderHeader(detail, activeChapter, { liveProgress: false });
      renderOutputPane(detail);
      if (state.voicesData) {
        renderVoicesList(state.voicesData);
      }
    }
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("studio:localechange", handleLocaleChange);
  }

  async function refreshStatus() {
    const data = await apiRequest("/api/status");
    state.status = data;
    renderGlobalReadiness();
  }

  async function refreshProjects() {
    const data = await apiRequest("/api/projects");
    state.projects = Array.isArray(data.projects) ? data.projects : [];
    renderProjectList();
  }

  async function loadVoices(projectId, volumeId, { seq, language = "" } = {}) {
    const vSeq = ++state.voicesSeq;
    const fetchEpoch = state.ttsInstallMutationEpoch;
    const lang = language || (state.projectDetail && state.projectDetail.id === projectId ? getEditionLanguage(state.projectDetail) : "");
    const query = buildVolumeQuery(volumeId, lang);
    try {
      const data = await apiRequest(`/api/projects/${encodeURIComponent(projectId)}/voices${query}`);
      if (vSeq !== state.voicesSeq || (seq !== undefined && seq !== state.loadRequestSeq)) return null;
      state.voicesData = data;
      if (data && data.tts_install && typeof data.tts_install === "object") {
        ingestTtsInstallPayload(data.tts_install, {
          fallbackEngine: data.engine || "",
          fromVoicesEpoch: fetchEpoch,
        });
      }
      renderVoicesList(data);
      if (els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole) {
        renderVoiceDialogTtsInstall(data);
      }
      return data;
    } catch (_err) {
      return null;
    }
  }

  async function loadRuns(projectId, { seq } = {}) {
    try {
      const data = await apiRequest(`/api/projects/${encodeURIComponent(projectId)}/runs`);
      if (seq !== undefined && seq !== state.loadRequestSeq) return null;
      state.runsData = data;
      renderRunsPicker(data);
      return data;
    } catch (_err) {
      return null;
    }
  }

  async function loadProject(projectId, volumeId = undefined, opts = {}) {
    const isSilent = Boolean(opts.silent);
    const isBackground = Boolean(opts.background);
    const liveProgress = Boolean(opts.liveProgress);
    const requestedVolumeId = parsePositiveVolumeId(volumeId) ?? undefined;
    const reqId = ++state.loadRequestSeq;
    const prevDetailBeforeFetch = state.projectDetail;
    const isScopeSwitch = Boolean(
      !isBackground && (
        !prevDetailBeforeFetch ||
        prevDetailBeforeFetch.id !== projectId ||
        (requestedVolumeId !== undefined && prevDetailBeforeFetch.selected_volume_id !== requestedVolumeId)
      ),
    );

    if (!isBackground) {
      state.pollSeq += 1;
      state.selectedProjectId = projectId;
      state.selectedVolumeId = requestedVolumeId;
      state.pendingProjectId = (!prevDetailBeforeFetch || prevDetailBeforeFetch.id !== projectId)
        ? projectId
        : null;
      if (isScopeSwitch) {
        setPhaseControlsInert(true);
      }
      renderProjectList();
    }

    let detail;
    try {
      const reqLang = typeof opts.language === "string"
        ? opts.language
        : (prevDetailBeforeFetch && prevDetailBeforeFetch.id === projectId ? getEditionLanguage(prevDetailBeforeFetch) : "");
      const query = buildVolumeQuery(requestedVolumeId, reqLang);
      detail = await apiRequest(`/api/projects/${encodeURIComponent(projectId)}${query}`);
    } catch (err) {
      if (reqId === state.loadRequestSeq) {
        const hadTransition = Boolean(state.scopeTransitioning || state.pendingProjectId);
        state.pendingProjectId = null;
        state.scopeTransitioning = false;
        if (hadTransition) {
          if (state.projectDetail) {
            state.selectedProjectId = state.projectDetail.id;
            state.selectedVolumeId = state.projectDetail.selected_volume_id;
            renderProjectList();
            renderVolumeAndChapters(state.projectDetail);
            renderSelectedPhasePanel(state.projectDetail);
            renderOutputPane(state.projectDetail);
          } else {
            renderProjectList();
          }
        }
      }
      throw err;
    }
    if (reqId !== state.loadRequestSeq) return null;
    if (isBackground && state.selectedProjectId !== projectId) return null;

    state.pendingProjectId = null;
    state.scopeTransitioning = false;
    const prevDetail = state.projectDetail;
    const prevChapter = prevDetail && state.selectedChapterId
      ? (prevDetail.chapters || []).find((c) => c.id === state.selectedChapterId)
      : null;

    if (prevDetail && prevDetail.id !== detail.id) {
      state.selectedChapterId = null;
      state.revealedChapterActionKey = "";
    } else if (
      prevDetail && (
        prevDetail.selected_volume_id !== detail.selected_volume_id ||
        prevDetail.active_run_number !== detail.active_run_number
      )
    ) {
      state.revealedChapterActionKey = "";
    }
    state.selectedProjectId = detail.id;
    state.selectedVolumeId = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    state.projectDetail = detail;
    if (!isBackground) {
      rememberProject(detail.id);
      const vols = Array.isArray(detail.volumes) ? detail.volumes : [];
      if (vols.length <= 1) {
        forgetProjectVolume(detail.id);
      } else if (opts.rememberScope) {
        rememberProjectVolume(detail.id, detail.selected_volume_id);
      }
    }
    state.lastJobPhase = detail.job ? detail.job.phase : null;
    state.lastJobStatus = detail.job && typeof detail.job.status === "string" ? detail.job.status : "";
    state.lastJobId = detail.job && typeof detail.job.job_id === "string" ? detail.job.job_id : "";
    state.lastJobChangedCount = detail.job && Array.isArray(detail.job.changed_chapter_ids)
      ? detail.job.changed_chapter_ids.length
      : 0;
    state.lastJobProgressDone = detail.job ? (Number(detail.job.progress_done) || 0) : 0;
    state.lastJobProgressTotal = detail.job ? (Number(detail.job.progress_total) || 0) : 0;
    state.lastJobUpdatedAt = detail.job && typeof detail.job.updated_at === "string" ? detail.job.updated_at : "";
    reconcilePendingPause(detail);

    renderProjectList();
    renderVolumeAndChapters(detail);
    const activeChapter = getSelectedChapter(detail);
    renderReaderHeader(detail, activeChapter, { liveProgress });
    renderOutputPane(detail);

    // Sync reader only if explicit load, chapter changed, or chapter translation/blocker state changed!
    const translationStateChanged = Boolean(
      activeChapter &&
      (!prevChapter ||
        prevChapter.id !== activeChapter.id ||
        prevChapter.translation_state !== activeChapter.translation_state ||
        Boolean(prevChapter.included !== false) !== Boolean(activeChapter.included !== false) ||
        Boolean(prevChapter.blocker) !== Boolean(activeChapter.blocker) ||
        (Array.isArray(opts.changedChapterIds) && opts.changedChapterIds.includes(activeChapter.id))),
    );

    if (!isBackground || translationStateChanged) {
      const reader = readerApi();
      if (reader) {
        await reader.loadChapter({
          projectId: detail.id,
          chapter: activeChapter,
          detail,
          audioAvailable: Boolean(activeChapter && activeChapter.audio_ready && !activeChapter.audio_stale),
          preserveScroll: Boolean(opts.preserveView || isBackground),
        });
      }
    }

    // Sync player safely (loadTrack is a no-op if key + audioRevision unchanged!)
    syncPlayerForChapter(detail, activeChapter, { autoplay: false });

    // Load voices & runs cleanly in parallel (skipped on lightweight intermediate unit polls)
    if (!opts.skipAuxFetches) {
      loadVoices(detail.id, detail.selected_volume_id, { seq: reqId, language: getEditionLanguage(detail) });
      loadRuns(detail.id, { seq: reqId });
    }

    // Trigger shared Sakuga VFX observer for Phase 5 / full completion (keeps #phase-strip behavior for all jobs)
    const fx = feedbackFx();
    if (fx && typeof fx.observeProjectDetail === "function") {
      fx.observeProjectDetail(detail, { targetEl: els.phaseStrip });
    }
    // Only celebrate primaryActionBtn.done() for a terminal success of a run initiated by THIS tab's output action
    maybeCompleteOwnedPrimaryRun(detail, { live: liveProgress });

    schedulePolling();
    if (!isSilent) {
      showToast("");
    }
    return detail;
  }

  function renderEmptyWorkspace() {
    state.selectedProjectId = null;
    state.pendingProjectId = null;
    state.selectedVolumeId = undefined;
    state.selectedChapterId = null;
    state.revealedChapterActionKey = "";
    closeProjectContextMenu();
    state.projectDetail = null;
    state.voicesData = null;
    state.runsData = null;
    state.pendingPauses.clear();
    state.pauseFastPollWindow = null;
    renderProjectList();
    renderVolumeAndChapters(null);
    renderRunsPicker(null);
    renderReaderHeader(null, null);
    renderOutputPane(null);
    if (els.sidebarOmniAddVoiceWrap) els.sidebarOmniAddVoiceWrap.hidden = true;
    if (els.sidebarTtsInstall) els.sidebarTtsInstall.hidden = true;
    if (els.phaseAssignVoicesTtsInstall) els.phaseAssignVoicesTtsInstall.hidden = true;
    const player = playerApi();
    if (player) player.clearTrack();
    const reader = readerApi();
    if (reader) {
      reader.renderEmptyLibrary((state.status && state.status.max_upload_mb) || 100);
    }
  }

  // ------------------------------------------------------------------
  // Uploads (Create Project / Append Volume)
  // ------------------------------------------------------------------

  function triggerAppendVolumePicker() {
    const targetPid = (state.projectDetail && state.projectDetail.id) || state.selectedProjectId;
    if (state.busyUpload || !targetPid || !els.appendFileInput) return;
    state.pendingAppendProjectId = targetPid;
    state.pendingAppendRunNumber = (
      state.projectDetail &&
      state.projectDetail.id === targetPid &&
      Number.isInteger(state.projectDetail.active_run_number) &&
      state.projectDetail.active_run_number > 0
    )
      ? state.projectDetail.active_run_number
      : null;
    els.appendFileInput.click();
  }

  async function uploadStoryFile(file, mode, explicitAppendProjectId = null) {
    if (!file || state.busyUpload) return;
    const lower = (file.name || "").toLowerCase();
    if (!lower.endsWith(".epub") && !lower.endsWith(".pdf")) {
      showToast(t("Chỉ hỗ trợ tệp định dạng .epub hoặc .pdf."), "error");
      return;
    }
    const appendProjectId = mode === "append"
      ? (explicitAppendProjectId || state.pendingAppendProjectId || (state.projectDetail ? state.projectDetail.id : state.selectedProjectId))
      : null;
    if (mode === "append" && !appendProjectId) {
      showToast(t("Chưa xác định được dự án để thêm tập."), "error");
      return;
    }
    const appendRunNumber = mode === "append"
      ? (
        Number.isInteger(state.pendingAppendRunNumber) &&
        state.pendingAppendRunNumber > 0 &&
        (!explicitAppendProjectId || explicitAppendProjectId === state.pendingAppendProjectId)
          ? state.pendingAppendRunNumber
          : (
            state.projectDetail &&
            state.projectDetail.id === appendProjectId &&
            Number.isInteger(state.projectDetail.active_run_number) &&
            state.projectDetail.active_run_number > 0
              ? state.projectDetail.active_run_number
              : null
          )
      )
      : null;

    state.busyUpload = true;
    closeModalAndRestoreFocus(els.createDialog, { restoreFocus: false });
    renderReaderHeader(state.projectDetail, getSelectedChapter(state.projectDetail));
    renderOutputPane(state.projectDetail);
    showToast(
      mode === "import"
        ? t('Đang nhập "{name}"…', { name: file.name })
        : t('Đang thêm tập từ "{name}"…', { name: file.name }),
    );

    try {
      const appendRunQuery = Number.isInteger(appendRunNumber) && appendRunNumber > 0
        ? `?expected_run_number=${encodeURIComponent(String(appendRunNumber))}`
        : "";
      const targetUrl = mode === "import"
        ? "/api/projects/import"
        : `/api/projects/${encodeURIComponent(appendProjectId)}/volumes${appendRunQuery}`;
      const detail = await apiRequest(targetUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-File-Name": encodeURIComponent(file.name),
        },
        body: file,
      });

      state.loadRequestSeq += 1;
      state.selectedProjectId = detail.id;
      state.selectedVolumeId = detail.selected_volume_id;
      state.selectedChapterId = null;
      state.projectDetail = detail;
      rememberProject(detail.id);
      if (Array.isArray(detail.volumes) && detail.volumes.length > 1) {
        rememberProjectVolume(detail.id, detail.selected_volume_id);
      } else {
        forgetProjectVolume(detail.id);
      }

      await refreshProjects();
      await refreshStatus().catch(() => {});
      state.busyUpload = false;
      state.pendingAppendProjectId = null;
      state.pendingAppendRunNumber = null;
      if (els.importFileInput) els.importFileInput.value = "";
      if (els.appendFileInput) els.appendFileInput.value = "";
      await loadProject(detail.id, detail.selected_volume_id, { silent: true });

      showToast(
        mode === "import"
          ? t('Đã tạo dự án "{title}".', { title: detail.title })
          : t('Đã thêm tập mới vào "{title}".', { title: detail.title }),
        "success",
      );
      const fx = feedbackFx();
      if (fx && typeof fx.onImportSuccess === "function") {
        fx.onImportSuccess({ mode, targetEl: els.toastBanner });
      }
    } catch (err) {
      showToast(err.message || t("Không thể nhập tệp sách."), "error");
    } finally {
      state.busyUpload = false;
      state.pendingAppendProjectId = null;
      state.pendingAppendRunNumber = null;
      if (els.importFileInput) els.importFileInput.value = "";
      if (els.appendFileInput) els.appendFileInput.value = "";
      renderVolumeAndChapters(state.projectDetail);
      renderReaderHeader(state.projectDetail, getSelectedChapter(state.projectDetail));
      renderOutputPane(state.projectDetail);
    }
  }

  // ------------------------------------------------------------------
  // 5-Phase Studio Pipeline Execution, Consent, Uncertain & Pause
  // ------------------------------------------------------------------

  function getLocalizedPhaseShortLabel(phaseId) {
    return (phaseId && PHASE_SHORT_LABELS[phaseId]) || phaseId || "";
  }

  function renderConsentDialogContent(op) {
    if (!op || !op.projectId || !op.endpoint) return;
    if (els.consentProjectName) els.consentProjectName.textContent = op.title || op.projectId;

    const showRun = Number.isInteger(op.runNumber);
    if (els.consentRunLabel) els.consentRunLabel.hidden = !showRun;
    if (els.consentRun) {
      els.consentRun.hidden = !showRun;
      els.consentRun.textContent = showRun ? t("Phiên bản #{run}", { run: op.runNumber }) : "";
    }

    const showScope = Boolean((op.volumes && op.volumes.length > 1) || op.volumeId !== null);
    if (els.consentScopeLabel) els.consentScopeLabel.hidden = !showScope;
    if (els.consentScope) {
      els.consentScope.hidden = !showScope;
      els.consentScope.textContent = showScope ? describeScope(op.volumes || [], op.volumeId) : "";
    }

    const showEdition = Boolean(op.language);
    if (els.consentEditionLabel) els.consentEditionLabel.hidden = !showEdition;
    if (els.consentEdition) {
      els.consentEdition.hidden = !showEdition;
      if (showEdition) {
        const langLabel = getEditionLanguageLabel(op.language);
        const modeText = op.editionMode === "original" || op.editionMode === "read_original"
          ? t("Đọc nguyên tác")
          : t("Dịch");
        els.consentEdition.textContent = `${langLabel} · ${modeText}`;
      } else {
        els.consentEdition.textContent = "";
      }
    }

    const shortPhase = op.phase ? getLocalizedPhaseShortLabel(op.phase) : "";
    let phaseLabel;
    if (op.mode === "single" && op.phase) {
      phaseLabel = op.rerun
        ? t("Chạy riêng bước: {phase} (chạy lại)", { phase: shortPhase })
        : t("Chạy riêng bước: {phase}", { phase: shortPhase });
    } else if (op.phase) {
      phaseLabel = t("{phase} → tiếp tục tới bước 5", { phase: shortPhase });
    } else {
      phaseLabel = t("Tiếp tục qua 5 bước Studio");
    }
    if (els.consentPhaseLabel) els.consentPhaseLabel.hidden = false;
    if (els.consentPhase) {
      els.consentPhase.hidden = false;
      els.consentPhase.textContent = phaseLabel;
    }

    if (els.consentEndpoint) els.consentEndpoint.textContent = op.endpoint;
    if (els.consentModel) els.consentModel.textContent = op.model || t("(chưa rõ)");
    if (els.consentDataNotice) {
      els.consentDataNotice.textContent = op.dataNotice || t(DEFAULT_DATA_NOTICE);
    }
    if (els.consentCostNotice) {
      els.consentCostNotice.textContent = op.costNotice || t(DEFAULT_COST_NOTICE);
    }
  }

  function openConsentDialog(op) {
    if (!op || !op.projectId || !op.endpoint) return;
    state.pendingConsent = Object.assign({}, op);
    renderConsentDialogContent(state.pendingConsent);
    openModalWithReturnFocus(els.consentDialog);
  }

  function renderUncertainDialogContent(op) {
    if (!op || !op.projectId || !op.retryToken) return;
    const parts = [t("Dự án: {name}", { name: op.title || op.projectId })];
    if (Number.isInteger(op.runNumber)) parts.push(t("Phiên bản #{run}", { run: op.runNumber }));
    if (op.endpoint) parts.push(t("Máy chủ: {endpoint}", { endpoint: op.endpoint }));
    if (op.model) parts.push(t("Mô hình: {model}", { model: op.model }));
    if (els.uncertainTarget) {
      els.uncertainTarget.textContent = parts.join(" · ");
      els.uncertainTarget.hidden = false;
    }
    if (els.uncertainItemsList) {
      els.uncertainItemsList.textContent = "";
      const items = Array.isArray(op.items) ? op.items : [];
      els.uncertainItemsList.hidden = items.length === 0;
      for (const it of items.slice(0, 8)) {
        const li = document.createElement("li");
        const pLabel = getLocalizedPhaseShortLabel(it.phase) || "AI";
        const kindLabel = it.kind || "unit";
        li.textContent = it.chapter_id
          ? t("{phase} · {kind} (chương #{chapter})", {
              phase: pLabel,
              kind: kindLabel,
              chapter: it.chapter_id,
            })
          : t("{phase} · {kind}", { phase: pLabel, kind: kindLabel });
        els.uncertainItemsList.appendChild(li);
      }
    }
    if (els.uncertainReason) {
      els.uncertainReason.textContent = op.reason || "";
    }
  }

  function openUncertainDialog(op) {
    if (!op || !op.projectId || !op.retryToken) return;
    state.pendingUncertain = Object.assign({}, op);
    renderUncertainDialogContent(state.pendingUncertain);
    openModalWithReturnFocus(els.uncertainDialog);
  }

  async function startStudioRun(opts = {}) {
    const detail = opts.detail || (
      !opts.projectId || (state.projectDetail && state.projectDetail.id === opts.projectId)
        ? state.projectDetail
        : null
    );
    const projectId = opts.projectId || (detail && detail.id);
    if (!projectId) return;

    const mode = opts.mode === "single" ? "single" : "continue";
    const phase = opts.phase || null;
    const volumeId = opts.volumeId !== undefined
      ? opts.volumeId
      : (detail ? detail.selected_volume_id : null);
    const chapterId = opts.chapterId !== undefined ? opts.chapterId : null;
    const runNumber = Number.isInteger(opts.runNumber)
      ? opts.runNumber
      : (detail && Number.isInteger(detail.active_run_number) ? detail.active_run_number : null);
    const scopeRevision = opts.scopeRevision !== undefined
      ? opts.scopeRevision
      : (detail ? detail.scope_revision : null);
    const endpoint = opts.endpoint !== undefined
      ? opts.endpoint
      : ((detail && detail.consent && detail.consent.endpoint) || "");
    const model = opts.model !== undefined
      ? opts.model
      : ((detail && detail.consent && detail.consent.model) || "");
    const voiceStrategy = opts.voiceStrategy || (els.phaseVoiceStrategy ? els.phaseVoiceStrategy.value : "ai") || "ai";
    const repairSpeakers = Boolean(opts.repairSpeakers);
    const rerun = opts.rerun === true;
    const fromPrimaryAction = Boolean(opts.fromPrimaryAction);
    const retryToken = opts.retryToken || null;
    const title = opts.title || (detail && detail.title) || projectId;
    const volumes = opts.volumes || (detail && detail.volumes) || [];
    const detailEdition = getDetailEdition(detail);
    const editionLanguage = opts.language !== undefined
      ? opts.language
      : (detailEdition ? getEditionLanguage(detail) : "");
    const editionPurpose = opts.purpose !== undefined
      ? opts.purpose
      : (detailEdition && detailEdition.purpose ? String(detailEdition.purpose) : "");
    const editionMode = opts.editionMode !== undefined
      ? opts.editionMode
      : (detailEdition && detailEdition.mode ? String(detailEdition.mode) : "");

    const singleNeedsAi = mode === "single" && (
      phase === "analyze" ||
      phase === "translate" ||
      (phase === "assign_voices" && voiceStrategy === "ai")
    );
    const targetPhaseEntry = (
      mode === "single" &&
      phase &&
      detail &&
      Array.isArray(detail.phases)
    ) ? (detail.phases.find((p) => p && p.id === phase) || null) : null;
    const isMultiVolumeVoiceRerunNoop = Boolean(
      phase === "assign_voices" &&
      rerun &&
      isMultiVolumeProject(detail, state.voicesData) &&
      targetPhaseEntry &&
      targetPhaseEntry.state === "done",
    );
    const canPreConsentSingle = Boolean(
      singleNeedsAi &&
      targetPhaseEntry &&
      targetPhaseEntry.state !== "uncertain" &&
      !isMultiVolumeVoiceRerunNoop &&
      (targetPhaseEntry.can_run || (rerun && targetPhaseEntry.state === "done")),
    );
    if (
      !opts.skipPreConsent &&
      chapterId === null &&
      detail &&
      detail.id === projectId &&
      detail.consent &&
      detail.consent.required &&
      !detail.consent.granted &&
      endpoint &&
      (mode === "continue" || canPreConsentSingle)
    ) {
      openConsentDialog({
        projectId,
        title,
        volumes,
        mode,
        phase: phase || detail.next_phase || null,
        volumeId,
        chapterId,
        runNumber,
        scopeRevision,
        endpoint,
        model,
        voiceStrategy,
        repairSpeakers,
        rerun,
        fromPrimaryAction,
        language: editionLanguage,
        purpose: editionPurpose,
        editionMode,
        dataNotice: detail.consent.data_notice || "",
        costNotice: detail.consent.cost_notice || "",
      });
      return;
    }

    const body = {
      mode,
      volume_id: volumeId,
      voice_strategy: voiceStrategy,
    };
    if (editionLanguage) {
      body.language = editionLanguage;
      body.expected_language = editionLanguage;
    }
    if (editionPurpose) {
      body.purpose = editionPurpose;
      body.expected_purpose = editionPurpose;
    }
    if (phase) body.phase = phase;
    if (chapterId !== null) body.chapter_id = chapterId;
    if (Number.isInteger(runNumber) && runNumber > 0) body.expected_run_number = runNumber;
    if (scopeRevision) body.scope_revision = scopeRevision;
    if (endpoint) body.expected_endpoint = endpoint;
    if (model) body.expected_model = model;
    if (repairSpeakers) body.repair_speakers = true;
    if (rerun) body.rerun = true;
    if (retryToken) body.retry_token = retryToken;

    const prevJobKeyBeforeStart = buildPhaseJobKey(detail);
    const requestedStartPhase = phase || (detail && detail.next_phase) || state.selectedPhaseId;

    try {
      const { status, payload } = await apiRequestWithStatus(`/api/projects/${encodeURIComponent(projectId)}/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });

      if (status === 202) {
        clearPendingPause(projectId);
        if (fromPrimaryAction) {
          trackOwnedPrimaryRun(payload, { projectId, volumeId, runNumber, mode, phase });
        }
      }

      if (isViewingScope(projectId, volumeId)) {
        state.pollSeq += 1;
        state.phaseManualTabSelection = false;
        state.projectDetail = payload;
        state.selectedVolumeId = payload.selected_volume_id;
        if (
          Array.isArray(payload.volumes) &&
          payload.volumes.length > 1 &&
          loadRememberedVolume(projectId) !== undefined
        ) {
          rememberProjectVolume(projectId, payload.selected_volume_id);
        }
        state.lastJobPhase = payload.job ? payload.job.phase : null;
        state.lastJobStatus = payload.job && typeof payload.job.status === "string" ? payload.job.status : "";
        state.lastJobId = payload.job && typeof payload.job.job_id === "string" ? payload.job.job_id : "";
        state.lastJobChangedCount = payload.job && Array.isArray(payload.job.changed_chapter_ids)
          ? payload.job.changed_chapter_ids.length
          : 0;
        state.lastJobProgressDone = payload.job ? (Number(payload.job.progress_done) || 0) : 0;
        state.lastJobProgressTotal = payload.job ? (Number(payload.job.progress_total) || 0) : 0;
        state.lastJobUpdatedAt = payload.job && typeof payload.job.updated_at === "string" ? payload.job.updated_at : "";
        renderVolumeAndChapters(payload);
        renderReaderHeader(payload, getSelectedChapter(payload), {
          liveProgress: true,
          startedPhase: status === 202 ? requestedStartPhase : "",
          startedPrevJobKey: prevJobKeyBeforeStart,
        });
        renderOutputPane(payload);
      }

      const fx = feedbackFx();
      if (fx && typeof fx.observeProjectDetail === "function") {
        fx.observeProjectDetail(payload, { targetEl: els.phaseStrip });
      }
      if (status === 202 && fromPrimaryAction) {
        // Handle fast workers whose 202 start response already reflects terminal completion.
        maybeCompleteOwnedPrimaryRun(payload, { live: true });
      }

      await refreshProjects().catch(() => {});
      schedulePolling();

      if (status === 200 && payload && payload.status === "already_complete") {
        showToast((payload && payload.message) || t("Tất cả các bước trong phạm vi này đã hoàn tất."), "success");
      } else {
        showToast(t("Đã bắt đầu xử lý sách nói…"));
      }
    } catch (err) {
      if (err && err.code === "consent_required") {
        const d = err.details || {};
        openConsentDialog({
          projectId,
          title,
          volumes,
          mode,
          phase: phase || d.phase || null,
          volumeId: d.volume_id !== undefined ? d.volume_id : volumeId,
          chapterId: d.chapter_id !== undefined ? d.chapter_id : chapterId,
          runNumber: Number.isInteger(d.active_run_number) ? d.active_run_number : runNumber,
          scopeRevision: d.scope_revision || scopeRevision,
          endpoint: d.endpoint || endpoint,
          model: d.model || model,
          voiceStrategy,
          repairSpeakers,
          rerun,
          fromPrimaryAction,
          language: d.language || editionLanguage,
          purpose: d.purpose || editionPurpose,
          editionMode: d.edition_mode || editionMode,
          dataNotice: d.data_notice || "",
          costNotice: d.cost_notice || "",
        });
        return;
      }

      if (err && err.code === "uncertain_confirmation_required") {
        const d = err.details || {};
        openUncertainDialog({
          projectId,
          title,
          volumes,
          mode,
          phase: phase || d.phase || null,
          volumeId,
          chapterId,
          runNumber: Number.isInteger(d.active_run_number) ? d.active_run_number : runNumber,
          scopeRevision: d.scope_revision || scopeRevision,
          endpoint: d.endpoint || endpoint,
          model: d.model || model,
          voiceStrategy,
          repairSpeakers,
          rerun,
          fromPrimaryAction,
          language: d.language || editionLanguage,
          purpose: d.purpose || editionPurpose,
          editionMode: d.edition_mode || editionMode,
          retryToken: d.retry_token || "",
          items: d.items || [],
          reason: err.message,
        });
        return;
      }

      if (err && err.details && err.details.settings_tab) {
        showToast(err.message, "error");
        await openSettingsPage(err.details.settings_tab);
        return;
      }

      if (err && (err.code === "stale_ai_config" || err.code === "stale_run" || err.code === "stale_revision" || err.code === "stale_language" || err.code === "stale_edition")) {
        showToast(err.message, "error");
        if (state.selectedProjectId === projectId) {
          await loadProject(projectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
        }
        return;
      }

      showToast(err.message || t("Không thể khởi chạy tác vụ."), "error");
    }
  }

  async function runSpeakerRepair(projectId, chapterId, opts = {}) {
    const detail = state.projectDetail;
    await startStudioRun({
      detail,
      projectId,
      mode: "single",
      phase: "analyze",
      chapterId,
      repairSpeakers: true,
      fromPrimaryAction: Boolean(opts.fromPrimaryAction),
    });
  }

  async function pauseActiveRun(detail) {
    if (!detail || !detail.id || !detail.job || !detail.job.active) return;
    if (isJobPausing(detail)) return;

    const projectId = detail.id;
    const runNumber = Number.isInteger(detail.active_run_number) ? detail.active_run_number : null;
    const jobId = typeof detail.job.job_id === "string" ? detail.job.job_id : "";
    const entry = {
      projectId,
      runNumber,
      jobId,
      requestInFlight: true,
      startedAt: Date.now(),
    };
    state.pendingPauses.set(projectId, entry);
    stopPolling();
    state.pollSeq += 1;
    if (!state.pendingProjectId && !state.scopeTransitioning) {
      state.loadRequestSeq += 1;
    }

    if (state.projectDetail && state.projectDetail.id === projectId) {
      renderOutputPane(state.projectDetail);
      renderSelectedPhasePanel(state.projectDetail);
    }

    const body = { volume_id: detail.selected_volume_id };
    if (runNumber !== null) body.expected_run_number = runNumber;
    if (jobId) body.job_id = jobId;
    const pauseLang = getEditionLanguage(detail);
    if (pauseLang) body.language = pauseLang;
    try {
      const updated = await apiRequest(`/api/projects/${encodeURIComponent(projectId)}/pause`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      entry.requestInFlight = false;
      if (updated && updated.job) {
        reconcilePendingPause(updated);
      }
      const sameProject = Boolean(
        state.selectedProjectId === projectId &&
        state.projectDetail &&
        state.projectDetail.id === projectId,
      );
      if (sameProject && isViewingScope(projectId, detail.selected_volume_id)) {
        state.pollSeq += 1;
        state.projectDetail = updated;
        state.lastJobPhase = updated.job ? updated.job.phase : null;
        state.lastJobStatus = updated.job && typeof updated.job.status === "string" ? updated.job.status : "";
        state.lastJobId = updated.job && typeof updated.job.job_id === "string" ? updated.job.job_id : "";
        state.lastJobChangedCount = updated.job && Array.isArray(updated.job.changed_chapter_ids)
          ? updated.job.changed_chapter_ids.length
          : 0;
        state.lastJobProgressDone = updated.job ? (Number(updated.job.progress_done) || 0) : 0;
        state.lastJobProgressTotal = updated.job ? (Number(updated.job.progress_total) || 0) : 0;
        state.lastJobUpdatedAt = updated.job && typeof updated.job.updated_at === "string" ? updated.job.updated_at : "";
        renderReaderHeader(updated, getSelectedChapter(updated));
        renderOutputPane(updated);
      } else if (sameProject && updated && updated.job) {
        state.projectDetail.job = updated.job;
        reconcilePendingPause(state.projectDetail);
        renderSelectedPhasePanel(state.projectDetail);
        renderOutputPane(state.projectDetail);
      }

      if (updated && updated.job && !updated.job.active) {
        const settleFetches = [refreshProjects().catch(() => {})];
        if (sameProject && !isViewingScope(projectId, detail.selected_volume_id)) {
          settleFetches.push(
            loadProject(projectId, state.selectedVolumeId, { silent: true, background: true, liveProgress: true }).catch(() => {}),
          );
        }
        await Promise.all(settleFetches);
        if (updated.job.message) {
          showToast(updated.job.message);
        }
      } else {
        showToast(t("Đã gửi yêu cầu tạm dừng tại điểm an toàn."));
      }
      schedulePolling();
    } catch (err) {
      clearPendingPause(projectId, entry);
      if (err && (err.code === "not_running" || err.code === "stale_job" || err.code === "stale_run")) {
        let refreshFailed = false;
        if (state.selectedProjectId === projectId) {
          await Promise.all([
            refreshProjects().catch(() => {}),
            loadProject(projectId, state.selectedVolumeId, {
              silent: true,
              background: true,
              liveProgress: true,
            }).catch(() => {
              refreshFailed = true;
            }),
          ]);
        }
        if (err.code !== "not_running" || refreshFailed) {
          showToast(err.message, "error");
        }
        schedulePolling();
        return;
      }
      if (state.projectDetail && state.projectDetail.id === projectId) {
        renderSelectedPhasePanel(state.projectDetail);
        renderOutputPane(state.projectDetail);
      }
      showToast((err && err.message) || t("Không thể tạm dừng tác vụ."), "error");
      schedulePolling();
    }
  }

  async function handlePrimaryAction() {
    if (state.primaryRequestBusy || state.busyUpload) return;
    if (els.primaryActionBtn && els.primaryActionBtn.disabled) return;
    const detail = state.projectDetail;
    if (!detail) return;

    const action = resolvePrimaryOutputAction(detail);
    if (
      action.disabled ||
      action.kind === "none" ||
      action.kind === "completed" ||
      action.kind === "unsupported" ||
      action.kind === "blocked" ||
      action.kind === "refreshing"
    ) {
      return;
    }

    if (action.kind === "settings" && action.blocker && action.blocker.settings_tab) {
      await openSettingsPage(action.blocker.settings_tab, { opener: els.primaryActionBtn });
      return;
    }

    if (action.kind === "pause") {
      await pauseActiveRun(detail);
      return;
    }

    state.primaryRequestBusy = true;
    renderOutputPane(detail);
    try {
      if (action.kind === "repair" && action.blocker && action.blocker.chapter_id) {
        await runSpeakerRepair(detail.id, action.blocker.chapter_id, { fromPrimaryAction: true });
        return;
      }
      if (action.mode === "single" && action.targetPhase) {
        if (action.advanceTabToPhaseId && PHASE_ORDER.includes(action.advanceTabToPhaseId)) {
          state.selectedPhaseId = action.advanceTabToPhaseId;
          const nextIdx = PHASE_ORDER.indexOf(action.advanceTabToPhaseId);
          if (els.phaseStrip && nextIdx >= 0 && els.phaseStrip.selected !== nextIdx) {
            els.phaseStrip.selected = nextIdx;
          }
          renderSelectedPhasePanel(detail);
        }
        await startStudioRun({
          detail,
          mode: "single",
          phase: action.targetPhase.id,
          voiceStrategy: getEffectiveVoiceStrategy(),
          fromPrimaryAction: true,
        });
        return;
      }
      await startStudioRun({
        detail,
        mode: "continue",
        voiceStrategy: getEffectiveVoiceStrategy(),
        fromPrimaryAction: true,
      });
    } finally {
      state.primaryRequestBusy = false;
      renderOutputPane(state.projectDetail);
    }
  }

  async function handleOpenAudioFolder() {
    if (state.folderOpenBusy || state.busyUpload) return;
    if (els.openAudioFolderBtn && els.openAudioFolderBtn.disabled) return;
    const detail = state.projectDetail;
    if (!detail || !detail.id) {
      showToast(t("Chưa chọn dự án để mở thư mục MP3."), "error");
      return;
    }

    const targetProjectId = detail.id;
    const body = {};
    if (Number.isInteger(detail.active_run_number) && detail.active_run_number > 0) {
      body.expected_run_number = detail.active_run_number;
    }

    state.folderOpenBusy = true;
    renderAudioFolderButton(detail);
    try {
      const resp = await apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/audio/open-folder`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      showToast((resp && resp.message) || t("Đã mở thư mục MP3 cục bộ."), "success");
    } catch (err) {
      if (err && err.code === "stale_run" && state.selectedProjectId === targetProjectId) {
        loadProject(targetProjectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
      }
      showToast((err && err.message) || t("Không thể mở thư mục MP3 cục bộ."), "error");
    } finally {
      state.folderOpenBusy = false;
      renderAudioFolderButton(state.projectDetail);
    }
  }

  // ------------------------------------------------------------------
  // Shared Local TTS Model Installation Controller
  // ------------------------------------------------------------------

  function normalizeTtsEngine(raw) {
    const cleaned = typeof raw === "string" ? raw.trim().toLowerCase() : "";
    return TTS_INSTALL_ENGINES.includes(cleaned) ? cleaned : "";
  }

  function getTtsEngineLabel(engine) {
    const cleaned = typeof engine === "string" ? engine.trim().toLowerCase() : "";
    if (cleaned && Object.hasOwn(TTS_ENGINE_LABELS, cleaned)) {
      return TTS_ENGINE_LABELS[cleaned];
    }
    const norm = normalizeTtsEngine(engine);
    return norm ? (TTS_ENGINE_LABELS[norm] || norm) : "";
  }

  function formatBytesVi(rawBytes) {
    if (rawBytes === null || rawBytes === undefined || rawBytes === "") return "";
    const n = Number(rawBytes);
    if (!Number.isFinite(n) || n < 0) return "";
    if (n === 0) return "0 B";
    const kb = 1024;
    const mb = kb * 1024;
    const gb = mb * 1024;
    if (n >= gb) {
      const val = n / gb;
      const digits = val >= 10 ? 1 : 2;
      return `${uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} GB`;
    }
    if (n >= mb) {
      const val = n / mb;
      const digits = val >= 100 ? 0 : 1;
      return `${uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} MB`;
    }
    if (n >= kb) {
      const val = n / kb;
      const digits = val >= 100 ? 0 : 1;
      return `${uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} KB`;
    }
    return `${uiNumber(Math.round(n))} B`;
  }

  function loadRememberedInstallingEngines() {
    try {
      if (typeof window === "undefined" || !window.sessionStorage) return [];
      const raw = window.sessionStorage.getItem(TTS_INSTALL_ACTIVE_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed.map((e) => normalizeTtsEngine(e)).filter(Boolean);
    } catch (_err) {
      return [];
    }
  }

  function syncRememberedInstallingEngines() {
    try {
      if (typeof window === "undefined" || !window.sessionStorage) return;
      const active = TTS_INSTALL_ENGINES.filter((eng) => {
        const entry = state.ttsInstallByEngine[eng];
        return Boolean(entry && entry.state === "installing");
      });
      if (active.length === 0) {
        window.sessionStorage.removeItem(TTS_INSTALL_ACTIVE_STORAGE_KEY);
      } else {
        window.sessionStorage.setItem(TTS_INSTALL_ACTIVE_STORAGE_KEY, JSON.stringify(active));
      }
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  function parseNullableNonNegativeNumber(value) {
    if (value === null || value === undefined || value === "") return null;
    const n = Number(value);
    return Number.isFinite(n) && n >= 0 ? n : null;
  }

  function parseNullablePositiveNumber(value) {
    if (value === null || value === undefined || value === "") return null;
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n : null;
  }

  const TTS_INSTALL_PHASE_LABELS = {
    downloading: "Đang tải mô hình giọng đọc về máy…",
    installing_runtime: "Đang chuẩn bị thành phần chạy cục bộ…",
    validating: "Đang kiểm tra tệp mô hình đã tải…",
    publishing: "Đang hoàn tất thiết lập mô hình…",
    complete: "Đã hoàn tất cài đặt mô hình giọng đọc.",
  };

  function isLowLevelTtsText(text) {
    if (!text) return false;
    return /(?:[a-zA-Z]:\\|\/(?:Users|home|opt|var|tmp|runtime|models)\/|\.(?:onnx|bin|safetensors|pt|pth|ckpt|json|txt|exe|whl)\b|\b(?:pip|venv|conda|snapshot|snapshots|hf[_ -]?cache|huggingface|huggingface_hub|onnxruntime|espeak|torch|torchaudio|transformers|kokoro-onnx|site-packages|python\.exe)\b)/i.test(text);
  }

  function formatTtsInstallPhaseMessage(status, engineLabel) {
    const rawMsg = status && typeof status.message === "string" ? status.message.trim() : "";
    const rawPhase = status && typeof status.phase === "string" ? status.phase.trim().toLowerCase() : "";
    const normalizedMsgKey = rawMsg.toLowerCase().replace(/[\s-]+/g, "_");
    if (rawPhase && TTS_INSTALL_PHASE_LABELS[rawPhase]) {
      if (!rawMsg || rawMsg.toLowerCase() === rawPhase || normalizedMsgKey === rawPhase || isLowLevelTtsText(rawMsg)) {
        return t(TTS_INSTALL_PHASE_LABELS[rawPhase]);
      }
      return rawMsg;
    }
    if (normalizedMsgKey && TTS_INSTALL_PHASE_LABELS[normalizedMsgKey]) {
      return t(TTS_INSTALL_PHASE_LABELS[normalizedMsgKey]);
    }
    if (rawMsg && !isLowLevelTtsText(rawMsg)) {
      return rawMsg;
    }
    return engineLabel
      ? t("Đang tải và thiết lập mô hình {engine} trên máy cục bộ…", { engine: engineLabel })
      : t("Đang tải và thiết lập mô hình giọng đọc trên máy cục bộ…");
  }

  function formatTtsInstallIdleMessage() {
    return t("Studio sẽ tải và cài trên máy này.");
  }

  function normalizeTtsInstallPayload(raw, fallbackEngine = "") {
    if (!raw || typeof raw !== "object") return null;
    const engine = normalizeTtsEngine(raw.engine || fallbackEngine);
    if (!engine) return null;
    const rawState = typeof raw.state === "string" ? raw.state.trim().toLowerCase() : "idle";
    const stateVal = ["idle", "installing", "ready", "error"].includes(rawState) ? rawState : "idle";
    const needed = Boolean(raw.needed);
    const available = raw.available !== undefined ? Boolean(raw.available) : true;
    const message = typeof raw.message === "string" ? raw.message.trim() : "";
    const phase = typeof raw.phase === "string" ? raw.phase.trim().toLowerCase() : "";
    const downloaded_bytes = parseNullableNonNegativeNumber(raw.downloaded_bytes);
    const total_bytes = parseNullablePositiveNumber(raw.total_bytes);
    const estimated_bytes = parseNullablePositiveNumber(raw.estimated_bytes);
    const job_id = typeof raw.job_id === "string" && raw.job_id.trim() ? raw.job_id.trim() : null;
    const clientErrorKind = typeof raw.clientErrorKind === "string" ? raw.clientErrorKind : "";
    return {
      engine,
      state: stateVal,
      needed,
      available,
      message,
      phase,
      downloaded_bytes,
      total_bytes,
      estimated_bytes,
      job_id,
      clientErrorKind,
    };
  }

  function resolveActiveVoiceEngine(voicesData = state.voicesData) {
    const candidates = [
      voicesData && voicesData.engine,
      state.projectDetail && state.projectDetail.readiness && state.projectDetail.readiness.tts_engine,
      state.status && state.status.readiness && state.status.readiness.tts_engine,
      state.settingsData && state.settingsData.tts && state.settingsData.tts.engine,
    ];
    for (const candidate of candidates) {
      const norm = normalizeTtsEngine(candidate);
      if (norm) return norm;
    }
    return "";
  }

  function resolvePreferredInstallDevice(engine, explicitDevice = null) {
    const norm = normalizeTtsEngine(engine);
    if (isCpuOnlyTtsEngine(norm)) return "cpu";
    if (explicitDevice === "cpu" || explicitDevice === "cuda") return explicitDevice;
    if (!norm) return null;
    if (isSettingsPageVisible() && state.settingsTtsEngine === norm && els.settingsTtsDevice) {
      return els.settingsTtsDevice.value === "cuda" ? "cuda" : "cpu";
    }
    const draft = state.settingsTtsDrafts && state.settingsTtsDrafts[norm];
    if (draft && (draft.device === "cpu" || draft.device === "cuda")) {
      return draft.device;
    }
    const saved = state.settingsData && state.settingsData.tts && state.settingsData.tts.profiles && state.settingsData.tts.profiles[norm];
    if (saved && (saved.device === "cpu" || saved.device === "cuda")) {
      return saved.device;
    }
    return null;
  }

  function nextTtsInstallSeq(engine) {
    const prev = Number(state.ttsInstallSeq[engine]) || 0;
    const next = prev + 1;
    state.ttsInstallSeq[engine] = next;
    return next;
  }

  function stopTtsInstallPoll(engine) {
    const timer = state.ttsInstallPollTimers[engine];
    if (timer !== undefined && timer !== null) {
      window.clearTimeout(timer);
      delete state.ttsInstallPollTimers[engine];
    }
  }

  function stopAllTtsInstallPolls() {
    for (const engine of Object.keys(state.ttsInstallPollTimers)) {
      stopTtsInstallPoll(engine);
    }
  }

  function scheduleTtsInstallPoll(engine) {
    const norm = normalizeTtsEngine(engine);
    if (!norm) return;
    stopTtsInstallPoll(norm);
    const entry = state.ttsInstallByEngine[norm];
    if (!entry || entry.state !== "installing") return;
    state.ttsInstallPollTimers[norm] = window.setTimeout(async () => {
      delete state.ttsInstallPollTimers[norm];
      const live = state.ttsInstallByEngine[norm];
      if (!live || live.state !== "installing") return;
      await fetchTtsInstallStatus(norm, { fromPoll: true });
    }, TTS_INSTALL_POLL_MS);
  }

  function getSettingsTtsReadinessComponent() {
    const components = state.settingsData && state.settingsData.readiness && Array.isArray(state.settingsData.readiness.components)
      ? state.settingsData.readiness.components
      : [];
    return components.find((c) => c && c.key === "tts") || null;
  }

  function shouldQueryTtsInstallForSettings(engine) {
    const norm = normalizeTtsEngine(engine);
    if (!norm || state.ttsInstallEndpointUnavailable) return false;
    if (state.ttsInstallEndpointSupported) return true;
    const cached = state.ttsInstallByEngine[norm];
    if (cached && cached.state === "installing") return true;
    if (loadRememberedInstallingEngines().includes(norm)) return true;
    const ttsComp = getSettingsTtsReadinessComponent();
    if (!ttsComp || ttsComp.state === "missing") return true;
    const activeEngine = normalizeTtsEngine(state.settingsData && state.settingsData.tts && state.settingsData.tts.engine);
    if (activeEngine && norm !== activeEngine) return true;
    if (!state.projects || state.projects.length === 0) return true;
    return false;
  }

  const ttsInstallInflightGet = {};

  async function fetchTtsInstallStatus(engine, { fromPoll = false, force = false } = {}) {
    const norm = normalizeTtsEngine(engine);
    if (!norm) return null;
    if (state.ttsInstallEndpointUnavailable && !force) return null;
    if (!fromPoll && !force && ttsInstallInflightGet[norm]) {
      return ttsInstallInflightGet[norm];
    }
    const seq = nextTtsInstallSeq(norm);
    const task = (async () => {
      try {
        const { payload } = await apiRequestWithStatus(`/api/tts/install?engine=${encodeURIComponent(norm)}`);
        if (seq !== state.ttsInstallSeq[norm]) return null;
        state.ttsInstallPollErrors[norm] = 0;
        return ingestTtsInstallPayload(payload, { fallbackEngine: norm, fromPoll });
      } catch (err) {
        if (seq !== state.ttsInstallSeq[norm]) return null;
        if (err && err.status === 404) {
          state.ttsInstallEndpointUnavailable = true;
          stopTtsInstallPoll(norm);
          return null;
        }
        if (fromPoll) {
          const prev = state.ttsInstallByEngine[norm];
          const errCount = (Number(state.ttsInstallPollErrors[norm]) || 0) + 1;
          state.ttsInstallPollErrors[norm] = errCount;
          if ((err && err.status >= 400) || errCount >= 2) {
            state.ttsInstallMutationEpoch += 1;
            const errPayload = normalizeTtsInstallPayload(
              {
                engine: norm,
                state: "error",
                needed: true,
                available: prev ? prev.available : true,
                message: (err && err.message) || "",
                clientErrorKind: (err && err.message) ? "" : "poll_disconnect",
                downloaded_bytes: prev ? prev.downloaded_bytes : null,
                total_bytes: prev ? prev.total_bytes : null,
                estimated_bytes: prev ? prev.estimated_bytes : null,
                job_id: prev ? prev.job_id : null,
              },
              norm,
            );
            state.ttsInstallByEngine[norm] = errPayload;
            stopTtsInstallPoll(norm);
            syncRememberedInstallingEngines();
            renderAllTtsInstallSurfaces();
            return errPayload;
          }
          scheduleTtsInstallPoll(norm);
        }
        return null;
      } finally {
        if (ttsInstallInflightGet[norm] === task) {
          delete ttsInstallInflightGet[norm];
        }
      }
    })();
    if (!fromPoll) {
      ttsInstallInflightGet[norm] = task;
    }
    return task;
  }

  function maybeFetchTtsInstallForSettings(engine, { force = false } = {}) {
    const norm = normalizeTtsEngine(engine);
    if (!norm) return;
    if (!force && !shouldQueryTtsInstallForSettings(norm)) return;
    return fetchTtsInstallStatus(norm, { force });
  }

  function ingestTtsInstallPayload(raw, { fallbackEngine = "", fromPoll = false, fromUserPost = false, fromVoicesEpoch = null, fromLocaleRefresh = false } = {}) {
    const next = normalizeTtsInstallPayload(raw, fallbackEngine);
    if (!next) return null;
    const engine = next.engine;
    const prev = state.ttsInstallByEngine[engine] || null;

    if (fromVoicesEpoch !== null && fromVoicesEpoch !== state.ttsInstallMutationEpoch) {
      // Stale GET /voices payload started before a newer POST/poll mutation for this install flow.
      if (state.ttsInstallSubmitting[engine] || (prev && prev.state === "installing" && next.state !== "installing")) {
        return prev;
      }
    }
    if (!fromUserPost && state.ttsInstallSubmitting[engine] && next.state !== "installing") {
      return prev;
    }
    if (fromLocaleRefresh && prev && prev.state === "installing" && next.state !== "installing") {
      // Let the active install poll handle completion instead of triggering side-effects during locale switch.
      return prev;
    }

    state.ttsInstallEndpointSupported = true;
    state.ttsInstallEndpointUnavailable = false;
    if (fromPoll || fromUserPost) {
      state.ttsInstallMutationEpoch += 1;
    }

    const wasInstalling = Boolean(prev && prev.state === "installing");
    const rememberedInstalling = loadRememberedInstallingEngines().includes(engine);
    const transitionedToReady = Boolean(
      !fromLocaleRefresh &&
      next.state === "ready" &&
      (wasInstalling || fromUserPost || (fromPoll && rememberedInstalling)),
    );

    state.ttsInstallByEngine[engine] = next;
    if (next.state !== "ready") {
      delete state.ttsInstallJustCompleted[engine];
    }
    syncRememberedInstallingEngines();

    if (next.state === "installing") {
      scheduleTtsInstallPoll(engine);
    } else {
      stopTtsInstallPoll(engine);
    }

    renderAllTtsInstallSurfaces();

    if (transitionedToReady) {
      const completionKey = `${engine}:${next.job_id || (prev && prev.job_id) || "sync"}:${state.ttsInstallMutationEpoch}`;
      const jobDedupKey = next.job_id ? `${engine}:job:${next.job_id}` : completionKey;
      if (!state.ttsInstallCompletedKeys.has(jobDedupKey)) {
        state.ttsInstallCompletedKeys.add(jobDedupKey);
        state.ttsInstallJustCompleted[engine] = Date.now();
        renderAllTtsInstallSurfaces();
        handleTtsInstallCompleted(engine, next).catch(() => {});
      }
    }
    return next;
  }

  async function startTtsModelInstall(engine, { device = null, source = "" } = {}) {
    const norm = normalizeTtsEngine(engine);
    if (!norm || state.ttsInstallSubmitting[norm]) return null;
    const cur = state.ttsInstallByEngine[norm] || null;
    if (cur && cur.state === "installing") return cur;

    state.ttsInstallSubmitting[norm] = true;
    state.ttsInstallPollErrors[norm] = 0;
    state.ttsInstallMutationEpoch += 1;
    delete state.ttsInstallJustCompleted[norm];
    const seq = nextTtsInstallSeq(norm);
    stopTtsInstallPoll(norm);
    renderAllTtsInstallSurfaces();

    const body = { engine: norm };
    const resolvedDevice = resolvePreferredInstallDevice(norm, device);
    if (resolvedDevice) {
      body.device = resolvedDevice;
    }

    try {
      const { payload } = await apiRequestWithStatus("/api/tts/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (seq !== state.ttsInstallSeq[norm]) return null;
      state.ttsInstallSubmitting[norm] = false;
      const result = ingestTtsInstallPayload(payload, { fallbackEngine: norm, fromUserPost: true });
      return result;
    } catch (err) {
      if (seq !== state.ttsInstallSeq[norm]) return null;
      state.ttsInstallSubmitting[norm] = false;
      state.ttsInstallMutationEpoch += 1;
      const errPayload = err && err.payload && typeof err.payload === "object" && err.payload.state
        ? normalizeTtsInstallPayload(err.payload, norm)
        : null;
      const fallbackErr = errPayload || normalizeTtsInstallPayload(
        {
          engine: norm,
          state: "error",
          needed: true,
          available: cur ? cur.available : true,
          message: (err && err.message) || "",
          downloaded_bytes: null,
          total_bytes: cur ? cur.total_bytes : null,
          estimated_bytes: cur ? cur.estimated_bytes : null,
          job_id: null,
        },
        norm,
      );
      state.ttsInstallByEngine[norm] = fallbackErr;
      stopTtsInstallPoll(norm);
      syncRememberedInstallingEngines();
      renderAllTtsInstallSurfaces();
      return fallbackErr;
    } finally {
      if (state.ttsInstallSubmitting[norm]) {
        state.ttsInstallSubmitting[norm] = false;
        renderAllTtsInstallSurfaces();
      }
    }
  }

  async function refreshCurrentVoiceCatalogAfterInstall(engine, { allowStaleRetry = true } = {}) {
    const detail = state.projectDetail;
    if (!detail || !detail.id) return null;
    const targetProjectId = detail.id;
    const targetRunNumber = Number.isInteger(detail.active_run_number) && detail.active_run_number > 0
      ? detail.active_run_number
      : 1;
    const targetVolumeId = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    const dialogOpenAtStart = Boolean(els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole);
    const dialogRoleAtStart = dialogOpenAtStart ? state.pendingVoiceRole.role : null;

    try {
      const updated = await apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/catalog/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expected_run_number: targetRunNumber,
          volume_id: targetVolumeId,
        }),
      });
      const stillSameProject = Boolean(
        state.projectDetail &&
        state.projectDetail.id === targetProjectId &&
        (state.projectDetail.active_run_number || 1) === targetRunNumber &&
        isViewingScope(targetProjectId, targetVolumeId),
      );
      if (!stillSameProject) return updated;

      state.voicesData = updated;
      if (updated && updated.tts_install && typeof updated.tts_install === "object") {
        ingestTtsInstallPayload(updated.tts_install, { fallbackEngine: updated.engine || engine });
      }
      renderVoicesList(updated);

      if (
        els.voiceDialog &&
        els.voiceDialog.open &&
        state.pendingVoiceRole &&
        (!dialogRoleAtStart || state.pendingVoiceRole.role === dialogRoleAtStart)
      ) {
        const currentRoleKey = state.pendingVoiceRole.role;
        const refreshedRole = (updated && Array.isArray(updated.roles) ? updated.roles : []).find((r) => r.role === currentRoleKey);
        const activeRole = refreshedRole || state.pendingVoiceRole;
        if (refreshedRole) state.pendingVoiceRole = refreshedRole;
        const selectedVoice = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
        syncVoiceDialogContext(activeRole, updated, { resetLock: false });
        populateVoiceDialogSelect(updated, selectedVoice || (activeRole ? activeRole.voice_id : ""));
        setVoiceDialogError("");
        const canEdit = updated.can_edit !== false;
        setButtonDisabled(els.voiceDialogSaveBtn, !canEdit);
        renderVoiceDialogTtsInstall(updated);
        const curActive = typeof document !== "undefined" ? document.activeElement : null;
        if (
          els.voiceDialog &&
          els.voiceDialog.open &&
          typeof els.voiceDialog.contains === "function" &&
          (!curActive || !els.voiceDialog.contains(curActive))
        ) {
          if (els.voiceDialogSelect && !els.voiceDialogSelect.disabled && (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)) {
            safeFocus(els.voiceDialogSelect);
          } else {
            safeFocus(els.voiceRefreshCatalogBtn || els.voiceDialogCancelBtn);
          }
        }
      }

      loadProject(targetProjectId, targetVolumeId, {
        silent: true,
        background: true,
        skipAuxFetches: true,
      }).catch(() => {});
      return updated;
    } catch (err) {
      if (allowStaleRetry && err && err.code === "stale_run" && state.selectedProjectId === targetProjectId) {
        const freshDetail = await loadProject(targetProjectId, state.selectedVolumeId, {
          silent: true,
          background: true,
          skipAuxFetches: true,
        }).catch(() => null);
        if (freshDetail && freshDetail.id === targetProjectId) {
          return refreshCurrentVoiceCatalogAfterInstall(engine, { allowStaleRetry: false });
        }
      }
      if (isViewingScope(targetProjectId, targetVolumeId)) {
        await loadVoices(targetProjectId, targetVolumeId).catch(() => {});
      }
      return null;
    }
  }

  async function handleTtsInstallCompleted(engine, _status) {
    const engineLabel = getTtsEngineLabel(engine) || engine;
    showToast(t("Đã cài xong mô hình {engine}.", { engine: engineLabel }), "success");

    // The pre-install cache can legitimately contain an empty voice list.
    ensureVoiceCatalogLoaded(engine, { force: true, background: true }).catch(() => {});
    refreshStatus().catch(() => {});

    if (isSettingsPageVisible()) {
      const pid = state.selectedProjectId || null;
      const query = pid ? `?project_id=${encodeURIComponent(pid)}` : "";
      const snapSeq = state.settingsLoadSeq;
      apiRequest(`/api/settings${query}`)
        .then((data) => {
          if (isSettingsPageVisible() && state.settingsLoadSeq === snapSeq) {
            hydrateSettingsPage(data, {
              preferredTab: state.settingsTab,
              preserveScope: true,
              preserveDrafts: true,
              initialOpen: false,
              syncRoute: false,
            });
          }
        })
        .catch(() => {});
    }

    const detail = state.projectDetail;
    if (detail && detail.id) {
      const activeEngine = resolveActiveVoiceEngine(state.voicesData);
      if (!activeEngine || activeEngine === engine) {
        await refreshCurrentVoiceCatalogAfterInstall(engine);
      }
    }
  }

  function describeTtsInstallView(status, { engine = "", context = "", submitting = false, ttsReady = undefined, ttsError = "", justCompleted = false } = {}) {
    const eng = normalizeTtsEngine((status && status.engine) || engine);
    const engineLabel = getTtsEngineLabel(eng);
    if (!status) {
      return { visible: false, mode: "hidden", showCta: false };
    }

    if (submitting || status.state === "installing") {
      const hasTotal = Number.isFinite(status.total_bytes) && status.total_bytes > 0;
      const downloaded = Number.isFinite(status.downloaded_bytes) && status.downloaded_bytes >= 0
        ? status.downloaded_bytes
        : null;
      const estimated = Number.isFinite(status.estimated_bytes) && status.estimated_bytes > 0
        ? status.estimated_bytes
        : null;

      let progressKind = "indeterminate";
      let progressPct = null;
      let progressText = "";

      if (hasTotal) {
        const clamped = downloaded !== null ? Math.min(downloaded, status.total_bytes) : 0;
        progressPct = Math.max(0, Math.min(100, Math.round((clamped / status.total_bytes) * 100)));
        progressKind = "determinate";
        progressText = downloaded !== null
          ? t("{percent}% · {downloaded} / {total}", {
              percent: uiNumber(progressPct),
              downloaded: formatBytesVi(clamped),
              total: formatBytesVi(status.total_bytes),
            })
          : t("{percent}% · {total}", {
              percent: uiNumber(progressPct),
              total: formatBytesVi(status.total_bytes),
            });
      } else {
        if (downloaded !== null && downloaded > 0 && estimated !== null) {
          progressText = t("Đã tải {downloaded} (ước tính ~{estimated})", {
            downloaded: formatBytesVi(downloaded),
            estimated: formatBytesVi(estimated),
          });
        } else if (downloaded !== null && downloaded > 0) {
          progressText = t("Đã tải {downloaded}…", { downloaded: formatBytesVi(downloaded) });
        } else if (estimated !== null) {
          progressText = t("Đang tải xuống (ước tính ~{estimated})…", { estimated: formatBytesVi(estimated) });
        } else {
          progressText = t("Đang tải xuống và cài đặt…");
        }
      }

      return {
        visible: true,
        mode: "installing",
        tone: "installing",
        showCta: true,
        ctaDisabled: true,
        ctaLabel: engineLabel ? t("Đang cài {engine}…", { engine: engineLabel }) : t("Đang cài…"),
        title: t("Đang cài mô hình giọng đọc"),
        engine: eng,
        engineLabel: "",
        sizeText: "",
        message: formatTtsInstallPhaseMessage(status, engineLabel),
        progressKind,
        progressPct,
        progressText,
        progressValueText: progressText,
        progressAriaLabel: engineLabel
          ? t("Tiến độ cài mô hình {engine}", { engine: engineLabel })
          : t("Tiến độ cài mô hình giọng đọc"),
      };
    }

    if (status.state === "error") {
      const canRetry = status.available !== false;
      const sizeText = status.total_bytes
        ? formatBytesVi(status.total_bytes)
        : (status.estimated_bytes ? `~${formatBytesVi(status.estimated_bytes)}` : "");
      const fallbackErrMsg = status.clientErrorKind === "poll_disconnect"
        ? t("Mất kết nối khi theo dõi quá trình cài mô hình giọng đọc. Kiểm tra mạng hoặc máy chủ rồi thử lại.")
        : (engineLabel
          ? t("Không thể cài mô hình {engine}. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại.", { engine: engineLabel })
          : t("Không thể cài mô hình giọng đọc. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại."));
      return {
        visible: true,
        mode: "error",
        tone: "error",
        showCta: canRetry,
        ctaDisabled: false,
        ctaLabel: engineLabel ? t("Thử cài lại {engine}", { engine: engineLabel }) : t("Thử cài lại"),
        title: t("Cài mô hình giọng đọc thất bại"),
        engine: eng,
        engineLabel: canRetry ? "" : engineLabel,
        sizeText,
        message: status.message || fallbackErrMsg,
        progressKind: "none",
      };
    }

    if (status.needed === true && status.available === true) {
      const sizeText = status.total_bytes
        ? formatBytesVi(status.total_bytes)
        : (status.estimated_bytes ? `~${formatBytesVi(status.estimated_bytes)}` : "");
      return {
        visible: true,
        mode: "install",
        tone: "warning",
        showCta: true,
        ctaDisabled: false,
        ctaLabel: engineLabel ? t("Cài {engine}", { engine: engineLabel }) : t("Cài mô hình giọng đọc"),
        title: t("Cài mô hình giọng đọc"),
        engine: eng,
        engineLabel: "",
        sizeText,
        message: formatTtsInstallIdleMessage(),
        progressKind: "none",
      };
    }

    if (status.needed === true && status.available === false) {
      return {
        visible: true,
        mode: "notice",
        tone: "warning",
        showCta: false,
        ctaDisabled: true,
        ctaLabel: "",
        title: t("Mô hình giọng đọc"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message || (engineLabel
          ? t("Chưa thể cài tự động mô hình {engine}. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.", { engine: engineLabel })
          : t("Chưa thể cài tự động mô hình giọng đọc. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.")),
        progressKind: "none",
      };
    }

    // status.needed === false (ready or idle without model download needed): ALWAYS hide install CTA.
    if (status.available === false && status.message) {
      return {
        visible: true,
        mode: "notice",
        tone: "warning",
        showCta: false,
        ctaDisabled: true,
        ctaLabel: "",
        title: t("Cần bổ sung dữ liệu giọng"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message,
        progressKind: "none",
      };
    }

    if (ttsReady === false && (status.message || ttsError)) {
      return {
        visible: true,
        mode: "notice",
        tone: "warning",
        showCta: false,
        ctaDisabled: true,
        ctaLabel: "",
        title: t("Chưa đủ dữ liệu giọng"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message || ttsError,
        progressKind: "none",
      };
    }

    if (context === "settings" && justCompleted && status.state === "ready") {
      return {
        visible: true,
        mode: "success",
        tone: "success",
        showCta: false,
        ctaDisabled: true,
        ctaLabel: "",
        title: t("Mô hình giọng đọc đã sẵn sàng"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message || (engineLabel
          ? t("Đã cài xong mô hình {engine} và sẵn sàng sử dụng.", { engine: engineLabel })
          : t("Đã cài xong mô hình giọng đọc và sẵn sàng sử dụng.")),
        progressKind: "none",
      };
    }

    return { visible: false, mode: "hidden", showCta: false };
  }

  function ensureTtsInstallCardRefs(container) {
    if (container._ttsInstallRefs && container._ttsInstallRefs.card && container._ttsInstallRefs.card.parentNode === container) {
      return container._ttsInstallRefs;
    }
    container.textContent = "";

    const card = document.createElement("div");
    card.className = "tts-install-card";
    card.tabIndex = -1;

    const head = document.createElement("div");
    head.className = "tts-install-head";

    const titleEl = document.createElement("span");
    titleEl.className = "tts-install-title";

    const chipsEl = document.createElement("div");
    chipsEl.className = "tts-install-chips";

    const engineChip = document.createElement("span");
    engineChip.className = "tts-install-chip is-engine";
    engineChip.hidden = true;

    const sizeChip = document.createElement("span");
    sizeChip.className = "tts-install-chip is-size";
    sizeChip.hidden = true;

    chipsEl.appendChild(engineChip);
    chipsEl.appendChild(sizeChip);
    head.appendChild(titleEl);
    head.appendChild(chipsEl);

    const msgEl = document.createElement("p");
    msgEl.className = "tts-install-msg";
    msgEl.hidden = true;

    const settingsLink = document.createElement("a");
    settingsLink.className = "tts-install-settings-link";
    settingsLink.href = "#settings/tts";
    settingsLink.hidden = true;

    const progressWrap = document.createElement("div");
    progressWrap.className = "tts-install-progress-wrap";
    progressWrap.hidden = true;

    const progressEl = document.createElement("progress");
    progressEl.className = "tts-install-progress";

    const progressMeta = document.createElement("div");
    progressMeta.className = "tts-install-progress-meta";

    progressWrap.appendChild(progressEl);
    progressWrap.appendChild(progressMeta);

    const actionsEl = document.createElement("div");
    actionsEl.className = "tts-install-actions";
    actionsEl.hidden = true;

    const actionWrap = document.createElement("sakuga-action");
    actionWrap.className = "tts-install-action";
    actionWrap.setAttribute("variant", "primary");
    actionWrap.setAttribute("size", "sm");

    const ctaBtn = document.createElement("button");
    ctaBtn.type = "button";
    ctaBtn.className = "tts-install-btn";
    ctaBtn.dataset.ttsInstallAction = "install";

    actionWrap.appendChild(ctaBtn);
    actionsEl.appendChild(actionWrap);

    card.appendChild(head);
    card.appendChild(msgEl);
    card.appendChild(settingsLink);
    card.appendChild(progressWrap);
    card.appendChild(actionsEl);
    container.appendChild(card);

    const refs = {
      card,
      titleEl,
      engineChip,
      sizeChip,
      msgEl,
      settingsLink,
      progressWrap,
      progressEl,
      progressMeta,
      actionsEl,
      ctaBtn,
      currentEngine: "",
      currentContext: "",
      deviceProvider: null,
    };

    settingsLink.addEventListener("click", (event) => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (els.voiceDialog && els.voiceDialog.open) {
        cancelPendingVoiceDialogClose();
        state.pendingVoiceRole = null;
        closeModalAndRestoreFocus(els.voiceDialog, { restoreFocus: false });
      }
      closeDrawers();
      openSettingsPage("tts", { opener: settingsLink });
    });

    ctaBtn.addEventListener("click", (event) => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (ctaBtn.disabled || !refs.currentEngine) return;
      const explicitDevice = typeof refs.deviceProvider === "function" ? refs.deviceProvider() : null;
      startTtsModelInstall(refs.currentEngine, {
        device: explicitDevice,
        source: refs.currentContext,
      });
    });

    container._ttsInstallRefs = refs;
    return refs;
  }

  function renderTtsInstallCard(container, opts = {}) {
    if (!container || typeof document.createElement !== "function") return false;
    const engine = normalizeTtsEngine(opts.engine);
    const status = engine ? (state.ttsInstallByEngine[engine] || null) : null;
    const view = describeTtsInstallView(status, {
      engine,
      context: opts.context || "",
      submitting: Boolean(engine && state.ttsInstallSubmitting[engine]),
      ttsReady: opts.ttsReady,
      ttsError: opts.ttsError || "",
      justCompleted: Boolean(engine && state.ttsInstallJustCompleted[engine]),
    });

    if (!view.visible) {
      const activeEl = typeof document !== "undefined" ? document.activeElement : null;
      const hadFocus = Boolean(
        !container.hidden &&
        activeEl &&
        typeof container.contains === "function" &&
        container.contains(activeEl),
      );
      container.hidden = true;
      if (hadFocus && typeof opts.focusFallback === "function") {
        opts.focusFallback();
      }
      return false;
    }

    const refs = ensureTtsInstallCardRefs(container);
    refs.currentEngine = view.engine || engine;
    refs.currentContext = opts.context || "";
    refs.deviceProvider = typeof opts.deviceProvider === "function" ? opts.deviceProvider : null;

    refs.card.className = "tts-install-card" +
      (opts.compact ? " is-compact" : "") +
      (view.tone ? ` tone-${view.tone}` : "");
    refs.card.dataset.installState = view.mode;
    refs.card.dataset.engine = refs.currentEngine;
    refs.card.setAttribute("aria-busy", view.mode === "installing" ? "true" : "false");

    refs.titleEl.textContent = view.title || t("Cài mô hình giọng đọc");
    refs.engineChip.hidden = !view.engineLabel;
    refs.engineChip.textContent = view.engineLabel || "";
    refs.sizeChip.hidden = !view.sizeText;
    refs.sizeChip.textContent = view.sizeText || "";

    refs.msgEl.hidden = !view.message;
    refs.msgEl.textContent = view.message || "";
    refs.msgEl.setAttribute("role", view.mode === "error" ? "alert" : "status");
    refs.msgEl.setAttribute("aria-live", view.mode === "error" ? "assertive" : "polite");

    if (refs.settingsLink) {
      const showSettingsLink = Boolean(view.mode === "notice" && opts.context !== "settings");
      refs.settingsLink.hidden = !showSettingsLink;
      refs.settingsLink.textContent = showSettingsLink ? t("Mở Cài đặt → Giọng đọc & FFmpeg") : "";
    }

    if (view.progressKind === "determinate") {
      refs.progressWrap.hidden = false;
      if (refs.progressEl.classList && typeof refs.progressEl.classList.remove === "function") {
        refs.progressEl.classList.remove("is-indeterminate");
      }
      refs.progressEl.max = 100;
      refs.progressEl.value = view.progressPct;
      refs.progressEl.setAttribute("aria-label", view.progressAriaLabel || t("Tiến độ cài mô hình giọng đọc"));
      refs.progressEl.setAttribute("aria-valuemin", "0");
      refs.progressEl.setAttribute("aria-valuemax", "100");
      refs.progressEl.setAttribute("aria-valuenow", String(view.progressPct));
      refs.progressEl.setAttribute("aria-valuetext", view.progressValueText || "");
      refs.progressMeta.textContent = view.progressText || "";
    } else if (view.progressKind === "indeterminate") {
      refs.progressWrap.hidden = false;
      if (refs.progressEl.classList && typeof refs.progressEl.classList.add === "function") {
        refs.progressEl.classList.add("is-indeterminate");
      }
      if (typeof refs.progressEl.removeAttribute === "function") {
        refs.progressEl.removeAttribute("value");
        refs.progressEl.removeAttribute("aria-valuenow");
        refs.progressEl.removeAttribute("aria-valuemin");
        refs.progressEl.removeAttribute("aria-valuemax");
      }
      refs.progressEl.setAttribute("aria-label", view.progressAriaLabel || t("Tiến độ cài mô hình giọng đọc"));
      refs.progressEl.setAttribute("aria-valuetext", view.progressValueText || "");
      refs.progressMeta.textContent = view.progressText || "";
    } else {
      refs.progressWrap.hidden = true;
      refs.progressMeta.textContent = "";
    }

    const activeEl = typeof document !== "undefined" ? document.activeElement : null;
    const focusOnBtn = Boolean(activeEl && activeEl === refs.ctaBtn);
    refs.actionsEl.hidden = !view.showCta;
    refs.ctaBtn.textContent = view.ctaLabel || "";
    refs.ctaBtn.disabled = Boolean(view.ctaDisabled);
    refs.ctaBtn.dataset.engine = refs.currentEngine;
    refs.ctaBtn.setAttribute("aria-label", view.ctaLabel || t("Cài mô hình giọng đọc"));
    if (focusOnBtn && !view.showCta && typeof opts.focusFallback === "function") {
      opts.focusFallback();
    } else if (focusOnBtn && view.ctaDisabled) {
      safeFocus(refs.card);
    }

    container.hidden = false;
    return true;
  }

  const ttsInstallBridge = {
    render: renderTtsInstallCard,
    getStatus: (engine) => state.ttsInstallByEngine[normalizeTtsEngine(engine)] || null,
  };

  function renderSidebarTtsInstall(voicesData = state.voicesData) {
    if (!els.sidebarTtsInstall) return false;
    if (!state.projectDetail) {
      els.sidebarTtsInstall.hidden = true;
      return false;
    }
    const engine = resolveActiveVoiceEngine(voicesData);
    return renderTtsInstallCard(els.sidebarTtsInstall, {
      engine,
      context: "sidebar",
      compact: true,
      ttsReady: voicesData ? voicesData.tts_ready : undefined,
      ttsError: voicesData ? (voicesData.tts_error || "") : "",
      focusFallback: () => {
        const firstVoiceBtn = els.voiceList && typeof els.voiceList.querySelector === "function"
          ? els.voiceList.querySelector("button")
          : null;
        safeFocus(firstVoiceBtn || els.primaryActionBtn);
      },
    });
  }

  function renderPhaseAssignVoicesTtsInstall() {
    if (!els.phaseAssignVoicesTtsInstall) return false;
    const detail = state.projectDetail;
    const phaseVoicesVisible = Boolean(els.phaseVoicesView && !els.phaseVoicesView.hidden);
    const shouldMountHere = Boolean(
      detail &&
      !state.scopeTransitioning &&
      state.selectedPhaseId === "assign_voices" &&
      !phaseVoicesVisible,
    );
    if (!shouldMountHere) {
      const activeEl = typeof document !== "undefined" ? document.activeElement : null;
      const hadFocus = Boolean(
        !els.phaseAssignVoicesTtsInstall.hidden &&
        activeEl &&
        typeof els.phaseAssignVoicesTtsInstall.contains === "function" &&
        els.phaseAssignVoicesTtsInstall.contains(activeEl),
      );
      els.phaseAssignVoicesTtsInstall.hidden = true;
      if (hadFocus) safeFocus(els.phaseStrip);
      return false;
    }
    const engine = resolveActiveVoiceEngine(state.voicesData);
    return renderTtsInstallCard(els.phaseAssignVoicesTtsInstall, {
      engine,
      context: "phase3_panel",
      compact: false,
      ttsReady: state.voicesData ? state.voicesData.tts_ready : undefined,
      ttsError: state.voicesData ? (state.voicesData.tts_error || "") : "",
      focusFallback: () => safeFocus(els.phaseStrip),
    });
  }

  function isVoiceChooserBlockedByMissingModel(voicesData = state.voicesData) {
    const engine = resolveActiveVoiceEngine(voicesData);
    const status = engine ? (state.ttsInstallByEngine[engine] || null) : null;
    if (!status) return false;
    const catalog = voicesData && Array.isArray(voicesData.catalog_voices) ? voicesData.catalog_voices : [];
    if (catalog.length > 0 && voicesData && voicesData.tts_ready !== false) return false;
    const submitting = Boolean(state.ttsInstallSubmitting[engine]);
    return Boolean(
      submitting ||
      status.state === "installing" ||
      status.state === "error" ||
      (status.needed === true && status.available === true),
    );
  }

  function syncVoiceDialogOmniRow(voicesData = state.voicesData) {
    if (!els.voiceDialogOmniRow) return;
    const isOmni = resolveActiveVoiceEngine(voicesData) === "omnivoice";
    els.voiceDialogOmniRow.hidden = !isOmni;
    if (els.voiceDialogOmniAddVoiceBtn) {
      setButtonDisabled(
        els.voiceDialogOmniAddVoiceBtn,
        !isOmni || Boolean(state.voiceBusy || state.voiceClosing || state.omniAddVoiceBusy || isOmniBatchBusy()),
      );
    }
  }

  function syncVoiceDialogInstallAvailability(voicesData = state.voicesData) {
    const blocked = isVoiceChooserBlockedByMissingModel(voicesData);
    const multiVolume = isMultiVolumeProject(state.projectDetail, voicesData);
    const canEdit = !(voicesData && voicesData.can_edit === false);

    if (els.voiceDialogDesc) {
      els.voiceDialogDesc.textContent = blocked
        ? t("Cài mô hình giọng đọc trên máy để chọn giọng cho vai này, hoặc bấm Hủy để đóng.")
        : t("Chọn giọng đọc cục bộ rồi bấm Lưu giọng để áp dụng, hoặc Hủy để đóng.");
    }
    if (els.voiceDialogChoiceField) {
      els.voiceDialogChoiceField.hidden = blocked;
    }
    const lockField = getVoiceDialogLockField();
    if (lockField) {
      lockField.hidden = blocked || multiVolume;
    }
    if (els.voiceDialogLock) {
      els.voiceDialogLock.hidden = blocked || multiVolume;
      els.voiceDialogLock.disabled = blocked || multiVolume;
    }
    if (els.voiceRefreshCatalogBtn) {
      setButtonDisabled(els.voiceRefreshCatalogBtn, blocked || Boolean(state.voiceBusy));
    }
    if (els.voiceDialogSaveBtn) {
      els.voiceDialogSaveBtn.hidden = blocked;
      setButtonDisabled(els.voiceDialogSaveBtn, blocked || !canEdit || Boolean(state.voiceBusy));
    }
    syncVoiceDialogOmniRow(voicesData);
  }

  function renderVoiceDialogTtsInstall(voicesData = state.voicesData, { forceOpen = false } = {}) {
    if (!els.voiceDialogTtsInstall) return false;
    if (!els.voiceDialog || (!els.voiceDialog.open && !forceOpen)) {
      els.voiceDialogTtsInstall.hidden = true;
      return false;
    }
    syncVoiceDialogInstallAvailability(voicesData);
    const engine = resolveActiveVoiceEngine(voicesData);
    return renderTtsInstallCard(els.voiceDialogTtsInstall, {
      engine,
      context: "voice_dialog",
      compact: false,
      ttsReady: voicesData ? voicesData.tts_ready : undefined,
      ttsError: voicesData ? (voicesData.tts_error || "") : "",
      focusFallback: () => {
        if (els.voiceDialogSelect && !els.voiceDialogSelect.disabled && (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)) {
          safeFocus(els.voiceDialogSelect);
        } else if (els.voiceRefreshCatalogBtn && !els.voiceRefreshCatalogBtn.disabled && (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)) {
          safeFocus(els.voiceRefreshCatalogBtn);
        } else {
          safeFocus(els.voiceDialogCancelBtn);
        }
      },
    });
  }

  function renderSettingsTtsInstall() {
    if (!els.settingsTtsInstall) return false;
    const engine = normalizeTtsEngine(state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "");
    if (!engine) {
      els.settingsTtsInstall.hidden = true;
      return false;
    }
    const activeDataEngine = normalizeTtsEngine(state.settingsData && state.settingsData.tts && state.settingsData.tts.engine);
    const ttsComp = getSettingsTtsReadinessComponent();
    const ttsReady = activeDataEngine && engine === activeDataEngine && ttsComp
      ? ttsComp.state !== "missing"
      : undefined;
    return renderTtsInstallCard(els.settingsTtsInstall, {
      engine,
      context: "settings",
      compact: false,
      ttsReady,
      ttsError: ttsReady === false && ttsComp ? (ttsComp.detail || "") : "",
      deviceProvider: () => (
        isCpuOnlyTtsEngine(engine)
          ? "cpu"
          : (els.settingsTtsDevice && els.settingsTtsDevice.value === "cuda" ? "cuda" : "cpu")
      ),
      focusFallback: () => safeFocus(els.settingsProbeTtsBtn || els.settingsTtsEngine),
    });
  }

  function renderAllTtsInstallSurfaces() {
    renderSidebarTtsInstall(state.voicesData);
    renderPhaseAssignVoicesTtsInstall();
    if (typeof syncPhaseWorkspaces === "function" && els.phaseVoicesView && !els.phaseVoicesView.hidden) {
      syncPhaseWorkspaces();
    }
    if (els.voiceDialog && els.voiceDialog.open) {
      renderVoiceDialogTtsInstall(state.voicesData);
    }
    renderSettingsTtsInstall();
  }

  // ------------------------------------------------------------------
  // Voice Assignment Dialog (#voice-dialog)
  // ------------------------------------------------------------------

  const clientFeedbackRegistry = new WeakMap();

  function setClientFeedbackRecord(el, i18nKey, i18nParams = null) {
    if (!el) return;
    if (i18nKey) {
      clientFeedbackRegistry.set(el, { i18nKey, i18nParams: i18nParams || {} });
    } else {
      clientFeedbackRegistry.delete(el);
    }
  }

  function refreshClientFeedbackText(el) {
    if (!el) return;
    const rec = clientFeedbackRegistry.get(el);
    if (!rec) return;
    if (el.hidden && el !== els.settingsSaveStatus) return;
    if (!el.textContent) return;
    el.textContent = t(rec.i18nKey, rec.i18nParams);
  }

  function setVoiceDialogError(message, { i18nKey = "", i18nParams = null } = {}) {
    if (!els.voiceDialogError) return;
    const text = i18nKey ? t(i18nKey, i18nParams || {}) : (message || "");
    if (!text) {
      setClientFeedbackRecord(els.voiceDialogError, "");
      els.voiceDialogError.hidden = true;
      els.voiceDialogError.textContent = "";
      return;
    }
    setClientFeedbackRecord(els.voiceDialogError, i18nKey, i18nParams);
    els.voiceDialogError.textContent = text;
    els.voiceDialogError.hidden = false;
  }

  function voiceDialogCatalogSignature(voicesData) {
    const catalog = (voicesData && Array.isArray(voicesData.catalog_voices)) ? voicesData.catalog_voices : [];
    if (catalog.length === 0) return "";
    return catalog.map((v) => `${v.id || ""}\u0000${v.label || ""}`).join("\u0001");
  }

  function populateVoiceDialogSelect(voicesData, currentVoiceId) {
    if (!els.voiceDialogSelect) return;
    els.voiceDialogSelect.textContent = "";
    const catalog = (voicesData && Array.isArray(voicesData.catalog_voices)) ? voicesData.catalog_voices : [];
    if (catalog.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = t("Chưa nạp danh mục giọng — bấm 'Nạp lại danh mục'");
      els.voiceDialogSelect.appendChild(opt);
      els.voiceDialogSelect.disabled = true;
      return;
    }
    const ed = getDetailEdition(state.projectDetail);
    const isCommercial = Boolean(ed && String(ed.purpose || "").trim().toLowerCase() === "commercial");
    els.voiceDialogSelect.disabled = false;
    for (const v of catalog) {
      const opt = document.createElement("option");
      opt.value = v.id;
      const baseLabel = v.label ? `${v.label} (${v.id})` : v.id;
      const unverifiedCommercial = isCommercial && (v.commercial_eligible === false || v.rights_status === "unverified" || v.rights_status === "blocked");
      opt.textContent = unverifiedCommercial
        ? t("{label} · Chưa xác minh quyền bán", { label: baseLabel })
        : baseLabel;
      if (unverifiedCommercial) {
        opt.disabled = true;
      }
      els.voiceDialogSelect.appendChild(opt);
    }
    if (currentVoiceId && catalog.some((v) => v.id === currentVoiceId)) {
      els.voiceDialogSelect.value = currentVoiceId;
    } else if (catalog[0]) {
      els.voiceDialogSelect.value = catalog[0].id;
    }
  }

  function cancelPendingVoiceDialogClose() {
    state.voiceCloseSeq += 1;
    state.voiceActiveReqSeq = 0;
    state.voiceBusy = false;
    state.voiceClosing = false;
    if (state.voiceCloseTimer !== null) {
      window.clearTimeout(state.voiceCloseTimer);
      state.voiceCloseTimer = null;
    }
  }

  function isSameVoiceDialogContext(closeSeq, projectId, volumeId, roleKey) {
    return Boolean(
      closeSeq === state.voiceCloseSeq &&
      els.voiceDialog &&
      els.voiceDialog.open &&
      state.pendingVoiceRole &&
      state.pendingVoiceRole.role === roleKey &&
      isViewingScope(projectId, volumeId),
    );
  }

  function getVoiceDialogLockField() {
    if (els.voiceDialogLockField) return els.voiceDialogLockField;
    if (els.voiceDialogLock && typeof els.voiceDialogLock.closest === "function") {
      return els.voiceDialogLock.closest(".form-field");
    }
    return null;
  }

  function syncVoiceDialogContext(roleItem, voicesData, { resetLock = false } = {}) {
    if (!roleItem) return;
    const roleLabel = voiceRoleLabel(roleItem);
    const voiceInfo = describeSidebarRoleVoice(roleItem, voicesData);
    const traitsText = formatVoiceTraits(roleItem);
    const multiVolume = isMultiVolumeProject(state.projectDetail, voicesData);

    if (els.voiceDialogTitle) {
      els.voiceDialogTitle.textContent = voiceInfo.assignedValid
        ? t("Đổi giọng · {role}", { role: roleLabel })
        : t("Gán giọng · {role}", { role: roleLabel });
    }
    if (els.voiceDialogRoleInfo) {
      els.voiceDialogRoleInfo.textContent = "";
      const avatars = avatarApi();
      if (avatars && typeof avatars.createAvatarSvg === "function") {
        const avatarGender = roleItem.role === "narrator" ? "narrator" : (roleItem.gender || "unknown");
        els.voiceDialogRoleInfo.appendChild(avatars.createAvatarSvg(roleLabel, avatarGender, 36, roleItem.role));
      }
      const copy = document.createElement("div");
      copy.className = "voice-info";
      const n = document.createElement("div");
      n.className = "voice-name";
      n.textContent = roleLabel;
      const assignedEl = document.createElement("div");
      assignedEl.className = `voice-assigned is-${voiceInfo.tone}`;
      assignedEl.textContent = voiceInfo.text;
      copy.appendChild(n);
      copy.appendChild(assignedEl);
      if (traitsText) {
        const d = document.createElement("div");
        d.className = "voice-desc";
        d.textContent = traitsText;
        copy.appendChild(d);
      }
      els.voiceDialogRoleInfo.appendChild(copy);
    }

    const lockField = getVoiceDialogLockField();
    if (lockField) {
      lockField.hidden = multiVolume;
    }
    if (els.voiceDialogLock) {
      els.voiceDialogLock.hidden = multiVolume;
      els.voiceDialogLock.disabled = multiVolume;
      if (resetLock) {
        els.voiceDialogLock.checked = Boolean(roleItem.locked);
      }
    }
    if (els.voiceDialogImpact) {
      const count = Number(roleItem.affected_chapter_count || 0);
      const audioImpact = count > 0
        ? t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {count} chương có vai này.", { count })
        : "";
      if (multiVolume) {
        const seriesHelp = t("Giọng này dùng cho nhân vật ở mọi tập.");
        els.voiceDialogImpact.textContent = audioImpact ? `${seriesHelp} ${audioImpact}` : seriesHelp;
      } else {
        els.voiceDialogImpact.textContent = audioImpact || t("Chỉ bật/tắt khoá giọng không làm cũ MP3 hiện có.");
      }
    }
    syncVoiceDialogOmniRow(voicesData);
  }

  function openVoiceDialog(roleItem, opener = null) {
    if (!roleItem || !els.voiceDialog) return;
    cancelPendingVoiceDialogClose();
    state.pendingVoiceRole = roleItem;
    const canEdit = !(state.voicesData && state.voicesData.can_edit === false);
    setButtonDisabled(els.voiceRefreshCatalogBtn, false);
    setButtonDisabled(els.voiceDialogSaveBtn, !canEdit);
    setButtonDisabled(els.voiceDialogCancelBtn, false);
    syncVoiceDialogContext(roleItem, state.voicesData, { resetLock: true });
    populateVoiceDialogSelect(state.voicesData, roleItem.voice_id);
    setVoiceDialogError("");
    renderVoiceDialogTtsInstall(state.voicesData, { forceOpen: true });
    const installBtn = isVoiceChooserBlockedByMissingModel(state.voicesData) && els.voiceDialogTtsInstall && typeof els.voiceDialogTtsInstall.querySelector === "function"
      ? els.voiceDialogTtsInstall.querySelector('[data-tts-install-action="install"]:not(:disabled)')
      : null;
    openModalWithReturnFocus(els.voiceDialog, { opener, initialFocus: installBtn || null });
  }

  async function handleRefreshVoiceCatalog() {
    const detail = state.projectDetail;
    const role = state.pendingVoiceRole;
    if (!detail || !role || state.voiceBusy || state.voiceClosing) return;
    if (isVoiceChooserBlockedByMissingModel(state.voicesData)) return;
    const targetProjectId = detail.id;
    const targetVolumeId = detail.selected_volume_id;
    const targetRoleKey = role.role;
    const closeSeq = ++state.voiceCloseSeq;
    state.voiceActiveReqSeq = closeSeq;
    state.voiceBusy = true;
    setButtonDisabled(els.voiceRefreshCatalogBtn, true);
    setButtonDisabled(els.voiceDialogSaveBtn, true);
    syncVoiceDialogOmniRow(state.voicesData);
    try {
      const fetchEpoch = state.ttsInstallMutationEpoch;
      const refreshBody = {
        expected_run_number: detail.active_run_number || 1,
        volume_id: targetVolumeId,
      };
      const refreshLang = getEditionLanguage(detail);
      if (refreshLang) refreshBody.language = refreshLang;
      const updated = await apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/catalog/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(refreshBody),
      });
      if (updated && updated.tts_install && typeof updated.tts_install === "object") {
        ingestTtsInstallPayload(updated.tts_install, {
          fallbackEngine: updated.engine || "",
          fromVoicesEpoch: fetchEpoch,
        });
      }
      if (isViewingScope(targetProjectId, targetVolumeId)) {
        state.voicesData = updated;
        renderVoicesList(updated);
      }
      if (isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) {
        const refreshedRole = (updated.roles || []).find((r) => r.role === targetRoleKey);
        const activeRole = refreshedRole || state.pendingVoiceRole;
        if (refreshedRole) state.pendingVoiceRole = refreshedRole;
        const selectedVoice = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
        syncVoiceDialogContext(activeRole, updated, { resetLock: false });
        populateVoiceDialogSelect(updated, selectedVoice || (activeRole ? activeRole.voice_id : ""));
        renderVoiceDialogTtsInstall(updated);
        setVoiceDialogError("");
      }
      showToast(t("Đã nạp {count} giọng đọc cục bộ.", { count: Number(updated.catalog_count || 0) }), "success");
    } catch (err) {
      if (isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) {
        if (err && err.message) {
          setVoiceDialogError(err.message);
        } else {
          setVoiceDialogError("", { i18nKey: "Không nạp được danh mục giọng." });
        }
      }
    } finally {
      if (state.voiceActiveReqSeq === closeSeq) {
        state.voiceActiveReqSeq = 0;
        state.voiceBusy = false;
        syncVoiceDialogInstallAvailability(state.voicesData);
      }
    }
  }

  async function handleSaveVoiceDialog(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const detail = state.projectDetail;
    const role = state.pendingVoiceRole;
    if (!detail || !role || state.voiceBusy || state.voiceClosing) return;
    if ((state.voicesData && state.voicesData.can_edit === false) || isVoiceChooserBlockedByMissingModel(state.voicesData)) return;

    const voiceId = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
    if (!voiceId) {
      setVoiceDialogError("", { i18nKey: "Hãy nạp danh mục và chọn một giọng hợp lệ trước khi lưu." });
      return;
    }

    const targetProjectId = detail.id;
    const targetVolumeId = detail.selected_volume_id;
    const targetRoleKey = role.role;
    const multiVolume = isMultiVolumeProject(detail, state.voicesData);
    const lockedValue = multiVolume
      ? Boolean(role.locked)
      : Boolean(els.voiceDialogLock && els.voiceDialogLock.checked);
    const closeSeq = ++state.voiceCloseSeq;
    state.voiceActiveReqSeq = closeSeq;

    state.voiceBusy = true;
    setButtonDisabled(els.voiceDialogSaveBtn, true);
    syncVoiceDialogOmniRow(state.voicesData);
    try {
      const assignBody = {
        role: targetRoleKey,
        voice_id: voiceId,
        locked: lockedValue,
        expected_run_number: detail.active_run_number || 1,
        voice_revision: (state.voicesData && state.voicesData.voice_revision) || undefined,
        volume_id: targetVolumeId,
      };
      const assignLang = getEditionLanguage(detail);
      if (assignLang) assignBody.language = assignLang;
      const resp = await apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/assign`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(assignBody),
      });
      // Commit persisted state immediately without waiting for any animation.
      if (resp && resp.voices && isViewingScope(targetProjectId, targetVolumeId)) {
        state.voicesData = resp.voices;
        renderVoicesList(resp.voices);
      }
      showToast(t("Đã cập nhật giọng đọc cho {role}.", { role: voiceRoleLabel(role) }), "success");
      if (isViewingScope(targetProjectId, targetVolumeId)) {
        loadProject(targetProjectId, targetVolumeId, { silent: true, background: true }).catch(() => {});
      }

      const stillSameDialog = isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey);
      if (!stillSameDialog) {
        // Obsolete response for a closed/reopened/different-scope dialog: never touch the active dialog or role.
        return;
      }

      setVoiceDialogError("");

      if (els.voiceDialogSaveBtn && typeof els.voiceDialogSaveBtn.done === "function") {
        // Re-enable before done() so the check mark renders at full opacity while voiceClosing blocks double-submit.
        state.voiceClosing = true;
        setButtonDisabled(els.voiceDialogSaveBtn, false);
        els.voiceDialogSaveBtn.done(1.2);
        const reducedMotion = Boolean(window.SakugaFX && window.SakugaFX.calm);
        const closeDelayMs = reducedMotion ? 260 : 520;
        state.voiceCloseTimer = window.setTimeout(() => {
          state.voiceCloseTimer = null;
          if (!isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) return;
          state.voiceClosing = false;
          state.pendingVoiceRole = null;
          closeModalAndRestoreFocus(els.voiceDialog);
        }, closeDelayMs);
      } else {
        state.pendingVoiceRole = null;
        closeModalAndRestoreFocus(els.voiceDialog);
      }
    } catch (err) {
      if (isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) {
        if (err && err.message) {
          setVoiceDialogError(err.message);
        } else {
          setVoiceDialogError("", { i18nKey: "Không lưu được giọng đọc." });
        }
      }
    } finally {
      if (state.voiceActiveReqSeq === closeSeq) {
        state.voiceActiveReqSeq = 0;
        state.voiceBusy = false;
        setButtonDisabled(els.voiceDialogSaveBtn, false);
        syncVoiceDialogOmniRow(state.voicesData);
      }
    }
  }

  // ------------------------------------------------------------------
  // Single Eligible Voice Assignment & Overwrite Confirmation
  // ------------------------------------------------------------------

  function setSingleVoiceError(message) {
    if (!els.singleVoiceError) return;
    if (!message) {
      els.singleVoiceError.hidden = true;
      els.singleVoiceError.textContent = "";
      return;
    }
    els.singleVoiceError.textContent = message;
    els.singleVoiceError.hidden = false;
  }

  function setSingleVoiceBusy(busy) {
    state.singleVoiceBusy = Boolean(busy);
    setButtonDisabled(els.singleVoiceConfirmBtn, state.singleVoiceBusy);
    setButtonDisabled(els.singleVoiceCancelBtn, state.singleVoiceBusy);
  }

  function closeSingleVoiceDialog({ restoreFocus = true } = {}) {
    state.pendingSingleVoice = null;
    setSingleVoiceBusy(false);
    setSingleVoiceError("");
    closeModalAndRestoreFocus(els.singleVoiceDialog, { restoreFocus });
  }

  function openSingleVoiceDialog(payload, opener = null) {
    if (!payload || !payload.voiceId || !els.singleVoiceDialog) return;
    state.pendingSingleVoice = Object.assign({}, payload);
    setSingleVoiceBusy(false);
    setSingleVoiceError("");
    const voiceLabel = payload.voiceLabel || payload.voiceId;
    const langLabel = payload.language ? getEditionLanguageLabel(payload.language) : "";
    const overwriteCount = Number(payload.assignedCount || 0);
    if (els.singleVoiceDesc) {
      els.singleVoiceDesc.textContent = overwriteCount > 0
        ? t("Hiện có {count} vai đã được gán giọng. Xác nhận sẽ thay thế tất cả giọng đã gán trong bản này bằng một giọng duy nhất.", { count: overwriteCount })
        : t("Áp dụng giọng đã chọn cho tất cả vai trong bản ngôn ngữ hiện tại. Các giọng đã gán trước đó sẽ được thay thế sau khi bạn xác nhận.");
    }
    if (els.singleVoiceTargetName) {
      els.singleVoiceTargetName.textContent = voiceLabel;
    }
    if (els.singleVoiceTargetMeta) {
      const parts = [];
      if (langLabel) parts.push(langLabel);
      if (overwriteCount > 0) parts.push(t("Ghi đè {count} vai", { count: overwriteCount }));
      els.singleVoiceTargetMeta.textContent = parts.join(" · ");
      els.singleVoiceTargetMeta.hidden = parts.length === 0;
    }
    openModalWithReturnFocus(els.singleVoiceDialog, { opener });
  }

  async function submitSingleVoiceRequest({ projectId, volumeId, runNumber, language, voiceId, voiceLabel, confirm, voiceRevision }) {
    const body = {
      voice_id: voiceId,
      confirm: Boolean(confirm),
      expected_run_number: runNumber || 1,
      volume_id: volumeId === undefined ? null : volumeId,
    };
    if (language) {
      body.language = language;
      body.expected_language = language;
    }
    if (voiceRevision) {
      body.expected_voice_revision = voiceRevision;
    }
    const resp = await apiRequest(`/api/projects/${encodeURIComponent(projectId)}/voices/single`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const nextVoices = resp && resp.voices ? resp.voices : (resp && Array.isArray(resp.roles) ? resp : null);
    if (nextVoices && isViewingScope(projectId, volumeId)) {
      state.voicesData = nextVoices;
      renderVoicesList(nextVoices);
    }
    if (resp && resp.detail && isViewingScope(projectId, volumeId)) {
      state.projectDetail = resp.detail;
      renderVolumeAndChapters(resp.detail);
      renderReaderHeader(resp.detail, getSelectedChapter(resp.detail));
      renderOutputPane(resp.detail);
    } else if (isViewingScope(projectId, volumeId)) {
      loadProject(projectId, volumeId, { silent: true, background: true, language }).catch(() => {});
    }
    showToast(t("Đã áp dụng giọng «{voice}» cho cả cuốn.", { voice: voiceLabel || voiceId }), "success");
    return resp;
  }

  async function requestSingleVoiceAssignment(opts = {}) {
    const detail = state.projectDetail;
    const voicesData = state.voicesData;
    if (!detail || !detail.id || !opts || !opts.voiceId) return null;
    if (detail.job && detail.job.active) {
      showToast(t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi giọng."), "error");
      return null;
    }
    const scopedRoles = voicesData && Array.isArray(voicesData.roles)
      ? voicesData.roles.filter((r) => r && r.in_scope !== false)
      : [];
    const assignedCount = Number.isInteger(opts.assignedCount)
      ? opts.assignedCount
      : scopedRoles.filter((r) => r.assigned).length;
    const payload = {
      projectId: detail.id,
      volumeId: detail.selected_volume_id === undefined ? null : detail.selected_volume_id,
      runNumber: detail.active_run_number || 1,
      language: opts.language || getEditionLanguage(detail) || "vi",
      voiceId: String(opts.voiceId),
      voiceLabel: String(opts.voiceLabel || opts.voiceId),
      assignedCount,
      voiceRevision: (voicesData && voicesData.voice_revision) || "",
    };

    if (assignedCount > 0 || opts.requireConfirm) {
      openSingleVoiceDialog(payload, opts.opener || null);
      return null;
    }

    try {
      return await submitSingleVoiceRequest(Object.assign({}, payload, { confirm: false }));
    } catch (err) {
      if (err && (err.code === "confirmation_required" || err.code === "overwrite_confirmation_required")) {
        const d = err.details || {};
        const rawOverwritten = Number.isInteger(d.overwritten_count)
          ? d.overwritten_count
          : (Number.isInteger(d.assigned_count) ? d.assigned_count : Math.max(1, assignedCount));
        openSingleVoiceDialog(
          Object.assign({}, payload, {
            assignedCount: rawOverwritten,
          }),
          opts.opener || null,
        );
        return null;
      }
      showToast((err && err.message) || t("Không thể áp dụng một giọng cho cả cuốn."), "error");
      return null;
    }
  }

  async function handleSingleVoiceConfirmSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const pending = state.pendingSingleVoice;
    if (!pending || state.singleVoiceBusy) return;
    setSingleVoiceBusy(true);
    setSingleVoiceError("");
    try {
      await submitSingleVoiceRequest(Object.assign({}, pending, { confirm: true }));
      closeSingleVoiceDialog({ restoreFocus: true });
    } catch (err) {
      if (err && (err.code === "stale_run" || err.code === "stale_language" || err.code === "stale_edition" || err.code === "stale_revision")) {
        closeSingleVoiceDialog({ restoreFocus: true });
        showToast(err.message || t("Bản ngôn ngữ hoặc phiên bản đã thay đổi. Đang đồng bộ lại…"), "error");
        if (state.selectedProjectId === pending.projectId) {
          loadProject(pending.projectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
        }
        return;
      }
      setSingleVoiceBusy(false);
      setSingleVoiceError((err && err.message) || t("Không thể áp dụng một giọng cho cả cuốn."));
    }
  }

  // ------------------------------------------------------------------
  // Grouped OmniVoice Local Voice Library & Add-Voice Dialog
  // ------------------------------------------------------------------

  const OMNI_VOICE_EMOTIONS = [
    { key: "neutral", get label() { return t("Trung tính"); } },
    { key: "happy", get label() { return t("Vui"); } },
    { key: "sad", get label() { return t("Buồn"); } },
    { key: "angry", get label() { return t("Giận"); } },
  ];

  function getSettingsDraftTtsEngine() {
    const raw = state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "";
    return normalizeTtsEngine(raw) || "vieneu";
  }

  function isSettingsOmniVoiceSelected() {
    return getSettingsDraftTtsEngine() === "omnivoice";
  }

  function getTtsEngineDisplayName(engine) {
    const norm = normalizeTtsEngine(engine);
    return TTS_ENGINE_LABELS[norm] || norm || engine || "";
  }

  function isOmniBatchBusy() {
    return Boolean(window.StoryOmniBatch && typeof window.StoryOmniBatch.isBusy === "function" && window.StoryOmniBatch.isBusy());
  }

  function renderSidebarOmniAddVoice(voicesData = state.voicesData) {
    if (!els.sidebarOmniAddVoiceWrap) return;
    const show = Boolean(state.projectDetail) && resolveActiveVoiceEngine(voicesData) === "omnivoice";
    els.sidebarOmniAddVoiceWrap.hidden = !show;
    if (els.sidebarOmniAddVoiceBtn) {
      setButtonDisabled(els.sidebarOmniAddVoiceBtn, !show || Boolean(state.omniAddVoiceBusy || isOmniBatchBusy()));
    }
  }

  // ------------------------------------------------------------------
  // Common Lightweight Settings Voice Catalog & Preview Controller
  // ------------------------------------------------------------------

  function getVoiceCatalogEntry(engine) {
    const norm = normalizeTtsEngine(engine) || "vieneu";
    if (!state.settingsVoiceCatalog[norm]) {
      state.settingsVoiceCatalog[norm] = {
        engine: norm,
        status: "idle",
        voices: [],
        count: null,
        error: "",
        seq: 0,
        mutationSeq: 0,
      };
    }
    return state.settingsVoiceCatalog[norm];
  }

  function normalizePublicVoiceList(rawVoices) {
    const out = [];
    const seen = new Set();
    if (!Array.isArray(rawVoices)) return out;
    for (const item of rawVoices) {
      if (!item || typeof item !== "object") continue;
      const id = String(item.id || "").trim();
      if (!id || seen.has(id)) continue;
      seen.add(id);
      const label = String(item.label || "").trim() || id;
      const language = String(item.language || "").trim();
      const entry = { id, label, language };
      if (typeof item.commercial_eligible === "boolean") {
        entry.commercial_eligible = item.commercial_eligible;
      }
      if (typeof item.rights_status === "string" && item.rights_status.trim()) {
        entry.rights_status = item.rights_status.trim();
      }
      out.push(entry);
    }
    return out;
  }

  function reconcileSelectedVoiceForEngine(engine) {
    const norm = normalizeTtsEngine(engine) || "vieneu";
    const entry = getVoiceCatalogEntry(norm);
    const voices = Array.isArray(entry.voices) ? entry.voices : [];
    const current = state.settingsVoiceSelectedByEngine[norm] || "";
    if (current && voices.some((v) => v && v.id === current)) {
      return current;
    }
    const nextId = voices.length > 0 ? voices[0].id : "";
    state.settingsVoiceSelectedByEngine[norm] = nextId;
    return nextId;
  }

  function getSelectedSettingsVoiceId(engine = getSettingsDraftTtsEngine()) {
    return reconcileSelectedVoiceForEngine(engine);
  }

  function getSelectedSettingsVoice(engine = getSettingsDraftTtsEngine()) {
    const norm = normalizeTtsEngine(engine) || "vieneu";
    const entry = getVoiceCatalogEntry(norm);
    const selectedId = reconcileSelectedVoiceForEngine(norm);
    if (!selectedId) return null;
    return entry.voices.find((v) => v && v.id === selectedId) || null;
  }

  function applyVoiceCatalogPayload(engine, payload, { expectedSeq = null, expectedMutationSeq = null } = {}) {
    const norm = normalizeTtsEngine(engine || (payload && payload.engine) || "") || "vieneu";
    const entry = getVoiceCatalogEntry(norm);
    if (expectedSeq !== null && entry.seq !== expectedSeq) return entry;
    if (expectedMutationSeq !== null && entry.mutationSeq !== expectedMutationSeq) return entry;

    const voices = normalizePublicVoiceList(payload && payload.voices);
    const count = payload && Number.isInteger(payload.count) && payload.count >= voices.length
      ? payload.count
      : voices.length;
    entry.status = "ready";
    entry.voices = voices;
    entry.count = count;
    entry.error = "";
    reconcileSelectedVoiceForEngine(norm);
    if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function upsertVoiceInCatalog(engine, createdVoice, serverCount = null, { select = false } = {}) {
    const norm = normalizeTtsEngine(engine) || "omnivoice";
    const entry = getVoiceCatalogEntry(norm);
    entry.mutationSeq += 1;
    entry.seq += 1;

    const createdId = createdVoice && createdVoice.id ? String(createdVoice.id).trim() : "";
    const createdLabel = (createdVoice && createdVoice.label ? String(createdVoice.label).trim() : "") || createdId;
    const createdLang = (createdVoice && createdVoice.language ? String(createdVoice.language).trim() : "") || "";

    const existingList = Array.isArray(entry.voices) ? entry.voices.slice() : [];
    let replacedExisting = false;
    const nextVoices = [];
    for (const item of existingList) {
      if (!item || !item.id) continue;
      if (createdId && item.id === createdId) {
        if (!replacedExisting) {
          nextVoices.push({
            id: createdId,
            label: createdLabel,
            language: createdLang || item.language || "",
          });
          replacedExisting = true;
        }
      } else {
        nextVoices.push(item);
      }
    }
    if (createdId && !replacedExisting) {
      nextVoices.push({
        id: createdId,
        label: createdLabel,
        language: createdLang,
      });
    }
    entry.status = "ready";
    entry.voices = nextVoices;
    if (Number.isInteger(serverCount)) {
      entry.count = serverCount;
    } else if (Number.isInteger(entry.count)) {
      entry.count = Math.max(nextVoices.length, entry.count + (createdId && !replacedExisting ? 1 : 0));
    } else {
      entry.count = nextVoices.length;
    }
    entry.error = "";

    if (createdId && (select || !state.settingsVoiceSelectedByEngine[norm])) {
      state.settingsVoiceSelectedByEngine[norm] = createdId;
    } else {
      reconcileSelectedVoiceForEngine(norm);
    }

    if (entry.count > nextVoices.length) {
      // An upload can finish before the initial list arrives. Keep the new row
      // visible while fetching the other speakers from the same library.
      ensureVoiceCatalogLoaded(norm, { force: true, background: true });
    }
    if (!isOmniBatchBusy() && isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function removeVoiceFromCatalog(engine, voiceId, serverCount = null) {
    const norm = normalizeTtsEngine(engine) || "omnivoice";
    const entry = getVoiceCatalogEntry(norm);
    entry.mutationSeq += 1;
    entry.seq += 1;

    const targetId = String(voiceId || "").trim();
    const nextVoices = Array.isArray(entry.voices)
      ? entry.voices.filter((v) => v && v.id !== targetId)
      : [];
    entry.status = "ready";
    entry.voices = nextVoices;
    if (Number.isInteger(serverCount)) {
      entry.count = Math.max(0, serverCount);
    } else {
      entry.count = nextVoices.length;
    }
    entry.error = "";

    if (norm === "omnivoice" && targetId) {
      invalidateOmniVoiceDetail(targetId);
    }
    reconcileSelectedVoiceForEngine(norm);

    if (entry.count > nextVoices.length) {
      ensureVoiceCatalogLoaded(norm, { force: true, background: true });
    }
    if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function extractSavedTtsEngineFromKnownState() {
    if (state.settingsSavedTtsEngine) {
      return normalizeTtsEngine(state.settingsSavedTtsEngine);
    }
    if (state.settingsData && state.settingsData.tts && state.settingsData.tts.engine) {
      const eng = normalizeTtsEngine(state.settingsData.tts.engine);
      if (eng) return eng;
    }
    if (state.status) {
      const direct = normalizeTtsEngine(
        state.status.tts_engine ||
        (state.status.tts && state.status.tts.engine) ||
        (state.status.readiness && state.status.readiness.tts_engine) ||
        "",
      );
      if (direct) return direct;
    }
    if (state.voicesData && state.voicesData.engine) {
      const eng = normalizeTtsEngine(state.voicesData.engine);
      if (eng) return eng;
    }
    return "";
  }

  function ensureVoiceCatalogLoaded(engine = "", { force = false, background = false } = {}) {
    if (typeof fetch !== "function") return Promise.resolve(null);
    const norm = normalizeTtsEngine(engine);

    // Boot preload without explicit engine: asks server for saved active engine's catalog once.
    if (!norm) {
      const known = extractSavedTtsEngineFromKnownState();
      if (known) {
        return ensureVoiceCatalogLoaded(known, { force, background });
      }
      if (!force && state.settingsVoiceCatalogInFlight._default) {
        return state.settingsVoiceCatalogInFlight._default;
      }
      const p = apiRequest("/api/tts/voices")
        .then((payload) => {
          const resolved = normalizeTtsEngine(payload && payload.engine) || "vieneu";
          state.settingsSavedTtsEngine = resolved;
          const entry = getVoiceCatalogEntry(resolved);
          if (entry.mutationSeq === 0 && (force || entry.status !== "ready")) {
            return applyVoiceCatalogPayload(resolved, payload);
          }
          return entry;
        })
        .catch(() => null)
        .finally(() => {
          if (state.settingsVoiceCatalogInFlight._default === p) {
            state.settingsVoiceCatalogInFlight._default = null;
          }
        });
      state.settingsVoiceCatalogInFlight._default = p;
      return p;
    }

    const entry = getVoiceCatalogEntry(norm);
    if (!force && entry.status === "ready") {
      if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
        renderSettingsVoiceLibrary();
      }
      return Promise.resolve(entry);
    }
    if (!force && state.settingsVoiceCatalogInFlight[norm]) {
      return state.settingsVoiceCatalogInFlight[norm];
    }

    // If an untargeted boot preload is in flight, join it first to avoid a duplicate GET for the same engine.
    if (!force && state.settingsVoiceCatalogInFlight._default) {
      const waitDefault = state.settingsVoiceCatalogInFlight._default.then(() => {
        const refreshed = getVoiceCatalogEntry(norm);
        if (refreshed.status === "ready") {
          if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
            renderSettingsVoiceLibrary();
          }
          return refreshed;
        }
        return ensureVoiceCatalogLoaded(norm, { force: false, background });
      });
      return waitDefault;
    }

    const reqSeq = ++entry.seq;
    const snapMutation = entry.mutationSeq;
    if (entry.status !== "ready") {
      entry.status = "loading";
      entry.error = "";
      if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
        renderSettingsVoiceLibrary();
      }
    }

    const promise = apiRequest(`/api/tts/voices?engine=${encodeURIComponent(norm)}`)
      .then((payload) => {
        if (reqSeq !== entry.seq || snapMutation !== entry.mutationSeq) return null;
        return applyVoiceCatalogPayload(norm, payload, {
          expectedSeq: reqSeq,
          expectedMutationSeq: snapMutation,
        });
      })
      .catch((err) => {
        if (reqSeq !== entry.seq || snapMutation !== entry.mutationSeq) return null;
        if (entry.status !== "ready" || !background) {
          entry.status = "error";
          entry.error = (err && err.message) ? String(err.message) : "";
        }
        if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
          renderSettingsVoiceLibrary();
        }
        return null;
      })
      .finally(() => {
        if (state.settingsVoiceCatalogInFlight[norm] === promise) {
          state.settingsVoiceCatalogInFlight[norm] = null;
        }
      });

    state.settingsVoiceCatalogInFlight[norm] = promise;
    return promise;
  }

  function preloadSavedEngineVoiceCatalog(knownEngine = "") {
    const target = normalizeTtsEngine(knownEngine) || extractSavedTtsEngineFromKnownState();
    return ensureVoiceCatalogLoaded(target, { force: false, background: true });
  }

  function pauseMainProjectPlayerForPreview() {
    if (typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore media pause errors; never alter main player src or position.
      }
    }
    const pvApi = typeof window !== "undefined" ? window.StudioPhaseVoices : null;
    if (pvApi && typeof pvApi.stop === "function") {
      try {
        pvApi.stop();
      } catch (_err) {
        // Ignore Phase 3 preview stop errors.
      }
    }
  }

  function bindSettingsPreviewMainAudioGuard() {
    const preview = state.settingsVoicePreview;
    if (preview.mainAudioBound || typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (!mainAudio || typeof mainAudio.addEventListener !== "function") return;
    mainAudio.addEventListener("play", () => {
      if (preview.status !== "idle" || preview.audioEl) {
        stopSettingsVoicePreview({ clearError: false });
      }
    });
    preview.mainAudioBound = true;
  }

  function releaseSettingsPreviewAudio() {
    const preview = state.settingsVoicePreview;
    if (preview.audioEl) {
      const audio = preview.audioEl;
      preview.audioEl = null;
      try {
        audio.onended = null;
        audio.onerror = null;
        if (typeof audio.pause === "function") audio.pause();
      } catch (_err) {
        // Ignore pause errors.
      }
      try {
        if (typeof audio.removeAttribute === "function") {
          audio.removeAttribute("src");
        } else {
          audio.src = "";
        }
        if (typeof audio.load === "function") audio.load();
      } catch (_err) {
        // Ignore media reset errors.
      }
      try {
        if (typeof audio.remove === "function") {
          audio.remove();
        } else if (audio.parentNode && typeof audio.parentNode.removeChild === "function") {
          audio.parentNode.removeChild(audio);
        }
      } catch (_err) {
        // Ignore DOM detach errors.
      }
    }
    if (els.settingsVoicePreviewAudioSlot) {
      els.settingsVoicePreviewAudioSlot.textContent = "";
    }
    if (els.settingsVoicePreviewPlayer) {
      els.settingsVoicePreviewPlayer.hidden = true;
    }
  }

  function stopSettingsVoicePreview({ clearError = false } = {}) {
    const preview = state.settingsVoicePreview;
    preview.reqSeq += 1;
    if (preview.abort) {
      try {
        preview.abort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      preview.abort = null;
    }
    releaseSettingsPreviewAudio();
    preview.status = "idle";
    preview.source = "";
    preview.audioUrl = "";
    preview.engine = "";
    preview.voiceId = "";
    preview.voiceLabel = "";
    if (clearError) {
      preview.error = null;
    }
    renderSettingsVoicePreviewControls();
  }

  function renderSettingsVoicePreviewControls() {
    const engine = getSettingsDraftTtsEngine();
    const entry = getVoiceCatalogEntry(engine);
    const selectedVoice = getSelectedSettingsVoice(engine);
    const preview = state.settingsVoicePreview;
    const isCurrentContext = Boolean(
      selectedVoice &&
      preview.engine === engine &&
      preview.voiceId === selectedVoice.id,
    );
    const isLoading = isCurrentContext && preview.status === "loading";
    const isPlaying = isCurrentContext && preview.status === "playing";
    const isReady = isCurrentContext && preview.status === "ready" && Boolean(preview.audioEl);
    const hasError = isCurrentContext && preview.status === "error" && Boolean(preview.error);

    if (els.settingsVoicePreviewBtn) {
      const canClick = Boolean(
        entry.status === "ready" &&
        selectedVoice &&
        !state.settingsBusy &&
        !isLoading,
      );
      setButtonDisabled(els.settingsVoicePreviewBtn, !canClick);
      els.settingsVoicePreviewBtn.setAttribute("aria-busy", isLoading ? "true" : "false");
      const voiceName = selectedVoice ? (selectedVoice.label || selectedVoice.id) : "";
      if (isLoading) {
        els.settingsVoicePreviewBtn.textContent = t("Đang chuẩn bị…");
        els.settingsVoicePreviewBtn.setAttribute("aria-label", t("Đang tạo mẫu nghe thử cho giọng {name}…", { name: voiceName }));
      } else if (isPlaying) {
        els.settingsVoicePreviewBtn.textContent = t("Dừng nghe thử");
        els.settingsVoicePreviewBtn.setAttribute("aria-label", t("Dừng nghe thử giọng {name}", { name: voiceName }));
      } else if (hasError) {
        els.settingsVoicePreviewBtn.textContent = t("Thử lại nghe thử");
        els.settingsVoicePreviewBtn.setAttribute("aria-label", t("Thử lại nghe thử giọng {name}", { name: voiceName }));
      } else {
        els.settingsVoicePreviewBtn.textContent = t("Nghe thử");
        els.settingsVoicePreviewBtn.setAttribute(
          "aria-label",
          voiceName ? t("Nghe thử giọng {name}", { name: voiceName }) : t("Nghe thử"),
        );
      }
    }

    if (els.settingsVoicePreviewPlayer) {
      const showPlayer = Boolean((isPlaying || isReady) && preview.audioEl);
      els.settingsVoicePreviewPlayer.hidden = !showPlayer;
      if (showPlayer) {
        const displayName = preview.voiceLabel || (selectedVoice && selectedVoice.label) || preview.voiceId;
        if (els.settingsVoicePreviewNow) {
          if (isPlaying) {
            if (preview.source === "catalog_preview") {
              els.settingsVoicePreviewNow.textContent = t("Đang phát mẫu giọng: {name} (mẫu cục bộ)", { name: displayName });
            } else if (preview.source === "synthesized") {
              els.settingsVoicePreviewNow.textContent = t("Đang phát mẫu giọng: {name} (tổng hợp cục bộ)", { name: displayName });
            } else {
              els.settingsVoicePreviewNow.textContent = t("Đang phát mẫu giọng: {name}", { name: displayName });
            }
          } else {
            els.settingsVoicePreviewNow.textContent = t("Mẫu nghe thử đã sẵn sàng: {name}", { name: displayName });
          }
        }
        if (els.settingsVoicePreviewStopBtn) {
          els.settingsVoicePreviewStopBtn.textContent = t("Dừng");
        }
        if (preview.audioEl && typeof preview.audioEl.setAttribute === "function") {
          preview.audioEl.setAttribute("aria-label", t("Trình phát mẫu nghe thử giọng {name}", { name: displayName }));
        }
      }
    }

    if (els.settingsVoicePreviewFeedback) {
      if (isLoading) {
        const voiceName = selectedVoice ? (selectedVoice.label || selectedVoice.id) : "";
        setInlineFeedback(els.settingsVoicePreviewFeedback, "", "info", {
          i18nKey: "Đang tạo mẫu nghe thử cho giọng {name}…",
          i18nParams: { name: voiceName },
        });
      } else if (preview.error && isCurrentContext) {
        if (preview.error.key) {
          setInlineFeedback(els.settingsVoicePreviewFeedback, "", "error", {
            i18nKey: preview.error.key,
            i18nParams: preview.error.params || null,
          });
        } else {
          setInlineFeedback(els.settingsVoicePreviewFeedback, preview.error.raw || t("Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại."), "error");
        }
        els.settingsVoicePreviewFeedback.setAttribute("role", "alert");
      } else {
        setInlineFeedback(els.settingsVoicePreviewFeedback, "");
        els.settingsVoicePreviewFeedback.setAttribute("role", "status");
      }
    }
  }

  function selectSettingsVoice(engine, voiceId, { focusRow = false } = {}) {
    const norm = normalizeTtsEngine(engine) || getSettingsDraftTtsEngine();
    const prevId = state.settingsVoiceSelectedByEngine[norm] || "";
    state.settingsVoiceSelectedByEngine[norm] = voiceId || "";
    const preview = state.settingsVoicePreview;
    if (
      (preview.status !== "idle" || preview.audioEl || preview.error) &&
      (preview.engine !== norm || preview.voiceId !== voiceId)
    ) {
      stopSettingsVoicePreview({ clearError: true });
    }
    if (prevId !== voiceId || focusRow) {
      renderSettingsVoiceLibrary();
      if (focusRow && els.settingsVoiceLibraryList) {
        const rows = els.settingsVoiceLibraryList.querySelectorAll(".settings-voice-item");
        for (const row of rows) {
          if (row.dataset && row.dataset.voiceId === voiceId) {
            safeFocus(row);
            if (typeof row.scrollIntoView === "function") {
              try {
                row.scrollIntoView({ block: "nearest" });
              } catch (_err) {
                row.scrollIntoView();
              }
            }
            break;
          }
        }
      }
    }
  }

  async function handleSettingsVoicePreviewClick() {
    const engine = getSettingsDraftTtsEngine();
    const selectedVoice = getSelectedSettingsVoice(engine);
    const preview = state.settingsVoicePreview;

    if (!selectedVoice) {
      preview.engine = engine;
      preview.voiceId = "";
      preview.status = "error";
      preview.error = { key: "Hãy chọn một giọng đọc trong danh sách trước khi nghe thử." };
      renderSettingsVoicePreviewControls();
      return;
    }

    // Guard against duplicate clicks while a request for the same voice is pending.
    if (preview.status === "loading" && preview.engine === engine && preview.voiceId === selectedVoice.id) {
      return;
    }

    // Clicking while playing toggles Stop cleanly.
    if (preview.status === "playing" && preview.engine === engine && preview.voiceId === selectedVoice.id) {
      stopSettingsVoicePreview({ clearError: true });
      return;
    }

    stopSettingsVoicePreview({ clearError: true });

    const reqSeq = ++preview.reqSeq;
    const snapEngine = engine;
    const snapVoiceId = selectedVoice.id;
    const snapVoiceLabel = selectedVoice.label || selectedVoice.id;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    preview.abort = ctrl;
    preview.engine = snapEngine;
    preview.voiceId = snapVoiceId;
    preview.voiceLabel = snapVoiceLabel;
    preview.status = "loading";
    preview.source = "";
    preview.audioUrl = "";
    preview.error = null;
    renderSettingsVoicePreviewControls();

    const isStale = () => (
      reqSeq !== preview.reqSeq ||
      !isSettingsPageVisible() ||
      state.settingsTab !== "tts" ||
      getSettingsDraftTtsEngine() !== snapEngine ||
      getSelectedSettingsVoiceId(snapEngine) !== snapVoiceId
    );

    let payload = null;
    try {
      payload = await apiRequest("/api/tts/voices/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ engine: snapEngine, voice_id: snapVoiceId }),
        signal: ctrl ? ctrl.signal : undefined,
      });
    } catch (err) {
      if (isStale()) return;
      preview.abort = null;
      if (err && err.name === "AbortError") return;
      preview.status = "error";
      preview.error = err && err.message
        ? { raw: String(err.message) }
        : { key: "Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại." };
      renderSettingsVoicePreviewControls();
      return;
    }

    if (isStale()) return;
    preview.abort = null;

    const audioUrl = payload && typeof payload.audio_url === "string" ? payload.audio_url.trim() : "";
    if (!audioUrl || !audioUrl.startsWith("/api/tts/voices/preview/")) {
      preview.status = "error";
      preview.error = { key: "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ." };
      renderSettingsVoicePreviewControls();
      return;
    }

    if (typeof document === "undefined" || typeof document.createElement !== "function" || !els.settingsVoicePreviewAudioSlot) {
      preview.status = "error";
      preview.error = { key: "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ." };
      renderSettingsVoicePreviewControls();
      return;
    }

    pauseMainProjectPlayerForPreview();
    bindSettingsPreviewMainAudioGuard();
    releaseSettingsPreviewAudio();

    const displayLabel = (payload && payload.voice_label ? String(payload.voice_label).trim() : "") || snapVoiceLabel;
    const audio = document.createElement("audio");
    audio.id = "settings-voice-preview-audio";
    audio.className = "settings-voice-preview-audio";
    audio.controls = true;
    audio.setAttribute("aria-label", t("Trình phát mẫu nghe thử giọng {name}", { name: displayLabel }));

    audio.onended = () => {
      if (reqSeq !== preview.reqSeq) return;
      preview.status = "ready";
      renderSettingsVoicePreviewControls();
    };
    audio.onerror = () => {
      if (reqSeq !== preview.reqSeq) return;
      releaseSettingsPreviewAudio();
      preview.status = "error";
      preview.error = { key: "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại." };
      renderSettingsVoicePreviewControls();
    };
    audio.onplay = () => {
      if (reqSeq !== preview.reqSeq) return;
      pauseMainProjectPlayerForPreview();
      preview.status = "playing";
      preview.error = null;
      renderSettingsVoicePreviewControls();
    };
    audio.onpause = () => {
      if (reqSeq !== preview.reqSeq) return;
      if (!audio.ended && preview.status === "playing") {
        preview.status = "ready";
        renderSettingsVoicePreviewControls();
      }
    };

    audio.src = audioUrl;
    els.settingsVoicePreviewAudioSlot.textContent = "";
    els.settingsVoicePreviewAudioSlot.appendChild(audio);

    preview.audioEl = audio;
    preview.audioUrl = audioUrl;
    preview.source = (payload && typeof payload.source === "string") ? payload.source : "";
    preview.voiceLabel = displayLabel;
    preview.status = "playing";
    preview.error = null;
    renderSettingsVoicePreviewControls();

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (reqSeq !== preview.reqSeq) return;
      if (err && err.name === "AbortError") return;
      // Keep the ready <audio controls> mounted so the user can still press Play manually.
      preview.status = "ready";
      preview.error = {
        key: "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Dùng trình phát bên dưới hoặc bấm Thử lại.",
      };
      renderSettingsVoicePreviewControls();
    }
  }

  function renderSettingsVoiceLibrary() {
    const engine = getSettingsDraftTtsEngine();
    const engineLabel = getTtsEngineDisplayName(engine);
    const entry = getVoiceCatalogEntry(engine);
    const isOmni = engine === "omnivoice";
    const readyCount = entry.status === "ready" && Number.isInteger(entry.count) ? entry.count : null;

    if (els.settingsVoiceLibraryHeading) {
      els.settingsVoiceLibraryHeading.textContent = t("Thư viện giọng đọc — {engine}", { engine: engineLabel });
    }

    if (els.settingsVoiceLibraryCount) {
      els.settingsVoiceLibraryCount.hidden = readyCount === null;
      els.settingsVoiceLibraryCount.textContent = readyCount === null ? "" : t("{count} giọng", { count: readyCount });
    }
    if (els.settingsOmniVoicesBlock) els.settingsOmniVoicesBlock.hidden = !isOmni;
    const omniLibraryBusy = Boolean(state.settingsBusy || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || isOmniBatchBusy());
    if (els.settingsOmniAddVoiceBtn) {
      setButtonDisabled(els.settingsOmniAddVoiceBtn, omniLibraryBusy);
    }
    if (els.settingsOmniBatchVoiceBtn) {
      setButtonDisabled(els.settingsOmniBatchVoiceBtn, omniLibraryBusy);
    }

    if (els.settingsVoiceLibrarySummary) {
      if (entry.status === "loading" || entry.status === "idle") {
        els.settingsVoiceLibrarySummary.textContent = t("Đang nạp danh sách giọng đọc {engine}…", { engine: engineLabel });
      } else if (entry.status === "error") {
        els.settingsVoiceLibrarySummary.textContent = t(
          "Chưa tải được danh sách giọng đọc {engine} (máy chủ cục bộ đang ngoại tuyến hoặc gặp lỗi).",
          { engine: engineLabel },
        );
      } else if (readyCount !== null && readyCount > 0) {
        els.settingsVoiceLibrarySummary.textContent = isOmni
          ? t("Chọn giọng đọc để xem chi tiết, nghe thử, sửa hoặc xóa.")
          : t("Chọn giọng đọc trong danh sách rồi bấm Nghe thử.");
      } else if (isOmni) {
        els.settingsVoiceLibrarySummary.textContent = t(
          "Tạo giọng cục bộ với 1–8 tệp Trung tính; Vui, Buồn, Giận là tùy chọn.",
        );
      } else {
        els.settingsVoiceLibrarySummary.textContent = t("Chưa có giọng đọc nào cho {engine}.", { engine: engineLabel });
      }
    }

    const voices = entry.status === "ready" && Array.isArray(entry.voices) ? entry.voices : [];
    const selectedId = voices.length > 0 ? reconcileSelectedVoiceForEngine(engine) : "";

    if (els.settingsVoiceLibraryList && els.settingsVoiceLibraryState) {
      if (voices.length > 0) {
        els.settingsVoiceLibraryState.hidden = true;
        els.settingsVoiceLibraryState.className = "settings-voice-library-state";
        els.settingsVoiceLibraryState.textContent = "";
        els.settingsVoiceLibraryList.hidden = false;
        els.settingsVoiceLibraryList.setAttribute(
          "aria-label",
          t("Danh sách giọng đọc {engine}", { engine: engineLabel }),
        );

        const nextSig = `${engine}::${voices.map((v) => `${v.id}\u001f${v.label || ""}\u001f${v.language || ""}`).join("\u001e")}`;
        if (nextSig !== state.settingsVoiceListSig) {
          state.settingsVoiceListSig = nextSig;
          els.settingsVoiceLibraryList.textContent = "";
          const frag = document.createDocumentFragment();
          for (const voice of voices) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "settings-voice-item";
            btn.setAttribute("role", "option");
            btn.dataset.voiceId = voice.id;

            const nameSpan = document.createElement("span");
            nameSpan.className = "settings-voice-item-name";
            nameSpan.textContent = voice.label || voice.id;
            btn.appendChild(nameSpan);

            if (voice.language) {
              const metaSpan = document.createElement("span");
              metaSpan.className = "settings-voice-item-meta";
              const langSpan = document.createElement("span");
              langSpan.className = "settings-voice-item-lang";
              langSpan.textContent = voice.language;
              metaSpan.appendChild(langSpan);
              btn.appendChild(metaSpan);
            }

            btn.addEventListener("click", () => {
              selectSettingsVoice(engine, voice.id);
            });
            frag.appendChild(btn);
          }
          els.settingsVoiceLibraryList.appendChild(frag);
        }

        const rows = els.settingsVoiceLibraryList.querySelectorAll(".settings-voice-item");
        for (const row of rows) {
          const isSelected = Boolean(row.dataset && row.dataset.voiceId === selectedId);
          row.classList.toggle("is-selected", isSelected);
          row.setAttribute("aria-selected", isSelected ? "true" : "false");
          row.tabIndex = isSelected ? 0 : -1;
        }
      } else {
        state.settingsVoiceListSig = "";
        els.settingsVoiceLibraryList.hidden = true;
        els.settingsVoiceLibraryList.textContent = "";
        els.settingsVoiceLibraryState.hidden = false;
        els.settingsVoiceLibraryState.className = entry.status === "error"
          ? "settings-voice-library-state is-error"
          : "settings-voice-library-state";
        els.settingsVoiceLibraryState.textContent = "";

        const msgSpan = document.createElement("span");
        msgSpan.className = "settings-voice-library-state-text";
        if (entry.status === "loading" || entry.status === "idle") {
          msgSpan.textContent = t("Đang nạp danh sách giọng đọc {engine}…", { engine: engineLabel });
        } else if (entry.status === "error") {
          msgSpan.textContent = entry.error
            || t("Chưa tải được danh sách giọng đọc {engine} (máy chủ cục bộ đang ngoại tuyến hoặc gặp lỗi).", { engine: engineLabel });
        } else if (isOmni) {
          msgSpan.textContent = t("Chưa có giọng OmniVoice nào. Bấm «Thêm giọng» để thêm mới.");
        } else {
          msgSpan.textContent = t("Chưa có giọng đọc nào cho {engine}.", { engine: engineLabel });
        }
        els.settingsVoiceLibraryState.appendChild(msgSpan);

        if (entry.status === "error") {
          const retryBtn = document.createElement("button");
          retryBtn.id = "settings-voice-library-retry-btn";
          retryBtn.type = "button";
          retryBtn.className = "settings-voice-retry-btn";
          retryBtn.textContent = t("Thử nạp lại");
          retryBtn.addEventListener("click", () => {
            ensureVoiceCatalogLoaded(engine, { force: true }).catch(() => {});
          });
          els.settingsVoiceLibraryState.appendChild(retryBtn);
        }
      }
    }

    renderSettingsOmniVoiceDetail();
    renderSettingsVoicePreviewControls();
  }

  function renderSettingsOmniVoicesBlock() {
    renderSettingsVoiceLibrary();
  }

  function fetchSettingsOmniVoices({ force = false } = {}) {
    if (!isSettingsOmniVoiceSelected()) return Promise.resolve(null);
    return ensureVoiceCatalogLoaded("omnivoice", { force });
  }

  // ------------------------------------------------------------------
  // OmniVoice Selected Preset Detail Cache & Global Library Panel
  // ------------------------------------------------------------------

  const OMNI_OPTIONAL_EMOTIONS = ["happy", "sad", "angry"];
  const OMNI_MAX_NEUTRAL_SAMPLES = 8;

  function normalizeOmniVoiceDetail(raw) {
    if (!raw || typeof raw !== "object") return null;
    const id = String(raw.id || "").trim();
    if (!id) return null;
    const label = String(raw.label || "").trim() || id;
    const language = String(raw.language || "").trim();
    const revision = raw.revision !== undefined && raw.revision !== null ? String(raw.revision) : "";
    const rawSamples = raw.samples && typeof raw.samples === "object" ? raw.samples : {};
    const toCount = (val) => {
      const n = Number(val);
      return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
    };
    const samples = {
      neutral: toCount(rawSamples.neutral),
      happy: toCount(rawSamples.happy),
      sad: toCount(rawSamples.sad),
      angry: toCount(rawSamples.angry),
    };
    const rawPrimary = Number(raw.primary_neutral);
    const primaryNeutral = Number.isInteger(rawPrimary) && rawPrimary >= 1 && rawPrimary <= Math.max(1, samples.neutral)
      ? rawPrimary
      : 1;
    return {
      id,
      label,
      language,
      revision,
      samples,
      primaryNeutral,
      editable: raw.editable !== false,
      deletable: raw.deletable !== false,
    };
  }

  function getOmniVoiceDetailEntry(voiceId) {
    const id = String(voiceId || "").trim();
    if (!id) return null;
    if (!state.omniVoiceDetails[id]) {
      state.omniVoiceDetails[id] = {
        id,
        status: "idle",
        detail: null,
        error: "",
        statusCode: 0,
        seq: 0,
      };
    }
    return state.omniVoiceDetails[id];
  }

  function invalidateOmniVoiceDetail(voiceId = null) {
    if (voiceId) {
      const id = String(voiceId).trim();
      if (state.omniVoiceDetails[id]) {
        state.omniVoiceDetails[id].seq += 1;
        delete state.omniVoiceDetails[id];
      }
      if (state.omniVoiceDetailInFlight[id]) {
        delete state.omniVoiceDetailInFlight[id];
      }
      return;
    }
    for (const id of Object.keys(state.omniVoiceDetails)) {
      if (state.omniVoiceDetails[id]) state.omniVoiceDetails[id].seq += 1;
    }
    state.omniVoiceDetails = {};
    state.omniVoiceDetailInFlight = {};
  }

  function setOmniVoiceDetailReady(rawDetail) {
    const detail = normalizeOmniVoiceDetail(rawDetail);
    if (!detail) return null;
    const entry = getOmniVoiceDetailEntry(detail.id);
    entry.seq += 1;
    entry.status = "ready";
    entry.detail = detail;
    entry.error = "";
    entry.statusCode = 200;
    if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
      renderSettingsOmniVoiceDetail();
    }
    return detail;
  }

  function ensureOmniVoiceDetailLoaded(voiceId, { force = false } = {}) {
    const id = String(voiceId || "").trim();
    if (!id || typeof fetch !== "function") return Promise.resolve(null);
    const entry = getOmniVoiceDetailEntry(id);
    if (!force && entry.status === "ready" && entry.detail) {
      return Promise.resolve(entry.detail);
    }
    if (!force && state.omniVoiceDetailInFlight[id]) {
      return state.omniVoiceDetailInFlight[id];
    }

    const reqSeq = ++entry.seq;
    if (entry.status !== "ready" || force) {
      entry.status = "loading";
      entry.error = "";
      entry.statusCode = 0;
      if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
        renderSettingsOmniVoiceDetail();
      }
    }

    const promise = apiRequest(`/api/tts/omnivoice/voices/${encodeURIComponent(id)}`)
      .then((payload) => {
        const cur = state.omniVoiceDetails[id];
        if (!cur || cur !== entry || reqSeq !== entry.seq) return null;
        const raw = payload && payload.voice && typeof payload.voice === "object" ? payload.voice : payload;
        const detail = normalizeOmniVoiceDetail(raw);
        if (!detail) {
          entry.status = "error";
          entry.error = "";
          entry.statusCode = 0;
          if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
            renderSettingsOmniVoiceDetail();
          }
          return null;
        }
        entry.status = "ready";
        entry.detail = detail;
        entry.error = "";
        entry.statusCode = 200;

        // Keep list label synced if detail returned an updated label.
        const catalogEntry = getVoiceCatalogEntry("omnivoice");
        const existingRow = Array.isArray(catalogEntry.voices)
          ? catalogEntry.voices.find((v) => v && v.id === detail.id)
          : null;
        if (existingRow && (existingRow.label !== detail.label || (detail.language && existingRow.language !== detail.language))) {
          existingRow.label = detail.label;
          if (detail.language) existingRow.language = detail.language;
          if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
            renderSettingsVoiceLibrary();
          }
        } else if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
          renderSettingsOmniVoiceDetail();
        }
        return detail;
      })
      .catch((err) => {
        const cur = state.omniVoiceDetails[id];
        if (!cur || cur !== entry || reqSeq !== entry.seq) return null;
        entry.status = "error";
        entry.error = (err && err.message) ? String(err.message) : "";
        entry.statusCode = (err && Number.isInteger(err.status)) ? err.status : 0;
        if (isSettingsPageVisible() && getSettingsDraftTtsEngine() === "omnivoice") {
          renderSettingsOmniVoiceDetail();
        }
        return null;
      })
      .finally(() => {
        if (state.omniVoiceDetailInFlight[id] === promise) {
          delete state.omniVoiceDetailInFlight[id];
        }
      });

    state.omniVoiceDetailInFlight[id] = promise;
    return promise;
  }

  function refreshConflictingOmniVoice(voiceId, error) {
    if (error?.code !== "stale_revision" && error?.status !== 404) return null;
    invalidateOmniVoiceDetail(voiceId);
    ensureVoiceCatalogLoaded("omnivoice", { force: true, background: true });
    return error.code === "stale_revision" ? ensureOmniVoiceDetailLoaded(voiceId) : null;
  }

  function formatOmniSamplesSummaryText(samples) {
    if (!samples || typeof samples !== "object") return "";
    const parts = [];
    for (const item of OMNI_VOICE_EMOTIONS) {
      const count = Number(samples[item.key] || 0);
      if (count > 0) {
        parts.push(t("{emotion}: {count} mẫu", { emotion: item.label, count }));
      } else if (item.key === "neutral") {
        parts.push(t("{emotion}: Chưa có", { emotion: item.label }));
      }
    }
    return parts.join(" · ");
  }

  function renderSettingsOmniVoiceDetail() {
    if (!els.settingsOmniVoiceDetail) return;
    const engine = getSettingsDraftTtsEngine();
    const entry = getVoiceCatalogEntry(engine);
    const selectedVoice = engine === "omnivoice" && entry.status === "ready"
      ? getSelectedSettingsVoice("omnivoice")
      : null;

    if (!selectedVoice) {
      els.settingsOmniVoiceDetail.hidden = true;
      return;
    }

    els.settingsOmniVoiceDetail.hidden = false;
    const detailEntry = getOmniVoiceDetailEntry(selectedVoice.id);
    const detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    const displayLabel = (detail && detail.label) || selectedVoice.label || selectedVoice.id;
    const displayLang = (detail && detail.language) || selectedVoice.language || "";

    if (els.settingsOmniDetailHeading) {
      els.settingsOmniDetailHeading.textContent = displayLabel;
    }
    if (els.settingsOmniDetailLang) {
      els.settingsOmniDetailLang.hidden = !displayLang;
      els.settingsOmniDetailLang.textContent = displayLang;
    }

    const mutationsBusy = Boolean(state.settingsBusy || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || isOmniBatchBusy());
    const hasRevision = Boolean(detail && detail.revision);
    const canEdit = Boolean(detail && hasRevision && detail.editable !== false && !mutationsBusy);
    const canDelete = Boolean(detail && hasRevision && detail.deletable !== false && !mutationsBusy);

    if (els.settingsOmniEditVoiceBtn) {
      setButtonDisabled(els.settingsOmniEditVoiceBtn, !canEdit);
      els.settingsOmniEditVoiceBtn.textContent = t("Sửa giọng");
      els.settingsOmniEditVoiceBtn.setAttribute("aria-label", t("Sửa giọng {name}", { name: displayLabel }));
    }
    if (els.settingsOmniDeleteVoiceBtn) {
      setButtonDisabled(els.settingsOmniDeleteVoiceBtn, !canDelete);
      els.settingsOmniDeleteVoiceBtn.textContent = t("Xóa giọng");
      els.settingsOmniDeleteVoiceBtn.setAttribute("aria-label", t("Xóa giọng {name}", { name: displayLabel }));
    }

    if (
      detailEntry &&
      detailEntry.status === "idle" &&
      !isOmniBatchBusy() &&
      isSettingsPageVisible() &&
      state.settingsTab === "tts"
    ) {
      ensureOmniVoiceDetailLoaded(selectedVoice.id).catch(() => {});
    }

    const status = detailEntry ? detailEntry.status : "idle";
    if (els.settingsOmniDetailState) {
      if (status === "loading" || status === "idle") {
        els.settingsOmniDetailState.hidden = false;
        els.settingsOmniDetailState.className = "settings-omni-detail-state";
        els.settingsOmniDetailState.textContent = t("Đang tải chi tiết giọng mẫu…");
      } else if (status === "error") {
        els.settingsOmniDetailState.hidden = false;
        els.settingsOmniDetailState.className = "settings-omni-detail-state is-error";
        els.settingsOmniDetailState.textContent = "";
        const msgSpan = document.createElement("span");
        msgSpan.className = "settings-voice-library-state-text";
        msgSpan.textContent = detailEntry.error || t("Không tải được chi tiết giọng mẫu.");
        els.settingsOmniDetailState.appendChild(msgSpan);
        const retryBtn = document.createElement("button");
        retryBtn.id = "settings-omni-detail-retry-btn";
        retryBtn.type = "button";
        retryBtn.className = "settings-voice-retry-btn";
        retryBtn.textContent = t("Thử nạp lại");
        retryBtn.addEventListener("click", () => {
          ensureOmniVoiceDetailLoaded(selectedVoice.id, { force: true }).catch(() => {});
        });
        els.settingsOmniDetailState.appendChild(retryBtn);
      } else if (detail && (!hasRevision || detail.editable === false)) {
        els.settingsOmniDetailState.hidden = false;
        els.settingsOmniDetailState.className = "settings-omni-detail-state";
        els.settingsOmniDetailState.textContent = t("Giọng mẫu này chỉ hỗ trợ nghe thử và chưa thể chỉnh sửa hoặc xóa từ giao diện.");
      } else {
        els.settingsOmniDetailState.hidden = true;
        els.settingsOmniDetailState.className = "settings-omni-detail-state";
        els.settingsOmniDetailState.textContent = "";
      }
    }

    if (els.settingsOmniDetailSamples) {
      if (status === "ready" && detail) {
        els.settingsOmniDetailSamples.hidden = false;
        els.settingsOmniDetailSamples.textContent = "";
        const frag = document.createDocumentFragment();
        for (const item of OMNI_VOICE_EMOTIONS) {
          const count = Number((detail.samples && detail.samples[item.key]) || 0);
          const chip = document.createElement("span");
          chip.className = `settings-omni-sample-chip ${count > 0 ? "is-present" : "is-missing"}`;
          chip.dataset.emotion = item.key;
          chip.dataset.count = String(count);
          chip.textContent = count > 0
            ? t("{emotion}: {count} mẫu", { emotion: item.label, count })
            : t("{emotion}: Chưa có", { emotion: item.label });
          frag.appendChild(chip);
        }
        els.settingsOmniDetailSamples.appendChild(frag);
      } else {
        els.settingsOmniDetailSamples.hidden = true;
        els.settingsOmniDetailSamples.textContent = "";
      }
    }

    if (els.settingsOmniDetailNote) {
      if (status === "ready" && detail) {
        const missingOptional = OMNI_OPTIONAL_EMOTIONS.some(
          (emo) => Number((detail.samples && detail.samples[emo]) || 0) <= 0,
        );
        els.settingsOmniDetailNote.hidden = false;
        els.settingsOmniDetailNote.textContent = missingOptional
          ? t("Mẫu Trung tính đầu tiên là giọng chính; cảm xúc chưa có mẫu sẽ dùng Trung tính.")
          : t("Mẫu Trung tính đầu tiên là giọng chính khi đọc.");
      } else {
        els.settingsOmniDetailNote.hidden = true;
        els.settingsOmniDetailNote.textContent = "";
      }
    }
  }

  function isSupportedOmniAudioFile(file) {
    return Boolean(file && typeof file.name === "string" && /\.(wav|mp3|m4a|flac|ogg)$/i.test(file.name.trim()));
  }

  function formatOmniFileSize(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n < 1024) return `${uiNumber(n)} B`;
    if (n < 1024 * 1024) return `${uiNumber(Math.max(1, Math.round(n / 1024)))} KB`;
    return `${uiNumber(n / (1024 * 1024), { minimumFractionDigits: 1, maximumFractionDigits: 2 })} MB`;
  }

  function getOmniEmotionLabel(emotionKey) {
    const found = OMNI_VOICE_EMOTIONS.find((item) => item.key === emotionKey);
    return found ? found.label : emotionKey;
  }

  function getOmniInputFiles(emotionKey) {
    const input = els.omniVoiceFiles ? els.omniVoiceFiles[emotionKey] : null;
    if (!input || !input.files || !input.files.length) return [];
    const list = [];
    for (let i = 0; i < input.files.length; i += 1) {
      if (input.files[i]) list.push(input.files[i]);
    }
    return list;
  }

  function isOmniEditMode() {
    return state.omniAddVoiceMode === "edit" && Boolean(state.omniAddVoiceEditTarget && state.omniAddVoiceEditTarget.detail);
  }

  function getOmniEditDetail() {
    return isOmniEditMode() ? state.omniAddVoiceEditTarget.detail : null;
  }

  function clearOmniFileInput(emotionKey) {
    const input = els.omniVoiceFiles ? els.omniVoiceFiles[emotionKey] : null;
    if (input) {
      try {
        input.value = "";
      } catch (_err) {
        // Ignore read-only file input stubs.
      }
    }
  }

  function updateOmniPrimaryNeutralControls() {
    const wrap = els.omniVoicePrimaryNeutralWrap;
    const sel = els.omniVoicePrimaryNeutral;
    const hint = els.omniVoicePrimaryNeutralHint;
    if (!wrap || !sel) return;

    const detail = getOmniEditDetail();
    const existingNeutralCount = detail && detail.samples ? Number(detail.samples.neutral || 0) : 0;
    if (!detail || existingNeutralCount <= 1) {
      wrap.hidden = true;
      sel.textContent = "";
      sel.disabled = true;
      if (hint) {
        hint.hidden = true;
        hint.textContent = "";
      }
      return;
    }

    wrap.hidden = false;
    const prevValue = sel.value;
    const fallbackValue = String(detail.primaryNeutral || 1);
    const chosenValue = prevValue && Number(prevValue) >= 1 && Number(prevValue) <= existingNeutralCount
      ? String(prevValue)
      : fallbackValue;

    sel.textContent = "";
    for (let idx = 1; idx <= existingNeutralCount; idx += 1) {
      const opt = document.createElement("option");
      opt.value = String(idx);
      opt.textContent = idx === (detail.primaryNeutral || 1)
        ? t("Mẫu Trung tính #{index} (mẫu chính hiện tại)", { index: idx })
        : t("Mẫu Trung tính #{index}", { index: idx });
      sel.appendChild(opt);
    }
    sel.value = chosenValue;

    const replacingNeutrals = getOmniInputFiles("neutral").length > 0;
    sel.disabled = Boolean(state.omniAddVoiceBusy || replacingNeutrals);
    if (hint) {
      hint.hidden = false;
      hint.textContent = replacingNeutrals
        ? t("Tệp Trung tính mới đầu tiên sẽ làm mẫu chính.")
        : t("Chọn mẫu chính trong {count} mẫu hiện có khi không tải tệp mới.", {
            count: existingNeutralCount,
          });
    }
  }

  function updateOmniExistingSection() {
    const editMode = isOmniEditMode();
    const detail = getOmniEditDetail();

    if (els.omniVoiceExisting && els.omniVoiceExisting.neutral) {
      if (editMode && detail) {
        const neutralCount = Number((detail.samples && detail.samples.neutral) || 0);
        els.omniVoiceExisting.neutral.hidden = false;
        els.omniVoiceExisting.neutral.textContent = t(
          "Hiện có {count} mẫu. Chọn tệp mới (1–8 tệp) sẽ thay các mẫu Trung tính hiện có.",
          { count: Math.max(1, neutralCount) },
        );
      } else {
        els.omniVoiceExisting.neutral.hidden = true;
        els.omniVoiceExisting.neutral.textContent = "";
      }
    }

    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      const row = els.omniVoiceExistingRows ? els.omniVoiceExistingRows[emo] : null;
      const infoEl = els.omniVoiceExisting ? els.omniVoiceExisting[emo] : null;
      const removeWrap = els.omniVoiceRemoveWraps ? els.omniVoiceRemoveWraps[emo] : null;
      const removeCheck = els.omniVoiceRemoveChecks ? els.omniVoiceRemoveChecks[emo] : null;
      if (!editMode || !detail) {
        if (row) row.hidden = true;
        if (infoEl) infoEl.textContent = "";
        if (removeWrap) removeWrap.hidden = true;
        if (removeCheck) removeCheck.checked = false;
        continue;
      }
      const existingCount = Number((detail.samples && detail.samples[emo]) || 0);
      if (row) row.hidden = false;
      if (infoEl) {
        infoEl.textContent = existingCount > 0
          ? t("Hiện có {count} mẫu", { count: existingCount })
          : t("Chưa có mẫu (dùng Trung tính)");
      }
      if (removeWrap) removeWrap.hidden = existingCount <= 0;
      if (removeCheck && existingCount <= 0) removeCheck.checked = false;
    }

    updateOmniPrimaryNeutralControls();
  }

  function updateOmniFileStatus(emotionKey) {
    const statusEl = els.omniVoiceFileStatuses ? els.omniVoiceFileStatuses[emotionKey] : null;
    const clearBtn = els.omniVoiceClearBtns ? els.omniVoiceClearBtns[emotionKey] : null;
    const files = getOmniInputFiles(emotionKey);
    const editMode = isOmniEditMode();
    const detail = getOmniEditDetail();

    if (clearBtn) {
      clearBtn.hidden = files.length === 0;
      clearBtn.disabled = Boolean(state.omniAddVoiceBusy);
      clearBtn.textContent = t("Bỏ chọn");
      clearBtn.setAttribute("aria-label", t("Bỏ chọn tệp {emotion}", { emotion: getOmniEmotionLabel(emotionKey) }));
    }

    if (!statusEl) return;

    if (files.length === 0) {
      if (editMode && detail) {
        const removeCheck = els.omniVoiceRemoveChecks ? els.omniVoiceRemoveChecks[emotionKey] : null;
        const existingCount = Number((detail.samples && detail.samples[emotionKey]) || 0);
        if (removeCheck && removeCheck.checked && existingCount > 0) {
          statusEl.textContent = t("Sẽ gỡ mẫu hiện có");
          statusEl.className = "omni-file-status is-removing";
          return;
        }
        if (emotionKey === "neutral" || existingCount > 0) {
          statusEl.textContent = t("Giữ nguyên mẫu hiện có");
          statusEl.className = "omni-file-status";
          return;
        }
        statusEl.textContent = t("Chưa chọn tệp (tùy chọn)");
        statusEl.className = "omni-file-status";
        return;
      }
      statusEl.textContent = t("Chưa chọn tệp âm thanh");
      statusEl.className = "omni-file-status";
      return;
    }

    if (emotionKey === "neutral" && files.length > OMNI_MAX_NEUTRAL_SAMPLES) {
      statusEl.textContent = t("Tối đa {max} tệp Trung tính (đã chọn {count})", {
        max: OMNI_MAX_NEUTRAL_SAMPLES,
        count: files.length,
      });
      statusEl.className = "omni-file-status is-invalid";
      return;
    }

    const badFile = files.find((f) => !isSupportedOmniAudioFile(f));
    if (badFile) {
      statusEl.textContent = t("Định dạng không hỗ trợ: {name}", { name: badFile.name || "" });
      statusEl.className = "omni-file-status is-invalid";
      return;
    }

    if (files.length === 1) {
      const sizeText = formatOmniFileSize(files[0].size);
      statusEl.textContent = sizeText ? `${files[0].name} · ${sizeText}` : (files[0].name || "");
      statusEl.className = "omni-file-status is-selected";
      return;
    }

    statusEl.textContent = t("Đã chọn {count} tệp (mẫu chính: {first})", {
      count: files.length,
      first: (files[0] && files[0].name) || "",
    });
    statusEl.className = "omni-file-status is-selected";
  }

  function updateAllOmniFileStatuses() {
    for (const item of OMNI_VOICE_EMOTIONS) {
      updateOmniFileStatus(item.key);
    }
    updateOmniPrimaryNeutralControls();
  }

  function syncOmniDialogModePresentation() {
    const editMode = isOmniEditMode();
    if (els.omniAddVoiceDialog) {
      els.omniAddVoiceDialog.dataset.mode = editMode ? "edit" : "create";
    }
    if (els.omniAddVoiceTitle) {
      els.omniAddVoiceTitle.textContent = editMode ? t("Sửa giọng OmniVoice") : t("Thêm giọng OmniVoice");
    }
    if (els.omniAddVoiceDesc) {
      els.omniAddVoiceDesc.textContent = editMode
        ? t("Đổi tên, chọn mẫu Trung tính chính hoặc cập nhật mẫu âm thanh mà không cần tải lại tệp giữ nguyên.")
        : t("Đặt tên và chọn 1–8 tệp Trung tính (tệp đầu làm giọng chính). Vui, Buồn, Giận là tùy chọn và sẽ dùng Trung tính nếu để trống.");
    }
    if (els.omniAddVoiceHelp) {
      els.omniAddVoiceHelp.textContent = editMode
        ? t("Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), 1–20 giây mỗi tệp; tối đa 8 tệp Trung tính.")
        : t("Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), mỗi tệp 1–20 giây.");
    }
    if (els.omniVoiceFiles && els.omniVoiceFiles.neutral) {
      els.omniVoiceFiles.neutral.required = !editMode;
    }
    if (els.omniVoiceBadges && els.omniVoiceBadges.neutral) {
      els.omniVoiceBadges.neutral.textContent = editMode ? t("Tùy chọn") : t("Bắt buộc");
      els.omniVoiceBadges.neutral.classList.toggle("is-required", !editMode);
    }
    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      if (els.omniVoiceBadges && els.omniVoiceBadges[emo]) {
        els.omniVoiceBadges[emo].textContent = t("Tùy chọn");
      }
    }
    if (els.omniAddVoiceSubmitBtn) {
      if (state.omniAddVoiceBusy) {
        els.omniAddVoiceSubmitBtn.textContent = t("Đang lưu…");
      } else {
        els.omniAddVoiceSubmitBtn.textContent = editMode ? t("Lưu thay đổi") : t("Thêm giọng");
      }
    }
    if (els.omniAddVoiceProgressText) {
      els.omniAddVoiceProgressText.textContent = state.omniAddVoiceBusy
        ? (editMode ? t("Đang cập nhật giọng OmniVoice…") : t("Đang kiểm tra và lưu các tệp âm thanh…"))
        : "";
    }
    if (els.omniAddSwitchBatchWrap) {
      els.omniAddSwitchBatchWrap.hidden = editMode;
    }
    setButtonDisabled(els.omniAddSwitchBatchBtn, Boolean(editMode || state.omniAddVoiceBusy || isOmniBatchBusy()));
    updateOmniExistingSection();
    updateAllOmniFileStatuses();
  }

  function renderOmniAddVoiceError() {
    if (!els.omniAddVoiceFeedback) return;
    const err = state.omniAddVoiceError;
    if (!err) {
      els.omniAddVoiceFeedback.hidden = true;
      els.omniAddVoiceFeedback.textContent = "";
      return;
    }
    let text = "";
    if (err.kind === "empty_name") {
      text = t("Hãy nhập tên giọng đọc.");
    } else if (err.kind === "missing_neutral") {
      text = t("Hãy chọn ít nhất 1 tệp âm thanh Trung tính.");
    } else if (err.kind === "too_many_neutral") {
      text = t("Chỉ được chọn tối đa {max} tệp Trung tính (bạn đã chọn {count}).", {
        max: err.max || OMNI_MAX_NEUTRAL_SAMPLES,
        count: err.count || 0,
      });
    } else if (err.kind === "no_changes") {
      text = t("Chưa có thay đổi nào để lưu.");
    } else if (err.kind === "invalid_audio") {
      text = t("Tệp «{name}» ({emotion}) không thuộc định dạng hỗ trợ (WAV, MP3, M4A, FLAC, OGG).", {
        name: err.invalidName || "",
        emotion: getOmniEmotionLabel(err.invalidKey || ""),
      });
    } else if (err.kind === "stale_revision") {
      text = err.rawMessage || t("Giọng này đã thay đổi ở nơi khác. Danh sách đã được làm mới — hãy kiểm tra rồi thử lại.");
    } else {
      text = err.rawMessage || (isOmniEditMode() ? t("Không thể cập nhật giọng OmniVoice.") : t("Không thể thêm giọng OmniVoice."));
    }
    els.omniAddVoiceFeedback.className = "inline-feedback tone-error";
    els.omniAddVoiceFeedback.setAttribute("role", "alert");
    els.omniAddVoiceFeedback.textContent = text;
    els.omniAddVoiceFeedback.hidden = false;
  }

  function setOmniAddVoiceBusy(busy) {
    state.omniAddVoiceBusy = Boolean(busy);
    if (els.omniAddVoiceForm && typeof els.omniAddVoiceForm.setAttribute === "function") {
      els.omniAddVoiceForm.setAttribute("aria-busy", state.omniAddVoiceBusy ? "true" : "false");
    }
    if (els.omniVoiceName) {
      els.omniVoiceName.disabled = state.omniAddVoiceBusy;
    }
    if (els.omniVoiceFiles) {
      for (const item of OMNI_VOICE_EMOTIONS) {
        const input = els.omniVoiceFiles[item.key];
        if (input) input.disabled = state.omniAddVoiceBusy;
        const clearBtn = els.omniVoiceClearBtns ? els.omniVoiceClearBtns[item.key] : null;
        if (clearBtn) clearBtn.disabled = state.omniAddVoiceBusy;
      }
    }
    if (els.omniVoiceRemoveChecks) {
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const chk = els.omniVoiceRemoveChecks[emo];
        if (chk) chk.disabled = state.omniAddVoiceBusy;
      }
    }
    updateOmniPrimaryNeutralControls();
    setButtonDisabled(els.omniAddSwitchBatchBtn, Boolean(isOmniEditMode() || state.omniAddVoiceBusy || isOmniBatchBusy()));
    setButtonDisabled(els.omniAddVoiceCancelBtn, state.omniAddVoiceBusy);
    setButtonDisabled(els.omniAddVoiceSubmitBtn, state.omniAddVoiceBusy);
    const editMode = isOmniEditMode();
    if (els.omniAddVoiceSubmitBtn) {
      els.omniAddVoiceSubmitBtn.textContent = state.omniAddVoiceBusy
        ? t("Đang lưu…")
        : (editMode ? t("Lưu thay đổi") : t("Thêm giọng"));
    }
    if (els.omniAddVoiceProgress) {
      els.omniAddVoiceProgress.hidden = !state.omniAddVoiceBusy;
    }
    if (els.omniAddVoiceProgressText) {
      els.omniAddVoiceProgressText.textContent = state.omniAddVoiceBusy
        ? (editMode ? t("Đang cập nhật giọng OmniVoice…") : t("Đang kiểm tra và lưu các tệp âm thanh…"))
        : "";
    }
    renderSettingsVoiceLibrary();
    renderSidebarOmniAddVoice(state.voicesData);
    syncVoiceDialogOmniRow(state.voicesData);
  }

  function resetOmniAddVoiceForm() {
    if (els.omniVoiceName) {
      els.omniVoiceName.value = "";
    }
    if (els.omniVoiceFiles) {
      for (const item of OMNI_VOICE_EMOTIONS) {
        clearOmniFileInput(item.key);
      }
    }
    if (els.omniVoiceRemoveChecks) {
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const chk = els.omniVoiceRemoveChecks[emo];
        if (chk) chk.checked = false;
      }
    }
    if (els.omniVoicePrimaryNeutral) {
      els.omniVoicePrimaryNeutral.textContent = "";
    }
    state.omniAddVoiceMode = "create";
    state.omniAddVoiceEditTarget = null;
    state.omniAddVoiceError = null;
    renderOmniAddVoiceError();
    syncOmniDialogModePresentation();
    setOmniAddVoiceBusy(false);
  }

  function matchesOriginVoiceDialog(originCtx, voicesData) {
    if (!originCtx || originCtx.origin !== "voice_dialog") return false;
    if (!els.voiceDialog || !els.voiceDialog.open) return false;
    if (!state.pendingVoiceRole || state.pendingVoiceRole.role !== originCtx.roleKey) return false;
    if (originCtx.voiceCloseSeq !== state.voiceCloseSeq) return false;
    if (!state.projectDetail || state.projectDetail.id !== originCtx.projectId) return false;
    const currentRun = Number.isInteger(state.projectDetail.active_run_number)
      ? state.projectDetail.active_run_number
      : 1;
    if (currentRun !== originCtx.runNumber) return false;
    if (!isViewingScope(originCtx.projectId, originCtx.volumeId)) return false;
    const currentEngine = resolveActiveVoiceEngine(voicesData || state.voicesData);
    return currentEngine === "omnivoice" && currentEngine === originCtx.engine;
  }

  function openOmniAddVoiceDialog({ origin = "settings", opener = null } = {}) {
    if (!els.omniAddVoiceDialog || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || isOmniBatchBusy()) return;
    if (origin === "voice_dialog") {
      const detail = state.projectDetail;
      const role = state.pendingVoiceRole;
      state.omniAddVoiceOrigin = {
        origin: "voice_dialog",
        projectId: detail ? detail.id : null,
        volumeId: detail ? detail.selected_volume_id : undefined,
        runNumber: detail && Number.isInteger(detail.active_run_number) ? detail.active_run_number : 1,
        roleKey: role ? role.role : "",
        engine: resolveActiveVoiceEngine(state.voicesData),
        voiceCloseSeq: state.voiceCloseSeq,
      };
    } else {
      state.omniAddVoiceOrigin = { origin };
    }
    resetOmniAddVoiceForm();
    openModalWithReturnFocus(els.omniAddVoiceDialog, { opener, initialFocus: els.omniVoiceName });
  }

  async function openOmniEditVoiceDialog({ voiceId = "", opener = null } = {}) {
    if (!els.omniAddVoiceDialog || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || isOmniBatchBusy()) return;
    const targetId = String(voiceId || getSelectedSettingsVoiceId("omnivoice") || "").trim();
    if (!targetId) return;

    let detailEntry = getOmniVoiceDetailEntry(targetId);
    let detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    if (!detail) {
      detail = await ensureOmniVoiceDetailLoaded(targetId, { force: true });
    }
    if (!detail || !detail.revision || detail.editable === false) return;
    if (!isSettingsPageVisible() || getSettingsDraftTtsEngine() !== "omnivoice") return;

    resetOmniAddVoiceForm();
    state.omniAddVoiceMode = "edit";
    state.omniAddVoiceOrigin = { origin: "settings" };
    state.omniAddVoiceEditTarget = {
      id: detail.id,
      detail: Object.assign({}, detail, { samples: Object.assign({}, detail.samples) }),
    };
    if (els.omniVoiceName) {
      els.omniVoiceName.value = detail.label || "";
    }
    syncOmniDialogModePresentation();
    if (els.omniVoicePrimaryNeutral && detail.samples && detail.samples.neutral > 1) {
      els.omniVoicePrimaryNeutral.value = String(detail.primaryNeutral || 1);
    }
    openModalWithReturnFocus(els.omniAddVoiceDialog, { opener, initialFocus: els.omniVoiceName });
  }

  function closeOmniAddVoiceDialog({ restoreFocus = true } = {}) {
    if (!els.omniAddVoiceDialog) return;
    state.omniAddVoiceOrigin = null;
    resetOmniAddVoiceForm();
    closeModalAndRestoreFocus(els.omniAddVoiceDialog, { restoreFocus });
  }

  function rerenderOpenOmniAddVoiceDialogLocalized() {
    if (!els.omniAddVoiceDialog || !els.omniAddVoiceDialog.open) return;
    syncOmniDialogModePresentation();
    renderOmniAddVoiceError();
  }

  async function refreshActiveOmniProjectAfterMutation(originCtx = null, createdVoice = null) {
    let refreshedVoices = null;
    const activeDetail = state.projectDetail;
    const projectEngine = activeDetail ? resolveActiveVoiceEngine(state.voicesData) : "";
    if (activeDetail && activeDetail.id && projectEngine === "omnivoice") {
      refreshedVoices = await loadVoices(activeDetail.id, activeDetail.selected_volume_id);
    }

    let focusedVoiceSelect = false;
    if (createdVoice && originCtx && matchesOriginVoiceDialog(originCtx, refreshedVoices || state.voicesData)) {
      const createdId = createdVoice.id ? String(createdVoice.id) : "";
      const createdLabel = createdVoice.label ? String(createdVoice.label) : createdId;
      const baseVoices = refreshedVoices || state.voicesData || {};
      const existingCatalog = Array.isArray(baseVoices.catalog_voices) ? baseVoices.catalog_voices : [];
      let effectiveVoices = baseVoices;
      if (createdId && !existingCatalog.some((v) => v && v.id === createdId)) {
        effectiveVoices = Object.assign({}, baseVoices, {
          catalog_voices: existingCatalog.concat([{
            id: createdId,
            label: createdLabel,
            language: createdVoice.language || "",
          }]),
          catalog_loaded: true,
          catalog_count: existingCatalog.length + 1,
        });
        if (state.voicesData === baseVoices) {
          state.voicesData = effectiveVoices;
        }
      }
      const refreshedRole = Array.isArray(effectiveVoices.roles)
        ? effectiveVoices.roles.find((r) => r && r.role === originCtx.roleKey)
        : null;
      const activeRole = refreshedRole || state.pendingVoiceRole;
      if (refreshedRole) state.pendingVoiceRole = refreshedRole;
      const currentSelected = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
      syncVoiceDialogContext(activeRole, effectiveVoices, { resetLock: false });
      populateVoiceDialogSelect(
        effectiveVoices,
        createdId || currentSelected || (activeRole ? activeRole.voice_id : ""),
      );
      renderVoiceDialogTtsInstall(effectiveVoices);
      setVoiceDialogError("");
      focusedVoiceSelect = true;
    } else if (els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole && refreshedVoices) {
      const roleKey = state.pendingVoiceRole.role;
      const refreshedRole = Array.isArray(refreshedVoices.roles)
        ? refreshedVoices.roles.find((r) => r && r.role === roleKey)
        : null;
      if (refreshedRole) state.pendingVoiceRole = refreshedRole;
      const preserved = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
      populateVoiceDialogSelect(refreshedVoices, preserved || (state.pendingVoiceRole ? state.pendingVoiceRole.voice_id : ""));
    }

    refreshStatus().catch(() => {});
    return { refreshedVoices, focusedVoiceSelect };
  }

  async function handleOmniAddVoiceSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.omniAddVoiceBusy) return;

    const editMode = isOmniEditMode();
    const editTarget = editMode ? state.omniAddVoiceEditTarget : null;
    const editDetail = editTarget ? editTarget.detail : null;

    const voiceName = String((els.omniVoiceName && els.omniVoiceName.value) || "").trim();
    if (!voiceName) {
      state.omniAddVoiceError = { kind: "empty_name" };
      renderOmniAddVoiceError();
      safeFocus(els.omniVoiceName);
      return;
    }

    const neutralFiles = getOmniInputFiles("neutral");
    const optionalPicked = {};
    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      const files = getOmniInputFiles(emo);
      if (files.length > 0) optionalPicked[emo] = files[0];
    }

    if (!editMode && neutralFiles.length === 0) {
      state.omniAddVoiceError = { kind: "missing_neutral" };
      renderOmniAddVoiceError();
      safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
      return;
    }
    if (neutralFiles.length > OMNI_MAX_NEUTRAL_SAMPLES) {
      updateOmniFileStatus("neutral");
      state.omniAddVoiceError = {
        kind: "too_many_neutral",
        count: neutralFiles.length,
        max: OMNI_MAX_NEUTRAL_SAMPLES,
      };
      renderOmniAddVoiceError();
      safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
      return;
    }

    for (const file of neutralFiles) {
      if (!isSupportedOmniAudioFile(file)) {
        updateOmniFileStatus("neutral");
        state.omniAddVoiceError = {
          kind: "invalid_audio",
          invalidKey: "neutral",
          invalidName: (file && file.name) || "",
        };
        renderOmniAddVoiceError();
        safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
        return;
      }
    }
    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      const file = optionalPicked[emo];
      if (file && !isSupportedOmniAudioFile(file)) {
        updateOmniFileStatus(emo);
        state.omniAddVoiceError = {
          kind: "invalid_audio",
          invalidKey: emo,
          invalidName: (file && file.name) || "",
        };
        renderOmniAddVoiceError();
        safeFocus(els.omniVoiceFiles && els.omniVoiceFiles[emo]);
        return;
      }
    }

    const formData = new FormData();
    let requestUrl = "/api/tts/omnivoice/voices";
    let requestMethod = "POST";

    if (!editMode) {
      formData.append("name", voiceName);
      for (const file of neutralFiles) {
        formData.append("neutral", file);
      }
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        if (optionalPicked[emo]) {
          formData.append(emo, optionalPicked[emo]);
        }
      }
    } else {
      const existingNeutralCount = Number((editDetail.samples && editDetail.samples.neutral) || 0);
      const initialPrimary = Number(editDetail.primaryNeutral || 1);
      const selectedPrimary = els.omniVoicePrimaryNeutral && !els.omniVoicePrimaryNeutral.disabled
        ? Number(els.omniVoicePrimaryNeutral.value || initialPrimary)
        : initialPrimary;

      const nameChanged = voiceName !== String(editDetail.label || "").trim();
      const hasNewNeutral = neutralFiles.length > 0;
      const primaryChanged = !hasNewNeutral &&
        existingNeutralCount > 1 &&
        Number.isInteger(selectedPrimary) &&
        selectedPrimary >= 1 &&
        selectedPrimary <= existingNeutralCount &&
        selectedPrimary !== initialPrimary;

      const removedEmotions = [];
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const existingCount = Number((editDetail.samples && editDetail.samples[emo]) || 0);
        const chk = els.omniVoiceRemoveChecks ? els.omniVoiceRemoveChecks[emo] : null;
        if (existingCount > 0 && chk && chk.checked && !optionalPicked[emo]) {
          removedEmotions.push(emo);
        }
      }
      const optionalUploadEntries = OMNI_OPTIONAL_EMOTIONS
        .filter((emo) => Boolean(optionalPicked[emo]))
        .map((emo) => [emo, optionalPicked[emo]]);

      if (!nameChanged && !hasNewNeutral && !primaryChanged && optionalUploadEntries.length === 0 && removedEmotions.length === 0) {
        state.omniAddVoiceError = { kind: "no_changes" };
        renderOmniAddVoiceError();
        safeFocus(els.omniVoiceName);
        return;
      }

      formData.append("revision", String(editDetail.revision || ""));
      if (nameChanged) formData.append("name", voiceName);
      if (hasNewNeutral) {
        for (const file of neutralFiles) {
          formData.append("neutral", file);
        }
      } else if (primaryChanged) {
        formData.append("primary_neutral", String(selectedPrimary));
      }
      for (const [emo, file] of optionalUploadEntries) {
        formData.append(emo, file);
      }
      if (removedEmotions.length > 0) {
        formData.append("remove", removedEmotions.join(","));
      }
      requestUrl = `/api/tts/omnivoice/voices/${encodeURIComponent(editDetail.id)}`;
      requestMethod = "PATCH";
    }

    state.omniAddVoiceError = null;
    renderOmniAddVoiceError();

    const originCtx = state.omniAddVoiceOrigin
      ? Object.assign({}, state.omniAddVoiceOrigin)
      : { origin: "settings" };

    setOmniAddVoiceBusy(true);
    try {
      const resp = await apiRequest(requestUrl, {
        method: requestMethod,
        body: formData,
      });
      const respVoice = resp && resp.voice && typeof resp.voice === "object" ? resp.voice : null;
      const respId = (respVoice && respVoice.id ? String(respVoice.id) : "") || (editDetail ? editDetail.id : "");
      const respLabel = (respVoice && respVoice.label ? String(respVoice.label) : "") || voiceName;
      const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

      if (editMode) {
        // Release any stale preview audio for the edited voice so next preview reflects updated clips.
        if (
          state.settingsVoicePreview.engine === "omnivoice" &&
          state.settingsVoicePreview.voiceId === respId
        ) {
          stopSettingsVoicePreview({ clearError: true });
        }
        if (respVoice) {
          setOmniVoiceDetailReady(respVoice);
        } else if (respId) {
          invalidateOmniVoiceDetail(respId);
        }
        upsertVoiceInCatalog(
          "omnivoice",
          respVoice || { id: respId, label: respLabel, language: (editDetail && editDetail.language) || "" },
          respCount,
          { select: true },
        );
        renderSettingsVoiceLibrary();
        if (els.settingsOmniVoicesFeedback) {
          setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
            i18nKey: "Đã cập nhật giọng «{label}» trong thư viện OmniVoice.",
            i18nParams: { label: respLabel },
          });
        }
        await refreshActiveOmniProjectAfterMutation(originCtx, null);
        setOmniAddVoiceBusy(false);
        closeOmniAddVoiceDialog({ restoreFocus: true });
        showToast(t("Đã cập nhật giọng «{label}» trong thư viện OmniVoice.", { label: respLabel }), "success");
      } else {
        if (respId) {
          invalidateOmniVoiceDetail(respId);
        }
        upsertVoiceInCatalog(
          "omnivoice",
          respVoice || { id: respId || voiceName, label: respLabel, language: "" },
          respCount,
          { select: originCtx.origin === "settings" },
        );
        renderSettingsVoiceLibrary();

        if (originCtx.origin === "settings" && els.settingsOmniVoicesFeedback) {
          setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
            i18nKey: "Đã thêm giọng «{label}» vào thư viện OmniVoice.",
            i18nParams: { label: respLabel },
          });
        }

        const { focusedVoiceSelect } = await refreshActiveOmniProjectAfterMutation(
          originCtx,
          respVoice || { id: respId, label: respLabel, language: "" },
        );

        setOmniAddVoiceBusy(false);
        closeOmniAddVoiceDialog({ restoreFocus: !focusedVoiceSelect });
        if (focusedVoiceSelect) {
          if (
            els.voiceDialogSelect &&
            !els.voiceDialogSelect.disabled &&
            (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)
          ) {
            safeFocus(els.voiceDialogSelect);
          } else {
            safeFocus(els.voiceDialogOmniAddVoiceBtn || els.voiceDialogCancelBtn);
          }
        }
        showToast(t("Đã thêm giọng «{label}» vào thư viện OmniVoice.", { label: respLabel }), "success");
      }
    } catch (err) {
      const latest = editDetail && await refreshConflictingOmniVoice(editDetail.id, err);
      if (latest && state.omniAddVoiceEditTarget === editTarget) {
        editTarget.detail = latest;
        if (voiceName === editDetail.label) els.omniVoiceName.value = latest.label;
        // Retained clips can have a different order after another editor saves.
        if (els.omniVoicePrimaryNeutral) els.omniVoicePrimaryNeutral.value = "";
        syncOmniDialogModePresentation();
      }
      setOmniAddVoiceBusy(false);
      state.omniAddVoiceError = latest
        ? { kind: "stale_revision" }
        : { kind: "server", rawMessage: String(err?.message || "") };
      renderOmniAddVoiceError();
      safeFocus(els.omniVoiceName || els.omniAddVoiceSubmitBtn);
    }
  }

  // ------------------------------------------------------------------
  // Delete OmniVoice Voice Confirmation Dialog
  // ------------------------------------------------------------------

  function renderOmniDeleteVoiceError() {
    if (!els.omniDeleteVoiceFeedback) return;
    const err = state.omniDeleteVoiceError;
    if (!err) {
      els.omniDeleteVoiceFeedback.hidden = true;
      els.omniDeleteVoiceFeedback.textContent = "";
      return;
    }
    const text = err.kind === "stale_revision"
      ? (err.rawMessage || t("Giọng này đã thay đổi ở nơi khác. Danh sách đã được làm mới — hãy kiểm tra rồi thử lại."))
      : (err.rawMessage || t("Không thể xóa giọng OmniVoice."));
    els.omniDeleteVoiceFeedback.className = "inline-feedback tone-error";
    els.omniDeleteVoiceFeedback.setAttribute("role", "alert");
    els.omniDeleteVoiceFeedback.textContent = text;
    els.omniDeleteVoiceFeedback.hidden = false;
  }

  function renderOmniDeleteVoiceDialogContent() {
    const target = state.omniDeleteVoiceTarget;
    const detail = target ? target.detail : null;
    if (els.omniDeleteVoiceName) {
      els.omniDeleteVoiceName.textContent = (detail && detail.label) || (target && target.id) || "";
    }
    if (els.omniDeleteVoiceMeta) {
      const meta = detail && detail.samples ? formatOmniSamplesSummaryText(detail.samples) : "";
      els.omniDeleteVoiceMeta.hidden = !meta;
      els.omniDeleteVoiceMeta.textContent = meta;
    }
    if (els.omniDeleteVoiceConfirmBtn) {
      els.omniDeleteVoiceConfirmBtn.textContent = state.omniDeleteVoiceBusy ? t("Đang xóa…") : t("Xóa giọng");
    }
    renderOmniDeleteVoiceError();
  }

  function setOmniDeleteVoiceBusy(busy) {
    state.omniDeleteVoiceBusy = Boolean(busy);
    if (els.omniDeleteVoiceForm && typeof els.omniDeleteVoiceForm.setAttribute === "function") {
      els.omniDeleteVoiceForm.setAttribute("aria-busy", state.omniDeleteVoiceBusy ? "true" : "false");
    }
    setButtonDisabled(els.omniDeleteVoiceCancelBtn, state.omniDeleteVoiceBusy);
    setButtonDisabled(els.omniDeleteVoiceConfirmBtn, state.omniDeleteVoiceBusy);
    if (els.omniDeleteVoiceConfirmBtn) {
      els.omniDeleteVoiceConfirmBtn.textContent = state.omniDeleteVoiceBusy ? t("Đang xóa…") : t("Xóa giọng");
    }
    renderSettingsVoiceLibrary();
  }

  async function openOmniDeleteVoiceDialog({ voiceId = "", opener = null } = {}) {
    if (!els.omniDeleteVoiceDialog || state.omniDeleteVoiceBusy || state.omniAddVoiceBusy || isOmniBatchBusy()) return;
    const targetId = String(voiceId || getSelectedSettingsVoiceId("omnivoice") || "").trim();
    if (!targetId) return;

    let detailEntry = getOmniVoiceDetailEntry(targetId);
    let detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    if (!detail) {
      detail = await ensureOmniVoiceDetailLoaded(targetId, { force: true });
    }
    if (!detail || !detail.revision || detail.deletable === false) return;
    if (!isSettingsPageVisible() || getSettingsDraftTtsEngine() !== "omnivoice") return;

    state.omniDeleteVoiceTarget = {
      id: detail.id,
      detail: Object.assign({}, detail, { samples: Object.assign({}, detail.samples) }),
    };
    state.omniDeleteVoiceError = null;
    setOmniDeleteVoiceBusy(false);
    renderOmniDeleteVoiceDialogContent();
    openModalWithReturnFocus(els.omniDeleteVoiceDialog, {
      opener,
      initialFocus: els.omniDeleteVoiceCancelBtn || els.omniDeleteVoiceConfirmBtn,
    });
  }

  function closeOmniDeleteVoiceDialog({ restoreFocus = true } = {}) {
    if (!els.omniDeleteVoiceDialog) return;
    state.omniDeleteVoiceTarget = null;
    state.omniDeleteVoiceError = null;
    renderOmniDeleteVoiceError();
    setOmniDeleteVoiceBusy(false);
    closeModalAndRestoreFocus(els.omniDeleteVoiceDialog, { restoreFocus });
  }

  function rerenderOpenOmniDeleteVoiceDialogLocalized() {
    if (!els.omniDeleteVoiceDialog || !els.omniDeleteVoiceDialog.open) return;
    renderOmniDeleteVoiceDialogContent();
  }

  async function handleOmniDeleteVoiceSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.omniDeleteVoiceBusy) return;
    const target = state.omniDeleteVoiceTarget;
    if (!target || !target.id || !target.detail || !target.detail.revision) {
      closeOmniDeleteVoiceDialog({ restoreFocus: true });
      return;
    }

    const deletedId = target.id;
    const deletedLabel = target.detail.label || deletedId;
    const revision = String(target.detail.revision);

    state.omniDeleteVoiceError = null;
    renderOmniDeleteVoiceError();
    setOmniDeleteVoiceBusy(true);

    try {
      const resp = await apiRequest(`/api/tts/omnivoice/voices/${encodeURIComponent(deletedId)}`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision }),
      });
      const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

      if (
        state.settingsVoicePreview.engine === "omnivoice" &&
        state.settingsVoicePreview.voiceId === deletedId
      ) {
        stopSettingsVoicePreview({ clearError: true });
      }
      removeVoiceFromCatalog("omnivoice", deletedId, respCount);

      if (els.settingsOmniVoicesFeedback) {
        setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
          i18nKey: "Đã xóa giọng «{label}» khỏi thư viện OmniVoice.",
          i18nParams: { label: deletedLabel },
        });
      }

      await refreshActiveOmniProjectAfterMutation(null, null);

      setOmniDeleteVoiceBusy(false);
      closeOmniDeleteVoiceDialog({ restoreFocus: false });

      const remainingId = getSelectedSettingsVoiceId("omnivoice");
      if (remainingId && els.settingsVoiceLibraryList) {
        const nextRow = els.settingsVoiceLibraryList.querySelector('.settings-voice-item[aria-selected="true"]');
        safeFocus(nextRow || els.settingsOmniAddVoiceBtn);
      } else {
        safeFocus(els.settingsOmniAddVoiceBtn);
      }
      showToast(t("Đã xóa giọng «{label}» khỏi thư viện OmniVoice.", { label: deletedLabel }), "success");
    } catch (err) {
      const latest = await refreshConflictingOmniVoice(deletedId, err);
      if (latest && state.omniDeleteVoiceTarget === target) target.detail = latest;
      setOmniDeleteVoiceBusy(false);
      state.omniDeleteVoiceError = latest
        ? { kind: "stale_revision" }
        : { kind: "server", rawMessage: String(err?.message || "") };
      renderOmniDeleteVoiceDialogContent();
      safeFocus(els.omniDeleteVoiceCancelBtn || els.omniDeleteVoiceConfirmBtn);
    }
  }

  // ------------------------------------------------------------------
  // Settings page, tab navigation and drafts
  // ------------------------------------------------------------------

  function setInlineFeedback(el, message, tone = "info", { i18nKey = "", i18nParams = null } = {}) {
    if (!el) return;
    const text = i18nKey ? t(i18nKey, i18nParams || {}) : (message || "");
    if (!text) {
      setClientFeedbackRecord(el, "");
      el.hidden = true;
      el.textContent = "";
      el.className = "inline-feedback";
      return;
    }
    setClientFeedbackRecord(el, i18nKey, i18nParams);
    el.textContent = text;
    el.className = "inline-feedback" + (tone !== "info" ? ` tone-${tone}` : "");
    el.hidden = false;
  }

  function setFooterStatus(message, tone = "info", { announce = true, i18nKey = "", i18nParams = null } = {}) {
    if (!els.settingsSaveStatus) return;
    const text = i18nKey ? t(i18nKey, i18nParams || {}) : (message || "");
    if (typeof els.settingsSaveStatus.setAttribute === "function") {
      if (announce) {
        els.settingsSaveStatus.setAttribute("role", "status");
        els.settingsSaveStatus.setAttribute("aria-live", "polite");
      } else {
        els.settingsSaveStatus.setAttribute("aria-live", "off");
        if (typeof els.settingsSaveStatus.removeAttribute === "function") {
          els.settingsSaveStatus.removeAttribute("role");
        }
      }
    }
    setClientFeedbackRecord(els.settingsSaveStatus, text ? i18nKey : "", i18nParams);
    els.settingsSaveStatus.textContent = text;
    els.settingsSaveStatus.className = "footer-status" + (
      tone === "error" ? " is-error" : tone === "success" ? " is-success" : ""
    );
  }

  function applyStatePill(pillEl, stateValue, label) {
    if (!pillEl) return;
    const extra = stateValue === "verified" ? "state-current" : stateValue === "missing" ? "state-uncertain" : "";
    pillEl.className = extra ? `state-pill ${extra}` : "state-pill";
    pillEl.textContent = label || "";
  }

  function isSettingsPageVisible() {
    return Boolean(els.settingsPage && !els.settingsPage.hidden);
  }

  function normalizeSettingsTab(tabKey) {
    const normalized = tabKey === "ffmpeg" ? "tts" : String(tabKey || "").trim().toLowerCase();
    return SETTINGS_VALID_TABS.has(normalized) ? normalized : "ai";
  }

  function parseAppHash(rawHash) {
    const cleaned = String(rawHash ?? "")
      .replace(/^#/, "")
      .trim()
      .replace(/^\/+|\/+$/g, "")
      .toLowerCase();
    if (!cleaned || cleaned === "studio") {
      return { view: "studio", tab: null, explicitTab: false, subtarget: null, isAnchor: false };
    }
    if (cleaned === "reader-pane") {
      return { view: "studio", tab: null, explicitTab: false, subtarget: null, isAnchor: true };
    }
    if (cleaned === "settings-page" || cleaned === "settings-content") {
      return { view: "settings", tab: null, explicitTab: false, subtarget: null, isAnchor: true };
    }
    if (cleaned === "settings") {
      return { view: "settings", tab: null, explicitTab: false, subtarget: null, isAnchor: false };
    }
    if (cleaned.startsWith("settings/")) {
      const segment = cleaned.slice("settings/".length).split("/")[0] || "";
      if (segment === "ffmpeg") {
        return { view: "settings", tab: "tts", explicitTab: true, subtarget: "ffmpeg", isAnchor: false };
      }
      if (SETTINGS_VALID_TABS.has(segment)) {
        return { view: "settings", tab: segment, explicitTab: true, subtarget: null, isAnchor: false };
      }
      return { view: "settings", tab: null, explicitTab: false, subtarget: null, isAnchor: false };
    }
    return { view: "studio", tab: null, explicitTab: false, subtarget: null, isAnchor: true };
  }

  function buildSettingsHash(tab = null) {
    const normalized = tab === "ffmpeg" ? "tts" : String(tab || "").trim().toLowerCase();
    if (normalized && SETTINGS_VALID_TABS.has(normalized)) {
      return `#settings/${normalized}`;
    }
    return "#settings";
  }

  function buildStudioUrl() {
    if (typeof window === "undefined" || !window.location) return "/";
    const pathname = window.location.pathname || "/";
    const search = window.location.search || "";
    return `${pathname}${search}`;
  }

  function buildSettingsUrl(tab = null) {
    return `${buildStudioUrl()}${buildSettingsHash(tab)}`;
  }

  function readHistoryState() {
    try {
      return typeof window !== "undefined" && window.history ? window.history.state : null;
    } catch (_err) {
      return null;
    }
  }

  function writeHistoryState(mode, nextState, nextUrl, fallbackHash = "") {
    if (typeof window === "undefined") return false;
    try {
      if (window.history && typeof window.history[mode] === "function") {
        window.history[mode](nextState, "", nextUrl);
        return true;
      }
    } catch (_err) {
      // Fallback below for restricted/mocked environments.
    }
    try {
      if (window.location && typeof window.location.hash === "string") {
        window.location.hash = fallbackHash;
        return true;
      }
    } catch (_err) {
      // Ignore in minimal stubs.
    }
    return false;
  }

  function canHistoryBackToStudio() {
    const hs = readHistoryState();
    return Boolean(
      hs &&
      typeof hs === "object" &&
      hs.pageToken === NAV_PAGE_TOKEN &&
      hs.studioRoute === "settings" &&
      hs.enteredFromStudio === true &&
      typeof window !== "undefined" &&
      window.history &&
      typeof window.history.back === "function",
    );
  }

  function syncSettingsTabInHistory(tabKey) {
    if (!isSettingsPageVisible()) return;
    const nextTab = normalizeSettingsTab(tabKey);
    const hs = readHistoryState();
    const enteredFromStudio = Boolean(
      hs && typeof hs === "object" && hs.pageToken === NAV_PAGE_TOKEN && hs.enteredFromStudio === true,
    );
    writeHistoryState(
      "replaceState",
      {
        studioRoute: "settings",
        tab: nextTab,
        pageToken: NAV_PAGE_TOKEN,
        enteredFromStudio,
      },
      buildSettingsUrl(nextTab),
      buildSettingsHash(nextTab),
    );
  }

  function syncViewAccessibilityMeta() {
    const inSettings = isSettingsPageVisible();
    if (typeof document !== "undefined") {
      try {
        document.title = inSettings
          ? t("Cài đặt — StoryAudiobook")
          : t("StoryAudiobook — Studio cục bộ");
      } catch (_err) {
        // Ignore read-only title stubs.
      }
      if (document.body && document.body.classList && typeof document.body.classList.toggle === "function") {
        document.body.classList.toggle("is-settings-page", inSettings);
      }
    }
    if (els.skipLink) {
      if (typeof els.skipLink.setAttribute === "function") {
        els.skipLink.setAttribute("href", inSettings ? "#settings-content" : "#reader-pane");
      }
      els.skipLink.textContent = inSettings
        ? t("Chuyển tới nội dung Cài đặt")
        : t("Chuyển tới khung đọc bản dịch");
    }
  }

  function isElementVisiblyFocusable(node) {
    if (!node || node.isConnected === false || node.hidden || node.disabled) return false;
    if (typeof node.closest === "function" && node.closest("[hidden]")) return false;
    if (typeof node.getBoundingClientRect === "function") {
      const rect = node.getBoundingClientRect();
      if (rect && rect.width === 0 && rect.height === 0) return false;
    }
    return true;
  }

  function captureStudioReturnSnapshot(opener = null) {
    const activeEl = typeof document !== "undefined" ? document.activeElement : null;
    const trigger = opener || (activeEl && activeEl !== document.body ? activeEl : null);
    return {
      opener: trigger,
      readerScrollTop: els.readerScroll ? (Number(els.readerScroll.scrollTop) || 0) : 0,
      chapterScrollTop: els.chapterListWrap ? (Number(els.chapterListWrap.scrollTop) || 0) : 0,
      outputScrollTop: els.outputPane ? (Number(els.outputPane.scrollTop) || 0) : 0,
      railScrollTop: els.railProjectsScroll ? (Number(els.railProjectsScroll.scrollTop) || 0) : 0,
      windowScrollX: typeof window !== "undefined" && typeof window.scrollX === "number" ? window.scrollX : 0,
      windowScrollY: typeof window !== "undefined" && typeof window.scrollY === "number" ? window.scrollY : 0,
    };
  }

  function restoreStudioReturnSnapshot(snapshot, { restoreFocus = true } = {}) {
    const applyScrolls = () => {
      if (!snapshot) return;
      if (els.readerScroll) els.readerScroll.scrollTop = snapshot.readerScrollTop || 0;
      if (els.chapterListWrap) els.chapterListWrap.scrollTop = snapshot.chapterScrollTop || 0;
      if (els.outputPane) els.outputPane.scrollTop = snapshot.outputScrollTop || 0;
      if (els.railProjectsScroll) els.railProjectsScroll.scrollTop = snapshot.railScrollTop || 0;
      if (
        typeof window !== "undefined" &&
        typeof window.scrollTo === "function" &&
        ((snapshot.windowScrollX || 0) !== 0 || (snapshot.windowScrollY || 0) !== 0)
      ) {
        try {
          window.scrollTo(snapshot.windowScrollX || 0, snapshot.windowScrollY || 0);
        } catch (_err) {
          // Ignore in headless stubs.
        }
      }
    };

    applyScrolls();
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => {
        if (!isSettingsPageVisible()) {
          applyScrolls();
          if (els.phaseStrip && typeof els.phaseStrip.go === "function" && Number.isFinite(els.phaseStrip.selected)) {
            els.phaseStrip.go(els.phaseStrip.selected, true);
          }
        }
      });
    }

    if (!restoreFocus) return;
    const candidates = [
      snapshot ? snapshot.opener : null,
      els.openSetupBtn,
      els.mobileSetupBtn,
      els.projectTitle,
      els.readerPane,
    ];
    for (const candidate of candidates) {
      if (isElementVisiblyFocusable(candidate)) {
        safeFocus(candidate);
        return;
      }
    }
    safeFocus(els.projectTitle || els.readerPane);
  }

  function closeOpenDialogsForViewSwitch({ includeOmni = false } = {}) {
    const studioDialogs = [
      els.createDialog,
      els.voiceDialog,
      els.consentDialog,
      els.uncertainDialog,
      els.projectRenameDialog,
      els.projectDeleteDialog,
    ];
    for (const dlg of studioDialogs) {
      if (dlg && dlg.open) {
        if (dlg === els.voiceDialog) {
          cancelPendingVoiceDialogClose();
          state.pendingVoiceRole = null;
        } else if (dlg === els.consentDialog) {
          state.pendingConsent = null;
        } else if (dlg === els.uncertainDialog) {
          state.pendingUncertain = null;
        } else if (dlg === els.projectRenameDialog) {
          state.pendingRenameProject = null;
        } else if (dlg === els.projectDeleteDialog) {
          state.pendingDeleteProject = null;
        }
        closeModalAndRestoreFocus(dlg, { restoreFocus: false });
      }
    }
    if (includeOmni && els.omniAddVoiceDialog && els.omniAddVoiceDialog.open && !state.omniAddVoiceBusy) {
      closeOmniAddVoiceDialog({ restoreFocus: false });
    }
    if (includeOmni && els.omniDeleteVoiceDialog && els.omniDeleteVoiceDialog.open && !state.omniDeleteVoiceBusy) {
      closeOmniDeleteVoiceDialog({ restoreFocus: false });
    }
    if (
      includeOmni &&
      window.StoryOmniBatch &&
      typeof window.StoryOmniBatch.isOpen === "function" &&
      window.StoryOmniBatch.isOpen() &&
      !isOmniBatchBusy()
    ) {
      window.StoryOmniBatch.close({ restoreFocus: false });
    }
  }

  function enterSettingsPageView({
    preferredTab = null,
    subtarget = null,
    opener = null,
    syncHistory = "push",
    focusPage = true,
  } = {}) {
    if (!els.settingsPage) return;
    const effectiveSubtarget = subtarget || (preferredTab === "ffmpeg" ? "ffmpeg" : null);
    const hasExplicitTab = Boolean(preferredTab);
    const explicitNormTab = hasExplicitTab ? normalizeSettingsTab(preferredTab) : null;

    closeProjectContextMenu({ restoreFocus: false });
    closeDrawers({ restoreFocus: false });
    closeOpenDialogsForViewSwitch({ includeOmni: false });

    const wasVisible = isSettingsPageVisible();
    if (!wasVisible) {
      // Clear the previous visit before the form becomes interactive. Edits made
      // during the initial GET then belong to this visit and survive hydration.
      resetAllSettingsDrafts();
      if (state.settingsSavedTtsEngine) loadTtsEngineFields(state.settingsSavedTtsEngine);
      state.settingsData = null;
      state.settingsProjectId = state.selectedProjectId || null;
      state.settingsProjectRunNumber = resolveSettingsProjectRunNumber(null, state.settingsProjectId);
      state.settingsScope = state.settingsProjectId ? "project" : "global";
      state.settingsFormTarget = {
        scope: state.settingsScope,
        projectId: state.settingsScope === "project" ? state.settingsProjectId : null,
        runNumber: state.settingsScope === "project" ? state.settingsProjectRunNumber : null,
      };
      setButtonDisabled(els.settingsSaveBtn, true);
      state.settingsReturnSnapshot = syncHistory === "replace" ? null : captureStudioReturnSnapshot(opener);
      if (els.studioShell) els.studioShell.hidden = true;
      if (els.mobileTopbar) els.mobileTopbar.hidden = true;
      els.settingsPage.hidden = false;
      state.activeView = "settings";
      state.settingsUserSelectedTab = hasExplicitTab;
      syncViewAccessibilityMeta();
      syncToastHost();

      if (syncHistory === "push") {
        writeHistoryState(
          "pushState",
          {
            studioRoute: "settings",
            tab: explicitNormTab,
            pageToken: NAV_PAGE_TOKEN,
            enteredFromStudio: true,
          },
          buildSettingsUrl(explicitNormTab),
          buildSettingsHash(explicitNormTab),
        );
      } else if (syncHistory === "replace") {
        writeHistoryState(
          "replaceState",
          {
            studioRoute: "settings",
            tab: explicitNormTab,
            pageToken: NAV_PAGE_TOKEN,
            enteredFromStudio: false,
          },
          buildSettingsUrl(explicitNormTab),
          buildSettingsHash(explicitNormTab),
        );
      }

      const initialTab = explicitNormTab || state.settingsTab || "ai";
      setSettingsTab(effectiveSubtarget === "ffmpeg" ? "ffmpeg" : initialTab, { syncRoute: false });
      if (els.settingsContent && effectiveSubtarget !== "ffmpeg") {
        els.settingsContent.scrollTop = 0;
      }

      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(() => {
          if (isSettingsPageVisible() && els.settingsTabs && typeof els.settingsTabs._selectByKey === "function") {
            els.settingsTabs._selectByKey(state.settingsTab || "ai", { user: false, focusTab: false });
          }
        });
      }

      if (focusPage) {
        safeFocus(els.setupTitle || els.settingsPage);
      }
      return;
    }

    if (hasExplicitTab) {
      state.settingsUserSelectedTab = true;
      setSettingsTab(effectiveSubtarget === "ffmpeg" ? "ffmpeg" : explicitNormTab, {
        syncRoute: syncHistory !== "none",
      });
    }
  }

  function leaveSettingsPageView({ restoreFocus = true, syncHistory = "auto" } = {}) {
    if (!isSettingsPageVisible()) return;
    state.settingsLoadSeq += 1;
    stopSettingsVoicePreview({ clearError: true });
    clearInMemorySettingsSecrets();
    closeOpenDialogsForViewSwitch({ includeOmni: true });

    const snapshot = state.settingsReturnSnapshot;
    state.settingsReturnSnapshot = null;

    if (els.settingsPage) els.settingsPage.hidden = true;
    if (els.studioShell) els.studioShell.hidden = false;
    if (els.mobileTopbar) els.mobileTopbar.hidden = false;
    state.activeView = "studio";
    syncViewAccessibilityMeta();
    syncToastHost();
    restoreStudioReturnSnapshot(snapshot, { restoreFocus });

    if (syncHistory === "auto") {
      if (canHistoryBackToStudio()) {
        try {
          window.history.back();
        } catch (_err) {
          writeHistoryState(
            "pushState",
            { studioRoute: "studio", pageToken: NAV_PAGE_TOKEN },
            buildStudioUrl(),
            "",
          );
        }
      } else {
        writeHistoryState(
          "pushState",
          { studioRoute: "studio", pageToken: NAV_PAGE_TOKEN },
          buildStudioUrl(),
          "",
        );
      }
    }
  }

  function handleLocationRouteChange() {
    const rawHash = typeof window !== "undefined" && window.location ? window.location.hash : "";
    const route = parseAppHash(rawHash);
    if (route.isAnchor) return;

    if (route.view === "settings") {
      const targetTab = route.subtarget || route.tab;
      if (!isSettingsPageVisible()) {
        openSettingsPage(targetTab, { syncHistory: "none", focusPage: true }).catch(() => {});
      } else if (targetTab) {
        state.settingsUserSelectedTab = true;
        setSettingsTab(targetTab, { syncRoute: false });
      }
      return;
    }

    if (isSettingsPageVisible()) {
      leaveSettingsPageView({ restoreFocus: true, syncHistory: "none" });
    }
  }

  function setSettingsTab(tabKey, { syncRoute = false, subtarget = null } = {}) {
    const effectiveSubtarget = subtarget || (tabKey === "ffmpeg" ? "ffmpeg" : null);
    const nextTab = normalizeSettingsTab(tabKey);
    const prevTab = state.settingsTab;
    state.settingsTab = nextTab;
    if (prevTab === "tts" && nextTab !== "tts") {
      stopSettingsVoicePreview({ clearError: true });
    }
    if (els.settingsTabs) {
      els.settingsTabs.value = nextTab;
    }
    if (syncRoute && isSettingsPageVisible()) {
      syncSettingsTabInHistory(nextTab);
    }
    if (nextTab === "tts") {
      renderSettingsTtsInstall();
      maybeFetchTtsInstallForSettings(state.settingsTtsEngine);
      renderSettingsVoiceLibrary();
      const targetEngine = state.settingsTtsEngineDirty || state.settingsData || state.settingsSavedTtsEngine
        ? getSettingsDraftTtsEngine()
        : "";
      ensureVoiceCatalogLoaded(targetEngine).catch(() => {});
    }
    if (effectiveSubtarget === "ffmpeg" && els.settingsProbeFfmpegBtn && typeof els.settingsProbeFfmpegBtn.scrollIntoView === "function") {
      try {
        els.settingsProbeFfmpegBtn.scrollIntoView({ behavior: "auto", block: "nearest" });
      } catch (_err) {
        els.settingsProbeFfmpegBtn.scrollIntoView();
      }
    }
  }

  function setSettingsBusy(busy) {
    state.settingsBusy = Boolean(busy);
    for (const btn of [
      els.settingsProbeAiBtn,
      els.settingsProbeTtsBtn,
      els.settingsProbeFfmpegBtn,
      els.settingsDetectBundleBtn,
      els.settingsOmniAddVoiceBtn,
      els.setupRefreshBtn,
    ]) {
      setButtonDisabled(btn, state.settingsBusy);
    }
    setButtonDisabled(els.settingsSaveBtn, state.settingsBusy || !state.settingsData);
    renderSettingsOmniVoiceDetail();
    renderSettingsVoicePreviewControls();
  }

  function normalizePositiveRunNumber(value) {
    return Number.isInteger(value) && value > 0 ? value : null;
  }

  function resolveSettingsProjectRunNumber(data, fallbackProjectId = null) {
    const pid = (data && data.project && data.project.id) || fallbackProjectId || null;
    if (!pid) return null;
    if (data && data.project && data.project.id === pid) {
      const fromSettings = normalizePositiveRunNumber(data.project.active_run_number);
      if (fromSettings !== null) return fromSettings;
    }
    if (state.projectDetail && state.projectDetail.id === pid) {
      const fromDetail = normalizePositiveRunNumber(state.projectDetail.active_run_number);
      if (fromDetail !== null) return fromDetail;
    }
    return null;
  }

  function makeProjectAiDraftKey(projectId, runNumber) {
    const pid = typeof projectId === "string" ? projectId.trim() : "";
    if (!pid) return null;
    const run = normalizePositiveRunNumber(runNumber);
    return run !== null ? `${pid}\u0000run:${run}` : `${pid}\u0000run:unpinned`;
  }

  function getActiveProjectDraftIdentity() {
    const formTarget = state.settingsFormTarget;
    const projectId = (
      formTarget && formTarget.scope === "project" && formTarget.projectId
    )
      ? formTarget.projectId
      : (state.settingsProjectId || null);
    const runNumber = (
      formTarget && formTarget.scope === "project" && formTarget.projectId === projectId
    )
      ? normalizePositiveRunNumber(formTarget.runNumber)
      : normalizePositiveRunNumber(state.settingsProjectRunNumber);
    return { projectId, runNumber };
  }

  function getAiDraftBucket(
    scope,
    projectId = state.settingsProjectId,
    { create = false, runNumber = state.settingsProjectRunNumber } = {},
  ) {
    if (scope === "project" && projectId) {
      const key = makeProjectAiDraftKey(projectId, runNumber);
      if (!key) return null;
      if (!state.settingsAiDrafts.projects[key] && create) {
        state.settingsAiDrafts.projects[key] = {
          projectId,
          runNumber: normalizePositiveRunNumber(runNumber),
          dirty: new Set(),
          values: {},
          apiKey: "",
          apiKeyEndpoint: "",
          clearApiKey: false,
          clearApiKeyEndpoint: "",
          dirtyApiKey: false,
        };
      }
      return state.settingsAiDrafts.projects[key] || null;
    }
    if (!state.settingsAiDrafts.global && create) {
      state.settingsAiDrafts.global = {
        dirty: new Set(),
        values: {},
        apiKey: "",
        apiKeyEndpoint: "",
        clearApiKey: false,
        clearApiKeyEndpoint: "",
        dirtyApiKey: false,
      };
    }
    return state.settingsAiDrafts.global || null;
  }

  function clearInMemorySettingsSecrets() {
    if (els.settingsApiKey) {
      els.settingsApiKey.value = "";
      els.settingsApiKey.disabled = false;
    }
    if (els.settingsClearApiKey) els.settingsClearApiKey.checked = false;
    if (state.settingsAiDrafts.global) {
      Object.assign(state.settingsAiDrafts.global, {
        apiKey: "",
        apiKeyEndpoint: "",
        clearApiKey: false,
        clearApiKeyEndpoint: "",
        dirtyApiKey: false,
      });
    }
    for (const key of Object.keys(state.settingsAiDrafts.projects)) {
      const b = state.settingsAiDrafts.projects[key];
      if (b) {
        Object.assign(b, {
          apiKey: "",
          apiKeyEndpoint: "",
          clearApiKey: false,
          clearApiKeyEndpoint: "",
          dirtyApiKey: false,
        });
      }
    }
  }

  function resetAllSettingsDrafts() {
    state.settingsAiDrafts = { global: null, projects: {} };
    state.settingsTtsDrafts = {};
    state.settingsTtsEngineDirty = false;
    clearInMemorySettingsSecrets();
  }

  function markAiFieldDirty(fieldName, value) {
    const scope = state.settingsScope;
    const target = getActiveProjectDraftIdentity();
    const bucket = getAiDraftBucket(scope, target.projectId, {
      create: true,
      runNumber: target.runNumber,
    });
    if (!bucket) return;
    if (fieldName === "base_url") {
      const nextNorm = normalizeEndpoint(value);
      if (bucket.apiKey && bucket.apiKeyEndpoint && bucket.apiKeyEndpoint !== nextNorm) {
        bucket.apiKey = "";
        bucket.apiKeyEndpoint = "";
        if (els.settingsApiKey) els.settingsApiKey.value = "";
      }
      if (bucket.clearApiKey && bucket.clearApiKeyEndpoint && bucket.clearApiKeyEndpoint !== nextNorm) {
        bucket.clearApiKey = false;
        bucket.clearApiKeyEndpoint = "";
        if (els.settingsClearApiKey) els.settingsClearApiKey.checked = false;
        if (els.settingsApiKey) els.settingsApiKey.disabled = false;
      }
      bucket.dirtyApiKey = Boolean(bucket.clearApiKey || bucket.apiKey);
    }
    bucket.dirty.add(fieldName);
    bucket.values[fieldName] = value;
  }

  function markAiSecretDirty() {
    const scope = state.settingsScope;
    const target = getActiveProjectDraftIdentity();
    const bucket = getAiDraftBucket(scope, target.projectId, {
      create: true,
      runNumber: target.runNumber,
    });
    if (!bucket) return;
    const clearChecked = Boolean(els.settingsClearApiKey && els.settingsClearApiKey.checked);
    const typedKey = clearChecked ? "" : String((els.settingsApiKey && els.settingsApiKey.value) || "");
    const currentNormEndpoint = normalizeEndpoint(els.settingsBaseUrl ? els.settingsBaseUrl.value : "");
    bucket.clearApiKey = clearChecked;
    bucket.clearApiKeyEndpoint = clearChecked ? currentNormEndpoint : "";
    bucket.apiKey = typedKey;
    bucket.apiKeyEndpoint = typedKey ? currentNormEndpoint : "";
    bucket.dirtyApiKey = Boolean(clearChecked || typedKey);
  }

  function getTtsDraftBucket(engine, { create = false } = {}) {
    if (!engine) return null;
    if (!state.settingsTtsDrafts[engine] && create) {
      state.settingsTtsDrafts[engine] = { dirty: new Set(), python: "", model: "", device: "cpu", hf_cache: "" };
    }
    return state.settingsTtsDrafts[engine] || null;
  }

  function markTtsFieldDirty(fieldName, value) {
    const eng = state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "vieneu";
    const bucket = getTtsDraftBucket(eng, { create: true });
    if (!bucket) return;
    bucket.dirty.add(fieldName);
    bucket[fieldName] = value;
  }

  function resolveTtsEngineGuidance(data, engine) {
    const norm = normalizeTtsEngine(engine) || "vieneu";
    const fromServer = data && data.tts && data.tts.guidance && typeof data.tts.guidance[norm] === "string"
      ? data.tts.guidance[norm].trim()
      : "";
    if (fromServer) return fromServer;
    if (norm === "espeak") {
      return t(
        "eSpeak NG chạy cục bộ hoàn toàn trên CPU (không cần GPU/CUDA hay bộ nhớ đệm VieNeu), hỗ trợ giọng formant tiếng Anh Mỹ (en-US) và Quan thoại (cmn/zh). Dùng cho nghe cá nhân; chưa xác minh quyền thương mại mặc định.",
      );
    }
    if (norm === "supertonic") {
      return t(
        "Supertonic 3 chạy cục bộ trên CPU cho tiếng Anh (không cần GPU/CUDA hay bộ nhớ đệm VieNeu; không hỗ trợ Quan thoại). Quyền thương mại chỉ áp dụng cho giọng mẫu đăng ký trong gói chính thức, không mặc định cho mọi tệp thủ công.",
      );
    }
    return "";
  }

  function rememberCurrentTtsDraft() {
    const eng = state.settingsTtsEngine;
    if (!eng) return;
    const bucket = getTtsDraftBucket(eng, { create: true });
    if (!bucket) return;
    bucket.python = (els.settingsTtsPython.value || "").trim();
    bucket.model = (els.settingsTtsModel.value || "").trim();
    bucket.device = isCpuOnlyTtsEngine(eng) ? "cpu" : (els.settingsTtsDevice.value === "cuda" ? "cuda" : "cpu");
    bucket.hf_cache = eng === "vieneu" ? (els.settingsTtsHfCache.value || "").trim() : "";
  }

  function loadTtsEngineFields(engine) {
    const data = state.settingsData;
    const validEngine = normalizeTtsEngine(engine) || "vieneu";
    const prevEngine = state.settingsTtsEngine;
    state.settingsTtsEngine = validEngine;
    if (prevEngine && prevEngine !== validEngine) {
      stopSettingsVoicePreview({ clearError: true });
    }
    if (els.settingsTtsEngine) els.settingsTtsEngine.value = validEngine;
    const fallback = (data && data.tts && data.tts.profiles && data.tts.profiles[validEngine]) || {
      python: "", model: "", device: "cpu", hf_cache: "",
    };
    const draft = state.settingsTtsDrafts[validEngine];
    const dirty = draft && draft.dirty instanceof Set ? draft.dirty : new Set();
    if (els.settingsTtsPython) els.settingsTtsPython.value = dirty.has("python") ? (draft.python || "") : (fallback.python || "");
    if (els.settingsTtsModel) els.settingsTtsModel.value = dirty.has("model") ? (draft.model || "") : (fallback.model || "");
    const dev = dirty.has("device") ? draft.device : fallback.device;
    const cpuOnly = isCpuOnlyTtsEngine(validEngine);
    if (els.settingsTtsDevice) {
      els.settingsTtsDevice.value = cpuOnly ? "cpu" : (dev === "cuda" ? "cuda" : "cpu");
      els.settingsTtsDevice.disabled = cpuOnly;
    }
    const hf = dirty.has("hf_cache") ? draft.hf_cache : fallback.hf_cache;
    if (els.settingsTtsHfCache) {
      els.settingsTtsHfCache.value = validEngine === "vieneu" ? (hf || "") : "";
      els.settingsTtsHfCache.disabled = validEngine !== "vieneu";
    }
    if (els.settingsTtsHfCacheRow) els.settingsTtsHfCacheRow.hidden = validEngine !== "vieneu";
    if (els.settingsTtsGuidance) {
      els.settingsTtsGuidance.textContent = resolveTtsEngineGuidance(data, validEngine);
    }
    if (els.settingsTtsLicenseNote) {
      els.settingsTtsLicenseNote.hidden = validEngine !== "supertonic";
    }
    renderSettingsVoiceLibrary();
  }

  function renderSettingsScopeHints() {
    const data = state.settingsData;
    if (!data) return;
    const hasProject = Boolean(data.project && data.project.id);
    const effectiveScope = hasProject && state.settingsScope === "project" ? "project" : "global";

    if (hasProject && els.settingsScopeProjectLabel) {
      els.settingsScopeProjectLabel.textContent = t("Dự án: {title}", { title: data.project.title });
    }

    const ai = (effectiveScope === "project" ? data.ai : data.global_ai) || {};
    if (els.settingsApiKeyState && els.settingsApiKey) {
      if (ai && ai.has_api_key) {
        els.settingsApiKeyState.textContent = t("Đã lưu trong Credential Manager");
        els.settingsApiKeyState.className = "field-badge is-saved";
        els.settingsApiKey.setAttribute("placeholder", t("Đã có khóa — để trống để giữ nguyên"));
      } else {
        els.settingsApiKeyState.textContent = t("Chưa lưu khóa");
        els.settingsApiKeyState.className = "field-badge";
        els.settingsApiKey.setAttribute("placeholder", t("Nhập khóa API (tùy chọn với máy chủ cục bộ)"));
      }
    }

    const projectBusy = Boolean(effectiveScope === "project" && data.project && data.project.job_active);
    if (els.settingsScopeHint) {
      if (effectiveScope === "project" && data.project) {
        if (data.project.ai_source === "project") {
          els.settingsScopeHint.textContent = t("Dự án đang dùng cấu hình AI riêng.");
        } else if (data.project.ai_source === "global_default") {
          els.settingsScopeHint.textContent = t("Đang kế thừa mặc định toàn máy.");
        } else {
          els.settingsScopeHint.textContent = t("Dự án chưa có cấu hình AI.");
        }
      } else {
        els.settingsScopeHint.textContent = t("Áp dụng làm mặc định cho dự án mới.");
      }
    }

    if (els.settingsProjectBusyNote) {
      if (projectBusy) {
        els.settingsProjectBusyNote.textContent = t(
          "Dự án đang chạy nền. Tạm dừng nếu muốn đổi cấu hình riêng, hoặc chọn Mặc định toàn máy.",
        );
        els.settingsProjectBusyNote.hidden = false;
      } else {
        els.settingsProjectBusyNote.hidden = true;
        els.settingsProjectBusyNote.textContent = "";
      }
    }
  }

  function applySettingsScope(scope) {
    const data = state.settingsData;
    if (!data) {
      const effectiveScope = state.settingsProjectId && scope === "project" ? "project" : "global";
      state.settingsScope = effectiveScope;
      state.settingsFormTarget = {
        scope: effectiveScope,
        projectId: effectiveScope === "project" ? state.settingsProjectId : null,
        runNumber: effectiveScope === "project" ? normalizePositiveRunNumber(state.settingsProjectRunNumber) : null,
      };
      return;
    }
    const hasProject = Boolean(data.project && data.project.id);
    const effectiveScope = hasProject && scope === "project" ? "project" : "global";
    const activeProjectId = hasProject ? data.project.id : null;
    const activeRunNumber = hasProject ? resolveSettingsProjectRunNumber(data, activeProjectId) : null;
    state.settingsScope = effectiveScope;
    state.settingsProjectId = activeProjectId;
    state.settingsProjectRunNumber = activeRunNumber;
    state.settingsFormTarget = {
      scope: effectiveScope,
      projectId: effectiveScope === "project" ? activeProjectId : null,
      runNumber: effectiveScope === "project" ? activeRunNumber : null,
    };

    if (els.settingsScopeBox) els.settingsScopeBox.hidden = !hasProject;
    if (hasProject) {
      if (els.settingsScopeProject) els.settingsScopeProject.checked = effectiveScope === "project";
      if (els.settingsScopeGlobal) els.settingsScopeGlobal.checked = effectiveScope === "global";
      for (const radio of [els.settingsScopeProject, els.settingsScopeGlobal]) {
        const row = radio && typeof radio.closest === "function" ? radio.closest("sakuga-choice-row") : null;
        if (row && typeof row.sync === "function") row.sync();
      }
    }

    const ai = (effectiveScope === "project" ? data.ai : data.global_ai) || {};
    const draft = getAiDraftBucket(effectiveScope, activeProjectId, {
      create: false,
      runNumber: activeRunNumber,
    });
    const dirty = draft && draft.dirty instanceof Set ? draft.dirty : new Set();
    const pick = (key, fallbackVal) => (dirty.has(key) ? draft.values[key] : fallbackVal);

    const resolvedBaseUrl = pick("base_url", ai.base_url || "");
    const normResolvedBaseUrl = normalizeEndpoint(resolvedBaseUrl);
    els.settingsBaseUrl.value = resolvedBaseUrl;
    els.settingsModel.value = pick("model", ai.model || "");
    els.settingsMode.value = pick("mode", ai.mode || "prompt");
    els.settingsReasoning.value = pick("reasoning_effort", ai.reasoning_effort || "medium");
    els.settingsConcurrency.value = String(pick("chapter_concurrency", ai.chapter_concurrency || 3));
    els.settingsStreaming.checked = Boolean(pick("streaming", Boolean(ai.streaming)));
    els.settingsInputRate.value = String(pick("input_rate", ai.input_rate !== undefined ? ai.input_rate : 0));
    els.settingsOutputRate.value = String(pick("output_rate", ai.output_rate !== undefined ? ai.output_rate : 0));

    const sameEndpoint = Boolean(
      draft && draft.apiKey && draft.apiKeyEndpoint && draft.apiKeyEndpoint === normResolvedBaseUrl,
    );
    const sameClearEndpoint = Boolean(
      draft &&
      draft.dirtyApiKey &&
      draft.clearApiKey &&
      (!draft.clearApiKeyEndpoint || draft.clearApiKeyEndpoint === normResolvedBaseUrl),
    );
    const clearChecked = sameClearEndpoint;
    els.settingsClearApiKey.checked = clearChecked;
    els.settingsApiKey.disabled = clearChecked;
    els.settingsApiKey.value = (!clearChecked && sameEndpoint) ? draft.apiKey : "";

    if (effectiveScope === "project" && data.project) {
      els.settingsAlsoGlobalWrap.hidden = false;
      if (!dirty.has("also_global")) {
        const globalEmpty = !(data.global_ai && (data.global_ai.base_url || data.global_ai.model));
        els.settingsAlsoGlobal.checked = globalEmpty;
      } else {
        els.settingsAlsoGlobal.checked = Boolean(draft.values.also_global);
      }
    } else {
      els.settingsAlsoGlobalWrap.hidden = true;
      els.settingsAlsoGlobal.checked = false;
    }

    renderSettingsScopeHints();
  }

  function renderSettingsReadiness(readiness, usage, ffmpeg) {
    if (readiness) {
      els.setupSummary.textContent = readiness.summary || "";
      els.setupNote.textContent = readiness.setup_note || "";
      els.setupComponents.textContent = "";
      const byKey = {};
      for (const comp of readiness.components || []) {
        byKey[comp.key] = comp;
        const li = document.createElement("li");
        li.className = "readiness-item";
        const head = document.createElement("div");
        head.className = "readiness-item-head";
        const name = document.createElement("span");
        name.className = "readiness-item-name";
        name.textContent = comp.name;
        const badge = document.createElement("span");
        applyStatePill(badge, comp.state, comp.state_label);
        head.appendChild(name);
        head.appendChild(badge);
        const detailLine = document.createElement("div");
        detailLine.className = "readiness-item-detail";
        detailLine.textContent = comp.detail;
        li.appendChild(head);
        li.appendChild(detailLine);
        if (comp.action_hint) {
          const hint = document.createElement("div");
          hint.className = "readiness-item-hint";
          hint.textContent = comp.action_hint;
          li.appendChild(hint);
        }
        els.setupComponents.appendChild(li);
      }
      if (byKey.ai) {
        applyStatePill(els.settingsAiPill, byKey.ai.state, byKey.ai.state_label);
        els.settingsAiDetail.textContent = byKey.ai.detail;
      }
      if (byKey.tts) {
        applyStatePill(els.settingsTtsPill, byKey.tts.state, byKey.tts.state_label);
        els.settingsTtsDetail.textContent = byKey.tts.detail;
      }
      if (byKey.ffmpeg) {
        applyStatePill(els.settingsFfmpegPill, byKey.ffmpeg.state, byKey.ffmpeg.state_label);
        els.settingsFfmpegDetail.textContent = byKey.ffmpeg.detail;
      }
    }

    if (ffmpeg) {
      applyStatePill(els.settingsFfmpegPill, ffmpeg.state, ffmpeg.state_label);
      els.settingsFfmpegDetail.textContent = ffmpeg.detail || "";
      els.settingsFfmpegCmd.textContent = ffmpeg.install_command || "winget install Gyan.FFmpeg";
      els.settingsFfmpegInstall.hidden = ffmpeg.state !== "missing";
    }

    if (usage) {
      const missingCount = Number(usage.missing || 0);
      const baseTotals = t("Vào: {incoming} · Ra: {outgoing} · Tổng: {total}", {
        incoming: uiNumber(Number(usage.incoming || 0)),
        outgoing: uiNumber(Number(usage.outgoing || 0)),
        total: uiNumber(Number(usage.total || 0)),
      });
      const missingText = missingCount > 0
        ? t(" · {count} yêu cầu thiếu số liệu", { count: missingCount })
        : "";
      els.usageTotals.textContent = usage.error
        ? usage.error
        : `${baseTotals}${missingText}`;
      const rows = Array.isArray(usage.rows) ? usage.rows : [];
      els.usageRowsTbody.textContent = "";
      els.usageRowsWrap.hidden = rows.length === 0;
      for (const row of rows) {
        const tr = document.createElement("tr");
        for (const text of [
          row.kind || "",
          uiNumber(Number(row.requests || 0)),
          uiNumber(Number(row.incoming || 0)),
          uiNumber(Number(row.outgoing || 0)),
          uiNumber(Number(row.total || 0)),
        ]) {
          const td = document.createElement("td");
          td.textContent = text;
          tr.appendChild(td);
        }
        els.usageRowsTbody.appendChild(tr);
      }
    }
  }

  function hydrateSettingsPage(
    data,
    { preferredTab = null, preserveScope = false, preserveDrafts = false, initialOpen = false, syncRoute = false } = {},
  ) {
    const prevProjectId = state.settingsProjectId;
    const prevRunNumber = normalizePositiveRunNumber(state.settingsProjectRunNumber);
    const prevProjectKey = makeProjectAiDraftKey(prevProjectId, prevRunNumber);
    const nextProjectId = data.project ? data.project.id : null;
    const nextRunNumber = resolveSettingsProjectRunNumber(data, nextProjectId);
    const nextProjectKey = makeProjectAiDraftKey(nextProjectId, nextRunNumber);
    const projectRunChanged = Boolean(
      prevProjectId &&
      nextProjectId &&
      prevProjectId === nextProjectId &&
      prevRunNumber !== null &&
      nextRunNumber !== null &&
      prevRunNumber !== nextRunNumber,
    );
    const projectTargetChanged = Boolean(prevProjectKey && prevProjectKey !== nextProjectKey);

    state.settingsData = data;
    state.settingsProjectId = nextProjectId;
    state.settingsProjectRunNumber = nextRunNumber;
    setButtonDisabled(els.settingsSaveBtn, state.settingsBusy);
    if (els.settingsLegacyBadge) els.settingsLegacyBadge.hidden = !data.migrated_from_legacy;

    if (!preserveDrafts) {
      resetAllSettingsDrafts();
    } else if (projectTargetChanged) {
      // Drop stale project/run drafts (including secrets, clear flag, and also_global)
      // when the hydrated project or run changed, keeping the global draft independent.
      for (const key of Object.keys(state.settingsAiDrafts.projects)) {
        if (key !== nextProjectKey) {
          delete state.settingsAiDrafts.projects[key];
        }
      }
    }

    const profiles = (data.tts && data.tts.profiles) || {};
    for (const eng of TTS_INSTALL_ENGINES) {
      const src = profiles[eng] || {};
      const existing = state.settingsTtsDrafts[eng];
      const dirty = existing && existing.dirty instanceof Set ? existing.dirty : new Set();
      state.settingsTtsDrafts[eng] = {
        dirty: preserveDrafts ? dirty : new Set(),
        python: preserveDrafts && dirty.has("python") ? existing.python : (src.python || ""),
        model: preserveDrafts && dirty.has("model") ? existing.model : (src.model || ""),
        device: isCpuOnlyTtsEngine(eng) ? "cpu" : (preserveDrafts && dirty.has("device") ? existing.device : (src.device || "cpu")),
        hf_cache: eng === "vieneu"
          ? (preserveDrafts && dirty.has("hf_cache") ? existing.hf_cache : (src.hf_cache || ""))
          : "",
      };
    }

    const nextScope = preserveScope ? state.settingsScope : (data.project ? "project" : "global");
    applySettingsScope(nextScope);

    const savedEngine = normalizeTtsEngine(data.tts && data.tts.engine);
    if (savedEngine) {
      state.settingsSavedTtsEngine = savedEngine;
    }
    const nextEngine = preserveDrafts && state.settingsTtsEngineDirty
      ? state.settingsTtsEngine
      : (savedEngine || "vieneu");
    loadTtsEngineFields(nextEngine);
    const embeddedInstalls = (data.tts && data.tts.installs && typeof data.tts.installs === "object")
      ? data.tts.installs
      : null;
    const embeddedInstall = (data.tts && (data.tts.install || data.tts.tts_install)) || data.tts_install || null;
    if (embeddedInstalls) {
      for (const engKey of TTS_INSTALL_ENGINES) {
        if (embeddedInstalls[engKey] && typeof embeddedInstalls[engKey] === "object") {
          ingestTtsInstallPayload(embeddedInstalls[engKey], { fallbackEngine: engKey });
        }
      }
    } else if (embeddedInstall && typeof embeddedInstall === "object") {
      if (embeddedInstall.engine || embeddedInstall.state) {
        ingestTtsInstallPayload(embeddedInstall, { fallbackEngine: nextEngine });
      } else {
        for (const engKey of TTS_INSTALL_ENGINES) {
          if (embeddedInstall[engKey] && typeof embeddedInstall[engKey] === "object") {
            ingestTtsInstallPayload(embeddedInstall[engKey], { fallbackEngine: engKey });
          }
        }
      }
    }
    renderSettingsReadiness(data.readiness, data.usage, data.ffmpeg);
    renderSettingsTtsInstall();

    const ttsComp = ((data.readiness && data.readiness.components) || []).find((c) => c.key === "tts");
    if (els.settingsTtsAdvanced && (!preserveDrafts || (initialOpen && !els.settingsTtsAdvanced.open && !state.settingsTtsEngineDirty))) {
      els.settingsTtsAdvanced.open = Boolean(ttsComp && ttsComp.state === "missing");
    }

    if (preferredTab) {
      setSettingsTab(preferredTab, { syncRoute });
    } else if (initialOpen && !state.settingsUserSelectedTab) {
      if (data.readiness && !data.readiness.all_configured) {
        const missingKey = (data.readiness.components || []).find((c) => c.state === "missing");
        setSettingsTab(
          missingKey && (missingKey.key === "tts" || missingKey.key === "ffmpeg") ? "tts" : "ai",
          { syncRoute: false },
        );
      } else {
        setSettingsTab("ai", { syncRoute: false });
      }
    }
    return {
      projectRunChanged,
      projectTargetChanged,
      activeRunNumber: nextRunNumber,
    };
  }

  async function openSettingsPage(
    preferredTab = null,
    { isRefresh = false, opener = null, syncHistory = "push", focusPage = true } = {},
  ) {
    if (!isRefresh) {
      setInlineFeedback(els.settingsProbeAiResult, "");
      setInlineFeedback(els.settingsProbeTtsResult, "");
      setInlineFeedback(els.settingsProbeFfmpegResult, "");
      setInlineFeedback(els.settingsDetectBundleResult, "");
      setInlineFeedback(els.settingsOmniVoicesFeedback, "");
      setInlineFeedback(els.settingsVoicePreviewFeedback, "");
      setFooterStatus("");
      enterSettingsPageView({
        preferredTab,
        opener,
        syncHistory,
        focusPage,
      });
    } else if (!isSettingsPageVisible()) {
      return;
    }

    const reqSeq = ++state.settingsLoadSeq;
    const pid = state.selectedProjectId || (isRefresh ? state.settingsProjectId : null) || null;
    if (!state.settingsData && pid && !state.settingsProjectId) {
      // A direct Settings URL can render before Studio resolves its first project.
      state.settingsProjectId = pid;
      state.settingsProjectRunNumber = resolveSettingsProjectRunNumber(null, pid);
      if (!getAiDraftBucket("global")) {
        state.settingsScope = "project";
        state.settingsFormTarget = {
          scope: "project",
          projectId: pid,
          runNumber: state.settingsProjectRunNumber,
        };
      }
    }
    const query = pid ? `?project_id=${encodeURIComponent(pid)}` : "";
    try {
      const data = await apiRequest(`/api/settings${query}`);
      if (reqSeq !== state.settingsLoadSeq || !isSettingsPageVisible()) return;
      const hydrated = hydrateSettingsPage(data, {
        preferredTab: isRefresh || state.settingsUserSelectedTab ? state.settingsTab : preferredTab,
        preserveScope: true,
        preserveDrafts: true,
        initialOpen: !isRefresh,
        syncRoute: false,
      });
      await refreshStatus().catch(() => {});
      if (isRefresh && reqSeq === state.settingsLoadSeq && isSettingsPageVisible()) {
        if (hydrated && hydrated.projectRunChanged && state.settingsScope === "project") {
          setFooterStatus("", "info", {
            i18nKey:
              "Đã cập nhật theo phiên bản #{run}. Bản nháp chưa lưu của phiên bản trước không được áp dụng sang phiên bản mới.",
            i18nParams: { run: hydrated.activeRunNumber },
          });
        } else {
          setFooterStatus("", "info", { i18nKey: "Đã cập nhật trạng thái (giữ nguyên các ô bạn đang sửa)." });
        }
      }
    } catch (err) {
      if (reqSeq !== state.settingsLoadSeq || !isSettingsPageVisible()) return;
      const readiness = (state.projectDetail && state.projectDetail.readiness) || (state.status && state.status.readiness);
      renderSettingsReadiness(readiness, state.status && state.status.usage, null);
      if (err && err.message) {
        setFooterStatus(err.message, "error");
      } else {
        setFooterStatus("", "error", { i18nKey: "Không tải được cấu hình hiện tại." });
      }
    }
    if (reqSeq !== state.settingsLoadSeq || !isSettingsPageVisible()) return;
    if (state.settingsTab === "tts") {
      renderSettingsTtsInstall();
      maybeFetchTtsInstallForSettings(state.settingsTtsEngine, { force: isRefresh });
      if (isRefresh && getSettingsDraftTtsEngine() === "omnivoice") {
        invalidateOmniVoiceDetail();
      }
      renderSettingsVoiceLibrary();
      ensureVoiceCatalogLoaded(getSettingsDraftTtsEngine(), { force: isRefresh }).catch(() => {});
    }
  }

  function collectAiFormValues() {
    return {
      base_url: (els.settingsBaseUrl.value || "").trim(),
      model: (els.settingsModel.value || "").trim(),
      mode: els.settingsMode.value || "prompt",
      streaming: Boolean(els.settingsStreaming.checked),
      reasoning_effort: els.settingsReasoning.value || "medium",
      chapter_concurrency: Number(els.settingsConcurrency.value || 3),
      input_rate: Number(els.settingsInputRate.value || 0),
      output_rate: Number(els.settingsOutputRate.value || 0),
      api_key: els.settingsClearApiKey.checked ? "" : (els.settingsApiKey.value || "").trim(),
      clear_api_key: Boolean(els.settingsClearApiKey.checked),
    };
  }

  function serializeTtsProfiles() {
    rememberCurrentTtsDraft();
    const out = {};
    for (const eng of TTS_INSTALL_ENGINES) {
      const d = state.settingsTtsDrafts[eng] || { python: "", model: "", device: "cpu", hf_cache: "" };
      out[eng] = {
        python: d.python || "",
        model: d.model || "",
        device: isCpuOnlyTtsEngine(eng) ? "cpu" : (d.device === "cuda" ? "cuda" : "cpu"),
        hf_cache: eng === "vieneu" ? (d.hf_cache || "") : "",
      };
    }
    return out;
  }

  function collectActiveTtsFormValues() {
    const profiles = serializeTtsProfiles();
    const eng = state.settingsTtsEngine || els.settingsTtsEngine.value || "vieneu";
    const draft = profiles[eng] || { python: "", model: "", device: "cpu", hf_cache: "" };
    return {
      engine: eng,
      python: draft.python,
      model: draft.model,
      device: draft.device,
      hf_cache: eng === "vieneu" ? draft.hf_cache : "",
    };
  }

  async function handleSaveSettings(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.settingsBusy || !state.settingsData) return;
    const target = state.settingsFormTarget || {
      scope: state.settingsScope === "project" && state.settingsProjectId ? "project" : "global",
      projectId: state.settingsProjectId || null,
      runNumber: resolveSettingsProjectRunNumber(state.settingsData, state.settingsProjectId),
    };
    const scope = target.scope === "project" && target.projectId ? "project" : "global";
    const targetProjectId = scope === "project" ? target.projectId : state.settingsProjectId;
    const settingsRunNumber = scope === "project"
      ? (
        normalizePositiveRunNumber(target.runNumber) ??
        resolveSettingsProjectRunNumber(state.settingsData, targetProjectId)
      )
      : null;
    if (
      scope === "project" &&
      state.settingsData &&
      state.settingsData.project &&
      state.settingsData.project.id === targetProjectId
    ) {
      const liveRun = normalizePositiveRunNumber(state.settingsData.project.active_run_number);
      if (liveRun !== null && settingsRunNumber !== null && liveRun !== settingsRunNumber) {
        setFooterStatus("", "error", {
          i18nKey: "Cài đặt dự án đã chuyển phiên bản. Hãy bấm Làm mới trước khi lưu.",
        });
        return;
      }
    }
    const payload = {
      scope,
      project_id: targetProjectId,
      also_save_global: scope === "project" && Boolean(els.settingsAlsoGlobal.checked),
      ai: collectAiFormValues(),
      tts: {
        engine: state.settingsTtsEngine || els.settingsTtsEngine.value || "vieneu",
        profiles: serializeTtsProfiles(),
      },
    };
    if (settingsRunNumber !== null) {
      payload.expected_run_number = settingsRunNumber;
    }
    const saveSeq = ++state.settingsLoadSeq;
    setSettingsBusy(true);
    setFooterStatus("", "info", { i18nKey: "Đang lưu cài đặt…" });
    try {
      const updated = await apiRequest("/api/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (saveSeq === state.settingsLoadSeq && isSettingsPageVisible()) {
        hydrateSettingsPage(updated, {
          preferredTab: state.settingsTab,
          preserveScope: true,
          preserveDrafts: false,
          initialOpen: false,
          syncRoute: false,
        });
      }
      await refreshStatus().catch(() => {});
      await refreshProjects().catch(() => {});
      if (state.selectedProjectId) {
        await loadProject(state.selectedProjectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
      }
      const savedKey = updated.consent_required_for_project
        ? "Đã lưu cài đặt. Địa chỉ AI mới sẽ yêu cầu xác nhận gửi dữ liệu trước khi chạy."
        : "Đã lưu cài đặt.";
      const savedMsg = t(savedKey);
      setFooterStatus(savedMsg, "success", { announce: false, i18nKey: savedKey });
      showToast(savedMsg, "success");
    } catch (err) {
      const field = err && err.details && err.details.field ? String(err.details.field) : "";
      if (field.startsWith("tts")) {
        setSettingsTab("tts", { syncRoute: true });
        if (els.settingsTtsAdvanced) els.settingsTtsAdvanced.open = true;
      } else if (field) {
        setSettingsTab("ai", { syncRoute: true });
      }
      if (err && err.message) {
        setFooterStatus(err.message, "error");
      } else {
        setFooterStatus("", "error", { i18nKey: "Không thể lưu cài đặt." });
      }
    } finally {
      setSettingsBusy(false);
    }
  }

  async function handleDetectBundle() {
    if (state.settingsBusy) return;
    const folder = (els.settingsBundleFolder.value || "").trim();
    if (!folder) {
      setInlineFeedback(els.settingsDetectBundleResult, "", "warning", {
        i18nKey: "Nhập đường dẫn thư mục bộ giọng trước khi tự nhận diện.",
      });
      return;
    }
    setSettingsBusy(true);
    setInlineFeedback(els.settingsDetectBundleResult, "", "info", {
      i18nKey: "Đang quét thư mục bộ giọng…",
    });
    try {
      const result = await apiRequest("/api/settings/detect-bundle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder, preferred_engine: els.settingsTtsEngine.value || "vieneu" }),
      });
      if (result.found) {
        rememberCurrentTtsDraft();
        const eng = result.engine || "vieneu";
        const prev = state.settingsTtsDrafts[eng] || {};
        state.settingsTtsEngineDirty = true;
        state.settingsTtsDrafts[eng] = {
          dirty: new Set(["python", "model", "device", "hf_cache"]),
          python: result.python || prev.python || "",
          model: result.model || prev.model || "",
          device: result.device || "cpu",
          hf_cache: eng === "vieneu" ? (result.hf_cache || "") : "",
        };
        loadTtsEngineFields(eng);
        renderSettingsTtsInstall();
        maybeFetchTtsInstallForSettings(eng);
        ensureVoiceCatalogLoaded(eng).catch(() => {});
        if (!result.complete && els.settingsTtsAdvanced) els.settingsTtsAdvanced.open = true;
        setInlineFeedback(els.settingsDetectBundleResult, result.message, result.complete ? "success" : "warning");
      } else {
        setInlineFeedback(els.settingsDetectBundleResult, result.message, "warning");
      }
    } catch (err) {
      if (err && err.message) {
        setInlineFeedback(els.settingsDetectBundleResult, err.message, "error");
      } else {
        setInlineFeedback(els.settingsDetectBundleResult, "", "error", {
          i18nKey: "Không nhận diện được thư mục bộ giọng.",
        });
      }
    } finally {
      setSettingsBusy(false);
    }
  }

  async function handleProbeAi() {
    if (state.settingsBusy) return;
    const aiPayload = collectAiFormValues();
    aiPayload.project_id = state.settingsProjectId;
    setSettingsBusy(true);
    setInlineFeedback(els.settingsProbeAiResult, "", "info", {
      i18nKey: "Đang gửi yêu cầu kiểm tra ngắn tới máy chủ AI…",
    });
    try {
      const result = await apiRequest("/api/settings/probe/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(aiPayload),
      });
      setInlineFeedback(els.settingsProbeAiResult, result.message, "success");
      renderSettingsReadiness(result.readiness, result.usage, state.settingsData && state.settingsData.ffmpeg);
      await refreshStatus().catch(() => {});
    } catch (err) {
      if (err && err.message) {
        setInlineFeedback(els.settingsProbeAiResult, err.message, "error");
      } else {
        setInlineFeedback(els.settingsProbeAiResult, "", "error", {
          i18nKey: "Kiểm tra kết nối AI thất bại.",
        });
      }
    } finally {
      setSettingsBusy(false);
    }
  }

  async function handleProbeTts() {
    if (state.settingsBusy) return;
    const ttsPayload = collectActiveTtsFormValues();
    const eng = normalizeTtsEngine(ttsPayload.engine) || getSettingsDraftTtsEngine();
    const engineLabel = getTtsEngineDisplayName(eng);
    setSettingsBusy(true);
    setInlineFeedback(els.settingsProbeTtsResult, "", "info", {
      i18nKey: "Đang kiểm tra danh mục và cấu hình {engine} (chỉ đọc)…",
      i18nParams: { engine: engineLabel },
    });
    try {
      const [catalogEntry, install] = await Promise.all([
        ensureVoiceCatalogLoaded(eng, { force: true }),
        maybeFetchTtsInstallForSettings(eng, { force: true }),
      ]);
      const entry = catalogEntry || getVoiceCatalogEntry(eng);
      if (entry.status === "error") {
        setInlineFeedback(els.settingsProbeTtsResult, "", "error", {
          i18nKey: "Chưa kiểm tra được danh mục giọng đọc {engine}: {detail}",
          i18nParams: {
            engine: engineLabel,
            detail: entry.error || t("Kiểm tra bộ đọc thất bại."),
          },
        });
        return;
      }

      const voiceCount = Number.isInteger(entry.count) ? entry.count : entry.voices.length;
      const hasPaths = Boolean(
        ttsPayload.python &&
        ttsPayload.model &&
        (eng !== "vieneu" || ttsPayload.hf_cache),
      );
      const canPreview = eng === "omnivoice" || (install ? install.state === "ready" : hasPaths);

      if (voiceCount <= 0) {
        setInlineFeedback(els.settingsProbeTtsResult, "", "warning", {
          i18nKey: "Đã kiểm tra {engine}: chưa tìm thấy giọng đọc nào trong danh mục cục bộ.",
          i18nParams: { engine: engineLabel },
        });
      } else if (canPreview) {
        setInlineFeedback(els.settingsProbeTtsResult, "", "success", {
          i18nKey: "Đã kiểm tra {engine}: tìm thấy {count} giọng đọc cục bộ. Bấm «Nghe thử» để nghe trực tiếp.",
          i18nParams: { engine: engineLabel, count: voiceCount },
        });
      } else {
        setInlineFeedback(els.settingsProbeTtsResult, "", "warning", {
          i18nKey: "Tìm thấy {count} giọng đọc {engine}, nhưng cấu hình runtime/mô hình cục bộ chưa đầy đủ. Kiểm tra mục cài đặt mô hình hoặc đường dẫn Nâng cao.",
          i18nParams: { engine: engineLabel, count: voiceCount },
        });
      }
    } catch (err) {
      if (err && err.message) {
        setInlineFeedback(els.settingsProbeTtsResult, err.message, "error");
      } else {
        setInlineFeedback(els.settingsProbeTtsResult, "", "error", {
          i18nKey: "Kiểm tra bộ đọc thất bại.",
        });
      }
    } finally {
      setSettingsBusy(false);
    }
  }

  async function handleProbeFfmpeg() {
    if (state.settingsBusy) return;
    setSettingsBusy(true);
    setInlineFeedback(els.settingsProbeFfmpegResult, "", "info", {
      i18nKey: "Đang kiểm tra FFmpeg và bộ mã hoá libmp3lame…",
    });
    try {
      const result = await apiRequest("/api/settings/probe/ffmpeg", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project_id: state.settingsProjectId }),
      });
      setInlineFeedback(els.settingsProbeFfmpegResult, result.message, result.ok ? "success" : "error");
      renderSettingsReadiness(result.readiness, state.settingsData && state.settingsData.usage, result.ffmpeg);
      await refreshStatus().catch(() => {});
    } catch (err) {
      if (err && err.message) {
        setInlineFeedback(els.settingsProbeFfmpegResult, err.message, "error");
      } else {
        setInlineFeedback(els.settingsProbeFfmpegResult, "", "error", {
          i18nKey: "Kiểm tra FFmpeg thất bại.",
        });
      }
    } finally {
      setSettingsBusy(false);
    }
  }

  // ------------------------------------------------------------------
  // Live Locale Refresh for Auxiliary Dialogs, Settings & Backend State
  // ------------------------------------------------------------------

  let localeRefreshSeq = 0;

  function getCurrentUiLocale() {
    const i18n = typeof window !== "undefined" ? window.StudioI18n : null;
    if (i18n && typeof i18n.locale === "string" && i18n.locale) {
      return i18n.locale;
    }
    return "vi";
  }

  function rerenderOpenVoiceDialogLocalized(nextVoicesData = state.voicesData, { prevCatalogSig = null } = {}) {
    if (!els.voiceDialog || !els.voiceDialog.open || !state.pendingVoiceRole) return;
    const preservedVoiceId = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
    const activeRole = state.pendingVoiceRole;
    syncVoiceDialogContext(activeRole, nextVoicesData, { resetLock: false });
    const nextSig = voiceDialogCatalogSignature(nextVoicesData);
    if (!nextSig || (prevCatalogSig !== null && nextSig !== prevCatalogSig)) {
      populateVoiceDialogSelect(nextVoicesData, preservedVoiceId || activeRole.voice_id);
    }
    refreshClientFeedbackText(els.voiceDialogError);
    renderVoiceDialogTtsInstall(nextVoicesData);
  }

  function rerenderOpenSettingsPageLocalized() {
    if (!isSettingsPageVisible()) return;
    if (state.settingsData) {
      renderSettingsScopeHints();
      renderSettingsReadiness(
        state.settingsData.readiness,
        state.settingsData.usage,
        state.settingsData.ffmpeg,
      );
    } else if (state.status) {
      const fallbackReadiness = (state.projectDetail && state.projectDetail.readiness) || state.status.readiness;
      renderSettingsReadiness(fallbackReadiness, state.status.usage, null);
    }
    if (els.settingsTtsGuidance) {
      els.settingsTtsGuidance.textContent = resolveTtsEngineGuidance(state.settingsData, getSettingsDraftTtsEngine());
    }
    renderSettingsTtsInstall();
    renderSettingsVoiceLibrary();
    refreshClientFeedbackText(els.settingsDetectBundleResult);
    refreshClientFeedbackText(els.settingsProbeAiResult);
    refreshClientFeedbackText(els.settingsProbeTtsResult);
    refreshClientFeedbackText(els.settingsProbeFfmpegResult);
    refreshClientFeedbackText(els.settingsOmniVoicesFeedback);
    refreshClientFeedbackText(els.settingsVoicePreviewFeedback);
    refreshClientFeedbackText(els.settingsSaveStatus);
  }

  function applyLocalizedSettingsRefresh(data, fetchEpoch) {
    if (!data || !isSettingsPageVisible()) return;
    const prevProjectId = state.settingsProjectId;
    const prevRunNumber = normalizePositiveRunNumber(state.settingsProjectRunNumber);
    const nextProjectId = data.project ? data.project.id : null;
    const nextRunNumber = resolveSettingsProjectRunNumber(data, nextProjectId);
    const targetChanged = Boolean(
      prevProjectId !== nextProjectId ||
      (prevRunNumber !== null && nextRunNumber !== null && prevRunNumber !== nextRunNumber),
    );
    if (targetChanged) {
      hydrateSettingsPage(data, {
        preferredTab: state.settingsTab,
        preserveScope: true,
        preserveDrafts: true,
        initialOpen: false,
        syncRoute: false,
      });
      return;
    }
    state.settingsData = data;
    state.settingsProjectId = nextProjectId;
    state.settingsProjectRunNumber = nextRunNumber;
    if (els.settingsLegacyBadge) els.settingsLegacyBadge.hidden = !data.migrated_from_legacy;
    renderSettingsScopeHints();
    const activeEngine = state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "vieneu";
    if (els.settingsTtsGuidance) {
      els.settingsTtsGuidance.textContent = resolveTtsEngineGuidance(data, activeEngine);
    }
    renderSettingsReadiness(data.readiness, data.usage, data.ffmpeg);
    const embeddedInstalls = (data.tts && data.tts.installs && typeof data.tts.installs === "object")
      ? data.tts.installs
      : null;
    const embeddedInstall = (data.tts && (data.tts.install || data.tts.tts_install)) || data.tts_install || null;
    if (embeddedInstalls) {
      for (const engKey of TTS_INSTALL_ENGINES) {
        if (embeddedInstalls[engKey] && typeof embeddedInstalls[engKey] === "object") {
          ingestTtsInstallPayload(embeddedInstalls[engKey], {
            fallbackEngine: engKey,
            fromVoicesEpoch: fetchEpoch,
            fromLocaleRefresh: true,
          });
        }
      }
    } else if (embeddedInstall && typeof embeddedInstall === "object") {
      if (embeddedInstall.engine || embeddedInstall.state) {
        ingestTtsInstallPayload(embeddedInstall, {
          fallbackEngine: activeEngine,
          fromVoicesEpoch: fetchEpoch,
          fromLocaleRefresh: true,
        });
      } else {
        for (const engKey of TTS_INSTALL_ENGINES) {
          if (embeddedInstall[engKey] && typeof embeddedInstall[engKey] === "object") {
            ingestTtsInstallPayload(embeddedInstall[engKey], {
              fallbackEngine: engKey,
              fromVoicesEpoch: fetchEpoch,
              fromLocaleRefresh: true,
            });
          }
        }
      }
    }
    renderSettingsTtsInstall();
  }

  function refreshLocalizedBackendReadOnly(reqSeq, requestedLocale, isStale) {
    if (typeof fetch !== "function") return Promise.resolve();
    const reqOpts = { headers: { "X-Studio-Locale": requestedLocale } };
    const tasks = [];

    if (state.status) {
      tasks.push(
        apiRequest("/api/status", reqOpts)
          .then((data) => {
            if (isStale() || !data) return;
            state.status = data;
            if (typeof renderGlobalReadiness === "function") renderGlobalReadiness();
            if (isSettingsPageVisible() && !state.settingsData) {
              rerenderOpenSettingsPageLocalized();
            }
            if (!state.projectDetail) {
              const reader = typeof readerApi === "function" ? readerApi() : null;
              if (reader && typeof reader.renderEmptyLibrary === "function") {
                reader.renderEmptyLibrary((data && data.max_upload_mb) || 100);
              }
            }
          })
          .catch(() => {}),
      );
    }

    if (Array.isArray(state.projects) && state.projects.length > 0) {
      tasks.push(
        apiRequest("/api/projects", reqOpts)
          .then((data) => {
            if (isStale() || !data) return;
            state.projects = Array.isArray(data.projects) ? data.projects : [];
            if (typeof renderProjectList === "function") renderProjectList();
          })
          .catch(() => {}),
      );
    }

    const detailSnap = state.projectDetail;
    const snapLoadSeq = state.loadRequestSeq;
    const snapVoicesSeq = state.voicesSeq;
    const snapInstallEpoch = state.ttsInstallMutationEpoch;
    const coveredInstallEngines = new Set();

    if (detailSnap && detailSnap.id && !state.scopeTransitioning) {
      const snapProjectId = detailSnap.id;
      const snapVolumeId = detailSnap.selected_volume_id;
      const snapRunNumber = detailSnap.active_run_number;
      const volQuery = buildVolumeQuery(snapVolumeId, getEditionLanguage(detailSnap));

      tasks.push(
        apiRequest(`/api/projects/${encodeURIComponent(snapProjectId)}${volQuery}`, reqOpts)
          .then((freshDetail) => {
            if (isStale() || !freshDetail) return;
            if (state.loadRequestSeq !== snapLoadSeq) return;
            if (!state.projectDetail || state.projectDetail.id !== snapProjectId) return;
            if (state.selectedVolumeId !== snapVolumeId) return;
            if (snapRunNumber !== undefined && freshDetail.active_run_number !== snapRunNumber) return;

            state.projectDetail = freshDetail;
            state.lastJobPhase = freshDetail.job ? freshDetail.job.phase : null;
            state.lastJobStatus = freshDetail.job && typeof freshDetail.job.status === "string" ? freshDetail.job.status : "";
            state.lastJobId = freshDetail.job && typeof freshDetail.job.job_id === "string" ? freshDetail.job.job_id : "";
            state.lastJobChangedCount = freshDetail.job && Array.isArray(freshDetail.job.changed_chapter_ids)
              ? freshDetail.job.changed_chapter_ids.length
              : 0;
            state.lastJobProgressDone = freshDetail.job ? (Number(freshDetail.job.progress_done) || 0) : 0;
            state.lastJobProgressTotal = freshDetail.job ? (Number(freshDetail.job.progress_total) || 0) : 0;
            state.lastJobUpdatedAt = freshDetail.job && typeof freshDetail.job.updated_at === "string" ? freshDetail.job.updated_at : "";
            reconcilePendingPause(freshDetail);

            if (typeof renderVolumeAndChapters === "function") renderVolumeAndChapters(freshDetail);
            const activeChapter = typeof getSelectedChapter === "function" ? getSelectedChapter(freshDetail) : null;
            if (typeof renderReaderHeader === "function") {
              renderReaderHeader(freshDetail, activeChapter, { liveProgress: false });
            }
            if (typeof renderOutputPane === "function") renderOutputPane(freshDetail);

            if (
              els.consentDialog &&
              els.consentDialog.open &&
              state.pendingConsent &&
              state.pendingConsent.projectId === freshDetail.id &&
              freshDetail.consent
            ) {
              state.pendingConsent.dataNotice = freshDetail.consent.data_notice || "";
              state.pendingConsent.costNotice = freshDetail.consent.cost_notice || "";
              renderConsentDialogContent(state.pendingConsent);
            }
          })
          .catch(() => {}),
      );

      if (state.voicesData) {
        const activeVoiceEngine = resolveActiveVoiceEngine(state.voicesData);
        if (activeVoiceEngine) coveredInstallEngines.add(activeVoiceEngine);
        tasks.push(
          apiRequest(`/api/projects/${encodeURIComponent(snapProjectId)}/voices${volQuery}`, reqOpts)
            .then((freshVoices) => {
              if (isStale() || !freshVoices) return;
              if (state.voicesSeq !== snapVoicesSeq || state.loadRequestSeq !== snapLoadSeq) return;
              if (!isViewingScope(snapProjectId, snapVolumeId)) return;

              const prevCatalogSig = voiceDialogCatalogSignature(state.voicesData);
              state.voicesData = freshVoices;
              if (freshVoices.tts_install && typeof freshVoices.tts_install === "object") {
                ingestTtsInstallPayload(freshVoices.tts_install, {
                  fallbackEngine: freshVoices.engine || "",
                  fromVoicesEpoch: snapInstallEpoch,
                  fromLocaleRefresh: true,
                });
              }
              if (typeof renderVoicesList === "function") renderVoicesList(freshVoices);
              if (els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole) {
                const roleKey = state.pendingVoiceRole.role;
                const refreshedRole = Array.isArray(freshVoices.roles)
                  ? freshVoices.roles.find((r) => r && r.role === roleKey)
                  : null;
                if (refreshedRole) state.pendingVoiceRole = refreshedRole;
                rerenderOpenVoiceDialogLocalized(freshVoices, { prevCatalogSig });
              }
            })
            .catch(() => {}),
        );
      }
    }

    if (isSettingsPageVisible()) {
      const snapSettingsProjectId = state.settingsProjectId;
      const settingsQuery = snapSettingsProjectId ? `?project_id=${encodeURIComponent(snapSettingsProjectId)}` : "";
      for (const engKey of TTS_INSTALL_ENGINES) {
        coveredInstallEngines.add(engKey);
      }
      tasks.push(
        apiRequest(`/api/settings${settingsQuery}`, reqOpts)
          .then((freshSettings) => {
            if (isStale() || !freshSettings) return;
            if (!isSettingsPageVisible()) return;
            if (state.settingsProjectId !== snapSettingsProjectId) return;
            applyLocalizedSettingsRefresh(freshSettings, snapInstallEpoch);
          })
          .catch(() => {}),
      );
    }

    if (state.ttsInstallEndpointSupported && !state.ttsInstallEndpointUnavailable) {
      const candidateEngines = new Set();
      const activeEngine = resolveActiveVoiceEngine(state.voicesData);
      if (activeEngine && state.ttsInstallByEngine[activeEngine] && !coveredInstallEngines.has(activeEngine)) {
        candidateEngines.add(activeEngine);
      }
      for (const eng of candidateEngines) {
        if (state.ttsInstallSubmitting[eng]) continue;
        const engSeq = Number(state.ttsInstallSeq[eng]) || 0;
        tasks.push(
          apiRequestWithStatus(`/api/tts/install?engine=${encodeURIComponent(eng)}`, reqOpts)
            .then(({ payload }) => {
              if (isStale() || !payload) return;
              if (state.ttsInstallMutationEpoch !== snapInstallEpoch) return;
              if ((Number(state.ttsInstallSeq[eng]) || 0) !== engSeq) return;
              if (state.ttsInstallSubmitting[eng]) return;
              ingestTtsInstallPayload(payload, {
                fallbackEngine: eng,
                fromVoicesEpoch: snapInstallEpoch,
                fromLocaleRefresh: true,
              });
            })
            .catch(() => {}),
        );
      }
    }

    return Promise.all(tasks);
  }

  function refreshLocalizedAuxiliaryUi() {
    const reqSeq = ++localeRefreshSeq;
    const snapLocaleEpoch = state.localeEpoch;
    const requestedLocale = getCurrentUiLocale();
    const isStale = () => (
      reqSeq !== localeRefreshSeq ||
      state.localeEpoch !== snapLocaleEpoch ||
      getCurrentUiLocale() !== requestedLocale
    );

    if (state.status && typeof renderGlobalReadiness === "function") {
      renderGlobalReadiness();
    }
    if (typeof renderProjectList === "function") {
      renderProjectList();
    }
    if (state.projectDetail) {
      const detail = state.projectDetail;
      const activeChapter = typeof getSelectedChapter === "function" ? getSelectedChapter(detail) : null;
      if (typeof renderVolumeAndChapters === "function") renderVolumeAndChapters(detail);
      if (typeof renderRunsPicker === "function") renderRunsPicker(state.runsData);
      if (typeof renderReaderHeader === "function") {
        renderReaderHeader(detail, activeChapter, { liveProgress: false });
      }
      if (typeof renderOutputPane === "function") renderOutputPane(detail);
      if (state.voicesData && typeof renderVoicesList === "function") {
        renderVoicesList(state.voicesData);
      }
    } else if (state.status) {
      if (typeof renderReaderHeader === "function") renderReaderHeader(null, null);
      if (typeof renderOutputPane === "function") renderOutputPane(null);
      const reader = typeof readerApi === "function" ? readerApi() : null;
      if (reader && typeof reader.renderEmptyLibrary === "function") {
        reader.renderEmptyLibrary((state.status && state.status.max_upload_mb) || 100);
      }
    }

    if (els.consentDialog && els.consentDialog.open && state.pendingConsent) {
      renderConsentDialogContent(state.pendingConsent);
    }
    if (els.uncertainDialog && els.uncertainDialog.open && state.pendingUncertain) {
      renderUncertainDialogContent(state.pendingUncertain);
    }
    if (els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole) {
      rerenderOpenVoiceDialogLocalized(state.voicesData);
    }
    if (isSettingsPageVisible()) {
      rerenderOpenSettingsPageLocalized();
    }
    if (els.omniAddVoiceDialog && els.omniAddVoiceDialog.open) {
      rerenderOpenOmniAddVoiceDialogLocalized();
    }
    if (els.omniDeleteVoiceDialog && els.omniDeleteVoiceDialog.open) {
      rerenderOpenOmniDeleteVoiceDialogLocalized();
    }
    if (window.StoryOmniBatch && typeof window.StoryOmniBatch.rerenderLocalized === "function") {
      window.StoryOmniBatch.rerenderLocalized();
    }

    renderAllTtsInstallSurfaces();

    return refreshLocalizedBackendReadOnly(reqSeq, requestedLocale, isStale);
  }

  // ------------------------------------------------------------------
  // Event Wiring
  // ------------------------------------------------------------------

  function bindDropzone(zoneEl, inputEl, onFile) {
    if (!zoneEl || !inputEl) return;
    zoneEl.addEventListener("click", () => {
      if (!state.busyUpload) inputEl.click();
    });
    zoneEl.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && !state.busyUpload) {
        event.preventDefault();
        inputEl.click();
      }
    });
    zoneEl.addEventListener("dragover", (event) => {
      event.preventDefault();
      zoneEl.classList.add("is-dragover");
    });
    zoneEl.addEventListener("dragleave", () => zoneEl.classList.remove("is-dragover"));
    zoneEl.addEventListener("drop", (event) => {
      event.preventDefault();
      zoneEl.classList.remove("is-dragover");
      const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      if (file) onFile(file);
    });
  }

  function wireEvents() {
    bindDropzone(els.createDropzone, els.importFileInput, (file) => uploadStoryFile(file, "import"));

    if (els.createProjectBtn) {
      els.createProjectBtn.addEventListener("click", () => {
        closeDrawers();
        openModalWithReturnFocus(els.createDialog, { opener: els.createProjectBtn });
      });
    }
    if (els.createChooseFileBtn && els.importFileInput) {
      els.createChooseFileBtn.addEventListener("click", () => {
        if (!state.busyUpload) els.importFileInput.click();
      });
    }
    if (els.createDialogCancelBtn) {
      els.createDialogCancelBtn.addEventListener("click", () => closeModalAndRestoreFocus(els.createDialog));
    }
    if (els.createDialog) {
      els.createDialog.addEventListener("cancel", () => restoreModalOpenerFocus(els.createDialog));
    }

    if (els.importFileInput) {
      els.importFileInput.addEventListener("change", () => {
        const file = els.importFileInput.files && els.importFileInput.files[0];
        if (file) uploadStoryFile(file, "import");
      });
    }

    if (els.appendVolumeBtn) {
      els.appendVolumeBtn.addEventListener("click", () => triggerAppendVolumePicker());
    }
    if (els.appendFileInput) {
      els.appendFileInput.addEventListener("change", () => {
        const file = els.appendFileInput.files && els.appendFileInput.files[0];
        const targetPid = state.pendingAppendProjectId || (state.projectDetail ? state.projectDetail.id : state.selectedProjectId);
        if (file && targetPid) uploadStoryFile(file, "append", targetPid);
      });
    }

    if (els.volumeSelect) {
      els.volumeSelect.addEventListener("change", () => {
        if (!state.selectedProjectId) return;
        const nextVol = parsePositiveVolumeId(els.volumeSelect.value);
        const detail = state.projectDetail;
        const vols = detail && detail.id === state.selectedProjectId && Array.isArray(detail.volumes)
          ? detail.volumes
          : [];
        const isKnownVolume = nextVol !== null && vols.some((v) => v && v.id === nextVol);
        if (!isKnownVolume) {
          if (detail && detail.id === state.selectedProjectId) {
            renderVolumeAndChapters(detail);
          }
          return;
        }
        loadProject(state.selectedProjectId, nextVol, { rememberScope: true }).catch((err) => showToast(err.message, "error"));
      });
    }

    // 5-phase <sakuga-tabs> selection -> display matching external phase panel only (never triggers POST/job/consent)
    if (els.phaseStrip) {
      els.phaseStrip.addEventListener("change", (event) => {
        const detail = state.projectDetail;
        if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
          clearPhaseStripAndPanels();
          return;
        }
        const evDetail = event && event.detail ? event.detail : null;
        let nextPhase = evDetail && typeof evDetail.value === "string" ? evDetail.value : "";
        if (!PHASE_ORDER.includes(nextPhase) && evDetail && Number.isInteger(evDetail.index)) {
          nextPhase = PHASE_ORDER[evDetail.index] || "";
        }
        if (!PHASE_ORDER.includes(nextPhase) && typeof els.phaseStrip.value === "string") {
          nextPhase = els.phaseStrip.value;
        }
        if (!PHASE_ORDER.includes(nextPhase)) return;
        state.selectedPhaseId = nextPhase;
        const pickedPhase = detail.phases.find((p) => p && p.id === nextPhase) || null;
        state.phaseManualTabSelection = !(pickedPhase && pickedPhase.state === "running");
        renderSelectedPhasePanel(detail);
        renderOutputPane(detail);
      });
    }
    if (els.phaseProgress) {
      els.phaseProgress.addEventListener("sakuga:done", () => {
        handlePhaseProgressDone();
      });
    }

    // Output pane primary, Auto switch, local MP3 folder & merged listen
    if (els.primaryActionBtn) {
      els.primaryActionBtn.addEventListener("click", () => handlePrimaryAction());
    }
    if (els.phaseAutoToggle) {
      els.phaseAutoToggle.checked = state.phaseAutoEnabled;
      els.phaseAutoToggle.addEventListener("change", () => {
        state.phaseAutoEnabled = Boolean(els.phaseAutoToggle.checked);
        savePhaseAutoPreference(state.phaseAutoEnabled);
        renderOutputPane(state.projectDetail);
      });
    }
    if (els.openAudioFolderBtn) {
      els.openAudioFolderBtn.addEventListener("click", () => handleOpenAudioFolder());
    }
    if (els.playMergedBtn) {
      els.playMergedBtn.addEventListener("click", () => {
        if (state.projectDetail) playMergedAudio(state.projectDetail);
      });
    }
    if (els.downloadMergedLink) {
      els.downloadMergedLink.addEventListener("click", (event) => {
        handleGuardedAudioDownloadClick(els.downloadMergedLink, event);
      });
    }
    if (els.playPreviousExportBtn) {
      els.playPreviousExportBtn.addEventListener("click", () => {
        if (state.projectDetail) playPreviousExportAudio(state.projectDetail);
      });
    }
    if (els.downloadPreviousExportLink) {
      els.downloadPreviousExportLink.addEventListener("click", (event) => {
        handleGuardedAudioDownloadClick(els.downloadPreviousExportLink, event);
      });
    }
    if (els.editionLanguageSelect) {
      els.editionLanguageSelect.addEventListener("change", () => {
        const detail = state.projectDetail;
        const edition = getDetailEdition(detail);
        if (!detail || !edition || state.editionBusy) return;
        const nextLang = String(els.editionLanguageSelect.value || "").trim().toLowerCase();
        const curLang = getEditionLanguage(detail);
        if (!nextLang || nextLang === curLang) return;
        patchProjectEdition(
          { language: nextLang },
          { toastSuccess: t("Đã chuyển sang bản {language}.", { language: getEditionLanguageLabel(nextLang) }) },
        );
      });
    }
    if (els.editionPurposeSelect) {
      els.editionPurposeSelect.addEventListener("change", () => {
        const detail = state.projectDetail;
        const edition = getDetailEdition(detail);
        if (!detail || !edition || state.editionBusy) return;
        const nextPurpose = String(els.editionPurposeSelect.value || "").trim().toLowerCase();
        const curPurpose = String(edition.purpose || "personal").trim().toLowerCase();
        if (!nextPurpose || nextPurpose === curPurpose) return;
        patchProjectEdition(
          { purpose: nextPurpose },
          {
            toastSuccess: nextPurpose === "commercial"
              ? t("Đã chuyển mục đích bản này sang Để bán.")
              : t("Đã chuyển mục đích bản này sang Nghe cá nhân."),
          },
        );
      });
    }
    if (els.editionTtsEngineSelect) {
      els.editionTtsEngineSelect.addEventListener("change", () => {
        handleEditionEngineChange(els.editionTtsEngineSelect.value);
      });
    }
    if (els.editionSourceEditToggle) {
      els.editionSourceEditToggle.addEventListener("click", () => {
        if (!state.projectDetail || state.editionBusy) return;
        state.editionSourceEditorOpen = !state.editionSourceEditorOpen;
        renderEditionBar(state.projectDetail);
        if (state.editionSourceEditorOpen && els.editionSourceSelect) {
          safeFocus(els.editionSourceSelect);
        }
      });
    }
    if (els.editionSourceSelect) {
      els.editionSourceSelect.addEventListener("change", () => {
        syncEditionSourceControlsState(state.projectDetail);
        if (els.editionSourceSelect.value === "other" && els.editionSourceCustomInput && !els.editionSourceCustomInput.hidden) {
          safeFocus(els.editionSourceCustomInput);
        }
      });
    }
    if (els.editionSourceCustomInput) {
      els.editionSourceCustomInput.addEventListener("input", () => {
        syncEditionSourceControlsState(state.projectDetail);
      });
      els.editionSourceCustomInput.addEventListener("keydown", (event) => {
        if (event && event.key === "Enter") {
          event.preventDefault();
          if (els.editionSourceConfirmBtn && !els.editionSourceConfirmBtn.disabled) {
            els.editionSourceConfirmBtn.click();
          }
        }
      });
    }
    if (els.editionSourceConfirmBtn) {
      els.editionSourceConfirmBtn.addEventListener("click", () => {
        const detail = state.projectDetail;
        const edition = getDetailEdition(detail);
        if (!detail || !edition || state.editionBusy) return;
        const selVal = String((els.editionSourceSelect && els.editionSourceSelect.value) || "").trim();
        const picked = resolveSelectedSourceLanguageCode();
        if (!picked) {
          showToast(
            selVal === "other"
              ? t("Hãy nhập mã ngôn ngữ BCP47 hợp lệ (ví dụ: fr, ar, pt-BR, en-GB, zh-Hant).")
              : t("Hãy chọn ngôn ngữ gốc của tập trước khi xác nhận."),
            "error",
          );
          if (selVal === "other" && els.editionSourceCustomInput) {
            safeFocus(els.editionSourceCustomInput);
          }
          return;
        }
        patchProjectEdition(
          { source_language: picked, source_confirmed: true },
          { toastSuccess: t("Đã xác nhận ngôn ngữ gốc: {language}.", { language: getSourceLanguageLabel(picked) }) },
        );
      });
    }
    if (els.singleVoiceForm) {
      els.singleVoiceForm.addEventListener("submit", handleSingleVoiceConfirmSubmit);
    }
    if (els.singleVoiceCancelBtn) {
      els.singleVoiceCancelBtn.addEventListener("click", () => {
        if (state.singleVoiceBusy) return;
        closeSingleVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.singleVoiceDialog) {
      els.singleVoiceDialog.addEventListener("cancel", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (state.singleVoiceBusy) return;
        closeSingleVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.playerDownloadLink) {
      els.playerDownloadLink.addEventListener("click", (event) => {
        handleGuardedAudioDownloadClick(els.playerDownloadLink, event);
      });
    }

    if (els.runSelect) {
      els.runSelect.addEventListener("change", async () => {
        const detail = state.projectDetail;
        const nextRun = Number(els.runSelect.value);
        if (!detail || !Number.isInteger(nextRun) || nextRun <= 0) return;
        state.revealedChapterActionKey = "";
        state.chapterInclusionReqSeq += 1;
        state.chapterInclusionBusy = false;
        state.chapterInclusionTargetKey = "";
        setPhaseControlsInert(true);
        try {
          const runRes = await apiRequest(`/api/projects/${encodeURIComponent(detail.id)}/runs/select`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ run_number: nextRun, volume_id: detail.selected_volume_id }),
          });
          const rawNextVol = runRes && runRes.detail && runRes.detail.selected_volume_id !== undefined
            ? runRes.detail.selected_volume_id
            : detail.selected_volume_id;
          const nextVol = parsePositiveVolumeId(rawNextVol) ?? undefined;
          const rememberScope = Boolean(
            nextVol !== undefined &&
            loadRememberedVolume(detail.id) !== undefined &&
            nextVol !== detail.selected_volume_id,
          );
          await loadProject(detail.id, nextVol, { silent: true, rememberScope });
          showToast(t("Đã chuyển sang phiên bản #{run}.", { run: nextRun }), "success");
        } catch (err) {
          state.scopeTransitioning = false;
          if (state.projectDetail) {
            renderSelectedPhasePanel(state.projectDetail);
            renderOutputPane(state.projectDetail);
          }
          showToast(err.message, "error");
        }
      });
    }

    // Voice dialog events
    if (els.voiceRefreshCatalogBtn) {
      els.voiceRefreshCatalogBtn.addEventListener("click", () => handleRefreshVoiceCatalog());
    }
    if (els.voiceDialogOmniAddVoiceBtn) {
      els.voiceDialogOmniAddVoiceBtn.addEventListener("click", () => {
        openOmniAddVoiceDialog({ origin: "voice_dialog", opener: els.voiceDialogOmniAddVoiceBtn });
      });
    }
    if (els.sidebarOmniAddVoiceBtn) {
      els.sidebarOmniAddVoiceBtn.addEventListener("click", () => {
        openOmniAddVoiceDialog({ origin: "sidebar", opener: els.sidebarOmniAddVoiceBtn });
      });
    }
    if (window.StoryOmniBatch && typeof window.StoryOmniBatch.init === "function") {
      window.StoryOmniBatch.init({
        apiRequest,
        getCatalogVoices(engine) {
          const entry = getVoiceCatalogEntry(engine || "omnivoice");
          return Array.isArray(entry.voices) ? entry.voices : [];
        },
        upsertVoiceInCatalog,
        ensureVoiceCatalogLoaded,
        invalidateOmniVoiceDetail,
        refreshActiveOmniProjectAfterMutation,
        renderSettingsVoiceLibrary,
        setSettingsOmniFeedback(i18nKey, i18nParams, tone) {
          if (els.settingsOmniVoicesFeedback) {
            setInlineFeedback(els.settingsOmniVoicesFeedback, "", tone || "success", {
              i18nKey,
              i18nParams,
            });
          }
        },
        openModalWithReturnFocus,
        closeModalAndRestoreFocus,
        focusVoiceDialogSelect() {
          if (
            els.voiceDialogSelect &&
            !els.voiceDialogSelect.disabled &&
            (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)
          ) {
            safeFocus(els.voiceDialogSelect);
          } else {
            safeFocus(els.voiceDialogOmniAddVoiceBtn || els.voiceDialogCancelBtn);
          }
        },
        setButtonDisabled,
        showToast,
        safeFocus,
        isOtherMutationBusy() {
          return Boolean(state.omniAddVoiceBusy || state.omniDeleteVoiceBusy);
        },
        onBusyChange() {
          renderSettingsVoiceLibrary();
          renderSidebarOmniAddVoice(state.voicesData);
          syncVoiceDialogOmniRow(state.voicesData);
        },
      });
    }
    if (els.settingsOmniAddVoiceBtn) {
      els.settingsOmniAddVoiceBtn.addEventListener("click", () => {
        openOmniAddVoiceDialog({ origin: "settings", opener: els.settingsOmniAddVoiceBtn });
      });
    }
    if (els.settingsOmniBatchVoiceBtn) {
      els.settingsOmniBatchVoiceBtn.addEventListener("click", () => {
        if (window.StoryOmniBatch && typeof window.StoryOmniBatch.open === "function") {
          window.StoryOmniBatch.open({ origin: "settings", opener: els.settingsOmniBatchVoiceBtn });
        }
      });
    }
    if (els.omniAddSwitchBatchBtn) {
      els.omniAddSwitchBatchBtn.addEventListener("click", () => {
        if (state.omniAddVoiceBusy || isOmniEditMode() || isOmniBatchBusy()) return;
        const origCtx = state.omniAddVoiceOrigin
          ? Object.assign({}, state.omniAddVoiceOrigin)
          : { origin: "settings" };
        const origOpener = dialogOpeners.get(els.omniAddVoiceDialog) || null;
        closeOmniAddVoiceDialog({ restoreFocus: false });
        if (window.StoryOmniBatch && typeof window.StoryOmniBatch.open === "function") {
          window.StoryOmniBatch.open({ originCtx: origCtx, opener: origOpener });
        }
      });
    }
    if (els.settingsOmniEditVoiceBtn) {
      els.settingsOmniEditVoiceBtn.addEventListener("click", () => {
        openOmniEditVoiceDialog({ opener: els.settingsOmniEditVoiceBtn }).catch(() => {});
      });
    }
    if (els.settingsOmniDeleteVoiceBtn) {
      els.settingsOmniDeleteVoiceBtn.addEventListener("click", () => {
        openOmniDeleteVoiceDialog({ opener: els.settingsOmniDeleteVoiceBtn }).catch(() => {});
      });
    }
    if (els.omniAddVoiceForm) {
      els.omniAddVoiceForm.addEventListener("submit", handleOmniAddVoiceSubmit);
    }
    if (els.omniVoiceFiles) {
      for (const item of OMNI_VOICE_EMOTIONS) {
        const fileInput = els.omniVoiceFiles[item.key];
        if (fileInput) {
          fileInput.addEventListener("change", () => {
            if (
              OMNI_OPTIONAL_EMOTIONS.includes(item.key) &&
              getOmniInputFiles(item.key).length > 0 &&
              els.omniVoiceRemoveChecks &&
              els.omniVoiceRemoveChecks[item.key]
            ) {
              els.omniVoiceRemoveChecks[item.key].checked = false;
            }
            updateOmniFileStatus(item.key);
            if (item.key === "neutral") {
              updateOmniPrimaryNeutralControls();
            }
            if (
              state.omniAddVoiceError &&
              (
                state.omniAddVoiceError.kind === "missing_neutral" ||
                state.omniAddVoiceError.kind === "too_many_neutral" ||
                state.omniAddVoiceError.kind === "invalid_audio" ||
                state.omniAddVoiceError.kind === "no_changes"
              )
            ) {
              state.omniAddVoiceError = null;
              renderOmniAddVoiceError();
            }
          });
        }
        const clearBtn = els.omniVoiceClearBtns ? els.omniVoiceClearBtns[item.key] : null;
        if (clearBtn) {
          clearBtn.addEventListener("click", () => {
            if (state.omniAddVoiceBusy) return;
            clearOmniFileInput(item.key);
            updateOmniFileStatus(item.key);
            if (item.key === "neutral") {
              updateOmniPrimaryNeutralControls();
            }
            if (
              state.omniAddVoiceError &&
              (
                state.omniAddVoiceError.kind === "too_many_neutral" ||
                state.omniAddVoiceError.kind === "invalid_audio" ||
                state.omniAddVoiceError.kind === "no_changes"
              )
            ) {
              state.omniAddVoiceError = null;
              renderOmniAddVoiceError();
            }
            safeFocus(fileInput);
          });
        }
      }
    }
    if (els.omniVoiceRemoveChecks) {
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const chk = els.omniVoiceRemoveChecks[emo];
        if (chk) {
          chk.addEventListener("change", () => {
            if (chk.checked) {
              clearOmniFileInput(emo);
            }
            updateOmniFileStatus(emo);
            if (state.omniAddVoiceError && state.omniAddVoiceError.kind === "no_changes") {
              state.omniAddVoiceError = null;
              renderOmniAddVoiceError();
            }
          });
        }
      }
    }
    if (els.omniVoicePrimaryNeutral) {
      els.omniVoicePrimaryNeutral.addEventListener("change", () => {
        if (state.omniAddVoiceError && state.omniAddVoiceError.kind === "no_changes") {
          state.omniAddVoiceError = null;
          renderOmniAddVoiceError();
        }
      });
    }
    if (els.omniVoiceName) {
      els.omniVoiceName.addEventListener("input", () => {
        if (
          state.omniAddVoiceError &&
          (state.omniAddVoiceError.kind === "empty_name" || state.omniAddVoiceError.kind === "no_changes")
        ) {
          state.omniAddVoiceError = null;
          renderOmniAddVoiceError();
        }
      });
    }
    if (els.omniAddVoiceCancelBtn) {
      els.omniAddVoiceCancelBtn.addEventListener("click", () => {
        if (state.omniAddVoiceBusy) return;
        closeOmniAddVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.omniAddVoiceDialog) {
      els.omniAddVoiceDialog.addEventListener("cancel", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (state.omniAddVoiceBusy) return;
        closeOmniAddVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.omniDeleteVoiceForm) {
      els.omniDeleteVoiceForm.addEventListener("submit", handleOmniDeleteVoiceSubmit);
    }
    if (els.omniDeleteVoiceCancelBtn) {
      els.omniDeleteVoiceCancelBtn.addEventListener("click", () => {
        if (state.omniDeleteVoiceBusy) return;
        closeOmniDeleteVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.omniDeleteVoiceDialog) {
      els.omniDeleteVoiceDialog.addEventListener("cancel", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (state.omniDeleteVoiceBusy) return;
        closeOmniDeleteVoiceDialog({ restoreFocus: true });
      });
    }
    if (els.voiceDialogForm) {
      els.voiceDialogForm.addEventListener("submit", handleSaveVoiceDialog);
    }
    if (els.voiceDialogCancelBtn) {
      els.voiceDialogCancelBtn.addEventListener("click", () => {
        cancelPendingVoiceDialogClose();
        state.pendingVoiceRole = null;
        closeModalAndRestoreFocus(els.voiceDialog);
      });
    }
    if (els.voiceDialog) {
      els.voiceDialog.addEventListener("cancel", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        cancelPendingVoiceDialogClose();
        state.pendingVoiceRole = null;
        closeModalAndRestoreFocus(els.voiceDialog);
      });
    }

    // Consent dialog events
    if (els.consentCancelBtn) {
      els.consentCancelBtn.addEventListener("click", () => {
        state.pendingConsent = null;
        closeModalAndRestoreFocus(els.consentDialog);
      });
    }
    if (els.consentDialog) {
      els.consentDialog.addEventListener("cancel", () => {
        state.pendingConsent = null;
        restoreModalOpenerFocus(els.consentDialog);
      });
    }
    if (els.consentConfirmBtn) {
      els.consentConfirmBtn.addEventListener("click", async () => {
        const pending = state.pendingConsent;
        if (!pending || !pending.projectId || !pending.endpoint) {
          state.pendingConsent = null;
          closeModalAndRestoreFocus(els.consentDialog);
          return;
        }
        setButtonDisabled(els.consentConfirmBtn, true);
        setButtonDisabled(els.consentCancelBtn, true);
        try {
          const consentBody = {
            endpoint: pending.endpoint,
            volume_id: pending.volumeId,
          };
          if (pending.model) consentBody.model = pending.model;
          if (Number.isInteger(pending.runNumber) && pending.runNumber > 0) {
            consentBody.expected_run_number = pending.runNumber;
          }
          if (pending.scopeRevision) consentBody.scope_revision = pending.scopeRevision;
          if (pending.language) {
            consentBody.language = pending.language;
            consentBody.expected_language = pending.language;
          }
          if (pending.purpose) {
            consentBody.purpose = pending.purpose;
            consentBody.expected_purpose = pending.purpose;
          }

          const updated = await apiRequest(`/api/projects/${encodeURIComponent(pending.projectId)}/consent`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(consentBody),
          });
          state.pendingConsent = null;
          closeModalAndRestoreFocus(els.consentDialog);
          if (isViewingScope(pending.projectId, pending.volumeId)) {
            state.projectDetail = updated;
            state.selectedVolumeId = updated.selected_volume_id;
            renderOutputPane(updated);
          }
          await startStudioRun({
            projectId: pending.projectId,
            title: pending.title,
            volumes: pending.volumes,
            mode: pending.mode,
            phase: pending.mode === "single" ? pending.phase : null,
            volumeId: pending.volumeId,
            chapterId: pending.chapterId,
            runNumber: pending.runNumber,
            scopeRevision: updated.scope_revision || pending.scopeRevision,
            endpoint: pending.endpoint,
            model: pending.model,
            voiceStrategy: pending.voiceStrategy,
            repairSpeakers: pending.repairSpeakers,
            rerun: Boolean(pending.rerun),
            fromPrimaryAction: Boolean(pending.fromPrimaryAction),
            language: pending.language,
            purpose: pending.purpose,
            editionMode: pending.editionMode,
            skipPreConsent: true,
          });
        } catch (err) {
          if (err && (err.code === "endpoint_mismatch" || err.code === "stale_run" || err.code === "stale_revision")) {
            state.pendingConsent = null;
            closeModalAndRestoreFocus(els.consentDialog);
            if (isViewingScope(pending.projectId, pending.volumeId)) {
              await loadProject(pending.projectId, pending.volumeId, { silent: true, background: true }).catch(() => {});
            }
          }
          showToast(err.message, "error");
        } finally {
          setButtonDisabled(els.consentConfirmBtn, false);
          setButtonDisabled(els.consentCancelBtn, false);
        }
      });
    }

    // Uncertain dialog events (with one-use retry_token)
    if (els.uncertainCancelBtn) {
      els.uncertainCancelBtn.addEventListener("click", () => {
        state.pendingUncertain = null;
        closeModalAndRestoreFocus(els.uncertainDialog);
      });
    }
    if (els.uncertainDialog) {
      els.uncertainDialog.addEventListener("cancel", () => {
        state.pendingUncertain = null;
        restoreModalOpenerFocus(els.uncertainDialog);
      });
    }
    if (els.uncertainConfirmBtn) {
      els.uncertainConfirmBtn.addEventListener("click", async () => {
        const pending = state.pendingUncertain;
        state.pendingUncertain = null;
        closeModalAndRestoreFocus(els.uncertainDialog);
        if (!pending || !pending.projectId || !pending.retryToken) return;
        await startStudioRun({
          projectId: pending.projectId,
          title: pending.title,
          volumes: pending.volumes,
          mode: pending.mode,
          phase: pending.mode === "single" ? pending.phase : null,
          volumeId: pending.volumeId,
          chapterId: pending.chapterId,
          runNumber: pending.runNumber,
          scopeRevision: pending.scopeRevision,
          endpoint: pending.endpoint,
          model: pending.model,
          voiceStrategy: pending.voiceStrategy,
          repairSpeakers: pending.repairSpeakers,
          rerun: Boolean(pending.rerun),
          fromPrimaryAction: Boolean(pending.fromPrimaryAction),
          language: pending.language,
          purpose: pending.purpose,
          editionMode: pending.editionMode,
          retryToken: pending.retryToken,
        });
      });
    }

    // Responsive drawers
    if (els.railToggleBtn) {
      els.railToggleBtn.addEventListener("click", () => toggleLibraryDrawer(els.railToggleBtn));
    }
    if (els.outputToggleBtn) {
      els.outputToggleBtn.addEventListener("click", () => toggleOutputDrawer(els.outputToggleBtn));
    }
    if (els.mobileOutputBtn) {
      els.mobileOutputBtn.addEventListener("click", () => toggleOutputDrawer(els.mobileOutputBtn));
    }
    if (els.drawerBackdrop) {
      els.drawerBackdrop.addEventListener("click", () => {
        closeProjectContextMenu();
        closeDrawers({ restoreFocus: true });
      });
    }

    // Project context menu, rename dialog, delete confirmation dialog & reader chapter inclusion
    if (els.projectTitle) {
      bindProjectContextTriggers(els.projectTitle, () => {
        if (!state.projectDetail || !state.projectDetail.id) return null;
        return resolveProjectContextTarget(
          state.projectDetail.id,
          state.projectDetail.title || state.projectDetail.id,
          els.projectTitle,
        );
      });
    }
    if (els.readerChapterInclusionBtn) {
      els.readerChapterInclusionBtn.addEventListener("click", () => {
        handleChapterInclusionButtonClick(els.readerChapterInclusionBtn);
      });
    }
    if (els.projectContextMenu) {
      els.projectContextMenu.addEventListener("keydown", (event) => {
        if (!event) return;
        const items = [els.projectContextRenameBtn, els.projectContextDeleteBtn].filter(Boolean);
        if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          closeProjectContextMenu({ restoreFocus: true });
          return;
        }
        if (event.key === "Tab") {
          closeProjectContextMenu({ restoreFocus: false });
          return;
        }
        if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Home" || event.key === "End") {
          const enabled = items.filter((item) => !item.disabled);
          if (enabled.length === 0) return;
          event.preventDefault();
          const curIdx = enabled.indexOf(document.activeElement);
          let nextIdx = 0;
          if (event.key === "ArrowDown") nextIdx = curIdx < 0 ? 0 : (curIdx + 1) % enabled.length;
          else if (event.key === "ArrowUp") nextIdx = curIdx < 0 ? enabled.length - 1 : (curIdx - 1 + enabled.length) % enabled.length;
          else if (event.key === "Home") nextIdx = 0;
          else if (event.key === "End") nextIdx = enabled.length - 1;
          safeFocus(enabled[nextIdx]);
        }
      });
    }
    if (els.projectContextRenameBtn) {
      els.projectContextRenameBtn.addEventListener("click", () => {
        const target = state.contextMenuTarget;
        closeProjectContextMenu({ restoreFocus: false });
        if (target && target.id) openProjectRenameDialog(target, target.opener);
      });
    }
    if (els.projectContextDeleteBtn) {
      els.projectContextDeleteBtn.addEventListener("click", () => {
        const target = state.contextMenuTarget;
        closeProjectContextMenu({ restoreFocus: false });
        if (target && target.id) openProjectDeleteDialog(target, target.opener);
      });
    }
    if (els.projectRenameForm) {
      els.projectRenameForm.addEventListener("submit", handleProjectRenameSubmit);
    }
    if (els.projectRenameInput) {
      els.projectRenameInput.addEventListener("keydown", (event) => {
        if (event && event.key === "Enter" && !event.isComposing) {
          event.preventDefault();
          handleProjectRenameSubmit(event);
        }
      });
    }
    if (els.projectRenameCancelBtn) {
      els.projectRenameCancelBtn.addEventListener("click", () => {
        if (state.renameBusy) return;
        state.pendingRenameProject = null;
        closeModalAndRestoreFocus(els.projectRenameDialog);
      });
    }
    if (els.projectRenameDialog) {
      els.projectRenameDialog.addEventListener("cancel", (event) => {
        if (state.renameBusy) {
          if (event && typeof event.preventDefault === "function") event.preventDefault();
          return;
        }
        state.pendingRenameProject = null;
        restoreModalOpenerFocus(els.projectRenameDialog);
      });
    }
    if (els.projectDeleteForm) {
      els.projectDeleteForm.addEventListener("submit", handleProjectDeleteSubmit);
    }
    if (els.projectDeleteCancelBtn) {
      els.projectDeleteCancelBtn.addEventListener("click", () => {
        if (state.deleteBusy) return;
        state.pendingDeleteProject = null;
        closeModalAndRestoreFocus(els.projectDeleteDialog);
      });
    }
    if (els.projectDeleteDialog) {
      els.projectDeleteDialog.addEventListener("cancel", (event) => {
        if (state.deleteBusy) {
          if (event && typeof event.preventDefault === "function") event.preventDefault();
          return;
        }
        state.pendingDeleteProject = null;
        restoreModalOpenerFocus(els.projectDeleteDialog);
      });
    }
    if (typeof document.addEventListener === "function") {
      const suppressSyntheticLongPress = (event) => {
        if (!isSuppressedLongPressEvent(event)) return;
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (event && typeof event.stopImmediatePropagation === "function") event.stopImmediatePropagation();
        if (event && event.type === "click") {
          const pending = state.pendingLongPressRelease;
          if (pending && pending.el && pending.el.dataset) {
            delete pending.el.dataset.suppressClickUntil;
          }
          state.pendingLongPressRelease = null;
        }
      };
      document.addEventListener("mousedown", suppressSyntheticLongPress, true);
      document.addEventListener("mouseup", suppressSyntheticLongPress, true);
      document.addEventListener("click", suppressSyntheticLongPress, true);

      const handleOutsideMenuInteraction = (event) => {
        if (event && event.type === "pointerdown") {
          const pending = state.pendingLongPressRelease;
          if (pending && pending.releasedAt > 0) {
            if (pending.el && pending.el.dataset) {
              delete pending.el.dataset.suppressClickUntil;
            }
            state.pendingLongPressRelease = null;
          }
        }
        if (!els.projectContextMenu || els.projectContextMenu.hidden) return;
        if (event && (event.type === "click" || event.type === "mousedown" || event.type === "mouseup") && isSuppressedLongPressEvent(event)) {
          return;
        }
        if (event && event.type === "click" && Date.now() - state.contextMenuOpenedAt < 180) {
          return;
        }
        const target = event && event.target ? event.target : null;
        if (target && typeof els.projectContextMenu.contains === "function" && els.projectContextMenu.contains(target)) {
          return;
        }
        closeProjectContextMenu({ restoreFocus: false });
      };
      document.addEventListener("pointerdown", handleOutsideMenuInteraction, true);
      document.addEventListener("click", handleOutsideMenuInteraction, true);
    }
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("resize", () => closeProjectContextMenu({ restoreFocus: false }));
    }
    if (els.projectRail && typeof els.projectRail.addEventListener === "function") {
      els.projectRail.addEventListener("scroll", () => closeProjectContextMenu({ restoreFocus: false }), { passive: true });
    }
    const railScrollEl = typeof document.querySelector === "function"
      ? document.querySelector(".rail-projects-scroll")
      : null;
    if (railScrollEl && typeof railScrollEl.addEventListener === "function") {
      railScrollEl.addEventListener("scroll", () => closeProjectContextMenu({ restoreFocus: false }), { passive: true });
    }
    function hasOpenNativeTopLayerPopup(event) {
      if (typeof document.querySelector === "function" && document.querySelector("dialog[open]")) {
        return true;
      }
      const isSelectOpen = (node) => {
        if (!node || typeof node.matches !== "function") return false;
        try {
          return node.matches("select:open");
        } catch (_err) {
          return false;
        }
      };
      if (event && typeof event.composedPath === "function") {
        for (const node of event.composedPath()) {
          if (isSelectOpen(node)) return true;
        }
      }
      if (typeof document.querySelector === "function") {
        try {
          if (document.querySelector("select:open")) return true;
        } catch (_err) {
          // Ignore environments without :open selector support.
        }
      }
      if (typeof document.querySelectorAll === "function") {
        const selects = document.querySelectorAll("sakuga-select");
        for (const host of selects) {
          const inner = host && host.shadowRoot && host.shadowRoot.querySelector("select");
          if (isSelectOpen(inner)) return true;
        }
      }
      return false;
    }

    if (typeof document.addEventListener === "function") {
      document.addEventListener("keydown", (event) => {
        if (event.key === "Tab" && !event.defaultPrevented) {
          if (isSettingsPageVisible()) return;
          const activeDrawer = getActiveDrawer();
          if (!activeDrawer || hasTopLayerOverlayOverDrawer()) return;
          const tabbables = getDrawerTabbables(activeDrawer);
          if (tabbables.length === 0) {
            event.preventDefault();
            safeFocus(activeDrawer);
            return;
          }
          const active = document.activeElement;
          const idx = tabbables.indexOf(active);
          if (!event.shiftKey) {
            if (idx === -1 || idx === tabbables.length - 1) {
              event.preventDefault();
              safeFocus(tabbables[0]);
            }
          } else if (idx <= 0) {
            event.preventDefault();
            safeFocus(tabbables[tabbables.length - 1]);
          }
          return;
        }
        if (event.key === "Escape" && !event.defaultPrevented) {
          if (isSettingsPageVisible()) return;
          if (els.projectContextMenu && !els.projectContextMenu.hidden) {
            event.preventDefault();
            closeProjectContextMenu({ restoreFocus: true });
            return;
          }
          if (hasOpenNativeTopLayerPopup(event)) return;
          const libOpen = els.libraryDrawer && els.libraryDrawer.classList.contains("is-drawer-open");
          const outOpen = els.outputPane && els.outputPane.classList.contains("is-drawer-open");
          if (libOpen || outOpen) {
            event.preventDefault();
            closeDrawers({ restoreFocus: true });
            return;
          }
          if (state.revealedChapterActionKey && state.projectDetail) {
            const activeChapter = getSelectedChapter(state.projectDetail);
            if (activeChapter && activeChapter.included !== false) {
              state.revealedChapterActionKey = "";
              syncChapterInclusionBars(state.projectDetail, activeChapter);
            }
          }
        }
      });
      document.addEventListener("focusin", (event) => {
        if (isSettingsPageVisible()) return;
        const activeDrawer = getActiveDrawer();
        if (!activeDrawer || hasTopLayerOverlayOverDrawer()) return;
        const target = event && event.target ? event.target : null;
        if (!target || typeof activeDrawer.contains !== "function") return;
        if (activeDrawer.contains(target)) return;
        if (els.toastBanner && typeof els.toastBanner.contains === "function" && els.toastBanner.contains(target)) {
          return;
        }
        focusFirstInDrawer(activeDrawer);
      });
    }
    if (typeof window.matchMedia === "function") {
      const desktopMq = window.matchMedia("(min-width: 1020px)");
      if (typeof desktopMq.addEventListener === "function") {
        desktopMq.addEventListener("change", (evt) => {
          if (evt.matches) closeDrawers();
        });
      }
      const tabletMq = window.matchMedia("(min-width: 768px)");
      if (typeof tabletMq.addEventListener === "function") {
        tabletMq.addEventListener("change", (evt) => {
          if (evt.matches && els.libraryDrawer && els.libraryDrawer.classList.contains("is-drawer-open")) {
            closeDrawers();
          }
        });
      }
    }

    // Skip link focuses active main region without mutating hash routes
    if (els.skipLink) {
      els.skipLink.addEventListener("click", (event) => {
        if (event && typeof event.preventDefault === "function") event.preventDefault();
        if (isSettingsPageVisible()) {
          safeFocus(els.settingsContent || els.setupTitle || els.settingsPage);
        } else {
          safeFocus(els.readerPane || els.projectTitle);
        }
      });
    }

    // Dedicated Settings page triggers, navigation & bindings
    if (els.openSetupBtn) {
      els.openSetupBtn.addEventListener("click", () => {
        closeDrawers();
        openSettingsPage(null, { opener: els.openSetupBtn });
      });
    }
    if (els.mobileSetupBtn) {
      els.mobileSetupBtn.addEventListener("click", () => {
        closeDrawers();
        openSettingsPage(null, { opener: els.mobileSetupBtn });
      });
    }
    if (els.setupCloseBtn) {
      els.setupCloseBtn.addEventListener("click", () => {
        leaveSettingsPageView({ restoreFocus: true, syncHistory: "auto" });
      });
    }
    if (els.setupRefreshBtn) {
      els.setupRefreshBtn.addEventListener("click", () => {
        openSettingsPage(state.settingsTab, { isRefresh: true, syncHistory: "none", focusPage: false });
      });
    }
    if (els.settingsForm) {
      els.settingsForm.addEventListener("submit", handleSaveSettings);
    }
    if (els.settingsTabs) {
      // The first snapshot may suggest another tab. Keep the current one once
      // the user focuses a field or activates a control in the visible panel.
      const keepActiveTabDuringLoad = () => {
        if (!state.settingsData) state.settingsUserSelectedTab = true;
      };
      els.settingsTabs.addEventListener("focusin", keepActiveTabDuringLoad);
      els.settingsTabs.addEventListener("click", keepActiveTabDuringLoad, true);
      els.settingsTabs.addEventListener("change", () => {
        const prevTab = state.settingsTab;
        const nextTab = normalizeSettingsTab(els.settingsTabs.value || "ai");
        state.settingsUserSelectedTab = true;
        state.settingsTab = nextTab;
        if (prevTab === "tts" && nextTab !== "tts") {
          stopSettingsVoicePreview({ clearError: true });
        }
        if (isSettingsPageVisible()) {
          syncSettingsTabInHistory(nextTab);
        }
        if (state.settingsTab === "tts") {
          renderSettingsTtsInstall();
          maybeFetchTtsInstallForSettings(state.settingsTtsEngine);
          renderSettingsVoiceLibrary();
          const targetEngine = state.settingsTtsEngineDirty || state.settingsData || state.settingsSavedTtsEngine
            ? getSettingsDraftTtsEngine()
            : "";
          ensureVoiceCatalogLoaded(targetEngine).catch(() => {});
        }
      });
    }
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("popstate", handleLocationRouteChange);
      window.addEventListener("hashchange", handleLocationRouteChange);
    }

    const aiBindings = [
      [els.settingsBaseUrl, "base_url", "input", () => els.settingsBaseUrl.value],
      [els.settingsModel, "model", "input", () => els.settingsModel.value],
      [els.settingsMode, "mode", "change", () => els.settingsMode.value],
      [els.settingsReasoning, "reasoning_effort", "change", () => els.settingsReasoning.value],
      [els.settingsConcurrency, "chapter_concurrency", "input", () => els.settingsConcurrency.value],
      [els.settingsStreaming, "streaming", "change", () => Boolean(els.settingsStreaming.checked)],
      [els.settingsInputRate, "input_rate", "input", () => els.settingsInputRate.value],
      [els.settingsOutputRate, "output_rate", "input", () => els.settingsOutputRate.value],
      [els.settingsAlsoGlobal, "also_global", "change", () => Boolean(els.settingsAlsoGlobal.checked)],
    ];
    for (const [node, fieldName, evtType, getter] of aiBindings) {
      if (node) node.addEventListener(evtType, () => markAiFieldDirty(fieldName, getter()));
    }
    if (els.settingsApiKey) {
      els.settingsApiKey.addEventListener("input", () => markAiSecretDirty());
    }
    if (els.settingsClearApiKey) {
      els.settingsClearApiKey.addEventListener("change", () => {
        els.settingsApiKey.disabled = Boolean(els.settingsClearApiKey.checked);
        if (els.settingsClearApiKey.checked) els.settingsApiKey.value = "";
        markAiSecretDirty();
      });
    }
    if (els.settingsScopeProject) {
      els.settingsScopeProject.addEventListener("change", () => {
        if (els.settingsScopeProject.checked) applySettingsScope("project");
      });
    }
    if (els.settingsScopeGlobal) {
      els.settingsScopeGlobal.addEventListener("change", () => {
        if (els.settingsScopeGlobal.checked) applySettingsScope("global");
      });
    }

    const ttsBindings = [
      [els.settingsTtsPython, "python", "input", () => (els.settingsTtsPython.value || "").trim()],
      [els.settingsTtsModel, "model", "input", () => (els.settingsTtsModel.value || "").trim()],
      [els.settingsTtsDevice, "device", "change", () => (els.settingsTtsDevice.value === "cuda" ? "cuda" : "cpu")],
      [els.settingsTtsHfCache, "hf_cache", "input", () => (els.settingsTtsHfCache.value || "").trim()],
    ];
    for (const [node, fieldName, evtType, getter] of ttsBindings) {
      if (node) node.addEventListener(evtType, () => markTtsFieldDirty(fieldName, getter()));
    }
    if (els.settingsTtsEngine) {
      els.settingsTtsEngine.addEventListener("change", () => {
        rememberCurrentTtsDraft();
        state.settingsTtsEngineDirty = true;
        stopSettingsVoicePreview({ clearError: true });
        setInlineFeedback(els.settingsProbeTtsResult, "");
        setInlineFeedback(els.settingsOmniVoicesFeedback, "");
        loadTtsEngineFields(els.settingsTtsEngine.value);
        renderSettingsTtsInstall();
        maybeFetchTtsInstallForSettings(els.settingsTtsEngine.value);
        renderSettingsVoiceLibrary();
        ensureVoiceCatalogLoaded(getSettingsDraftTtsEngine()).catch(() => {});
      });
    }
    if (els.settingsVoicePreviewBtn) {
      els.settingsVoicePreviewBtn.addEventListener("click", () => {
        handleSettingsVoicePreviewClick().catch(() => {});
      });
    }
    if (els.settingsVoicePreviewStopBtn) {
      els.settingsVoicePreviewStopBtn.addEventListener("click", () => {
        stopSettingsVoicePreview({ clearError: true });
      });
    }
    if (els.settingsVoiceLibraryList) {
      els.settingsVoiceLibraryList.addEventListener("keydown", (event) => {
        const key = event && event.key ? event.key : "";
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(key)) return;
        const engine = getSettingsDraftTtsEngine();
        const entry = getVoiceCatalogEntry(engine);
        const voices = entry.status === "ready" && Array.isArray(entry.voices) ? entry.voices : [];
        if (voices.length === 0) return;
        event.preventDefault();
        const currentId = getSelectedSettingsVoiceId(engine);
        let idx = voices.findIndex((v) => v && v.id === currentId);
        if (idx < 0) idx = 0;
        if (key === "ArrowDown") {
          idx = (idx + 1) % voices.length;
        } else if (key === "ArrowUp") {
          idx = (idx - 1 + voices.length) % voices.length;
        } else if (key === "Home") {
          idx = 0;
        } else if (key === "End") {
          idx = voices.length - 1;
        }
        if (voices[idx]) {
          selectSettingsVoice(engine, voices[idx].id, { focusRow: true });
        }
      });
    }
    if (els.settingsTtsAutodetectBtn) {
      els.settingsTtsAutodetectBtn.addEventListener("click", () => {
        const data = state.settingsData;
        const eng = state.settingsTtsEngine || els.settingsTtsEngine.value || "vieneu";
        const installed = data && data.tts && data.tts.installed && data.tts.installed[eng];
        if (!installed || (!installed.python && !installed.model)) {
          setInlineFeedback(els.settingsDetectBundleResult, "", "warning", {
            i18nKey: "Không tự tìm thấy bộ giọng {engine} trong thư mục runtime mặc định.",
            i18nParams: { engine: eng },
          });
          return;
        }
        state.settingsTtsDrafts[eng] = {
          dirty: new Set(["python", "model", "device", "hf_cache"]),
          python: installed.python || "",
          model: installed.model || "",
          device: installed.device || "cpu",
          hf_cache: eng === "vieneu" ? (installed.hf_cache || "") : "",
        };
        loadTtsEngineFields(eng);
        setInlineFeedback(els.settingsDetectBundleResult, "", "success", {
          i18nKey: "Đã điền đường dẫn mặc định cho {engine}. Bấm Lưu cài đặt để áp dụng.",
          i18nParams: { engine: eng },
        });
      });
    }

    if (els.settingsDetectBundleBtn) els.settingsDetectBundleBtn.addEventListener("click", () => handleDetectBundle());
    if (els.settingsProbeAiBtn) els.settingsProbeAiBtn.addEventListener("click", () => handleProbeAi());
    if (els.settingsProbeTtsBtn) els.settingsProbeTtsBtn.addEventListener("click", () => handleProbeTts());
    if (els.settingsProbeFfmpegBtn) els.settingsProbeFfmpegBtn.addEventListener("click", () => handleProbeFfmpeg());
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("pagehide", () => {
        stopAllTtsInstallPolls();
        stopSettingsVoicePreview({ clearError: true });
      });
    }
  }

  // ------------------------------------------------------------------
  // Bootstrap
  // ------------------------------------------------------------------

  async function bootstrap() {
    const reader = readerApi();
    if (reader && typeof reader.init === "function") {
      reader.init({
        apiRequest,
        onPlaySpan: (spanId) => {
          const player = playerApi();
          if (!player) return;
          const curTrack = player.getState().track;
          if (curTrack && curTrack.kind === "merged" && state.projectDetail) {
            const activeCh = getSelectedChapter(state.projectDetail);
            if (activeCh && activeCh.audio_ready && activeCh.audio_url && !activeCh.audio_stale) {
              syncPlayerForChapter(state.projectDetail, activeCh, { autoplay: true, preferChapter: true });
              return;
            }
          }
          player.playSpan(spanId);
        },
        onRunContinue: () => handlePrimaryAction(),
        onRepairSpeakers: (projectId, chapterId) => runSpeakerRepair(projectId, chapterId),
        onOpenCreate: () => openModalWithReturnFocus(els.createDialog, { opener: els.createProjectBtn }),
        onSentenceMutated: handleSentenceMutated,
        showToast,
      });
    }

    const player = playerApi();
    if (player && typeof player.init === "function") {
      player.init({
        apiRequest,
        onActiveCue: (cue, opts) => {
          const r = readerApi();
          if (r) r.setActiveCue(cue, opts);
        },
        onTimelineLoaded: (meta) => {
          if (!meta || meta.kind !== "chapter" || meta.chapterId === null || meta.chapterId === undefined) {
            return;
          }
          const r = readerApi();
          if (r) r.setTimelineMeta(meta);
        },
        onError: (msg) => showToast(msg, "error"),
        onStaleTrack: (track) => {
          handleStaleOrBrokenAudioTrack(track, { isAudioError: false });
        },
        onAudioError: (track) => {
          handleStaleOrBrokenAudioTrack(track, { isAudioError: true });
        },
      });
    }

    wireEvents();

    const initialHash = typeof window !== "undefined" && window.location ? window.location.hash : "";
    const initialRoute = parseAppHash(initialHash);
    const bootedOnSettings = initialRoute.view === "settings" && !initialRoute.isAnchor;
    if (bootedOnSettings) {
      enterSettingsPageView({
        preferredTab: initialRoute.subtarget || initialRoute.tab,
        syncHistory: "replace",
        focusPage: true,
      });
    } else {
      if (!initialRoute.isAnchor) {
        writeHistoryState(
          "replaceState",
          { studioRoute: "studio", pageToken: NAV_PAGE_TOKEN },
          buildStudioUrl(),
          "",
        );
      }
      syncViewAccessibilityMeta();
    }

    try {
      await Promise.all([refreshStatus(), refreshProjects()]);
      // Background read-only preload of saved active engine voice catalog on initial Studio boot (even with 0 projects).
      preloadSavedEngineVoiceCatalog().catch(() => {});
      let lastId = null;
      try {
        lastId = window.localStorage.getItem("story_audiobook_last_project");
      } catch (_err) {
        lastId = null;
      }
      let initialProjectId = null;
      if (lastId && state.projects.some((p) => p.id === lastId)) {
        initialProjectId = lastId;
      } else if (state.projects.length > 0) {
        initialProjectId = state.projects[0].id;
      }

      if (initialProjectId) {
        state.selectedProjectId = initialProjectId;
      } else {
        renderEmptyWorkspace();
      }

      const bootTasks = [];
      if (initialProjectId) {
        bootTasks.push(openProjectWithRememberedVolume(initialProjectId, { silent: true }));
      }
      if (bootedOnSettings && isSettingsPageVisible()) {
        const bootTab = state.settingsUserSelectedTab
          ? state.settingsTab
          : (initialRoute.subtarget || initialRoute.tab);
        bootTasks.push(
          openSettingsPage(bootTab, {
            isRefresh: false,
            syncHistory: "none",
            focusPage: false,
          }),
        );
      }
      if (bootTasks.length > 0) {
        await Promise.all(bootTasks);
      }
      schedulePolling();
      for (const rememberedEngine of loadRememberedInstallingEngines()) {
        if (!state.ttsInstallPollTimers[rememberedEngine]) {
          fetchTtsInstallStatus(rememberedEngine, { fromPoll: true }).catch(() => {});
        }
      }
    } catch (err) {
      showToast(err.message || t("Không thể kết nối máy chủ web cục bộ."), "error");
    }
  }

  bootstrap();
})();
