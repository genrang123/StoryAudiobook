import {
  PHASE_ORDER,
  callAction,
  composeRefCallbacks,
  createNativeInteropRef,
  getEventDetail,
  getSessionActions,
  getSessionState,
  resolveEl,
  translate,
} from "./shared.js";

/**
 * Feature event bindings for the 5-phase strip & progress custom event,
 * output pane primary/auto/folder/export actions, edition bar & source language
 * confirmation, single-voice confirmation dialog, consent dialog, and uncertain
 * retry dialog.
 */
export function createWorkspaceAndOutputEventBindings(session) {
  const handlePhaseStripChange = (event) => {
    const state = getSessionState(session);
    if (!state) return;
    const detail = state.projectDetail;
    if (!detail || !Array.isArray(detail.phases) || detail.phases.length === 0) {
      callAction(session, "clearPhaseStripAndPanels");
      return;
    }
    const stripEl = resolveEl(session, "phaseStrip", "phase-strip", event);
    const evDetail = getEventDetail(event);
    let nextPhase = evDetail && typeof evDetail.value === "string" ? evDetail.value : "";
    if (!PHASE_ORDER.includes(nextPhase) && evDetail && Number.isInteger(evDetail.index)) {
      nextPhase = PHASE_ORDER[evDetail.index] || "";
    }
    if (!PHASE_ORDER.includes(nextPhase) && stripEl && typeof stripEl.value === "string") {
      nextPhase = stripEl.value;
    }
    if (!PHASE_ORDER.includes(nextPhase)) return;

    state.selectedPhaseId = nextPhase;
    const pickedPhase = detail.phases.find((p) => p && p.id === nextPhase) || null;
    state.phaseManualTabSelection = !(pickedPhase && pickedPhase.state === "running");
    callAction(session, "renderSelectedPhasePanel", detail);
    callAction(session, "renderOutputPane", detail);
  };

  const handlePhaseProgressDone = () => {
    callAction(session, "handlePhaseProgressDone");
  };

  const handlePrimaryActionClick = () => {
    callAction(session, "handlePrimaryAction");
  };

  const handlePhaseAutoToggleChange = (event) => {
    const state = getSessionState(session);
    if (!state) return;
    const toggleEl = resolveEl(session, "phaseAutoToggle", "phase-auto-toggle", event);
    const enabled = Boolean(toggleEl && toggleEl.checked);
    if (typeof getSessionActions(session).setPhaseAutoEnabled === "function") {
      callAction(session, "setPhaseAutoEnabled", enabled);
    } else {
      state.phaseAutoEnabled = enabled;
      callAction(session, "savePhaseAutoPreference", state.phaseAutoEnabled);
      callAction(session, "renderOutputPane", state.projectDetail);
    }
  };

  const syncPhaseAutoToggleInitialState = (node) => {
    const state = getSessionState(session);
    if (!node || !state) return;
    const desired = Boolean(state.phaseAutoEnabled);
    const isUpgraded = Boolean(
      typeof customElements !== "undefined" &&
      typeof customElements.get === "function" &&
      customElements.get("sakuga-toggle"),
    );
    if (isUpgraded) {
      node.checked = desired;
      return;
    }
    if (typeof node.toggleAttribute === "function") {
      node.toggleAttribute("checked", desired);
    }
    if ("checked" in node) {
      node.checked = desired;
    }
  };

  const handleOpenAudioFolderClick = () => {
    callAction(session, "handleOpenAudioFolder");
  };

  const handlePlayMergedClick = () => {
    const state = getSessionState(session);
    if (state && state.projectDetail) {
      callAction(session, "playMergedAudio", state.projectDetail);
    }
  };

  const handleDownloadMergedClick = (event) => {
    const anchor = resolveEl(session, "downloadMergedLink", "download-merged-link", event);
    callAction(session, "handleGuardedAudioDownloadClick", anchor, event);
  };

  const handlePlayPreviousExportClick = () => {
    const state = getSessionState(session);
    if (state && state.projectDetail) {
      callAction(session, "playPreviousExportAudio", state.projectDetail);
    }
  };

  const handleDownloadPreviousExportClick = (event) => {
    const anchor = resolveEl(session, "downloadPreviousExportLink", "download-previous-export-link", event);
    callAction(session, "handleGuardedAudioDownloadClick", anchor, event);
  };

  const handlePlayerDownloadClick = (event) => {
    const anchor = resolveEl(session, "playerDownloadLink", "player-download-link", event);
    callAction(session, "handleGuardedAudioDownloadClick", anchor, event);
  };

  const handleEditionLanguageChange = (event) => {
    const state = getSessionState(session);
    if (!state) return;
    const detail = state.projectDetail;
    const edition = callAction(session, "getDetailEdition", detail);
    if (!detail || !edition || state.editionBusy) return;
    const selectEl = resolveEl(session, "editionLanguageSelect", "edition-language-select", event);
    const nextLang = String((selectEl && selectEl.value) || "").trim().toLowerCase();
    const curLang = callAction(session, "getEditionLanguage", detail);
    if (!nextLang || nextLang === curLang) return;
    callAction(
      session,
      "patchProjectEdition",
      { language: nextLang },
      {
        toastSuccess: translate(session, "Đã chuyển sang bản {language}.", {
          language: callAction(session, "getEditionLanguageLabel", nextLang),
        }),
      },
    );
  };

  const handleEditionPurposeChange = (event) => {
    const state = getSessionState(session);
    if (!state) return;
    const detail = state.projectDetail;
    const edition = callAction(session, "getDetailEdition", detail);
    if (!detail || !edition || state.editionBusy) return;
    const selectEl = resolveEl(session, "editionPurposeSelect", "edition-purpose-select", event);
    const nextPurpose = String((selectEl && selectEl.value) || "").trim().toLowerCase();
    const curPurpose = String(edition.purpose || "personal").trim().toLowerCase();
    if (!nextPurpose || nextPurpose === curPurpose) return;
    callAction(
      session,
      "patchProjectEdition",
      { purpose: nextPurpose },
      {
        toastSuccess: nextPurpose === "commercial"
          ? translate(session, "Đã chuyển mục đích bản này sang Để bán.")
          : translate(session, "Đã chuyển mục đích bản này sang Nghe cá nhân."),
      },
    );
  };

  const handleEditionTtsEngineChange = (event) => {
    const selectEl = resolveEl(session, "editionTtsEngineSelect", "edition-tts-engine-select", event);
    callAction(session, "handleEditionEngineChange", selectEl ? selectEl.value : "");
  };

  const handleEditionSourceEditToggleClick = () => {
    const state = getSessionState(session);
    if (!state || !state.projectDetail || state.editionBusy) return;
    state.editionSourceEditorOpen = !state.editionSourceEditorOpen;
    callAction(session, "renderEditionBar", state.projectDetail);
    const sourceSelect = resolveEl(session, "editionSourceSelect", "edition-source-select");
    if (state.editionSourceEditorOpen && sourceSelect) {
      callAction(session, "safeFocus", sourceSelect);
    }
  };

  const handleEditionSourceSelectChange = (event) => {
    const state = getSessionState(session);
    const selectEl = resolveEl(session, "editionSourceSelect", "edition-source-select", event);
    const customInput = resolveEl(session, "editionSourceCustomInput", "edition-source-custom-input");
    callAction(session, "syncEditionSourceControlsState", state ? state.projectDetail : null);
    if (selectEl && selectEl.value === "other" && customInput && !customInput.hidden) {
      callAction(session, "safeFocus", customInput);
    }
  };

  const handleEditionSourceCustomInput = () => {
    const state = getSessionState(session);
    callAction(session, "syncEditionSourceControlsState", state ? state.projectDetail : null);
  };

  const handleEditionSourceCustomKeyDown = (event) => {
    if (event && event.key === "Enter") {
      if (typeof event.preventDefault === "function") event.preventDefault();
      const confirmBtn = resolveEl(session, "editionSourceConfirmBtn", "edition-source-confirm-btn");
      if (confirmBtn && !confirmBtn.disabled) {
        confirmBtn.click();
      }
    }
  };

  const handleEditionSourceConfirmClick = () => {
    const state = getSessionState(session);
    if (!state) return;
    const detail = state.projectDetail;
    const edition = callAction(session, "getDetailEdition", detail);
    if (!detail || !edition || state.editionBusy) return;
    const sourceSelect = resolveEl(session, "editionSourceSelect", "edition-source-select");
    const customInput = resolveEl(session, "editionSourceCustomInput", "edition-source-custom-input");
    const selVal = String((sourceSelect && sourceSelect.value) || "").trim();
    const picked = callAction(session, "resolveSelectedSourceLanguageCode");
    if (!picked) {
      callAction(
        session,
        "showToast",
        selVal === "other"
          ? translate(session, "Hãy nhập mã ngôn ngữ BCP47 hợp lệ (ví dụ: fr, ar, pt-BR, en-GB, zh-Hant).")
          : translate(session, "Hãy chọn ngôn ngữ gốc của tập trước khi xác nhận."),
        "error",
      );
      if (selVal === "other" && customInput) {
        callAction(session, "safeFocus", customInput);
      }
      return;
    }
    callAction(
      session,
      "patchProjectEdition",
      { source_language: picked, source_confirmed: true },
      {
        toastSuccess: translate(session, "Đã xác nhận ngôn ngữ gốc: {language}.", {
          language: callAction(session, "getSourceLanguageLabel", picked),
        }),
      },
    );
  };

  const handleSingleVoiceFormSubmit = (event) => {
    callAction(session, "handleSingleVoiceConfirmSubmit", event);
  };

  const handleSingleVoiceCancelClick = () => {
    const state = getSessionState(session);
    if (state && state.singleVoiceBusy) return;
    callAction(session, "closeSingleVoiceDialog", { restoreFocus: true });
  };

  const handleSingleVoiceDialogCancel = (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const state = getSessionState(session);
    if (state && state.singleVoiceBusy) return;
    callAction(session, "closeSingleVoiceDialog", { restoreFocus: true });
  };

  const handleConsentCancelClick = () => {
    const state = getSessionState(session);
    if (state) state.pendingConsent = null;
    const dialog = resolveEl(session, "consentDialog", "consent-dialog");
    callAction(session, "closeModalAndRestoreFocus", dialog);
  };

  const handleConsentDialogCancel = () => {
    const state = getSessionState(session);
    if (state) state.pendingConsent = null;
    const dialog = resolveEl(session, "consentDialog", "consent-dialog");
    callAction(session, "restoreModalOpenerFocus", dialog);
  };

  const handleConsentConfirmClick = async () => {
    const state = getSessionState(session);
    if (!state) return;
    const consentDialog = resolveEl(session, "consentDialog", "consent-dialog");
    const confirmBtn = resolveEl(session, "consentConfirmBtn", "consent-confirm-btn");
    const cancelBtn = resolveEl(session, "consentCancelBtn", "consent-cancel-btn");
    const pending = state.pendingConsent;

    if (!pending || !pending.projectId || !pending.endpoint) {
      state.pendingConsent = null;
      callAction(session, "closeModalAndRestoreFocus", consentDialog);
      return;
    }

    callAction(session, "setButtonDisabled", confirmBtn, true);
    callAction(session, "setButtonDisabled", cancelBtn, true);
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

      const updated = await callAction(
        session,
        "apiRequest",
        `/api/projects/${encodeURIComponent(pending.projectId)}/consent`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(consentBody),
        },
      );
      state.pendingConsent = null;
      callAction(session, "closeModalAndRestoreFocus", consentDialog);
      if (callAction(session, "isViewingScope", pending.projectId, pending.volumeId)) {
        state.projectDetail = updated;
        state.selectedVolumeId = updated.selected_volume_id;
        callAction(session, "renderOutputPane", updated);
      }
      await callAction(session, "startStudioRun", {
        projectId: pending.projectId,
        title: pending.title,
        volumes: pending.volumes,
        mode: pending.mode,
        phase: pending.mode === "single" ? pending.phase : null,
        volumeId: pending.volumeId,
        chapterId: pending.chapterId,
        runNumber: pending.runNumber,
        scopeRevision: (updated && updated.scope_revision) || pending.scopeRevision,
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
        callAction(session, "closeModalAndRestoreFocus", consentDialog);
        if (callAction(session, "isViewingScope", pending.projectId, pending.volumeId)) {
          const reload = callAction(session, "loadProject", pending.projectId, pending.volumeId, {
            silent: true,
            background: true,
          });
          if (reload && typeof reload.catch === "function") {
            await reload.catch(() => {});
          }
        }
      }
      callAction(session, "showToast", err && err.message ? err.message : String(err), "error");
    } finally {
      callAction(session, "setButtonDisabled", confirmBtn, false);
      callAction(session, "setButtonDisabled", cancelBtn, false);
    }
  };

  const handleUncertainCancelClick = () => {
    const state = getSessionState(session);
    if (state) state.pendingUncertain = null;
    const dialog = resolveEl(session, "uncertainDialog", "uncertain-dialog");
    callAction(session, "closeModalAndRestoreFocus", dialog);
  };

  const handleUncertainDialogCancel = () => {
    const state = getSessionState(session);
    if (state) state.pendingUncertain = null;
    const dialog = resolveEl(session, "uncertainDialog", "uncertain-dialog");
    callAction(session, "restoreModalOpenerFocus", dialog);
  };

  const handleUncertainConfirmClick = async () => {
    const state = getSessionState(session);
    if (!state) return;
    const dialog = resolveEl(session, "uncertainDialog", "uncertain-dialog");
    const pending = state.pendingUncertain;
    state.pendingUncertain = null;
    callAction(session, "closeModalAndRestoreFocus", dialog);
    if (!pending || !pending.projectId || !pending.retryToken) return;
    await callAction(session, "startStudioRun", {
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
  };

  return {
    phaseStrip: {
      onChange: handlePhaseStripChange,
      ref: createNativeInteropRef([{ type: "change", handler: handlePhaseStripChange }]),
    },
    phaseProgress: {
      ref: createNativeInteropRef([
        { type: "sakuga:done", always: true, handler: handlePhaseProgressDone },
      ]),
    },
    primaryActionBtn: {
      onClick: handlePrimaryActionClick,
      ref: createNativeInteropRef([{ type: "click", handler: handlePrimaryActionClick }]),
    },
    phaseAutoToggle: {
      onChange: handlePhaseAutoToggleChange,
      ref: composeRefCallbacks(
        syncPhaseAutoToggleInitialState,
        createNativeInteropRef([{ type: "change", handler: handlePhaseAutoToggleChange }]),
      ),
    },
    openAudioFolderBtn: {
      onClick: handleOpenAudioFolderClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOpenAudioFolderClick }]),
    },
    playMergedBtn: {
      onClick: handlePlayMergedClick,
      ref: createNativeInteropRef([{ type: "click", handler: handlePlayMergedClick }]),
    },
    downloadMergedLink: {
      onClick: handleDownloadMergedClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleDownloadMergedClick }]),
    },
    playPreviousExportBtn: {
      onClick: handlePlayPreviousExportClick,
      ref: createNativeInteropRef([{ type: "click", handler: handlePlayPreviousExportClick }]),
    },
    downloadPreviousExportLink: {
      onClick: handleDownloadPreviousExportClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleDownloadPreviousExportClick }]),
    },
    playerDownloadLink: {
      onClick: handlePlayerDownloadClick,
      ref: createNativeInteropRef([{ type: "click", handler: handlePlayerDownloadClick }]),
    },
    editionLanguageSelect: {
      onChange: handleEditionLanguageChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleEditionLanguageChange }]),
    },
    editionPurposeSelect: {
      onChange: handleEditionPurposeChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleEditionPurposeChange }]),
    },
    editionTtsEngineSelect: {
      onChange: handleEditionTtsEngineChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleEditionTtsEngineChange }]),
    },
    editionSourceEditToggle: {
      onClick: handleEditionSourceEditToggleClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleEditionSourceEditToggleClick }]),
    },
    editionSourceSelect: {
      onChange: handleEditionSourceSelectChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleEditionSourceSelectChange }]),
    },
    editionSourceCustomInput: {
      onInput: handleEditionSourceCustomInput,
      onKeyDown: handleEditionSourceCustomKeyDown,
      ref: createNativeInteropRef([
        { type: "input", handler: handleEditionSourceCustomInput },
        { type: "keydown", handler: handleEditionSourceCustomKeyDown },
      ]),
    },
    editionSourceConfirmBtn: {
      onClick: handleEditionSourceConfirmClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleEditionSourceConfirmClick }]),
    },
    singleVoiceForm: {
      onSubmit: handleSingleVoiceFormSubmit,
      ref: createNativeInteropRef([{ type: "submit", handler: handleSingleVoiceFormSubmit }]),
    },
    singleVoiceCancelBtn: {
      onClick: handleSingleVoiceCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSingleVoiceCancelClick }]),
    },
    singleVoiceDialog: {
      onCancel: handleSingleVoiceDialogCancel,
    },
    consentCancelBtn: {
      onClick: handleConsentCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleConsentCancelClick }]),
    },
    consentDialog: {
      onCancel: handleConsentDialogCancel,
    },
    consentConfirmBtn: {
      onClick: handleConsentConfirmClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleConsentConfirmClick }]),
    },
    uncertainCancelBtn: {
      onClick: handleUncertainCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleUncertainCancelClick }]),
    },
    uncertainDialog: {
      onCancel: handleUncertainDialogCancel,
    },
    uncertainConfirmBtn: {
      onClick: handleUncertainConfirmClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleUncertainConfirmClick }]),
    },
  };
}
