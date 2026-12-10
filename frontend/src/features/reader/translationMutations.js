import { mutationSuccessMessage, patchTranslationRowFromMutation } from "./sentenceHelpers.js";
import { resolveRowTargetText } from "./translationStore.js";

export function createTranslationMutations({
  state,
  i18n,
  preview,
  isDisposed,
  rerenderCurrentPayload,
  fetchPage,
}) {
  async function mutateSentence(row, action, explicitText = undefined) {
    if (!state.active || !state.projectId || !state.chapterId || !row || row.span_id === null || row.span_id === undefined) {
      return null;
    }
    if (typeof state.apiRequest !== "function" || state.savingSpanId !== null) return null;

    const spanId = row.span_id;
    const targetLang = state.editionLanguage || (state.lastPayload && state.lastPayload.target_language) || "vi";
    const body = {
      language: targetLang,
      action,
      expected_revision: (row && row.edit_revision) || state.readerRevision || "",
      expected_run_number: Number.isInteger(state.runNumber) && state.runNumber > 0 ? state.runNumber : 1,
    };
    if (Number.isInteger(state.chapterVolumeId) && state.chapterVolumeId > 0) {
      body.volume_id = state.chapterVolumeId;
    }
    if (action === "save") {
      const nextText = String(explicitText !== undefined ? explicitText : state.editingDraft).trim();
      if (!nextText) {
        state.rowErrors.set(spanId, i18n.t("Nội dung câu không được để trống."));
        rerenderCurrentPayload();
        return null;
      }
      body.text = nextText;
    }

    state.savingSpanId = spanId;
    state.rowErrors.delete(spanId);
    rerenderCurrentPayload();

    try {
      const resp = await state.apiRequest(
        `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/sentences/${encodeURIComponent(String(spanId))}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      if (isDisposed()) return null;
      state.savingSpanId = null;
      if (state.editingSpanId === spanId) {
        state.editingSpanId = null;
        state.editingDraft = "";
      }
      if (resp && typeof resp.compare_revision === "string" && resp.compare_revision) {
        state.readerRevision = resp.compare_revision;
      } else if (resp && typeof resp.reader_revision === "string" && resp.reader_revision) {
        state.readerRevision = resp.reader_revision;
      }
      if (state.lastPayload && Array.isArray(state.lastPayload.rows)) {
        const idx = state.lastPayload.rows.findIndex((r) => r && r.span_id === spanId);
        if (idx >= 0) {
          state.lastPayload.rows[idx] = patchTranslationRowFromMutation(
            state.lastPayload.rows[idx],
            resp,
            action,
            body.text,
          );
        }
        if (resp && Number.isInteger(resp.translated_count)) {
          state.lastPayload.translated_count = resp.translated_count;
        }
        if (resp && Number.isInteger(resp.stale_count)) {
          state.lastPayload.stale_count = resp.stale_count;
        }
      }
      rerenderCurrentPayload();
      if (typeof state.showToast === "function") {
        state.showToast(mutationSuccessMessage(i18n.t, action), "success");
      }
      if (typeof state.onSentenceMutated === "function") {
        state.onSentenceMutated(resp);
      }
      return resp;
    } catch (err) {
      if (isDisposed()) return null;
      state.savingSpanId = null;
      if (err && (err.code === "stale_revision" || err.code === "stale_run" || err.code === "stale_language")) {
        state.rowErrors.set(
          spanId,
          err.message || i18n.t("Nội dung chương vừa thay đổi. Đang đồng bộ lại trước khi lưu."),
        );
        if (err.code === "stale_revision") {
          fetchPage(state.currentPage, { useRevision: false, clearBeforeLoad: false });
        } else {
          rerenderCurrentPayload();
        }
        return null;
      }
      state.rowErrors.set(
        spanId,
        (err && err.message) || i18n.t("Không thể cập nhật câu này."),
      );
      rerenderCurrentPayload();
      return null;
    }
  }

  async function previewSentence(row, data, explicitText = undefined) {
    if (!state.active || !state.projectId || !state.chapterId || !row || row.span_id === null || row.span_id === undefined) {
      return;
    }
    if (typeof state.apiRequest !== "function") return;
    const spanId = row.span_id;
    if (explicitText !== undefined && state.editingSpanId === spanId) {
      state.editingDraft = String(explicitText);
    }
    const textToHear = state.editingSpanId === spanId
      ? String(state.editingDraft || "").trim()
      : resolveRowTargetText(row, data, state.editionMode).trim();

    state.rowErrors.delete(spanId);
    const targetLang = state.editionLanguage || (data && data.target_language) || "vi";
    await preview.togglePreview({
      apiRequest: state.apiRequest,
      projectId: state.projectId,
      chapterId: state.chapterId,
      spanId,
      text: textToHear,
      language: targetLang,
      expectedRevision: (row && row.edit_revision) || state.readerRevision || "",
      expectedRunNumber: Number.isInteger(state.runNumber) && state.runNumber > 0 ? state.runNumber : 1,
      volumeId: Number.isInteger(state.chapterVolumeId) ? state.chapterVolumeId : null,
    });
  }

  const compareHandlers = {
    onStartEdit: (row, targetText) => {
      if (!row || row.span_id === null || row.span_id === undefined) return;
      state.editingSpanId = row.span_id;
      state.editingDraft = targetText;
      state.rowErrors.delete(row.span_id);
      rerenderCurrentPayload();
    },
    onDraftChange: (spanId, value) => {
      if (state.editingSpanId === spanId) {
        state.editingDraft = value;
      }
    },
    onSave: (row, text) => {
      mutateSentence(row, "save", text);
    },
    onCancelEdit: (spanId) => {
      state.editingSpanId = null;
      state.editingDraft = "";
      state.rowErrors.delete(spanId);
      rerenderCurrentPayload();
    },
    onPreview: (row, draftText) => {
      previewSentence(row, state.lastPayload, draftText);
    },
    onKeep: (row) => {
      mutateSentence(row, "keep");
    },
    onAcceptGenerated: (row) => {
      mutateSentence(row, "generated");
    },
    onPrevPage: () => {
      if (state.currentPage > 0) {
        fetchPage(state.currentPage - 1, { useRevision: true, scrollToTop: true });
      }
    },
    onNextPage: () => {
      if (state.currentPage + 1 < state.totalPages) {
        fetchPage(state.currentPage + 1, { useRevision: true, scrollToTop: true });
      }
    },
  };

  return {
    mutateSentence,
    previewSentence,
    compareHandlers,
  };
}
