import { OMNI_MAX_NEUTRAL_SAMPLES, OMNI_OPTIONAL_EMOTIONS } from "../studio/constants.js";
import {
  CANONICAL_EDITION_LANGUAGES,
  formatVoiceLanguageTagBadges,
  getEditableOmniLanguageTags,
  normalizeCanonicalSupportedLanguages,
  normalizeReadSupportedLanguages,
  voiceSupportsLanguage,
} from "../../i18n/languages.js";
import { EMPTY_FEEDBACK, createFeedbackDescriptor } from "../settings/presentation/feedback.js";
import {
  patchOmniAddVoiceDialogModel,
  patchOmniDeleteVoiceDialogModel,
  patchOmniDetailModel,
} from "../settings/presentation/updaters.js";

export function createOmniVoicesModule(ctx) {
  const { services, state, els, actions, core, notify } = ctx;

  function hasFetchApi() {
    if (services && typeof services.fetch === "function") return true;
    const win = core.getWin();
    if (win && typeof win.fetch === "function") return true;
    return typeof fetch === "function";
  }

  function normalizeOmniVoiceDetail(raw) {
    if (!raw || typeof raw !== "object") return null;
    const id = String(raw.id || "").trim();
    if (!id) return null;
    const label = String(raw.label || "").trim() || id;
    const language = String(raw.language || "").trim();
    const supportedLanguages = normalizeReadSupportedLanguages(raw.supported_languages);
    const revision = raw.revision !== undefined && raw.revision !== null ? String(raw.revision) : "";
    const rawSamples = raw.samples && typeof raw.samples === "object" ? raw.samples : {};
    const toCount = (val) => {
      const n = Number(val);
      return Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
    };
    const samples = {
      neutral: toCount(rawSamples.neutral),
      happy: toCount(rawSamples.happy),
      sad: toCount(rawSamples.sad),
      angry: toCount(rawSamples.angry),
    };
    const rawPrimary = Number(raw.primary_neutral);
    const primaryNeutral = Number.isInteger(rawPrimary) && rawPrimary >= 1 && rawPrimary <= Math.max(1, samples.neutral)
      ? rawPrimary
      : 1;
    return {
      id,
      label,
      language,
      supportedLanguages,
      revision,
      samples,
      primaryNeutral,
      editable: raw.editable !== false,
      deletable: raw.deletable !== false,
    };
  }

  function getOmniVoiceDetailEntry(voiceId) {
    const id = String(voiceId || "").trim();
    if (!id) return null;
    if (!state.omniVoiceDetails[id]) {
      state.omniVoiceDetails[id] = {
        id,
        status: "idle",
        detail: null,
        error: "",
        statusCode: 0,
        seq: 0,
      };
    }
    return state.omniVoiceDetails[id];
  }

  function invalidateOmniVoiceDetail(voiceId = null) {
    if (voiceId) {
      const id = String(voiceId).trim();
      if (state.omniVoiceDetails[id]) {
        state.omniVoiceDetails[id].seq += 1;
        delete state.omniVoiceDetails[id];
      }
      if (state.omniVoiceDetailInFlight[id]) {
        delete state.omniVoiceDetailInFlight[id];
      }
      return;
    }
    for (const id of Object.keys(state.omniVoiceDetails)) {
      if (state.omniVoiceDetails[id]) state.omniVoiceDetails[id].seq += 1;
    }
    state.omniVoiceDetails = {};
    state.omniVoiceDetailInFlight = {};
  }

  function setOmniVoiceDetailReady(rawDetail) {
    const detail = normalizeOmniVoiceDetail(rawDetail);
    if (!detail) return null;
    const entry = getOmniVoiceDetailEntry(detail.id);
    entry.seq += 1;
    entry.status = "ready";
    entry.detail = detail;
    entry.error = "";
    entry.statusCode = 200;
    if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
      renderSettingsOmniVoiceDetail();
    }
    return detail;
  }

  function ensureOmniVoiceDetailLoaded(voiceId, { force = false } = {}) {
    const id = String(voiceId || "").trim();
    if (state.disposed || !id || !hasFetchApi()) return Promise.resolve(null);
    const entry = getOmniVoiceDetailEntry(id);
    if (!force && entry.status === "ready" && entry.detail) {
      return Promise.resolve(entry.detail);
    }
    if (!force && state.omniVoiceDetailInFlight[id]) {
      return state.omniVoiceDetailInFlight[id];
    }

    const reqSeq = ++entry.seq;
    if (entry.status !== "ready" || force) {
      entry.status = "loading";
      entry.error = "";
      entry.statusCode = 0;
      if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
        renderSettingsOmniVoiceDetail();
      }
    }

    const promise = actions.apiRequest(`/api/tts/omnivoice/voices/${encodeURIComponent(id)}`)
      .then((payload) => {
        if (state.disposed) return null;
        const cur = state.omniVoiceDetails[id];
        if (!cur || cur !== entry || reqSeq !== entry.seq) return null;
        const raw = payload && payload.voice && typeof payload.voice === "object" ? payload.voice : payload;
        const detail = normalizeOmniVoiceDetail(raw);
        if (!detail) {
          entry.status = "error";
          entry.error = "";
          entry.statusCode = 0;
          if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
            renderSettingsOmniVoiceDetail();
          }
          return null;
        }
        entry.status = "ready";
        entry.detail = detail;
        entry.error = "";
        entry.statusCode = 200;

        const catalogEntry = actions.getVoiceCatalogEntry("omnivoice");
        const existingRow = Array.isArray(catalogEntry.voices)
          ? catalogEntry.voices.find((v) => v && v.id === detail.id)
          : null;
        const existingHasArr = Boolean(existingRow && Array.isArray(existingRow.supported_languages));
        const detailHasArr = Array.isArray(detail.supportedLanguages);
        const existingTagsSig = existingHasArr ? existingRow.supported_languages.join(",") : "";
        const detailTagsSig = detailHasArr ? detail.supportedLanguages.join(",") : "";
        if (
          existingRow &&
          (existingRow.label !== detail.label ||
            (detail.language && existingRow.language !== detail.language) ||
            (detailHasArr && (!existingHasArr || existingTagsSig !== detailTagsSig)))
        ) {
          existingRow.label = detail.label;
          if (detail.language) existingRow.language = detail.language;
          if (Array.isArray(detail.supportedLanguages)) {
            existingRow.supported_languages = detail.supportedLanguages.slice();
          }
          if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
            actions.renderSettingsVoiceLibrary();
          }
        } else if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
          renderSettingsOmniVoiceDetail();
        }
        return detail;
      })
      .catch((err) => {
        if (state.disposed) return null;
        const cur = state.omniVoiceDetails[id];
        if (!cur || cur !== entry || reqSeq !== entry.seq) return null;
        entry.status = "error";
        entry.error = (err && err.message) ? String(err.message) : "";
        entry.statusCode = (err && Number.isInteger(err.status)) ? err.status : 0;
        if (actions.isSettingsPageVisible() && actions.getSettingsDraftTtsEngine() === "omnivoice") {
          renderSettingsOmniVoiceDetail();
        }
        return null;
      })
      .finally(() => {
        if (state.omniVoiceDetailInFlight[id] === promise) {
          delete state.omniVoiceDetailInFlight[id];
        }
      });

    state.omniVoiceDetailInFlight[id] = promise;
    return promise;
  }

  function refreshConflictingOmniVoice(voiceId, error) {
    if (error?.code !== "stale_revision" && error?.status !== 404) return null;
    invalidateOmniVoiceDetail(voiceId);
    actions.ensureVoiceCatalogLoaded("omnivoice", { force: true, background: true });
    return error.code === "stale_revision" ? ensureOmniVoiceDetailLoaded(voiceId) : null;
  }

  function formatOmniSamplesSummaryText(samples) {
    if (!samples || typeof samples !== "object") return "";
    const parts = [];
    for (const item of ctx.labels.OMNI_VOICE_EMOTIONS) {
      const count = Number(samples[item.key] || 0);
      if (count > 0) {
        parts.push(core.t("{emotion}: {count} mẫu", { emotion: item.label, count }));
      } else if (item.key === "neutral") {
        parts.push(core.t("{emotion}: Chưa có", { emotion: item.label }));
      }
    }
    return parts.join(" · ");
  }

  function renderSettingsOmniVoiceDetail() {
    const engine = actions.getSettingsDraftTtsEngine();
    const entry = actions.getVoiceCatalogEntry(engine);
    const selectedVoice = engine === "omnivoice" && entry.status === "ready"
      ? actions.getSelectedSettingsVoice("omnivoice")
      : null;

    if (!selectedVoice) {
      patchOmniDetailModel(ctx.settingsPresentation, {
        visible: false,
        voiceId: "",
        stateVisible: false,
        samplesVisible: false,
        noteVisible: false,
      });
      return;
    }

    const detailEntry = getOmniVoiceDetailEntry(selectedVoice.id);
    const detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    const displayLabel = (detail && detail.label) || selectedVoice.label || selectedVoice.id;
    const tagSource = detail
      ? { language: detail.language, supported_languages: detail.supportedLanguages }
      : selectedVoice;
    const langTags = formatVoiceLanguageTagBadges(tagSource, { t: core.t, locale: core.uiLocale() });
    const displayLang = langTags.map((item) => item.label).join(", ");
    const displayLangTitle = langTags.map((item) => `${item.label} (${item.code})`).join(", ");

    const mutationsBusy = Boolean(state.settingsBusy || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || actions.isOmniBatchBusy());
    const hasRevision = Boolean(detail && detail.revision);
    const canEdit = Boolean(detail && hasRevision && detail.editable !== false && !mutationsBusy);
    const canDelete = Boolean(detail && hasRevision && detail.deletable !== false && !mutationsBusy);

    if (
      detailEntry &&
      detailEntry.status === "idle" &&
      !actions.isOmniBatchBusy() &&
      actions.isSettingsPageVisible() &&
      state.settingsTab === "tts"
    ) {
      ensureOmniVoiceDetailLoaded(selectedVoice.id).catch(() => {});
    }

    const status = detailEntry ? detailEntry.status : "idle";
    let stateVisible = false;
    let stateClassName = "settings-omni-detail-state";
    let stateMode = "text";
    let stateMessage = "";
    if (status === "loading" || status === "idle") {
      stateVisible = true;
      stateMessage = core.t("Đang tải chi tiết giọng mẫu…");
    } else if (status === "error") {
      stateVisible = true;
      stateClassName = "settings-omni-detail-state is-error";
      stateMode = "error";
      stateMessage = detailEntry.error || core.t("Không tải được chi tiết giọng mẫu.");
    } else if (detail && (!hasRevision || detail.editable === false)) {
      stateVisible = true;
      stateMessage = core.t("Giọng mẫu này chỉ hỗ trợ nghe thử và chưa thể chỉnh sửa hoặc xóa từ giao diện.");
    }

    let samplesVisible = false;
    let chips = [];
    let noteVisible = false;
    let noteText = "";
    if (status === "ready" && detail) {
      samplesVisible = true;
      chips = ctx.labels.OMNI_VOICE_EMOTIONS.map((item) => {
        const count = Number((detail.samples && detail.samples[item.key]) || 0);
        return {
          emotion: item.key,
          count,
          text: count > 0
            ? core.t("{emotion}: {count} mẫu", { emotion: item.label, count })
            : core.t("{emotion}: Chưa có", { emotion: item.label }),
        };
      });
      const missingOptional = OMNI_OPTIONAL_EMOTIONS.some(
        (emo) => Number((detail.samples && detail.samples[emo]) || 0) <= 0,
      );
      noteVisible = true;
      noteText = missingOptional
        ? core.t("Mẫu Trung tính đầu tiên là giọng chính; cảm xúc chưa có mẫu sẽ dùng Trung tính.")
        : core.t("Mẫu Trung tính đầu tiên là giọng chính khi đọc.");
    }

    patchOmniDetailModel(ctx.settingsPresentation, {
      visible: true,
      voiceId: selectedVoice.id,
      heading: displayLabel,
      lang: displayLang,
      langTags: Object.freeze(langTags),
      langTitle: displayLangTitle,
      langHidden: langTags.length === 0,
      canEdit,
      canDelete,
      editLabel: core.t("Sửa giọng"),
      editAriaLabel: core.t("Sửa giọng {name}", { name: displayLabel }),
      deleteLabel: core.t("Xóa giọng"),
      deleteAriaLabel: core.t("Xóa giọng {name}", { name: displayLabel }),
      stateVisible,
      stateClassName,
      stateMode,
      stateMessage,
      retryLabel: core.t("Thử nạp lại"),
      samplesVisible,
      chips: Object.freeze(chips),
      noteVisible,
      noteText,
    });
  }

  function isSupportedOmniAudioFile(file) {
    return Boolean(file && typeof file.name === "string" && /\.(wav|mp3|m4a|flac|ogg)$/i.test(file.name.trim()));
  }

  function formatOmniFileSize(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n < 1024) return `${core.uiNumber(n)} B`;
    if (n < 1024 * 1024) return `${core.uiNumber(Math.max(1, Math.round(n / 1024)))} KB`;
    return `${core.uiNumber(n / (1024 * 1024), { minimumFractionDigits: 1, maximumFractionDigits: 2 })} MB`;
  }

  function getOmniEmotionLabel(emotionKey) {
    const found = ctx.labels.OMNI_VOICE_EMOTIONS.find((item) => item.key === emotionKey);
    return found ? found.label : emotionKey;
  }

  function getOmniInputFiles(emotionKey) {
    const input = els.omniVoiceFiles ? els.omniVoiceFiles[emotionKey] : null;
    if (!input || !input.files || !input.files.length) return [];
    const list = [];
    for (let i = 0; i < input.files.length; i += 1) {
      if (input.files[i]) list.push(input.files[i]);
    }
    return list;
  }

  function isOmniEditMode() {
    return state.omniAddVoiceMode === "edit" && Boolean(state.omniAddVoiceEditTarget && state.omniAddVoiceEditTarget.detail);
  }

  function getOmniEditDetail() {
    return isOmniEditMode() ? state.omniAddVoiceEditTarget.detail : null;
  }

  function clearOmniFileInput(emotionKey) {
    const input = els.omniVoiceFiles ? els.omniVoiceFiles[emotionKey] : null;
    if (input) {
      try {
        input.value = "";
      } catch (_err) {
        // Ignore read-only file input stubs.
      }
    }
  }

  function updateOmniPrimaryNeutralControls({ forceValue = null } = {}) {
    const detail = getOmniEditDetail();
    const existingNeutralCount = detail && detail.samples ? Number(detail.samples.neutral || 0) : 0;
    if (!detail || existingNeutralCount <= 1) {
      patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
        primaryNeutralHidden: true,
        primaryNeutralDisabled: true,
        primaryNeutralOptions: Object.freeze([]),
        primaryNeutralValue: "",
        primaryNeutralSyncSeq: prev.primaryNeutralSyncSeq + 1,
        primaryNeutralHintHidden: true,
        primaryNeutralHint: "",
      }));
      return;
    }

    const sel = els.omniVoicePrimaryNeutral;
    const prevValue = forceValue !== null ? forceValue : (sel ? sel.value : "");
    const fallbackValue = String(detail.primaryNeutral || 1);
    const chosenValue = prevValue && Number(prevValue) >= 1 && Number(prevValue) <= existingNeutralCount
      ? String(prevValue)
      : fallbackValue;

    const options = [];
    for (let idx = 1; idx <= existingNeutralCount; idx += 1) {
      options.push({
        value: String(idx),
        label: idx === (detail.primaryNeutral || 1)
          ? core.t("Mẫu Trung tính #{index} (mẫu chính hiện tại)", { index: idx })
          : core.t("Mẫu Trung tính #{index}", { index: idx }),
      });
    }

    const replacingNeutrals = getOmniInputFiles("neutral").length > 0;
    const hintText = replacingNeutrals
      ? core.t("Tệp Trung tính mới đầu tiên sẽ làm mẫu chính.")
      : core.t("Chọn mẫu chính trong {count} mẫu hiện có khi không tải tệp mới.", {
          count: existingNeutralCount,
        });

    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      primaryNeutralHidden: false,
      primaryNeutralDisabled: Boolean(state.omniAddVoiceBusy || replacingNeutrals),
      primaryNeutralOptions: Object.freeze(options),
      primaryNeutralValue: chosenValue,
      primaryNeutralSyncSeq: prev.primaryNeutralSyncSeq + 1,
      primaryNeutralHintHidden: false,
      primaryNeutralHint: hintText,
    }));
  }

  function updateOmniExistingSection() {
    const editMode = isOmniEditMode();
    const detail = getOmniEditDetail();

    const neutralCount = editMode && detail ? Number((detail.samples && detail.samples.neutral) || 0) : 0;
    const existingNeutralHidden = !(editMode && detail);
    const existingNeutralText = editMode && detail
      ? core.t(
          "Hiện có {count} mẫu. Chọn tệp mới (1–8 tệp) sẽ thay các mẫu Trung tính hiện có.",
          { count: Math.max(1, neutralCount) },
        )
      : "";

    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => {
      const nextRows = { ...prev.optionalRows };
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const prevRow = prev.optionalRows[emo];
        if (!editMode || !detail) {
          nextRows[emo] = Object.freeze({
            ...prevRow,
            existingRowHidden: true,
            existingText: "",
            removeWrapHidden: true,
            removeChecked: false,
            removeSyncSeq: prevRow.removeSyncSeq + 1,
          });
          continue;
        }
        const existingCount = Number((detail.samples && detail.samples[emo]) || 0);
        const shouldUncheck = existingCount <= 0;
        nextRows[emo] = Object.freeze({
          ...prevRow,
          existingRowHidden: false,
          existingText: existingCount > 0
            ? core.t("Hiện có {count} mẫu", { count: existingCount })
            : core.t("Chưa có mẫu (dùng Trung tính)"),
          removeWrapHidden: existingCount <= 0,
          ...(shouldUncheck ? { removeChecked: false, removeSyncSeq: prevRow.removeSyncSeq + 1 } : {}),
        });
      }
      return {
        existingNeutralHidden,
        existingNeutralText,
        optionalRows: Object.freeze(nextRows),
      };
    });

    updateOmniPrimaryNeutralControls();
  }

  function computeOmniFileStatusEntry(emotionKey) {
    const files = getOmniInputFiles(emotionKey);
    const editMode = isOmniEditMode();
    const detail = getOmniEditDetail();

    const clearHidden = files.length === 0;
    const clearDisabled = Boolean(state.omniAddVoiceBusy);
    const clearLabel = core.t("Bỏ chọn");
    const clearAriaLabel = core.t("Bỏ chọn tệp {emotion}", { emotion: getOmniEmotionLabel(emotionKey) });

    let text = core.t("Chưa chọn tệp âm thanh");
    let className = "omni-file-status";

    if (files.length === 0) {
      if (editMode && detail) {
        const removeCheck = els.omniVoiceRemoveChecks ? els.omniVoiceRemoveChecks[emotionKey] : null;
        const existingCount = Number((detail.samples && detail.samples[emotionKey]) || 0);
        if (removeCheck && removeCheck.checked && existingCount > 0) {
          text = core.t("Sẽ gỡ mẫu hiện có");
          className = "omni-file-status is-removing";
        } else if (emotionKey === "neutral" || existingCount > 0) {
          text = core.t("Giữ nguyên mẫu hiện có");
        } else {
          text = core.t("Chưa chọn tệp (tùy chọn)");
        }
      }
    } else if (emotionKey === "neutral" && files.length > OMNI_MAX_NEUTRAL_SAMPLES) {
      text = core.t("Tối đa {max} tệp Trung tính (đã chọn {count})", {
        max: OMNI_MAX_NEUTRAL_SAMPLES,
        count: files.length,
      });
      className = "omni-file-status is-invalid";
    } else {
      const badFile = files.find((f) => !isSupportedOmniAudioFile(f));
      if (badFile) {
        text = core.t("Định dạng không hỗ trợ: {name}", { name: badFile.name || "" });
        className = "omni-file-status is-invalid";
      } else if (files.length === 1) {
        const sizeText = formatOmniFileSize(files[0].size);
        text = sizeText ? `${files[0].name} · ${sizeText}` : (files[0].name || "");
        className = "omni-file-status is-selected";
      } else {
        text = core.t("Đã chọn {count} tệp (mẫu chính: {first})", {
          count: files.length,
          first: (files[0] && files[0].name) || "",
        });
        className = "omni-file-status is-selected";
      }
    }

    return Object.freeze({
      text,
      className,
      clearHidden,
      clearDisabled,
      clearLabel,
      clearAriaLabel,
    });
  }

  function updateOmniFileStatus(emotionKey, { uncheckRemove = false } = {}) {
    const entry = computeOmniFileStatusEntry(emotionKey);
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => {
      const patch = {
        fileStatuses: Object.freeze({
          ...prev.fileStatuses,
          [emotionKey]: entry,
        }),
      };
      if (uncheckRemove && prev.optionalRows && prev.optionalRows[emotionKey]) {
        const prevRow = prev.optionalRows[emotionKey];
        patch.optionalRows = Object.freeze({
          ...prev.optionalRows,
          [emotionKey]: Object.freeze({
            ...prevRow,
            removeChecked: false,
            removeSyncSeq: prevRow.removeSyncSeq + 1,
          }),
        });
      }
      return patch;
    });
  }

  function updateAllOmniFileStatuses() {
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => {
      const nextStatuses = { ...prev.fileStatuses };
      for (const item of ctx.labels.OMNI_VOICE_EMOTIONS) {
        nextStatuses[item.key] = computeOmniFileStatusEntry(item.key);
      }
      return { fileStatuses: Object.freeze(nextStatuses) };
    });
    updateOmniPrimaryNeutralControls();
  }

  function syncOmniDialogModePresentation() {
    const editMode = isOmniEditMode();
    const busy = Boolean(state.omniAddVoiceBusy);
    const submitText = busy
      ? core.t("Đang lưu…")
      : (editMode ? core.t("Lưu thay đổi") : core.t("Thêm giọng"));
    const progressText = busy
      ? (editMode ? core.t("Đang cập nhật giọng OmniVoice…") : core.t("Đang kiểm tra và lưu các tệp âm thanh…"))
      : "";

    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, {
      mode: editMode ? "edit" : "create",
      title: editMode ? core.t("Sửa giọng OmniVoice") : core.t("Thêm giọng OmniVoice"),
      desc: editMode
        ? core.t("Đổi tên, chọn mẫu Trung tính chính hoặc cập nhật mẫu âm thanh mà không cần tải lại tệp giữ nguyên.")
        : core.t("Đặt tên và chọn 1–8 tệp Trung tính (tệp đầu làm giọng chính). Vui, Buồn, Giận là tùy chọn và sẽ dùng Trung tính nếu để trống."),
      help: editMode
        ? core.t("Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), 1–20 giây mỗi tệp; tối đa 8 tệp Trung tính.")
        : core.t("Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), mỗi tệp 1–20 giây."),
      neutralRequired: !editMode,
      neutralBadgeText: editMode ? core.t("Tùy chọn") : core.t("Bắt buộc"),
      neutralBadgeRequired: !editMode,
      optionalBadgeText: core.t("Tùy chọn"),
      submitText,
      progressHidden: !busy,
      progressText,
      switchBatchHidden: editMode,
      switchBatchDisabled: Boolean(editMode || busy || actions.isOmniBatchBusy()),
    });
    updateOmniExistingSection();
    updateAllOmniFileStatuses();
  }

  function renderOmniAddVoiceError() {
    const err = state.omniAddVoiceError;
    if (!err) {
      patchOmniAddVoiceDialogModel(ctx.settingsPresentation, { error: EMPTY_FEEDBACK });
      return;
    }
    let descriptor = EMPTY_FEEDBACK;
    if (err.kind === "empty_name") {
      descriptor = createFeedbackDescriptor("", "error", { i18nKey: "Hãy nhập tên giọng đọc." });
    } else if (err.kind === "missing_languages") {
      descriptor = createFeedbackDescriptor("", "error", {
        i18nKey: "Chọn ít nhất 1 ngôn ngữ hỗ trợ.",
      });
    } else if (err.kind === "missing_neutral") {
      descriptor = createFeedbackDescriptor("", "error", {
        i18nKey: "Hãy chọn ít nhất 1 tệp âm thanh Trung tính.",
      });
    } else if (err.kind === "too_many_neutral") {
      descriptor = createFeedbackDescriptor("", "error", {
        i18nKey: "Chỉ được chọn tối đa {max} tệp Trung tính (bạn đã chọn {count}).",
        i18nParams: {
          max: err.max || OMNI_MAX_NEUTRAL_SAMPLES,
          count: err.count || 0,
        },
      });
    } else if (err.kind === "no_changes") {
      descriptor = createFeedbackDescriptor("", "error", {
        i18nKey: "Chưa có thay đổi nào để lưu.",
      });
    } else if (err.kind === "invalid_audio") {
      descriptor = createFeedbackDescriptor(
        core.t("Tệp «{name}» ({emotion}) không thuộc định dạng hỗ trợ (WAV, MP3, M4A, FLAC, OGG).", {
          name: err.invalidName || "",
          emotion: getOmniEmotionLabel(err.invalidKey || ""),
        }),
        "error",
      );
    } else if (err.kind === "stale_revision") {
      descriptor = err.rawMessage
        ? createFeedbackDescriptor(err.rawMessage, "error")
        : createFeedbackDescriptor("", "error", {
            i18nKey: "Giọng này đã thay đổi ở nơi khác. Danh sách đã được làm mới — hãy kiểm tra rồi thử lại.",
          });
    } else if (err.rawMessage) {
      descriptor = createFeedbackDescriptor(err.rawMessage, "error");
    } else {
      descriptor = createFeedbackDescriptor("", "error", {
        i18nKey: isOmniEditMode() ? "Không thể cập nhật giọng OmniVoice." : "Không thể thêm giọng OmniVoice.",
      });
    }
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, { error: descriptor });
  }

  function setOmniAddVoiceBusy(busy) {
    state.omniAddVoiceBusy = Boolean(busy);
    const editMode = isOmniEditMode();
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, {
      busy: state.omniAddVoiceBusy,
      switchBatchDisabled: Boolean(editMode || state.omniAddVoiceBusy || actions.isOmniBatchBusy()),
      cancelDisabled: state.omniAddVoiceBusy,
      submitDisabled: state.omniAddVoiceBusy,
      submitText: state.omniAddVoiceBusy
        ? core.t("Đang lưu…")
        : (editMode ? core.t("Lưu thay đổi") : core.t("Thêm giọng")),
      progressHidden: !state.omniAddVoiceBusy,
      progressText: state.omniAddVoiceBusy
        ? (editMode ? core.t("Đang cập nhật giọng OmniVoice…") : core.t("Đang kiểm tra và lưu các tệp âm thanh…"))
        : "",
    });
    updateOmniPrimaryNeutralControls();
    notify();
    actions.renderSettingsVoiceLibrary();
    actions.renderSidebarOmniAddVoice(state.voicesData);
    actions.syncVoiceDialogOmniRow(state.voicesData);
  }

  function sameLanguageTagArrays(a, b) {
    if (a === b) return true;
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
      if (a[i] !== b[i]) return false;
    }
    return true;
  }

  function setOmniAddVoiceLanguages(nextLanguages, { bumpSyncSeq = false } = {}) {
    const canonical = normalizeCanonicalSupportedLanguages(nextLanguages) || [];
    state.omniAddVoiceLanguages = canonical;
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      supportedLanguages: Object.freeze(canonical.slice()),
      ...(bumpSyncSeq ? { supportedLanguagesSyncSeq: prev.supportedLanguagesSyncSeq + 1 } : {}),
    }));
    if (
      state.omniAddVoiceError &&
      (state.omniAddVoiceError.kind === "missing_languages" || state.omniAddVoiceError.kind === "no_changes")
    ) {
      state.omniAddVoiceError = null;
      renderOmniAddVoiceError();
    }
    return canonical;
  }

  function toggleOmniAddVoiceLanguage(code, checked) {
    if (state.omniAddVoiceBusy) return;
    const clean = String(code || "").trim().toLowerCase().replace(/_/g, "-");
    if (!CANONICAL_EDITION_LANGUAGES.includes(clean)) return;
    const current = new Set(normalizeCanonicalSupportedLanguages(state.omniAddVoiceLanguages) || []);
    if (checked) {
      current.add(clean);
    } else {
      current.delete(clean);
    }
    setOmniAddVoiceLanguages(CANONICAL_EDITION_LANGUAGES.filter((item) => current.has(item)));
  }

  function focusFirstOmniLanguageCheckbox() {
    const doc = core.getDoc();
    const container = els.omniAddVoiceDialog && typeof els.omniAddVoiceDialog.querySelector === "function"
      ? els.omniAddVoiceDialog.querySelector("#omni-supported-languages input[type='checkbox']")
      : (doc && typeof doc.querySelector === "function"
        ? doc.querySelector("#omni-supported-languages input[type='checkbox']")
        : null);
    core.safeFocus(container || els.omniVoiceName);
  }

  function resetOmniAddVoiceForm() {
    if (els.omniVoiceFiles) {
      for (const item of ctx.labels.OMNI_VOICE_EMOTIONS) {
        clearOmniFileInput(item.key);
      }
    }
    state.omniAddVoiceMode = "create";
    state.omniAddVoiceLanguages = [];
    state.omniAddVoiceEditTarget = null;
    state.omniAddVoiceError = null;
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      nameInitial: "",
      nameSyncSeq: prev.nameSyncSeq + 1,
      supportedLanguages: Object.freeze([]),
      supportedLanguagesSyncSeq: prev.supportedLanguagesSyncSeq + 1,
      error: EMPTY_FEEDBACK,
    }));
    syncOmniDialogModePresentation();
    setOmniAddVoiceBusy(false);
  }

  function matchesOriginVoiceDialog(originCtx, voicesData) {
    if (!originCtx || originCtx.origin !== "voice_dialog") return false;
    if (!els.voiceDialog || !els.voiceDialog.open) return false;
    if (!state.pendingVoiceRole || state.pendingVoiceRole.role !== originCtx.roleKey) return false;
    if (originCtx.voiceCloseSeq !== state.voiceCloseSeq) return false;
    if (!state.projectDetail || state.projectDetail.id !== originCtx.projectId) return false;
    const currentRun = Number.isInteger(state.projectDetail.active_run_number)
      ? state.projectDetail.active_run_number
      : 1;
    if (currentRun !== originCtx.runNumber) return false;
    if (!actions.isViewingScope(originCtx.projectId, originCtx.volumeId)) return false;
    const currentEngine = actions.resolveActiveVoiceEngine(voicesData || state.voicesData);
    return currentEngine === "omnivoice" && currentEngine === originCtx.engine;
  }

  function openOmniAddVoiceDialog({ origin = "settings", opener = null } = {}) {
    if (!els.omniAddVoiceDialog || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || actions.isOmniBatchBusy()) return;
    if (origin === "voice_dialog") {
      const detail = state.projectDetail;
      const role = state.pendingVoiceRole;
      state.omniAddVoiceOrigin = {
        origin: "voice_dialog",
        projectId: detail ? detail.id : null,
        volumeId: detail ? detail.selected_volume_id : undefined,
        runNumber: detail && Number.isInteger(detail.active_run_number) ? detail.active_run_number : 1,
        roleKey: role ? role.role : "",
        engine: actions.resolveActiveVoiceEngine(state.voicesData),
        voiceCloseSeq: state.voiceCloseSeq,
      };
    } else {
      state.omniAddVoiceOrigin = { origin };
    }
    resetOmniAddVoiceForm();
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, { open: true });
    core.openModalWithReturnFocus(els.omniAddVoiceDialog, { opener, initialFocus: els.omniVoiceName });
  }

  async function openOmniEditVoiceDialog({ voiceId = "", opener = null } = {}) {
    if (!els.omniAddVoiceDialog || state.omniAddVoiceBusy || state.omniDeleteVoiceBusy || actions.isOmniBatchBusy()) return;
    const targetId = String(voiceId || actions.getSelectedSettingsVoiceId("omnivoice") || "").trim();
    if (!targetId) return;

    let detailEntry = getOmniVoiceDetailEntry(targetId);
    let detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    if (!detail) {
      detail = await ensureOmniVoiceDetailLoaded(targetId, { force: true });
    }
    if (state.disposed) return;
    if (!detail || !detail.revision || detail.editable === false) return;
    if (!actions.isSettingsPageVisible() || actions.getSettingsDraftTtsEngine() !== "omnivoice") return;

    resetOmniAddVoiceForm();
    state.omniAddVoiceMode = "edit";
    state.omniAddVoiceOrigin = { origin: "settings" };
    const initialLanguages = getEditableOmniLanguageTags(detail);
    state.omniAddVoiceLanguages = initialLanguages;
    state.omniAddVoiceEditTarget = {
      id: detail.id,
      detail: Object.assign({}, detail, { samples: Object.assign({}, detail.samples) }),
    };
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
      open: true,
      nameInitial: detail.label || "",
      nameSyncSeq: prev.nameSyncSeq + 1,
      supportedLanguages: Object.freeze(initialLanguages.slice()),
      supportedLanguagesSyncSeq: prev.supportedLanguagesSyncSeq + 1,
    }));
    syncOmniDialogModePresentation();
    if (detail.samples && detail.samples.neutral > 1) {
      updateOmniPrimaryNeutralControls({ forceValue: String(detail.primaryNeutral || 1) });
    }
    notify();
    core.openModalWithReturnFocus(els.omniAddVoiceDialog, { opener, initialFocus: els.omniVoiceName });
  }

  function closeOmniAddVoiceDialog({ restoreFocus = true } = {}) {
    if (!els.omniAddVoiceDialog) return;
    state.omniAddVoiceOrigin = null;
    patchOmniAddVoiceDialogModel(ctx.settingsPresentation, { open: false });
    resetOmniAddVoiceForm();
    core.closeModalAndRestoreFocus(els.omniAddVoiceDialog, { restoreFocus });
  }

  function rerenderOpenOmniAddVoiceDialogLocalized() {
    if (!els.omniAddVoiceDialog || !els.omniAddVoiceDialog.open) return;
    syncOmniDialogModePresentation();
    renderOmniAddVoiceError();
  }

  async function refreshActiveOmniProjectAfterMutation(originCtx = null, createdVoice = null) {
    let refreshedVoices = null;
    const activeDetail = state.projectDetail;
    const projectEngine = activeDetail ? actions.resolveActiveVoiceEngine(state.voicesData) : "";
    if (activeDetail && activeDetail.id && projectEngine === "omnivoice") {
      refreshedVoices = await actions.loadVoices(activeDetail.id, activeDetail.selected_volume_id);
    }
    if (state.disposed) return { refreshedVoices: null, focusedVoiceSelect: false };

    let focusedVoiceSelect = false;
    const baseVoices = refreshedVoices || state.voicesData || {};
    const targetLang = actions.getEditionLanguage(state.projectDetail)
      || (baseVoices && (baseVoices.reading_language || baseVoices.language))
      || "";
    const isCreatedCompatible = Boolean(
      createdVoice &&
      (!targetLang || voiceSupportsLanguage(createdVoice, targetLang, { engine: "omnivoice" })),
    );

    if (createdVoice && originCtx && matchesOriginVoiceDialog(originCtx, baseVoices)) {
      const createdId = createdVoice.id ? String(createdVoice.id) : "";
      const createdLabel = createdVoice.label ? String(createdVoice.label) : createdId;
      const existingCatalog = Array.isArray(baseVoices.catalog_voices) ? baseVoices.catalog_voices : [];
      let effectiveVoices = baseVoices;
      if (isCreatedCompatible && createdId && !existingCatalog.some((v) => v && v.id === createdId)) {
        const createdLangs = normalizeReadSupportedLanguages(createdVoice.supported_languages);
        effectiveVoices = Object.assign({}, baseVoices, {
          catalog_voices: existingCatalog.concat([{
            id: createdId,
            label: createdLabel,
            language: createdVoice.language || "",
            ...(createdLangs ? { supported_languages: createdLangs } : {}),
          }]),
          catalog_loaded: true,
          catalog_count: existingCatalog.length + 1,
        });
        if (state.voicesData === baseVoices) {
          state.voicesData = effectiveVoices;
        }
      }
      const refreshedRole = Array.isArray(effectiveVoices.roles)
        ? effectiveVoices.roles.find((r) => r && r.role === originCtx.roleKey)
        : null;
      const activeRole = refreshedRole || state.pendingVoiceRole;
      if (refreshedRole) state.pendingVoiceRole = refreshedRole;
      const currentSelected = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
      actions.syncVoiceDialogContext(activeRole, effectiveVoices, { resetLock: false });
      actions.populateVoiceDialogSelect(
        effectiveVoices,
        isCreatedCompatible
          ? (createdId || currentSelected || (activeRole ? activeRole.voice_id : ""))
          : (currentSelected || (activeRole ? activeRole.voice_id : "")),
      );
      actions.renderVoiceDialogTtsInstall(effectiveVoices);
      actions.setVoiceDialogError("");
      focusedVoiceSelect = isCreatedCompatible;
    } else if (els.voiceDialog && els.voiceDialog.open && state.pendingVoiceRole && refreshedVoices) {
      const roleKey = state.pendingVoiceRole.role;
      const refreshedRole = Array.isArray(refreshedVoices.roles)
        ? refreshedVoices.roles.find((r) => r && r.role === roleKey)
        : null;
      if (refreshedRole) state.pendingVoiceRole = refreshedRole;
      const preserved = (els.voiceDialogSelect && els.voiceDialogSelect.value) || "";
      actions.populateVoiceDialogSelect(refreshedVoices, preserved || (state.pendingVoiceRole ? state.pendingVoiceRole.voice_id : ""));
    }

    actions.refreshStatus().catch(() => {});
    return { refreshedVoices, focusedVoiceSelect, isCreatedCompatible };
  }

  async function handleOmniAddVoiceSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.omniAddVoiceBusy) return;

    const editMode = isOmniEditMode();
    const editTarget = editMode ? state.omniAddVoiceEditTarget : null;
    const editDetail = editTarget ? editTarget.detail : null;

    const voiceName = String((els.omniVoiceName && els.omniVoiceName.value) || "").trim();
    if (!voiceName) {
      state.omniAddVoiceError = { kind: "empty_name" };
      renderOmniAddVoiceError();
      core.safeFocus(els.omniVoiceName);
      return;
    }

    const selectedLanguages = normalizeCanonicalSupportedLanguages(state.omniAddVoiceLanguages) || [];
    const initialEditLanguages = editMode ? getEditableOmniLanguageTags(editDetail) : [];
    const languagesChanged = editMode ? !sameLanguageTagArrays(selectedLanguages, initialEditLanguages) : false;
    if (selectedLanguages.length === 0 && (!editMode || languagesChanged)) {
      state.omniAddVoiceError = { kind: "missing_languages" };
      renderOmniAddVoiceError();
      focusFirstOmniLanguageCheckbox();
      return;
    }

    const neutralFiles = getOmniInputFiles("neutral");
    const optionalPicked = {};
    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      const files = getOmniInputFiles(emo);
      if (files.length > 0) optionalPicked[emo] = files[0];
    }

    if (!editMode && neutralFiles.length === 0) {
      state.omniAddVoiceError = { kind: "missing_neutral" };
      renderOmniAddVoiceError();
      core.safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
      return;
    }
    if (neutralFiles.length > OMNI_MAX_NEUTRAL_SAMPLES) {
      updateOmniFileStatus("neutral");
      state.omniAddVoiceError = {
        kind: "too_many_neutral",
        count: neutralFiles.length,
        max: OMNI_MAX_NEUTRAL_SAMPLES,
      };
      renderOmniAddVoiceError();
      core.safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
      return;
    }

    for (const file of neutralFiles) {
      if (!isSupportedOmniAudioFile(file)) {
        updateOmniFileStatus("neutral");
        state.omniAddVoiceError = {
          kind: "invalid_audio",
          invalidKey: "neutral",
          invalidName: (file && file.name) || "",
        };
        renderOmniAddVoiceError();
        core.safeFocus(els.omniVoiceFiles && els.omniVoiceFiles.neutral);
        return;
      }
    }
    for (const emo of OMNI_OPTIONAL_EMOTIONS) {
      const file = optionalPicked[emo];
      if (file && !isSupportedOmniAudioFile(file)) {
        updateOmniFileStatus(emo);
        state.omniAddVoiceError = {
          kind: "invalid_audio",
          invalidKey: emo,
          invalidName: (file && file.name) || "",
        };
        renderOmniAddVoiceError();
        core.safeFocus(els.omniVoiceFiles && els.omniVoiceFiles[emo]);
        return;
      }
    }

    const formData = new FormData();
    let requestUrl = "/api/tts/omnivoice/voices";
    let requestMethod = "POST";

    if (!editMode) {
      formData.append("name", voiceName);
      formData.append("supported_languages", JSON.stringify(selectedLanguages));
      for (const file of neutralFiles) {
        formData.append("neutral", file);
      }
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        if (optionalPicked[emo]) {
          formData.append(emo, optionalPicked[emo]);
        }
      }
    } else {
      const existingNeutralCount = Number((editDetail.samples && editDetail.samples.neutral) || 0);
      const initialPrimary = Number(editDetail.primaryNeutral || 1);
      const selectedPrimary = els.omniVoicePrimaryNeutral && !els.omniVoicePrimaryNeutral.disabled
        ? Number(els.omniVoicePrimaryNeutral.value || initialPrimary)
        : initialPrimary;

      const nameChanged = voiceName !== String(editDetail.label || "").trim();
      const hasNewNeutral = neutralFiles.length > 0;
      const primaryChanged = !hasNewNeutral &&
        existingNeutralCount > 1 &&
        Number.isInteger(selectedPrimary) &&
        selectedPrimary >= 1 &&
        selectedPrimary <= existingNeutralCount &&
        selectedPrimary !== initialPrimary;

      const removedEmotions = [];
      for (const emo of OMNI_OPTIONAL_EMOTIONS) {
        const existingCount = Number((editDetail.samples && editDetail.samples[emo]) || 0);
        const chk = els.omniVoiceRemoveChecks ? els.omniVoiceRemoveChecks[emo] : null;
        if (existingCount > 0 && chk && chk.checked && !optionalPicked[emo]) {
          removedEmotions.push(emo);
        }
      }
      const optionalUploadEntries = OMNI_OPTIONAL_EMOTIONS
        .filter((emo) => Boolean(optionalPicked[emo]))
        .map((emo) => [emo, optionalPicked[emo]]);

      if (!nameChanged && !languagesChanged && !hasNewNeutral && !primaryChanged && optionalUploadEntries.length === 0 && removedEmotions.length === 0) {
        state.omniAddVoiceError = { kind: "no_changes" };
        renderOmniAddVoiceError();
        core.safeFocus(els.omniVoiceName);
        return;
      }

      formData.append("revision", String(editDetail.revision || ""));
      if (nameChanged) formData.append("name", voiceName);
      if (languagesChanged) formData.append("supported_languages", JSON.stringify(selectedLanguages));
      if (hasNewNeutral) {
        for (const file of neutralFiles) {
          formData.append("neutral", file);
        }
      } else if (primaryChanged) {
        formData.append("primary_neutral", String(selectedPrimary));
      }
      for (const [emo, file] of optionalUploadEntries) {
        formData.append(emo, file);
      }
      if (removedEmotions.length > 0) {
        formData.append("remove", removedEmotions.join(","));
      }
      requestUrl = `/api/tts/omnivoice/voices/${encodeURIComponent(editDetail.id)}`;
      requestMethod = "PATCH";
    }

    state.omniAddVoiceError = null;
    renderOmniAddVoiceError();

    const originCtx = state.omniAddVoiceOrigin
      ? Object.assign({}, state.omniAddVoiceOrigin)
      : { origin: "settings" };

    setOmniAddVoiceBusy(true);
    try {
      const resp = await actions.apiRequest(requestUrl, {
        method: requestMethod,
        body: formData,
      });
      if (state.disposed) return;
      const respVoice = resp && resp.voice && typeof resp.voice === "object" ? resp.voice : null;
      const respId = (respVoice && respVoice.id ? String(respVoice.id) : "") || (editDetail ? editDetail.id : "");
      const respLabel = (respVoice && respVoice.label ? String(respVoice.label) : "") || voiceName;
      const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

      if (editMode) {
        if (
          state.settingsVoicePreview.engine === "omnivoice" &&
          state.settingsVoicePreview.voiceId === respId
        ) {
          actions.stopSettingsVoicePreview({ clearError: true });
        }
        if (respVoice) {
          setOmniVoiceDetailReady(respVoice);
        } else if (respId) {
          invalidateOmniVoiceDetail(respId);
        }
        const editFallbackLangs = Array.isArray(editDetail && editDetail.supportedLanguages)
          ? editDetail.supportedLanguages
          : undefined;
        actions.upsertVoiceInCatalog(
          "omnivoice",
          respVoice || {
            id: respId,
            label: respLabel,
            language: (editDetail && editDetail.language) || "",
            ...(languagesChanged
              ? { supported_languages: selectedLanguages }
              : (editFallbackLangs !== undefined ? { supported_languages: editFallbackLangs } : {})),
          },
          respCount,
          { select: true },
        );
        actions.renderSettingsVoiceLibrary();
        if (els.settingsOmniVoicesFeedback) {
          core.setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
            i18nKey: "Đã cập nhật giọng «{label}» trong thư viện OmniVoice.",
            i18nParams: { label: respLabel },
          });
        }
        await refreshActiveOmniProjectAfterMutation(originCtx, null);
        if (state.disposed) return;
        setOmniAddVoiceBusy(false);
        closeOmniAddVoiceDialog({ restoreFocus: true });
        core.showToast(core.t("Đã cập nhật giọng «{label}» trong thư viện OmniVoice.", { label: respLabel }), "success");
      } else {
        if (respId) {
          invalidateOmniVoiceDetail(respId);
        }
        actions.upsertVoiceInCatalog(
          "omnivoice",
          respVoice || {
            id: respId || voiceName,
            label: respLabel,
            language: selectedLanguages[0] || "",
            supported_languages: selectedLanguages,
          },
          respCount,
          { select: originCtx.origin === "settings" },
        );
        actions.renderSettingsVoiceLibrary();

        if (originCtx.origin === "settings" && els.settingsOmniVoicesFeedback) {
          core.setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
            i18nKey: "Đã thêm giọng «{label}» vào thư viện OmniVoice.",
            i18nParams: { label: respLabel },
          });
        }

        const effectiveCreatedVoice = respVoice || {
          id: respId,
          label: respLabel,
          language: selectedLanguages[0] || "",
          supported_languages: selectedLanguages,
        };
        const { focusedVoiceSelect, isCreatedCompatible } = await refreshActiveOmniProjectAfterMutation(
          originCtx,
          effectiveCreatedVoice,
        );
        if (state.disposed) return;

        setOmniAddVoiceBusy(false);
        closeOmniAddVoiceDialog({ restoreFocus: !focusedVoiceSelect });
        if (focusedVoiceSelect) {
          if (
            els.voiceDialogSelect &&
            !els.voiceDialogSelect.disabled &&
            (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)
          ) {
            core.safeFocus(els.voiceDialogSelect);
          } else {
            core.safeFocus(els.voiceDialogOmniAddVoiceBtn || els.voiceDialogCancelBtn);
          }
        }
        if (originCtx.origin === "voice_dialog" && !isCreatedCompatible) {
          core.showToast(
            core.t("Đã thêm giọng «{label}» vào thư viện OmniVoice, nhưng giọng này chưa hỗ trợ ngôn ngữ hiện tại.", {
              label: respLabel,
            }),
            "info",
          );
        } else {
          core.showToast(core.t("Đã thêm giọng «{label}» vào thư viện OmniVoice.", { label: respLabel }), "success");
        }
      }
    } catch (err) {
      if (state.disposed) return;
      const latest = editDetail && await refreshConflictingOmniVoice(editDetail.id, err);
      if (state.disposed) return;
      if (latest && state.omniAddVoiceEditTarget === editTarget) {
        editTarget.detail = latest;
        if (voiceName === editDetail.label) {
          patchOmniAddVoiceDialogModel(ctx.settingsPresentation, (prev) => ({
            nameInitial: latest.label || "",
            nameSyncSeq: prev.nameSyncSeq + 1,
          }));
        }
        if (!languagesChanged) {
          setOmniAddVoiceLanguages(getEditableOmniLanguageTags(latest), { bumpSyncSeq: true });
        }
        syncOmniDialogModePresentation();
        updateOmniPrimaryNeutralControls({ forceValue: "" });
      }
      setOmniAddVoiceBusy(false);
      state.omniAddVoiceError = latest
        ? { kind: "stale_revision" }
        : { kind: "server", rawMessage: String(err?.message || "") };
      renderOmniAddVoiceError();
      core.safeFocus(els.omniVoiceName || els.omniAddVoiceSubmitBtn);
    }
  }

  function renderOmniDeleteVoiceError() {
    const err = state.omniDeleteVoiceError;
    if (!err) {
      patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, { error: EMPTY_FEEDBACK });
      return;
    }
    const descriptor = err.kind === "stale_revision"
      ? (err.rawMessage
        ? createFeedbackDescriptor(err.rawMessage, "error")
        : createFeedbackDescriptor("", "error", {
            i18nKey: "Giọng này đã thay đổi ở nơi khác. Danh sách đã được làm mới — hãy kiểm tra rồi thử lại.",
          }))
      : (err.rawMessage
        ? createFeedbackDescriptor(err.rawMessage, "error")
        : createFeedbackDescriptor("", "error", {
            i18nKey: "Không thể xóa giọng OmniVoice.",
          }));
    patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, { error: descriptor });
  }

  function renderOmniDeleteVoiceDialogContent() {
    const target = state.omniDeleteVoiceTarget;
    const detail = target ? target.detail : null;
    const meta = detail && detail.samples ? formatOmniSamplesSummaryText(detail.samples) : "";
    patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, {
      name: (detail && detail.label) || (target && target.id) || "",
      metaHidden: !meta,
      metaText: meta,
      confirmText: state.omniDeleteVoiceBusy ? core.t("Đang xóa…") : core.t("Xóa giọng"),
    });
    renderOmniDeleteVoiceError();
  }

  function setOmniDeleteVoiceBusy(busy) {
    state.omniDeleteVoiceBusy = Boolean(busy);
    patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, {
      busy: state.omniDeleteVoiceBusy,
      cancelDisabled: state.omniDeleteVoiceBusy,
      confirmDisabled: state.omniDeleteVoiceBusy,
      confirmText: state.omniDeleteVoiceBusy ? core.t("Đang xóa…") : core.t("Xóa giọng"),
    });
    notify();
    actions.renderSettingsVoiceLibrary();
  }

  async function openOmniDeleteVoiceDialog({ voiceId = "", opener = null } = {}) {
    if (!els.omniDeleteVoiceDialog || state.omniDeleteVoiceBusy || state.omniAddVoiceBusy || actions.isOmniBatchBusy()) return;
    const targetId = String(voiceId || actions.getSelectedSettingsVoiceId("omnivoice") || "").trim();
    if (!targetId) return;

    let detailEntry = getOmniVoiceDetailEntry(targetId);
    let detail = detailEntry && detailEntry.status === "ready" ? detailEntry.detail : null;
    if (!detail) {
      detail = await ensureOmniVoiceDetailLoaded(targetId, { force: true });
    }
    if (state.disposed) return;
    if (!detail || !detail.revision || detail.deletable === false) return;
    if (!actions.isSettingsPageVisible() || actions.getSettingsDraftTtsEngine() !== "omnivoice") return;

    state.omniDeleteVoiceTarget = {
      id: detail.id,
      detail: Object.assign({}, detail, { samples: Object.assign({}, detail.samples) }),
    };
    state.omniDeleteVoiceError = null;
    patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, { open: true });
    setOmniDeleteVoiceBusy(false);
    renderOmniDeleteVoiceDialogContent();
    core.openModalWithReturnFocus(els.omniDeleteVoiceDialog, {
      opener,
      initialFocus: els.omniDeleteVoiceCancelBtn || els.omniDeleteVoiceConfirmBtn,
    });
  }

  function closeOmniDeleteVoiceDialog({ restoreFocus = true } = {}) {
    if (!els.omniDeleteVoiceDialog) return;
    state.omniDeleteVoiceTarget = null;
    state.omniDeleteVoiceError = null;
    patchOmniDeleteVoiceDialogModel(ctx.settingsPresentation, {
      open: false,
      error: EMPTY_FEEDBACK,
    });
    setOmniDeleteVoiceBusy(false);
    core.closeModalAndRestoreFocus(els.omniDeleteVoiceDialog, { restoreFocus });
  }

  function rerenderOpenOmniDeleteVoiceDialogLocalized() {
    if (!els.omniDeleteVoiceDialog || !els.omniDeleteVoiceDialog.open) return;
    renderOmniDeleteVoiceDialogContent();
  }

  async function handleOmniDeleteVoiceSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.omniDeleteVoiceBusy) return;
    const target = state.omniDeleteVoiceTarget;
    if (!target || !target.id || !target.detail || !target.detail.revision) {
      closeOmniDeleteVoiceDialog({ restoreFocus: true });
      return;
    }

    const deletedId = target.id;
    const deletedLabel = target.detail.label || deletedId;
    const revision = String(target.detail.revision);

    state.omniDeleteVoiceError = null;
    renderOmniDeleteVoiceError();
    setOmniDeleteVoiceBusy(true);

    try {
      const resp = await actions.apiRequest(`/api/tts/omnivoice/voices/${encodeURIComponent(deletedId)}`, {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision }),
      });
      if (state.disposed) return;
      const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

      if (
        state.settingsVoicePreview.engine === "omnivoice" &&
        state.settingsVoicePreview.voiceId === deletedId
      ) {
        actions.stopSettingsVoicePreview({ clearError: true });
      }
      actions.removeVoiceFromCatalog("omnivoice", deletedId, respCount);

      if (els.settingsOmniVoicesFeedback) {
        core.setInlineFeedback(els.settingsOmniVoicesFeedback, "", "success", {
          i18nKey: "Đã xóa giọng «{label}» khỏi thư viện OmniVoice.",
          i18nParams: { label: deletedLabel },
        });
      }

      await refreshActiveOmniProjectAfterMutation(null, null);
      if (state.disposed) return;

      setOmniDeleteVoiceBusy(false);
      closeOmniDeleteVoiceDialog({ restoreFocus: false });

      const remainingId = actions.getSelectedSettingsVoiceId("omnivoice");
      if (remainingId && els.settingsVoiceLibraryList) {
        const nextRow = els.settingsVoiceLibraryList.querySelector('.settings-voice-item[aria-selected="true"]');
        core.safeFocus(nextRow || els.settingsOmniAddVoiceBtn);
      } else {
        core.safeFocus(els.settingsOmniAddVoiceBtn);
      }
      core.showToast(core.t("Đã xóa giọng «{label}» khỏi thư viện OmniVoice.", { label: deletedLabel }), "success");
    } catch (err) {
      if (state.disposed) return;
      const latest = await refreshConflictingOmniVoice(deletedId, err);
      if (state.disposed) return;
      if (latest && state.omniDeleteVoiceTarget === target) target.detail = latest;
      setOmniDeleteVoiceBusy(false);
      state.omniDeleteVoiceError = latest
        ? { kind: "stale_revision" }
        : { kind: "server", rawMessage: String(err?.message || "") };
      renderOmniDeleteVoiceDialogContent();
      core.safeFocus(els.omniDeleteVoiceCancelBtn || els.omniDeleteVoiceConfirmBtn);
    }
  }

  function initOmniBatch() {
    const batch = core.batchApi();
    if (!batch || typeof batch.init !== "function") return false;
    batch.init({
      apiRequest: actions.apiRequest,
      getCatalogVoices(engine) {
        const entry = actions.getVoiceCatalogEntry(engine || "omnivoice");
        return Array.isArray(entry.voices) ? entry.voices : [];
      },
      upsertVoiceInCatalog: actions.upsertVoiceInCatalog,
      ensureVoiceCatalogLoaded: actions.ensureVoiceCatalogLoaded,
      invalidateOmniVoiceDetail,
      refreshActiveOmniProjectAfterMutation,
      renderSettingsVoiceLibrary: actions.renderSettingsVoiceLibrary,
      setSettingsOmniFeedback(i18nKey, i18nParams, tone) {
        if (els.settingsOmniVoicesFeedback) {
          core.setInlineFeedback(els.settingsOmniVoicesFeedback, "", tone || "success", {
            i18nKey,
            i18nParams,
          });
        }
      },
      openModalWithReturnFocus: core.openModalWithReturnFocus,
      closeModalAndRestoreFocus: core.closeModalAndRestoreFocus,
      focusVoiceDialogSelect() {
        if (
          els.voiceDialogSelect &&
          !els.voiceDialogSelect.disabled &&
          (!els.voiceDialogChoiceField || !els.voiceDialogChoiceField.hidden)
        ) {
          core.safeFocus(els.voiceDialogSelect);
        } else {
          core.safeFocus(els.voiceDialogOmniAddVoiceBtn || els.voiceDialogCancelBtn);
        }
      },
      setButtonDisabled: core.setButtonDisabled,
      showToast: core.showToast,
      safeFocus: core.safeFocus,
      isOtherMutationBusy() {
        return Boolean(state.omniAddVoiceBusy || state.omniDeleteVoiceBusy);
      },
      onBusyChange() {
        actions.renderSettingsVoiceLibrary();
        actions.renderSidebarOmniAddVoice(state.voicesData);
        actions.syncVoiceDialogOmniRow(state.voicesData);
      },
    });
    return true;
  }

  return {
    normalizeOmniVoiceDetail,
    getOmniVoiceDetailEntry,
    invalidateOmniVoiceDetail,
    setOmniVoiceDetailReady,
    ensureOmniVoiceDetailLoaded,
    refreshConflictingOmniVoice,
    formatOmniSamplesSummaryText,
    renderSettingsOmniVoiceDetail,
    isSupportedOmniAudioFile,
    formatOmniFileSize,
    getOmniEmotionLabel,
    getOmniInputFiles,
    isOmniEditMode,
    getOmniEditDetail,
    clearOmniFileInput,
    updateOmniPrimaryNeutralControls,
    updateOmniExistingSection,
    updateOmniFileStatus,
    updateAllOmniFileStatuses,
    syncOmniDialogModePresentation,
    renderOmniAddVoiceError,
    setOmniAddVoiceBusy,
    setOmniAddVoiceLanguages,
    toggleOmniAddVoiceLanguage,
    resetOmniAddVoiceForm,
    matchesOriginVoiceDialog,
    openOmniAddVoiceDialog,
    openOmniEditVoiceDialog,
    closeOmniAddVoiceDialog,
    rerenderOpenOmniAddVoiceDialogLocalized,
    refreshActiveOmniProjectAfterMutation,
    handleOmniAddVoiceSubmit,
    renderOmniDeleteVoiceError,
    renderOmniDeleteVoiceDialogContent,
    setOmniDeleteVoiceBusy,
    openOmniDeleteVoiceDialog,
    closeOmniDeleteVoiceDialog,
    rerenderOpenOmniDeleteVoiceDialogLocalized,
    handleOmniDeleteVoiceSubmit,
    initOmniBatch,
  };
}
