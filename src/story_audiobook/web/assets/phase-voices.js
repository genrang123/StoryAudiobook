"use strict";

/*
 * StoryAudiobook Phase 3 Interactive Cast & Local Voice Preview (phase-voices.js)
 *
 * Mounted into #phase-voices-view by app.js via:
 *   window.StoryPhaseVoices.sync({
 *     host, active, detail, voices, openVoiceDialog, apiRequest, showToast
 *   })
 *
 * Guarantees:
 * - Strict CSP compliant (zero inline styles, zero blob: URLs, zero Web Speech fallback).
 * - Never autoplays on tab switch or sync; preview starts ONLY on explicit user activation.
 * - Plays real assigned local voice via POST /api/projects/{id}/voices/preview -> same-origin GET stream.
 * - Stops pending fetches and playing audio immediately when leaving tab, role, or scope.
 * - Reconciles role cards in place so editing via #voice-dialog returns focus to the Phase 3 role.
 */
(() => {
  const ENGINE_LABELS = {
    vieneu: "VieNeu",
    omnivoice: "OmniVoice",
    kokoro: "Kokoro ONNX",
  };

  const SYSTEM_ROLE_LABELS = {
    narrator: "Người kể chuyện",
    crowd: "Đám đông",
    extra_male: "Vai phụ nam",
    extra_female: "Vai phụ nữ",
  };

  const KNOWN_PREVIEW_REASONS = new Set([
    "Bộ giọng đọc cục bộ chưa sẵn sàng.",
    "Vai này chưa được gán giọng đọc.",
    "Giọng đã gán thuộc mô hình bộ đọc khác với mô hình hiện hành.",
    "Giọng đã gán không có trong danh mục giọng hiện hành.",
    "Chưa tìm thấy mẫu giọng OmniVoice trong thư mục giọng cục bộ.",
  ]);

  function getI18n() {
    return typeof window !== "undefined" && window.StudioI18n ? window.StudioI18n : null;
  }

  function formatTemplate(source, params) {
    if (!params || typeof source !== "string") return String(source ?? "");
    return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
      Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : match
    ));
  }

  function t(source, params) {
    const i18n = getI18n();
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return formatTemplate(source, params);
  }

  function uiNumber(value, options) {
    const i18n = getI18n();
    if (i18n && typeof i18n.number === "function") {
      return i18n.number(value, options);
    }
    const num = Number(value);
    if (!Number.isFinite(num)) return String(value ?? "");
    try {
      return new Intl.NumberFormat("vi-VN", options).format(num);
    } catch (_err) {
      return String(num);
    }
  }

  function resolveRoleLabel(item) {
    const roleKey = item && typeof item.role === "string" ? item.role : "";
    const rawLabel = item && item.label != null ? String(item.label).trim() : "";
    if (Object.hasOwn(SYSTEM_ROLE_LABELS, roleKey)) {
      if (roleKey === "narrator" && rawLabel === "Người kể") return t("Người kể");
      return t(SYSTEM_ROLE_LABELS[roleKey]);
    }
    return rawLabel || roleKey;
  }

  function formatKnownPreviewReason(rawReason, fallbackKey) {
    const cleaned = rawReason != null ? String(rawReason).trim() : "";
    if (!cleaned) return t(fallbackKey);
    if (KNOWN_PREVIEW_REASONS.has(cleaned)) return t(cleaned);
    return cleaned;
  }

  function setRoleError(roleKey, entry) {
    if (!entry) {
      state.roleErrors.delete(roleKey);
      return;
    }
    if (typeof entry === "string") {
      state.roleErrors.set(roleKey, { key: "", raw: entry });
      return;
    }
    state.roleErrors.set(roleKey, { key: entry.key || "", raw: entry.raw || "" });
  }

  function getRoleErrorText(roleKey) {
    const entry = state.roleErrors.get(roleKey);
    if (!entry) return "";
    if (typeof entry === "string") return entry;
    if (entry.key) return t(entry.key);
    return entry.raw || "";
  }

  const state = {
    host: null,
    active: false,
    scopeKey: "",
    detail: null,
    voices: null,
    callbacks: {
      openVoiceDialog: null,
      apiRequest: null,
      showToast: null,
      ttsInstall: null,
    },
    expandedRole: null,
    previewRole: null,
    previewVoiceId: "",
    previewStatus: "idle", // "idle" | "loading" | "playing"
    previewSource: "",
    previewReqSeq: 0,
    previewAbort: null,
    roleErrors: new Map(), // roleKey -> error message string
    cardRefs: new Map(), // roleKey -> DOM refs
    rootEl: null,
    audioEl: null,
    mainAudioBound: false,
    dialogReturnRole: null,
    dialogCloseBound: false,
  };

  function safeFocus(node) {
    if (node && typeof node.focus === "function") {
      try {
        node.focus();
      } catch (_err) {
        // Ignore focus errors in detached/mock environments.
      }
    }
  }

  function avatarApi() {
    return typeof window !== "undefined" ? (window.StoryAudiobookAvatars || null) : null;
  }

  function buildScopeKey(detail) {
    if (!detail || !detail.id) return "";
    const runNum = Number.isInteger(detail.active_run_number) ? detail.active_run_number : 1;
    const vol = detail.selected_volume_id === undefined
      ? "default"
      : (detail.selected_volume_id === null ? "all" : String(detail.selected_volume_id));
    return `${detail.id}|${runNum}|${vol}`;
  }

  function voicesMatchesDetail(detail, voices) {
    if (!detail || !voices) return false;
    if (voices.project_id && voices.project_id !== detail.id) return false;
    if (
      Number.isInteger(voices.active_run_number) &&
      Number.isInteger(detail.active_run_number) &&
      voices.active_run_number !== detail.active_run_number
    ) {
      return false;
    }
    if (
      voices.selected_volume_id !== undefined &&
      detail.selected_volume_id !== undefined &&
      voices.selected_volume_id !== detail.selected_volume_id
    ) {
      return false;
    }
    return true;
  }

  function isMultiVolumeDetail(detail, voices = null) {
    if (detail && Array.isArray(detail.volumes)) {
      return detail.volumes.length > 1;
    }
    if (voices && typeof voices.is_multi_volume === "boolean") {
      return voices.is_multi_volume;
    }
    return false;
  }

  function isRoleValidlyAssigned(item, voices) {
    return Boolean(
      item &&
      item.assigned &&
      item.model_matches &&
      (!voices || !voices.catalog_loaded || item.valid_in_catalog),
    );
  }

  function describeRoleVoice(item, voices) {
    if (!item || !item.assigned) {
      return {
        text: t("Chưa gán giọng"),
        tone: "unassigned",
        assignedValid: false,
      };
    }
    const label = item.voice_label || item.voice_id || t("Chưa rõ");
    if (!item.model_matches) {
      return {
        text: t("Khác mô hình ({label})", { label }),
        tone: "warning",
        assignedValid: false,
      };
    }
    if (voices && voices.catalog_loaded && !item.valid_in_catalog) {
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

  function evaluateRolePreviewEligibility(item, voices) {
    if (!voices || voices.tts_ready === false) {
      const ttsErr = voices && voices.tts_error ? String(voices.tts_error).trim() : "";
      const hasKnownErr = KNOWN_PREVIEW_REASONS.has(ttsErr);
      return {
        canPreview: false,
        mode: "unavailable",
        reason: ttsErr
          ? (hasKnownErr ? t(ttsErr) : ttsErr)
          : t("Bộ giọng đọc cục bộ chưa sẵn sàng. Hãy cấu hình trong Cài đặt → Giọng đọc & FFmpeg để nghe thử."),
        reasonKey: ttsErr
          ? (hasKnownErr ? ttsErr : "")
          : "Bộ giọng đọc cục bộ chưa sẵn sàng. Hãy cấu hình trong Cài đặt → Giọng đọc & FFmpeg để nghe thử.",
      };
    }
    if (!item || !item.assigned) {
      const key = "Vai này chưa được gán giọng đọc. Bấm «Gán giọng» để chọn giọng trước khi nghe thử.";
      return {
        canPreview: false,
        mode: "unavailable",
        reason: t(key),
        reasonKey: key,
      };
    }
    if (!item.model_matches) {
      const key = "Giọng đã gán thuộc mô hình bộ đọc khác. Bấm «Gán giọng» để chọn giọng của mô hình hiện tại.";
      return {
        canPreview: false,
        mode: "unavailable",
        reason: t(key),
        reasonKey: key,
      };
    }
    if (voices.catalog_loaded && !item.valid_in_catalog) {
      const key = "Giọng đã gán không còn trong danh mục hiện hành. Hãy chọn lại giọng khác.";
      return {
        canPreview: false,
        mode: "unavailable",
        reason: t(key),
        reasonKey: key,
      };
    }
    if (item.preview_mode === "unavailable") {
      const rawReason = item.preview_reason != null ? String(item.preview_reason).trim() : "";
      const fallbackKey = "Chưa thể nghe thử giọng này trên cấu hình bộ đọc hiện tại.";
      return {
        canPreview: false,
        mode: "unavailable",
        reason: formatKnownPreviewReason(rawReason, fallbackKey),
        reasonKey: !rawReason ? fallbackKey : (KNOWN_PREVIEW_REASONS.has(rawReason) ? rawReason : ""),
      };
    }
    return {
      canPreview: true,
      mode: item.preview_mode === "sample" ? "sample" : "synthesize",
      reason: "",
      reasonKey: "",
    };
  }

  function createFallbackAvatar(label) {
    const wrap = document.createElement("span");
    wrap.className = "avatar-circle pv-avatar-fallback";
    wrap.setAttribute("aria-hidden", "true");
    const clean = String(label || "?").trim();
    wrap.textContent = clean ? clean.slice(0, 2).toUpperCase() : "?";
    return wrap;
  }

  function createSvgEl(tag) {
    const NS = "http://www.w3.org/2000/svg";
    return typeof document.createElementNS === "function"
      ? document.createElementNS(NS, tag)
      : document.createElement(tag);
  }

  function createSpeakerSvg() {
    const svg = createSvgEl("svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.7");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const p1 = createSvgEl("polygon");
    p1.setAttribute("points", "3.5,7.5 7,7.5 11,4 11,16 7,12.5 3.5,12.5");
    const p2 = createSvgEl("path");
    p2.setAttribute("d", "M14 7.5a3.6 3.6 0 0 1 0 5");
    svg.appendChild(p1);
    svg.appendChild(p2);
    return svg;
  }

  function createStopSvg() {
    const svg = createSvgEl("svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "currentColor");
    const rect = createSvgEl("rect");
    rect.setAttribute("x", "5");
    rect.setAttribute("y", "5");
    rect.setAttribute("width", "10");
    rect.setAttribute("height", "10");
    rect.setAttribute("rx", "2");
    svg.appendChild(rect);
    return svg;
  }

  function createEditSvg() {
    const svg = createSvgEl("svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.6");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    const p1 = createSvgEl("path");
    p1.setAttribute("d", "M13.5 3.5a2.1 2.1 0 0 1 3 3L7 16l-3.8.8L4 13l9.5-9.5z");
    svg.appendChild(p1);
    return svg;
  }

  function ensureAudioElement() {
    if (state.audioEl) return state.audioEl;
    if (typeof document === "undefined") return null;
    const audio = document.createElement("audio");
    audio.className = "pv-audio";
    audio.preload = "none";
    audio.hidden = true;
    state.audioEl = audio;
    return audio;
  }

  function bindMainAudioCollisionGuard() {
    if (state.mainAudioBound || typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (!mainAudio || typeof mainAudio.addEventListener !== "function") return;
    mainAudio.addEventListener("play", () => {
      if (state.previewStatus !== "idle") {
        stopPreview();
        updateAllCardStates();
      }
    });
    state.mainAudioBound = true;
  }

  function bindVoiceDialogFocusFallback() {
    if (state.dialogCloseBound || typeof document === "undefined") return;
    const dialogEl = document.getElementById("voice-dialog");
    if (!dialogEl || typeof dialogEl.addEventListener !== "function") return;
    dialogEl.addEventListener("close", () => {
      const returnRole = state.dialogReturnRole;
      state.dialogReturnRole = null;
      if (!returnRole || !state.active) return;
      const refs = state.cardRefs.get(returnRole);
      if (!refs) return;
      const activeEl = document.activeElement;
      const alreadyInsideHost = Boolean(
        state.host &&
        activeEl &&
        typeof state.host.contains === "function" &&
        state.host.contains(activeEl),
      );
      if (alreadyInsideHost) return;
      if (refs.editBtn && !refs.drawerEl.hidden && !refs.editBtn.disabled) {
        safeFocus(refs.editBtn);
      } else if (refs.avatarBtn) {
        safeFocus(refs.avatarBtn);
      }
    });
    state.dialogCloseBound = true;
  }

  function pauseMainPlayerIfPlaying() {
    if (typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore media pause errors.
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

  function stopPreview() {
    state.previewReqSeq += 1;
    if (state.previewAbort) {
      try {
        state.previewAbort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      state.previewAbort = null;
    }
    if (state.audioEl) {
      resetAudioElement(state.audioEl);
    }
    state.previewRole = null;
    state.previewVoiceId = "";
    state.previewStatus = "idle";
    state.previewSource = "";
  }

  function findScopedRole(roleKey) {
    if (!state.voices || !Array.isArray(state.voices.roles)) return null;
    return state.voices.roles.find((r) => r && r.role === roleKey && r.in_scope !== false) || null;
  }

  function toggleRoleExpanded(roleKey) {
    if (state.expandedRole === roleKey) {
      state.expandedRole = null;
      stopPreview();
    } else {
      if (state.previewRole && state.previewRole !== roleKey) {
        stopPreview();
      }
      state.expandedRole = roleKey;
    }
    updateAllCardStates();
  }

  function openEditForRole(roleKey, openerBtn) {
    const roleItem = findScopedRole(roleKey);
    if (!roleItem || typeof state.callbacks.openVoiceDialog !== "function") return;
    stopPreview();
    updateAllCardStates();
    state.dialogReturnRole = roleKey;
    bindVoiceDialogFocusFallback();
    state.callbacks.openVoiceDialog(roleItem, openerBtn);
  }

  async function startPreview(roleKey) {
    const detail = state.detail;
    const voices = state.voices;
    const apiRequest = state.callbacks.apiRequest;
    if (!state.active || !detail || !voices || typeof apiRequest !== "function") return;
    const roleItem = findScopedRole(roleKey);
    if (!roleItem) return;

    const eligibility = evaluateRolePreviewEligibility(roleItem, voices);
    if (!eligibility.canPreview) {
      setRoleError(
        roleKey,
        eligibility.reasonKey ? { key: eligibility.reasonKey } : { raw: eligibility.reason },
      );
      updateAllCardStates();
      return;
    }

    stopPreview();
    state.roleErrors.delete(roleKey);
    state.expandedRole = roleKey;

    const reqSeq = ++state.previewReqSeq;
    const startScopeKey = state.scopeKey;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    state.previewAbort = ctrl;
    state.previewRole = roleKey;
    state.previewVoiceId = roleItem.voice_id || "";
    state.previewStatus = "loading";
    state.previewSource = eligibility.mode;
    updateAllCardStates();

    const body = {
      role: roleKey,
      expected_run_number: detail.active_run_number || 1,
      volume_id: detail.selected_volume_id === undefined ? null : detail.selected_volume_id,
    };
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
      if (reqSeq !== state.previewReqSeq) return;
      state.previewAbort = null;
      if (err && err.name === "AbortError") {
        return;
      }
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      setRoleError(
        roleKey,
        err && err.message
          ? { raw: String(err.message) }
          : { key: "Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại." },
      );
      updateAllCardStates();
      return;
    }

    if (
      reqSeq !== state.previewReqSeq ||
      !state.active ||
      state.scopeKey !== startScopeKey ||
      state.expandedRole !== roleKey
    ) {
      return;
    }
    state.previewAbort = null;

    const audioUrl = payload && typeof payload.audio_url === "string" ? payload.audio_url : "";
    if (!audioUrl || !audioUrl.startsWith("/api/projects/")) {
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      setRoleError(roleKey, { key: "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ." });
      updateAllCardStates();
      return;
    }

    const audio = ensureAudioElement();
    if (!audio) {
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      setRoleError(roleKey, { key: "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ." });
      updateAllCardStates();
      return;
    }

    if (state.rootEl && audio.parentNode !== state.rootEl && typeof state.rootEl.appendChild === "function") {
      state.rootEl.appendChild(audio);
    }

    pauseMainPlayerIfPlaying();
    bindMainAudioCollisionGuard();

    const onEnded = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      updateAllCardStates();
    };
    const onError = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      setRoleError(roleKey, { key: "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại." });
      updateAllCardStates();
    };

    audio.onended = onEnded;
    audio.onerror = onError;
    audio.src = audioUrl;

    state.previewStatus = "playing";
    state.previewSource = (payload && payload.source) || eligibility.mode;
    updateAllCardStates();

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (reqSeq !== state.previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      resetAudioElement(audio);
      state.previewRole = null;
      state.previewVoiceId = "";
      state.previewStatus = "idle";
      state.previewSource = "";
      setRoleError(roleKey, {
        key: "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Bấm Thử lại để phát.",
      });
      updateAllCardStates();
    }
  }

  function safeDomId(roleKey) {
    return "pv-drawer-" + String(roleKey || "role").replace(/[^a-zA-Z0-9_-]/g, "_");
  }

  function buildRoleCard(roleKey) {
    const li = document.createElement("li");
    li.className = "pv-card";
    li.dataset.role = roleKey;

    const row = document.createElement("div");
    row.className = "pv-card-main";

    const avatarBtn = document.createElement("button");
    avatarBtn.type = "button";
    avatarBtn.className = "pv-avatar-btn";
    avatarBtn.dataset.role = roleKey;
    avatarBtn.setAttribute("aria-expanded", "false");
    avatarBtn.setAttribute("aria-controls", safeDomId(roleKey));

    const avatarHost = document.createElement("span");
    avatarHost.className = "pv-avatar-host";
    avatarBtn.appendChild(avatarHost);

    avatarBtn.addEventListener("click", () => {
      toggleRoleExpanded(roleKey);
    });

    const info = document.createElement("div");
    info.className = "pv-role-info";

    const headRow = document.createElement("div");
    headRow.className = "pv-role-head";

    const nameEl = document.createElement("span");
    nameEl.className = "pv-role-name";

    const badgesEl = document.createElement("span");
    badgesEl.className = "pv-role-badges";

    headRow.appendChild(nameEl);
    headRow.appendChild(badgesEl);

    const voiceRow = document.createElement("div");
    voiceRow.className = "pv-voice-row";

    const voicePill = document.createElement("span");
    voicePill.className = "pv-voice-pill";
    voiceRow.appendChild(voicePill);

    const traitsEl = document.createElement("div");
    traitsEl.className = "pv-role-traits";
    traitsEl.hidden = true;

    info.appendChild(headRow);
    info.appendChild(voiceRow);
    info.appendChild(traitsEl);

    const avatarWrap = document.createElement("sakuga-action");
    avatarWrap.className = "pv-avatar-action";
    avatarWrap.setAttribute("variant", "avatar");
    avatarWrap.appendChild(avatarBtn);

    row.appendChild(avatarWrap);
    row.appendChild(info);

    const drawerEl = document.createElement("div");
    drawerEl.className = "pv-actions-tray";
    drawerEl.id = safeDomId(roleKey);
    drawerEl.hidden = true;

    const actionsBar = document.createElement("div");
    actionsBar.className = "pv-actions-bar";

    const previewBtn = document.createElement("button");
    previewBtn.type = "button";
    previewBtn.className = "pv-btn pv-preview-btn";
    previewBtn.dataset.role = roleKey;
    previewBtn.addEventListener("click", () => {
      if (state.previewRole === roleKey && state.previewStatus !== "idle") {
        stopPreview();
        updateAllCardStates();
      } else {
        startPreview(roleKey);
      }
    });

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "pv-btn pv-edit-btn";
    editBtn.dataset.role = roleKey;
    editBtn.addEventListener("click", () => {
      openEditForRole(roleKey, editBtn);
    });

    const previewWrap = document.createElement("sakuga-action");
    previewWrap.setAttribute("variant", "primary");
    previewWrap.setAttribute("size", "sm");
    previewWrap.appendChild(previewBtn);

    const editWrap = document.createElement("sakuga-action");
    editWrap.setAttribute("variant", "secondary");
    editWrap.setAttribute("size", "sm");
    editWrap.appendChild(editBtn);

    actionsBar.appendChild(previewWrap);
    actionsBar.appendChild(editWrap);

    const noteEl = document.createElement("div");
    noteEl.className = "pv-role-note";
    noteEl.hidden = true;

    drawerEl.appendChild(actionsBar);
    drawerEl.appendChild(noteEl);

    drawerEl.addEventListener("keydown", (event) => {
      if (event && event.key === "Escape") {
        event.preventDefault();
        if (state.expandedRole === roleKey) {
          state.expandedRole = null;
          stopPreview();
          updateAllCardStates();
          safeFocus(avatarBtn);
        }
      }
    });

    li.appendChild(row);
    li.appendChild(drawerEl);

    return {
      li,
      avatarBtn,
      avatarHost,
      avatarKey: "",
      nameEl,
      badgesEl,
      voicePill,
      traitsEl,
      drawerEl,
      previewBtn,
      editBtn,
      noteEl,
    };
  }

  function updateCard(refs, item, voices) {
    const roleKey = item.role;
    const rawRoleLabel = Object.hasOwn(SYSTEM_ROLE_LABELS, roleKey) ? SYSTEM_ROLE_LABELS[roleKey] : (item.label || roleKey);
    const roleLabel = resolveRoleLabel(item);
    const avatarGender = roleKey === "narrator" ? "narrator" : (item.gender || "unknown");
    const nextAvatarKey = `${rawRoleLabel}|${avatarGender}`;
    if (refs.avatarKey !== nextAvatarKey) {
      refs.avatarKey = nextAvatarKey;
      refs.avatarHost.textContent = "";
      const avatars = avatarApi();
      if (avatars && typeof avatars.createAvatarSvg === "function") {
        refs.avatarHost.appendChild(avatars.createAvatarSvg(rawRoleLabel, avatarGender, 42));
      } else {
        refs.avatarHost.appendChild(createFallbackAvatar(rawRoleLabel));
      }
    }

    const isExpanded = state.expandedRole === roleKey;
    const isThisPreview = state.previewRole === roleKey && state.previewStatus !== "idle";
    const isLoading = isThisPreview && state.previewStatus === "loading";
    const isPlaying = isThisPreview && state.previewStatus === "playing";
    const roleError = getRoleErrorText(roleKey);

    refs.li.classList.toggle("is-expanded", isExpanded);
    refs.li.classList.toggle("is-playing", isPlaying);
    refs.li.classList.toggle("is-loading", isLoading);

    refs.avatarBtn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
    refs.avatarBtn.setAttribute(
      "aria-label",
      isExpanded
        ? t("Thu gọn thao tác giọng đọc của {name}", { name: roleLabel })
        : t("Mở Nghe thử và đổi giọng cho {name}", { name: roleLabel }),
    );
    refs.avatarBtn.title = t("Chọn để nghe thử hoặc đổi giọng cho {name}", { name: roleLabel });

    refs.nameEl.textContent = roleLabel;
    refs.nameEl.title = roleLabel;

    refs.badgesEl.textContent = "";
    if (roleKey === "narrator") {
      const chip = document.createElement("span");
      chip.className = "pv-chip pv-chip-narrator";
      chip.textContent = t("Người kể");
      refs.badgesEl.appendChild(chip);
    }
    if (item.locked && !isMultiVolumeDetail(state.detail, voices)) {
      const lockChip = document.createElement("span");
      lockChip.className = "pv-chip pv-chip-locked";
      lockChip.textContent = t("Giữ khi chạy lại");
      lockChip.title = t("Giữ nguyên giọng này khi chạy lại bước 3. Gán giọng");
      refs.badgesEl.appendChild(lockChip);
    }

    const voiceInfo = describeRoleVoice(item, voices);
    refs.voicePill.textContent = voiceInfo.text;
    refs.voicePill.title = voiceInfo.text;
    refs.voicePill.className = `pv-voice-pill is-${voiceInfo.tone}`;

    const traitsText = typeof item.traits === "string" ? item.traits.trim() : "";
    refs.traitsEl.hidden = !traitsText;
    refs.traitsEl.textContent = traitsText;

    refs.drawerEl.hidden = !isExpanded;

    const eligibility = evaluateRolePreviewEligibility(item, voices);
    refs.previewBtn.textContent = "";
    refs.previewBtn.classList.toggle("is-loading", isLoading);
    refs.previewBtn.classList.toggle("is-playing", isPlaying);

    if (isLoading) {
      refs.previewBtn.disabled = false;
      refs.previewBtn.appendChild(createStopSvg());
      const span = document.createElement("span");
      span.textContent = eligibility.mode === "sample" ? t("Đang nạp mẫu… · Hủy") : t("Đang tạo mẫu… · Hủy");
      refs.previewBtn.appendChild(span);
      refs.previewBtn.setAttribute("aria-label", t("Hủy nghe thử giọng của {name}", { name: roleLabel }));
    } else if (isPlaying) {
      refs.previewBtn.disabled = false;
      refs.previewBtn.appendChild(createStopSvg());
      const span = document.createElement("span");
      span.textContent = t("Dừng nghe thử");
      refs.previewBtn.appendChild(span);
      refs.previewBtn.setAttribute("aria-label", t("Dừng nghe thử giọng của {name}", { name: roleLabel }));
    } else {
      refs.previewBtn.disabled = !eligibility.canPreview;
      refs.previewBtn.appendChild(createSpeakerSvg());
      const span = document.createElement("span");
      const retryPreview = Boolean(roleError && eligibility.canPreview);
      span.textContent = retryPreview ? t("Thử lại nghe thử") : t("Nghe thử");
      refs.previewBtn.appendChild(span);
      refs.previewBtn.setAttribute(
        "aria-label",
        retryPreview
          ? t("Thử lại nghe thử giọng của {name}", { name: roleLabel })
          : t("Nghe thử giọng của {name}", { name: roleLabel }),
      );
    }

    refs.editBtn.textContent = "";
    refs.editBtn.appendChild(createEditSvg());
    const editSpan = document.createElement("span");
    editSpan.textContent = voiceInfo.assignedValid ? t("Đổi giọng") : t("Gán giọng", { count: 1 });
    refs.editBtn.appendChild(editSpan);
    refs.editBtn.disabled = typeof state.callbacks.openVoiceDialog !== "function";
    refs.editBtn.setAttribute(
      "aria-label",
      voiceInfo.assignedValid
        ? t("Đổi giọng cho {name}", { name: roleLabel })
        : t("Gán giọng cho {name}", { name: roleLabel }),
    );

    if (roleError) {
      refs.noteEl.hidden = false;
      refs.noteEl.className = "pv-role-note is-error";
      refs.noteEl.setAttribute("role", "alert");
      refs.noteEl.textContent = roleError;
    } else if (isLoading) {
      refs.noteEl.hidden = false;
      refs.noteEl.className = "pv-role-note is-status";
      refs.noteEl.setAttribute("role", "status");
      refs.noteEl.textContent = eligibility.mode === "sample"
        ? t("Đang tải tệp mẫu giọng đọc cục bộ…")
        : t("Đang tổng hợp câu mẫu tiếng Việt ngắn bằng giọng thật cục bộ…");
    } else if (isPlaying) {
      refs.noteEl.hidden = false;
      refs.noteEl.className = "pv-role-note is-playing";
      refs.noteEl.setAttribute("role", "status");
      refs.noteEl.textContent = state.previewSource === "catalog_preview"
        ? t("Đang phát mẫu giọng gốc: {voice}", { voice: voiceInfo.text })
        : t("Đang phát câu mẫu cục bộ: {voice}", { voice: voiceInfo.text });
    } else if (!eligibility.canPreview && eligibility.reason) {
      refs.noteEl.hidden = false;
      refs.noteEl.className = "pv-role-note is-muted";
      refs.noteEl.setAttribute("role", "status");
      refs.noteEl.textContent = eligibility.reason;
    } else {
      refs.noteEl.hidden = true;
      refs.noteEl.className = "pv-role-note";
      refs.noteEl.removeAttribute("role");
      refs.noteEl.textContent = "";
    }
  }

  function updateAllCardStates() {
    if (!state.voices || !Array.isArray(state.voices.roles)) return;
    for (const item of state.voices.roles) {
      if (!item || item.in_scope === false) continue;
      const refs = state.cardRefs.get(item.role);
      if (refs) {
        updateCard(refs, item, state.voices);
      }
    }
  }

  function ensureShell(host) {
    if (state.rootEl && state.rootEl.parentNode === host) {
      return state.rootEl;
    }
    host.textContent = "";
    state.cardRefs.clear();

    const root = document.createElement("div");
    root.className = "pv-root";

    const header = document.createElement("div");
    header.className = "pv-header";

    const headingGroup = document.createElement("div");
    headingGroup.className = "pv-heading-group";

    const title = document.createElement("h2");
    title.className = "pv-title";
    title.textContent = t("Dàn vai & giọng đọc");

    const subtitle = document.createElement("p");
    subtitle.className = "pv-subtitle";
    subtitle.textContent = t("Chọn ảnh đại diện từng nhân vật để nghe thử giọng thật cục bộ hoặc đổi giọng.");

    headingGroup.appendChild(title);
    headingGroup.appendChild(subtitle);

    const meta = document.createElement("div");
    meta.className = "pv-header-meta";

    const countChip = document.createElement("span");
    countChip.className = "pv-meta-chip pv-count-chip";
    const engineChip = document.createElement("span");
    engineChip.className = "pv-meta-chip pv-engine-chip";

    meta.appendChild(countChip);
    meta.appendChild(engineChip);

    header.appendChild(headingGroup);
    header.appendChild(meta);

    const installSlot = document.createElement("div");
    installSlot.className = "tts-install-slot pv-tts-install-slot";
    installSlot.setAttribute("role", "region");
    installSlot.setAttribute("aria-label", t("Cài mô hình giọng đọc"));
    installSlot.hidden = true;

    const ttsBanner = document.createElement("div");
    ttsBanner.className = "pv-tts-banner";
    ttsBanner.setAttribute("role", "status");
    ttsBanner.hidden = true;

    const emptyBox = document.createElement("div");
    emptyBox.className = "pv-empty";
    emptyBox.hidden = true;

    const list = document.createElement("ul");
    list.className = "pv-grid";
    list.setAttribute("aria-label", t("Danh sách nhân vật và người kể chuyện đã gán giọng"));

    root.appendChild(header);
    root.appendChild(installSlot);
    root.appendChild(ttsBanner);
    root.appendChild(emptyBox);
    root.appendChild(list);

    const audio = ensureAudioElement();
    if (audio) {
      root.appendChild(audio);
    }

    host.appendChild(root);
    state.rootEl = root;
    state.rootEl._pvRefs = { title, subtitle, countChip, engineChip, installSlot, ttsBanner, emptyBox, list };
    return root;
  }

  function renderLoading(host) {
    const root = ensureShell(host);
    const refs = root._pvRefs;
    if (refs.title) refs.title.textContent = t("Dàn vai & giọng đọc");
    if (refs.installSlot) refs.installSlot.setAttribute("aria-label", t("Cài mô hình giọng đọc"));
    if (refs.list) refs.list.setAttribute("aria-label", t("Danh sách nhân vật và người kể chuyện đã gán giọng"));
    refs.countChip.textContent = t("Đang đồng bộ…");
    refs.engineChip.hidden = true;
    if (refs.installSlot) refs.installSlot.hidden = true;
    refs.ttsBanner.hidden = true;
    refs.emptyBox.hidden = false;
    refs.emptyBox.textContent = t("Đang tải danh sách nhân vật và giọng đọc cho phạm vi hiện tại…");
    refs.list.hidden = true;
    refs.list.textContent = "";
    state.cardRefs.clear();
  }

  function sync(params = {}) {
    const {
      host = null,
      active = false,
      detail = null,
      voices = null,
      openVoiceDialog = null,
      apiRequest = null,
      showToast = null,
      ttsInstall = null,
    } = params || {};

    state.callbacks.openVoiceDialog = typeof openVoiceDialog === "function" ? openVoiceDialog : null;
    state.callbacks.apiRequest = typeof apiRequest === "function" ? apiRequest : null;
    state.callbacks.showToast = typeof showToast === "function" ? showToast : null;
    state.callbacks.ttsInstall = ttsInstall && typeof ttsInstall.render === "function" ? ttsInstall : null;

    if (!host) {
      stopPreview();
      state.active = false;
      state.host = null;
      return;
    }

    const hostChanged = state.host !== host;
    state.host = host;

    if (!active || !detail) {
      if (state.active || state.previewStatus !== "idle") {
        stopPreview();
      }
      state.active = false;
      state.detail = detail;
      state.voices = voices;
      return;
    }

    const nextScopeKey = buildScopeKey(detail);
    const scopeChanged = hostChanged || nextScopeKey !== state.scopeKey;
    if (scopeChanged) {
      stopPreview();
      state.expandedRole = null;
      state.roleErrors.clear();
      state.cardRefs.clear();
      state.rootEl = null;
      state.scopeKey = nextScopeKey;
    }

    state.active = true;
    state.detail = detail;
    state.voices = voices;

    if (!voicesMatchesDetail(detail, voices)) {
      if (state.previewStatus !== "idle") {
        stopPreview();
      }
      renderLoading(host);
      return;
    }

    const allRoles = Array.isArray(voices.roles) ? voices.roles : [];
    const scopedRoles = allRoles.filter((r) => r && r.in_scope !== false);

    // Stop active preview if the previewed role disappeared or its assigned voice/TTS changed.
    if (state.previewRole) {
      const currentPreviewItem = scopedRoles.find((r) => r.role === state.previewRole) || null;
      const eligibility = currentPreviewItem
        ? evaluateRolePreviewEligibility(currentPreviewItem, voices)
        : { canPreview: false };
      if (
        !currentPreviewItem ||
        !eligibility.canPreview ||
        (currentPreviewItem.voice_id || "") !== state.previewVoiceId
      ) {
        stopPreview();
      }
    }

    if (state.expandedRole && !scopedRoles.some((r) => r.role === state.expandedRole)) {
      state.expandedRole = null;
    }

    const root = ensureShell(host);
    const refs = root._pvRefs;

    if (refs.title) {
      refs.title.textContent = t("Dàn vai & giọng đọc");
    }
    if (refs.installSlot) {
      refs.installSlot.setAttribute("aria-label", t("Cài mô hình giọng đọc"));
    }
    if (refs.list) {
      refs.list.setAttribute("aria-label", t("Danh sách nhân vật và người kể chuyện đã gán giọng"));
    }
    if (refs.subtitle) {
      refs.subtitle.textContent = isMultiVolumeDetail(detail, voices)
        ? t("Chọn ảnh đại diện từng nhân vật để nghe thử hoặc đổi giọng. Giọng nhân vật tự đồng bộ ở mọi tập.")
        : t("Chọn ảnh đại diện từng nhân vật để nghe thử giọng thật cục bộ hoặc đổi giọng.");
    }

    const assignedValidCount = scopedRoles.filter((r) => isRoleValidlyAssigned(r, voices)).length;
    refs.countChip.textContent = t("{assigned}/{total} vai đã gán giọng", {
      assigned: uiNumber(assignedValidCount),
      total: uiNumber(scopedRoles.length),
      count: scopedRoles.length,
    });

    const engineKey = typeof voices.engine === "string" ? voices.engine.toLowerCase() : "";
    if (engineKey) {
      refs.engineChip.hidden = false;
      refs.engineChip.textContent = ENGINE_LABELS[engineKey] || voices.engine;
    } else {
      refs.engineChip.hidden = true;
    }

    let installShown = false;
    if (refs.installSlot && state.callbacks.ttsInstall) {
      installShown = Boolean(
        state.callbacks.ttsInstall.render(refs.installSlot, {
          engine: engineKey,
          context: "phase3",
          compact: false,
          ttsReady: voices.tts_ready,
          ttsError: voices.tts_error || "",
          focusFallback: () => {
            const firstBtn = refs.list && typeof refs.list.querySelector === "function"
              ? refs.list.querySelector(".pv-avatar-btn")
              : null;
            safeFocus(firstBtn || document.getElementById("phase-strip"));
          },
        }),
      );
    } else if (refs.installSlot) {
      refs.installSlot.hidden = true;
    }

    if (voices.tts_ready === false && !installShown) {
      refs.ttsBanner.hidden = false;
      const ttsErr = voices.tts_error ? String(voices.tts_error).trim() : "";
      const localizedErr = ttsErr ? (KNOWN_PREVIEW_REASONS.has(ttsErr) ? t(ttsErr) : ttsErr) : "";
      refs.ttsBanner.textContent = localizedErr
        ? t("Chưa sẵn sàng nghe thử cục bộ: {error} Hãy kiểm tra Cài đặt → Giọng đọc & FFmpeg.", { error: localizedErr })
        : t("Bộ giọng đọc cục bộ chưa sẵn sàng nên tính năng Nghe thử đang tạm tắt. Bạn vẫn có thể xem danh sách vai hoặc mở Cài đặt để thiết lập bộ đọc.");
    } else {
      refs.ttsBanner.hidden = true;
      refs.ttsBanner.textContent = "";
    }

    if (scopedRoles.length === 0) {
      refs.emptyBox.hidden = false;
      refs.emptyBox.textContent = t("Chưa có nhân vật hoặc người kể chuyện trong phạm vi hiện tại.");
      refs.list.hidden = true;
      refs.list.textContent = "";
      state.cardRefs.clear();
      return;
    }

    refs.emptyBox.hidden = true;
    refs.list.hidden = false;

    const activeRoleKeys = new Set(scopedRoles.map((r) => r.role));
    for (const [oldKey, oldRefs] of state.cardRefs.entries()) {
      if (!activeRoleKeys.has(oldKey)) {
        if (oldRefs.li.parentNode === refs.list) {
          refs.list.removeChild(oldRefs.li);
        }
        state.cardRefs.delete(oldKey);
        state.roleErrors.delete(oldKey);
      }
    }

    for (let idx = 0; idx < scopedRoles.length; idx += 1) {
      const item = scopedRoles[idx];
      let cardRefs = state.cardRefs.get(item.role);
      if (!cardRefs) {
        cardRefs = buildRoleCard(item.role);
        state.cardRefs.set(item.role, cardRefs);
      }
      updateCard(cardRefs, item, voices);
      const currentAtIdx = refs.list.children[idx];
      if (currentAtIdx !== cardRefs.li) {
        refs.list.insertBefore(cardRefs.li, currentAtIdx || null);
      }
    }
  }

  function refreshLocale() {
    if (!state.active || !state.host || !state.rootEl || !state.rootEl._pvRefs) return;
    const refs = state.rootEl._pvRefs;
    if (refs.title) refs.title.textContent = t("Dàn vai & giọng đọc");
    if (refs.installSlot) refs.installSlot.setAttribute("aria-label", t("Cài mô hình giọng đọc"));
    if (refs.list) refs.list.setAttribute("aria-label", t("Danh sách nhân vật và người kể chuyện đã gán giọng"));

    if (!voicesMatchesDetail(state.detail, state.voices)) {
      refs.countChip.textContent = t("Đang đồng bộ…");
      refs.emptyBox.textContent = t("Đang tải danh sách nhân vật và giọng đọc cho phạm vi hiện tại…");
      return;
    }

    const detail = state.detail;
    const voices = state.voices;
    const allRoles = Array.isArray(voices.roles) ? voices.roles : [];
    const scopedRoles = allRoles.filter((r) => r && r.in_scope !== false);

    if (refs.subtitle) {
      refs.subtitle.textContent = isMultiVolumeDetail(detail, voices)
        ? t("Chọn ảnh đại diện từng nhân vật để nghe thử hoặc đổi giọng. Giọng nhân vật tự đồng bộ ở mọi tập.")
        : t("Chọn ảnh đại diện từng nhân vật để nghe thử giọng thật cục bộ hoặc đổi giọng.");
    }

    const assignedValidCount = scopedRoles.filter((r) => isRoleValidlyAssigned(r, voices)).length;
    refs.countChip.textContent = t("{assigned}/{total} vai đã gán giọng", {
      assigned: uiNumber(assignedValidCount),
      total: uiNumber(scopedRoles.length),
      count: scopedRoles.length,
    });

    const engineKey = typeof voices.engine === "string" ? voices.engine.toLowerCase() : "";
    let installShown = false;
    if (refs.installSlot && state.callbacks.ttsInstall) {
      installShown = Boolean(
        state.callbacks.ttsInstall.render(refs.installSlot, {
          engine: engineKey,
          context: "phase3",
          compact: false,
          ttsReady: voices.tts_ready,
          ttsError: voices.tts_error || "",
          focusFallback: () => {
            const firstBtn = refs.list && typeof refs.list.querySelector === "function"
              ? refs.list.querySelector(".pv-avatar-btn")
              : null;
            safeFocus(firstBtn || document.getElementById("phase-strip"));
          },
        }),
      );
    }
    if (voices.tts_ready === false && !installShown) {
      refs.ttsBanner.hidden = false;
      const ttsErr = voices.tts_error ? String(voices.tts_error).trim() : "";
      const localizedErr = ttsErr ? (KNOWN_PREVIEW_REASONS.has(ttsErr) ? t(ttsErr) : ttsErr) : "";
      refs.ttsBanner.textContent = localizedErr
        ? t("Chưa sẵn sàng nghe thử cục bộ: {error} Hãy kiểm tra Cài đặt → Giọng đọc & FFmpeg.", { error: localizedErr })
        : t("Bộ giọng đọc cục bộ chưa sẵn sàng nên tính năng Nghe thử đang tạm tắt. Bạn vẫn có thể xem danh sách vai hoặc mở Cài đặt để thiết lập bộ đọc.");
    } else {
      refs.ttsBanner.hidden = true;
      refs.ttsBanner.textContent = "";
    }

    if (scopedRoles.length === 0) {
      refs.emptyBox.hidden = false;
      refs.emptyBox.textContent = t("Chưa có nhân vật hoặc người kể chuyện trong phạm vi hiện tại.");
      return;
    }

    updateAllCardStates();
  }

  function getState() {
    return {
      active: state.active,
      scopeKey: state.scopeKey,
      expandedRole: state.expandedRole,
      previewRole: state.previewRole,
      previewStatus: state.previewStatus,
      previewSource: state.previewSource,
    };
  }

  if (typeof window !== "undefined") {
    if (typeof window.addEventListener === "function") {
      window.addEventListener("pagehide", stopPreview);
      window.addEventListener("studio:localechange", refreshLocale);
    }
    window.StoryPhaseVoices = {
      sync,
      resolveRoleLabel,
      stop: stopPreview,
      refreshLocale,
      getState,
    };
  }
})();
