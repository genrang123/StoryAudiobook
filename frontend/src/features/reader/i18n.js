export const BCP47_RE = /^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$/;

export const LANGUAGE_LABELS = {
  vi: "Tiếng Việt",
  en: "Tiếng Anh",
  zh: "Tiếng Trung",
  ja: "Tiếng Nhật",
  ko: "Tiếng Hàn",
};

export const SYSTEM_ROLE_LABELS = {
  narrator: "Người kể chuyện",
  crowd: "Đám đông",
  extra_male: "Vai phụ nam",
  extra_female: "Vai phụ nữ",
};

export const SYSTEM_SPEAKER_LABELS = {
  SYS_NARRATOR: "Người kể chuyện",
  SYS_CROWD: "Đám đông",
  SYS_EXTRA_MALE: "Vai phụ nam",
  SYS_EXTRA_FEMALE: "Vai phụ nữ",
};

export function formatTemplate(source, params) {
  if (!params || typeof source !== "string") return String(source ?? "");
  return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
    Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
      ? String(params[key])
      : match
  ));
}

export function safeLang(raw, fallback = "") {
  const cleaned = String(raw || "").trim();
  return cleaned && BCP47_RE.test(cleaned) ? cleaned : fallback;
}

function resolveI18nService(services) {
  if (!services || typeof services !== "object") return null;
  if (typeof services.i18n === "function") {
    return services.i18n() || null;
  }
  return services.i18n || null;
}

export function createI18nHelpers(services = {}) {
  function getI18n() {
    return resolveI18nService(services);
  }

  function uiLocale() {
    const i18n = getI18n();
    if (!i18n) return "vi";
    const loc = typeof i18n.getLocale === "function" ? i18n.getLocale() : i18n.locale;
    return loc === "en" ? "en" : "vi";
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
      return new Intl.NumberFormat(uiLocale() === "en" ? "en-US" : "vi-VN", options).format(num);
    } catch (_err) {
      return String(num);
    }
  }

  function formatCompareLanguageLabel(code, label = "") {
    const base = String(code || "").toLowerCase().split("-")[0];
    if (Object.hasOwn(LANGUAGE_LABELS, base)) return t(LANGUAGE_LABELS[base]);
    return label || code || "";
  }

  function formatCardSpeakerText(card) {
    const label = card && card.speaker_label != null ? String(card.speaker_label).trim() : "";
    const roleKey = card && typeof card.role === "string" ? card.role : "";
    const speakerId = card && typeof card.speaker_id === "string" ? card.speaker_id : "";
    const isNarrator = Boolean(card && card.is_narrator);
    const isCharacterRole = roleKey.startsWith("character:");

    if (!isCharacterRole) {
      const sysSource = SYSTEM_ROLE_LABELS[roleKey] || SYSTEM_SPEAKER_LABELS[speakerId] || "";
      if (sysSource) {
        if (!speakerId || Object.hasOwn(SYSTEM_SPEAKER_LABELS, speakerId) || !label || label === sysSource) {
          return t(sysSource);
        }
        return label;
      }
      if (isNarrator && (!label || label === "Người kể chuyện")) {
        return t("Người kể chuyện");
      }
    }
    if (label) return label;
    return isNarrator ? t("Người kể chuyện") : t("Chưa rõ");
  }

  function formatRowSpeakerLabel(row) {
    const rawLabel = row && row.speaker_label != null ? String(row.speaker_label).trim() : "";
    if (!rawLabel) return "";
    const roleKey = row && typeof row.role === "string" ? row.role : "";
    const speakerId = row && typeof row.speaker_id === "string" ? row.speaker_id : "";
    const isNarrator = Boolean(row && row.is_narrator);
    const isCharacterRole = roleKey.startsWith("character:");

    if (!isCharacterRole) {
      const sysSource = SYSTEM_ROLE_LABELS[roleKey] || SYSTEM_SPEAKER_LABELS[speakerId] || "";
      if (sysSource && (!speakerId || Object.hasOwn(SYSTEM_SPEAKER_LABELS, speakerId) || rawLabel === sysSource)) {
        return t(sysSource);
      }
      if (isNarrator && rawLabel === "Người kể chuyện") {
        return t("Người kể chuyện");
      }
    }
    return rawLabel;
  }

  function formatBlockerMessage(blocker) {
    const raw = blocker && typeof blocker.message === "string" ? blocker.message.trim() : "";
    if (uiLocale() === "en") {
      const match = raw.match(/^Có (\d+) đoạn thoại đang gắn SYS_NARRATOR\.?$/);
      if (match) {
        return t("Có {count} đoạn thoại đang gắn SYS_NARRATOR.", { count: Number(match[1]) });
      }
      if (
        !raw &&
        Array.isArray(blocker && blocker.flagged_spans) &&
        blocker.flagged_spans.length > 0
      ) {
        return t("Có {count} đoạn thoại đang gắn SYS_NARRATOR.", { count: blocker.flagged_spans.length });
      }
      if (raw === "Chương có đoạn thoại gắn nhầm SYS_NARRATOR.") {
        return t("Chương có đoạn thoại gắn nhầm SYS_NARRATOR.");
      }
      if (raw === "Chương có đoạn thoại gắn nhầm vai người kể hệ thống (SYS_NARRATOR).") {
        return t("Chương có đoạn thoại gắn nhầm vai người kể hệ thống (SYS_NARRATOR).");
      }
    }
    return raw || t("Chương có đoạn thoại gắn nhầm vai người kể hệ thống (SYS_NARRATOR).");
  }

  return {
    getI18n,
    uiLocale,
    t,
    uiNumber,
    formatCompareLanguageLabel,
    formatCardSpeakerText,
    formatRowSpeakerLabel,
    formatBlockerMessage,
    safeLang,
  };
}

export function subscribeLocaleChanges(services, onLocaleChange) {
  const cleanups = [];
  const i18n = resolveI18nService(services);
  if (i18n && typeof i18n.subscribe === "function") {
    const unsub = i18n.subscribe(onLocaleChange);
    if (typeof unsub === "function") cleanups.push(unsub);
  }
  const targetWin = services && Object.prototype.hasOwnProperty.call(services, "window")
    ? services.window
    : (typeof window !== "undefined" ? window : null);
  if (targetWin && typeof targetWin.addEventListener === "function") {
    targetWin.addEventListener("studio:localechange", onLocaleChange);
    cleanups.push(() => {
      if (typeof targetWin.removeEventListener === "function") {
        targetWin.removeEventListener("studio:localechange", onLocaleChange);
      }
    });
  }
  return () => {
    for (const fn of cleanups.splice(0)) {
      try {
        fn();
      } catch (_err) {
        // Ignore teardown errors.
      }
    }
  };
}
