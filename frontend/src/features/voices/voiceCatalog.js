import { TTS_ENGINE_LABELS } from "../studio/constants.js";
import {
  formatSourceLanguageLabel,
  formatVoiceLanguageTagBadges,
  languageMatchesVoice,
  normalizeReadSupportedLanguages,
} from "../../i18n/languages.js";

import { EMPTY_FEEDBACK, createFeedbackDescriptor } from "../settings/presentation/feedback.js";
import {
  patchVoiceLibraryModel,
  patchVoicePreviewModel,
} from "../settings/presentation/updaters.js";

export function createVoiceCatalogModule(ctx) {
  const { services, state, els, actions, core, lifecycle, notify } = ctx;

  function hasFetchApi() {
    if (services && typeof services.fetch === "function") return true;
    const win = core.getWin();
    if (win && typeof win.fetch === "function") return true;
    return typeof fetch === "function";
  }

  function getSettingsDraftTtsEngine() {
    const raw = state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "";
    return actions.normalizeTtsEngine(raw) || "vieneu";
  }

  function getTtsEngineDisplayName(engine) {
    const norm = actions.normalizeTtsEngine(engine);
    return TTS_ENGINE_LABELS[norm] || norm || engine || "";
  }

  function isOmniBatchBusy() {
    const batch = core.batchApi();
    return Boolean(batch && typeof batch.isBusy === "function" && batch.isBusy());
  }

  function renderSidebarOmniAddVoice(voicesData = state.voicesData) {
    const show = Boolean(state.projectDetail) && actions.resolveActiveVoiceEngine(voicesData) === "omnivoice";
    const disabled = !show || Boolean(state.omniAddVoiceBusy || isOmniBatchBusy());
    if (ctx.workspacePresentation) {
      ctx.workspacePresentation.setSlice("sidebarVoices", (prev) => ({
        ...prev,
        omniAddWrapHidden: !show,
        omniAddBtnDisabled: disabled,
      }));
      return;
    }
    if (!els.sidebarOmniAddVoiceWrap) return;
    els.sidebarOmniAddVoiceWrap.hidden = !show;
    if (els.sidebarOmniAddVoiceBtn) {
      core.setButtonDisabled(els.sidebarOmniAddVoiceBtn, disabled);
    }
  }

  function getVoiceCatalogEntry(engine) {
    const norm = actions.normalizeTtsEngine(engine) || "vieneu";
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
      const supportedLanguages = normalizeReadSupportedLanguages(item.supported_languages);
      out.push({
        id,
        label,
        language,
        ...(supportedLanguages ? { supported_languages: supportedLanguages } : {}),
      });
    }
    return out;
  }

  function reconcileSelectedVoiceForEngine(engine) {
    const norm = actions.normalizeTtsEngine(engine) || "vieneu";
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
    const norm = actions.normalizeTtsEngine(engine) || "vieneu";
    const entry = getVoiceCatalogEntry(norm);
    const selectedId = reconcileSelectedVoiceForEngine(norm);
    if (!selectedId) return null;
    return entry.voices.find((v) => v && v.id === selectedId) || null;
  }

  function applyVoiceCatalogPayload(engine, payload, { expectedSeq = null, expectedMutationSeq = null } = {}) {
    const norm = actions.normalizeTtsEngine(engine || (payload && payload.engine) || "") || "vieneu";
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
    if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function upsertVoiceInCatalog(engine, createdVoice, serverCount = null, { select = false } = {}) {
    const norm = actions.normalizeTtsEngine(engine) || "omnivoice";
    const entry = getVoiceCatalogEntry(norm);
    entry.mutationSeq += 1;
    entry.seq += 1;

    const createdId = createdVoice && createdVoice.id ? String(createdVoice.id).trim() : "";
    const createdLabel = (createdVoice && createdVoice.label ? String(createdVoice.label).trim() : "") || createdId;
    const createdLang = (createdVoice && createdVoice.language ? String(createdVoice.language).trim() : "") || "";
    const createdSupportedLangs = createdVoice
      ? normalizeReadSupportedLanguages(createdVoice.supported_languages || createdVoice.supportedLanguages)
      : null;

    const existingList = Array.isArray(entry.voices) ? entry.voices.slice() : [];
    let replacedExisting = false;
    const nextVoices = [];
    for (const item of existingList) {
      if (!item || !item.id) continue;
      if (createdId && item.id === createdId) {
        if (!replacedExisting) {
          const mergedLangs = createdSupportedLangs !== null
            ? createdSupportedLangs
            : normalizeReadSupportedLanguages(item.supported_languages);
          nextVoices.push({
            id: createdId,
            label: createdLabel,
            language: createdLang || item.language || "",
            ...(mergedLangs ? { supported_languages: mergedLangs } : {}),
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
        ...(createdSupportedLangs ? { supported_languages: createdSupportedLangs } : {}),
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
      ensureVoiceCatalogLoaded(norm, { force: true, background: true });
    }
    if (!isOmniBatchBusy() && actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function removeVoiceFromCatalog(engine, voiceId, serverCount = null) {
    const norm = actions.normalizeTtsEngine(engine) || "omnivoice";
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
      actions.invalidateOmniVoiceDetail(targetId);
    }
    reconcileSelectedVoiceForEngine(norm);

    if (entry.count > nextVoices.length) {
      ensureVoiceCatalogLoaded(norm, { force: true, background: true });
    }
    if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
      renderSettingsVoiceLibrary();
    }
    return entry;
  }

  function extractSavedTtsEngineFromKnownState() {
    if (state.settingsSavedTtsEngine) {
      return actions.normalizeTtsEngine(state.settingsSavedTtsEngine);
    }
    if (state.settingsData && state.settingsData.tts && state.settingsData.tts.engine) {
      const eng = actions.normalizeTtsEngine(state.settingsData.tts.engine);
      if (eng) return eng;
    }
    if (state.status) {
      const direct = actions.normalizeTtsEngine(
        state.status.tts_engine ||
        (state.status.tts && state.status.tts.engine) ||
        (state.status.readiness && state.status.readiness.tts_engine) ||
        "",
      );
      if (direct) return direct;
    }
    if (state.voicesData && state.voicesData.engine) {
      const eng = actions.normalizeTtsEngine(state.voicesData.engine);
      if (eng) return eng;
    }
    return "";
  }

  function ensureVoiceCatalogLoaded(engine = "", { force = false, background = false } = {}) {
    if (state.disposed || !hasFetchApi()) return Promise.resolve(null);
    const norm = actions.normalizeTtsEngine(engine);

    if (!norm) {
      const known = extractSavedTtsEngineFromKnownState();
      if (known) {
        return ensureVoiceCatalogLoaded(known, { force, background });
      }
      if (!force && state.settingsVoiceCatalogInFlight._default) {
        return state.settingsVoiceCatalogInFlight._default;
      }
      const p = actions.apiRequest("/api/tts/voices")
        .then((payload) => {
          if (state.disposed) return null;
          const resolved = actions.normalizeTtsEngine(payload && payload.engine) || "vieneu";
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
      if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
        renderSettingsVoiceLibrary();
      }
      return Promise.resolve(entry);
    }
    if (!force && state.settingsVoiceCatalogInFlight[norm]) {
      return state.settingsVoiceCatalogInFlight[norm];
    }

    if (!force && state.settingsVoiceCatalogInFlight._default) {
      const waitDefault = state.settingsVoiceCatalogInFlight._default.then(() => {
        if (state.disposed) return null;
        const refreshed = getVoiceCatalogEntry(norm);
        if (refreshed.status === "ready") {
          if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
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
      if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
        renderSettingsVoiceLibrary();
      }
    }

    const promise = actions.apiRequest(`/api/tts/voices?engine=${encodeURIComponent(norm)}`)
      .then((payload) => {
        if (state.disposed || reqSeq !== entry.seq || snapMutation !== entry.mutationSeq) return null;
        return applyVoiceCatalogPayload(norm, payload, {
          expectedSeq: reqSeq,
          expectedMutationSeq: snapMutation,
        });
      })
      .catch((err) => {
        if (state.disposed || reqSeq !== entry.seq || snapMutation !== entry.mutationSeq) return null;
        if (entry.status !== "ready" || !background) {
          entry.status = "error";
          entry.error = (err && err.message) ? String(err.message) : "";
        }
        if (actions.isSettingsPageVisible() && getSettingsDraftTtsEngine() === norm) {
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
    const target = actions.normalizeTtsEngine(knownEngine) || extractSavedTtsEngineFromKnownState();
    return ensureVoiceCatalogLoaded(target, { force: false, background: true });
  }

  function pauseMainProjectPlayerForPreview() {
    const doc = core.getDoc();
    if (!doc || typeof doc.getElementById !== "function") return;
    const mainAudio = doc.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore media pause errors; never alter main player src or position.
      }
    }
  }

  function bindSettingsPreviewMainAudioGuard() {
    const preview = state.settingsVoicePreview;
    const doc = core.getDoc();
    if (preview.mainAudioBound || !doc || typeof doc.getElementById !== "function") return;
    const mainAudio = doc.getElementById("audio-player");
    if (!mainAudio || typeof mainAudio.addEventListener !== "function") return;
    const onMainAudioPlay = () => {
      if (state.disposed) return;
      if (preview.status !== "idle" || preview.audioEl) {
        stopSettingsVoicePreview({ clearError: false });
      }
    };
    mainAudio.addEventListener("play", onMainAudioPlay);
    preview.mainAudioBound = true;
    lifecycle.registerCleanup(() => {
      if (typeof mainAudio.removeEventListener === "function") {
        mainAudio.removeEventListener("play", onMainAudioPlay);
      }
      preview.mainAudioBound = false;
    });
  }

  function releaseSettingsPreviewAudio() {
    const preview = state.settingsVoicePreview;
    const audio = preview.audioEl;
    preview.audioEl = null;
    preview.audioHandlers = null;
    if (audio) {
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
    patchVoicePreviewModel(ctx.settingsPresentation, {
      playerVisible: false,
      audioUrl: "",
      audioHandlers: null,
    });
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
    if (!state.disposed) {
      notify();
      renderSettingsVoicePreviewControls();
    }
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
    const isReady = isCurrentContext && preview.status === "ready" && Boolean(preview.audioEl || preview.audioUrl);
    const hasError = isCurrentContext && preview.status === "error" && Boolean(preview.error);

    const canClick = Boolean(
      entry.status === "ready" &&
      selectedVoice &&
      !state.settingsBusy &&
      !isLoading,
    );
    const voiceName = selectedVoice ? (selectedVoice.label || selectedVoice.id) : "";
    let buttonText = core.t("Nghe thử");
    let buttonAriaLabel = voiceName ? core.t("Nghe thử giọng {name}", { name: voiceName }) : core.t("Nghe thử");
    if (isLoading) {
      buttonText = core.t("Đang chuẩn bị…");
      buttonAriaLabel = core.t("Đang tạo mẫu nghe thử cho giọng {name}…", { name: voiceName });
    } else if (isPlaying) {
      buttonText = core.t("Dừng nghe thử");
      buttonAriaLabel = core.t("Dừng nghe thử giọng {name}", { name: voiceName });
    } else if (hasError) {
      buttonText = core.t("Thử lại nghe thử");
      buttonAriaLabel = core.t("Thử lại nghe thử giọng {name}", { name: voiceName });
    }

    const showPlayer = Boolean((isPlaying || isReady) && (preview.audioEl || preview.audioUrl));
    const displayName = preview.voiceLabel || (selectedVoice && selectedVoice.label) || preview.voiceId || "";
    let nowText = "";
    if (showPlayer) {
      if (isPlaying) {
        if (preview.source === "catalog_preview") {
          nowText = core.t("Đang phát mẫu giọng: {name} (mẫu cục bộ)", { name: displayName });
        } else if (preview.source === "synthesized") {
          nowText = core.t("Đang phát mẫu giọng: {name} (tổng hợp cục bộ)", { name: displayName });
        } else {
          nowText = core.t("Đang phát mẫu giọng: {name}", { name: displayName });
        }
      } else {
        nowText = core.t("Mẫu nghe thử đã sẵn sàng: {name}", { name: displayName });
      }
    }

    let feedback = EMPTY_FEEDBACK;
    let feedbackRole = "status";
    if (isLoading) {
      feedback = createFeedbackDescriptor("", "info", {
        i18nKey: "Đang tạo mẫu nghe thử cho giọng {name}…",
        i18nParams: { name: voiceName },
      });
    } else if (preview.error && isCurrentContext) {
      feedbackRole = "alert";
      if (preview.error.key) {
        feedback = createFeedbackDescriptor("", "error", {
          i18nKey: preview.error.key,
          i18nParams: preview.error.params || null,
          role: "alert",
        });
      } else {
        feedback = createFeedbackDescriptor(
          preview.error.raw || core.t("Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại."),
          "error",
          { role: "alert" },
        );
      }
    }

    patchVoicePreviewModel(ctx.settingsPresentation, {
      buttonDisabled: !canClick,
      buttonBusy: isLoading,
      buttonText,
      buttonAriaLabel,
      playerVisible: showPlayer,
      nowText,
      stopText: core.t("Dừng"),
      audioUrl: showPlayer && preview.audioUrl ? preview.audioUrl : "",
      audioAriaLabel: showPlayer ? core.t("Trình phát mẫu nghe thử giọng {name}", { name: displayName }) : "",
      audioHandlers: showPlayer && preview.audioHandlers ? preview.audioHandlers : null,
      feedback,
      feedbackRole,
    });
  }

  function selectSettingsVoice(engine, voiceId, { focusRow = false } = {}) {
    const norm = actions.normalizeTtsEngine(engine) || getSettingsDraftTtsEngine();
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
            core.safeFocus(row);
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
    if (state.disposed) return;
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

    if (preview.status === "loading" && preview.engine === engine && preview.voiceId === selectedVoice.id) {
      return;
    }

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
    notify();
    renderSettingsVoicePreviewControls();

    const isStale = () => (
      state.disposed ||
      reqSeq !== preview.reqSeq ||
      !actions.isSettingsPageVisible() ||
      state.settingsTab !== "tts" ||
      getSettingsDraftTtsEngine() !== snapEngine ||
      getSelectedSettingsVoiceId(snapEngine) !== snapVoiceId
    );

    let payload = null;
    const previewBody = { engine: snapEngine, voice_id: snapVoiceId };
    if (snapEngine === "omnivoice" && Array.isArray(selectedVoice.supported_languages) && selectedVoice.supported_languages.length > 0) {
      previewBody.language = selectedVoice.supported_languages.some((tag) => languageMatchesVoice(tag, selectedVoice.language))
        ? selectedVoice.language
        : selectedVoice.supported_languages[0];
    } else if (selectedVoice.language) {
      previewBody.language = selectedVoice.language;
    }
    try {
      payload = await actions.apiRequest("/api/tts/voices/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(previewBody),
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
      notify();
      renderSettingsVoicePreviewControls();
      return;
    }

    if (isStale()) return;
    preview.abort = null;

    const audioUrl = payload && typeof payload.audio_url === "string" ? payload.audio_url.trim() : "";
    if (!audioUrl || !audioUrl.startsWith("/api/tts/voices/preview/")) {
      preview.status = "error";
      preview.error = { key: "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ." };
      notify();
      renderSettingsVoicePreviewControls();
      return;
    }

    const doc = core.getDoc();
    if (!doc || !els.settingsVoicePreviewAudioSlot) {
      preview.status = "error";
      preview.error = { key: "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ." };
      notify();
      renderSettingsVoicePreviewControls();
      return;
    }

    pauseMainProjectPlayerForPreview();
    bindSettingsPreviewMainAudioGuard();
    releaseSettingsPreviewAudio();

    const displayLabel = (payload && payload.voice_label ? String(payload.voice_label).trim() : "") || snapVoiceLabel;
    let mountedAudio = null;

    const handleEnded = () => {
      if (state.disposed || reqSeq !== preview.reqSeq || !mountedAudio || preview.audioEl !== mountedAudio) return;
      preview.status = "ready";
      notify();
      renderSettingsVoicePreviewControls();
    };
    const handleError = () => {
      if (state.disposed || reqSeq !== preview.reqSeq || !mountedAudio || preview.audioEl !== mountedAudio) return;
      releaseSettingsPreviewAudio();
      preview.status = "error";
      preview.error = { key: "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại." };
      notify();
      renderSettingsVoicePreviewControls();
    };
    const handlePlay = () => {
      if (state.disposed || reqSeq !== preview.reqSeq || !mountedAudio || preview.audioEl !== mountedAudio) return;
      pauseMainProjectPlayerForPreview();
      preview.status = "playing";
      preview.error = null;
      notify();
      renderSettingsVoicePreviewControls();
    };
    const handlePause = () => {
      if (state.disposed || reqSeq !== preview.reqSeq || !mountedAudio || preview.audioEl !== mountedAudio) return;
      if (!mountedAudio.ended && preview.status === "playing") {
        preview.status = "ready";
        notify();
        renderSettingsVoicePreviewControls();
      }
    };
    const handleAudioRef = (node) => {
      if (node) mountedAudio = node;
    };
    const audioHandlers = {
      audioRef: handleAudioRef,
      onEnded: handleEnded,
      onError: handleError,
      onPlay: handlePlay,
      onPause: handlePause,
    };

    preview.audioHandlers = audioHandlers;
    preview.audioUrl = audioUrl;
    preview.source = (payload && typeof payload.source === "string") ? payload.source : "";
    preview.voiceLabel = displayLabel;
    preview.status = "playing";
    preview.error = null;
    notify();
    renderSettingsVoicePreviewControls();

    if (!mountedAudio && typeof els.settingsVoicePreviewAudioSlot.querySelector === "function") {
      mountedAudio = els.settingsVoicePreviewAudioSlot.querySelector("audio");
    }
    if (!mountedAudio) {
      preview.audioHandlers = null;
      preview.audioUrl = "";
      preview.status = "error";
      preview.error = { key: "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ." };
      notify();
      renderSettingsVoicePreviewControls();
      return;
    }

    preview.audioEl = mountedAudio;
    renderSettingsVoicePreviewControls();

    try {
      const playRes = typeof mountedAudio.play === "function" ? mountedAudio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (state.disposed || reqSeq !== preview.reqSeq) return;
      if (err && err.name === "AbortError") return;
      preview.status = "ready";
      preview.error = {
        key: "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Dùng trình phát bên dưới hoặc bấm Thử lại.",
      };
      notify();
      renderSettingsVoicePreviewControls();
    }
  }

  function renderSettingsVoiceLibrary() {
    const engine = getSettingsDraftTtsEngine();
    const engineLabel = getTtsEngineDisplayName(engine);
    const entry = getVoiceCatalogEntry(engine);
    const isOmni = engine === "omnivoice";
    const readyCount = entry.status === "ready" && Number.isInteger(entry.count) ? entry.count : null;
    const omniLibraryBusy = Boolean(
      state.settingsBusy || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || isOmniBatchBusy(),
    );

    let summary = "";
    if (entry.status === "loading" || entry.status === "idle") {
      summary = core.t("Đang nạp danh sách giọng đọc {engine}…", { engine: engineLabel });
    } else if (entry.status === "error") {
      summary = core.t(
        "Chưa tải được danh sách giọng đọc {engine} (máy chủ cục bộ đang ngoại tuyến hoặc gặp lỗi).",
        { engine: engineLabel },
      );
    } else if (readyCount !== null && readyCount > 0) {
      summary = isOmni
        ? core.t("Chọn giọng đọc để xem chi tiết, nghe thử, sửa hoặc xóa.")
        : core.t("Chọn giọng đọc trong danh sách rồi bấm Nghe thử.");
    } else if (isOmni) {
      summary = core.t(
        "Tạo giọng cục bộ với 1–8 tệp Trung tính; Vui, Buồn, Giận là tùy chọn.",
      );
    } else {
      summary = core.t("Chưa có giọng đọc nào cho {engine}.", { engine: engineLabel });
    }

    const voices = entry.status === "ready" && Array.isArray(entry.voices) ? entry.voices : [];
    const uiLoc = core.uiLocale();
    const localizedVoices = voices.map((v) => {
      const languageTags = formatVoiceLanguageTagBadges(v, { t: core.t, locale: uiLoc });
      const languageLabel = languageTags.length > 0
        ? languageTags.map((tag) => tag.label).join(", ")
        : (v && v.language
          ? formatSourceLanguageLabel(v.language, { t: core.t, locale: uiLoc })
          : "");
      return {
        ...v,
        languageTags,
        languageLabel,
      };
    });
    const selectedId = voices.length > 0 ? reconcileSelectedVoiceForEngine(engine) : "";

    let stateMessage = "";
    if (voices.length === 0) {
      if (entry.status === "loading" || entry.status === "idle") {
        stateMessage = core.t("Đang nạp danh sách giọng đọc {engine}…", { engine: engineLabel });
      } else if (entry.status === "error") {
        stateMessage = entry.error
          || core.t("Chưa tải được danh sách giọng đọc {engine} (máy chủ cục bộ đang ngoại tuyến hoặc gặp lỗi).", { engine: engineLabel });
      } else if (isOmni) {
        stateMessage = core.t("Chưa có giọng OmniVoice nào. Bấm «Thêm giọng» để thêm mới.");
      } else {
        stateMessage = core.t("Chưa có giọng đọc nào cho {engine}.", { engine: engineLabel });
      }
    }

    patchVoiceLibraryModel(ctx.settingsPresentation, {
      engine,
      engineLabel,
      heading: core.t("Thư viện giọng đọc — {engine}", { engine: engineLabel }),
      summary,
      countText: readyCount === null ? "" : core.t("{count} giọng", { count: readyCount }),
      countHidden: readyCount === null,
      isOmni,
      omniActionsDisabled: omniLibraryBusy,
      listVisible: localizedVoices.length > 0,
      listAriaLabel: localizedVoices.length > 0 ? core.t("Danh sách giọng đọc {engine}", { engine: engineLabel }) : "",
      voices: Object.freeze(localizedVoices),
      selectedVoiceId: selectedId,
      stateVisible: voices.length === 0,
      stateClassName: entry.status === "error"
        ? "settings-voice-library-state is-error"
        : "settings-voice-library-state",
      stateMessage,
      showRetry: voices.length === 0 && entry.status === "error",
      retryLabel: core.t("Thử nạp lại"),
    });

    actions.renderSettingsOmniVoiceDetail();
    renderSettingsVoicePreviewControls();
  }

  return {
    getSettingsDraftTtsEngine,
    getTtsEngineDisplayName,
    isOmniBatchBusy,
    renderSidebarOmniAddVoice,
    getVoiceCatalogEntry,
    normalizePublicVoiceList,
    reconcileSelectedVoiceForEngine,
    getSelectedSettingsVoiceId,
    getSelectedSettingsVoice,
    applyVoiceCatalogPayload,
    upsertVoiceInCatalog,
    removeVoiceFromCatalog,
    extractSavedTtsEngineFromKnownState,
    ensureVoiceCatalogLoaded,
    preloadSavedEngineVoiceCatalog,
    pauseMainProjectPlayerForPreview,
    bindSettingsPreviewMainAudioGuard,
    releaseSettingsPreviewAudio,
    stopSettingsVoicePreview,
    renderSettingsVoicePreviewControls,
    selectSettingsVoice,
    handleSettingsVoicePreviewClick,
    renderSettingsVoiceLibrary,
  };
}
