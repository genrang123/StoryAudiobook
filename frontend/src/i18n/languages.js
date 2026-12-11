/**
 * Central edition/source language metadata, VI+EN display-name formatting
 * (using a single shared base map + EN/ZH edition overrides + Intl.DisplayNames
 * fallback for custom BCP47 tags), and per-language fallback TTS engines.
 */

export const BASE_LANGUAGE_KEYS = Object.freeze({
  vi: "Tiếng Việt",
  en: "Tiếng Anh",
  zh: "Tiếng Trung",
  ja: "Tiếng Nhật",
  ko: "Tiếng Hàn",
  fr: "Tiếng Pháp",
  de: "Tiếng Đức",
  es: "Tiếng Tây Ban Nha",
  it: "Tiếng Ý",
  pt: "Tiếng Bồ Đào Nha",
  ru: "Tiếng Nga",
  hi: "Tiếng Hindi",
  th: "Tiếng Thái",
  id: "Tiếng Indonesia",
});

export const CANONICAL_EDITION_LANGUAGES = Object.freeze(Object.keys(BASE_LANGUAGE_KEYS));
export const CANONICAL_EDITION_SET = new Set(CANONICAL_EDITION_LANGUAGES);
export const SOURCE_PRESET_CODES = new Set(CANONICAL_EDITION_LANGUAGES);

export const EDITION_LANGUAGE_KEYS = Object.freeze({
  ...BASE_LANGUAGE_KEYS,
  en: "Tiếng Anh (Mỹ)",
  zh: "Quan thoại (Giản thể)",
});

const EN_EDITION_OVERRIDES = Object.freeze({
  en: "English (US)",
  zh: "Mandarin (Simplified)",
});

const PRIMARY_LANG_ALIASES = Object.freeze({
  vie: "vi",
  eng: "en",
  cmn: "zh",
  zho: "zh",
  chi: "zh",
  jpn: "ja",
  kor: "ko",
  fra: "fr",
  fre: "fr",
  deu: "de",
  ger: "de",
  spa: "es",
  ita: "it",
  por: "pt",
  rus: "ru",
  hin: "hi",
  tha: "th",
  ind: "id",
});

const IGNORED_LANG_CODES = new Set(["other", "unknown", "und", "zxx", "mul", "mis"]);
const displayNamesCache = new Map();

function getIntlDisplayNames(locale) {
  const loc = locale === "en" ? "en" : "vi";
  if (displayNamesCache.has(loc)) return displayNamesCache.get(loc);
  let dn = null;
  try {
    if (typeof Intl !== "undefined" && typeof Intl.DisplayNames === "function") {
      dn = new Intl.DisplayNames([loc], { type: "language" });
    }
  } catch (_err) {
    dn = null;
  }
  displayNamesCache.set(loc, dn);
  return dn;
}

function inferUiLocale(locale, t) {
  const cleaned = typeof locale === "string" ? locale.trim().toLowerCase() : "";
  if (cleaned === "en" || cleaned.startsWith("en-")) return "en";
  if (cleaned === "vi" || cleaned.startsWith("vi-")) return "vi";
  if (typeof t === "function" && t("Tiếng Anh") === "English") return "en";
  return "vi";
}

function lookupIntlLanguageName(code, locale) {
  const cleaned = String(code || "").trim().replace(/_/g, "-");
  if (!cleaned || IGNORED_LANG_CODES.has(cleaned.toLowerCase())) return "";
  const dn = getIntlDisplayNames(locale);
  if (!dn) return "";
  try {
    const out = dn.of(cleaned);
    if (typeof out === "string" && out.trim() && out.trim().toLowerCase() !== cleaned.toLowerCase()) {
      return out.trim();
    }
  } catch (_err) {
    // Ignore invalid BCP47 tags.
  }
  return "";
}

export function normalizePrimaryLanguage(raw) {
  const cleaned = String(raw || "").trim().toLowerCase().replace(/_/g, "-");
  if (!cleaned) return "";
  const base = cleaned.split("-")[0];
  return Object.hasOwn(PRIMARY_LANG_ALIASES, base) ? PRIMARY_LANG_ALIASES[base] : base;
}

function resolveKnownLabel(base, { edition = false, t = null, locale = "vi" } = {}) {
  const keyMap = edition ? EDITION_LANGUAGE_KEYS : BASE_LANGUAGE_KEYS;
  if (!base || !Object.hasOwn(keyMap, base)) return "";
  const viKey = keyMap[base];
  if (typeof t === "function") {
    const translated = t(viKey);
    if (locale !== "en" || (translated && translated !== viKey)) {
      return translated || viKey;
    }
  }
  if (locale === "en") {
    if (edition && Object.hasOwn(EN_EDITION_OVERRIDES, base)) {
      return EN_EDITION_OVERRIDES[base];
    }
    return lookupIntlLanguageName(base, "en") || viKey;
  }
  return viKey;
}

function formatLanguageLabel(
  code,
  { edition = false, unknownFallback = false, fallback = "", t = null, locale = "" } = {},
) {
  const raw = String(code || "").trim();
  const cleanFallback = String(fallback || "").trim();
  const resolvedLocale = inferUiLocale(locale, t);
  const unknownText = () => {
    if (typeof t === "function") {
      const out = t("Chưa rõ");
      if (resolvedLocale !== "en" || (out && out !== "Chưa rõ")) return out;
    }
    return resolvedLocale === "en" ? "Unknown" : "Chưa rõ";
  };

  if (!raw || IGNORED_LANG_CODES.has(raw.toLowerCase())) {
    return cleanFallback || (unknownFallback ? unknownText() : raw);
  }

  const base = normalizePrimaryLanguage(raw);
  const friendly =
    resolveKnownLabel(base, { edition, t, locale: resolvedLocale }) ||
    lookupIntlLanguageName(base || raw, resolvedLocale);

  if (friendly) {
    if (!edition && (raw.includes("-") || raw.includes("_"))) {
      return `${friendly} (${raw})`;
    }
    return friendly;
  }
  return cleanFallback || raw || (unknownFallback ? unknownText() : "");
}

export function formatEditionLanguageLabel(code, opts = {}) {
  return formatLanguageLabel(code, { ...opts, edition: true });
}

export function formatSourceLanguageLabel(code, opts = {}) {
  return formatLanguageLabel(code, { ...opts, unknownFallback: true });
}

export function formatCompareLanguageLabel(code, opts = {}) {
  return formatLanguageLabel(code, opts);
}

/**
 * Normalize an inbound `supported_languages` array for read/cache/filter/display.
 * Preserves raw normalized BCP47 tags (e.g. "en-US") and unknown legacy tags,
 * deduplicated case-insensitively. Returns `null` when input is not an array,
 * and preserves explicit `[]` without falling back to `voice.language`.
 */
export function normalizeReadSupportedLanguages(raw) {
  if (!Array.isArray(raw)) return null;
  const seen = new Set();
  const out = [];
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const cleaned = item.trim().replace(/_/g, "-");
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(cleaned);
  }
  return out;
}

/**
 * Normalize an explicit `supported_languages` array to canonical 14-edition codes
 * in canonical order (for editor pickers and outbound canonical writes).
 * Returns `null` when input is not an array.
 */
export function normalizeCanonicalSupportedLanguages(raw) {
  if (!Array.isArray(raw)) return null;
  const seen = new Set();
  for (const item of raw) {
    if (typeof item !== "string") continue;
    const cleaned = item.trim().toLowerCase().replace(/_/g, "-");
    if (CANONICAL_EDITION_SET.has(cleaned)) {
      seen.add(cleaned);
    }
  }
  return CANONICAL_EDITION_LANGUAGES.filter((code) => seen.has(code));
}

/**
 * Legacy region-aware single-language matching when `supported_languages` is absent.
 */
export function languageMatchesVoice(voiceLang, requestedLang) {
  const v = String(voiceLang || "").trim().toLowerCase().replace(/_/g, "-");
  const r = String(requestedLang || "").trim().toLowerCase().replace(/_/g, "-");
  if (!v || !r) return false;
  const vParts = v.split("-");
  const rParts = r.split("-");
  if (!vParts[0] || !rParts[0] || vParts[0] !== rParts[0]) return false;
  if (vParts.length === 1 || rParts.length === 1) return true;
  return vParts.slice(1).join("-") === rParts.slice(1).join("-");
}

/**
 * Resolve display language tags for a voice: explicit `supported_languages` array
 * takes precedence (preserving region/legacy tags); otherwise fall back to `voice.language`.
 */
export function getVoiceLanguageTags(voice) {
  if (!voice || typeof voice !== "object") return [];
  if (Array.isArray(voice.supported_languages)) {
    return normalizeReadSupportedLanguages(voice.supported_languages) || [];
  }
  if (Array.isArray(voice.supportedLanguages)) {
    return normalizeReadSupportedLanguages(voice.supportedLanguages) || [];
  }
  const fallbackLang = typeof voice.language === "string" ? voice.language.trim() : "";
  return fallbackLang ? [fallbackLang] : [];
}

/**
 * Resolve initial editable canonical tags when opening Edit for an existing OmniVoice preset.
 * Maps primary language only for editor preselection; unknown-only tags yield `[]`.
 */
export function getEditableOmniLanguageTags(voice) {
  const tags = getVoiceLanguageTags(voice);
  if (tags.length === 0) return [];
  const seen = new Set();
  for (const tag of tags) {
    const primary = normalizePrimaryLanguage(tag);
    if (CANONICAL_EDITION_SET.has(primary)) {
      seen.add(primary);
    }
  }
  return CANONICAL_EDITION_LANGUAGES.filter((code) => seen.has(code));
}

/**
 * Check whether a voice supports `targetLanguage`.
 * For OmniVoice: explicit `supported_languages` ignores `voice.language` (reference
 * language separate) and matches via `languageMatchesVoice`; without an array,
 * falls back to `voice.language`. Other engines remain unchanged.
 */
export function voiceSupportsLanguage(voice, targetLanguage, { engine = "" } = {}) {
  if (!voice || typeof voice !== "object") return false;
  const target = String(targetLanguage || "").trim();
  if (!target) return true;
  const normEngine = String(engine || "").trim().toLowerCase();
  if (normEngine && normEngine !== "omnivoice") return true;

  const explicit = Array.isArray(voice.supported_languages)
    ? normalizeReadSupportedLanguages(voice.supported_languages)
    : (Array.isArray(voice.supportedLanguages)
      ? normalizeReadSupportedLanguages(voice.supportedLanguages)
      : null);
  if (explicit !== null) {
    return explicit.some((tag) => languageMatchesVoice(tag, target));
  }
  const fallbackLang = typeof voice.language === "string" ? voice.language.trim() : "";
  if (!fallbackLang) return false;
  return languageMatchesVoice(fallbackLang, target);
}

/**
 * Filter `voicesData.catalog_voices` for the active edition language on OmniVoice.
 * Other engines are returned unchanged.
 */
export function filterCompatibleCatalogVoices(voicesData, targetLanguage = "") {
  if (!voicesData || typeof voicesData !== "object") return [];
  const catalog = Array.isArray(voicesData.catalog_voices) ? voicesData.catalog_voices : [];
  const valid = catalog.filter((v) => v && v.id);
  const engine = typeof voicesData.engine === "string" ? voicesData.engine.trim().toLowerCase() : "";
  if (engine !== "omnivoice") return valid;
  const target = String(targetLanguage || voicesData.reading_language || voicesData.language || "").trim();
  if (!target) return valid;
  return valid.filter((v) => voiceSupportsLanguage(v, target, { engine: "omnivoice" }));
}

/**
 * Format language tag badges using existing VI/EN edition & source language helpers.
 */
export function formatVoiceLanguageTagBadges(voice, { t = null, locale = "" } = {}) {
  const tags = getVoiceLanguageTags(voice);
  return tags.map((code) => {
    const norm = String(code || "").trim().toLowerCase().replace(/_/g, "-");
    const label = CANONICAL_EDITION_SET.has(norm)
      ? formatEditionLanguageLabel(norm, { t, locale })
      : formatSourceLanguageLabel(code, { t, locale });
    return {
      code,
      label: label || code,
    };
  });
}

/**
 * Fallback compatible TTS engine ordering when backend `edition.tts_engine_choices`
 * is absent. Backend choices remain authoritative whenever present.
 */
export function defaultTtsEnginesForLanguage(language) {
  const base = normalizePrimaryLanguage(language) || "vi";
  if (base === "vi") return ["vieneu", "omnivoice"];
  if (base === "en") return ["kokoro", "espeak", "omnivoice", "supertonic"];
  if (base === "zh") return ["kokoro", "espeak", "omnivoice"];
  if (Object.hasOwn(BASE_LANGUAGE_KEYS, base)) return ["espeak", "omnivoice"];
  return ["omnivoice"];
}
