import { EMPTY_FEEDBACK, createFeedbackDescriptor } from "../settings/presentation/feedback.js";
import {
  patchProjectContextMenuModel,
  patchProjectDeleteDialogModel,
  patchProjectRenameDialogModel,
} from "../settings/presentation/updaters.js";

import {
  deriveChapterListViewModel,
  deriveProjectRailViewModel,
  deriveReaderChapterInclusionViewModel,
  deriveVolumeAndChaptersViewModel,
} from "./presentation/index.js";

export function createProjectsModule(ctx) {
  const { state, els, actions, core, lifecycle, notify, workspacePresentation } = ctx;

  function findProjectTileButton(projectId) {
    if (!els.projectList || !projectId || typeof els.projectList.querySelectorAll !== "function") {
      return null;
    }
    const targetId = String(projectId);
    for (const tile of els.projectList.querySelectorAll(".rail-project-tile")) {
      if (tile && tile.dataset && tile.dataset.projectId === targetId) {
        return tile;
      }
    }
    return null;
  }

  function findChapterItemButton(scopeKey) {
    if (!els.chapterList || !scopeKey || typeof els.chapterList.querySelectorAll !== "function") {
      return null;
    }
    for (const wrap of els.chapterList.querySelectorAll(".chapter-row-wrap")) {
      if (wrap && wrap.dataset && wrap.dataset.chapterKey === scopeKey) {
        return typeof wrap.querySelector === "function" ? wrap.querySelector(".chapter-item") : null;
      }
    }
    return null;
  }

  function findChapterInclusionButton(scopeKey) {
    if (!els.chapterList || !scopeKey || typeof els.chapterList.querySelectorAll !== "function") {
      return null;
    }
    for (const wrap of els.chapterList.querySelectorAll(".chapter-row-wrap")) {
      if (wrap && wrap.dataset && wrap.dataset.chapterKey === scopeKey) {
        const bar = typeof wrap.querySelector === "function" ? wrap.querySelector(".chapter-inclusion-bar") : null;
        if (!bar || bar.hidden) return null;
        return typeof bar.querySelector === "function" ? bar.querySelector(".chapter-inclusion-btn") : null;
      }
    }
    return null;
  }

  function findVoiceRowButton(roleKey) {
    if (!els.voiceList || !roleKey || typeof els.voiceList.querySelectorAll !== "function") {
      return null;
    }
    const targetRole = String(roleKey);
    for (const row of els.voiceList.querySelectorAll(".voice-row")) {
      if (row && row.dataset && row.dataset.role === targetRole) {
        return typeof row.querySelector === "function" ? row.querySelector(".voice-action-btn") : null;
      }
    }
    return null;
  }

  async function openProjectWithRememberedVolume(projectId, opts = {}) {
    const remembered = actions.loadRememberedVolume(projectId);
    const loadPromise = actions.loadProject(projectId, remembered, opts);
    const attemptSeq = state.loadRequestSeq;
    try {
      return await loadPromise;
    } catch (err) {
      if (state.disposed || attemptSeq !== state.loadRequestSeq) {
        return null;
      }
      if (err && err.code === "invalid_volume" && remembered !== undefined) {
        actions.forgetProjectVolume(projectId);
        return await actions.loadProject(projectId, undefined, opts);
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
    const targetVolumeId = actions.parsePositiveVolumeId(rawTargetVolumeId) ?? undefined;
    const loadPromise = actions.loadProject(projectId, targetVolumeId, { silent: true, preserveView: true });
    const attemptSeq = state.loadRequestSeq;
    actions.refreshStatus().catch(() => {});
    actions.refreshProjects().catch(() => {});
    try {
      await loadPromise;
    } catch (err) {
      if (state.disposed || attemptSeq !== state.loadRequestSeq) {
        return;
      }
      if (err && err.code === "invalid_volume" && targetVolumeId !== undefined) {
        actions.forgetProjectVolume(projectId);
        try {
          await actions.loadProject(projectId, undefined, { silent: true, preserveView: true });
          return;
        } catch (fallbackErr) {
          core.showToast((fallbackErr && fallbackErr.message) || core.t("Không thể tải lại dự án."), "error");
          return;
        }
      }
      core.showToast((err && err.message) || core.t("Không thể tải lại dự án."), "error");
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
    const prev = state.contextMenuTarget;
    state.contextMenuTarget = null;
    const wasOpen = Boolean(
      (ctx.settingsPresentation && ctx.settingsPresentation.getSnapshot().projectContextMenu.open) ||
      (els.projectContextMenu && !els.projectContextMenu.hidden),
    );
    patchProjectContextMenuModel(ctx.settingsPresentation, { open: false });
    if (!wasOpen) return;
    notify();
    if (restoreFocus && prev && prev.opener && prev.opener.isConnected !== false) {
      core.safeFocus(prev.opener);
    }
  }

  function positionProjectContextMenu(menu, { clientX = null, clientY = null, anchorEl = null } = {}) {
    if (!menu || !menu.style) return;
    const win = core.getWin();
    const vw = win && Number.isFinite(win.innerWidth) ? win.innerWidth : 1280;
    const vh = win && Number.isFinite(win.innerHeight) ? win.innerHeight : 720;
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
    const target = state.contextMenuTarget;
    const isOpen = Boolean(
      (ctx.settingsPresentation && ctx.settingsPresentation.getSnapshot().projectContextMenu.open) ||
      (els.projectContextMenu && !els.projectContextMenu.hidden),
    );
    if (!isOpen || !target) return;

    const latest = resolveProjectContextTarget(target.id, target.title, target.opener);
    const existsInList = state.projects.length === 0 || state.projects.some((p) => p && p.id === target.id);
    if (!latest || !existsInList) {
      closeProjectContextMenu({ restoreFocus: false });
      return;
    }
    target.title = latest.title;
    const targetJobBusy = isProjectBusy(target.id);
    const disabled = Boolean(targetJobBusy || state.renameBusy || state.deleteBusy);
    patchProjectContextMenuModel(ctx.settingsPresentation, {
      open: true,
      projectId: target.id,
      title: target.title,
      ariaLabel: core.t("Tùy chọn dự án"),
      renameLabel: core.t("Đổi tên"),
      deleteLabel: core.t("Xóa dự án"),
      disabled,
      busyNoteVisible: targetJobBusy,
      busyNoteText: core.t("Dự án đang chạy tác vụ nền."),
    });
  }

  function openProjectContextMenu({ id, title, opener = null, clientX = null, clientY = null, focusFirst = true } = {}) {
    const menu = els.projectContextMenu;
    if (!menu || !id) return;
    const resolved = resolveProjectContextTarget(id, title, opener);
    if (!resolved) return;

    state.contextMenuTarget = resolved;
    state.contextMenuOpenedAt = Date.now();
    patchProjectContextMenuModel(ctx.settingsPresentation, {
      open: true,
      projectId: resolved.id,
      title: resolved.title,
    });
    notify();
    syncProjectContextMenuState();
    positionProjectContextMenu(menu, { clientX, clientY, anchorEl: resolved.opener });

    if (focusFirst) {
      const items = [els.projectContextRenameBtn, els.projectContextDeleteBtn].filter(Boolean);
      const firstEnabled = items.find((item) => !item.disabled);
      if (firstEnabled) {
        core.safeFocus(firstEnabled);
      } else if (items[0]) {
        if (typeof menu.setAttribute === "function") menu.setAttribute("tabindex", "-1");
        core.safeFocus(menu);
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
    if (!el || typeof el.addEventListener !== "function") return () => {};
    let pressTimer = null;
    let startX = 0;
    let startY = 0;
    let activePointerId = null;

    const clearPressTimer = () => {
      if (pressTimer !== null) {
        lifecycle.clearTimeout(pressTimer);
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

    const onContextMenu = (event) => {
      if (state.disposed) return;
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
    };

    const onKeyDown = (event) => {
      if (state.disposed || !event) return;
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
    };

    const onPointerDown = (event) => {
      if (state.disposed || !event) return;
      const pType = String(event.pointerType || "");
      if (pType !== "touch" && pType !== "pen") return;
      if (event.isPrimary === false) return;
      const target = getTarget();
      if (!target || !target.id) return;
      clearPressTimer();
      startX = Number(event.clientX) || 0;
      startY = Number(event.clientY) || 0;
      activePointerId = event.pointerId;
      pressTimer = lifecycle.setTimeout(() => {
        pressTimer = null;
        const heldPointerId = activePointerId;
        activePointerId = null;
        if (state.disposed) return;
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
    };

    const onPointerMove = (event) => {
      if (pressTimer === null || !event) return;
      if (activePointerId !== null && event.pointerId !== activePointerId) return;
      const dx = (Number(event.clientX) || 0) - startX;
      const dy = (Number(event.clientY) || 0) - startY;
      if (Math.hypot(dx, dy) > 10) {
        clearPressTimer();
      }
    };

    const onTouchEnd = (event) => {
      clearPressTimer();
      const pending = state.pendingLongPressRelease;
      if (pending && pending.el === el) {
        markLongPressReleased();
        if (event && event.cancelable && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
      }
    };

    const onTouchCancel = () => {
      clearPressTimer();
      markLongPressReleased();
    };

    const onPointerRelease = () => {
      clearPressTimer();
      markLongPressReleased();
    };

    const onPointerLeave = () => {
      clearPressTimer();
    };

    el.addEventListener("contextmenu", onContextMenu);
    el.addEventListener("keydown", onKeyDown);
    el.addEventListener("pointerdown", onPointerDown);
    el.addEventListener("pointermove", onPointerMove);
    el.addEventListener("touchend", onTouchEnd, { passive: false });
    el.addEventListener("touchcancel", onTouchCancel);
    el.addEventListener("pointerup", onPointerRelease);
    el.addEventListener("pointercancel", onPointerRelease);
    el.addEventListener("pointerleave", onPointerLeave);

    let cleanedUp = false;
    const cleanup = () => {
      if (cleanedUp) return;
      cleanedUp = true;
      unregisterSessionCleanup();
      clearPressTimer();
      if (typeof el.removeEventListener === "function") {
        el.removeEventListener("contextmenu", onContextMenu);
        el.removeEventListener("keydown", onKeyDown);
        el.removeEventListener("pointerdown", onPointerDown);
        el.removeEventListener("pointermove", onPointerMove);
        el.removeEventListener("touchend", onTouchEnd);
        el.removeEventListener("touchcancel", onTouchCancel);
        el.removeEventListener("pointerup", onPointerRelease);
        el.removeEventListener("pointercancel", onPointerRelease);
        el.removeEventListener("pointerleave", onPointerLeave);
      }
    };
    const unregisterSessionCleanup = lifecycle.registerCleanup(cleanup);
    return cleanup;
  }

  function setProjectRenameDialogBusy(busy) {
    patchProjectRenameDialogModel(ctx.settingsPresentation, { busy: Boolean(busy) });
  }

  function openProjectRenameDialog(target, opener = null) {
    if (!els.projectRenameDialog || !target || !target.id) return;
    if (isProjectBusy(target.id)) {
      core.showToast(core.t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi tên."), "error");
      return;
    }
    const resolved = resolveProjectContextTarget(target.id, target.title, opener);
    state.pendingRenameProject = { id: resolved.id, title: resolved.title };
    state.projectRenameErrorSource = null;
    patchProjectRenameDialogModel(ctx.settingsPresentation, (prev) => ({
      open: true,
      projectId: resolved.id,
      initialTitle: resolved.title,
      inputSyncSeq: prev.inputSyncSeq + 1,
      busy: false,
      error: EMPTY_FEEDBACK,
    }));
    notify();
    core.openModalWithReturnFocus(els.projectRenameDialog, {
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
      patchProjectRenameDialogModel(ctx.settingsPresentation, {
        error: createFeedbackDescriptor("", "error", { i18nKey: state.projectRenameErrorSource.key }),
      });
      core.safeFocus(els.projectRenameInput);
      return;
    }
    if (isProjectBusy(pending.id)) {
      state.projectRenameErrorSource = {
        key: "Dự án đang chạy tác vụ nền. Hãy đợi hoàn tất hoặc tạm dừng trước khi đổi tên.",
      };
      patchProjectRenameDialogModel(ctx.settingsPresentation, {
        error: createFeedbackDescriptor("", "error", { i18nKey: state.projectRenameErrorSource.key }),
      });
      return;
    }

    state.projectRenameErrorSource = null;
    state.renameBusy = true;
    patchProjectRenameDialogModel(ctx.settingsPresentation, {
      busy: true,
      error: EMPTY_FEEDBACK,
    });
    notify();

    try {
      const result = await actions.apiRequest(`/api/projects/${encodeURIComponent(pending.id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: nextTitle,
          expected_title: pending.title,
        }),
      });
      if (state.disposed) return;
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
        actions.renderReaderHeader(state.projectDetail, getSelectedChapter(state.projectDetail));
      }

      await actions.refreshProjects().catch(() => {});
      if (state.disposed) return;
      if (state.selectedProjectId === pending.id && state.projectDetail && state.projectDetail.id === pending.id) {
        await actions.loadProject(pending.id, state.selectedVolumeId, {
          silent: true,
          background: true,
          preserveView: true,
        }).catch(() => {});
      }
      if (state.disposed) return;

      state.renameBusy = false;
      state.pendingRenameProject = null;
      state.projectRenameErrorSource = null;
      patchProjectRenameDialogModel(ctx.settingsPresentation, {
        open: false,
        busy: false,
        error: EMPTY_FEEDBACK,
      });
      notify();
      core.closeModalAndRestoreFocus(els.projectRenameDialog);

      core.showToast(core.t('Đã đổi tên dự án thành "{title}".', { title: savedTitle }), "success", 3200);
    } catch (err) {
      if (state.disposed) return;
      const serverMsg = err && err.message;
      state.projectRenameErrorSource = serverMsg ? null : { key: "Không thể đổi tên dự án." };
      patchProjectRenameDialogModel(ctx.settingsPresentation, {
        error: serverMsg
          ? createFeedbackDescriptor(serverMsg, "error")
          : createFeedbackDescriptor("", "error", { i18nKey: "Không thể đổi tên dự án." }),
      });
      if (err && (err.code === "stale_title" || err.code === "project_busy" || err.status === 409)) {
        actions.refreshProjects().catch(() => {});
      }
    } finally {
      if (!state.disposed) {
        state.renameBusy = false;
        setProjectRenameDialogBusy(false);
        notify();
      }
    }
  }

  function setProjectDeleteDialogBusy(busy) {
    patchProjectDeleteDialogModel(ctx.settingsPresentation, { busy: Boolean(busy) });
  }

  function openProjectDeleteDialog(target, opener = null) {
    if (!els.projectDeleteDialog || !target || !target.id) return;
    if (isProjectBusy(target.id)) {
      core.showToast(core.t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi xóa."), "error");
      return;
    }
    const resolved = resolveProjectContextTarget(target.id, target.title, opener);
    state.pendingDeleteProject = { id: resolved.id, title: resolved.title };
    state.projectDeleteErrorSource = null;
    patchProjectDeleteDialogModel(ctx.settingsPresentation, {
      open: true,
      projectId: resolved.id,
      title: resolved.title,
      busy: false,
      error: EMPTY_FEEDBACK,
    });
    notify();
    core.openModalWithReturnFocus(els.projectDeleteDialog, {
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
      patchProjectDeleteDialogModel(ctx.settingsPresentation, {
        error: createFeedbackDescriptor("", "error", { i18nKey: state.projectDeleteErrorSource.key }),
      });
      return;
    }

    state.projectDeleteErrorSource = null;
    state.deleteBusy = true;
    patchProjectDeleteDialogModel(ctx.settingsPresentation, {
      busy: true,
      error: EMPTY_FEEDBACK,
    });
    notify();
    if (state.projectDetail) {
      actions.renderSelectedPhasePanel(state.projectDetail);
    }

    const player = core.playerApi();
    if (player && typeof player.releaseForProject === "function") {
      player.releaseForProject(pending.id);
    }

    try {
      await actions.apiRequest(`/api/projects/${encodeURIComponent(pending.id)}`, {
        method: "DELETE",
      });
      if (state.disposed) return;

      const deletedId = pending.id;
      const deletedTitle = pending.title;
      state.pendingDeleteProject = null;
      state.projectDeleteErrorSource = null;

      actions.forgetProjectVolume(deletedId);
      const win = core.getWin();
      try {
        if (win && win.localStorage && win.localStorage.getItem("story_audiobook_last_project") === deletedId) {
          actions.rememberProject(null);
        }
      } catch (_err) {
        // Ignore storage errors.
      }
      if (state.revealedChapterActionKey && state.revealedChapterActionKey.startsWith(`${deletedId}|`)) {
        state.revealedChapterActionKey = "";
      }

      await actions.refreshProjects();
      if (state.disposed) return;
      state.deleteBusy = false;
      patchProjectDeleteDialogModel(ctx.settingsPresentation, {
        open: false,
        busy: false,
        error: EMPTY_FEEDBACK,
      });
      core.closeModalAndRestoreFocus(els.projectDeleteDialog, { restoreFocus: false });

      const deletedWasCurrent = Boolean(
        state.selectedProjectId === deletedId ||
        state.pendingProjectId === deletedId ||
        (state.projectDetail && state.projectDetail.id === deletedId),
      );

      if (deletedWasCurrent) {
        actions.stopPolling();
        state.loadRequestSeq += 1;
        state.pollSeq += 1;
        state.projectDetail = null;
        state.selectedProjectId = null;
        state.pendingProjectId = null;
        state.selectedChapterId = null;
        state.selectedVolumeId = undefined;
        state.voicesData = null;
        state.runsData = null;
        notify();
        if (state.projects.length > 0) {
          const nextId = state.projects[0].id;
          await openProjectWithRememberedVolume(nextId, { silent: true }).catch(() => {});
          if (state.disposed) return;
          const nextBtn = findProjectTileButton(nextId);
          core.safeFocus(nextBtn || els.projectTitle || els.createProjectBtn);
        } else {
          actions.renderEmptyWorkspace();
          core.safeFocus(els.createProjectBtn);
        }
      } else {
        notify();
        const currentBtn = state.selectedProjectId ? findProjectTileButton(state.selectedProjectId) : null;
        core.safeFocus(currentBtn || els.createProjectBtn);
      }

      core.showToast(core.t('Đã xóa dự án "{title}".', { title: deletedTitle }), "success", 3500);
    } catch (err) {
      if (state.disposed) return;
      const serverMsg = err && err.message;
      state.projectDeleteErrorSource = serverMsg ? null : { key: "Không thể xóa dự án." };
      patchProjectDeleteDialogModel(ctx.settingsPresentation, {
        error: serverMsg
          ? createFeedbackDescriptor(serverMsg, "error")
          : createFeedbackDescriptor("", "error", { i18nKey: "Không thể xóa dự án." }),
      });
      if (err && err.status === 404) {
        actions.refreshProjects().catch(() => {});
      }
    } finally {
      if (!state.disposed) {
        state.deleteBusy = false;
        setProjectDeleteDialogBusy(false);
        notify();
        if (state.projectDetail) {
          actions.renderSelectedPhasePanel(state.projectDetail);
          renderVolumeAndChapters(state.projectDetail);
          renderReaderChapterInclusion(state.projectDetail, getSelectedChapter(state.projectDetail));
        }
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
    openProjectWithRememberedVolume(projectId).catch((err) => core.showToast(err.message, "error"));
  }

  function handleProjectTileSelect(projectId) {
    closeProjectContextMenu();
    actions.closeDrawers();
    handleProjectTileClick(projectId);
  }

  function renderProjectList() {
    if (!workspacePresentation && !els.projectList) return;
    const doc = core.getDoc();
    const activeEl = doc ? doc.activeElement : null;
    const focusedTile = (
      activeEl &&
      typeof activeEl.closest === "function"
    ) ? activeEl.closest("#project-list .rail-project-tile") : null;
    const focusedProjectId = (focusedTile && focusedTile.dataset) ? focusedTile.dataset.projectId : null;

    const vm = deriveProjectRailViewModel(
      {
        projects: state.projects,
        selectedProjectId: state.selectedProjectId,
        pendingProjectId: state.pendingProjectId,
        projectDetail: state.projectDetail,
        handlers: {
          onSelectProject: handleProjectTileSelect,
          bindContextTriggers: bindProjectContextTriggers,
          resolveContextTarget: resolveProjectContextTarget,
          onFocusNode: core.safeFocus,
        },
      },
      core,
    );

    if (workspacePresentation) {
      workspacePresentation.setSlice("projectRail", vm);
    }

    if (focusedProjectId) {
      const focusTarget = findProjectTileButton(focusedProjectId);
      if (focusTarget && doc && doc.activeElement !== focusTarget) {
        core.safeFocus(focusTarget);
      }
    }
    syncProjectContextMenuState();
  }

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
    const durStr = core.formatDurationMs(ch.duration_ms);
    if (durStr) metaParts.push(durStr);
    const wordsStr = core.formatWordCount(ch.word_count);
    if (wordsStr) metaParts.push(wordsStr);
    if (ch.audio_stale || ch.must_rebuild || ch.needs_rebuild) {
      metaParts.push(core.t("Cần tạo lại"));
    } else if (!durStr) {
      if (ch.audio_ready) metaParts.push(core.t("MP3 sẵn sàng"));
      else if (ch.audio_merged_only) metaParts.push(core.t("Trong MP3 gộp"));
      else if (ch.translation_state === "complete") metaParts.push(core.t("Đã dịch"));
    }
    if (ch.needs_review || Number(ch.review_count || 0) > 0) {
      metaParts.push(core.t("Cần xem lại"));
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

  function buildChapterInclusionDescriptor(detail, ch) {
    const isExcluded = ch.included === false;
    const nextIncluded = isExcluded;
    const label = isExcluded ? core.t("Đưa vào lại") : core.t("Bỏ qua chương");
    const disabled = isChapterInclusionDisabled(detail);
    const runNum = Number.isInteger(detail.active_run_number) && detail.active_run_number > 0
      ? detail.active_run_number
      : "";
    const chapterVolId = actions.parsePositiveVolumeId(ch.volume_id) ?? actions.parsePositiveVolumeId(detail.selected_volume_id);
    const scopeVolVal = detail.selected_volume_id === null || detail.selected_volume_id === undefined
      ? ""
      : String(detail.selected_volume_id);
    const ariaLabel = isExcluded
      ? core.t("Đưa vào lại Chương {index}: {title}", { index: ch.index, title: ch.title })
      : core.t("Bỏ qua Chương {index}: {title}", { index: ch.index, title: ch.title });
    const title = disabled && detail.job && detail.job.active
      ? core.t("Dự án đang chạy tác vụ nền — hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương.")
      : ariaLabel;
    return {
      isExcluded,
      nextIncluded,
      label,
      disabled,
      projectId: detail.id,
      chapterId: String(ch.id),
      runNumber: String(runNum),
      volumeId: chapterVolId !== null ? String(chapterVolId) : "",
      scopeVolumeId: scopeVolVal,
      nextIncludedStr: nextIncluded ? "true" : "false",
      chapterTitle: ch.title || "",
      ariaLabel,
      title,
    };
  }

  function readChapterInclusionTarget(btn) {
    if (!btn || !btn.dataset) return null;
    const projectId = String(btn.dataset.projectId || "").trim();
    const chapterId = Number(btn.dataset.chapterId);
    if (!projectId || !Number.isInteger(chapterId) || chapterId <= 0) return null;
    const rawRun = btn.dataset.runNumber;
    const parsedRun = rawRun && /^\d+$/.test(rawRun) ? Number(rawRun) : null;
    const volumeId = actions.parsePositiveVolumeId(btn.dataset.volumeId);
    const rawScopeVol = btn.dataset.scopeVolumeId;
    const scopeVolumeId = rawScopeVol ? actions.parsePositiveVolumeId(rawScopeVol) : null;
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
      core.showToast(core.t("Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương."), "error");
      return;
    }

    const nextIncluded = Boolean(target.included);
    const key = buildChapterScopeKey(target, target.chapterId);
    const reqSeq = ++state.chapterInclusionReqSeq;
    const doc = core.getDoc();
    const activeElBefore = doc ? doc.activeElement : null;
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
    notify();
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
      const result = await actions.apiRequest(
        `/api/projects/${encodeURIComponent(target.projectId)}/chapters/${encodeURIComponent(String(target.chapterId))}/inclusion`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      if (state.disposed) return;
      const effectiveIncluded = result && typeof result.included === "boolean"
        ? result.included
        : nextIncluded;

      if (reqSeq === state.chapterInclusionReqSeq && isViewingExactChapterScope(target)) {
        if (effectiveIncluded && state.revealedChapterActionKey === key) {
          state.revealedChapterActionKey = "";
        }
        const refreshVol = actions.parsePositiveVolumeId(target.scopeVolumeId) ?? undefined;
        await actions.loadProject(target.projectId, refreshVol, {
          silent: true,
          background: true,
          preserveView: true,
          changedChapterIds: [target.chapterId],
        });
        if (state.disposed) return;
        if (
          effectiveIncluded &&
          reqSeq === state.chapterInclusionReqSeq &&
          isViewingExactChapterScope(target) &&
          state.selectedChapterId === target.chapterId
        ) {
          if (triggerWasSidebarBtn) {
            const chapterBtn = findChapterItemButton(key);
            if (chapterBtn) core.safeFocus(chapterBtn);
          } else if (triggerWasReaderBtn) {
            const titleTrigger = els.readerSubtitle && typeof els.readerSubtitle.querySelector === "function"
              ? els.readerSubtitle.querySelector("#reader-chapter-title-btn")
              : null;
            core.safeFocus(titleTrigger || els.projectTitle);
          }
        }
      }
      actions.refreshProjects().catch(() => {});

      if (reqSeq === state.chapterInclusionReqSeq && isViewingExactChapterScope(target)) {
        const toastMsg = target.chapterTitle
          ? (effectiveIncluded
            ? core.t('Đã đưa "{title}" vào lại danh sách xử lý.', { title: target.chapterTitle })
            : core.t('Đã bỏ qua "{title}" khỏi phạm vi xử lý.', { title: target.chapterTitle }))
          : (effectiveIncluded
            ? core.t("Đã đưa chương #{id} vào lại danh sách xử lý.", { id: target.chapterId })
            : core.t("Đã bỏ qua chương #{id} khỏi phạm vi xử lý.", { id: target.chapterId }));
        core.showToast(toastMsg, "success", 3000);
      }
    } catch (err) {
      if (state.disposed) return;
      if (reqSeq === state.chapterInclusionReqSeq) {
        core.showToast((err && err.message) || core.t("Không thể cập nhật trạng thái chương."), "error");
        if (
          err &&
          (err.code === "stale_run" || err.code === "project_busy" || err.status === 409) &&
          isViewingExactChapterScope(target)
        ) {
          const refreshVol = actions.parsePositiveVolumeId(target.scopeVolumeId) ?? undefined;
          await actions.loadProject(target.projectId, refreshVol, {
            silent: true,
            background: true,
            preserveView: true,
          }).catch(() => {});
        }
      }
    } finally {
      if (!state.disposed) {
        if (reqSeq === state.chapterInclusionReqSeq) {
          state.chapterInclusionBusy = false;
        }
        notify();
        if (state.projectDetail) {
          renderVolumeAndChapters(state.projectDetail);
          renderReaderChapterInclusion(state.projectDetail, getSelectedChapter(state.projectDetail));
        }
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
    if (!workspacePresentation) return;
    const chapterInclusion = deriveReaderChapterInclusionViewModel(
      {
        detail,
        chapter,
        revealedChapterActionKey: state.revealedChapterActionKey,
        buildChapterScopeKey,
        buildChapterInclusionDescriptor,
      },
      core,
    );
    const expanded = !chapterInclusion.hidden;
    workspacePresentation.setSlice("readerHeader", (prev) => ({
      ...prev,
      subtitle: prev.subtitle
        ? Object.freeze({ ...prev.subtitle, expanded })
        : prev.subtitle,
      chapterInclusion,
    }));
  }

  function handleChapterRowActivate(chId, { revealAction = false, keepDrawerOpen = false } = {}) {
    const cid = Number(chId);
    const nextKey = state.projectDetail ? buildChapterScopeKey(state.projectDetail, cid) : "";
    if (revealAction && nextKey) {
      state.revealedChapterActionKey = nextKey;
    } else {
      state.revealedChapterActionKey = "";
    }
    if (!keepDrawerOpen) {
      actions.closeDrawers();
    }
    actions.selectChapter(cid);
  }

  function captureChapterListFocus() {
    const doc = core.getDoc();
    const activeEl = doc ? doc.activeElement : null;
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
    return {
      doc,
      focusedKey: (focusedWrap && focusedWrap.dataset) ? focusedWrap.dataset.chapterKey : null,
      focusedKind: focusedIncBtn ? "inclusion" : (focusedBtn ? "item" : null),
    };
  }

  function restoreChapterListFocus({ doc, focusedKey, focusedKind }) {
    if (!focusedKey) return;
    const focusTarget = focusedKind === "inclusion"
      ? (findChapterInclusionButton(focusedKey) || findChapterItemButton(focusedKey))
      : findChapterItemButton(focusedKey);
    if (focusTarget && doc && doc.activeElement !== focusTarget) {
      core.safeFocus(focusTarget);
    }
  }

  function renderChapterList(detail, activeChapterArg) {
    if (!workspacePresentation) return;
    const focusSnap = captureChapterListFocus();
    const activeChapter = activeChapterArg !== undefined ? activeChapterArg : getSelectedChapter(detail);
    const listVm = deriveChapterListViewModel(
      {
        detail,
        activeChapter,
        revealedChapterActionKey: state.revealedChapterActionKey,
        buildChapterScopeKey,
        buildChapterInclusionDescriptor,
        formatChapterMeta,
        handlers: {
          onActivateChapter: handleChapterRowActivate,
          onToggleInclusion: handleChapterInclusionButtonClick,
          onFocusNode: core.safeFocus,
        },
      },
      core,
    );

    workspacePresentation.setSlice("chapterPane", (prev) => ({
      ...prev,
      chapters: listVm.chapters,
      chapterHandlers: listVm.chapterHandlers,
    }));

    restoreChapterListFocus(focusSnap);
  }

  function syncChapterInclusionBars(detail, activeChapter) {
    if (!detail) return;
    const run = () => {
      renderChapterList(detail, activeChapter);
      actions.renderReaderSubtitle(detail, activeChapter);
      renderReaderChapterInclusion(detail, activeChapter);
    };
    if (workspacePresentation) {
      workspacePresentation.batch(run);
    } else {
      run();
    }
  }

  function renderVolumeAndChapters(detail) {
    if (!workspacePresentation) return;
    const focusSnap = captureChapterListFocus();
    const activeChapter = detail ? getSelectedChapter(detail) : null;
    if (detail) {
      state.selectedChapterId = activeChapter ? activeChapter.id : null;
    }

    const vm = deriveVolumeAndChaptersViewModel(
      {
        detail,
        activeChapter,
        busyUpload: state.busyUpload,
        revealedChapterActionKey: state.revealedChapterActionKey,
        parsePositiveVolumeId: actions.parsePositiveVolumeId,
        buildChapterScopeKey,
        buildChapterInclusionDescriptor,
        formatChapterMeta,
        handlers: {
          onActivateChapter: handleChapterRowActivate,
          onToggleInclusion: handleChapterInclusionButtonClick,
          onFocusNode: core.safeFocus,
        },
      },
      core,
    );

    workspacePresentation.setSlice("chapterPane", (prev) => ({
      ...prev,
      ...vm,
    }));

    if (detail) {
      restoreChapterListFocus(focusSnap);
    }
  }

  return {
    findProjectTileButton,
    findChapterItemButton,
    findChapterInclusionButton,
    findVoiceRowButton,
    openProjectWithRememberedVolume,
    reloadActiveProject,
    isProjectBusy,
    resolveProjectContextTarget,
    closeProjectContextMenu,
    positionProjectContextMenu,
    syncProjectContextMenuState,
    openProjectContextMenu,
    isSuppressedLongPressEvent,
    bindProjectContextTriggers,
    setProjectRenameDialogBusy,
    openProjectRenameDialog,
    handleProjectRenameSubmit,
    setProjectDeleteDialogBusy,
    openProjectDeleteDialog,
    handleProjectDeleteSubmit,
    handleProjectTileClick,
    handleProjectTileSelect,
    renderProjectList,
    getSelectedChapter,
    formatChapterMeta,
    buildChapterScopeKey,
    isViewingExactChapterScope,
    isChapterInclusionDisabled,
    buildChapterInclusionDescriptor,
    readChapterInclusionTarget,
    toggleChapterInclusion,
    handleChapterInclusionButtonClick,
    renderReaderChapterInclusion,
    handleChapterRowActivate,
    renderChapterList,
    syncChapterInclusionBars,
    renderVolumeAndChapters,
  };
}
