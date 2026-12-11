import {
  OMNI_EMOTION_KEYS,
  OMNI_OPTIONAL_EMOTIONS,
  callAction,
  createCheckableInputEventProps,
  createNativeInteropRef,
  getBatchController,
  getDialogOpeners,
  getSessionActions,
  getSessionDoc,
  getSessionEls,
  getSessionState,
  resolveEl,
} from "./shared.js";

function resolveOmniEmotionMapEl(session, mapKey, emotion, idPrefix, event) {
  const els = getSessionEls(session);
  const map = els && els[mapKey];
  if (map && map[emotion]) return map[emotion];
  if (event && event.currentTarget) return event.currentTarget;
  const doc = getSessionDoc(session);
  if (doc && typeof doc.getElementById === "function") {
    return doc.getElementById(`${idPrefix}${emotion}`);
  }
  return null;
}

/**
 * Initialize the optional OmniVoice batch controller bridge with session callbacks.
 * Returns a cleanup function for React `useEffect` lifecycle ownership.
 */
export function installOmniBatchBridge(session) {
  if (!session) return () => {};
  const batch = getBatchController(session);
  if (!batch || typeof batch.init !== "function") {
    return () => {};
  }
  const actions = getSessionActions(session);

  batch.init({
    apiRequest: (...args) => callAction(session, "apiRequest", ...args),
    getCatalogVoices(engine) {
      const entry = callAction(session, "getVoiceCatalogEntry", engine || "omnivoice");
      return entry && Array.isArray(entry.voices) ? entry.voices : [];
    },
    upsertVoiceInCatalog: (...args) => callAction(session, "upsertVoiceInCatalog", ...args),
    ensureVoiceCatalogLoaded: (...args) => callAction(session, "ensureVoiceCatalogLoaded", ...args),
    invalidateOmniVoiceDetail: (...args) => callAction(session, "invalidateOmniVoiceDetail", ...args),
    refreshActiveOmniProjectAfterMutation: (...args) =>
      callAction(session, "refreshActiveOmniProjectAfterMutation", ...args),
    renderSettingsVoiceLibrary: (...args) => callAction(session, "renderSettingsVoiceLibrary", ...args),
    setSettingsOmniFeedback(i18nKey, i18nParams, tone) {
      const feedbackEl = resolveEl(session, "settingsOmniVoicesFeedback", "settings-omni-voices-feedback");
      if (feedbackEl) {
        callAction(session, "setInlineFeedback", feedbackEl, "", tone || "success", {
          i18nKey,
          i18nParams,
        });
      }
    },
    openModalWithReturnFocus: (...args) => callAction(session, "openModalWithReturnFocus", ...args),
    closeModalAndRestoreFocus: (...args) => callAction(session, "closeModalAndRestoreFocus", ...args),
    focusVoiceDialogSelect() {
      const selectEl = resolveEl(session, "voiceDialogSelect", "voice-dialog-select");
      const choiceField = resolveEl(session, "voiceDialogChoiceField", "voice-dialog-choice-field");
      const omniAddBtn = resolveEl(session, "voiceDialogOmniAddVoiceBtn", "voice-dialog-omni-add-voice-btn");
      const cancelBtn = resolveEl(session, "voiceDialogCancelBtn", "voice-dialog-cancel-btn");
      if (selectEl && !selectEl.disabled && (!choiceField || !choiceField.hidden)) {
        callAction(session, "safeFocus", selectEl);
      } else {
        callAction(session, "safeFocus", omniAddBtn || cancelBtn);
      }
    },
    setButtonDisabled: (...args) => callAction(session, "setButtonDisabled", ...args),
    showToast: (...args) => callAction(session, "showToast", ...args),
    safeFocus: (...args) => callAction(session, "safeFocus", ...args),
    isOtherMutationBusy() {
      const state = getSessionState(session);
      return Boolean(state && (state.omniAddVoiceBusy || state.omniDeleteVoiceBusy));
    },
    onBusyChange() {
      const state = getSessionState(session);
      callAction(session, "renderSettingsVoiceLibrary");
      callAction(session, "renderSidebarOmniAddVoice", state ? state.voicesData : null);
      callAction(session, "syncVoiceDialogOmniRow", state ? state.voicesData : null);
    },
    ...(typeof actions.t === "function" ? { t: actions.t } : {}),
  });

  return () => {
    if (typeof batch.dispose === "function") {
      batch.dispose();
    }
  };
}

/**
 * Feature event bindings for Voice Assignment dialog, OmniVoice CRUD dialogs,
 * emotion audio file inputs/clears/remove checkboxes, and OmniVoice batch triggers.
 */
export function createVoiceAndOmniEventBindings(session) {
  const handleVoiceRefreshCatalogClick = () => {
    callAction(session, "handleRefreshVoiceCatalog");
  };

  const handleVoiceDialogOmniAddClick = (event) => {
    const opener = resolveEl(session, "voiceDialogOmniAddVoiceBtn", "voice-dialog-omni-add-voice-btn", event);
    callAction(session, "openOmniAddVoiceDialog", { origin: "voice_dialog", opener });
  };

  const handleSidebarOmniAddClick = (event) => {
    const opener = resolveEl(session, "sidebarOmniAddVoiceBtn", "sidebar-omni-add-voice-btn", event);
    callAction(session, "openOmniAddVoiceDialog", { origin: "sidebar", opener });
  };

  const handleSettingsOmniAddClick = (event) => {
    const opener = resolveEl(session, "settingsOmniAddVoiceBtn", "settings-omni-add-voice-btn", event);
    callAction(session, "openOmniAddVoiceDialog", { origin: "settings", opener });
  };

  const handleSettingsOmniBatchClick = (event) => {
    const batch = getBatchController(session);
    if (batch && typeof batch.open === "function") {
      const opener = resolveEl(session, "settingsOmniBatchVoiceBtn", "settings-omni-batch-voice-btn", event);
      batch.open({ origin: "settings", opener });
    }
  };

  const handleOmniAddSwitchBatchClick = () => {
    const state = getSessionState(session);
    if (
      (state && state.omniAddVoiceBusy) ||
      callAction(session, "isOmniEditMode") ||
      callAction(session, "isOmniBatchBusy")
    ) {
      return;
    }
    const origCtx = state && state.omniAddVoiceOrigin
      ? Object.assign({}, state.omniAddVoiceOrigin)
      : { origin: "settings" };
    const dialog = resolveEl(session, "omniAddVoiceDialog", "omni-add-voice-dialog");
    const openers = getDialogOpeners(session);
    const origOpener = (openers && dialog ? openers.get(dialog) : null) || null;
    callAction(session, "closeOmniAddVoiceDialog", { restoreFocus: false });
    const batch = getBatchController(session);
    if (batch && typeof batch.open === "function") {
      batch.open({ originCtx: origCtx, opener: origOpener });
    }
  };

  const handleSettingsOmniEditClick = (event) => {
    const opener = resolveEl(session, "settingsOmniEditVoiceBtn", "settings-omni-edit-voice-btn", event);
    const promise = callAction(session, "openOmniEditVoiceDialog", { opener });
    if (promise && typeof promise.catch === "function") {
      promise.catch(() => {});
    }
  };

  const handleSettingsOmniDeleteClick = (event) => {
    const opener = resolveEl(session, "settingsOmniDeleteVoiceBtn", "settings-omni-delete-voice-btn", event);
    const promise = callAction(session, "openOmniDeleteVoiceDialog", { opener });
    if (promise && typeof promise.catch === "function") {
      promise.catch(() => {});
    }
  };

  const handleOmniAddVoiceFormSubmit = (event) => {
    callAction(session, "handleOmniAddVoiceSubmit", event);
  };

  const omniVoiceFiles = {};
  const omniVoiceClearBtns = {};
  for (const emotion of OMNI_EMOTION_KEYS) {
    const onFileChange = () => {
      const state = getSessionState(session);
      const files = callAction(session, "getOmniInputFiles", emotion);
      const hasFiles = Array.isArray(files) && files.length > 0;
      const shouldUncheckRemove = Boolean(OMNI_OPTIONAL_EMOTIONS.includes(emotion) && hasFiles);
      callAction(session, "updateOmniFileStatus", emotion, { uncheckRemove: shouldUncheckRemove });
      if (emotion === "neutral") {
        callAction(session, "updateOmniPrimaryNeutralControls");
      }
      if (
        state &&
        state.omniAddVoiceError &&
        (
          state.omniAddVoiceError.kind === "missing_neutral" ||
          state.omniAddVoiceError.kind === "too_many_neutral" ||
          state.omniAddVoiceError.kind === "invalid_audio" ||
          state.omniAddVoiceError.kind === "no_changes"
        )
      ) {
        state.omniAddVoiceError = null;
        callAction(session, "renderOmniAddVoiceError");
      }
    };

    omniVoiceFiles[emotion] = {
      onChange: onFileChange,
      ref: createNativeInteropRef([{ type: "change", handler: onFileChange }]),
    };

    const onClearClick = () => {
      const state = getSessionState(session);
      if (state && state.omniAddVoiceBusy) return;
      callAction(session, "clearOmniFileInput", emotion);
      callAction(session, "updateOmniFileStatus", emotion);
      if (emotion === "neutral") {
        callAction(session, "updateOmniPrimaryNeutralControls");
      }
      if (
        state &&
        state.omniAddVoiceError &&
        (
          state.omniAddVoiceError.kind === "too_many_neutral" ||
          state.omniAddVoiceError.kind === "invalid_audio" ||
          state.omniAddVoiceError.kind === "no_changes"
        )
      ) {
        state.omniAddVoiceError = null;
        callAction(session, "renderOmniAddVoiceError");
      }
      const fileInput = resolveOmniEmotionMapEl(session, "omniVoiceFiles", emotion, "omni-voice-file-");
      callAction(session, "safeFocus", fileInput);
    };

    omniVoiceClearBtns[emotion] = {
      onClick: onClearClick,
      ref: createNativeInteropRef([{ type: "click", handler: onClearClick }]),
    };
  }

  const omniVoiceRemoveChecks = {};
  for (const emotion of OMNI_OPTIONAL_EMOTIONS) {
    const onRemoveChange = (event) => {
      const state = getSessionState(session);
      const chk = resolveOmniEmotionMapEl(
        session,
        "omniVoiceRemoveChecks",
        emotion,
        "omni-voice-remove-",
        event,
      );
      if (chk && chk.checked) {
        callAction(session, "clearOmniFileInput", emotion);
      }
      callAction(session, "updateOmniFileStatus", emotion);
      if (state && state.omniAddVoiceError && state.omniAddVoiceError.kind === "no_changes") {
        state.omniAddVoiceError = null;
        callAction(session, "renderOmniAddVoiceError");
      }
    };

    omniVoiceRemoveChecks[emotion] = createCheckableInputEventProps(onRemoveChange);
  }

  const handleOmniVoicePrimaryNeutralChange = () => {
    const state = getSessionState(session);
    if (state && state.omniAddVoiceError && state.omniAddVoiceError.kind === "no_changes") {
      state.omniAddVoiceError = null;
      callAction(session, "renderOmniAddVoiceError");
    }
  };

  const handleOmniVoiceNameInput = () => {
    const state = getSessionState(session);
    if (
      state &&
      state.omniAddVoiceError &&
      (state.omniAddVoiceError.kind === "empty_name" || state.omniAddVoiceError.kind === "no_changes")
    ) {
      state.omniAddVoiceError = null;
      callAction(session, "renderOmniAddVoiceError");
    }
  };

  const handleOmniLanguageToggle = (code, checked) => {
    callAction(session, "toggleOmniAddVoiceLanguage", code, checked);
  };

  const handleOmniAddVoiceCancelClick = () => {
    const state = getSessionState(session);
    if (state && state.omniAddVoiceBusy) return;
    callAction(session, "closeOmniAddVoiceDialog", { restoreFocus: true });
  };

  const handleOmniAddVoiceDialogCancel = (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const state = getSessionState(session);
    if (state && state.omniAddVoiceBusy) return;
    callAction(session, "closeOmniAddVoiceDialog", { restoreFocus: true });
  };

  const handleOmniDeleteVoiceFormSubmit = (event) => {
    callAction(session, "handleOmniDeleteVoiceSubmit", event);
  };

  const handleOmniDeleteVoiceCancelClick = () => {
    const state = getSessionState(session);
    if (state && state.omniDeleteVoiceBusy) return;
    callAction(session, "closeOmniDeleteVoiceDialog", { restoreFocus: true });
  };

  const handleOmniDeleteVoiceDialogCancel = (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const state = getSessionState(session);
    if (state && state.omniDeleteVoiceBusy) return;
    callAction(session, "closeOmniDeleteVoiceDialog", { restoreFocus: true });
  };

  const handleVoiceDialogFormSubmit = (event) => {
    callAction(session, "handleSaveVoiceDialog", event);
  };

  const handleVoiceDialogCancelClick = () => {
    const state = getSessionState(session);
    callAction(session, "cancelPendingVoiceDialogClose");
    if (state) state.pendingVoiceRole = null;
    const dialog = resolveEl(session, "voiceDialog", "voice-dialog");
    callAction(session, "closeModalAndRestoreFocus", dialog);
  };

  const handleVoiceDialogCancel = (event) => {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const state = getSessionState(session);
    callAction(session, "cancelPendingVoiceDialogClose");
    if (state) state.pendingVoiceRole = null;
    const dialog = resolveEl(session, "voiceDialog", "voice-dialog");
    callAction(session, "closeModalAndRestoreFocus", dialog);
  };

  return {
    voiceRefreshCatalogBtn: {
      onClick: handleVoiceRefreshCatalogClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleVoiceRefreshCatalogClick }]),
    },
    voiceDialogOmniAddVoiceBtn: {
      onClick: handleVoiceDialogOmniAddClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleVoiceDialogOmniAddClick }]),
    },
    sidebarOmniAddVoiceBtn: {
      onClick: handleSidebarOmniAddClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSidebarOmniAddClick }]),
    },
    settingsOmniAddVoiceBtn: {
      onClick: handleSettingsOmniAddClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsOmniAddClick }]),
    },
    settingsOmniBatchVoiceBtn: {
      onClick: handleSettingsOmniBatchClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsOmniBatchClick }]),
    },
    omniAddSwitchBatchBtn: {
      onClick: handleOmniAddSwitchBatchClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOmniAddSwitchBatchClick }]),
    },
    settingsOmniEditVoiceBtn: {
      onClick: handleSettingsOmniEditClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsOmniEditClick }]),
    },
    settingsOmniDeleteVoiceBtn: {
      onClick: handleSettingsOmniDeleteClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsOmniDeleteClick }]),
    },
    omniAddVoiceForm: {
      onSubmit: handleOmniAddVoiceFormSubmit,
      ref: createNativeInteropRef([{ type: "submit", handler: handleOmniAddVoiceFormSubmit }]),
    },
    omniVoiceFiles,
    omniVoiceClearBtns,
    omniVoiceRemoveChecks,
    omniVoicePrimaryNeutral: {
      onChange: handleOmniVoicePrimaryNeutralChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleOmniVoicePrimaryNeutralChange }]),
    },
    omniVoiceName: {
      onInput: handleOmniVoiceNameInput,
      ref: createNativeInteropRef([{ type: "input", handler: handleOmniVoiceNameInput }]),
    },
    onToggleOmniLanguage: handleOmniLanguageToggle,
    omniAddVoiceCancelBtn: {
      onClick: handleOmniAddVoiceCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOmniAddVoiceCancelClick }]),
    },
    omniAddVoiceDialog: {
      onCancel: handleOmniAddVoiceDialogCancel,
    },
    omniDeleteVoiceForm: {
      onSubmit: handleOmniDeleteVoiceFormSubmit,
      ref: createNativeInteropRef([{ type: "submit", handler: handleOmniDeleteVoiceFormSubmit }]),
    },
    omniDeleteVoiceCancelBtn: {
      onClick: handleOmniDeleteVoiceCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOmniDeleteVoiceCancelClick }]),
    },
    omniDeleteVoiceDialog: {
      onCancel: handleOmniDeleteVoiceDialogCancel,
    },
    voiceDialogForm: {
      onSubmit: handleVoiceDialogFormSubmit,
      ref: createNativeInteropRef([{ type: "submit", handler: handleVoiceDialogFormSubmit }]),
    },
    voiceDialogCancelBtn: {
      onClick: handleVoiceDialogCancelClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleVoiceDialogCancelClick }]),
    },
    voiceDialog: {
      onCancel: handleVoiceDialogCancel,
    },
  };
}
