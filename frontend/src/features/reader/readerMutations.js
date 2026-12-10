import { mutationSuccessMessage, patchReaderCardFromMutation } from "./sentenceHelpers.js";

export function updateCachedCard(pagesMap, spanId, updater) {
  for (const entry of pagesMap.values()) {
    if (!entry || !Array.isArray(entry.cards)) continue;
    for (let i = 0; i < entry.cards.length; i += 1) {
      if (entry.cards[i] && entry.cards[i].span_id === spanId) {
        entry.cards[i] = updater(entry.cards[i]);
        return entry.cards[i];
      }
    }
  }
  return null;
}

export function createReaderMutations({
  state,
  services,
  i18n,
  preview,
  getCallbacks,
  isDisposed,
  renderMountedWindow,
  reloadChapter,
}) {
  async function mutateCardSentence(card, action, explicitText = undefined) {
    const callbacks = getCallbacks();
    if (!callbacks.apiRequest || !state.projectId || !state.chapterId || !card || card.span_id === null || card.span_id === undefined) {
      return null;
    }
    if (state.savingSpanId !== null) return null;

    const spanId = card.span_id;
    const runNum = state.detail && Number.isInteger(state.detail.active_run_number) && state.detail.active_run_number > 0
      ? state.detail.active_run_number
      : 1;
    const body = {
      language: state.editionLanguage || (card && card.language) || "vi",
      action,
      expected_revision: (card && card.edit_revision) || state.readerRevision || "",
      expected_run_number: runNum,
    };
    if (state.chapter && Number.isInteger(state.chapter.volume_id) && state.chapter.volume_id > 0) {
      body.volume_id = state.chapter.volume_id;
    }
    if (action === "save") {
      const nextText = String(explicitText !== undefined ? explicitText : state.editingDraft).trim();
      if (!nextText) {
        state.cardErrors.set(spanId, i18n.t("Nội dung câu không được để trống."));
        renderMountedWindow({ preserveScroll: true, forceRebuild: true });
        return null;
      }
      body.text = nextText;
    }

    state.savingSpanId = spanId;
    state.cardErrors.delete(spanId);
    renderMountedWindow({ preserveScroll: true, forceRebuild: true });

    try {
      const resp = await callbacks.apiRequest(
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
      if (resp && typeof resp.reader_revision === "string" && resp.reader_revision) {
        state.readerRevision = resp.reader_revision;
      }
      updateCachedCard(state.pages, spanId, (prev) => patchReaderCardFromMutation(prev, resp, action, body.text));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      if (typeof callbacks.showToast === "function") {
        callbacks.showToast(mutationSuccessMessage(i18n.t, action), "success");
      }
      if (typeof callbacks.onSentenceMutated === "function") {
        callbacks.onSentenceMutated(resp);
      }
      return resp;
    } catch (err) {
      if (isDisposed()) return null;
      state.savingSpanId = null;
      if (err && err.code === "stale_revision" && state.chapter) {
        state.cardErrors.set(spanId, err.message || i18n.t("Nội dung chương vừa thay đổi. Đang đồng bộ lại trước khi lưu."));
        await reloadChapter({
          projectId: state.projectId,
          chapter: state.chapter,
          detail: state.detail,
          audioAvailable: state.audioAvailable,
          timingAvailable: state.timingAvailable,
          cues: Array.from(state.cuesBySpanId.values()),
          preserveScroll: true,
        });
        return null;
      }
      state.cardErrors.set(spanId, (err && err.message) || i18n.t("Không thể cập nhật câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return null;
    }
  }

  async function previewCardSentence(card, explicitText = undefined) {
    const callbacks = getCallbacks();
    if (!callbacks.apiRequest || !state.projectId || !state.chapterId || !card || card.span_id === null || card.span_id === undefined) {
      return;
    }
    const spanId = card.span_id;
    if (explicitText !== undefined && state.editingSpanId === spanId) {
      state.editingDraft = String(explicitText);
    }
    const textToHear = state.editingSpanId === spanId
      ? String(state.editingDraft || "").trim()
      : String(card.text || "").trim();

    state.cardErrors.delete(spanId);
    const runNum = state.detail && Number.isInteger(state.detail.active_run_number) && state.detail.active_run_number > 0
      ? state.detail.active_run_number
      : 1;
    await preview.togglePreview({
      apiRequest: callbacks.apiRequest,
      projectId: state.projectId,
      chapterId: state.chapterId,
      spanId,
      text: textToHear,
      language: state.editionLanguage || (card && card.language) || "vi",
      expectedRevision: (card && card.edit_revision) || state.readerRevision || "",
      expectedRunNumber: runNum,
      volumeId: state.chapter && Number.isInteger(state.chapter.volume_id) ? state.chapter.volume_id : null,
    });
  }

  const cardHandlers = {
    onPlay: (card) => {
      const callbacks = getCallbacks();
      if (typeof callbacks.onPlaySpan === "function") {
        callbacks.onPlaySpan(card.span_id, card.ordinal);
        return;
      }
      const playerSvc = services && (typeof services.player === "function" ? services.player() : services.player);
      if (playerSvc && typeof playerSvc.playSpan === "function") {
        playerSvc.playSpan(card.span_id, card.ordinal);
      }
    },
    onStartEdit: (card) => {
      const spanId = card.span_id;
      state.editingSpanId = spanId;
      state.editingDraft = card.text || "";
      state.cardErrors.delete(spanId);
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    },
    onDraftChange: (spanId, value) => {
      if (state.editingSpanId === spanId) {
        state.editingDraft = value;
      }
    },
    onSave: (card, text) => {
      mutateCardSentence(card, "save", text);
    },
    onCancelEdit: (spanId) => {
      state.editingSpanId = null;
      state.editingDraft = "";
      state.cardErrors.delete(spanId);
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    },
    onPreview: (card, draftText) => {
      previewCardSentence(card, draftText);
    },
    onKeep: (card) => {
      mutateCardSentence(card, "keep");
    },
    onAcceptGenerated: (card) => {
      mutateCardSentence(card, "generated");
    },
  };

  return {
    mutateCardSentence,
    previewCardSentence,
    cardHandlers,
  };
}
