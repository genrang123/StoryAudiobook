"use strict";

/*
 * StoryAudiobook Read-Only Translated Script Reader (reader.js)
 *
 * Guarantees:
 * - Strictly renders cards ONLY when translation_state === "complete" and cards.length > 0.
 *   Raw untranslated source text is NEVER rendered as cards.
 * - Windowed pagination (PAGE_SIZE = 50, MAX_MOUNTED_PAGES = 3 => <= 150 cards in DOM)
 *   for long chapters (698+ spans) with spacer height estimation and jumpToOrdinal() support.
 * - Cancels stale chapter fetches with AbortController and checks reader_revision.
 * - CSP-safe local SVG portrait avatars (zero external URLs, zero inline styles).
 */
(() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const PAGE_SIZE = 50;
  const MAX_MOUNTED_PAGES = 3;
  const MAX_CACHED_PAGES = 6;
  const DEFAULT_CARD_HEIGHT = 112;
  const PRELOAD_MARGIN_MIN = 320;

  const SYSTEM_ROLE_LABELS = {
    narrator: "Người kể chuyện",
    crowd: "Đám đông",
    extra_male: "Vai phụ nam",
    extra_female: "Vai phụ nữ",
  };

  const SYSTEM_SPEAKER_LABELS = {
    SYS_NARRATOR: "Người kể chuyện",
    SYS_CROWD: "Đám đông",
    SYS_EXTRA_MALE: "Vai phụ nam",
    SYS_EXTRA_FEMALE: "Vai phụ nữ",
  };

  function getI18n() {
    return typeof window !== "undefined" && window.StudioI18n ? window.StudioI18n : null;
  }

  function uiLocale() {
    const i18n = getI18n();
    return i18n && i18n.locale === "en" ? "en" : "vi";
  }

  function formatTemplate(source, params) {
    if (!params || typeof source !== "string") return String(source ?? "");
    return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
      Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : match
    ));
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
      return new Intl.NumberFormat("vi-VN", options).format(num);
    } catch (_err) {
      return String(num);
    }
  }

  const MALE_PALETTES = [
    { bg: "#F4ECE4", ring: "#E5D6C7", hair: "#7A4B36", coat: "#8B3A42", accent: "#2B3A67", skin: "#FCE5D2", shade: "#EECBB2" },
    { bg: "#E6EEFA", ring: "#CFDDF2", hair: "#2C364D", coat: "#334155", accent: "#4F46E5", skin: "#FDE6D4", shade: "#EDCBB2" },
    { bg: "#F7E9E6", ring: "#EBD3CE", hair: "#B2463A", coat: "#7F2F37", accent: "#1F2937", skin: "#FBE0CB", shade: "#E9C3A6" },
    { bg: "#F6F0DF", ring: "#E7DBBC", hair: "#B8935A", coat: "#3B4A6B", accent: "#7C3AED", skin: "#FDE8D6", shade: "#EFCEB5" },
    { bg: "#E6F3EE", ring: "#CCE6DC", hair: "#3B5254", coat: "#2C4251", accent: "#2563EB", skin: "#FCE5D2", shade: "#ECC9AE" },
    { bg: "#EFEAF8", ring: "#DCD3F0", hair: "#54426B", coat: "#3C3658", accent: "#6D28D9", skin: "#FDE7D6", shade: "#EDCBB2" },
    { bg: "#F5EEE6", ring: "#E4D7C8", hair: "#9C6B43", coat: "#4B5563", accent: "#0F766E", skin: "#FCE4D0", shade: "#EBC7AB" },
    { bg: "#E8F1F8", ring: "#D0E2F0", hair: "#475569", coat: "#1E3A5F", accent: "#4F46E5", skin: "#FDE6D4", shade: "#EDCBB2" },
  ];

  const FEMALE_PALETTES = [
    { bg: "#ECEBF8", ring: "#D9D6EF", hair: "#2A2438", coat: "#7C2D3E", accent: "#2563EB", skin: "#FFF0E4", shade: "#F2D5C0" },
    { bg: "#FCF0E2", ring: "#F2DAC0", hair: "#D49B6A", coat: "#8C3B4A", accent: "#4F46E5", skin: "#FFF0E4", shade: "#F3D4BC" },
    { bg: "#FCEAF0", ring: "#F6D1DF", hair: "#E598AC", coat: "#7E3548", accent: "#6D28D9", skin: "#FFF2E8", shade: "#F4D6C4" },
    { bg: "#F4ECE6", ring: "#E4D5CA", hair: "#6B4235", coat: "#374151", accent: "#9333EA", skin: "#FDE8D7", shade: "#EDCBB2" },
    { bg: "#EBF4FA", ring: "#D2E5F2", hair: "#4A5A82", coat: "#3B4D6B", accent: "#DB2777", skin: "#FFF0E4", shade: "#F1D3BE" },
    { bg: "#F6F1E0", ring: "#E9DFBE", hair: "#C6A05A", coat: "#6B3A4E", accent: "#4338CA", skin: "#FFF1E5", shade: "#F3D5BF" },
    { bg: "#F0EBFA", ring: "#DED4F4", hair: "#664A88", coat: "#4C3566", accent: "#EC4899", skin: "#FFF0E6", shade: "#F2D4C0" },
    { bg: "#E9F5EE", ring: "#CFE9DA", hair: "#4A6059", coat: "#334E58", accent: "#7C3AED", skin: "#FFF0E4", shade: "#F1D3BE" },
  ];

  const NARRATOR_PALETTE = {
    bg: "#EAEBF3",
    ring: "#D6D8E8",
    hair: "#363A4F",
    coat: "#2C324B",
    accent: "#5D36FE",
    skin: "#FCE5D2",
    shade: "#EBC8AE",
  };

  function hashString(str) {
    let h = 2166136261;
    const s = String(str || "");
    for (let i = 0; i < s.length; i += 1) {
      h ^= s.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    // Final avalanche mix so short/similar names spread cleanly across palettes
    h ^= h >>> 16;
    h = Math.imul(h, 2246822507);
    h ^= h >>> 13;
    h = Math.imul(h, 3266489909);
    h ^= h >>> 16;
    return h >>> 0;
  }

  function initialsFor(label) {
    const cleaned = String(label || "").trim();
    if (!cleaned) return "?";
    const words = cleaned.split(/\s+/).filter(Boolean);
    if (words.length >= 2) {
      return (words[0][0] + words[words.length - 1][0]).toUpperCase();
    }
    return cleaned.slice(0, 2).toUpperCase();
  }

  function svgEl(tag, attrs = {}) {
    const el = typeof document.createElementNS === "function"
      ? document.createElementNS(SVG_NS, tag)
      : document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function createAvatarSvg(name, gender = "unknown", size = 36, role = "") {
    const g = String(gender || "unknown").toLowerCase();
    const seed = Object.hasOwn(SYSTEM_ROLE_LABELS, role) ? SYSTEM_ROLE_LABELS[role] : name;
    const h = hashString(seed || g);
    const isNarrator = g === "narrator";
    const isFemale = !isNarrator && (g === "female" || (g === "unknown" && (h & 1) === 1));
    const pal = isNarrator
      ? NARRATOR_PALETTE
      : (isFemale ? FEMALE_PALETTES[h % FEMALE_PALETTES.length] : MALE_PALETTES[h % MALE_PALETTES.length]);
    const styleIdx = (h >>> 3) % 3;

    const svg = svgEl("svg", {
      viewBox: "0 0 36 36",
      width: size,
      height: size,
      "aria-hidden": "true",
      class: "avatar-svg",
    });

    // Soft pastel circular backdrop + subtle upper light glow
    svg.appendChild(svgEl("circle", { cx: 18, cy: 18, r: 18, fill: pal.bg }));
    svg.appendChild(svgEl("circle", { cx: 13, cy: 10, r: 11, fill: "#FFFFFF", opacity: "0.35" }));

    // Back hair silhouette (gender & style differentiated)
    if (isFemale) {
      const backHairPaths = [
        "M9.2 14.5 C8.5 21 8.8 29 10.2 35 L25.8 35 C27.2 29 27.5 21 26.8 14.5 C26.2 7.5 22.8 5 18 5 C13.2 5 9.8 7.5 9.2 14.5 Z",
        "M9.5 14.2 C9 19.5 9.8 24.5 12 26.6 L24 26.6 C26.2 24.5 27 19.5 26.5 14.2 C26 7.5 22.8 5.2 18 5.2 C13.2 5.2 10 7.5 9.5 14.2 Z",
        "M8.8 15 C8.2 22 9.5 28.5 11.4 33 L24.6 33 C26.5 28.5 27.8 22 27.2 15 C26.6 7.6 22.8 5.2 18 5.2 C13.2 5.2 9.4 7.6 8.8 15 Z",
      ];
      svg.appendChild(svgEl("path", { d: backHairPaths[styleIdx], fill: pal.hair }));
    } else {
      const maleBack = isNarrator
        ? "M10.8 14.5 C10.6 9 13.5 5.6 18 5.6 C22.5 5.6 25.4 9 25.2 14.5 C25 18 24 20.5 22.5 21.5 L13.5 21.5 C12 20.5 11 18 10.8 14.5 Z"
        : "M10.4 14.8 C10 8.8 13.2 5.4 18 5.4 C22.8 5.4 26 8.8 25.6 14.8 C25.4 18.2 24.4 20.4 23 21.6 L13 21.6 C11.6 20.4 10.6 18.2 10.4 14.8 Z";
      svg.appendChild(svgEl("path", { d: maleBack, fill: pal.hair }));
    }

    // Shoulders & tailored blazer/collar silhouette
    svg.appendChild(svgEl("path", {
      d: "M5.5 36 C6.5 28.5 11 25.2 18 25.2 C25 25.2 29.5 28.5 30.5 36 Z",
      fill: pal.coat,
    }));
    // Crisp white collar V-neck
    svg.appendChild(svgEl("path", {
      d: "M14.2 25.3 L18 32.4 L21.8 25.3 Z",
      fill: "#FFFFFF",
    }));
    // Tie / ribbon accent
    if (isFemale) {
      svg.appendChild(svgEl("path", {
        d: "M16.2 28.2 L18 29.6 L19.8 28.2 L19.3 31.2 L18 30.2 L16.7 31.2 Z",
        fill: pal.accent,
      }));
    } else {
      svg.appendChild(svgEl("path", {
        d: "M17.1 26.8 L18.9 26.8 L19.4 33 L18 34.4 L16.6 33 Z",
        fill: pal.accent,
      }));
    }

    // Neck + subtle chin shadow
    svg.appendChild(svgEl("rect", { x: 15.8, y: 20.6, width: 4.4, height: 5.4, rx: 2, fill: pal.shade }));
    // Ears
    svg.appendChild(svgEl("circle", { cx: 11.8, cy: 16.4, r: 1.4, fill: pal.skin }));
    svg.appendChild(svgEl("circle", { cx: 24.2, cy: 16.4, r: 1.4, fill: pal.skin }));

    // Anime head contour
    svg.appendChild(svgEl("path", {
      d: "M12.1 13.8 C12.1 9.6 23.9 9.6 23.9 13.8 C23.9 18.2 21.6 21.8 18 22.1 C14.4 21.8 12.1 18.2 12.1 13.8 Z",
      fill: pal.skin,
    }));

    // Soft anime eyes + catchlights
    svg.appendChild(svgEl("ellipse", { cx: 15.2, cy: 16.4, rx: 1.05, ry: isFemale ? 1.25 : 1.05, fill: "#232634" }));
    svg.appendChild(svgEl("ellipse", { cx: 20.8, cy: 16.4, rx: 1.05, ry: isFemale ? 1.25 : 1.05, fill: "#232634" }));
    svg.appendChild(svgEl("circle", { cx: 14.85, cy: 15.95, r: 0.38, fill: "#FFFFFF" }));
    svg.appendChild(svgEl("circle", { cx: 20.45, cy: 15.95, r: 0.38, fill: "#FFFFFF" }));

    // Gentle blush & calm expression
    if (isFemale) {
      svg.appendChild(svgEl("ellipse", { cx: 13.8, cy: 18.1, rx: 1.1, ry: 0.55, fill: "#F48FB1", opacity: "0.38" }));
      svg.appendChild(svgEl("ellipse", { cx: 22.2, cy: 18.1, rx: 1.1, ry: 0.55, fill: "#F48FB1", opacity: "0.38" }));
    }
    svg.appendChild(svgEl("path", {
      d: isFemale ? "M16.7 19.6 Q18 20.5 19.3 19.6" : "M16.9 19.8 Q18 20.2 19.1 19.8",
      fill: "none",
      stroke: "#9A6B5C",
      "stroke-width": "0.85",
      "stroke-linecap": "round",
    }));

    // Stylized front bangs / side locks
    if (isFemale) {
      const femaleBangs = [
        "M11.2 14.5 C11.5 9.6 14.2 7.2 18 7.2 C21.8 7.2 24.5 9.6 24.8 14.5 C23.6 12.6 22.2 11.4 20.8 12.8 C19.5 11.2 17.8 11 16.4 13 C15 11.2 13 11.8 11.2 14.5 Z",
        "M11.2 15.2 C11.4 9.5 14.2 7.2 18 7.2 C21.8 7.2 24.6 9.5 24.8 15.2 C23.2 13 21.8 10.8 19.6 11.4 C17.6 11.9 15.2 12.8 11.2 15.2 Z",
        "M11.1 14.8 C11.4 9.6 14.2 7.2 18 7.2 C21.8 7.2 24.6 9.6 24.9 14.8 C23.8 13.2 22.4 11.8 21.2 11.8 C19.8 11.8 18.8 13.5 18 13.5 C17.2 13.5 16.2 11.8 14.8 11.8 C13.6 11.8 12.2 13.2 11.1 14.8 Z",
      ];
      svg.appendChild(svgEl("path", { d: femaleBangs[styleIdx], fill: pal.hair }));
      // Framing side strands
      svg.appendChild(svgEl("path", {
        d: "M11 13.6 C10.6 18 11.1 21.6 12.3 23.8 C11.8 20.6 12 17.5 12.4 14.2 Z M25 13.6 C25.4 18 24.9 21.6 23.7 23.8 C24.2 20.6 24 17.5 23.6 14.2 Z",
        fill: pal.hair,
      }));
    } else if (isNarrator) {
      svg.appendChild(svgEl("path", {
        d: "M11.4 14.2 C11.5 9.2 14.2 6.8 18 6.8 C21.8 6.8 24.5 9.2 24.6 14.2 C23.4 12.2 21.2 10.6 18.2 10.6 C15.2 10.6 12.8 12 11.4 14.2 Z",
        fill: pal.hair,
      }));
    } else {
      const maleBangs = [
        "M11.2 14.6 C11.3 9.2 14 6.8 18 6.8 C22 6.8 24.7 9.2 24.8 14.6 C23.4 12.6 22 11.4 20.6 13.2 C19.4 11.4 17.6 11.2 16 13.4 C14.6 11.6 12.8 12.2 11.2 14.6 Z",
        "M11.2 14.2 C11.2 8.8 14.2 6.5 18 6.5 C21.8 6.5 24.8 8.8 24.8 14.2 C23.5 11.8 21.5 10.2 18.4 11.5 C16.2 10.4 13.5 11.4 11.2 14.2 Z",
        "M11.1 14.4 C11.4 9.2 14.2 6.8 18 6.8 C21.8 6.8 24.6 9.2 24.9 14.4 C23.2 12.8 20.6 11.2 18 12.6 C15.4 11.2 12.8 12.8 11.1 14.4 Z",
      ];
      svg.appendChild(svgEl("path", { d: maleBangs[styleIdx], fill: pal.hair }));
    }

    // Subtle crisp circular border
    svg.appendChild(svgEl("circle", { cx: 18, cy: 18, r: 17.5, fill: "none", stroke: pal.ring, "stroke-width": "1" }));

    const wrap = document.createElement("span");
    wrap.className = "avatar-circle";
    wrap.appendChild(svg);
    return wrap;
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

  function createPlayTriangleSvg() {
    const svg = svgEl("svg", {
      viewBox: "0 0 12 12",
      width: 11,
      height: 11,
      "aria-hidden": "true",
      fill: "currentColor",
    });
    svg.appendChild(svgEl("polygon", { points: "2.5,1.5 10.5,6 2.5,10.5" }));
    return svg;
  }

  function createEmptyBookSvg() {
    const svg = svgEl("svg", {
      viewBox: "0 0 24 24",
      width: 34,
      height: 34,
      "aria-hidden": "true",
      class: "reader-empty-icon",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "1.6",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
    });
    svg.appendChild(svgEl("path", { d: "M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z" }));
    svg.appendChild(svgEl("path", { d: "M4 5.5v16" }));
    svg.appendChild(svgEl("path", { d: "M9 8h7M9 12h5" }));
    return svg;
  }

  const els = {
    scroll: null,
    blockerBar: null,
    emptyBox: null,
    spacerTop: null,
    cardsHost: null,
    spacerBottom: null,
  };

  let callbacks = {
    apiRequest: null,
    onPlaySpan: null,
    onRunContinue: null,
    onRepairSpeakers: null,
    onOpenCreate: null,
    onSentenceMutated: null,
    showToast: null,
  };

  const state = {
    projectId: null,
    chapterId: null,
    chapter: null,
    detail: null,
    editionLanguage: "",
    editionMode: "",
    readerRevision: "",
    translationState: "none",
    translatedCount: 0,
    totalCount: 0,
    totalPages: 0,
    pages: new Map(), // LRU-bounded pageIndex -> { cards: [], count: number }
    pageHeights: new Map(), // pageIndex -> measured DOM height (px)
    avgCardHeight: DEFAULT_CARD_HEIGHT,
    lastMeasureWidth: 0,
    mountedPages: [], // sorted contiguous list of mounted page indices (max 3)
    inFlightPages: new Map(), // pageIndex -> Promise<entry|null>
    abortController: null,
    loadSeq: 0,
    windowSeq: 0,
    cueSeq: 0,
    reloadingRevision: false,
    activeSpanId: null,
    timingAvailable: false,
    audioAvailable: false,
    cuesBySpanId: new Map(),
    scrollScheduled: false,
    scrollFollowupCount: 0,
    resizeObserver: null,
    resizeScheduled: false,
    emptyView: null,
    // Per-sentence inline edit & preview state
    editingSpanId: null,
    editingDraft: "",
    savingSpanId: null,
    cardErrors: new Map(),
    previewSpanId: null,
    previewStatus: "idle",
    previewReqSeq: 0,
    previewAbort: null,
    previewAudioEl: null,
    mainAudioBound: false,
  };

  function getDetailEditionLanguage(detail) {
    const raw = detail && detail.edition && typeof detail.edition.language === "string"
      ? detail.edition.language.trim().toLowerCase()
      : "";
    return raw;
  }

  function getDetailEditionMode(detail) {
    const raw = detail && detail.edition && typeof detail.edition.mode === "string"
      ? detail.edition.mode.trim().toLowerCase()
      : "";
    return raw;
  }

  function isOriginalReadingMode() {
    const m = String(state.editionMode || "").trim().toLowerCase();
    return m === "original" || m === "read_original" || m === "source";
  }

  function isCardNeedsReview(card) {
    if (!card || typeof card !== "object") return false;
    return Boolean(
      card.needs_review ||
      card.manual_stale ||
      card.stale_manual ||
      card.review_required ||
      card.review_state === "needs_review" ||
      (card.edited && card.stale),
    );
  }

  function isCardEdited(card) {
    if (!card || typeof card !== "object") return false;
    return Boolean(
      card.edited ||
      card.is_edited ||
      card.is_manual ||
      card.manual_edit ||
      card.source === "manual",
    );
  }

  function getCardGeneratedCandidate(card) {
    if (!card || typeof card !== "object") return "";
    const raw = card.generated_text ?? card.candidate_text ?? card.new_text ?? "";
    return typeof raw === "string" ? raw.trim() : "";
  }

  function isCardEditable(card) {
    if (!card || card.span_id === null || card.span_id === undefined) return false;
    if (card.editable === false) return false;
    return Boolean(state.editionLanguage || card.editable === true || isCardNeedsReview(card) || isCardEdited(card));
  }

  function ensurePreviewAudio() {
    if (state.previewAudioEl) return state.previewAudioEl;
    if (typeof document === "undefined") return null;
    const audio = document.createElement("audio");
    audio.className = "reader-preview-audio";
    audio.preload = "none";
    audio.hidden = true;
    state.previewAudioEl = audio;
    return audio;
  }

  function pauseMainPlayerForSentencePreview() {
    if (typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (mainAudio && !mainAudio.paused && typeof mainAudio.pause === "function") {
      try {
        mainAudio.pause();
      } catch (_err) {
        // Ignore pause errors.
      }
    }
  }

  function bindMainAudioSentenceGuard() {
    if (state.mainAudioBound || typeof document === "undefined") return;
    const mainAudio = document.getElementById("audio-player");
    if (!mainAudio || typeof mainAudio.addEventListener !== "function") return;
    mainAudio.addEventListener("play", () => {
      if (state.previewStatus !== "idle") {
        stopSentencePreview();
        renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      }
    });
    state.mainAudioBound = true;
  }

  function stopSentencePreview() {
    state.previewReqSeq += 1;
    if (state.previewAbort) {
      try {
        state.previewAbort.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      state.previewAbort = null;
    }
    if (state.previewAudioEl) {
      try {
        if (typeof state.previewAudioEl.pause === "function") state.previewAudioEl.pause();
        if (typeof state.previewAudioEl.removeAttribute === "function") {
          state.previewAudioEl.removeAttribute("src");
        } else {
          state.previewAudioEl.src = "";
        }
        if (typeof state.previewAudioEl.load === "function") state.previewAudioEl.load();
      } catch (_err) {
        // Ignore audio reset errors.
      }
    }
    state.previewSpanId = null;
    state.previewStatus = "idle";
  }

  function updateCachedCard(spanId, updater) {
    for (const entry of state.pages.values()) {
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

  async function mutateCardSentence(card, action, explicitText = undefined) {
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
        state.cardErrors.set(spanId, t("Nội dung câu không được để trống."));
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
      state.savingSpanId = null;
      if (state.editingSpanId === spanId) {
        state.editingSpanId = null;
        state.editingDraft = "";
      }
      if (resp && typeof resp.reader_revision === "string" && resp.reader_revision) {
        state.readerRevision = resp.reader_revision;
      }
      const updatedObj = (resp && (resp.card || resp.sentence || resp.row)) || null;
      const flatPatch = !updatedObj && resp && typeof resp === "object" ? resp : null;
      updateCachedCard(spanId, (prev) => {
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
          next.text = body.text;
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
          const cand = getCardGeneratedCandidate(prev);
          if (cand) next.text = cand;
          next.audio_stale = true;
        }
        return next;
      });
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      if (typeof callbacks.showToast === "function") {
        const msg = action === "keep"
          ? t("Đã giữ bản sửa tay cho câu này.")
          : (action === "generated"
            ? t("Đã áp dụng bản dịch mới cho câu này.")
            : t("Đã lưu câu đã sửa. Chương được đánh dấu Cần tạo lại audio."));
        callbacks.showToast(msg, "success");
      }
      if (typeof callbacks.onSentenceMutated === "function") {
        callbacks.onSentenceMutated(resp);
      }
      return resp;
    } catch (err) {
      state.savingSpanId = null;
      if (err && err.code === "stale_revision" && state.chapter) {
        state.cardErrors.set(spanId, err.message || t("Nội dung chương vừa thay đổi. Đang đồng bộ lại trước khi lưu."));
        await loadChapter({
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
      state.cardErrors.set(spanId, (err && err.message) || t("Không thể cập nhật câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return null;
    }
  }

  async function previewCardSentence(card) {
    if (!callbacks.apiRequest || !state.projectId || !state.chapterId || !card || card.span_id === null || card.span_id === undefined) {
      return;
    }
    const spanId = card.span_id;
    if (state.previewSpanId === spanId && state.previewStatus !== "idle") {
      stopSentencePreview();
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return;
    }
    const textToHear = state.editingSpanId === spanId
      ? String(state.editingDraft || "").trim()
      : String(card.text || "").trim();
    if (!textToHear) {
      state.cardErrors.set(spanId, t("Chưa có nội dung để nghe thử câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return;
    }

    stopSentencePreview();
    state.cardErrors.delete(spanId);
    const reqSeq = ++state.previewReqSeq;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    state.previewAbort = ctrl;
    state.previewSpanId = spanId;
    state.previewStatus = "loading";
    renderMountedWindow({ preserveScroll: true, forceRebuild: true });

    const runNum = state.detail && Number.isInteger(state.detail.active_run_number) && state.detail.active_run_number > 0
      ? state.detail.active_run_number
      : 1;
    const body = {
      language: state.editionLanguage || (card && card.language) || "vi",
      text: textToHear,
      expected_revision: (card && card.edit_revision) || state.readerRevision || "",
      expected_run_number: runNum,
    };
    if (state.chapter && Number.isInteger(state.chapter.volume_id) && state.chapter.volume_id > 0) {
      body.volume_id = state.chapter.volume_id;
    }

    let payload = null;
    try {
      payload = await callbacks.apiRequest(
        `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/sentences/${encodeURIComponent(String(spanId))}/preview`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: ctrl ? ctrl.signal : undefined,
        },
      );
    } catch (err) {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewAbort = null;
      if (err && err.name === "AbortError") return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.cardErrors.set(spanId, (err && err.message) || t("Không thể tạo âm thanh nghe thử cho câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return;
    }

    if (reqSeq !== state.previewReqSeq) return;
    state.previewAbort = null;
    const audioUrl = payload && typeof payload.audio_url === "string"
      ? payload.audio_url
      : (payload && typeof payload.url === "string" ? payload.url : "");
    if (!audioUrl || !audioUrl.startsWith("/api/")) {
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.cardErrors.set(spanId, t("Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return;
    }

    const audio = ensurePreviewAudio();
    if (!audio) {
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.cardErrors.set(spanId, t("Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      return;
    }
    if (els.scroll && audio.parentNode !== els.scroll && typeof els.scroll.appendChild === "function") {
      els.scroll.appendChild(audio);
    }
    pauseMainPlayerForSentencePreview();
    bindMainAudioSentenceGuard();

    audio.onended = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    };
    audio.onerror = () => {
      if (reqSeq !== state.previewReqSeq) return;
      state.previewSpanId = null;
      state.previewStatus = "idle";
      state.cardErrors.set(spanId, t("Không phát được âm thanh nghe thử của câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    };

    audio.src = audioUrl;
    state.previewStatus = "playing";
    renderMountedWindow({ preserveScroll: true, forceRebuild: true });

    try {
      const playRes = typeof audio.play === "function" ? audio.play() : null;
      if (playRes && typeof playRes.then === "function") {
        await playRes;
      }
    } catch (err) {
      if (reqSeq !== state.previewReqSeq) return;
      if (err && err.name === "AbortError") return;
      stopSentencePreview();
      state.cardErrors.set(spanId, t("Trình duyệt không thể phát âm thanh nghe thử câu này."));
      renderMountedWindow({ preserveScroll: true, forceRebuild: true });
    }
  }

  function abortPending() {
    if (state.abortController) {
      try {
        state.abortController.abort();
      } catch (_err) {
        // Ignore abort errors.
      }
      state.abortController = null;
    }
    state.inFlightPages.clear();
    state.reloadingRevision = false;
  }

  function clearCardsDom() {
    if (els.cardsHost) els.cardsHost.textContent = "";
    if (els.spacerTop) els.spacerTop.style.height = "0px";
    if (els.spacerBottom) els.spacerBottom.style.height = "0px";
  }

  const isReducedMotion = () => Boolean(
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  const pageRange = (start, end) => Array.from({ length: Math.max(0, end - start + 1) }, (_, i) => start + i);
  const isContiguousWindow = (pages) => (
    Array.isArray(pages) &&
    pages.length > 0 &&
    pages.length <= MAX_MOUNTED_PAGES &&
    pages.every((p, i) => i === 0 || p === pages[i - 1] + 1)
  );
  const samePages = (a, b) => a.length === b.length && a.every((p, i) => p === b[i]);

  function cachePage(pageIdx, cards, pinnedPages = []) {
    const entry = cards !== undefined ? { cards, count: cards.length } : (state.pages.get(pageIdx) || null);
    if (!entry) return null;
    state.pages.delete(pageIdx);
    state.pages.set(pageIdx, entry);
    if (state.pages.size > MAX_CACHED_PAGES) {
      const pinned = new Set([...state.mountedPages, ...pinnedPages]);
      for (const key of Array.from(state.pages.keys())) {
        if (state.pages.size <= MAX_CACHED_PAGES) break;
        if (!pinned.has(key)) state.pages.delete(key);
      }
    }
    return entry;
  }

  function planWindow(reqFirst, reqLast, centerPage, visFirst = reqFirst, visLast = reqLast) {
    if (state.totalPages <= 0) return [];
    const centered = (target) => {
      const c = Math.max(0, Math.min(state.totalPages - 1, target));
      const size = Math.min(MAX_MOUNTED_PAGES, state.totalPages);
      const end = Math.min(state.totalPages - 1, Math.max(0, c - Math.floor(size / 2)) + size - 1);
      return pageRange(Math.max(0, end - size + 1), end);
    };
    let first = Math.max(0, Math.min(state.totalPages - 1, reqFirst));
    let last = Math.max(first, Math.min(state.totalPages - 1, reqLast));
    if (last - first + 1 > MAX_MOUNTED_PAGES) {
      const cWin = centered(centerPage);
      first = cWin[0];
      last = cWin[cWin.length - 1];
    }
    if (!isContiguousWindow(state.mountedPages)) return centered(centerPage);
    const curFirst = state.mountedPages[0];
    const curLast = state.mountedPages[state.mountedPages.length - 1];
    if (curFirst <= first && curLast >= last) return state.mountedPages.slice();
    if (curFirst <= last + 1 && first <= curLast + 1) {
      const uStart = Math.min(curFirst, first);
      const uEnd = Math.max(curLast, last);
      const next = (uEnd - uStart + 1 <= MAX_MOUNTED_PAGES)
        ? pageRange(uStart, uEnd)
        : (last > curLast
          ? pageRange(Math.max(0, last - MAX_MOUNTED_PAGES + 1), last)
          : pageRange(first, Math.min(state.totalPages - 1, first + MAX_MOUNTED_PAGES - 1)));
      if (visFirst >= next[0] && visLast <= next[next.length - 1]) return next;
    }
    return centered(centerPage);
  }

  function cachedContiguousRun(pages, anchorPage) {
    const sorted = Array.from(new Set(pages || [])).sort((a, b) => a - b);
    if (sorted.length === 0) return [];
    const seed = state.pages.has(anchorPage) ? anchorPage : sorted.find((p) => state.pages.has(p));
    if (seed === undefined) return [];
    let start = seed;
    let end = seed;
    while (start - 1 >= sorted[0] && state.pages.has(start - 1) && (end - start + 2) <= MAX_MOUNTED_PAGES) start -= 1;
    while (end + 1 <= sorted[sorted.length - 1] && state.pages.has(end + 1) && (end - start + 2) <= MAX_MOUNTED_PAGES) end += 1;
    return pageRange(start, end);
  }

  function isActionDisabled(el) {
    return Boolean(
      el.disabled ||
      (typeof el.hasAttribute === "function" && el.hasAttribute("disabled")) ||
      (typeof el.getAttribute === "function" && el.getAttribute("aria-disabled") === "true"),
    );
  }

  function createReaderActionButton({ label, className, variant, onClick }) {
    const useSakugaHost = Boolean(
      typeof window !== "undefined" &&
      window.customElements &&
      typeof window.customElements.get === "function" &&
      window.customElements.get("sakuga-button"),
    );
    const control = document.createElement(useSakugaHost ? "sakuga-button" : "button");
    if (useSakugaHost) {
      if (variant === "secondary") control.setAttribute("variant", "secondary");
    } else {
      control.type = "button";
    }
    control.className = className;
    control.textContent = label;
    control.addEventListener("click", (ev) => {
      if (isActionDisabled(control)) return;
      onClick(ev);
    });
    return control;
  }

  function renderBlockerBar(chapter) {
    if (!els.blockerBar) return;
    els.blockerBar.textContent = "";
    const blocker = chapter && chapter.blocker;
    if (!blocker || blocker.code !== "dialogue_narrator_speaker") {
      els.blockerBar.hidden = true;
      return;
    }
    const copy = document.createElement("div");
    copy.className = "reader-blocker-copy";
    copy.textContent = formatBlockerMessage(blocker);

    const actionBtn = createReaderActionButton({
      label: t("Sửa người nói chương này"),
      className: "reader-blocker-btn",
      variant: "secondary",
      onClick: () => {
        if (typeof callbacks.onRepairSpeakers === "function" && state.projectId && chapter) {
          callbacks.onRepairSpeakers(state.projectId, chapter.id);
        }
      },
    });

    els.blockerBar.appendChild(copy);
    els.blockerBar.appendChild(actionBtn);
    els.blockerBar.hidden = false;
  }

  function renderEmptyBox({ title, copy, actionLabel = "", onAction = null }) {
    if (!els.emptyBox) return;
    els.emptyBox.textContent = "";
    els.emptyBox.appendChild(createEmptyBookSvg());

    const h = document.createElement("h2");
    h.className = "reader-empty-title";
    h.textContent = title;
    els.emptyBox.appendChild(h);

    const p = document.createElement("p");
    p.className = "reader-empty-copy";
    p.textContent = copy;
    els.emptyBox.appendChild(p);

    if (actionLabel && typeof onAction === "function") {
      const actions = document.createElement("div");
      actions.className = "reader-empty-actions";
      const actionBtn = createReaderActionButton({
        label: actionLabel,
        className: "reader-empty-action-btn",
        variant: "primary",
        onClick: onAction,
      });
      actions.appendChild(actionBtn);
      els.emptyBox.appendChild(actions);
    }

    els.emptyBox.hidden = false;
  }

  function estimatePageHeight(pageIdx) {
    const measured = state.pageHeights.get(pageIdx);
    if (typeof measured === "number" && measured > 0) return measured;
    const cached = state.pages.get(pageIdx);
    const count = (cached && Array.isArray(cached.cards) && cached.cards.length > 0)
      ? cached.cards.length
      : Math.min(PAGE_SIZE, Math.max(1, state.totalCount - pageIdx * PAGE_SIZE));
    return count * state.avgCardHeight;
  }

  function locatePageAtY(y) {
    const clampedY = Math.max(0, y);
    let top = 0;
    for (let p = 0; p < state.totalPages; p += 1) {
      const height = estimatePageHeight(p);
      if (clampedY < top + height || p === state.totalPages - 1) {
        return { page: p, top, height };
      }
      top += height;
    }
    return { page: 0, top: 0, height: estimatePageHeight(0) };
  }

  function buildCardElement(card) {
    const article = document.createElement("article");
    article.className = "reader-card";
    article.dataset.spanId = String(card.span_id);
    article.dataset.ordinal = String(card.ordinal);
    if (state.activeSpanId !== null && card.span_id === state.activeSpanId) {
      article.classList.add("is-active-cue");
    }

    const head = document.createElement("div");
    head.className = "reader-card-head";

    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "card-play-btn";
    playBtn.setAttribute("aria-label", t("Phát câu {index}", { index: uiNumber(card.ordinal + 1) }));
    const hasCue = state.timingAvailable && state.cuesBySpanId.has(card.span_id);
    playBtn.disabled = !hasCue && !state.audioAvailable;
    playBtn.title = hasCue
      ? t("Phát đúng đoạn này")
      : (state.audioAvailable ? t("Phát âm thanh chương") : t("Chưa có âm thanh cho chương này"));
    playBtn.appendChild(createPlayTriangleSvg());
    playBtn.addEventListener("click", () => {
      if (typeof callbacks.onPlaySpan === "function") {
        callbacks.onPlaySpan(card.span_id, card.ordinal);
      }
    });

    const speakerPill = document.createElement("span");
    speakerPill.className = "speaker-pill";
    const pillText = document.createElement("span");
    pillText.className = "speaker-pill-text";
    pillText.textContent = formatCardSpeakerText(card);
    speakerPill.appendChild(pillText);

    const playWrap = document.createElement("sakuga-action");
    playWrap.className = "card-play-action";
    playWrap.setAttribute("variant", "ghost");
    playWrap.setAttribute("size", "xs");
    playWrap.appendChild(playBtn);

    head.appendChild(playWrap);
    head.appendChild(speakerPill);

    const body = document.createElement("p");
    body.className = "reader-card-text";
    body.textContent = card.text || "";
    const textLang = (card && card.language) || state.editionLanguage || "";
    if (textLang) {
      body.setAttribute("lang", textLang);
    }

    article.appendChild(head);
    const spanId = card.span_id;
    const isEditingThis = spanId !== null && spanId !== undefined && state.editingSpanId === spanId;
    const isSavingThis = spanId !== null && spanId !== undefined && state.savingSpanId === spanId;
    const needsReview = isCardNeedsReview(card);
    const edited = isCardEdited(card);

    if (isEditingThis) {
      const editBox = document.createElement("div");
      editBox.className = "reader-edit-box";
      const textarea = document.createElement("textarea");
      textarea.className = "reader-edit-textarea";
      textarea.rows = 3;
      textarea.value = state.editingDraft;
      textarea.disabled = isSavingThis;
      if (textLang) textarea.setAttribute("lang", textLang);
      textarea.setAttribute("aria-label", t("Chỉnh sửa nội dung câu"));
      textarea.addEventListener("input", () => {
        state.editingDraft = textarea.value;
      });
      editBox.appendChild(textarea);

      const editActions = document.createElement("div");
      editActions.className = "reader-edit-actions";

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "reader-sentence-btn is-primary";
      saveBtn.dataset.readerSentenceAction = "save";
      saveBtn.disabled = isSavingThis;
      saveBtn.textContent = isSavingThis ? t("Đang lưu…") : t("Lưu câu");
      saveBtn.addEventListener("click", () => mutateCardSentence(card, "save", textarea.value));

      const previewDraftBtn = document.createElement("button");
      previewDraftBtn.type = "button";
      previewDraftBtn.className = "reader-sentence-btn";
      previewDraftBtn.dataset.readerSentenceAction = "preview";
      previewDraftBtn.disabled = isSavingThis;
      previewDraftBtn.textContent = state.previewSpanId === spanId && state.previewStatus !== "idle"
        ? t("Dừng nghe câu")
        : t("Nghe câu đã sửa");
      previewDraftBtn.addEventListener("click", () => previewCardSentence(card));

      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "reader-sentence-btn";
      cancelBtn.dataset.readerSentenceAction = "cancel";
      cancelBtn.disabled = isSavingThis;
      cancelBtn.textContent = t("Hủy");
      cancelBtn.addEventListener("click", () => {
        state.editingSpanId = null;
        state.editingDraft = "";
        state.cardErrors.delete(spanId);
        renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      });

      editActions.appendChild(saveBtn);
      editActions.appendChild(previewDraftBtn);
      editActions.appendChild(cancelBtn);
      editBox.appendChild(editActions);
      article.appendChild(editBox);
    } else {
      article.appendChild(body);
    }

    if (needsReview && !isEditingThis) {
      const reviewBox = document.createElement("div");
      reviewBox.className = "reader-review-box";
      reviewBox.setAttribute("role", "status");
      const note = document.createElement("p");
      note.className = "reader-review-note";
      note.textContent = t("Nguyên tác của câu này đã thay đổi sau lần sửa tay. Chọn giữ bản sửa hoặc nhận bản dịch mới.");
      reviewBox.appendChild(note);
      const candidate = getCardGeneratedCandidate(card);
      if (candidate) {
        const candP = document.createElement("p");
        candP.className = "reader-review-candidate";
        if (textLang) candP.setAttribute("lang", textLang);
        candP.textContent = t("Bản dịch mới: {text}", { text: candidate });
        reviewBox.appendChild(candP);
      }
      const reviewActions = document.createElement("div");
      reviewActions.className = "reader-review-actions";

      const keepBtn = document.createElement("button");
      keepBtn.type = "button";
      keepBtn.className = "reader-sentence-btn is-primary";
      keepBtn.dataset.readerSentenceAction = "keep";
      keepBtn.disabled = isSavingThis;
      keepBtn.textContent = t("Giữ bản sửa");
      keepBtn.addEventListener("click", () => mutateCardSentence(card, "keep"));

      const acceptBtn = document.createElement("button");
      acceptBtn.type = "button";
      acceptBtn.className = "reader-sentence-btn";
      acceptBtn.dataset.readerSentenceAction = "generated";
      acceptBtn.disabled = isSavingThis;
      acceptBtn.textContent = t("Nhận bản dịch mới");
      acceptBtn.addEventListener("click", () => mutateCardSentence(card, "generated"));

      reviewActions.appendChild(keepBtn);
      reviewActions.appendChild(acceptBtn);
      reviewBox.appendChild(reviewActions);
      article.appendChild(reviewBox);
    }

    if (isCardEditable(card) && !isEditingThis) {
      const footer = document.createElement("div");
      footer.className = "reader-card-footer";
      if (needsReview) {
        const chip = document.createElement("span");
        chip.className = "reader-status-chip is-review";
        chip.textContent = t("Cần xem lại");
        footer.appendChild(chip);
      } else if (edited) {
        const chip = document.createElement("span");
        chip.className = "reader-status-chip is-edited";
        chip.textContent = t("Đã sửa tay");
        footer.appendChild(chip);
      }
      if (card.audio_stale || card.must_rebuild || card.needs_rebuild) {
        const chip = document.createElement("span");
        chip.className = "reader-status-chip is-rebuild";
        chip.textContent = t("Cần tạo lại");
        footer.appendChild(chip);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "reader-sentence-btn";
      editBtn.dataset.readerSentenceAction = "edit";
      editBtn.disabled = isSavingThis;
      editBtn.textContent = t("Sửa câu");
      editBtn.addEventListener("click", () => {
        state.editingSpanId = spanId;
        state.editingDraft = card.text || "";
        state.cardErrors.delete(spanId);
        renderMountedWindow({ preserveScroll: true, forceRebuild: true });
      });
      footer.appendChild(editBtn);

      const isPreviewingThis = state.previewSpanId === spanId && state.previewStatus !== "idle";
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.className = "reader-sentence-btn";
      previewBtn.dataset.readerSentenceAction = "preview";
      previewBtn.disabled = isSavingThis;
      previewBtn.textContent = isPreviewingThis
        ? (state.previewStatus === "loading" ? t("Đang tạo mẫu…") : t("Dừng nghe câu"))
        : t("Nghe thử câu");
      previewBtn.addEventListener("click", () => previewCardSentence(card));
      footer.appendChild(previewBtn);

      article.appendChild(footer);
    }

    const cardErr = spanId !== null && spanId !== undefined ? state.cardErrors.get(spanId) : "";
    if (cardErr) {
      const errP = document.createElement("p");
      errP.className = "reader-card-error";
      errP.setAttribute("role", "alert");
      errP.textContent = cardErr;
      article.appendChild(errP);
    }
    return article;
  }

  function updateSpacersAndMetrics() {
    if (!els.cardsHost || !els.spacerTop || !els.spacerBottom) return;
    let totalH = 0;
    let totalCards = 0;
    for (const grp of Array.from(els.cardsHost.children || [])) {
      const pIdx = grp && grp.dataset ? Number(grp.dataset.page) : NaN;
      if (!Number.isInteger(pIdx) || pIdx < 0 || typeof grp.getBoundingClientRect !== "function") continue;
      const rect = grp.getBoundingClientRect();
      if (rect && rect.height > 0) state.pageHeights.set(pIdx, rect.height);
      if (rect && rect.width > 0) state.lastMeasureWidth = rect.width;
    }
    for (const [pIdx, h] of state.pageHeights.entries()) {
      if (!(h > 0)) continue;
      const cnt = Math.min(PAGE_SIZE, Math.max(1, state.totalCount - pIdx * PAGE_SIZE));
      totalH += h;
      totalCards += cnt;
    }
    state.avgCardHeight = (totalCards > 0 && totalH > 0) ? (totalH / totalCards) : DEFAULT_CARD_HEIGHT;

    if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
      els.spacerTop.style.height = "0px";
      els.spacerBottom.style.height = "0px";
      return;
    }
    let topH = 0;
    for (let p = 0; p < state.mountedPages[0]; p += 1) topH += estimatePageHeight(p);
    let bottomH = 0;
    for (let p = state.mountedPages[state.mountedPages.length - 1] + 1; p < state.totalPages; p += 1) bottomH += estimatePageHeight(p);
    els.spacerTop.style.height = `${Math.round(topH)}px`;
    els.spacerBottom.style.height = `${Math.round(bottomH)}px`;
  }

  function renderMountedWindow({ preserveScroll = false, targetPage = null, targetFrac = null, forceRebuild = false } = {}) {
    if (!els.cardsHost || !els.spacerTop || !els.spacerBottom) return;
    if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
      clearCardsDom();
      return;
    }

    state.mountedPages.sort((a, b) => a - b);
    if (!isContiguousWindow(state.mountedPages)) {
      state.mountedPages = cachedContiguousRun(state.mountedPages, targetPage ?? state.mountedPages[0]);
      if (state.mountedPages.length === 0) {
        clearCardsDom();
        return;
      }
    }

    const keepSet = new Set(state.mountedPages);
    let anchor = null;
    if (preserveScroll && !forceRebuild && els.scroll && typeof els.scroll.getBoundingClientRect === "function") {
      const sRect = els.scroll.getBoundingClientRect();
      let bestDist = Infinity;
      for (const grp of Array.from(els.cardsHost.children || [])) {
        const pIdx = grp && grp.dataset ? Number(grp.dataset.page) : NaN;
        if (!keepSet.has(pIdx) || typeof grp.getBoundingClientRect !== "function") continue;
        const r = grp.getBoundingClientRect();
        if (r.bottom > sRect.top && r.top < sRect.bottom) {
          anchor = { el: grp, beforeTop: r.top };
          break;
        }
        const dist = Math.min(Math.abs(r.top - sRect.top), Math.abs(r.bottom - sRect.top));
        if (dist < bestDist) {
          bestDist = dist;
          anchor = { el: grp, beforeTop: r.top };
        }
      }
    }

    let focusedSpanId = null;
    if (
      forceRebuild &&
      typeof document !== "undefined" &&
      document.activeElement &&
      typeof els.cardsHost.contains === "function" &&
      els.cardsHost.contains(document.activeElement) &&
      typeof document.activeElement.closest === "function"
    ) {
      focusedSpanId = document.activeElement.closest(".reader-card")?.dataset?.spanId ?? null;
    }

    const existingByPage = new Map();
    if (forceRebuild) {
      els.cardsHost.textContent = "";
    } else {
      for (const child of Array.from(els.cardsHost.children || [])) {
        const pIdx = child && child.dataset ? Number(child.dataset.page) : NaN;
        if (Number.isInteger(pIdx) && keepSet.has(pIdx) && !existingByPage.has(pIdx)) {
          existingByPage.set(pIdx, child);
        } else if (typeof els.cardsHost.removeChild === "function") {
          els.cardsHost.removeChild(child);
        }
      }
    }

    const desiredNodes = [];
    for (const pageIdx of state.mountedPages) {
      let node = existingByPage.get(pageIdx) || null;
      const entry = cachePage(pageIdx, undefined, state.mountedPages);
      if (!node) {
        if (!entry || !Array.isArray(entry.cards)) continue;
        node = document.createElement("div");
        node.className = "reader-page-group";
        node.dataset.page = String(pageIdx);
        for (const card of entry.cards) node.appendChild(buildCardElement(card));
      }
      desiredNodes.push(node);
    }

    for (let i = 0; i < desiredNodes.length; i += 1) {
      const node = desiredNodes[i];
      const currentAtI = els.cardsHost.children[i] || null;
      if (currentAtI !== node) {
        if (currentAtI && typeof els.cardsHost.insertBefore === "function") {
          els.cardsHost.insertBefore(node, currentAtI);
        } else {
          els.cardsHost.appendChild(node);
        }
      }
    }

    updateSpacersAndMetrics();

    if (preserveScroll && els.scroll) {
      if (anchor && typeof anchor.el.getBoundingClientRect === "function") {
        const delta = anchor.el.getBoundingClientRect().top - anchor.beforeTop;
        if (Number.isFinite(delta) && Math.abs(delta) > 0.5) {
          els.scroll.scrollTop = Math.max(0, els.scroll.scrollTop + delta);
        }
      } else if (
        targetPage !== null &&
        typeof els.scroll.getBoundingClientRect === "function" &&
        typeof els.cardsHost.getBoundingClientRect === "function"
      ) {
        const sRect = els.scroll.getBoundingClientRect();
        const cRect = els.cardsHost.getBoundingClientRect();
        if (sRect.height > 0 && cRect.height > 0 && (cRect.bottom <= sRect.top + 24 || cRect.top >= sRect.bottom - 24)) {
          const targetEl = desiredNodes.find((n) => Number(n.dataset.page) === targetPage) || desiredNodes[0];
          if (targetEl && typeof targetEl.getBoundingClientRect === "function") {
            const tRect = targetEl.getBoundingClientRect();
            const groupTop = els.scroll.scrollTop + (tRect.top - sRect.top);
            const frac = Number.isFinite(targetFrac) ? Math.max(0, Math.min(0.95, targetFrac)) : 0;
            const maxScroll = Math.max(0, (els.scroll.scrollHeight || 0) - (els.scroll.clientHeight || 0));
            els.scroll.scrollTop = Math.max(0, Math.min(maxScroll, Math.round(groupTop + frac * tRect.height)));
          }
        }
      }
    }

    if (forceRebuild && focusedSpanId !== null && typeof els.cardsHost.querySelector === "function") {
      const targetBtn = els.cardsHost.querySelector(`.reader-card[data-span-id="${focusedSpanId}"] .card-play-btn`);
      if (targetBtn && typeof targetBtn.focus === "function") {
        try { targetBtn.focus({ preventScroll: true }); } catch (_err) { targetBtn.focus(); }
      }
    }
  }

  async function fetchPage(pageIdx, { seq, signal, pinnedPages = [] }) {
    if (pageIdx < 0 || (state.totalPages > 0 && pageIdx >= state.totalPages)) return null;
    if (state.pages.has(pageIdx)) return cachePage(pageIdx, undefined, pinnedPages);
    if (state.inFlightPages.has(pageIdx)) return state.inFlightPages.get(pageIdx);
    if (!callbacks.apiRequest || !state.projectId || !state.chapterId) return null;
    const promise = (async () => {
      try {
        const offset = pageIdx * PAGE_SIZE;
        const revQuery = offset > 0 && state.readerRevision
          ? `&reader_revision=${encodeURIComponent(state.readerRevision)}`
          : "";
        const langQuery = state.editionLanguage
          ? `&language=${encodeURIComponent(state.editionLanguage)}`
          : "";
        const url = `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/reader?offset=${offset}&limit=${PAGE_SIZE}${revQuery}${langQuery}`;
        const data = await callbacks.apiRequest(url, { signal });
        if (seq !== state.loadSeq) return null;
        return cachePage(pageIdx, Array.isArray(data.cards) ? data.cards : [], pinnedPages);
      } catch (err) {
        if (err && err.name === "AbortError") return null;
        if (err && err.code === "stale_revision" && seq === state.loadSeq && state.chapter && !state.reloadingRevision) {
          state.reloadingRevision = true;
          await loadChapter({
            projectId: state.projectId,
            chapter: state.chapter,
            detail: state.detail,
            audioAvailable: state.audioAvailable,
            timingAvailable: state.timingAvailable,
            cues: Array.from(state.cuesBySpanId.values()),
            preserveScroll: true,
          });
        }
        return null;
      } finally {
        if (state.inFlightPages.get(pageIdx) === promise) state.inFlightPages.delete(pageIdx);
      }
    })();
    state.inFlightPages.set(pageIdx, promise);
    return promise;
  }

  function computeScrollPlan() {
    if (!els.scroll || els.scroll.hidden || (els.scroll.classList && els.scroll.classList.contains("is-specialty-phase"))) {
      return null;
    }
    const clientH = els.scroll.clientHeight || 0;
    if (clientH <= 0) return null;
    let listOriginY = typeof els.spacerTop?.offsetTop === "number" ? els.spacerTop.offsetTop : 0;
    if (
      els.spacerTop &&
      typeof els.spacerTop.getBoundingClientRect === "function" &&
      typeof els.scroll.getBoundingClientRect === "function"
    ) {
      const sRect = els.scroll.getBoundingClientRect();
      if (sRect.height <= 0 || sRect.width <= 0) return null;
      listOriginY = (els.spacerTop.getBoundingClientRect().top - sRect.top) + els.scroll.scrollTop;
    }
    const viewTop = Math.max(0, els.scroll.scrollTop - listOriginY);
    const viewBottom = viewTop + clientH;
    const preload = Math.max(PRELOAD_MARGIN_MIN, Math.round(clientH * 0.75));
    const visFirst = locatePageAtY(viewTop).page;
    const visLast = locatePageAtY(Math.max(viewTop, viewBottom - 1)).page;
    const center = locatePageAtY(viewTop + clientH * 0.5);
    const nearFirst = locatePageAtY(Math.max(0, viewTop - preload)).page;
    const nearLast = locatePageAtY(viewBottom + preload).page;
    const pages = planWindow(nearFirst, nearLast, center.page, visFirst, visLast);
    const targetFrac = center.height > 0 ? Math.max(0, Math.min(0.95, (viewTop - center.top) / center.height)) : 0;
    return { pages, centerPage: center.page, changed: !samePages(pages, state.mountedPages), targetFrac };
  }

  async function mountWindow(targetPages, { centerPage, preserveScroll = true, targetFrac = null, forceRebuild = false } = {}) {
    if (!Array.isArray(targetPages) || targetPages.length === 0) return false;
    const seq = state.loadSeq;
    const wSeq = ++state.windowSeq;
    const signal = state.abortController ? state.abortController.signal : undefined;
    const missing = targetPages.filter((p) => !state.pages.has(p));
    if (missing.length > 0) {
      await Promise.all(missing.map((p) => fetchPage(p, { seq, signal, pinnedPages: targetPages })));
      if (seq !== state.loadSeq || wSeq !== state.windowSeq) return false;
    }
    const ready = cachedContiguousRun(targetPages, centerPage);
    if (ready.length === 0) return false;
    const changed = forceRebuild || !samePages(ready, state.mountedPages);
    state.mountedPages = ready;
    if (changed) {
      renderMountedWindow({ preserveScroll, targetPage: centerPage, targetFrac, forceRebuild });
    }
    return true;
  }

  function scrollCardIntoCenter(cardEl, { smooth = false } = {}) {
    if (!els.scroll || !cardEl) return;
    const reduced = isReducedMotion();
    if (typeof cardEl.getBoundingClientRect === "function" && typeof els.scroll.getBoundingClientRect === "function") {
      const sRect = els.scroll.getBoundingClientRect();
      const cRect = cardEl.getBoundingClientRect();
      if (sRect.height > 0 && cRect.height > 0) {
        const maxScroll = Math.max(0, (els.scroll.scrollHeight || 0) - (els.scroll.clientHeight || sRect.height));
        const rawTop = els.scroll.scrollTop + (cRect.top - sRect.top) - Math.max(0, (sRect.height - cRect.height) / 2);
        const targetTop = Math.max(0, Math.min(maxScroll, Math.round(rawTop)));
        if (smooth && !reduced && Math.abs(targetTop - els.scroll.scrollTop) <= sRect.height * 2 && typeof els.scroll.scrollTo === "function") {
          els.scroll.scrollTo({ top: targetTop, behavior: "smooth" });
        } else {
          els.scroll.scrollTop = targetTop;
        }
        return;
      }
    }
    if (typeof cardEl.scrollIntoView === "function") {
      try {
        cardEl.scrollIntoView({ behavior: (smooth && !reduced) ? "smooth" : "auto", block: "center" });
      } catch (_err) {
        cardEl.scrollIntoView();
      }
    }
  }

  function handleScroll(isFollowup = false) {
    if (state.scrollScheduled || !els.scroll || state.translationState !== "complete" || state.totalPages <= 1) return;
    if (!isFollowup) state.scrollFollowupCount = 0;
    state.scrollScheduled = true;
    const run = async () => {
      state.scrollScheduled = false;
      if (state.translationState !== "complete" || state.totalPages <= 1) return;
      const plan = computeScrollPlan();
      if (!plan || !plan.changed) {
        state.scrollFollowupCount = 0;
        return;
      }
      const seq = state.loadSeq;
      const applied = await mountWindow(plan.pages, {
        centerPage: plan.centerPage,
        preserveScroll: true,
        targetFrac: plan.targetFrac,
      });
      if (!applied || seq !== state.loadSeq) return;
      if (state.scrollFollowupCount < 2 && computeScrollPlan()?.changed) {
        state.scrollFollowupCount += 1;
        handleScroll(true);
      } else {
        state.scrollFollowupCount = 0;
      }
    };
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(run);
    } else {
      run();
    }
  }

  function handleContainerResize() {
    if (state.resizeScheduled || !els.cardsHost || state.translationState !== "complete" || state.mountedPages.length === 0) return;
    if (typeof els.cardsHost.getBoundingClientRect !== "function") return;
    const width = els.cardsHost.getBoundingClientRect().width;
    if (!(width > 0) || Math.abs(width - state.lastMeasureWidth) < 4) return;
    state.resizeScheduled = true;
    const run = () => {
      state.resizeScheduled = false;
      if (!els.cardsHost || state.translationState !== "complete" || state.mountedPages.length === 0) return;
      const curWidth = els.cardsHost.getBoundingClientRect().width;
      if (!(curWidth > 0) || Math.abs(curWidth - state.lastMeasureWidth) < 4) return;
      const mountedSet = new Set(state.mountedPages);
      for (const pIdx of Array.from(state.pageHeights.keys())) {
        if (!mountedSet.has(pIdx)) state.pageHeights.delete(pIdx);
      }
      updateSpacersAndMetrics();
      handleScroll(false);
    };
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(run);
    } else {
      run();
    }
  }

  function renderCurrentEmptyView() {
    if (!state.emptyView) return;
    if (state.emptyView.kind === "library") {
      const maxUploadMb = state.emptyView.maxUploadMb ?? 100;
      renderEmptyBox({
        title: t("Bắt đầu dự án sách nói đầu tiên"),
        copy: t(
          "Bấm nút + Tạo ở cột trái để nhập tệp .epub hoặc .pdf có lớp văn bản (tối đa {maxUploadMb} MB). Tệp được xử lý cục bộ và không tự động gửi tới AI.",
          { maxUploadMb: uiNumber(maxUploadMb) },
        ),
        actionLabel: t("+ Tạo dự án mới"),
        onAction: () => {
          if (typeof callbacks.onOpenCreate === "function") callbacks.onOpenCreate();
        },
      });
      return;
    }
    if (state.emptyView.kind === "no_chapter") {
      renderEmptyBox({
        title: t("Chưa chọn chương"),
        copy: t("Chọn một chương ở cột bên trái để xem kịch bản bản dịch và nghe âm thanh."),
      });
      return;
    }
    if (state.emptyView.kind === "untranslated") {
      if (isOriginalReadingMode()) {
        renderEmptyBox({
          title: t("Chưa sẵn sàng kịch bản nguyên tác"),
          copy: t("Hoàn tất bước 1 (Phân tích) để chia câu và phân vai cho chương này ở chế độ đọc nguyên tác."),
          actionLabel: t("Tạo sách nói"),
          onAction: () => {
            if (typeof callbacks.onRunContinue === "function") callbacks.onRunContinue();
          },
        });
        return;
      }
      const isPartial = state.translationState === "partial";
      const copy = isPartial
        ? t(
          "Đã dịch {translated}/{total} đoạn — hoàn tất bước 2 (Dịch) để xem đầy đủ bản dịch của chương này.",
          { translated: uiNumber(state.translatedCount), total: uiNumber(state.totalCount) },
        )
        : t("Chưa có bản dịch cho chương này. Khung đọc chỉ hiển thị sau khi hoàn tất bước 2 (Dịch) để không trộn nguyên văn thô.");
      renderEmptyBox({
        title: isPartial ? t("Bản dịch chương chưa hoàn tất") : t("Chưa có bản dịch cho chương này"),
        copy,
        actionLabel: t("Tạo sách nói"),
        onAction: () => {
          if (typeof callbacks.onRunContinue === "function") callbacks.onRunContinue();
        },
      });
      return;
    }
    if (state.emptyView.kind === "error") {
      renderEmptyBox({
        title: t("Không tải được bản dịch chương"),
        copy: state.emptyView.message || t("Đã xảy ra lỗi khi đọc kịch bản chương."),
      });
    }
  }

  function renderEmptyLibrary(maxUploadMb = 100) {
    abortPending();
    state.loadSeq += 1;
    state.windowSeq += 1;
    state.cueSeq += 1;
    state.projectId = null;
    state.chapterId = null;
    state.chapter = null;
    state.activeSpanId = null;
    state.translationState = "none";
    state.totalPages = 0;
    state.totalCount = 0;
    state.readerRevision = "";
    state.pages.clear();
    state.pageHeights.clear();
    state.avgCardHeight = DEFAULT_CARD_HEIGHT;
    state.mountedPages = [];
    clearCardsDom();
    if (els.blockerBar) els.blockerBar.hidden = true;
    state.emptyView = { kind: "library", maxUploadMb };
    renderCurrentEmptyView();
  }

  function syncCardPlayButtons() {
    if (!els.cardsHost || typeof els.cardsHost.querySelectorAll !== "function") return;
    const cards = els.cardsHost.querySelectorAll(".reader-card");
    for (const cardEl of cards) {
      const sid = Number(cardEl.dataset.spanId);
      const ord = Number(cardEl.dataset.ordinal);
      const btn = cardEl.querySelector(".card-play-btn");
      if (!btn) continue;
      const hasCue = state.timingAvailable && state.cuesBySpanId.has(sid);
      btn.disabled = !hasCue && !state.audioAvailable;
      if (Number.isFinite(ord)) {
        btn.setAttribute("aria-label", t("Phát câu {index}", { index: uiNumber(ord + 1) }));
      }
      btn.title = hasCue
        ? t("Phát đúng đoạn này")
        : (state.audioAvailable ? t("Phát âm thanh chương") : t("Chưa có âm thanh cho chương này"));
    }
  }

  function findCachedCard(spanId, ordinal) {
    for (const pageIdx of state.mountedPages) {
      const entry = state.pages.get(pageIdx);
      if (!entry || !Array.isArray(entry.cards)) continue;
      for (const card of entry.cards) {
        if (card && card.span_id === spanId && card.ordinal === ordinal) return card;
      }
    }
    for (const entry of state.pages.values()) {
      if (!entry || !Array.isArray(entry.cards)) continue;
      for (const card of entry.cards) {
        if (card && card.span_id === spanId) return card;
      }
    }
    return null;
  }

  function refreshMountedCardLabels() {
    if (!els.cardsHost || typeof els.cardsHost.querySelectorAll !== "function") return;
    syncCardPlayButtons();
    const cards = els.cardsHost.querySelectorAll(".reader-card");
    for (const cardEl of cards) {
      const sid = Number(cardEl.dataset.spanId);
      const ord = Number(cardEl.dataset.ordinal);
      const pillText = cardEl.querySelector(".speaker-pill-text");
      if (!pillText) continue;
      const card = findCachedCard(sid, ord);
      if (card) {
        pillText.textContent = formatCardSpeakerText(card);
      }
    }
  }

  function refreshLocale() {
    if (state.chapter) {
      renderBlockerBar(state.chapter);
    }
    if (els.emptyBox && !els.emptyBox.hidden && state.emptyView) {
      renderCurrentEmptyView();
    }
    if (state.translationState === "complete") {
      refreshMountedCardLabels();
    }
  }

  async function loadChapter({ projectId, chapter, detail, audioAvailable = false, timingAvailable = false, cues = [], preserveScroll = false }) {
    const prevProjectId = state.projectId;
    const prevChapterId = state.chapterId;
    const prevEditionLang = state.editionLanguage;
    const nextEditionLang = getDetailEditionLanguage(detail);
    const nextEditionMode = getDetailEditionMode(detail);
    const prevRevision = state.readerRevision;
    const prevTranslationState = state.translationState;
    const prevTotalCount = state.totalCount;
    const prevPages = state.pages;
    const prevMountedPages = state.mountedPages.slice();
    const prevScrollTop = els.scroll ? els.scroll.scrollTop : 0;
    const prevAudioAvailable = state.audioAvailable;
    const prevTimingAvailable = state.timingAvailable;
    const prevCuesBySpanId = state.cuesBySpanId;
    const isSameChapterReload = Boolean(
      preserveScroll &&
      projectId &&
      chapter &&
      prevProjectId === projectId &&
      prevChapterId === chapter.id &&
      prevEditionLang === nextEditionLang,
    );

    abortPending();
    if (!isSameChapterReload) {
      stopSentencePreview();
      state.editingSpanId = null;
      state.editingDraft = "";
      state.savingSpanId = null;
      state.cardErrors.clear();
    }
    const seq = ++state.loadSeq;
    state.windowSeq += 1;
    state.cueSeq += 1;
    state.projectId = projectId;
    state.chapterId = chapter ? chapter.id : null;
    state.chapter = chapter || null;
    state.detail = detail || null;
    state.editionLanguage = nextEditionLang;
    state.editionMode = nextEditionMode;
    state.audioAvailable = Boolean(audioAvailable);
    if (isSameChapterReload && state.audioAvailable && prevAudioAvailable && !timingAvailable && (!cues || cues.length === 0)) {
      state.timingAvailable = prevTimingAvailable;
      state.cuesBySpanId = prevCuesBySpanId;
    } else {
      state.timingAvailable = Boolean(timingAvailable);
      state.cuesBySpanId = new Map();
      for (const cue of cues || []) {
        state.cuesBySpanId.set(cue.span_id, cue);
      }
    }

    if (!isSameChapterReload) {
      state.pages.clear();
      state.pageHeights.clear();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
      state.activeSpanId = null;
    }

    renderBlockerBar(chapter);

    if (!projectId || !chapter) {
      state.pages.clear();
      state.pageHeights.clear();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
      state.activeSpanId = null;
      clearCardsDom();
      state.emptyView = { kind: "no_chapter" };
      renderCurrentEmptyView();
      return null;
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    state.abortController = controller;
    if (!isSameChapterReload && els.emptyBox) els.emptyBox.hidden = true;

    try {
      const langQuery = state.editionLanguage
        ? `&language=${encodeURIComponent(state.editionLanguage)}`
        : "";
      const url = `/api/projects/${encodeURIComponent(projectId)}/chapters/${chapter.id}/reader?offset=0&limit=${PAGE_SIZE}${langQuery}`;
      const data = await callbacks.apiRequest(url, { signal: controller ? controller.signal : undefined });
      if (seq !== state.loadSeq) return null;

      if (typeof data.mode === "string" && data.mode.trim()) {
        state.editionMode = data.mode.trim().toLowerCase();
      }
      if (typeof data.language === "string" && data.language.trim() && !state.editionLanguage) {
        state.editionLanguage = data.language.trim().toLowerCase();
      }
      const nextRevision = data.reader_revision || "";
      const nextTranslationState = data.translation_state || (isOriginalReadingMode() && Array.isArray(data.cards) && data.cards.length > 0 ? "complete" : "none");
      const nextTranslatedCount = Number(data.translated_count || 0);
      const nextTotalCount = Number(data.total_count || 0);
      state.readerRevision = nextRevision;
      state.translationState = nextTranslationState;
      state.translatedCount = nextTranslatedCount;
      state.totalCount = nextTotalCount;

      const cards = Array.isArray(data.cards) ? data.cards : [];
      const canDisplayCards = Boolean(
        cards.length > 0 && (
          state.translationState === "complete" ||
          data.ready === true ||
          isOriginalReadingMode()
        ),
      );
      if (!canDisplayCards) {
        state.pages.clear();
        state.pageHeights.clear();
        state.avgCardHeight = DEFAULT_CARD_HEIGHT;
        state.mountedPages = [];
        state.totalPages = 0;
        clearCardsDom();
        state.emptyView = { kind: "untranslated" };
        renderCurrentEmptyView();
        return data;
      }

      if (state.translationState !== "complete") {
        state.translationState = "complete";
      }

      state.emptyView = null;
      if (els.emptyBox) els.emptyBox.hidden = true;
      const nextTotalPages = Math.max(1, Math.ceil(state.totalCount / PAGE_SIZE));
      if (
        isSameChapterReload &&
        prevTranslationState === "complete" &&
        prevRevision &&
        nextRevision === prevRevision &&
        nextTotalCount === prevTotalCount &&
        prevMountedPages.length > 0 &&
        prevPages.size > 0
      ) {
        state.totalPages = nextTotalPages;
        if (state.pages.has(0) || state.mountedPages.includes(0) || state.pages.size < MAX_CACHED_PAGES) {
          cachePage(0, cards, state.mountedPages);
        }
        syncCardPlayButtons();
        return data;
      }

      state.totalPages = nextTotalPages;
      state.pages = new Map();
      state.pageHeights = new Map();
      state.avgCardHeight = DEFAULT_CARD_HEIGHT;
      cachePage(0, cards, [0]);
      if (isSameChapterReload && prevTranslationState === "complete" && prevMountedPages.length > 0) {
        const filtered = prevMountedPages.filter((p) => p >= 0 && p < state.totalPages);
        const anchorPage = filtered.length > 0
          ? filtered[Math.floor(filtered.length / 2)]
          : Math.max(0, state.totalPages - 1);
        const targetPages = isContiguousWindow(filtered) ? filtered : planWindow(anchorPage, anchorPage, anchorPage);
        const signal = controller ? controller.signal : undefined;
        await Promise.all(
          targetPages
            .filter((p) => p !== 0)
            .map((p) => fetchPage(p, { seq, signal, pinnedPages: targetPages })),
        );
        if (seq !== state.loadSeq) return null;
        const readyPages = cachedContiguousRun(targetPages, anchorPage);
        state.mountedPages = readyPages.length > 0 ? readyPages : [0];
        renderMountedWindow({ preserveScroll: false, forceRebuild: true });
        if (els.scroll) {
          const maxScroll = Math.max(0, (els.scroll.scrollHeight || 0) - (els.scroll.clientHeight || 0));
          els.scroll.scrollTop = Math.max(0, Math.min(maxScroll, prevScrollTop));
          if (state.totalPages > 1) {
            handleScroll(false);
          }
        }
      } else {
        state.mountedPages = [0];
        renderMountedWindow({ preserveScroll: false, forceRebuild: true });
        if (els.scroll) {
          els.scroll.scrollTop = 0;
        }
      }
      return data;
    } catch (err) {
      if (err && err.name === "AbortError") return null;
      if (seq !== state.loadSeq) return null;
      clearCardsDom();
      state.emptyView = { kind: "error", message: (err && err.message) || "" };
      renderCurrentEmptyView();
      return null;
    }
  }

  function setTimelineMeta({ chapterId, audioAvailable, timingAvailable, cues }) {
    if (chapterId !== state.chapterId) return;
    state.audioAvailable = Boolean(audioAvailable);
    state.timingAvailable = Boolean(timingAvailable);
    state.cuesBySpanId = new Map();
    for (const cue of cues || []) {
      state.cuesBySpanId.set(cue.span_id, cue);
    }
    syncCardPlayButtons();
  }

  async function jumpToOrdinal(ordinal, { smooth = false, focus = false } = {}) {
    if (!els.cardsHost || state.translationState !== "complete" || state.totalCount <= 0) {
      return null;
    }
    const clampedOrd = Math.max(0, Math.min(state.totalCount - 1, Math.floor(Number(ordinal) || 0)));
    const targetPage = Math.floor(clampedOrd / PAGE_SIZE);
    const seq = state.loadSeq;
    const wasMounted = state.mountedPages.includes(targetPage) && isContiguousWindow(state.mountedPages);

    if (!wasMounted) {
      const ok = await mountWindow(planWindow(targetPage, targetPage, targetPage), {
        centerPage: targetPage,
        preserveScroll: false,
      });
      if (!ok || seq !== state.loadSeq) return null;
    } else {
      state.windowSeq += 1;
    }

    const cardEl = typeof els.cardsHost.querySelector === "function"
      ? els.cardsHost.querySelector(`.reader-card[data-ordinal="${clampedOrd}"]`)
      : null;
    if (!cardEl) return null;

    scrollCardIntoCenter(cardEl, { smooth: Boolean(smooth && wasMounted) });
    if (focus) {
      const playBtn = typeof cardEl.querySelector === "function" ? cardEl.querySelector(".card-play-btn") : null;
      const focusTarget = (playBtn && !playBtn.disabled) ? playBtn : cardEl;
      if (focusTarget && typeof focusTarget.focus === "function") {
        try { focusTarget.focus({ preventScroll: true }); } catch (_err) { focusTarget.focus(); }
      }
    }
    return cardEl;
  }

  async function setActiveCue(cue, { autoScroll = true } = {}) {
    const nextSpanId = cue ? cue.span_id : null;
    if (nextSpanId === state.activeSpanId && !autoScroll) return;
    state.activeSpanId = nextSpanId;
    const cueSeq = ++state.cueSeq;
    const seq = state.loadSeq;

    if (!els.cardsHost || state.translationState !== "complete") return;

    const prevEls = els.cardsHost.querySelectorAll(".reader-card.is-active-cue");
    for (const el of prevEls) el.classList.remove("is-active-cue");

    if (!cue) return;

    const targetPage = Math.floor(Number(cue.ordinal || 0) / PAGE_SIZE);
    const wasMounted = state.mountedPages.includes(targetPage) && isContiguousWindow(state.mountedPages);
    if (!wasMounted && targetPage >= 0 && targetPage < state.totalPages) {
      if (!autoScroll) return;
      const ok = await mountWindow(planWindow(targetPage, targetPage, targetPage), {
        centerPage: targetPage,
        preserveScroll: false,
      });
      if (!ok || seq !== state.loadSeq || cueSeq !== state.cueSeq) return;
    } else if (autoScroll) {
      state.windowSeq += 1;
    }

    const activeCard = els.cardsHost.querySelector(`.reader-card[data-span-id="${cue.span_id}"]`);
    if (activeCard) {
      activeCard.classList.add("is-active-cue");
      if (autoScroll) {
        scrollCardIntoCenter(activeCard, { smooth: wasMounted && !isReducedMotion() });
      }
    }
  }

  function init(opts = {}) {
    callbacks = Object.assign({}, callbacks, opts);
    if (els.scroll && typeof els.scroll.removeEventListener === "function") {
      els.scroll.removeEventListener("scroll", handleScroll);
    }
    if (state.resizeObserver && typeof state.resizeObserver.disconnect === "function") {
      state.resizeObserver.disconnect();
      state.resizeObserver = null;
    }
    els.scroll = document.getElementById("reader-scroll");
    els.blockerBar = document.getElementById("reader-blocker-bar");
    els.emptyBox = document.getElementById("reader-empty");
    els.spacerTop = document.getElementById("reader-spacer-top");
    els.cardsHost = document.getElementById("reader-cards");
    els.spacerBottom = document.getElementById("reader-spacer-bottom");

    if (els.scroll) {
      els.scroll.addEventListener("scroll", handleScroll, { passive: true });
    }
    if (els.cardsHost && typeof ResizeObserver === "function") {
      state.resizeObserver = new ResizeObserver(() => handleContainerResize());
      state.resizeObserver.observe(els.cardsHost);
    }
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("studio:localechange", refreshLocale);
    window.addEventListener("pagehide", stopSentencePreview);
  }

  window.StoryAudiobookAvatars = {
    createAvatarSvg,
    initialsFor,
  };

  window.StoryAudiobookReader = {
    init,
    loadChapter,
    renderEmptyLibrary,
    setTimelineMeta,
    setActiveCue,
    jumpToOrdinal,
    refreshLocale,
    getState: () => ({
      projectId: state.projectId,
      chapterId: state.chapterId,
      translationState: state.translationState,
      totalCount: state.totalCount,
      totalPages: state.totalPages,
      mountedPages: state.mountedPages.slice(),
      cachedPagesCount: state.pages.size,
      readerRevision: state.readerRevision,
    }),
  };
})();
