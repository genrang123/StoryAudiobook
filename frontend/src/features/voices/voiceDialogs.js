import {
  filterCompatibleCatalogVoices,
  formatEditionLanguageLabel,
} from "../../i18n/languages.js";
import { EMPTY_FEEDBACK, createFeedbackDescriptor } from "../settings/presentation/feedback.js";
import {
  patchSingleVoiceDialogModel,
  patchVoiceDialogModel,
} from "../settings/presentation/updaters.js";

export function createVoiceDialogsModule(ctx) {
  const { state, els, actions, core, lifecycle, notify } = ctx;

  function setVoiceDialogError(message, { i18nKey = "", i18nParams = null } = {}) {
    const descriptor = createFeedbackDescriptor(message, "error", { i18nKey, i18nParams });
    patchVoiceDialogModel(ctx.settingsPresentation, { error: descriptor });
  }

  function resolveDialogTargetLanguage(voicesData) {
    return actions.getEditionLanguage(state.projectDetail)
      || (voicesData && typeof voicesData.reading_language === "string" ? voicesData.reading_language.trim().toLowerCase() : "")
      || (voicesData && typeof voicesData.language === "string" ? voicesData.language.trim().toLowerCase() : "");
  }

  function getCompatibleDialogCatalog(voicesData) {
    return filterCompatibleCatalogVoices(voicesData, resolveDialogTargetLanguage(voicesData));
  }

  function formatDialogTargetLanguageLabel(targetLang) {
    if (!targetLang) return "";
    return actions.getEditionLanguageLabel(targetLang)
      || formatEditionLanguageLabel(targetLang, { t: core.t, locale: core.uiLocale() })
      || targetLang;
  }

  function voiceDialogCatalogSignature(voicesData) {
    const catalog = getCompatibleDialogCatalog(voicesData);
    if (catalog.length === 0) return "";
    return catalog
      .map((v) => {
        const langs = Array.isArray(v.supported_languages) ? v.supported_languages.join(",") : (v.language || "");
        return `${v.id || ""}\u0000${v.label || ""}\u0000${langs}`;
      })
      .join("\u0001");
  }

  function populateVoiceDialogSelect(voicesData, currentVoiceId) {
    const targetLang = resolveDialogTargetLanguage(voicesData);
    const catalog = getCompatibleDialogCatalog(voicesData);
    if (catalog.length === 0) {
      const engine = actions.resolveActiveVoiceEngine(voicesData);
      let emptyLabel;
      if (engine === "omnivoice" && voicesData && voicesData.catalog_loaded) {
        const langLabel = formatDialogTargetLanguageLabel(targetLang);
        emptyLabel = langLabel
          ? core.t("Chưa có giọng OmniVoice nào hỗ trợ {language}", { language: langLabel })
          : core.t("Chưa có giọng OmniVoice nào trong thư viện");
      } else if (voicesData && voicesData.catalog_loaded) {
        emptyLabel = core.t("Chưa có giọng đọc phù hợp trong danh mục");
      } else {
        emptyLabel = core.t("Chưa nạp danh mục giọng — bấm 'Nạp lại danh mục'");
      }
      patchVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
        selectOptions: Object.freeze([{
          value: "",
          label: emptyLabel,
          disabled: false,
        }]),
        selectedVoiceId: "",
        selectDisabled: true,
        selectSyncSeq: prev.selectSyncSeq + 1,
      }));
      return;
    }
    const options = catalog.map((v) => ({
      value: v.id,
      label: v.label ? `${v.label} (${v.id})` : v.id,
      disabled: false,
    }));
    let nextSelected = "";
    if (currentVoiceId && catalog.some((v) => v.id === currentVoiceId)) {
      nextSelected = currentVoiceId;
    } else if (catalog[0]) {
      nextSelected = catalog[0].id;
    }
    patchVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      selectOptions: Object.freeze(options),
      selectedVoiceId: nextSelected,
      selectDisabled: false,
      selectSyncSeq: prev.selectSyncSeq + 1,
    }));
  }

  function cancelPendingVoiceDialogClose() {
    state.voiceCloseSeq += 1;
    state.voiceActiveReqSeq = 0;
    state.voiceBusy = false;
    state.voiceClosing = false;
    if (state.voiceCloseTimer !== null) {
      lifecycle.clearTimeout(state.voiceCloseTimer);
      state.voiceCloseTimer = null;
    }
  }

  function isSameVoiceDialogContext(closeSeq, projectId, volumeId, roleKey) {
    return Boolean(
      !state.disposed &&
      closeSeq === state.voiceCloseSeq &&
      els.voiceDialog &&
      els.voiceDialog.open &&
      state.pendingVoiceRole &&
      state.pendingVoiceRole.role === roleKey &&
      actions.isViewingScope(projectId, volumeId),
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
    const roleLabel = actions.voiceRoleLabel(roleItem);
    const voiceInfo = actions.describeSidebarRoleVoice(roleItem, voicesData);
    const traitsText = actions.formatVoiceTraits(roleItem);
    const multiVolume = actions.isMultiVolumeProject(state.projectDetail, voicesData);

    const title = voiceInfo.assignedValid
      ? core.t("Đổi giọng · {role}", { role: roleLabel })
      : core.t("Gán giọng · {role}", { role: roleLabel });

    const avatarGender = roleItem.role === "narrator" ? "narrator" : (roleItem.gender || "unknown");
    const roleInfo = Object.freeze({
      roleLabel,
      roleKey: roleItem.role || "",
      avatarGender,
      voiceText: voiceInfo.text,
      voiceTone: voiceInfo.tone,
      traitsText,
    });

    const count = Number(roleItem.affected_chapter_count || 0);
    const audioImpact = count > 0
      ? core.t("Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {count} chương có vai này.", { count })
      : "";
    let impactText = "";
    if (multiVolume) {
      const seriesHelp = core.t("Giọng này dùng cho nhân vật ở mọi tập.");
      impactText = audioImpact ? `${seriesHelp} ${audioImpact}` : seriesHelp;
    } else {
      impactText = audioImpact || core.t("Chỉ bật/tắt khoá giọng không làm cũ MP3 hiện có.");
    }

    patchVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      roleKey: roleItem.role || "",
      title,
      roleInfo,
      lockHidden: multiVolume,
      lockDisabled: multiVolume,
      ...(resetLock
        ? { lockChecked: Boolean(roleItem.locked), lockSyncSeq: prev.lockSyncSeq + 1 }
        : {}),
      impactText,
    }));
    actions.syncVoiceDialogOmniRow(voicesData);
  }

  function openVoiceDialog(roleItem, opener = null) {
    if (!roleItem || !els.voiceDialog) return;
    cancelPendingVoiceDialogClose();
    state.pendingVoiceRole = roleItem;
    notify();
    const canEdit = !(state.voicesData && state.voicesData.can_edit === false);
    patchVoiceDialogModel(ctx.settingsPresentation, {
      open: true,
      refreshDisabled: false,
      saveDisabled: !canEdit,
      cancelDisabled: false,
    });
    syncVoiceDialogContext(roleItem, state.voicesData, { resetLock: true });
    populateVoiceDialogSelect(state.voicesData, roleItem.voice_id);
    setVoiceDialogError("");
    actions.renderVoiceDialogTtsInstall(state.voicesData, { forceOpen: true });
    const installBtn = actions.isVoiceChooserBlockedByMissingModel(state.voicesData) && els.voiceDialogTtsInstall && typeof els.voiceDialogTtsInstall.querySelector === "function"
      ? els.voiceDialogTtsInstall.querySelector('[data-tts-install-action="install"]:not(:disabled)')
      : null;
    core.openModalWithReturnFocus(els.voiceDialog, { opener, initialFocus: installBtn || null });
  }

  async function handleRefreshVoiceCatalog() {
    const detail = state.projectDetail;
    const role = state.pendingVoiceRole;
    if (!detail || !role || state.voiceBusy || state.voiceClosing) return;
    if (actions.isVoiceChooserBlockedByMissingModel(state.voicesData)) return;
    const targetProjectId = detail.id;
    const targetVolumeId = detail.selected_volume_id;
    const targetRoleKey = role.role;
    const closeSeq = ++state.voiceCloseSeq;
    state.voiceActiveReqSeq = closeSeq;
    state.voiceBusy = true;
    patchVoiceDialogModel(ctx.settingsPresentation, {
      refreshDisabled: true,
      saveDisabled: true,
    });
    actions.syncVoiceDialogOmniRow(state.voicesData);
    try {
      const fetchEpoch = state.ttsInstallMutationEpoch;
      const refreshBody = {
        expected_run_number: detail.active_run_number || 1,
        volume_id: targetVolumeId,
      };
      const refreshLang = actions.getEditionLanguage(detail);
      if (refreshLang) refreshBody.language = refreshLang;
      const updated = await actions.apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/catalog/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(refreshBody),
      });
      if (state.disposed) return;
      if (updated && updated.tts_install && typeof updated.tts_install === "object") {
        actions.ingestTtsInstallPayload(updated.tts_install, {
          fallbackEngine: updated.engine || "",
          fromVoicesEpoch: fetchEpoch,
        });
      }
      if (actions.isViewingScope(targetProjectId, targetVolumeId)) {
        state.voicesData = updated;
        actions.renderVoicesList(updated);
      }
      if (isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) {
        const refreshedRole = (updated.roles || []).find((r) => r.role === targetRoleKey);
        const activeRole = refreshedRole || state.pendingVoiceRole;
        if (refreshedRole) state.pendingVoiceRole = refreshedRole;
        const selectedVoice = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
        syncVoiceDialogContext(activeRole, updated, { resetLock: false });
        populateVoiceDialogSelect(updated, selectedVoice || (activeRole ? activeRole.voice_id : ""));
        actions.renderVoiceDialogTtsInstall(updated);
        setVoiceDialogError("");
      }
      core.showToast(core.t("Đã nạp {count} giọng đọc cục bộ.", { count: Number(updated.catalog_count || 0) }), "success");
    } catch (err) {
      if (isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) {
        if (err && err.message) {
          setVoiceDialogError(err.message);
        } else {
          setVoiceDialogError("", { i18nKey: "Không nạp được danh mục giọng." });
        }
      }
    } finally {
      if (!state.disposed && state.voiceActiveReqSeq === closeSeq) {
        state.voiceActiveReqSeq = 0;
        state.voiceBusy = false;
        actions.syncVoiceDialogInstallAvailability(state.voicesData);
      }
    }
  }

  async function handleSaveVoiceDialog(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    const detail = state.projectDetail;
    const role = state.pendingVoiceRole;
    if (!detail || !role || state.voiceBusy || state.voiceClosing) return;
    if ((state.voicesData && state.voicesData.can_edit === false) || actions.isVoiceChooserBlockedByMissingModel(state.voicesData)) return;

    const voiceId = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
    const targetLang = resolveDialogTargetLanguage(state.voicesData);
    const compatibleCatalog = getCompatibleDialogCatalog(state.voicesData);
    const activeEngine = actions.resolveActiveVoiceEngine(state.voicesData);
    if (!voiceId) {
      if (activeEngine === "omnivoice" && state.voicesData && state.voicesData.catalog_loaded && compatibleCatalog.length === 0) {
        const langLabel = formatDialogTargetLanguageLabel(targetLang);
        if (langLabel) {
          setVoiceDialogError("", {
            i18nKey: "Chưa có giọng OmniVoice nào hỗ trợ {language}. Hãy thêm giọng hoặc bật nhãn ngôn ngữ phù hợp.",
            i18nParams: { language: langLabel },
          });
          return;
        }
      }
      setVoiceDialogError("", { i18nKey: "Hãy nạp danh mục và chọn một giọng hợp lệ trước khi lưu." });
      return;
    }
    if (
      activeEngine === "omnivoice" &&
      state.voicesData &&
      state.voicesData.catalog_loaded &&
      !compatibleCatalog.some((v) => v.id === voiceId)
    ) {
      const langLabel = formatDialogTargetLanguageLabel(targetLang) || targetLang;
      setVoiceDialogError("", {
        i18nKey: "Giọng đã chọn không hỗ trợ ngôn ngữ {language}. Hãy chọn giọng khác.",
        i18nParams: { language: langLabel },
      });
      populateVoiceDialogSelect(state.voicesData, "");
      return;
    }

    const targetProjectId = detail.id;
    const targetVolumeId = detail.selected_volume_id;
    const targetRoleKey = role.role;
    const multiVolume = actions.isMultiVolumeProject(detail, state.voicesData);
    const lockedValue = multiVolume
      ? Boolean(role.locked)
      : Boolean(els.voiceDialogLock && els.voiceDialogLock.checked);
    const closeSeq = ++state.voiceCloseSeq;
    state.voiceActiveReqSeq = closeSeq;

    state.voiceBusy = true;
    patchVoiceDialogModel(ctx.settingsPresentation, { saveDisabled: true });
    actions.syncVoiceDialogOmniRow(state.voicesData);
    try {
      const assignBody = {
        role: targetRoleKey,
        voice_id: voiceId,
        locked: lockedValue,
        expected_run_number: detail.active_run_number || 1,
        voice_revision: (state.voicesData && state.voicesData.voice_revision) || undefined,
        volume_id: targetVolumeId,
      };
      const assignLang = actions.getEditionLanguage(detail);
      if (assignLang) assignBody.language = assignLang;
      const resp = await actions.apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/voices/assign`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(assignBody),
      });
      if (state.disposed) return;
      if (resp && resp.voices && actions.isViewingScope(targetProjectId, targetVolumeId)) {
        state.voicesData = resp.voices;
        actions.renderVoicesList(resp.voices);
      }
      core.showToast(core.t("Đã cập nhật giọng đọc cho {role}.", { role: actions.voiceRoleLabel(role) }), "success");
      if (actions.isViewingScope(targetProjectId, targetVolumeId)) {
        actions.loadProject(targetProjectId, targetVolumeId, { silent: true, background: true, language: assignLang }).catch(() => {});
      }

      const stillSameDialog = isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey);
      if (!stillSameDialog) {
        return;
      }

      setVoiceDialogError("");

      if (els.voiceDialogSaveBtn && typeof els.voiceDialogSaveBtn.done === "function") {
        state.voiceClosing = true;
        patchVoiceDialogModel(ctx.settingsPresentation, { saveDisabled: false });
        els.voiceDialogSaveBtn.done(1.2);
        const sakuga = core.sakugaApi();
        const reducedMotion = Boolean(sakuga && sakuga.calm);
        const closeDelayMs = reducedMotion ? 260 : 520;
        state.voiceCloseTimer = lifecycle.setTimeout(() => {
          state.voiceCloseTimer = null;
          if (!isSameVoiceDialogContext(closeSeq, targetProjectId, targetVolumeId, targetRoleKey)) return;
          state.voiceClosing = false;
          state.pendingVoiceRole = null;
          patchVoiceDialogModel(ctx.settingsPresentation, { open: false });
          notify();
          core.closeModalAndRestoreFocus(els.voiceDialog);
        }, closeDelayMs);
      } else {
        state.pendingVoiceRole = null;
        patchVoiceDialogModel(ctx.settingsPresentation, { open: false });
        notify();
        core.closeModalAndRestoreFocus(els.voiceDialog);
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
      if (!state.disposed && state.voiceActiveReqSeq === closeSeq) {
        state.voiceActiveReqSeq = 0;
        state.voiceBusy = false;
        patchVoiceDialogModel(ctx.settingsPresentation, { saveDisabled: false });
        actions.syncVoiceDialogOmniRow(state.voicesData);
      }
    }
  }

  function setSingleVoiceError(message) {
    patchSingleVoiceDialogModel(ctx.settingsPresentation, {
      error: message ? createFeedbackDescriptor(message, "error") : EMPTY_FEEDBACK,
    });
  }

  function setSingleVoiceBusy(busy) {
    state.singleVoiceBusy = Boolean(busy);
    patchSingleVoiceDialogModel(ctx.settingsPresentation, { busy: state.singleVoiceBusy });
  }

  function closeSingleVoiceDialog({ restoreFocus = true } = {}) {
    state.pendingSingleVoice = null;
    state.singleVoiceBusy = false;
    patchSingleVoiceDialogModel(ctx.settingsPresentation, {
      open: false,
      busy: false,
      error: EMPTY_FEEDBACK,
    });
    notify();
    core.closeModalAndRestoreFocus(els.singleVoiceDialog, { restoreFocus });
  }

  function renderSingleVoiceDialogContent(payload) {
    if (!payload || !payload.voiceId) return;
    const voiceLabel = payload.voiceLabel || payload.voiceId;
    const langLabel = payload.language ? actions.getEditionLanguageLabel(payload.language) : "";
    const overwriteCount = Number(payload.assignedCount || 0);
    const desc = overwriteCount > 0
      ? core.t("Hiện có {count} vai đã được gán giọng. Xác nhận sẽ thay thế tất cả giọng đã gán trong bản này bằng một giọng duy nhất.", { count: overwriteCount })
      : core.t("Áp dụng giọng đã chọn cho tất cả vai trong bản ngôn ngữ hiện tại. Các giọng đã gán trước đó sẽ được thay thế sau khi bạn xác nhận.");
    const parts = [];
    if (langLabel) parts.push(langLabel);
    if (overwriteCount > 0) parts.push(core.t("Ghi đè {count} vai", { count: overwriteCount }));

    patchSingleVoiceDialogModel(ctx.settingsPresentation, {
      desc,
      targetName: voiceLabel,
      targetMetaHidden: parts.length === 0,
      targetMeta: parts.join(" · "),
    });
  }

  function openSingleVoiceDialog(payload, opener = null) {
    if (!payload || !payload.voiceId || !els.singleVoiceDialog) return;
    state.pendingSingleVoice = Object.assign({}, payload);
    state.singleVoiceBusy = false;
    patchSingleVoiceDialogModel(ctx.settingsPresentation, {
      open: true,
      busy: false,
      error: EMPTY_FEEDBACK,
    });
    renderSingleVoiceDialogContent(state.pendingSingleVoice);
    notify();
    core.openModalWithReturnFocus(els.singleVoiceDialog, { opener });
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
    const resp = await actions.apiRequest(`/api/projects/${encodeURIComponent(projectId)}/voices/single`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (state.disposed) return null;
    const nextVoices = resp && resp.voices ? resp.voices : (resp && Array.isArray(resp.roles) ? resp : null);
    if (nextVoices && actions.isViewingScope(projectId, volumeId)) {
      state.voicesData = nextVoices;
      actions.renderVoicesList(nextVoices);
    }
    if (resp && resp.detail && actions.isViewingScope(projectId, volumeId)) {
      state.projectDetail = resp.detail;
      notify();
      actions.renderVolumeAndChapters(resp.detail);
      actions.renderReaderHeader(resp.detail, actions.getSelectedChapter(resp.detail));
      actions.renderOutputPane(resp.detail);
    } else if (actions.isViewingScope(projectId, volumeId)) {
      actions.loadProject(projectId, volumeId, { silent: true, background: true, language }).catch(() => {});
    }
    core.showToast(core.t("Đã áp dụng giọng «{voice}» cho cả cuốn.", { voice: voiceLabel || voiceId }), "success");
    return resp;
  }

  async function requestSingleVoiceAssignment(opts = {}) {
    const detail = state.projectDetail;
    const voicesData = state.voicesData;
    if (!detail || !detail.id || !opts || !opts.voiceId) return null;
    if (detail.job && detail.job.active) {
      core.showToast(core.t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi giọng."), "error");
      return null;
    }
    const targetLang = opts.language || actions.getEditionLanguage(detail) || "vi";
    if (
      actions.resolveActiveVoiceEngine(voicesData) === "omnivoice" &&
      voicesData &&
      voicesData.catalog_loaded
    ) {
      const compatible = filterCompatibleCatalogVoices(voicesData, targetLang);
      if (!compatible.some((v) => v.id === String(opts.voiceId))) {
        const langLabel = formatDialogTargetLanguageLabel(targetLang) || targetLang;
        core.showToast(
          core.t("Giọng đã chọn không hỗ trợ ngôn ngữ {language}. Hãy chọn giọng khác.", { language: langLabel }),
          "error",
        );
        return null;
      }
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
      language: opts.language || actions.getEditionLanguage(detail) || "vi",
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
      if (state.disposed) return null;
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
      core.showToast((err && err.message) || core.t("Không thể áp dụng một giọng cho cả cuốn."), "error");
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
      if (state.disposed) return;
      closeSingleVoiceDialog({ restoreFocus: true });
    } catch (err) {
      if (state.disposed) return;
      if (err && (err.code === "stale_run" || err.code === "stale_language" || err.code === "stale_edition" || err.code === "stale_revision")) {
        closeSingleVoiceDialog({ restoreFocus: true });
        core.showToast(err.message || core.t("Bản ngôn ngữ hoặc phiên bản đã thay đổi. Đang đồng bộ lại…"), "error");
        if (state.selectedProjectId === pending.projectId) {
          actions.loadProject(pending.projectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
        }
        return;
      }
      setSingleVoiceBusy(false);
      setSingleVoiceError((err && err.message) || core.t("Không thể áp dụng một giọng cho cả cuốn."));
    }
  }

  return {
    setVoiceDialogError,
    voiceDialogCatalogSignature,
    populateVoiceDialogSelect,
    cancelPendingVoiceDialogClose,
    isSameVoiceDialogContext,
    getVoiceDialogLockField,
    syncVoiceDialogContext,
    openVoiceDialog,
    handleRefreshVoiceCatalog,
    handleSaveVoiceDialog,
    setSingleVoiceError,
    setSingleVoiceBusy,
    closeSingleVoiceDialog,
    renderSingleVoiceDialogContent,
    openSingleVoiceDialog,
    submitSingleVoiceRequest,
    requestSingleVoiceAssignment,
    handleSingleVoiceConfirmSubmit,
  };
}
