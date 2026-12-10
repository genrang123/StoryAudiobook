import { DEFAULT_COST_NOTICE, DEFAULT_DATA_NOTICE, PHASE_ORDER } from "./constants.js";
import {
  patchConsentDialogModel,
  patchUncertainDialogModel,
} from "../settings/presentation/updaters.js";

export function createRunsModule(ctx) {
  const { state, els, actions, core, notify, workspacePresentation } = ctx;

  function getLocalizedPhaseShortLabel(phaseId) {
    return (phaseId && ctx.labels.PHASE_SHORT_LABELS[phaseId]) || phaseId || "";
  }

  function renderConsentDialogContent(op) {
    if (!op || !op.projectId || !op.endpoint) return;
    const showRun = Number.isInteger(op.runNumber);
    const runText = showRun ? core.t("Phiên bản #{run}", { run: op.runNumber }) : "";

    const showScope = Boolean((op.volumes && op.volumes.length > 1) || op.volumeId !== null);
    const scopeText = showScope ? core.describeScope(op.volumes || [], op.volumeId) : "";

    const showEdition = Boolean(op.language);
    let editionText = "";
    if (showEdition) {
      const langLabel = actions.getEditionLanguageLabel(op.language);
      const modeText = op.editionMode === "original" || op.editionMode === "read_original"
        ? core.t("Đọc nguyên tác")
        : core.t("Dịch");
      editionText = `${langLabel} · ${modeText}`;
    }

    const shortPhase = op.phase ? getLocalizedPhaseShortLabel(op.phase) : "";
    let phaseLabel;
    if (op.mode === "single" && op.phase) {
      phaseLabel = op.rerun
        ? core.t("Chạy riêng bước: {phase} (chạy lại)", { phase: shortPhase })
        : core.t("Chạy riêng bước: {phase}", { phase: shortPhase });
    } else if (op.phase) {
      phaseLabel = core.t("{phase} → tiếp tục tới bước 5", { phase: shortPhase });
    } else {
      phaseLabel = core.t("Tiếp tục qua 5 bước Studio");
    }

    patchConsentDialogModel(ctx.settingsPresentation, {
      open: true,
      projectName: op.title || op.projectId,
      showRun,
      runText,
      showScope,
      scopeText,
      showEdition,
      editionText,
      showPhase: true,
      phaseText: phaseLabel,
      endpoint: op.endpoint,
      model: op.model || core.t("(chưa rõ)"),
      dataNotice: op.dataNotice || core.t(DEFAULT_DATA_NOTICE),
      costNotice: op.costNotice || core.t(DEFAULT_COST_NOTICE),
    });
  }

  function openConsentDialog(op) {
    if (!op || !op.projectId || !op.endpoint) return;
    state.pendingConsent = Object.assign({}, op);
    notify();
    renderConsentDialogContent(state.pendingConsent);
    core.openModalWithReturnFocus(els.consentDialog);
  }

  function renderUncertainDialogContent(op) {
    if (!op || !op.projectId || !op.retryToken) return;
    const parts = [core.t("Dự án: {name}", { name: op.title || op.projectId })];
    if (Number.isInteger(op.runNumber)) parts.push(core.t("Phiên bản #{run}", { run: op.runNumber }));
    if (op.endpoint) parts.push(core.t("Máy chủ: {endpoint}", { endpoint: op.endpoint }));
    if (op.model) parts.push(core.t("Mô hình: {model}", { model: op.model }));

    const items = Array.isArray(op.items) ? op.items.slice(0, 8) : [];
    const formattedItems = items.map((it, idx) => {
      const pLabel = getLocalizedPhaseShortLabel(it.phase) || "AI";
      const kindLabel = it.kind || "unit";
      const text = it.chapter_id
        ? core.t("{phase} · {kind} (chương #{chapter})", {
            phase: pLabel,
            kind: kindLabel,
            chapter: it.chapter_id,
          })
        : core.t("{phase} · {kind}", { phase: pLabel, kind: kindLabel });
      return {
        key: `${it.phase || "ai"}-${it.kind || "unit"}-${it.chapter_id || "none"}-${idx}`,
        text,
      };
    });

    patchUncertainDialogModel(ctx.settingsPresentation, {
      open: true,
      targetHidden: false,
      targetText: parts.join(" · "),
      itemsHidden: formattedItems.length === 0,
      items: Object.freeze(formattedItems),
      reason: op.reason || "",
    });
  }

  function openUncertainDialog(op) {
    if (!op || !op.projectId || !op.retryToken) return;
    state.pendingUncertain = Object.assign({}, op);
    notify();
    renderUncertainDialogContent(state.pendingUncertain);
    core.openModalWithReturnFocus(els.uncertainDialog);
  }

  async function startStudioRun(opts = {}) {
    if (state.disposed) return;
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
    const detailEdition = actions.getDetailEdition(detail);
    const editionLanguage = opts.language !== undefined
      ? opts.language
      : (detailEdition ? actions.getEditionLanguage(detail) : "");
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
      actions.isMultiVolumeProject(detail, state.voicesData) &&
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

    const prevJobKeyBeforeStart = actions.buildPhaseJobKey(detail);
    const requestedStartPhase = phase || (detail && detail.next_phase) || state.selectedPhaseId;

    try {
      const { status, payload } = await actions.apiRequestWithStatus(`/api/projects/${encodeURIComponent(projectId)}/run`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (state.disposed) return;

      if (status === 202) {
        actions.clearPendingPause(projectId);
        if (fromPrimaryAction) {
          actions.trackOwnedPrimaryRun(payload, { projectId, volumeId, runNumber, mode, phase });
        }
      }

      if (actions.isViewingScope(projectId, volumeId)) {
        state.pollSeq += 1;
        state.phaseManualTabSelection = false;
        state.projectDetail = payload;
        state.selectedVolumeId = payload.selected_volume_id;
        if (
          Array.isArray(payload.volumes) &&
          payload.volumes.length > 1 &&
          actions.loadRememberedVolume(projectId) !== undefined
        ) {
          actions.rememberProjectVolume(projectId, payload.selected_volume_id);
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
        notify();
        actions.renderVolumeAndChapters(payload);
        actions.renderReaderHeader(payload, actions.getSelectedChapter(payload), {
          liveProgress: true,
          startedPhase: status === 202 ? requestedStartPhase : "",
          startedPrevJobKey: prevJobKeyBeforeStart,
        });
        actions.renderOutputPane(payload);
      }

      const fx = core.feedbackFx();
      if (fx && typeof fx.observeProjectDetail === "function") {
        fx.observeProjectDetail(payload, { targetEl: els.phaseStrip });
      }
      if (status === 202 && fromPrimaryAction) {
        actions.maybeCompleteOwnedPrimaryRun(payload, { live: true });
      }

      await actions.refreshProjects().catch(() => {});
      if (state.disposed) return;
      actions.schedulePolling();

      if (status === 200 && payload && payload.status === "already_complete") {
        core.showToast((payload && payload.message) || core.t("Tất cả các bước trong phạm vi này đã hoàn tất."), "success");
      } else {
        core.showToast(core.t("Đã bắt đầu xử lý sách nói…"));
      }
    } catch (err) {
      if (state.disposed) return;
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
        core.showToast(err.message, "error");
        await actions.openSettingsPage(err.details.settings_tab);
        return;
      }

      if (err && (err.code === "stale_ai_config" || err.code === "stale_run" || err.code === "stale_revision" || err.code === "stale_language" || err.code === "stale_edition")) {
        core.showToast(err.message, "error");
        if (state.selectedProjectId === projectId) {
          await actions.loadProject(projectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
        }
        return;
      }

      core.showToast(err.message || core.t("Không thể khởi chạy tác vụ."), "error");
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
    if (actions.isJobPausing(detail)) return;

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
    actions.stopPolling();
    state.pollSeq += 1;
    if (!state.pendingProjectId && !state.scopeTransitioning) {
      state.loadRequestSeq += 1;
    }

    if (state.projectDetail && state.projectDetail.id === projectId) {
      actions.renderOutputPane(state.projectDetail);
      actions.renderSelectedPhasePanel(state.projectDetail);
    }

    const body = { volume_id: detail.selected_volume_id };
    if (runNumber !== null) body.expected_run_number = runNumber;
    if (jobId) body.job_id = jobId;
    const pauseLang = actions.getEditionLanguage(detail);
    if (pauseLang) body.language = pauseLang;
    try {
      const updated = await actions.apiRequest(`/api/projects/${encodeURIComponent(projectId)}/pause`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (state.disposed) return;
      entry.requestInFlight = false;
      if (updated && updated.job) {
        actions.reconcilePendingPause(updated);
      }
      const sameProject = Boolean(
        state.selectedProjectId === projectId &&
        state.projectDetail &&
        state.projectDetail.id === projectId,
      );
      if (sameProject && actions.isViewingScope(projectId, detail.selected_volume_id)) {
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
        notify();
        actions.renderReaderHeader(updated, actions.getSelectedChapter(updated));
        actions.renderOutputPane(updated);
      } else if (sameProject && updated && updated.job) {
        state.projectDetail.job = updated.job;
        actions.reconcilePendingPause(state.projectDetail);
        notify();
        actions.renderSelectedPhasePanel(state.projectDetail);
        actions.renderOutputPane(state.projectDetail);
      }

      if (updated && updated.job && !updated.job.active) {
        const settleFetches = [actions.refreshProjects().catch(() => {})];
        if (sameProject && !actions.isViewingScope(projectId, detail.selected_volume_id)) {
          settleFetches.push(
            actions.loadProject(projectId, state.selectedVolumeId, { silent: true, background: true, liveProgress: true }).catch(() => {}),
          );
        }
        await Promise.all(settleFetches);
        if (state.disposed) return;
        if (updated.job.message) {
          core.showToast(updated.job.message);
        }
      } else {
        core.showToast(core.t("Đã gửi yêu cầu tạm dừng tại điểm an toàn."));
      }
      actions.schedulePolling();
    } catch (err) {
      if (state.disposed) return;
      actions.clearPendingPause(projectId, entry);
      if (err && (err.code === "not_running" || err.code === "stale_job" || err.code === "stale_run")) {
        let refreshFailed = false;
        if (state.selectedProjectId === projectId) {
          await Promise.all([
            actions.refreshProjects().catch(() => {}),
            actions.loadProject(projectId, state.selectedVolumeId, {
              silent: true,
              background: true,
              liveProgress: true,
            }).catch(() => {
              refreshFailed = true;
            }),
          ]);
        }
        if (state.disposed) return;
        if (err.code !== "not_running" || refreshFailed) {
          core.showToast(err.message, "error");
        }
        actions.schedulePolling();
        return;
      }
      if (state.projectDetail && state.projectDetail.id === projectId) {
        actions.renderSelectedPhasePanel(state.projectDetail);
        actions.renderOutputPane(state.projectDetail);
      }
      core.showToast((err && err.message) || core.t("Không thể tạm dừng tác vụ."), "error");
      actions.schedulePolling();
    }
  }

  async function handlePrimaryAction() {
    if (state.primaryRequestBusy || state.busyUpload) return;
    if (els.primaryActionBtn && els.primaryActionBtn.disabled) return;
    const detail = state.projectDetail;
    if (!detail) return;

    const action = actions.resolvePrimaryOutputAction(detail);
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
      await actions.openSettingsPage(action.blocker.settings_tab, { opener: els.primaryActionBtn });
      return;
    }

    if (action.kind === "pause") {
      await pauseActiveRun(detail);
      return;
    }

    state.primaryRequestBusy = true;
    notify();
    actions.renderOutputPane(detail);
    try {
      if (action.kind === "repair" && action.blocker && action.blocker.chapter_id) {
        await runSpeakerRepair(detail.id, action.blocker.chapter_id, { fromPrimaryAction: true });
        return;
      }
      if (action.mode === "single" && action.targetPhase) {
        if (action.advanceTabToPhaseId && PHASE_ORDER.includes(action.advanceTabToPhaseId)) {
          state.selectedPhaseId = action.advanceTabToPhaseId;
          const nextIdx = PHASE_ORDER.indexOf(action.advanceTabToPhaseId);
          if (workspacePresentation && nextIdx >= 0) {
            workspacePresentation.setSlice("phases", (prev) => ({
              ...prev,
              selectedPhaseId: action.advanceTabToPhaseId,
              selectedIndex: nextIdx,
              selectionSyncToken: (prev.selectionSyncToken || 0) + 1,
            }));
          }
          actions.renderSelectedPhasePanel(detail);
        }
        await startStudioRun({
          detail,
          mode: "single",
          phase: action.targetPhase.id,
          voiceStrategy: actions.getEffectiveVoiceStrategy(),
          fromPrimaryAction: true,
        });
        return;
      }
      await startStudioRun({
        detail,
        mode: "continue",
        voiceStrategy: actions.getEffectiveVoiceStrategy(),
        fromPrimaryAction: true,
      });
    } finally {
      if (!state.disposed) {
        state.primaryRequestBusy = false;
        notify();
        actions.renderOutputPane(state.projectDetail);
      }
    }
  }

  async function handleOpenAudioFolder() {
    if (state.folderOpenBusy || state.busyUpload) return;
    if (els.openAudioFolderBtn && els.openAudioFolderBtn.disabled) return;
    const detail = state.projectDetail;
    if (!detail || !detail.id) {
      core.showToast(core.t("Chưa chọn dự án để mở thư mục MP3."), "error");
      return;
    }

    const targetProjectId = detail.id;
    const body = {};
    if (Number.isInteger(detail.active_run_number) && detail.active_run_number > 0) {
      body.expected_run_number = detail.active_run_number;
    }

    state.folderOpenBusy = true;
    actions.renderAudioFolderButton(detail);
    try {
      const resp = await actions.apiRequest(`/api/projects/${encodeURIComponent(targetProjectId)}/audio/open-folder`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (state.disposed) return;
      core.showToast((resp && resp.message) || core.t("Đã mở thư mục MP3 cục bộ."), "success");
    } catch (err) {
      if (state.disposed) return;
      if (err && err.code === "stale_run" && state.selectedProjectId === targetProjectId) {
        actions.loadProject(targetProjectId, state.selectedVolumeId, { silent: true, background: true }).catch(() => {});
      }
      core.showToast((err && err.message) || core.t("Không thể mở thư mục MP3 cục bộ."), "error");
    } finally {
      if (!state.disposed) {
        state.folderOpenBusy = false;
        actions.renderAudioFolderButton(state.projectDetail);
      }
    }
  }

  return {
    getLocalizedPhaseShortLabel,
    renderConsentDialogContent,
    openConsentDialog,
    renderUncertainDialogContent,
    openUncertainDialog,
    startStudioRun,
    runSpeakerRepair,
    pauseActiveRun,
    handlePrimaryAction,
    handleOpenAudioFolder,
  };
}
