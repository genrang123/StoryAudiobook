export const ENGINE_LABELS = {
  vieneu: "VieNeu",
  omnivoice: "OmniVoice",
  kokoro: "Kokoro ONNX",
  espeak: "eSpeak NG",
  supertonic: "Supertonic 3",
};

export const SYSTEM_ROLE_LABELS = {
  narrator: "Người kể chuyện",
  crowd: "Đám đông",
  extra_male: "Vai phụ nam",
  extra_female: "Vai phụ nữ",
};

export const KNOWN_PREVIEW_REASONS = new Set([
  "Bộ giọng đọc cục bộ chưa sẵn sàng.",
  "Vai này chưa được gán giọng đọc.",
  "Giọng đã gán thuộc mô hình bộ đọc khác với mô hình hiện hành.",
  "Giọng đã gán không có trong danh mục giọng hiện hành.",
  "Chưa tìm thấy mẫu giọng OmniVoice trong thư mục giọng cục bộ.",
]);

export function formatTemplate(source, params) {
  if (!params || typeof source !== "string") return String(source ?? "");
  return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
    Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
      ? String(params[key])
      : match
  ));
}

export function resolveService(services, key) {
  if (!services || typeof services !== "object") return null;
  const val = services[key];
  if (typeof val === "function") {
    return val() || null;
  }
  return val || null;
}

export function createVoicesI18n(services) {
  function t(source, params) {
    const i18n = resolveService(services, "i18n");
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return formatTemplate(source, params);
  }

  function uiNumber(value, options) {
    const i18n = resolveService(services, "i18n");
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

  return { t, uiNumber };
}

export function resolveEditionEngineChoices(detail) {
  const edition = detail && detail.edition && typeof detail.edition === "object" ? detail.edition : null;
  if (!edition) return [];
  const seen = new Set();
  const out = [];
  const pushEng = (rawId) => {
    const id = typeof rawId === "string" ? rawId.trim().toLowerCase() : "";
    if (!id || seen.has(id) || !Object.hasOwn(ENGINE_LABELS, id)) return;
    seen.add(id);
    out.push({ id, label: ENGINE_LABELS[id] || id });
  };
  if (Array.isArray(edition.tts_engine_choices) && edition.tts_engine_choices.length > 0) {
    for (const item of edition.tts_engine_choices) {
      if (!item || typeof item !== "object" || item.compatible === false) continue;
      pushEng(item.id || item.engine);
    }
  } else {
    const lang = typeof edition.language === "string" ? edition.language.trim().toLowerCase().split("-")[0] : "vi";
    const defaults = lang === "vi"
      ? ["vieneu", "omnivoice"]
      : (lang === "en" || lang === "zh" ? ["kokoro", "espeak", "omnivoice"] : ["omnivoice"]);
    for (const engId of defaults) pushEng(engId);
    if (edition.tts_engine) pushEng(edition.tts_engine);
  }
  if (edition.tts_engine_override) pushEng(edition.tts_engine_override);
  return out;
}

export function resolveRoleLabel(item, t) {
  const roleKey = item && typeof item.role === "string" ? item.role : "";
  const rawLabel = item && item.label != null ? String(item.label).trim() : "";
  if (Object.hasOwn(SYSTEM_ROLE_LABELS, roleKey)) {
    if (roleKey === "narrator" && rawLabel === "Người kể") return t("Người kể");
    return t(SYSTEM_ROLE_LABELS[roleKey]);
  }
  return rawLabel || roleKey;
}

export function formatKnownPreviewReason(rawReason, fallbackKey, t) {
  const cleaned = rawReason != null ? String(rawReason).trim() : "";
  if (!cleaned) return t(fallbackKey);
  if (KNOWN_PREVIEW_REASONS.has(cleaned)) return t(cleaned);
  return cleaned;
}

export function getEditionLanguage(detail) {
  return detail && detail.edition && typeof detail.edition.language === "string"
    ? detail.edition.language.trim().toLowerCase()
    : "";
}

export function isCommercialEdition(detail, voices) {
  if (detail && detail.edition && typeof detail.edition.purpose === "string") {
    return detail.edition.purpose.trim().toLowerCase() === "commercial";
  }
  if (voices && typeof voices.purpose === "string") {
    return voices.purpose.trim().toLowerCase() === "commercial";
  }
  return false;
}

export function isCommercialEngineBlocked(detail, voices) {
  if (!isCommercialEdition(detail, voices)) return false;
  const rights = detail && detail.edition && detail.edition.rights && typeof detail.edition.rights === "object"
    ? detail.edition.rights
    : null;
  if (rights && (rights.engine_eligible === false || rights.audio_allowed === false)) return true;
  if (voices && voices.engine_eligible === false) return true;
  const rawStatus = String(
    (rights && rights.status) ||
    (detail && detail.edition && detail.edition.rights_state) ||
    "",
  ).trim().toLowerCase();
  return Boolean(
    rawStatus === "unknown_engine" ||
    rawStatus === "blocked_non_commercial" ||
    rawStatus === "unverified_assets" ||
    rawStatus === "unverified_voice_rights",
  );
}

export function resolveSingleVoiceCandidates(detail, voices) {
  if (!voices || typeof voices !== "object") return [];
  const isCommercial = isCommercialEdition(detail, voices);
  if (isCommercial && isCommercialEngineBlocked(detail, voices)) {
    return [];
  }
  const explicitEligible = Array.isArray(voices.eligible_voices)
    ? voices.eligible_voices
    : (Array.isArray(voices.commercial_eligible_voices) ? voices.commercial_eligible_voices : null);
  if (isCommercial && explicitEligible) {
    return explicitEligible.filter((v) => (
      v && v.id && v.commercial_eligible === true && v.rights_status !== "unverified" && v.rights_status !== "blocked"
    ));
  }
  const catalog = Array.isArray(voices.catalog_voices) ? voices.catalog_voices : [];
  if (!isCommercial) return catalog.filter((v) => v && v.id);
  return catalog.filter((v) => {
    if (!v || !v.id) return false;
    if (v.commercial_eligible === false || v.eligible === false) return false;
    return Boolean(
      v.commercial_eligible === true ||
      v.eligible === true ||
      v.rights_status === "verified" ||
      v.rights_status === "commercial_ready" ||
      v.rights_status === "eligible",
    );
  });
}

export function buildScopeKey(detail) {
  if (!detail || !detail.id) return "";
  const runNum = Number.isInteger(detail.active_run_number) ? detail.active_run_number : 1;
  const vol = detail.selected_volume_id === undefined
    ? "default"
    : (detail.selected_volume_id === null ? "all" : String(detail.selected_volume_id));
  const lang = getEditionLanguage(detail);
  return lang ? `${detail.id}|${runNum}|${vol}|${lang}` : `${detail.id}|${runNum}|${vol}`;
}

export function voicesMatchesDetail(detail, voices) {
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
  const detailLang = getEditionLanguage(detail);
  const voicesLang = typeof voices.language === "string" ? voices.language.trim().toLowerCase() : "";
  if (detailLang && voicesLang && detailLang !== voicesLang) {
    return false;
  }
  return true;
}

export function isMultiVolumeDetail(detail, voices = null) {
  if (detail && Array.isArray(detail.volumes)) {
    return detail.volumes.length > 1;
  }
  if (voices && typeof voices.is_multi_volume === "boolean") {
    return voices.is_multi_volume;
  }
  return false;
}

export function isRoleValidlyAssigned(item, voices) {
  return Boolean(
    item &&
    item.assigned &&
    item.model_matches &&
    (!voices || !voices.catalog_loaded || item.valid_in_catalog),
  );
}

export function describeRoleVoice(item, voices, t) {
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

export function evaluateRolePreviewEligibility(item, voices, t) {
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
      reason: formatKnownPreviewReason(rawReason, fallbackKey, t),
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

export function safeDomId(roleKey) {
  return "pv-drawer-" + String(roleKey || "role").replace(/[^a-zA-Z0-9_-]/g, "_");
}

export function getRoleErrorText(roleErrors, roleKey, t) {
  const entry = roleErrors && typeof roleErrors.get === "function" ? roleErrors.get(roleKey) : null;
  if (!entry) return "";
  if (typeof entry === "string") return entry;
  if (entry.key) return t(entry.key);
  return entry.raw || "";
}

export function buildRoleViewModel(item, detail, voices, snap, hasOpenVoiceDialog, t) {
  const roleKey = item.role;
  const rawRoleLabel = Object.hasOwn(SYSTEM_ROLE_LABELS, roleKey)
    ? SYSTEM_ROLE_LABELS[roleKey]
    : (item.label || roleKey);
  const roleLabel = resolveRoleLabel(item, t);
  const avatarGender = roleKey === "narrator" ? "narrator" : (item.gender || "unknown");

  const isExpanded = snap.expandedRole === roleKey;
  const isThisPreview = snap.previewRole === roleKey && snap.previewStatus !== "idle";
  const isLoading = isThisPreview && snap.previewStatus === "loading";
  const isPlaying = isThisPreview && snap.previewStatus === "playing";
  const roleError = getRoleErrorText(snap.roleErrors, roleKey, t);

  const narratorBadge = roleKey === "narrator" ? t("Người kể") : "";
  const showLocked = Boolean(item.locked && !isMultiVolumeDetail(detail, voices));
  const lockedBadge = showLocked ? t("Giữ khi chạy lại") : "";
  const lockedBadgeTitle = showLocked ? t("Giữ nguyên giọng này khi chạy lại bước 3. Gán giọng") : "";

  let rightsBadge = null;
  if (isCommercialEdition(detail, voices) && item.assigned) {
    const engineBlocked = isCommercialEngineBlocked(detail, voices);
    const itemStatus = String(item.rights_status || "").trim().toLowerCase();
    const eligible = !engineBlocked && item.commercial_eligible !== false && (
      item.commercial_eligible === true ||
      itemStatus === "verified" ||
      itemStatus === "commercial_ready" ||
      itemStatus === "eligible"
    );
    const unverified = engineBlocked ||
      item.commercial_eligible === false ||
      itemStatus === "unverified" ||
      itemStatus === "blocked" ||
      itemStatus === "unverified_voice_rights" ||
      itemStatus === "blocked_non_commercial" ||
      itemStatus === "unknown_engine" ||
      itemStatus === "custom_unverified";
    if (eligible || unverified) {
      rightsBadge = {
        eligible,
        label: eligible ? t("Đủ quyền bán") : t("Chưa xác minh quyền bán"),
      };
    }
  }

  const voiceInfo = describeRoleVoice(item, voices, t);
  const traitsText = typeof item.traits === "string" ? item.traits.trim() : "";
  const eligibility = evaluateRolePreviewEligibility(item, voices, t);

  let previewDisabled;
  let previewBtnLabel;
  let previewAriaLabel;
  if (isLoading) {
    previewDisabled = false;
    previewBtnLabel = eligibility.mode === "sample" ? t("Đang nạp mẫu… · Hủy") : t("Đang tạo mẫu… · Hủy");
    previewAriaLabel = t("Hủy nghe thử giọng của {name}", { name: roleLabel });
  } else if (isPlaying) {
    previewDisabled = false;
    previewBtnLabel = t("Dừng nghe thử");
    previewAriaLabel = t("Dừng nghe thử giọng của {name}", { name: roleLabel });
  } else {
    previewDisabled = !eligibility.canPreview;
    const retryPreview = Boolean(roleError && eligibility.canPreview);
    previewBtnLabel = retryPreview ? t("Thử lại nghe thử") : t("Nghe thử");
    previewAriaLabel = retryPreview
      ? t("Thử lại nghe thử giọng của {name}", { name: roleLabel })
      : t("Nghe thử giọng của {name}", { name: roleLabel });
  }

  const editDisabled = !hasOpenVoiceDialog;
  const editBtnLabel = voiceInfo.assignedValid ? t("Đổi giọng") : t("Gán giọng", { count: 1 });
  const editAriaLabel = voiceInfo.assignedValid
    ? t("Đổi giọng cho {name}", { name: roleLabel })
    : t("Gán giọng cho {name}", { name: roleLabel });

  let noteText = "";
  let noteTone = "";
  let noteRole = "";
  if (roleError) {
    noteText = roleError;
    noteTone = "error";
    noteRole = "alert";
  } else if (isLoading) {
    noteText = eligibility.mode === "sample"
      ? t("Đang tải tệp mẫu giọng đọc cục bộ…")
      : t("Đang tổng hợp câu mẫu tiếng Việt ngắn bằng giọng thật cục bộ…");
    noteTone = "status";
    noteRole = "status";
  } else if (isPlaying) {
    noteText = snap.previewSource === "catalog_preview"
      ? t("Đang phát mẫu giọng gốc: {voice}", { voice: voiceInfo.text })
      : t("Đang phát câu mẫu cục bộ: {voice}", { voice: voiceInfo.text });
    noteTone = "playing";
    noteRole = "status";
  } else if (!eligibility.canPreview && eligibility.reason) {
    noteText = eligibility.reason;
    noteTone = "muted";
    noteRole = "status";
  }

  return {
    roleKey,
    rawRoleLabel,
    roleLabel,
    avatarGender,
    drawerId: safeDomId(roleKey),
    isExpanded,
    isLoading,
    isPlaying,
    avatarAriaLabel: isExpanded
      ? t("Thu gọn thao tác giọng đọc của {name}", { name: roleLabel })
      : t("Mở Nghe thử và đổi giọng cho {name}", { name: roleLabel }),
    avatarTitle: t("Chọn để nghe thử hoặc đổi giọng cho {name}", { name: roleLabel }),
    narratorBadge,
    lockedBadge,
    lockedBadgeTitle,
    rightsBadge,
    voiceText: voiceInfo.text,
    voiceTone: voiceInfo.tone,
    traitsText,
    previewDisabled,
    previewBtnLabel,
    previewAriaLabel,
    editDisabled,
    editBtnLabel,
    editAriaLabel,
    noteText,
    noteTone,
    noteRole,
  };
}

export function buildEditionEngineViewModel(detail, hasCallback, onChange, t) {
  const edition = detail && detail.edition && typeof detail.edition === "object" ? detail.edition : null;
  if (!detail || !edition || !hasCallback) {
    return {
      visible: false,
      label: t("Bộ đọc bản này"),
      ariaLabel: t("Bộ đọc cho bản ngôn ngữ hiện tại"),
      autoLabel: t("Tự động (theo ứng dụng)"),
      choices: [],
      value: "auto",
      disabled: false,
      onChange,
    };
  }
  const choices = resolveEditionEngineChoices(detail);
  if (choices.length === 0) {
    return {
      visible: false,
      label: t("Bộ đọc bản này"),
      ariaLabel: t("Bộ đọc cho bản ngôn ngữ hiện tại"),
      autoLabel: t("Tự động (theo ứng dụng)"),
      choices: [],
      value: "auto",
      disabled: false,
      onChange,
    };
  }
  const override = typeof edition.tts_engine_override === "string"
    ? edition.tts_engine_override.trim().toLowerCase()
    : "";
  const effective = typeof edition.tts_engine === "string" ? edition.tts_engine.trim().toLowerCase() : "";
  const effectiveLabel = effective ? (ENGINE_LABELS[effective] || effective) : "";
  const autoLabel = !override && effectiveLabel
    ? t("Tự động ({engine})", { engine: effectiveLabel })
    : t("Tự động (theo ứng dụng)");
  const desiredVal = override && choices.some((c) => c.id === override) ? override : "auto";
  return {
    visible: true,
    label: t("Bộ đọc bản này"),
    ariaLabel: t("Bộ đọc cho bản ngôn ngữ hiện tại"),
    autoLabel,
    choices,
    value: desiredVal,
    disabled: Boolean(detail.job && detail.job.active),
    onChange,
  };
}

export function resolveEffectiveSingleVoiceId(detail, voices, selectedId) {
  const rawCandidates = resolveSingleVoiceCandidates(detail, voices);
  if (rawCandidates.length === 0) return "";
  if (selectedId && rawCandidates.some((v) => v.id === selectedId)) {
    return selectedId;
  }
  return rawCandidates[0].id;
}

export function buildSingleVoiceViewModel(detail, voices, snap, handlers, hasRequestCallback, t) {
  const showPanel = Boolean(
    detail &&
    voices &&
    (detail.edition || voices.single_voice_supported) &&
    hasRequestCallback,
  );
  const isCommercial = isCommercialEdition(detail, voices);
  const rawCandidates = showPanel ? resolveSingleVoiceCandidates(detail, voices) : [];
  const candidates = rawCandidates.map((v) => ({
    id: v.id,
    label: v.label || "",
    optionText: v.label ? `${v.label} (${v.id})` : v.id,
  }));

  const selectedVoiceId = showPanel
    ? resolveEffectiveSingleVoiceId(detail, voices, snap.singleVoiceSelectedId)
    : "";

  const canEdit = Boolean(voices && voices.can_edit !== false && !(detail && detail.job && detail.job.active));
  const hasCandidates = candidates.length > 0;
  const isPreviewingSingle = snap.previewRole === "__single__" && snap.previewStatus !== "idle";

  let statusText = "";
  let statusTone = "";
  if (showPanel) {
    if (snap.singleVoiceError) {
      statusText = snap.singleVoiceError;
      statusTone = "error";
    } else if (isCommercial && !hasCandidates) {
      statusText = t("Chưa có giọng cục bộ nào được xác minh quyền thương mại cho ngôn ngữ này.");
      statusTone = "warning";
    }
  }

  return {
    visible: showPanel,
    title: t("Dùng một giọng cho cả cuốn"),
    hint: isCommercial
      ? t("Chỉ hiển thị giọng đã xác minh quyền thương mại. Bạn có thể nghe thử đoạn thoại trước khi xác nhận thay toàn bộ vai.")
      : t("Chọn một giọng đọc cho toàn bộ vai trong bản ngôn ngữ này. Nghe thử đoạn thoại trước khi áp dụng."),
    selectAriaLabel: t("Chọn giọng dùng cho cả cuốn"),
    candidates,
    emptyOptionText: isCommercial
      ? t("Chưa có giọng đủ quyền bán")
      : t("Chưa có giọng trong danh mục"),
    selectedVoiceId,
    selectDisabled: !hasCandidates || !canEdit,
    previewDisabled: !hasCandidates || Boolean(voices && voices.tts_ready === false),
    previewBtnLabel: isPreviewingSingle
      ? (snap.previewStatus === "loading" ? t("Đang tạo mẫu… · Hủy") : t("Dừng nghe thử"))
      : t("Nghe thử đoạn thoại"),
    applyDisabled: !hasCandidates || !canEdit,
    applyBtnLabel: t("Dùng cho cả cuốn"),
    statusText,
    statusTone,
    onSelectVoice: handlers.onSelectVoice,
    onPreview: handlers.onPreview,
    onApply: handlers.onApply,
  };
}

export function buildVoicesViewProps(snap, runtimeCallbacks, handlers, i18n) {
  const { t, uiNumber } = i18n;
  const detail = snap.detail;
  const voices = snap.voices;
  const isLoading = !voicesMatchesDetail(detail, voices);

  const subtitle = isMultiVolumeDetail(detail, voices)
    ? t("Chọn ảnh đại diện từng nhân vật để nghe thử hoặc đổi giọng. Giọng nhân vật tự đồng bộ ở mọi tập.")
    : t("Chọn ảnh đại diện từng nhân vật để nghe thử giọng thật cục bộ hoặc đổi giọng.");

  if (isLoading) {
    return {
      loading: true,
      title: t("Dàn vai & giọng đọc"),
      subtitle,
      countText: t("Đang đồng bộ…"),
      engineLabel: "",
      editionEngine: buildEditionEngineViewModel(null, false, handlers.onChangeEditionEngine, t),
      installSlotAriaLabel: t("Cài mô hình giọng đọc"),
      installSlot: snap.installSlot || null,
      installExternalBridge: Boolean(snap.installExternalBridge),
      ttsBannerText: "",
      singleVoice: buildSingleVoiceViewModel(null, null, snap, handlers.singleVoice, false, t),
      emptyText: t("Đang tải danh sách nhân vật và giọng đọc cho phạm vi hiện tại…"),
      gridAriaLabel: t("Danh sách nhân vật và người kể chuyện đã gán giọng"),
      roles: [],
      onToggleExpand: handlers.onToggleExpand,
      onCollapseRole: handlers.onCollapseRole,
      onPreviewClick: handlers.onPreviewClick,
      onEditClick: handlers.onEditClick,
      onRegisterCardRefs: handlers.onRegisterCardRefs,
      onInstallSlotRef: handlers.onInstallSlotRef,
      onAudioRef: handlers.onAudioRef,
    };
  }

  const allRoles = Array.isArray(voices.roles) ? voices.roles : [];
  const scopedRoles = allRoles.filter((r) => r && r.in_scope !== false);

  const assignedValidCount = scopedRoles.filter((r) => isRoleValidlyAssigned(r, voices)).length;
  const countText = t("{assigned}/{total} vai đã gán giọng", {
    assigned: uiNumber(assignedValidCount),
    total: uiNumber(scopedRoles.length),
    count: scopedRoles.length,
  });

  const engineKey = typeof voices.engine === "string" ? voices.engine.toLowerCase() : "";
  const engineLabel = engineKey ? (ENGINE_LABELS[engineKey] || voices.engine) : "";

  let ttsBannerText = "";
  if (voices.tts_ready === false && !snap.installShown) {
    const ttsErr = voices.tts_error ? String(voices.tts_error).trim() : "";
    const localizedErr = ttsErr ? (KNOWN_PREVIEW_REASONS.has(ttsErr) ? t(ttsErr) : ttsErr) : "";
    ttsBannerText = localizedErr
      ? t("Chưa sẵn sàng nghe thử cục bộ: {error} Hãy kiểm tra Cài đặt → Giọng đọc & FFmpeg.", { error: localizedErr })
      : t("Bộ giọng đọc cục bộ chưa sẵn sàng nên tính năng Nghe thử đang tạm tắt. Bạn vẫn có thể xem danh sách vai hoặc mở Cài đặt để thiết lập bộ đọc.");
  }

  const hasOpenVoiceDialog = typeof runtimeCallbacks.openVoiceDialog === "function";
  const roles = scopedRoles.map((item) => buildRoleViewModel(item, detail, voices, snap, hasOpenVoiceDialog, t));
  const emptyText = scopedRoles.length === 0
    ? t("Chưa có nhân vật hoặc người kể chuyện trong phạm vi hiện tại.")
    : "";

  return {
    loading: false,
    title: t("Dàn vai & giọng đọc"),
    subtitle,
    countText,
    engineLabel,
    editionEngine: buildEditionEngineViewModel(
      detail,
      typeof runtimeCallbacks.onChangeEditionEngine === "function",
      handlers.onChangeEditionEngine,
      t,
    ),
    installSlotAriaLabel: t("Cài mô hình giọng đọc"),
    installSlot: snap.installSlot || null,
    installExternalBridge: Boolean(snap.installExternalBridge),
    ttsBannerText,
    singleVoice: buildSingleVoiceViewModel(
      detail,
      voices,
      snap,
      handlers.singleVoice,
      typeof runtimeCallbacks.onRequestSingleVoice === "function",
      t,
    ),
    emptyText,
    gridAriaLabel: t("Danh sách nhân vật và người kể chuyện đã gán giọng"),
    roles,
    onToggleExpand: handlers.onToggleExpand,
    onCollapseRole: handlers.onCollapseRole,
    onPreviewClick: handlers.onPreviewClick,
    onEditClick: handlers.onEditClick,
    onRegisterCardRefs: handlers.onRegisterCardRefs,
    onInstallSlotRef: handlers.onInstallSlotRef,
    onAudioRef: handlers.onAudioRef,
  };
}
