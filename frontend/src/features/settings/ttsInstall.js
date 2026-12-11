import {
  TTS_ENGINE_LABELS,
  TTS_INSTALL_ACTIVE_STORAGE_KEY,
  TTS_INSTALL_ENGINES,
  TTS_INSTALL_PHASE_LABELS,
  TTS_INSTALL_POLL_MS,
  isCpuOnlyTtsEngine,
} from "../studio/constants.js";
import {
  patchVoiceDialogModel,
  setInstallSlotInModel,
} from "./presentation/updaters.js";

export function createTtsInstallModule(ctx) {
  const { state, els, actions, core, lifecycle, notify } = ctx;
  const ttsInstallInflightGet = {};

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
      return `${core.uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} GB`;
    }
    if (n >= mb) {
      const val = n / mb;
      const digits = val >= 100 ? 0 : 1;
      return `${core.uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} MB`;
    }
    if (n >= kb) {
      const val = n / kb;
      const digits = val >= 100 ? 0 : 1;
      return `${core.uiNumber(val, { minimumFractionDigits: digits, maximumFractionDigits: digits })} KB`;
    }
    return `${core.uiNumber(Math.round(n))} B`;
  }

  function loadRememberedInstallingEngines() {
    const win = core.getWin();
    try {
      if (!win || !win.sessionStorage) return [];
      const raw = win.sessionStorage.getItem(TTS_INSTALL_ACTIVE_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed.map((e) => normalizeTtsEngine(e)).filter(Boolean);
    } catch (_err) {
      return [];
    }
  }

  function syncRememberedInstallingEngines() {
    const win = core.getWin();
    try {
      if (!win || !win.sessionStorage) return;
      const active = TTS_INSTALL_ENGINES.filter((eng) => {
        const entry = state.ttsInstallByEngine[eng];
        return Boolean(entry && entry.state === "installing");
      });
      if (active.length === 0) {
        win.sessionStorage.removeItem(TTS_INSTALL_ACTIVE_STORAGE_KEY);
      } else {
        win.sessionStorage.setItem(TTS_INSTALL_ACTIVE_STORAGE_KEY, JSON.stringify(active));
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
        return core.t(TTS_INSTALL_PHASE_LABELS[rawPhase]);
      }
      return rawMsg;
    }
    if (normalizedMsgKey && TTS_INSTALL_PHASE_LABELS[normalizedMsgKey]) {
      return core.t(TTS_INSTALL_PHASE_LABELS[normalizedMsgKey]);
    }
    if (rawMsg && !isLowLevelTtsText(rawMsg)) {
      return rawMsg;
    }
    return engineLabel
      ? core.t("Đang tải và thiết lập mô hình {engine} trên máy cục bộ…", { engine: engineLabel })
      : core.t("Đang tải và thiết lập mô hình giọng đọc trên máy cục bộ…");
  }

  function formatTtsInstallIdleMessage() {
    return core.t("Studio sẽ tải và cài trên máy này.");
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
    if (actions.isSettingsPageVisible() && state.settingsTtsEngine === norm && els.settingsTtsDevice) {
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
      lifecycle.clearTimeout(timer);
      delete state.ttsInstallPollTimers[engine];
    }
  }

  function stopAllTtsInstallPolls() {
    for (const engine of Object.keys(state.ttsInstallPollTimers)) {
      stopTtsInstallPoll(engine);
    }
  }

  function scheduleTtsInstallPoll(engine) {
    if (state.disposed) return;
    const norm = normalizeTtsEngine(engine);
    if (!norm) return;
    stopTtsInstallPoll(norm);
    const entry = state.ttsInstallByEngine[norm];
    if (!entry || entry.state !== "installing") return;
    state.ttsInstallPollTimers[norm] = lifecycle.setTimeout(async () => {
      delete state.ttsInstallPollTimers[norm];
      if (state.disposed) return;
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

  async function fetchTtsInstallStatus(engine, { fromPoll = false, force = false } = {}) {
    if (state.disposed) return null;
    const norm = normalizeTtsEngine(engine);
    if (!norm) return null;
    if (state.ttsInstallEndpointUnavailable && !force) return null;
    if (!fromPoll && !force && ttsInstallInflightGet[norm]) {
      return ttsInstallInflightGet[norm];
    }
    const seq = nextTtsInstallSeq(norm);
    const task = (async () => {
      try {
        const { payload } = await actions.apiRequestWithStatus(`/api/tts/install?engine=${encodeURIComponent(norm)}`);
        if (state.disposed || seq !== state.ttsInstallSeq[norm]) return null;
        state.ttsInstallPollErrors[norm] = 0;
        return ingestTtsInstallPayload(payload, { fallbackEngine: norm, fromPoll });
      } catch (err) {
        if (state.disposed || seq !== state.ttsInstallSeq[norm]) return null;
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
            notify();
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
      if (state.ttsInstallSubmitting[engine] || (prev && prev.state === "installing" && next.state !== "installing")) {
        return prev;
      }
    }
    if (!fromUserPost && state.ttsInstallSubmitting[engine] && next.state !== "installing") {
      return prev;
    }
    if (fromLocaleRefresh && prev && prev.state === "installing" && next.state !== "installing") {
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

    notify();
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
    if (state.disposed) return null;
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
    notify();
    renderAllTtsInstallSurfaces();

    const body = { engine: norm };
    const resolvedDevice = resolvePreferredInstallDevice(norm, device);
    if (resolvedDevice) {
      body.device = resolvedDevice;
    }

    try {
      const { payload } = await actions.apiRequestWithStatus("/api/tts/install", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (state.disposed || seq !== state.ttsInstallSeq[norm]) return null;
      state.ttsInstallSubmitting[norm] = false;
      const result = ingestTtsInstallPayload(payload, { fallbackEngine: norm, fromUserPost: true });
      return result;
    } catch (err) {
      if (state.disposed || seq !== state.ttsInstallSeq[norm]) return null;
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
      notify();
      renderAllTtsInstallSurfaces();
      return fallbackErr;
    } finally {
      if (!state.disposed && state.ttsInstallSubmitting[norm]) {
        state.ttsInstallSubmitting[norm] = false;
        notify();
        renderAllTtsInstallSurfaces();
      }
    }
  }

  async function refreshCurrentVoiceCatalogAfterInstall(engine, { allowStaleRetry = true } = {}) {
    if (state.disposed) return null;
    const detail = state.projectDetail;
    if (!detail || !detail.id) return null;
    const targetProjectId = detail.id;
    const targetRunNumber = Number.isInteger(detail.active_run_number) && detail.active_run_number > 0
      ? detail.active_run_number
      : 1;
    const targetVolumeId = detail.selected_volume_id === undefined ? null : detail.selected_volume_id;
    const refreshLang = actions.getEditionLanguage(detail);
    const dialogOpenAtStart = Boolean(els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole);
    const dialogRoleAtStart = dialogOpenAtStart ? state.pendingVoiceRole.role : null;

    try {
      const refreshBody = {
        expected_run_number: targetRunNumber,
        volume_id: targetVolumeId,
      };
      if (refreshLang) refreshBody.language = refreshLang;
      const updated = await actions.apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/catalog/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(refreshBody),
      });
      if (state.disposed) return null;
      const stillSameProject = Boolean(
        state.projectDetail &&
        state.projectDetail.id === targetProjectId &&
        (state.projectDetail.active_run_number || 1) === targetRunNumber &&
        actions.isViewingScope(targetProjectId, targetVolumeId),
      );
      if (!stillSameProject) return updated;

      state.voicesData = updated;
      if (updated && updated.tts_install && typeof updated.tts_install === "object") {
        ingestTtsInstallPayload(updated.tts_install, { fallbackEngine: updated.engine || engine });
      }
      actions.renderVoicesList(updated);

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
        actions.syncVoiceDialogContext(activeRole, updated, { resetLock: false });
        actions.populateVoiceDialogSelect(updated, selectedVoice || (activeRole ? activeRole.voice_id : ""));
        actions.setVoiceDialogError("");
        const canEdit = updated.can_edit !== false;
        core.setButtonDisabled(els.voiceDialogSaveBtn, !canEdit);
        renderVoiceDialogTtsInstall(updated);
        const doc = core.getDoc();
        const curActive = doc ? doc.activeElement : null;
        if (
          els.voiceDialog &&
          els.voiceDialog.open &&
          typeof els.voiceDialog.contains === "function" &&
          (!curActive || !els.voiceDialog.contains(curActive))
        ) {
          if (els.voiceDialogSelect && !els.voiceDialogSelect.disabled && (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)) {
            core.safeFocus(els.voiceDialogSelect);
          } else {
            core.safeFocus(els.voiceRefreshCatalogBtn || els.voiceDialogCancelBtn);
          }
        }
      }

      actions.loadProject(targetProjectId, targetVolumeId, {
        silent: true,
        background: true,
        skipAuxFetches: true,
        language: refreshLang,
      }).catch(() => {});
      return updated;
    } catch (err) {
      if (state.disposed) return null;
      if (allowStaleRetry && err && err.code === "stale_run" && state.selectedProjectId === targetProjectId) {
        const freshDetail = await actions.loadProject(targetProjectId, state.selectedVolumeId, {
          silent: true,
          background: true,
          skipAuxFetches: true,
          language: refreshLang,
        }).catch(() => null);
        if (!state.disposed && freshDetail && freshDetail.id === targetProjectId) {
          return refreshCurrentVoiceCatalogAfterInstall(engine, { allowStaleRetry: false });
        }
      }
      if (actions.isViewingScope(targetProjectId, targetVolumeId)) {
        await actions.loadVoices(targetProjectId, targetVolumeId, { language: refreshLang }).catch(() => {});
      }
      return null;
    }
  }

  async function handleTtsInstallCompleted(engine, _status) {
    if (state.disposed) return;
    const engineLabel = getTtsEngineLabel(engine) || engine;
    core.showToast(core.t("Đã cài xong mô hình {engine}.", { engine: engineLabel }), "success");

    actions.ensureVoiceCatalogLoaded(engine, { force: true, background: true }).catch(() => {});
    actions.refreshStatus().catch(() => {});

    if (actions.isSettingsPageVisible()) {
      const pid = state.selectedProjectId || null;
      const query = pid ? `?project_id=${encodeURIComponent(pid)}` : "";
      const snapSeq = state.settingsLoadSeq;
      actions.apiRequest(`/api/settings${query}`)
        .then((data) => {
          if (!state.disposed && actions.isSettingsPageVisible() && state.settingsLoadSeq === snapSeq) {
            actions.hydrateSettingsPage(data, {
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
          ? core.t("{percent}% · {downloaded} / {total}", {
              percent: core.uiNumber(progressPct),
              downloaded: formatBytesVi(clamped),
              total: formatBytesVi(status.total_bytes),
            })
          : core.t("{percent}% · {total}", {
              percent: core.uiNumber(progressPct),
              total: formatBytesVi(status.total_bytes),
            });
      } else {
        if (downloaded !== null && downloaded > 0 && estimated !== null) {
          progressText = core.t("Đã tải {downloaded} (ước tính ~{estimated})", {
            downloaded: formatBytesVi(downloaded),
            estimated: formatBytesVi(estimated),
          });
        } else if (downloaded !== null && downloaded > 0) {
          progressText = core.t("Đã tải {downloaded}…", { downloaded: formatBytesVi(downloaded) });
        } else if (estimated !== null) {
          progressText = core.t("Đang tải xuống (ước tính ~{estimated})…", { estimated: formatBytesVi(estimated) });
        } else {
          progressText = core.t("Đang tải xuống và cài đặt…");
        }
      }

      return {
        visible: true,
        mode: "installing",
        tone: "installing",
        showCta: true,
        ctaDisabled: true,
        ctaLabel: engineLabel ? core.t("Đang cài {engine}…", { engine: engineLabel }) : core.t("Đang cài…"),
        title: core.t("Đang cài mô hình giọng đọc"),
        engine: eng,
        engineLabel: "",
        sizeText: "",
        message: formatTtsInstallPhaseMessage(status, engineLabel),
        progressKind,
        progressPct,
        progressText,
        progressValueText: progressText,
        progressAriaLabel: engineLabel
          ? core.t("Tiến độ cài mô hình {engine}", { engine: engineLabel })
          : core.t("Tiến độ cài mô hình giọng đọc"),
      };
    }

    if (status.state === "error") {
      const canRetry = status.available !== false;
      const sizeText = status.total_bytes
        ? formatBytesVi(status.total_bytes)
        : (status.estimated_bytes ? `~${formatBytesVi(status.estimated_bytes)}` : "");
      const fallbackErrMsg = status.clientErrorKind === "poll_disconnect"
        ? core.t("Mất kết nối khi theo dõi quá trình cài mô hình giọng đọc. Kiểm tra mạng hoặc máy chủ rồi thử lại.")
        : (engineLabel
          ? core.t("Không thể cài mô hình {engine}. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại.", { engine: engineLabel })
          : core.t("Không thể cài mô hình giọng đọc. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại."));
      return {
        visible: true,
        mode: "error",
        tone: "error",
        showCta: canRetry,
        ctaDisabled: false,
        ctaLabel: engineLabel ? core.t("Thử cài lại {engine}", { engine: engineLabel }) : core.t("Thử cài lại"),
        title: core.t("Cài mô hình giọng đọc thất bại"),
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
        ctaLabel: engineLabel ? core.t("Cài {engine}", { engine: engineLabel }) : core.t("Cài mô hình giọng đọc"),
        title: core.t("Cài mô hình giọng đọc"),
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
        title: core.t("Mô hình giọng đọc"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message || (engineLabel
          ? core.t("Chưa thể cài tự động mô hình {engine}. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.", { engine: engineLabel })
          : core.t("Chưa thể cài tự động mô hình giọng đọc. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.")),
        progressKind: "none",
      };
    }

    if (status.available === false && status.message) {
      return {
        visible: true,
        mode: "notice",
        tone: "warning",
        showCta: false,
        ctaDisabled: true,
        ctaLabel: "",
        title: core.t("Cần bổ sung dữ liệu giọng"),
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
        title: core.t("Chưa đủ dữ liệu giọng"),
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
        title: core.t("Mô hình giọng đọc đã sẵn sàng"),
        engine: eng,
        engineLabel,
        sizeText: "",
        message: status.message || (engineLabel
          ? core.t("Đã cài xong mô hình {engine} và sẵn sàng sử dụng.", { engine: engineLabel })
          : core.t("Đã cài xong mô hình giọng đọc và sẵn sàng sử dụng.")),
        progressKind: "none",
      };
    }

    return { visible: false, mode: "hidden", showCta: false };
  }

  function buildTtsInstallCardProps(view, opts = {}) {
    const engine = normalizeTtsEngine(opts.engine);
    const resolvedEngine = (view && view.engine) || engine;
    const resolvedContext = opts.context || "";
    const deviceProvider = typeof opts.deviceProvider === "function" ? opts.deviceProvider : null;
    const showSettingsLink = Boolean(view && view.mode === "notice" && resolvedContext !== "settings");
    return {
      view,
      compact: Boolean(opts.compact),
      engine: resolvedEngine,
      context: resolvedContext,
      defaultProgressAriaLabel: core.t("Tiến độ cài mô hình giọng đọc"),
      defaultCtaAriaLabel: core.t("Cài mô hình giọng đọc"),
      showSettingsLink,
      settingsLinkLabel: showSettingsLink ? core.t("Mở Cài đặt → Giọng đọc & FFmpeg") : "",
      onOpenSettings: (event) => {
        const opener = event && event.currentTarget ? event.currentTarget : null;
        if (els.voiceDialog && els.voiceDialog.open) {
          actions.cancelPendingVoiceDialogClose();
          state.pendingVoiceRole = null;
          core.closeModalAndRestoreFocus(els.voiceDialog, { restoreFocus: false });
        }
        actions.closeDrawers();
        actions.openSettingsPage("tts", { opener });
      },
      onInstall: () => {
        if (!resolvedEngine) return;
        const explicitDevice = deviceProvider ? deviceProvider() : null;
        startTtsModelInstall(resolvedEngine, {
          device: explicitDevice,
          source: resolvedContext,
        });
      },
    };
  }

  function buildHiddenSlotDescriptor(container, prevSlot = null, focusFallback = null) {
    const doc = core.getDoc();
    const activeEl = doc ? doc.activeElement : null;
    const hadFocus = Boolean(
      container &&
      !container.hidden &&
      activeEl &&
      typeof container.contains === "function" &&
      container.contains(activeEl),
    );
    if (!hadFocus && prevSlot && !prevSlot.visible) {
      return prevSlot;
    }
    const prevFocusRequestSeq = (prevSlot && prevSlot.focusRequestSeq) || 0;
    const prevFocusFallbackSeq = (prevSlot && prevSlot.focusFallbackSeq) || 0;
    const fallbackFn = typeof focusFallback === "function"
      ? focusFallback
      : (prevSlot && typeof prevSlot.focusFallback === "function" ? prevSlot.focusFallback : null);
    return {
      visible: false,
      view: null,
      focusRequestSeq: prevFocusRequestSeq,
      focusFallbackSeq: hadFocus && fallbackFn ? prevFocusFallbackSeq + 1 : prevFocusFallbackSeq,
      focusFallback: fallbackFn,
    };
  }

  function buildInstallSlotDescriptor(container, prevSlot = null, opts = {}) {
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
    const focusFallback = typeof opts.focusFallback === "function" ? opts.focusFallback : null;
    if (!view.visible) {
      return buildHiddenSlotDescriptor(container, prevSlot, focusFallback);
    }

    const doc = core.getDoc();
    const activeEl = doc ? doc.activeElement : null;
    const prevCtaBtn = container && typeof container.querySelector === "function"
      ? container.querySelector('[data-tts-install-action="install"]')
      : null;
    const focusOnBtn = Boolean(activeEl && prevCtaBtn && activeEl === prevCtaBtn);
    const prevFocusRequestSeq = (prevSlot && prevSlot.focusRequestSeq) || 0;
    const prevFocusFallbackSeq = (prevSlot && prevSlot.focusFallbackSeq) || 0;
    const nextFocusRequestSeq = focusOnBtn && view.ctaDisabled
      ? prevFocusRequestSeq + 1
      : prevFocusRequestSeq;
    const nextFocusFallbackSeq = focusOnBtn && !view.showCta && focusFallback
      ? prevFocusFallbackSeq + 1
      : prevFocusFallbackSeq;

    return {
      visible: true,
      ...buildTtsInstallCardProps(view, opts),
      focusRequestSeq: nextFocusRequestSeq,
      focusFallbackSeq: nextFocusFallbackSeq,
      focusFallback,
    };
  }

  function resolveReactInstallSlotKey(container, context) {
    if (!ctx.settingsPresentation) return null;
    const id = container && typeof container.id === "string" ? container.id : "";
    if ((els.settingsTtsInstall && container === els.settingsTtsInstall) || id === "settings-tts-install") {
      return "settings";
    }
    if ((els.voiceDialogTtsInstall && container === els.voiceDialogTtsInstall) || id === "voice-dialog-tts-install") {
      return "voiceDialog";
    }
    if ((els.sidebarTtsInstall && container === els.sidebarTtsInstall) || id === "sidebar-tts-install") {
      return "sidebar";
    }
    if ((els.phaseAssignVoicesTtsInstall && container === els.phaseAssignVoicesTtsInstall) || id === "phase-assign-voices-tts-install") {
      return "phaseAssignVoices";
    }
    if (!container) {
      if (context === "settings") return "settings";
      if (context === "voice_dialog") return "voiceDialog";
      if (context === "sidebar") return "sidebar";
      if (context === "phase3_panel") return "phaseAssignVoices";
    }
    return null;
  }

  function hideReactInstallSlot(slotKey, container, focusFallback = null) {
    if (ctx.settingsPresentation && slotKey) {
      const prevSlot = ctx.settingsPresentation.getSnapshot().installSlots[slotKey];
      const nextSlot = buildHiddenSlotDescriptor(container, prevSlot, focusFallback);
      setInstallSlotInModel(ctx.settingsPresentation, slotKey, nextSlot);
      return false;
    }
    if (!container) return false;
    const doc = core.getDoc();
    const activeEl = doc ? doc.activeElement : null;
    const hadFocus = Boolean(
      !container.hidden &&
      activeEl &&
      typeof container.contains === "function" &&
      container.contains(activeEl),
    );
    container.hidden = true;
    core.clearSettingsDialogHost(container);
    if (hadFocus && typeof focusFallback === "function") {
      focusFallback();
    }
    return false;
  }

  function renderTtsInstallCard(container, opts = {}) {
    const resolvedContext = opts.context || "";
    const reactSlotKey = resolveReactInstallSlotKey(container, resolvedContext);
    if (reactSlotKey) {
      const prevSlot = ctx.settingsPresentation.getSnapshot().installSlots[reactSlotKey];
      const nextSlot = buildInstallSlotDescriptor(container, prevSlot, opts);
      setInstallSlotInModel(ctx.settingsPresentation, reactSlotKey, nextSlot);
      return Boolean(nextSlot && nextSlot.visible);
    }

    // Dynamic non-shell install host fallback (only for genuine non-shell consumers).
    if (!container) return false;
    const engine = normalizeTtsEngine(opts.engine);
    const status = engine ? (state.ttsInstallByEngine[engine] || null) : null;
    const view = describeTtsInstallView(status, {
      engine,
      context: resolvedContext,
      submitting: Boolean(engine && state.ttsInstallSubmitting[engine]),
      ttsReady: opts.ttsReady,
      ttsError: opts.ttsError || "",
      justCompleted: Boolean(engine && state.ttsInstallJustCompleted[engine]),
    });

    const doc = core.getDoc();
    if (!view.visible) {
      const activeEl = doc ? doc.activeElement : null;
      const hadFocus = Boolean(
        !container.hidden &&
        activeEl &&
        typeof container.contains === "function" &&
        container.contains(activeEl),
      );
      container.hidden = true;
      core.clearSettingsDialogHost(container);
      if (hadFocus && typeof opts.focusFallback === "function") {
        opts.focusFallback();
      }
      return false;
    }

    const activeEl = doc ? doc.activeElement : null;
    const prevCtaBtn = typeof container.querySelector === "function"
      ? container.querySelector('[data-tts-install-action="install"]')
      : null;
    const focusOnBtn = Boolean(activeEl && prevCtaBtn && activeEl === prevCtaBtn);
    const cardProps = buildTtsInstallCardProps(view, opts);

    core.renderSettingsDialogView(container, "SettingsTtsInstallCard", cardProps);

    container.hidden = false;
    if (focusOnBtn && !view.showCta && typeof opts.focusFallback === "function") {
      opts.focusFallback();
    } else if (focusOnBtn && view.ctaDisabled) {
      const cardEl = typeof container.querySelector === "function"
        ? container.querySelector(".tts-install-card")
        : null;
      core.safeFocus(cardEl);
    }
    return true;
  }

  const ttsInstallBridge = {
    render: renderTtsInstallCard,
    describeSlot: (container, prevSlot, opts) => buildInstallSlotDescriptor(container, prevSlot, opts),
    hideSlot: (container, prevSlot, focusFallback = null) => buildHiddenSlotDescriptor(container, prevSlot, focusFallback),
    getStatus: (engine) => state.ttsInstallByEngine[normalizeTtsEngine(engine)] || null,
  };

  function renderSidebarTtsInstall(voicesData = state.voicesData) {
    if (!els.sidebarTtsInstall && !ctx.settingsPresentation) return false;
    const focusFallback = () => {
      const firstVoiceBtn = els.voiceList && typeof els.voiceList.querySelector === "function"
        ? els.voiceList.querySelector("button")
        : null;
      core.safeFocus(firstVoiceBtn || els.primaryActionBtn);
    };
    if (!state.projectDetail) {
      return hideReactInstallSlot("sidebar", els.sidebarTtsInstall, focusFallback);
    }
    const engine = resolveActiveVoiceEngine(voicesData);
    return renderTtsInstallCard(els.sidebarTtsInstall, {
      engine,
      context: "sidebar",
      compact: true,
      ttsReady: voicesData ? voicesData.tts_ready : undefined,
      ttsError: voicesData ? (voicesData.tts_error || "") : "",
      focusFallback,
    });
  }

  function renderPhaseAssignVoicesTtsInstall() {
    if (!els.phaseAssignVoicesTtsInstall && !ctx.settingsPresentation) return false;
    const detail = state.projectDetail;
    const phaseVoicesVisible = ctx.workspacePresentation
      ? !ctx.workspacePresentation.getSlice("phases").voicesViewHidden
      : Boolean(els.phaseVoicesView && !els.phaseVoicesView.hidden);
    const shouldMountHere = Boolean(
      detail &&
      !state.scopeTransitioning &&
      state.selectedPhaseId === "assign_voices" &&
      !phaseVoicesVisible,
    );
    const focusFallback = () => core.safeFocus(els.phaseStrip);
    if (!shouldMountHere) {
      return hideReactInstallSlot("phaseAssignVoices", els.phaseAssignVoicesTtsInstall, focusFallback);
    }
    const engine = resolveActiveVoiceEngine(state.voicesData);
    return renderTtsInstallCard(els.phaseAssignVoicesTtsInstall, {
      engine,
      context: "phase3_panel",
      compact: false,
      ttsReady: state.voicesData ? state.voicesData.tts_ready : undefined,
      ttsError: state.voicesData ? (state.voicesData.tts_error || "") : "",
      focusFallback,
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
    const isOmni = resolveActiveVoiceEngine(voicesData) === "omnivoice";
    const omniAddDisabled = !isOmni || Boolean(
      state.voiceBusy || state.voiceClosing || state.omniAddVoiceBusy || actions.isOmniBatchBusy(),
    );
    patchVoiceDialogModel(ctx.settingsPresentation, {
      omniRowHidden: !isOmni,
      omniAddDisabled,
    });
  }

  function syncVoiceDialogInstallAvailability(voicesData = state.voicesData) {
    const blocked = isVoiceChooserBlockedByMissingModel(voicesData);
    const multiVolume = actions.isMultiVolumeProject(state.projectDetail, voicesData);
    const canEdit = !(voicesData && voicesData.can_edit === false);
    const isOmni = resolveActiveVoiceEngine(voicesData) === "omnivoice";
    const omniAddDisabled = !isOmni || Boolean(
      state.voiceBusy || state.voiceClosing || state.omniAddVoiceBusy || actions.isOmniBatchBusy(),
    );

    patchVoiceDialogModel(ctx.settingsPresentation, {
      desc: blocked
        ? core.t("Cài mô hình giọng đọc trên máy để chọn giọng cho vai này, hoặc bấm Hủy để đóng.")
        : core.t("Chọn giọng đọc cục bộ rồi bấm Lưu giọng để áp dụng, hoặc Hủy để đóng."),
      choiceHidden: blocked,
      lockHidden: blocked || multiVolume,
      lockDisabled: blocked || multiVolume,
      refreshDisabled: blocked || Boolean(state.voiceBusy),
      saveHidden: blocked,
      saveDisabled: blocked || !canEdit || Boolean(state.voiceBusy),
      omniRowHidden: !isOmni,
      omniAddDisabled,
    });
  }

  function renderVoiceDialogTtsInstall(voicesData = state.voicesData, { forceOpen = false } = {}) {
    if (!els.voiceDialogTtsInstall && !ctx.settingsPresentation) return false;
    if (!els.voiceDialog || (!els.voiceDialog.open && !forceOpen)) {
      return hideReactInstallSlot("voiceDialog", els.voiceDialogTtsInstall, null);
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
          core.safeFocus(els.voiceDialogSelect);
        } else if (els.voiceRefreshCatalogBtn && !els.voiceRefreshCatalogBtn.disabled && (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)) {
          core.safeFocus(els.voiceRefreshCatalogBtn);
        } else {
          core.safeFocus(els.voiceDialogCancelBtn);
        }
      },
    });
  }

  function renderSettingsTtsInstall() {
    if (!els.settingsTtsInstall && !ctx.settingsPresentation) return false;
    const focusFallback = () => core.safeFocus(els.settingsProbeTtsBtn || els.settingsTtsEngine);
    const engine = normalizeTtsEngine(state.settingsTtsEngine || (els.settingsTtsEngine && els.settingsTtsEngine.value) || "");
    if (!engine) {
      return hideReactInstallSlot("settings", els.settingsTtsInstall, focusFallback);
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
      focusFallback,
    });
  }

  function renderAllTtsInstallSurfaces() {
    renderSidebarTtsInstall(state.voicesData);
    renderPhaseAssignVoicesTtsInstall();
    const phaseVoicesVisible = ctx.workspacePresentation
      ? !ctx.workspacePresentation.getSlice("phases").voicesViewHidden
      : Boolean(els.phaseVoicesView && !els.phaseVoicesView.hidden);
    if (phaseVoicesVisible) {
      actions.syncPhaseWorkspaces();
    }
    if (els.voiceDialog && els.voiceDialog.open) {
      renderVoiceDialogTtsInstall(state.voicesData);
    }
    renderSettingsTtsInstall();
  }

  return {
    normalizeTtsEngine,
    getTtsEngineLabel,
    formatBytesVi,
    loadRememberedInstallingEngines,
    syncRememberedInstallingEngines,
    parseNullableNonNegativeNumber,
    parseNullablePositiveNumber,
    isLowLevelTtsText,
    formatTtsInstallPhaseMessage,
    formatTtsInstallIdleMessage,
    normalizeTtsInstallPayload,
    resolveActiveVoiceEngine,
    resolvePreferredInstallDevice,
    nextTtsInstallSeq,
    stopTtsInstallPoll,
    stopAllTtsInstallPolls,
    scheduleTtsInstallPoll,
    getSettingsTtsReadinessComponent,
    shouldQueryTtsInstallForSettings,
    fetchTtsInstallStatus,
    maybeFetchTtsInstallForSettings,
    ingestTtsInstallPayload,
    startTtsModelInstall,
    refreshCurrentVoiceCatalogAfterInstall,
    handleTtsInstallCompleted,
    describeTtsInstallView,
    renderTtsInstallCard,
    ttsInstallBridge,
    renderSidebarTtsInstall,
    renderPhaseAssignVoicesTtsInstall,
    isVoiceChooserBlockedByMissingModel,
    syncVoiceDialogOmniRow,
    syncVoiceDialogInstallAvailability,
    renderVoiceDialogTtsInstall,
    renderSettingsTtsInstall,
    renderAllTtsInstallSurfaces,
  };
}
