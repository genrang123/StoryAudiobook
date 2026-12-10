export function isOriginalModeValue(mode) {
  const m = String(mode || "").trim().toLowerCase();
  return m === "original" || m === "read_original" || m === "source";
}

export function isSentenceNeedsReview(item, { checkTranslationStatus = false } = {}) {
  if (!item || typeof item !== "object") return false;
  return Boolean(
    item.needs_review ||
    item.manual_stale ||
    item.stale_manual ||
    item.review_required ||
    item.review_state === "needs_review" ||
    (checkTranslationStatus && item.translation_status === "needs_review") ||
    (item.edited && item.stale),
  );
}

export function isSentenceEdited(item) {
  if (!item || typeof item !== "object") return false;
  return Boolean(
    item.edited ||
    item.is_edited ||
    item.is_manual ||
    item.manual_edit ||
    item.source === "manual",
  );
}

export function getSentenceGeneratedCandidate(item) {
  if (!item || typeof item !== "object") return "";
  const raw = item.generated_text ?? item.candidate_text ?? item.new_text ?? "";
  return typeof raw === "string" ? raw.trim() : "";
}

export function patchReaderCardFromMutation(prev, resp, action, bodyText) {
  const updatedObj = (resp && (resp.card || resp.sentence || resp.row)) || null;
  const flatPatch = !updatedObj && resp && typeof resp === "object" ? resp : null;
  const next = Object.assign({}, prev, updatedObj || {});

  if (flatPatch) {
    if (typeof flatPatch.text === "string") next.text = flatPatch.text;
    if (typeof flatPatch.edited === "boolean") {
      next.edited = flatPatch.edited;
      next.is_manual = flatPatch.edited;
    }
    if (typeof flatPatch.stale === "boolean") {
      next.stale = flatPatch.stale;
      next.needs_review = Boolean(next.edited && flatPatch.stale);
      next.manual_stale = Boolean(next.edited && flatPatch.stale);
    }
    if (flatPatch.generated_text !== undefined) {
      next.generated_text = flatPatch.generated_text;
    }
    if (typeof flatPatch.edit_revision === "string" && flatPatch.edit_revision) {
      next.edit_revision = flatPatch.edit_revision;
    }
    if (typeof flatPatch.audio_stale === "boolean") {
      next.audio_stale = flatPatch.audio_stale;
    }
  }

  if (updatedObj && typeof updatedObj.translated_text === "string" && updatedObj.text === undefined) {
    next.text = updatedObj.translated_text;
  }

  if (action === "save" && !flatPatch && (!updatedObj || (updatedObj.text === undefined && updatedObj.translated_text === undefined))) {
    next.text = bodyText;
    next.edited = true;
    next.is_manual = true;
    next.stale = false;
    next.needs_review = false;
    next.manual_stale = false;
    next.audio_stale = true;
  } else if (action === "keep" && !flatPatch && (!updatedObj || updatedObj.needs_review === undefined)) {
    next.stale = false;
    next.needs_review = false;
    next.manual_stale = false;
    next.edited = true;
  } else if (action === "generated" && !flatPatch && (!updatedObj || updatedObj.needs_review === undefined)) {
    next.stale = false;
    next.needs_review = false;
    next.manual_stale = false;
    next.edited = false;
    next.is_manual = false;
    const cand = getSentenceGeneratedCandidate(prev);
    if (cand) next.text = cand;
    next.audio_stale = true;
  }

  return next;
}

export function patchTranslationRowFromMutation(prevRow, resp, action, bodyText) {
  const updatedRow = (resp && (resp.row || resp.sentence)) || null;
  const flatPatch = !updatedRow && resp && typeof resp === "object" ? resp : null;
  const patched = Object.assign({}, prevRow, updatedRow || {});

  if (flatPatch) {
    if (typeof flatPatch.text === "string") {
      patched.translated_text = flatPatch.text;
      patched.translation_status = flatPatch.stale ? "stale" : "translated";
    }
    if (typeof flatPatch.edited === "boolean") {
      patched.edited = flatPatch.edited;
      patched.is_manual = flatPatch.edited;
    }
    if (typeof flatPatch.stale === "boolean") {
      patched.stale = flatPatch.stale;
      patched.needs_review = Boolean(patched.edited && flatPatch.stale);
      patched.manual_stale = Boolean(patched.edited && flatPatch.stale);
    }
    if (flatPatch.generated_text !== undefined) {
      patched.generated_text = flatPatch.generated_text;
    }
    if (typeof flatPatch.edit_revision === "string" && flatPatch.edit_revision) {
      patched.edit_revision = flatPatch.edit_revision;
    }
    if (typeof flatPatch.audio_stale === "boolean") {
      patched.audio_stale = flatPatch.audio_stale;
    }
  }

  if (action === "save" && !flatPatch && (!updatedRow || updatedRow.translated_text === undefined)) {
    patched.translated_text = bodyText;
    patched.translation_status = "translated";
    patched.edited = true;
    patched.is_manual = true;
    patched.needs_review = false;
    patched.manual_stale = false;
    patched.stale = false;
    patched.audio_stale = true;
  } else if (action === "keep" && !flatPatch && (!updatedRow || updatedRow.needs_review === undefined)) {
    patched.needs_review = false;
    patched.manual_stale = false;
    patched.stale = false;
    patched.translation_status = "translated";
    patched.edited = true;
    if (!patched.translated_text && prevRow.manual_text) patched.translated_text = prevRow.manual_text;
  } else if (action === "generated" && !flatPatch && (!updatedRow || updatedRow.needs_review === undefined)) {
    patched.needs_review = false;
    patched.manual_stale = false;
    patched.stale = false;
    patched.edited = false;
    patched.is_manual = false;
    patched.translation_status = "translated";
    const candidate = getSentenceGeneratedCandidate(prevRow);
    if (candidate) patched.translated_text = candidate;
    patched.audio_stale = true;
  }

  if (updatedRow && typeof updatedRow.text === "string" && updatedRow.translated_text === undefined) {
    patched.translated_text = updatedRow.text;
  }

  return patched;
}

export function mutationSuccessMessage(t, action) {
  if (action === "keep") return t("Đã giữ bản sửa tay cho câu này.");
  if (action === "generated") return t("Đã áp dụng bản dịch mới cho câu này.");
  return t("Đã lưu câu đã sửa. Chương được đánh dấu Cần tạo lại audio.");
}

export function createSentencePreviewController({
  className,
  services = {},
  getAudioParent,
  onUpdate,
  onError,
  isStillActive = () => true,
  t,
}) {
  let previewSpanId = null;
  let previewStatus = "idle"; // "idle" | "loading" | "playing"
  let previewReqSeq = 0;
  let previewAbort = null;
  let previewAudioEl = null;
  let boundMainAudioEl = null;

  function resolveDoc() {
    if (services && typeof services === "object" && Object.prototype.hasOwnProperty.call(services, "document")) {
      return services.document || null;
    }
    if (services && services.window && services.window.document) {
      return services.window.document;
    }
    return typeof document !== "undefined" ? document : null;
  }

  function resolveMainAudioEl() {
    const playerSvc = services && (typeof services.player === "function" ? services.player() : services.player);
    if (playerSvc && typeof playerSvc.getAudioElement === "function") {
      const el = playerSvc.getAudioElement();
      if (el) return el;
    }
    const doc = resolveDoc();
    if (doc && typeof doc.getElementById === "function") {
      return doc.getElementById("audio-player");
    }
    return null;
  }

  function handleMainAudioPlay() {
    if (previewStatus !== "idle") {
      stop();
      if (typeof onUpdate === "function") onUpdate();
    }
  }

  function pauseMainAudio() {
    const mainAudio = resolveMainAudioEl();
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore pause errors.
      }
    }
  }

  function bindMainAudioGuard() {
    const mainAudio = resolveMainAudioEl();
    if (!mainAudio || mainAudio === boundMainAudioEl || typeof mainAudio.addEventListener !== "function") {
      return;
    }
    unbindMainAudioGuard();
    mainAudio.addEventListener("play", handleMainAudioPlay);
    boundMainAudioEl = mainAudio;
  }

  function unbindMainAudioGuard() {
    if (boundMainAudioEl && typeof boundMainAudioEl.removeEventListener === "function") {
      boundMainAudioEl.removeEventListener("play", handleMainAudioPlay);
    }
    boundMainAudioEl = null;
  }

  function ensureAudioElement() {
    if (previewAudioEl) return previewAudioEl;
    const doc = resolveDoc();
    if (!doc || typeof doc.createElement !== "function") return null;
    const audio = doc.createElement("audio");
    audio.className = className;
    audio.preload = "none";
    audio.hidden = true;
    previewAudioEl = audio;
    return audio;
  }

  function stop() {
    previewReqSeq += 1;
    if (previewAbort) {
      try {
        previewAbort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      previewAbort = null;
    }
    if (previewAudioEl) {
      previewAudioEl.onended = null;
      previewAudioEl.onerror = null;
      try {
        if (typeof previewAudioEl.pause === "function") previewAudioEl.pause();
        if (typeof previewAudioEl.removeAttribute === "function") {
          previewAudioEl.removeAttribute("src");
        } else {
          previewAudioEl.src = "";
        }
        if (typeof previewAudioEl.load === "function") previewAudioEl.load();
      } catch (_err) {
        // Ignore reset errors.
      }
    }
    previewSpanId = null;
    previewStatus = "idle";
  }

  async function togglePreview({
    apiRequest,
    projectId,
    chapterId,
    spanId,
    text,
    language,
    expectedRevision,
    expectedRunNumber,
    volumeId,
  }) {
    if (previewSpanId === spanId && previewStatus !== "idle") {
      stop();
      if (typeof onUpdate === "function") onUpdate();
      return;
    }

    const trimmed = String(text || "").trim();
    if (!trimmed) {
      if (typeof onError === "function") onError(spanId, t("Chưa có nội dung để nghe thử câu này."));
      return;
    }

    stop();
    const reqSeq = ++previewReqSeq;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    previewAbort = ctrl;
    previewSpanId = spanId;
    previewStatus = "loading";
    if (typeof onUpdate === "function") onUpdate();

    const body = {
      language: language || "vi",
      text: trimmed,
      expected_revision: expectedRevision || "",
      expected_run_number: Number.isInteger(expectedRunNumber) && expectedRunNumber > 0 ? expectedRunNumber : 1,
    };
    if (Number.isInteger(volumeId) && volumeId > 0) {
      body.volume_id = volumeId;
    }

    let payload = null;
    try {
      payload = await apiRequest(
        `/api/projects/${encodeURIComponent(projectId)}/chapters/${chapterId}/sentences/${encodeURIComponent(String(spanId))}/preview`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: ctrl ? ctrl.signal : undefined,
        },
      );
    } catch (err) {
      if (reqSeq !== previewReqSeq) return;
      previewAbort = null;
      if (err && err.name === "AbortError") return;
      previewSpanId = null;
      previewStatus = "idle";
      if (typeof onError === "function") {
        onError(spanId, (err && err.message) || t("Không thể tạo âm thanh nghe thử cho câu này."));
      }
      return;
    }

    if (reqSeq !== previewReqSeq || !isStillActive()) return;
    previewAbort = null;

    const audioUrl = payload && typeof payload.audio_url === "string"
      ? payload.audio_url
      : (payload && typeof payload.url === "string" ? payload.url : "");
    if (!audioUrl || !audioUrl.startsWith("/api/")) {
      previewSpanId = null;
      previewStatus = "idle";
      if (typeof onError === "function") {
        onError(spanId, t("Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ."));
      }
      return;
    }

    const audio = ensureAudioElement();
    if (!audio) {
      previewSpanId = null;
      previewStatus = "idle";
      if (typeof onError === "function") {
        onError(spanId, t("Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ."));
      }
      return;
    }

    const parent = typeof getAudioParent === "function" ? getAudioParent() : null;
    if (parent && audio.parentNode !== parent && typeof parent.appendChild === "function") {
      parent.appendChild(audio);
    }

    pauseMainAudio();
    bindMainAudioGuard();

    audio.onended = () => {
      if (reqSeq !== previewReqSeq) return;
      previewSpanId = null;
      previewStatus = "idle";
      if (typeof onUpdate === "function") onUpdate();
    };
    audio.onerror = () => {
      if (reqSeq !== previewReqSeq) return;
      previewSpanId = null;
      previewStatus = "idle";
      if (typeof onError === "function") {
        onError(spanId, t("Không phát được âm thanh nghe thử của câu này."));
      }
    };

    audio.src = audioUrl;
    previewStatus = "playing";
    if (typeof onUpdate === "function") onUpdate();

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (reqSeq !== previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      stop();
      if (typeof onError === "function") {
        onError(spanId, t("Trình duyệt không thể phát âm thanh nghe thử câu này."));
      }
    }
  }

  function dispose() {
    stop();
    unbindMainAudioGuard();
    if (previewAudioEl && previewAudioEl.parentNode && typeof previewAudioEl.parentNode.removeChild === "function") {
      try {
        previewAudioEl.parentNode.removeChild(previewAudioEl);
      } catch (_err) {
        // Ignore removal errors.
      }
    }
    previewAudioEl = null;
  }

  return {
    getState: () => ({ previewSpanId, previewStatus }),
    togglePreview,
    stop,
    dispose,
  };
}
