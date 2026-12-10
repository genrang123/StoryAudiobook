import {
  callAction,
  createCheckableInputEventProps,
  createNativeInteropRef,
  getSessionState,
  resolveEl,
} from "./shared.js";

/**
 * Feature event bindings for the dedicated Settings page: navigation triggers,
 * settings tabs (including in-flight tab lock guard), AI fields & scope toggle,
 * TTS fields, engine switcher, voice library keyboard navigation & preview,
 * bundle detection, and AI/TTS/FFmpeg probes.
 */
export function createSettingsEventBindings(session) {
  const handleOpenSetupClick = (event) => {
    const opener = resolveEl(session, "openSetupBtn", "open-setup-btn", event);
    callAction(session, "closeDrawers");
    callAction(session, "openSettingsPage", null, { opener });
  };

  const handleMobileSetupClick = (event) => {
    const opener = resolveEl(session, "mobileSetupBtn", "mobile-setup-btn", event);
    callAction(session, "closeDrawers");
    callAction(session, "openSettingsPage", null, { opener });
  };

  const handleSetupCloseClick = () => {
    callAction(session, "leaveSettingsPageView", { restoreFocus: true, syncHistory: "auto" });
  };

  const handleSetupRefreshClick = () => {
    const state = getSessionState(session);
    callAction(session, "openSettingsPage", state ? state.settingsTab : "ai", {
      isRefresh: true,
      syncHistory: "none",
      focusPage: false,
    });
  };

  const handleSettingsFormSubmit = (event) => {
    callAction(session, "handleSaveSettings", event);
  };

  // The first snapshot may suggest another tab. Keep the current one once
  // the user focuses a field or activates a control in the visible panel.
  const keepActiveTabDuringLoad = () => {
    const state = getSessionState(session);
    if (state && !state.settingsData) {
      state.settingsUserSelectedTab = true;
    }
  };

  const handleSettingsTabsChange = (event) => {
    const state = getSessionState(session);
    if (!state) return;
    const tabsEl = resolveEl(session, "settingsTabs", "settings-tabs", event);
    const prevTab = state.settingsTab;
    const rawVal = (tabsEl && tabsEl.value) || "ai";
    const nextTab = callAction(session, "normalizeSettingsTab", rawVal) || "ai";
    state.settingsUserSelectedTab = true;
    state.settingsTab = nextTab;
    if (session && session.settingsPresentation) {
      session.settingsPresentation.patchSection("page", { tab: nextTab });
    }

    if (prevTab === "tts" && nextTab !== "tts") {
      callAction(session, "stopSettingsVoicePreview", { clearError: true });
    }
    if (callAction(session, "isSettingsPageVisible")) {
      callAction(session, "syncSettingsTabInHistory", nextTab);
    }
    if (state.settingsTab === "tts") {
      callAction(session, "renderSettingsTtsInstall");
      callAction(session, "maybeFetchTtsInstallForSettings", state.settingsTtsEngine);
      callAction(session, "renderSettingsVoiceLibrary");
      const targetEngine = state.settingsTtsEngineDirty || state.settingsData || state.settingsSavedTtsEngine
        ? callAction(session, "getSettingsDraftTtsEngine")
        : "";
      const promise = callAction(session, "ensureVoiceCatalogLoaded", targetEngine);
      if (promise && typeof promise.catch === "function") {
        promise.catch(() => {});
      }
    }
  };

  const bindAiInputField = (elKey, id, fieldName) => {
    const handler = (event) => {
      const node = resolveEl(session, elKey, id, event);
      callAction(session, "markAiFieldDirty", fieldName, node ? node.value : "");
    };
    return {
      onInput: handler,
      ref: createNativeInteropRef([{ type: "input", handler }]),
    };
  };

  const bindAiChangeField = (elKey, id, fieldName, isBoolean = false) => {
    const handler = (event) => {
      const node = resolveEl(session, elKey, id, event);
      const val = isBoolean ? Boolean(node && node.checked) : (node ? node.value : "");
      callAction(session, "markAiFieldDirty", fieldName, val);
    };
    return {
      onChange: handler,
      ref: createNativeInteropRef([{ type: "change", handler }]),
    };
  };

  const handleSettingsApiKeyInput = () => {
    callAction(session, "markAiSecretDirty");
  };

  const handleSettingsClearApiKeyChange = () => {
    callAction(session, "markAiSecretDirty");
  };

  const handleSettingsScopeProjectChange = (event) => {
    const node = resolveEl(session, "settingsScopeProject", "settings-scope-project", event);
    if (node && node.checked) {
      callAction(session, "applySettingsScope", "project");
    }
  };

  const handleSettingsScopeGlobalChange = (event) => {
    const node = resolveEl(session, "settingsScopeGlobal", "settings-scope-global", event);
    if (node && node.checked) {
      callAction(session, "applySettingsScope", "global");
    }
  };

  const bindTtsTrimmedInputField = (elKey, id, fieldName) => {
    const handler = (event) => {
      const node = resolveEl(session, elKey, id, event);
      callAction(session, "markTtsFieldDirty", fieldName, ((node && node.value) || "").trim());
    };
    return {
      onInput: handler,
      ref: createNativeInteropRef([{ type: "input", handler }]),
    };
  };

  const handleSettingsTtsDeviceChange = (event) => {
    const node = resolveEl(session, "settingsTtsDevice", "settings-tts-device", event);
    callAction(session, "markTtsFieldDirty", "device", node && node.value === "cuda" ? "cuda" : "cpu");
  };

  const handleSettingsTtsEngineChange = (event) => {
    const state = getSessionState(session);
    const engineEl = resolveEl(session, "settingsTtsEngine", "settings-tts-engine", event);
    const nextEngine = engineEl ? engineEl.value : "";
    callAction(session, "rememberCurrentTtsDraft");
    if (state) state.settingsTtsEngineDirty = true;
    callAction(session, "stopSettingsVoicePreview", { clearError: true });
    callAction(
      session,
      "setInlineFeedback",
      resolveEl(session, "settingsProbeTtsResult", "settings-probe-tts-result"),
      "",
    );
    callAction(
      session,
      "setInlineFeedback",
      resolveEl(session, "settingsOmniVoicesFeedback", "settings-omni-voices-feedback"),
      "",
    );
    callAction(session, "loadTtsEngineFields", nextEngine);
    callAction(session, "renderSettingsTtsInstall");
    callAction(session, "maybeFetchTtsInstallForSettings", nextEngine);
    callAction(session, "renderSettingsVoiceLibrary");
    const promise = callAction(
      session,
      "ensureVoiceCatalogLoaded",
      callAction(session, "getSettingsDraftTtsEngine"),
    );
    if (promise && typeof promise.catch === "function") {
      promise.catch(() => {});
    }
  };

  const handleSettingsVoicePreviewClick = () => {
    const promise = callAction(session, "handleSettingsVoicePreviewClick");
    if (promise && typeof promise.catch === "function") {
      promise.catch(() => {});
    }
  };

  const handleSettingsVoicePreviewStopClick = () => {
    callAction(session, "stopSettingsVoicePreview", { clearError: true });
  };

  const handleSettingsVoiceLibraryKeyDown = (event) => {
    const key = event && event.key ? event.key : "";
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(key)) return;
    const engine = callAction(session, "getSettingsDraftTtsEngine");
    const entry = callAction(session, "getVoiceCatalogEntry", engine);
    const voices = entry && entry.status === "ready" && Array.isArray(entry.voices) ? entry.voices : [];
    if (voices.length === 0) return;
    if (typeof event.preventDefault === "function") event.preventDefault();

    const currentId = callAction(session, "getSelectedSettingsVoiceId", engine);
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
      callAction(session, "selectSettingsVoice", engine, voices[idx].id, { focusRow: true });
    }
  };

  const handleSettingsTtsAutodetectClick = () => {
    const state = getSessionState(session);
    if (!state) return;
    const data = state.settingsData;
    const engineEl = resolveEl(session, "settingsTtsEngine", "settings-tts-engine");
    const eng = state.settingsTtsEngine || (engineEl && engineEl.value) || "vieneu";
    const installed = data && data.tts && data.tts.installed && data.tts.installed[eng];
    const resultEl = resolveEl(session, "settingsDetectBundleResult", "settings-detect-bundle-result");
    if (!installed || (!installed.python && !installed.model)) {
      callAction(session, "setInlineFeedback", resultEl, "", "warning", {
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
    callAction(session, "loadTtsEngineFields", eng);
    callAction(session, "setInlineFeedback", resultEl, "", "success", {
      i18nKey: "Đã điền đường dẫn mặc định cho {engine}. Bấm Lưu cài đặt để áp dụng.",
      i18nParams: { engine: eng },
    });
  };

  const handleDetectBundleClick = () => callAction(session, "handleDetectBundle");
  const handleProbeAiClick = () => callAction(session, "handleProbeAi");
  const handleProbeTtsClick = () => callAction(session, "handleProbeTts");
  const handleProbeFfmpegClick = () => callAction(session, "handleProbeFfmpeg");

  return {
    openSetupBtn: {
      onClick: handleOpenSetupClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleOpenSetupClick }]),
    },
    mobileSetupBtn: {
      onClick: handleMobileSetupClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleMobileSetupClick }]),
    },
    setupCloseBtn: {
      onClick: handleSetupCloseClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSetupCloseClick }]),
    },
    setupRefreshBtn: {
      onClick: handleSetupRefreshClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSetupRefreshClick }]),
    },
    settingsForm: {
      onSubmit: handleSettingsFormSubmit,
      ref: createNativeInteropRef([{ type: "submit", handler: handleSettingsFormSubmit }]),
    },
    settingsTabs: {
      onFocus: keepActiveTabDuringLoad,
      onClickCapture: keepActiveTabDuringLoad,
      onChange: handleSettingsTabsChange,
      ref: createNativeInteropRef([
        { type: "focusin", handler: keepActiveTabDuringLoad },
        { type: "click", options: true, handler: keepActiveTabDuringLoad },
        { type: "change", handler: handleSettingsTabsChange },
      ]),
    },
    // AI settings controls
    settingsBaseUrl: bindAiInputField("settingsBaseUrl", "settings-base-url", "base_url"),
    settingsModel: bindAiInputField("settingsModel", "settings-model", "model"),
    settingsMode: bindAiChangeField("settingsMode", "settings-mode", "mode", false),
    settingsReasoning: bindAiChangeField("settingsReasoning", "settings-reasoning", "reasoning_effort", false),
    settingsConcurrency: bindAiInputField("settingsConcurrency", "settings-concurrency", "chapter_concurrency"),
    settingsStreaming: bindAiChangeField("settingsStreaming", "settings-streaming", "streaming", true),
    settingsInputRate: bindAiInputField("settingsInputRate", "settings-input-rate", "input_rate"),
    settingsOutputRate: bindAiInputField("settingsOutputRate", "settings-output-rate", "output_rate"),
    settingsAlsoGlobal: bindAiChangeField("settingsAlsoGlobal", "settings-also-global", "also_global", true),
    settingsApiKey: {
      onInput: handleSettingsApiKeyInput,
      ref: createNativeInteropRef([{ type: "input", handler: handleSettingsApiKeyInput }]),
    },
    settingsClearApiKey: {
      onChange: handleSettingsClearApiKeyChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleSettingsClearApiKeyChange }]),
    },
    settingsScopeProject: createCheckableInputEventProps(handleSettingsScopeProjectChange),
    settingsScopeGlobal: createCheckableInputEventProps(handleSettingsScopeGlobalChange),
    settingsProbeAiBtn: {
      onClick: handleProbeAiClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleProbeAiClick }]),
    },
    // TTS & FFmpeg settings controls
    settingsTtsPython: bindTtsTrimmedInputField("settingsTtsPython", "settings-tts-python", "python"),
    settingsTtsModel: bindTtsTrimmedInputField("settingsTtsModel", "settings-tts-model", "model"),
    settingsTtsDevice: {
      onChange: handleSettingsTtsDeviceChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleSettingsTtsDeviceChange }]),
    },
    settingsTtsHfCache: bindTtsTrimmedInputField("settingsTtsHfCache", "settings-tts-hf-cache", "hf_cache"),
    settingsTtsEngine: {
      onChange: handleSettingsTtsEngineChange,
      ref: createNativeInteropRef([{ type: "change", handler: handleSettingsTtsEngineChange }]),
    },
    settingsVoicePreviewBtn: {
      onClick: handleSettingsVoicePreviewClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsVoicePreviewClick }]),
    },
    settingsVoicePreviewStopBtn: {
      onClick: handleSettingsVoicePreviewStopClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsVoicePreviewStopClick }]),
    },
    settingsVoiceLibraryList: {
      onKeyDown: handleSettingsVoiceLibraryKeyDown,
      ref: createNativeInteropRef([{ type: "keydown", handler: handleSettingsVoiceLibraryKeyDown }]),
    },
    settingsTtsAutodetectBtn: {
      onClick: handleSettingsTtsAutodetectClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleSettingsTtsAutodetectClick }]),
    },
    settingsDetectBundleBtn: {
      onClick: handleDetectBundleClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleDetectBundleClick }]),
    },
    settingsProbeTtsBtn: {
      onClick: handleProbeTtsClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleProbeTtsClick }]),
    },
    settingsProbeFfmpegBtn: {
      onClick: handleProbeFfmpegClick,
      ref: createNativeInteropRef([{ type: "click", handler: handleProbeFfmpegClick }]),
    },
  };
}
