import React from "react";
import { BatchDialogView as DefaultBatchDialogView } from "./components/BatchDialogView.jsx";
import { BATCH_I18N_CATALOG, registerBatchI18n } from "./batchI18n.js";
import { createBatchStore } from "./batchStore.js";
import {
  CANONICAL_EDITION_LANGUAGES,
  normalizeCanonicalSupportedLanguages,
  normalizeReadSupportedLanguages,
} from "../../i18n/languages.js";
import {
  createPresentationClient,
  resolveService,
  subscribeLocaleChanges,
} from "./featureStore.js";
import {
  AUDIO_ACCEPT,
  OPTIONAL_EMOTIONS,
  batchInternals,
  buildBannerViewModel,
  buildChromeViewModel,
  buildFooterViewModel,
  buildProgressViewModel,
  buildRowViewModel,
  buildSummaryPills,
  classifyEmotionFilename,
  computeSummaryCounts,
  isAllSavedComplete,
  normalizeVoiceName,
  parseDirectoryFiles,
  parseFlatFiles,
  revalidateRows,
  sortNeutralEntries,
  supportsDirectoryPicker,
  validateVoiceName,
  voiceNameKey,
} from "./batchValidation.js";

const { useCallback, useEffect, useLayoutEffect, useSyncExternalStore } = React;

function formatTemplate(source, params) {
  if (!params || typeof source !== "string") return String(source ?? "");
  return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
    Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
      ? String(params[key])
      : match
  ));
}

function probeDirectorySupport(doc) {
  if (!doc || typeof doc.createElement !== "function") return true;
  const probeInput = doc.createElement("input");
  probeInput.type = "file";
  return supportsDirectoryPicker(probeInput);
}

export {
  BATCH_I18N_CATALOG,
  batchInternals,
  classifyEmotionFilename,
  sortNeutralEntries,
  validateVoiceName,
  parseFlatFiles,
  parseDirectoryFiles,
  supportsDirectoryPicker,
};

export function createBatchFeature(services = {}) {
  const store = createBatchStore();
  const { runtime } = store;
  const presentation = createPresentationClient(services);

  function getDoc() {
    return resolveService(services, "document") || (typeof document !== "undefined" ? document : null);
  }

  function getI18n() {
    return resolveService(services, "i18n");
  }

  function getLocale() {
    const i18n = getI18n();
    if (i18n && typeof i18n.getLocale === "function") {
      const loc = String(i18n.getLocale() || "").trim().toLowerCase();
      if (loc) return loc;
    }
    if (i18n && typeof i18n.locale === "string" && i18n.locale.trim()) {
      return i18n.locale.trim().toLowerCase();
    }
    return "vi";
  }

  function getBatchDialogViewComponent() {
    return presentation.getView("BatchDialogView", DefaultBatchDialogView);
  }

  function t(source, params) {
    const i18n = getI18n();
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params || {});
    }
    return formatTemplate(source, params);
  }

  // Register batch-only VI -> EN strings only if missing from injected i18n service.
  registerBatchI18n(getI18n());

  function updateStoreSync(partialOrFn) {
    return presentation.runSync(() => store.update(partialOrFn));
  }

  function getExistingVoiceNameKeys(rows = store.getSnapshot().rows) {
    const keys = new Set();
    if (runtime.host && typeof runtime.host.getCatalogVoices === "function") {
      const voices = runtime.host.getCatalogVoices("omnivoice");
      if (Array.isArray(voices)) {
        for (const v of voices) {
          if (v && v.label) keys.add(voiceNameKey(v.label));
        }
      }
    }
    for (const row of rows) {
      if (row.saveState === "saved") {
        const label = (row.savedVoice && row.savedVoice.label) || row.name;
        if (label) keys.add(voiceNameKey(label));
      }
    }
    return keys;
  }

  function revalidateCurrentRows(rows = store.getSnapshot().rows) {
    return revalidateRows(rows, getExistingVoiceNameKeys(rows));
  }

  function notifyHostBusyChange(busy) {
    if (!runtime.host) return;
    if (typeof runtime.host.onBusyChange === "function") {
      runtime.host.onBusyChange(busy);
    }
  }

  function resetInputValues() {
    if (runtime.viewRefs && runtime.viewRefs.filesInput) {
      try {
        runtime.viewRefs.filesInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
    }
    if (runtime.viewRefs && runtime.viewRefs.dirInput) {
      try {
        runtime.viewRefs.dirInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
    }
  }

  function appendParsedRows(newRows, { fromDir = false } = {}) {
    if (!newRows || newRows.length === 0) {
      if (fromDir) {
        updateStoreSync({ banner: { tone: "warning", kind: "empty_folder" } });
      }
      return;
    }
    updateStoreSync((prev) => {
      const combined = prev.rows.concat(newRows);
      return {
        rows: revalidateCurrentRows(combined),
        banner: null,
      };
    });
  }

  function handleRegisterRefs(refs) {
    runtime.viewRefs = refs || null;
  }

  function handleFilesPicked(picked) {
    if (store.getSnapshot().busy) return;
    if (picked && picked.length > 0) {
      appendParsedRows(parseFlatFiles(picked), { fromDir: false });
    }
  }

  function handleDirPicked(picked) {
    if (store.getSnapshot().busy) return;
    if (picked && picked.length > 0) {
      appendParsedRows(parseDirectoryFiles(picked), { fromDir: true });
    }
  }

  function handleClearList() {
    if (store.getSnapshot().busy) return;
    runtime.focusedVoiceSelectOnClose = false;
    resetInputValues();
    updateStoreSync({
      rows: [],
      busy: false,
      progress: { current: 0, total: 0, activeName: "" },
      banner: null,
    });
    if (runtime.host && typeof runtime.host.safeFocus === "function" && runtime.viewRefs && runtime.viewRefs.pickFilesBtn) {
      runtime.host.safeFocus(runtime.viewRefs.pickFilesBtn);
    }
  }

  function handleToggleIncluded(rowId, checked) {
    if (store.getSnapshot().busy) return;
    updateStoreSync((prev) => {
      let touched = false;
      const nextRows = prev.rows.map((r) => {
        if (r.id !== rowId || r.saveState === "saved") return r;
        touched = true;
        return Object.assign({}, r, { included: Boolean(checked) });
      });
      if (!touched) return null;
      return { rows: revalidateCurrentRows(nextRows) };
    });
  }

  function handleRenameRow(rowId, nextName) {
    if (store.getSnapshot().busy) return;
    updateStoreSync((prev) => {
      let touched = false;
      const nextRows = prev.rows.map((r) => {
        if (r.id !== rowId || r.saveState === "saved") return r;
        touched = true;
        const resetFailed = r.saveState === "failed" || r.saveState === "uncertain";
        return Object.assign({}, r, {
          name: nextName,
          serverError: resetFailed ? "" : r.serverError,
          saveState: resetFailed ? "pending" : r.saveState,
        });
      });
      if (!touched) return null;
      return { rows: revalidateCurrentRows(nextRows) };
    });
  }

  function handleToggleRowLanguage(rowId, langCode, checked) {
    if (store.getSnapshot().busy) return;
    const clean = String(langCode || "").trim().toLowerCase().replace(/_/g, "-");
    if (!CANONICAL_EDITION_LANGUAGES.includes(clean)) return;
    updateStoreSync((prev) => {
      let touched = false;
      const nextRows = prev.rows.map((r) => {
        if (r.id !== rowId || r.saveState === "saved") return r;
        touched = true;
        const current = new Set(normalizeCanonicalSupportedLanguages(r.supportedLanguages) || []);
        if (checked) {
          current.add(clean);
        } else {
          current.delete(clean);
        }
        const nextLangs = CANONICAL_EDITION_LANGUAGES.filter((code) => current.has(code));
        const resetFailed = r.saveState === "failed" || r.saveState === "uncertain";
        return Object.assign({}, r, {
          supportedLanguages: nextLangs,
          serverError: resetFailed ? "" : r.serverError,
          saveState: resetFailed ? "pending" : r.saveState,
        });
      });
      if (!touched) return null;
      return { rows: revalidateCurrentRows(nextRows) };
    });
  }

  function handleRemoveRow(rowId) {
    if (store.getSnapshot().busy) return;
    let remainingCount = 0;
    updateStoreSync((prev) => {
      const idx = prev.rows.findIndex((r) => r.id === rowId);
      if (idx < 0 || prev.rows[idx].saveState === "saved") return null;
      const nextRows = prev.rows.slice(0, idx).concat(prev.rows.slice(idx + 1));
      remainingCount = nextRows.length;
      return {
        rows: revalidateCurrentRows(nextRows),
        banner: nextRows.length === 0 ? null : prev.banner,
      };
    });
    if (
      remainingCount === 0 &&
      runtime.host &&
      typeof runtime.host.safeFocus === "function" &&
      runtime.viewRefs &&
      runtime.viewRefs.pickFilesBtn
    ) {
      runtime.host.safeFocus(runtime.viewRefs.pickFilesBtn);
    }
  }

  function handleCancelClick() {
    if (store.getSnapshot().busy) return;
    close({ restoreFocus: true });
  }

  function updateRowById(rowId, updater) {
    updateStoreSync((prev) => ({
      rows: prev.rows.map((r) => (r.id === rowId ? Object.assign({}, r, updater(r)) : r)),
    }));
  }

  async function handleBatchSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (store.getSnapshot().busy || runtime.disposed) return;

    const validatedRows = revalidateCurrentRows();
    updateStoreSync({ rows: validatedRows });

    const preCounts = computeSummaryCounts(validatedRows);
    if (isAllSavedComplete(preCounts)) {
      close({ restoreFocus: true });
      return;
    }

    const queue = validatedRows.filter((row) => row.eligible && row.saveState !== "saved");
    if (queue.length === 0) {
      updateStoreSync({ banner: { tone: "error", kind: "no_eligible" } });
      return;
    }

    const queuedIds = new Set(queue.map((row) => row.id));
    updateStoreSync((prev) => ({
      busy: true,
      banner: null,
      progress: { current: 0, total: queue.length, activeName: normalizeVoiceName(queue[0].name) },
      rows: prev.rows.map((row) => (
        queuedIds.has(row.id)
          ? Object.assign({}, row, { saveState: "queued", serverError: "" })
          : row
      )),
    }));
    notifyHostBusyChange(true);

    const createdVoices = [];
    let failedInRun = 0;
    let uncertainInRun = 0;
    let sawServerConflictOrUncertain = false;

    for (let i = 0; i < queue.length; i += 1) {
      if (runtime.disposed) return;
      const queuedRow = queue[i];
      const liveRow = store.getSnapshot().rows.find((r) => r.id === queuedRow.id) || queuedRow;
      const cleanName = normalizeVoiceName(liveRow.name);

      updateStoreSync((prev) => ({
        progress: { current: i, total: queue.length, activeName: cleanName },
        rows: prev.rows.map((r) => (
          r.id === liveRow.id ? Object.assign({}, r, { name: cleanName, saveState: "saving" }) : r
        )),
      }));

      const rowLanguages = normalizeCanonicalSupportedLanguages(liveRow.supportedLanguages) || [];
      const formData = new FormData();
      formData.append("name", cleanName);
      formData.append("supported_languages", JSON.stringify(rowLanguages));
      for (const item of liveRow.neutral) {
        formData.append("neutral", item.file, item.baseName);
      }
      for (const emo of OPTIONAL_EMOTIONS) {
        const list = liveRow.optional[emo] || [];
        if (list.length === 1) {
          formData.append(emo, list[0].file, list[0].baseName);
        }
      }

      try {
        const resp = await runtime.host.apiRequest("/api/tts/omnivoice/voices", {
          method: "POST",
          body: formData,
        });
        if (runtime.disposed) return;
        const respVoice = resp && resp.voice && typeof resp.voice === "object" ? resp.voice : null;
        const respId = (respVoice && respVoice.id ? String(respVoice.id) : "") || cleanName;
        const respLabel = (respVoice && respVoice.label ? String(respVoice.label) : "") || cleanName;
        const respLang = (respVoice && respVoice.language ? String(respVoice.language) : "") || "";
        const respLangs = normalizeReadSupportedLanguages(respVoice && respVoice.supported_languages) || rowLanguages;
        const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

        const savedVoice = {
          id: respId,
          label: respLabel,
          language: respLang,
          supported_languages: respLangs,
        };
        createdVoices.push(savedVoice);
        updateRowById(liveRow.id, () => ({
          saveState: "saved",
          savedVoice,
          serverError: "",
        }));

        if (respId && typeof runtime.host.invalidateOmniVoiceDetail === "function") {
          runtime.host.invalidateOmniVoiceDetail(respId);
        }
        if (typeof runtime.host.upsertVoiceInCatalog === "function") {
          runtime.host.upsertVoiceInCatalog(
            "omnivoice",
            savedVoice,
            respCount,
            { select: runtime.originCtx.origin === "settings" },
          );
        }
      } catch (err) {
        if (runtime.disposed) return;
        const status = err && Number.isInteger(err.status) ? err.status : 0;
        if (status >= 400) {
          failedInRun += 1;
          if (status === 409) {
            sawServerConflictOrUncertain = true;
          }
          updateRowById(liveRow.id, () => ({
            saveState: "failed",
            serverError: (err && err.message) ? String(err.message) : t("Không thể thêm giọng OmniVoice."),
          }));
        } else {
          uncertainInRun += 1;
          sawServerConflictOrUncertain = true;
          updateRowById(liveRow.id, () => ({
            saveState: "uncertain",
            serverError: (err && err.message) ? String(err.message) : "",
          }));
        }
      }

      updateStoreSync({
        progress: { current: i + 1, total: queue.length, activeName: cleanName },
      });
    }

    if (runtime.disposed) return;

    // Immediate catalog, library count & active project refresh.
    if (createdVoices.length > 0 || sawServerConflictOrUncertain) {
      if (typeof runtime.host.ensureVoiceCatalogLoaded === "function") {
        await runtime.host.ensureVoiceCatalogLoaded("omnivoice", { force: true }).catch(() => null);
      }
      if (runtime.disposed) return;
      if (typeof runtime.host.renderSettingsVoiceLibrary === "function") {
        runtime.host.renderSettingsVoiceLibrary();
      }
    }

    if (createdVoices.length > 0) {
      if (runtime.originCtx.origin === "settings" && typeof runtime.host.setSettingsOmniFeedback === "function") {
        runtime.host.setSettingsOmniFeedback(
          "Đã thêm xong {count} giọng vào thư viện OmniVoice.",
          { count: createdVoices.length },
          "success",
        );
      }
      if (typeof runtime.host.refreshActiveOmniProjectAfterMutation === "function") {
        const lastCreated = createdVoices[createdVoices.length - 1];
        const res = await runtime.host.refreshActiveOmniProjectAfterMutation(runtime.originCtx, lastCreated).catch(() => null);
        if (runtime.disposed) return;
        if (res && res.focusedVoiceSelect) {
          runtime.focusedVoiceSelectOnClose = true;
        }
      }
    }

    const postRows = revalidateCurrentRows();
    const postCounts = computeSummaryCounts(postRows);
    const problemCount = failedInRun + uncertainInRun;

    let nextBanner = null;
    if (createdVoices.length > 0 && problemCount === 0) {
      nextBanner = { tone: "success", kind: "all_saved", params: { saved: postCounts.saved } };
      if (typeof runtime.host.showToast === "function") {
        runtime.host.showToast(t("Đã thêm xong {count} giọng vào thư viện OmniVoice.", { count: createdVoices.length }), "success");
      }
    } else if (createdVoices.length > 0 && problemCount > 0) {
      nextBanner = {
        tone: "warning",
        kind: "partial_saved",
        params: { saved: createdVoices.length, failed: problemCount },
      };
      if (typeof runtime.host.showToast === "function") {
        runtime.host.showToast(
          t(
            "Đã thêm {saved} giọng; còn {failed} giọng gặp lỗi. Bạn có thể sửa tên hoặc bấm Thử lại để chỉ gửi các dòng lỗi.",
            { saved: createdVoices.length, failed: problemCount },
          ),
          "warning",
        );
      }
    } else if (problemCount > 0) {
      nextBanner = { tone: "error", kind: "all_failed", params: { failed: problemCount } };
    }

    updateStoreSync({
      busy: false,
      rows: postRows,
      banner: nextBanner,
    });

    notifyHostBusyChange(false);

    if (runtime.host && typeof runtime.host.safeFocus === "function" && runtime.viewRefs) {
      if (isAllSavedComplete(postCounts)) {
        runtime.host.safeFocus(runtime.viewRefs.submitBtn);
      } else {
        const firstProblemRow = runtime.viewRefs.reviewList && typeof runtime.viewRefs.reviewList.querySelector === "function"
          ? runtime.viewRefs.reviewList.querySelector(
              ".omni-batch-row.is-failed .omni-batch-row-name, .omni-batch-row.is-uncertain .omni-batch-row-name",
            )
          : null;
        runtime.host.safeFocus(firstProblemRow || runtime.viewRefs.submitBtn || runtime.viewRefs.cancelBtn);
      }
    }
  }

  function ensureDialogMounted() {
    if (runtime.dialogEl) return runtime.dialogEl;
    const subtreeId = "feature:batch";
    runtime.ownedSubtreeId = subtreeId;
    presentation.setSubtree(subtreeId, React.createElement(BatchFeature));
    return runtime.dialogEl;
  }

  function open({ origin = "settings", originCtx = null, opener = null } = {}) {
    if (runtime.disposed || !runtime.initialized || !runtime.host) return;
    if (store.getSnapshot().busy) return;
    if (typeof runtime.host.isOtherMutationBusy === "function" && runtime.host.isOtherMutationBusy()) return;

    const dialog = ensureDialogMounted();
    if (!dialog) return;

    runtime.originCtx = originCtx
      ? Object.assign({}, originCtx)
      : { origin: String(origin || "settings") };
    runtime.focusedVoiceSelectOnClose = false;
    resetInputValues();

    const doc = getDoc();
    const dirSupported = probeDirectorySupport(doc);

    updateStoreSync((prev) => ({
      open: true,
      sessionSeq: prev.sessionSeq + 1,
      rows: [],
      busy: false,
      progress: { current: 0, total: 0, activeName: "" },
      banner: null,
      dirSupported,
    }));

    // Ensure OmniVoice catalog is loaded in background (read-only) so existing-voice duplicate check is accurate.
    if (typeof runtime.host.ensureVoiceCatalogLoaded === "function") {
      runtime.host.ensureVoiceCatalogLoaded("omnivoice", { force: false, background: true })
        .then(() => {
          if (!runtime.disposed && runtime.dialogEl && runtime.dialogEl.open) {
            updateStoreSync((prev) => ({
              rows: revalidateCurrentRows(prev.rows),
            }));
          }
        })
        .catch(() => {});
    }

    runtime.host.openModalWithReturnFocus(dialog, {
      opener,
      initialFocus: runtime.viewRefs ? runtime.viewRefs.pickFilesBtn : null,
    });
  }

  function close({ restoreFocus = true } = {}) {
    const dialog = runtime.dialogEl;
    if (!dialog) return;
    const focusVoiceSelect = Boolean(restoreFocus && runtime.focusedVoiceSelectOnClose);
    runtime.originCtx = { origin: "settings" };
    runtime.focusedVoiceSelectOnClose = false;
    resetInputValues();

    updateStoreSync({
      open: false,
      rows: [],
      busy: false,
      progress: { current: 0, total: 0, activeName: "" },
      banner: null,
    });

    if (runtime.host && typeof runtime.host.closeModalAndRestoreFocus === "function") {
      runtime.host.closeModalAndRestoreFocus(dialog, { restoreFocus: restoreFocus && !focusVoiceSelect });
    } else if (dialog.open && typeof dialog.close === "function") {
      dialog.close();
    }
    if (focusVoiceSelect && runtime.host && typeof runtime.host.focusVoiceDialogSelect === "function") {
      runtime.host.focusVoiceDialogSelect();
    }
  }

  function rerenderLocalized() {
    if (runtime.disposed) return;
    if (!runtime.dialogEl || !runtime.dialogEl.open) return;
    updateStoreSync((prev) => ({
      rows: revalidateCurrentRows(prev.rows),
      localeTick: prev.localeTick + 1,
    }));
  }

  function isBusy() {
    return Boolean(store.getSnapshot().busy);
  }

  function isOpen() {
    return Boolean(runtime.dialogEl && runtime.dialogEl.open);
  }

  function init(hostAdapter) {
    runtime.disposed = false;
    runtime.host = hostAdapter;
    runtime.initialized = true;
    registerBatchI18n(getI18n());
  }

  function dispose() {
    if (runtime.disposed) return;
    runtime.disposed = true;
    const dialog = runtime.dialogEl;
    if (dialog && dialog.open && typeof dialog.close === "function") {
      dialog.close();
    }
    if (runtime.ownedSubtreeId) {
      presentation.removeSubtree(runtime.ownedSubtreeId);
      runtime.ownedSubtreeId = null;
    }
    runtime.dialogEl = null;
    runtime.viewRefs = null;
    runtime.host = null;
    runtime.initialized = false;
    runtime.focusedVoiceSelectOnClose = false;
    store.reset();
  }

  function BatchDialogContent() {
    const snap = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
    const BatchDialogViewComp = getBatchDialogViewComponent();

    useEffect(() => subscribeLocaleChanges(getI18n(), rerenderLocalized), []);

    if (!snap.open) return null;

    const counts = computeSummaryCounts(snap.rows);
    const defaultExamplesOpen =
      typeof globalThis !== "undefined" && typeof globalThis.matchMedia === "function"
        ? Boolean(globalThis.matchMedia("(min-width: 640px)").matches)
        : true;

    return (
      <BatchDialogViewComp
        key={snap.sessionSeq}
        busy={snap.busy}
        audioAccept={AUDIO_ACCEPT}
        dirSupported={snap.dirSupported}
        defaultExamplesOpen={defaultExamplesOpen}
        chrome={buildChromeViewModel(t)}
        summaryPills={buildSummaryPills(counts, t)}
        rows={snap.rows.map((row) => buildRowViewModel(row, snap.busy, t))}
        progress={buildProgressViewModel(snap.busy, snap.progress, t)}
        banner={buildBannerViewModel(snap.banner, t)}
        footer={buildFooterViewModel(counts, snap.busy, t)}
        t={t}
        locale={getLocale()}
        onFilesPicked={handleFilesPicked}
        onDirPicked={handleDirPicked}
        onClearList={handleClearList}
        onToggleIncluded={handleToggleIncluded}
        onRenameRow={handleRenameRow}
        onToggleRowLanguage={handleToggleRowLanguage}
        onRemoveRow={handleRemoveRow}
        onSubmit={handleBatchSubmit}
        onCancel={handleCancelClick}
        onRegisterRefs={handleRegisterRefs}
      />
    );
  }

  function BatchFeature() {
    const doc = getDoc();

    const handleDialogRef = useCallback((node) => {
      runtime.dialogEl = node || null;
    }, []);

    useLayoutEffect(() => {
      store.update({ dirSupported: probeDirectorySupport(doc) });
    }, [doc]);

    return (
      <dialog
        ref={handleDialogRef}
        id="omni-batch-voice-dialog"
        className="modal-dialog modal-omni-batch"
        aria-labelledby="omni-batch-title"
        aria-describedby="omni-batch-desc"
        onCancel={(event) => {
          if (event && typeof event.preventDefault === "function") event.preventDefault();
          if (store.getSnapshot().busy) return;
          close({ restoreFocus: true });
        }}
      >
        <BatchDialogContent />
      </dialog>
    );
  }

  return {
    init,
    open,
    close,
    isBusy,
    isOpen,
    rerenderLocalized,
    dispose,
    Component: BatchFeature,
    _internals: batchInternals,
  };
}
