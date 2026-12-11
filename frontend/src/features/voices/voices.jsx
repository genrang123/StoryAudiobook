import React from "react";
import { VoicesView as DefaultVoicesView } from "./components/VoicesView.jsx";
import {
  createPresentationClient,
  subscribeLocaleChanges,
} from "./featureStore.js";
import {
  buildScopeKey,
  buildVoicesViewProps,
  createVoicesI18n,
  evaluateRolePreviewEligibility,
  getEditionLanguage,
  resolveEffectiveSingleVoiceId,
  resolveRoleLabel as resolveRoleLabelPure,
  resolveService,
  resolveSingleVoiceCandidates,
  voicesMatchesDetail,
} from "./voicesModel.js";
import { createVoicesStore } from "./voicesStore.js";

const { useLayoutEffect, useSyncExternalStore } = React;

function safeFocus(node) {
  if (node && typeof node.focus === "function") {
    try {
      node.focus();
    } catch (_err) {
      // Ignore focus errors in detached/mock environments.
    }
  }
}

function resetAudioElement(audio) {
  if (!audio) return;
  try {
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
}

export function createVoicesFeature(services = {}) {
  const store = createVoicesStore();
  const { runtime } = store;
  const presentation = createPresentationClient(services);
  const i18nHelpers = createVoicesI18n(services);
  const { t } = i18nHelpers;

  function getDoc() {
    return resolveService(services, "document") || (typeof document !== "undefined" ? document : null);
  }

  function getVoicesViewComponent() {
    return presentation.getView("VoicesView", DefaultVoicesView);
  }

  function updateStoreSync(partialOrFn) {
    return presentation.runSync(() => store.update(partialOrFn));
  }

  function pauseMainPlayerIfPlaying() {
    const doc = getDoc();
    if (!doc || typeof doc.getElementById !== "function") return;
    const mainAudio = doc.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore media pause errors.
      }
    }
  }

  function withUpdatedRoleErrors(prevMap, roleKey, entry) {
    const next = new Map(prevMap);
    if (!entry) {
      next.delete(roleKey);
    } else if (typeof entry === "string") {
      next.set(roleKey, { key: "", raw: entry });
    } else {
      next.set(roleKey, { key: entry.key || "", raw: entry.raw || "" });
    }
    return next;
  }

  function abortPreviewRequest() {
    runtime.previewReqSeq += 1;
    if (runtime.previewAbort) {
      try {
        runtime.previewAbort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      runtime.previewAbort = null;
    }
    if (runtime.audioEl) {
      resetAudioElement(runtime.audioEl);
    }
  }

  function stopPreview({ updateStore = true } = {}) {
    abortPreviewRequest();
    if (!updateStore) return;
    updateStoreSync({
      previewRole: null,
      previewVoiceId: "",
      previewStatus: "idle",
      previewSource: "",
    });
  }

  function findScopedRole(roleKey) {
    const voices = store.getSnapshot().voices;
    if (!voices || !Array.isArray(voices.roles)) return null;
    return voices.roles.find((r) => r && r.role === roleKey && r.in_scope !== false) || null;
  }

  function hasDeclarativeInstallBridge() {
    return Boolean(
      runtime.callbacks.ttsInstall &&
      typeof runtime.callbacks.ttsInstall.describeSlot === "function",
    );
  }

  function hasExternalImperativeInstallBridge() {
    return Boolean(
      runtime.callbacks.ttsInstall &&
      typeof runtime.callbacks.ttsInstall.render === "function" &&
      !hasDeclarativeInstallBridge(),
    );
  }

  function buildInstallFocusFallback() {
    const doc = getDoc();
    return () => {
      const firstBtn = runtime.host && typeof runtime.host.querySelector === "function"
        ? runtime.host.querySelector(".pv-avatar-btn")
        : null;
      safeFocus(firstBtn || (doc && typeof doc.getElementById === "function" ? doc.getElementById("phase-strip") : null));
    };
  }

  function resolveInstallSlotEl() {
    if (runtime.installSlotEl) return runtime.installSlotEl;
    if (runtime.host && typeof runtime.host.querySelector === "function") {
      return runtime.host.querySelector(".pv-tts-install-slot");
    }
    return null;
  }

  function clearExternalInstallSlot() {
    const slot = resolveInstallSlotEl();
    if (slot) {
      slot.hidden = true;
      presentation.clear(slot);
    }
    return false;
  }

  function computeDeclarativeInstallSlot(active, detail, voices, prevSlot) {
    const slotEl = resolveInstallSlotEl();
    const focusFallback = buildInstallFocusFallback();
    const matched = voicesMatchesDetail(detail, voices);
    if (!active || !matched || !hasDeclarativeInstallBridge()) {
      if (
        runtime.callbacks.ttsInstall &&
        typeof runtime.callbacks.ttsInstall.hideSlot === "function"
      ) {
        return runtime.callbacks.ttsInstall.hideSlot(slotEl, prevSlot, focusFallback);
      }
      const doc = getDoc();
      const activeEl = doc ? doc.activeElement : null;
      const hadFocus = Boolean(
        slotEl &&
        !slotEl.hidden &&
        activeEl &&
        typeof slotEl.contains === "function" &&
        slotEl.contains(activeEl),
      );
      if (!hadFocus && prevSlot && !prevSlot.visible) {
        return prevSlot;
      }
      const prevFocusRequestSeq = (prevSlot && prevSlot.focusRequestSeq) || 0;
      const prevFocusFallbackSeq = (prevSlot && prevSlot.focusFallbackSeq) || 0;
      return {
        visible: false,
        view: null,
        focusRequestSeq: prevFocusRequestSeq,
        focusFallbackSeq: hadFocus ? prevFocusFallbackSeq + 1 : prevFocusFallbackSeq,
        focusFallback,
      };
    }
    const engineKey = typeof voices.engine === "string" ? voices.engine.toLowerCase() : "";
    return runtime.callbacks.ttsInstall.describeSlot(slotEl, prevSlot, {
      engine: engineKey,
      context: "phase3",
      compact: false,
      ttsReady: voices.tts_ready,
      ttsError: voices.tts_error || "",
      focusFallback,
    });
  }

  function syncExternalInstallSlot() {
    const snap = store.getSnapshot();
    const slot = resolveInstallSlotEl();
    if (!slot) {
      if (snap.installShown) {
        updateStoreSync({ installShown: false });
      }
      return false;
    }
    const isLoading = !voicesMatchesDetail(snap.detail, snap.voices);
    if (!snap.active || isLoading || !hasExternalImperativeInstallBridge()) {
      clearExternalInstallSlot();
      if (snap.installShown) {
        updateStoreSync({ installShown: false });
      }
      return false;
    }
    const voices = snap.voices;
    const engineKey = typeof voices.engine === "string" ? voices.engine.toLowerCase() : "";
    const shown = Boolean(
      runtime.callbacks.ttsInstall.render(slot, {
        engine: engineKey,
        context: "phase3",
        compact: false,
        ttsReady: voices.tts_ready,
        ttsError: voices.tts_error || "",
        focusFallback: buildInstallFocusFallback(),
      }),
    );
    if (shown !== snap.installShown) {
      updateStoreSync({ installShown: shown });
    }
    return shown;
  }

  // Stable callbacks wired into VoicesView / VoicesRoleCard / VoicesSingleVoicePanel.
  function handleAudioRef(el) {
    runtime.audioEl = el || null;
  }

  function handleInstallSlotRef(el) {
    runtime.installSlotEl = el || null;
  }

  function handleRegisterCardRefs(roleKey, refs) {
    if (!roleKey) return;
    if (refs) {
      runtime.cardRefs.set(roleKey, refs);
    } else {
      runtime.cardRefs.delete(roleKey);
    }
  }

  function toggleRoleExpanded(roleKey) {
    const snap = store.getSnapshot();
    if (snap.expandedRole === roleKey) {
      abortPreviewRequest();
      updateStoreSync({
        expandedRole: null,
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
      });
    } else {
      const stopOther = Boolean(snap.previewRole && snap.previewRole !== roleKey);
      if (stopOther) {
        abortPreviewRequest();
      }
      updateStoreSync(
        stopOther
          ? {
              expandedRole: roleKey,
              previewRole: null,
              previewVoiceId: "",
              previewStatus: "idle",
              previewSource: "",
            }
          : { expandedRole: roleKey },
      );
    }
  }

  function collapseRole(roleKey, avatarBtn) {
    const snap = store.getSnapshot();
    if (snap.expandedRole === roleKey) {
      abortPreviewRequest();
      updateStoreSync({
        expandedRole: null,
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
      });
      safeFocus(avatarBtn);
    }
  }

  async function startPreview(roleKey) {
    const snap = store.getSnapshot();
    const detail = snap.detail;
    const voices = snap.voices;
    const apiRequest = runtime.callbacks.apiRequest;
    if (runtime.disposed || !snap.active || !detail || !voices || typeof apiRequest !== "function") return;
    const roleItem = findScopedRole(roleKey);
    if (!roleItem) return;

    const eligibility = evaluateRolePreviewEligibility(roleItem, voices, t);
    if (!eligibility.canPreview) {
      updateStoreSync((prev) => ({
        roleErrors: withUpdatedRoleErrors(
          prev.roleErrors,
          roleKey,
          eligibility.reasonKey ? { key: eligibility.reasonKey } : { raw: eligibility.reason },
        ),
      }));
      return;
    }

    abortPreviewRequest();
    const reqSeq = runtime.previewReqSeq;
    const startScopeKey = snap.scopeKey;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    runtime.previewAbort = ctrl;

    updateStoreSync((prev) => ({
      roleErrors: withUpdatedRoleErrors(prev.roleErrors, roleKey, null),
      expandedRole: roleKey,
      previewRole: roleKey,
      previewVoiceId: roleItem.voice_id || "",
      previewStatus: "loading",
      previewSource: eligibility.mode,
    }));

    const body = {
      role: roleKey,
      expected_run_number: detail.active_run_number || 1,
      volume_id: detail.selected_volume_id === undefined ? null : detail.selected_volume_id,
    };
    const edLang = getEditionLanguage(detail)
      || (voices && typeof voices.language === "string" ? voices.language.trim().toLowerCase() : "");
    if (edLang) {
      body.language = edLang;
    }
    if (voices.voice_revision) {
      body.expected_voice_revision = voices.voice_revision;
    }
    if (roleItem.voice_id) {
      body.expected_voice_id = roleItem.voice_id;
    }

    let payload = null;
    try {
      payload = await apiRequest(`/api/projects/${encodeURIComponent(detail.id)}/voices/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: ctrl ? ctrl.signal : undefined,
      });
    } catch (err) {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      runtime.previewAbort = null;
      if (err && err.name === "AbortError") return;
      updateStoreSync((prev) => ({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        roleErrors: withUpdatedRoleErrors(
          prev.roleErrors,
          roleKey,
          err && err.message
            ? { raw: String(err.message) }
            : { key: "Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại." },
        ),
      }));
      return;
    }

    const latest = store.getSnapshot();
    if (
      runtime.disposed ||
      reqSeq !== runtime.previewReqSeq ||
      !latest.active ||
      latest.scopeKey !== startScopeKey ||
      latest.expandedRole !== roleKey
    ) {
      return;
    }
    runtime.previewAbort = null;

    const audioUrl = payload && typeof payload.audio_url === "string" ? payload.audio_url : "";
    if (!audioUrl || !audioUrl.startsWith("/api/projects/")) {
      updateStoreSync((prev) => ({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        roleErrors: withUpdatedRoleErrors(prev.roleErrors, roleKey, {
          key: "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ.",
        }),
      }));
      return;
    }

    const audio = runtime.audioEl;
    if (!audio) {
      updateStoreSync((prev) => ({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        roleErrors: withUpdatedRoleErrors(prev.roleErrors, roleKey, {
          key: "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ.",
        }),
      }));
      return;
    }

    pauseMainPlayerIfPlaying();

    audio.onended = () => {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
      });
    };
    audio.onerror = () => {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      updateStoreSync((prev) => ({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        roleErrors: withUpdatedRoleErrors(prev.roleErrors, roleKey, {
          key: "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại.",
        }),
      }));
    };

    audio.src = audioUrl;
    updateStoreSync({
      previewStatus: "playing",
      previewSource: (payload && payload.source) || eligibility.mode,
    });

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      resetAudioElement(audio);
      updateStoreSync((prev) => ({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        roleErrors: withUpdatedRoleErrors(prev.roleErrors, roleKey, {
          key: "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Bấm Thử lại để phát.",
        }),
      }));
    }
  }

  function handleRolePreviewClick(roleKey) {
    const snap = store.getSnapshot();
    if (snap.previewRole === roleKey && snap.previewStatus !== "idle") {
      stopPreview();
    } else {
      startPreview(roleKey);
    }
  }

  function openEditForRole(roleKey, openerBtn) {
    const roleItem = findScopedRole(roleKey);
    if (!roleItem || typeof runtime.callbacks.openVoiceDialog !== "function") return;
    stopPreview();
    runtime.dialogReturnRole = roleKey;
    runtime.callbacks.openVoiceDialog(roleItem, openerBtn);
  }

  function handleEditionEngineChange(nextEngine) {
    if (typeof runtime.callbacks.onChangeEditionEngine === "function") {
      runtime.callbacks.onChangeEditionEngine(nextEngine);
    }
  }

  function handleSingleVoiceSelect(voiceId) {
    updateStoreSync({
      singleVoiceSelectedId: voiceId || "",
      singleVoiceError: "",
    });
  }

  async function startSingleVoicePreview(voiceId, _voiceLabel) {
    const snap = store.getSnapshot();
    const detail = snap.detail;
    const voices = snap.voices;
    const apiRequest = runtime.callbacks.apiRequest;
    if (runtime.disposed || !snap.active || !detail || !voices || !voiceId || typeof apiRequest !== "function") return;
    const engineKey = typeof voices.engine === "string" ? voices.engine.trim().toLowerCase() : "";
    if (engineKey === "omnivoice" && voices.catalog_loaded) {
      const candidates = resolveSingleVoiceCandidates(detail, voices);
      if (!candidates.some((v) => v.id === voiceId)) {
        updateStoreSync({ singleVoiceError: t("Giọng đã chọn không hỗ trợ ngôn ngữ hiện tại.") });
        return;
      }
    }
    if (snap.previewRole === "__single__" && snap.previewStatus !== "idle") {
      stopPreview();
      return;
    }

    abortPreviewRequest();
    const reqSeq = runtime.previewReqSeq;
    const startScopeKey = snap.scopeKey;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    runtime.previewAbort = ctrl;

    updateStoreSync({
      singleVoiceError: "",
      previewRole: "__single__",
      previewVoiceId: voiceId,
      previewStatus: "loading",
      previewSource: "synthesize",
    });

    const useCatalogPreview = Boolean(voices && typeof voices.engine === "string" && voices.engine.trim());
    const edLang = getEditionLanguage(detail)
      || (voices && typeof voices.language === "string" ? voices.language.trim().toLowerCase() : "");
    const previewUrl = useCatalogPreview
      ? "/api/tts/voices/preview"
      : `/api/projects/${encodeURIComponent(detail.id)}/voices/preview`;
    const body = useCatalogPreview
      ? {
          engine: voices.engine.trim(),
          voice_id: voiceId,
          language: edLang || undefined,
        }
      : {
          role: "narrator",
          voice_id: voiceId,
          sample_kind: "dialogue",
          expected_run_number: detail.active_run_number || 1,
          volume_id: detail.selected_volume_id === undefined ? null : detail.selected_volume_id,
        };
    if (!useCatalogPreview) {
      if (edLang) body.language = edLang;
      if (voices.voice_revision) body.expected_voice_revision = voices.voice_revision;
    }

    let payload = null;
    try {
      payload = await apiRequest(previewUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal: ctrl ? ctrl.signal : undefined,
      });
    } catch (err) {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      runtime.previewAbort = null;
      if (err && err.name === "AbortError") return;
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        singleVoiceError: (err && err.message)
          ? String(err.message)
          : t("Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại."),
      });
      return;
    }

    const latest = store.getSnapshot();
    if (runtime.disposed || reqSeq !== runtime.previewReqSeq || !latest.active || latest.scopeKey !== startScopeKey) {
      return;
    }
    runtime.previewAbort = null;

    const audioUrl = payload && typeof payload.audio_url === "string" ? payload.audio_url : "";
    if (!audioUrl || !audioUrl.startsWith("/api/")) {
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        singleVoiceError: t("Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ."),
      });
      return;
    }

    const audio = runtime.audioEl;
    if (!audio) {
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        singleVoiceError: t("Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ."),
      });
      return;
    }

    pauseMainPlayerIfPlaying();

    audio.onended = () => {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
      });
    };
    audio.onerror = () => {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        singleVoiceError: t("Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại."),
      });
    };

    audio.src = audioUrl;
    updateStoreSync({ previewStatus: "playing" });

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (runtime.disposed || reqSeq !== runtime.previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      resetAudioElement(audio);
      updateStoreSync({
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        singleVoiceError: t("Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Bấm Thử lại để phát."),
      });
    }
  }

  function handleSingleVoiceApply(voiceId, voiceLabel, opener) {
    if (typeof runtime.callbacks.onRequestSingleVoice !== "function") return;
    if (!voiceId) return;
    const snap = store.getSnapshot();
    const engineKey = snap.voices && typeof snap.voices.engine === "string"
      ? snap.voices.engine.trim().toLowerCase()
      : "";
    if (engineKey === "omnivoice" && snap.voices && snap.voices.catalog_loaded) {
      const candidates = resolveSingleVoiceCandidates(snap.detail, snap.voices);
      if (!candidates.some((v) => v.id === voiceId)) {
        updateStoreSync({ singleVoiceError: t("Giọng đã chọn không hỗ trợ ngôn ngữ hiện tại.") });
        return;
      }
    }
    const scopedRoles = snap.voices && Array.isArray(snap.voices.roles)
      ? snap.voices.roles.filter((r) => r && r.in_scope !== false)
      : [];
    const assignedCount = scopedRoles.filter((r) => r.assigned).length;
    const edLang = getEditionLanguage(snap.detail)
      || (snap.voices && typeof snap.voices.language === "string" ? snap.voices.language.trim().toLowerCase() : "");
    runtime.callbacks.onRequestSingleVoice({
      voiceId,
      voiceLabel: voiceLabel || voiceId,
      language: edLang || "vi",
      assignedCount,
      opener,
    });
  }

  const stableHandlers = {
    onToggleExpand: toggleRoleExpanded,
    onCollapseRole: collapseRole,
    onPreviewClick: handleRolePreviewClick,
    onEditClick: openEditForRole,
    onRegisterCardRefs: handleRegisterCardRefs,
    onInstallSlotRef: handleInstallSlotRef,
    onAudioRef: handleAudioRef,
    onChangeEditionEngine: handleEditionEngineChange,
    singleVoice: {
      onSelectVoice: handleSingleVoiceSelect,
      onPreview: startSingleVoicePreview,
      onApply: handleSingleVoiceApply,
    },
  };

  function ensureMountedInHost(host) {
    if (runtime.mountedHost === host) return;
    if (runtime.mountedHost) {
      if (store.getSnapshot().installExternalBridge) {
        clearExternalInstallSlot();
      }
      presentation.clear(runtime.mountedHost);
      runtime.mountedHost = null;
      runtime.installSlotEl = null;
    }
    runtime.mountedHost = host;
    presentation.render(host, React.createElement(VoicesFeature));
  }

  function refreshLocale() {
    if (runtime.disposed) return;
    const snap = store.getSnapshot();
    if (!snap.active || !runtime.host) return;
    if (!snap.installExternalBridge) {
      const nextInstallSlot = computeDeclarativeInstallSlot(
        snap.active,
        snap.detail,
        snap.voices,
        snap.installSlot,
      );
      updateStoreSync((prev) => ({
        localeTick: prev.localeTick + 1,
        installSlot: nextInstallSlot,
        installShown: Boolean(nextInstallSlot && nextInstallSlot.visible),
      }));
      return;
    }
    updateStoreSync((prev) => ({ localeTick: prev.localeTick + 1 }));
    syncExternalInstallSlot();
  }

  function sync(params = {}) {
    runtime.disposed = false;
    const {
      host = null,
      active = false,
      detail = null,
      voices = null,
      openVoiceDialog = null,
      apiRequest = null,
      showToast = null,
      ttsInstall = null,
      onRequestSingleVoice = null,
      onChangeEditionEngine = null,
    } = params || {};

    runtime.callbacks.openVoiceDialog = typeof openVoiceDialog === "function" ? openVoiceDialog : null;
    runtime.callbacks.apiRequest = typeof apiRequest === "function" ? apiRequest : null;
    runtime.callbacks.showToast = typeof showToast === "function" ? showToast : null;
    runtime.callbacks.ttsInstall = ttsInstall && (typeof ttsInstall.describeSlot === "function" || typeof ttsInstall.render === "function")
      ? ttsInstall
      : null;
    runtime.callbacks.onRequestSingleVoice = typeof onRequestSingleVoice === "function" ? onRequestSingleVoice : null;
    runtime.callbacks.onChangeEditionEngine = typeof onChangeEditionEngine === "function" ? onChangeEditionEngine : null;

    const externalBridge = hasExternalImperativeInstallBridge();
    const prevSnap = store.getSnapshot();

    if (!host) {
      abortPreviewRequest();
      if (runtime.mountedHost) {
        if (prevSnap.installExternalBridge) {
          clearExternalInstallSlot();
        }
        presentation.clear(runtime.mountedHost);
        runtime.mountedHost = null;
      }
      runtime.host = null;
      runtime.installSlotEl = null;
      runtime.cardRefs.clear();
      store.update({
        active: false,
        host: null,
        detail: null,
        voices: null,
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        installShown: false,
        installSlot: null,
        installExternalBridge: false,
      });
      return;
    }

    const prevHost = runtime.host;
    const hostChanged = prevHost !== host;
    if (hostChanged && prevHost) {
      if (prevSnap.installExternalBridge) {
        clearExternalInstallSlot();
      }
      presentation.clear(prevHost);
      runtime.mountedHost = null;
      runtime.installSlotEl = null;
    }
    if (!externalBridge && prevSnap.installExternalBridge) {
      clearExternalInstallSlot();
    }
    runtime.host = host;

    if (!active || !detail) {
      if (prevSnap.active || prevSnap.previewStatus !== "idle") {
        abortPreviewRequest();
      }
      if (externalBridge) {
        clearExternalInstallSlot();
      }
      const hiddenSlot = externalBridge
        ? null
        : computeDeclarativeInstallSlot(false, detail, voices, prevSnap.installSlot);
      updateStoreSync({
        active: false,
        host,
        detail,
        voices,
        previewRole: null,
        previewVoiceId: "",
        previewStatus: "idle",
        previewSource: "",
        installShown: false,
        installSlot: hiddenSlot,
        installExternalBridge: externalBridge,
      });
      return;
    }

    const nextScopeKey = buildScopeKey(detail);
    const scopeChanged = hostChanged || nextScopeKey !== prevSnap.scopeKey;

    let nextExpandedRole = scopeChanged ? null : prevSnap.expandedRole;
    let nextRoleErrors = scopeChanged ? new Map() : prevSnap.roleErrors;
    let nextSingleVoiceError = scopeChanged ? "" : prevSnap.singleVoiceError;
    let nextSingleVoiceSelectedId = scopeChanged ? "" : prevSnap.singleVoiceSelectedId;
    let shouldStopPreview = scopeChanged;

    const matched = voicesMatchesDetail(detail, voices);
    if (!matched) {
      if (prevSnap.previewStatus !== "idle") {
        shouldStopPreview = true;
      }
    } else {
      const allRoles = Array.isArray(voices.roles) ? voices.roles : [];
      const scopedRoles = allRoles.filter((r) => r && r.in_scope !== false);

      if (!shouldStopPreview && prevSnap.previewRole && prevSnap.previewRole !== "__single__") {
        const currentPreviewItem = scopedRoles.find((r) => r.role === prevSnap.previewRole) || null;
        const eligibility = currentPreviewItem
          ? evaluateRolePreviewEligibility(currentPreviewItem, voices, t)
          : { canPreview: false };
        if (
          !currentPreviewItem ||
          !eligibility.canPreview ||
          (currentPreviewItem.voice_id || "") !== prevSnap.previewVoiceId
        ) {
          shouldStopPreview = true;
        }
      }

      if (nextExpandedRole && !scopedRoles.some((r) => r.role === nextExpandedRole)) {
        nextExpandedRole = null;
      }

      if (nextRoleErrors.size > 0) {
        const activeRoleKeys = new Set(scopedRoles.map((r) => r.role));
        let pruned = null;
        for (const oldKey of nextRoleErrors.keys()) {
          if (!activeRoleKeys.has(oldKey)) {
            if (!pruned) pruned = new Map(nextRoleErrors);
            pruned.delete(oldKey);
          }
        }
        if (pruned) nextRoleErrors = pruned;
      }

      const showSinglePanel = Boolean(
        detail &&
        voices &&
        (detail.edition || voices.single_voice_supported) &&
        typeof runtime.callbacks.onRequestSingleVoice === "function",
      );
      if (showSinglePanel) {
        nextSingleVoiceSelectedId = resolveEffectiveSingleVoiceId(detail, voices, nextSingleVoiceSelectedId);
      }
    }

    if (shouldStopPreview) {
      abortPreviewRequest();
    }

    const nextInstallSlot = externalBridge
      ? null
      : computeDeclarativeInstallSlot(true, detail, voices, prevSnap.installSlot);

    const patch = {
      active: true,
      host,
      scopeKey: nextScopeKey,
      detail,
      voices,
      expandedRole: nextExpandedRole,
      roleErrors: nextRoleErrors,
      singleVoiceError: nextSingleVoiceError,
      singleVoiceSelectedId: nextSingleVoiceSelectedId,
      installExternalBridge: externalBridge,
      syncTick: prevSnap.syncTick + 1,
    };
    if (!externalBridge) {
      patch.installSlot = nextInstallSlot;
      patch.installShown = Boolean(nextInstallSlot && nextInstallSlot.visible);
    } else {
      patch.installSlot = null;
    }
    if (shouldStopPreview) {
      patch.previewRole = null;
      patch.previewVoiceId = "";
      patch.previewStatus = "idle";
      patch.previewSource = "";
    }

    if (runtime.mountedHost !== host) {
      store.update(patch);
      ensureMountedInHost(host);
    } else {
      updateStoreSync(patch);
    }
    if (externalBridge) {
      // Sync external non-declarative bridge outside VoicesView's flush to avoid re-entrant flushSync.
      syncExternalInstallSlot();
    }
  }

  function resolveRoleLabel(item) {
    return resolveRoleLabelPure(item, t);
  }

  function getState() {
    const snap = store.getSnapshot();
    return {
      active: snap.active,
      scopeKey: snap.scopeKey,
      expandedRole: snap.expandedRole,
      previewRole: snap.previewRole,
      previewStatus: snap.previewStatus,
      previewSource: snap.previewSource,
    };
  }

  function dispose() {
    if (runtime.disposed) return;
    runtime.disposed = true;
    abortPreviewRequest();
    if (store.getSnapshot().installExternalBridge) {
      clearExternalInstallSlot();
    }
    if (runtime.mountedHost) {
      presentation.clear(runtime.mountedHost);
      runtime.mountedHost = null;
    }
    runtime.host = null;
    runtime.installSlotEl = null;
    runtime.audioEl = null;
    runtime.dialogReturnRole = null;
    runtime.cardRefs.clear();
    store.reset();
  }

  function VoicesFeature() {
    const snap = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
    const doc = getDoc();
    const VoicesViewComp = getVoicesViewComponent();

    // Native browser observers/listeners owned by React lifecycle:
    // main audio collision guard, voice dialog focus return, pagehide, and locale subscription.
    useLayoutEffect(() => {
      const cleanups = [];
      const listen = (target, type, handler) => {
        if (!target || typeof target.addEventListener !== "function") return;
        target.addEventListener(type, handler);
        cleanups.push(() => {
          if (typeof target.removeEventListener === "function") {
            target.removeEventListener(type, handler);
          }
        });
      };

      const mainAudio = doc && typeof doc.getElementById === "function" ? doc.getElementById("audio-player") : null;
      listen(mainAudio, "play", () => {
        if (store.getSnapshot().previewStatus !== "idle") {
          stopPreview();
        }
      });

      const dialogEl = doc && typeof doc.getElementById === "function" ? doc.getElementById("voice-dialog") : null;
      listen(dialogEl, "close", () => {
        const returnRole = runtime.dialogReturnRole;
        runtime.dialogReturnRole = null;
        if (!returnRole || !store.getSnapshot().active) return;
        const refs = runtime.cardRefs.get(returnRole);
        if (!refs) return;
        const activeEl = doc ? doc.activeElement : null;
        const hostEl = runtime.host;
        const alreadyInsideHost = Boolean(
          hostEl &&
          activeEl &&
          typeof hostEl.contains === "function" &&
          hostEl.contains(activeEl),
        );
        if (alreadyInsideHost) return;
        if (refs.editBtn && refs.drawerEl && !refs.drawerEl.hidden && !refs.editBtn.disabled) {
          safeFocus(refs.editBtn);
        } else if (refs.avatarBtn) {
          safeFocus(refs.avatarBtn);
        }
      });

      const handlePageHide = () => stopPreview();
      if (typeof globalThis !== "undefined" && typeof globalThis.addEventListener === "function") {
        listen(globalThis, "pagehide", handlePageHide);
      }

      cleanups.push(subscribeLocaleChanges(resolveService(services, "i18n"), refreshLocale));

      return () => {
        for (const fn of cleanups.splice(0)) {
          try {
            fn();
          } catch (_err) {
            // Ignore cleanup errors.
          }
        }
        abortPreviewRequest();
      };
    }, [doc, snap.active]);

    const viewProps = buildVoicesViewProps(
      snap,
      runtime.callbacks,
      stableHandlers,
      i18nHelpers,
    );

    return <VoicesViewComp {...viewProps} />;
  }

  return {
    sync,
    resolveRoleLabel,
    stop: () => stopPreview(),
    refreshLocale,
    getState,
    dispose,
    Component: VoicesFeature,
  };
}
