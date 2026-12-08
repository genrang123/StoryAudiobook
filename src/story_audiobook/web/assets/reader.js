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
  const DEFAULT_CARD_HEIGHT = 112;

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
  };

  const state = {
    projectId: null,
    chapterId: null,
    chapter: null,
    detail: null,
    readerRevision: "",
    translationState: "none",
    translatedCount: 0,
    totalCount: 0,
    totalPages: 0,
    pages: new Map(), // pageIndex -> { cards: [], height: number }
    mountedPages: [], // sorted list of mounted page indices (max 3)
    inFlightPages: new Set(),
    abortController: null,
    loadSeq: 0,
    activeSpanId: null,
    timingAvailable: false,
    audioAvailable: false,
    cuesBySpanId: new Map(),
    scrollScheduled: false,
    emptyView: null,
  };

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
  }

  function clearCardsDom() {
    if (els.cardsHost) els.cardsHost.textContent = "";
    if (els.spacerTop) els.spacerTop.style.height = "0px";
    if (els.spacerBottom) els.spacerBottom.style.height = "0px";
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
    const cached = state.pages.get(pageIdx);
    if (cached && cached.height > 0) {
      return cached.height;
    }
    const count = Math.min(PAGE_SIZE, Math.max(1, state.totalCount - pageIdx * PAGE_SIZE));
    return count * DEFAULT_CARD_HEIGHT;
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

    article.appendChild(head);
    article.appendChild(body);
    return article;
  }

  function renderMountedWindow() {
    if (!els.cardsHost || !els.spacerTop || !els.spacerBottom) return;
    if (state.translationState !== "complete" || state.totalPages === 0 || state.mountedPages.length === 0) {
      clearCardsDom();
      return;
    }

    state.mountedPages.sort((a, b) => a - b);
    const firstMounted = state.mountedPages[0];
    const lastMounted = state.mountedPages[state.mountedPages.length - 1];

    let topH = 0;
    for (let p = 0; p < firstMounted; p += 1) {
      topH += estimatePageHeight(p);
    }
    let bottomH = 0;
    for (let p = lastMounted + 1; p < state.totalPages; p += 1) {
      bottomH += estimatePageHeight(p);
    }

    els.spacerTop.style.height = `${Math.round(topH)}px`;
    els.spacerBottom.style.height = `${Math.round(bottomH)}px`;

    const frag = document.createDocumentFragment();
    for (const pageIdx of state.mountedPages) {
      const entry = state.pages.get(pageIdx);
      if (!entry || !Array.isArray(entry.cards)) continue;
      const pageWrap = document.createElement("div");
      pageWrap.className = "reader-page-group";
      pageWrap.dataset.page = String(pageIdx);
      for (const card of entry.cards) {
        pageWrap.appendChild(buildCardElement(card));
      }
      frag.appendChild(pageWrap);
    }
    els.cardsHost.textContent = "";
    els.cardsHost.appendChild(frag);

    // Measure mounted page heights for accurate spacers
    if (typeof els.cardsHost.querySelectorAll === "function") {
      const groups = els.cardsHost.querySelectorAll(".reader-page-group");
      for (const grp of groups) {
        const pIdx = Number(grp.dataset.page);
        const entry = state.pages.get(pIdx);
        if (entry && typeof grp.getBoundingClientRect === "function") {
          const h = grp.getBoundingClientRect().height;
          if (h > 0) entry.height = h + 11;
        }
      }
    }
  }

  async function fetchPage(pageIdx, { seq, signal }) {
    if (pageIdx < 0 || (state.totalPages > 0 && pageIdx >= state.totalPages)) {
      return null;
    }
    if (state.pages.has(pageIdx)) {
      return state.pages.get(pageIdx);
    }
    if (state.inFlightPages.has(pageIdx) || !callbacks.apiRequest || !state.projectId || !state.chapterId) {
      return null;
    }
    state.inFlightPages.add(pageIdx);
    try {
      const offset = pageIdx * PAGE_SIZE;
      const revQuery = offset > 0 && state.readerRevision
        ? `&reader_revision=${encodeURIComponent(state.readerRevision)}`
        : "";
      const url = `/api/projects/${encodeURIComponent(state.projectId)}/chapters/${state.chapterId}/reader?offset=${offset}&limit=${PAGE_SIZE}${revQuery}`;
      const data = await callbacks.apiRequest(url, { signal });
      if (seq !== state.loadSeq) return null;
      const cards = Array.isArray(data.cards) ? data.cards : [];
      const entry = { cards, height: Math.max(1, cards.length) * DEFAULT_CARD_HEIGHT };
      state.pages.set(pageIdx, entry);
      return entry;
    } catch (err) {
      if (err && err.name === "AbortError") return null;
      if (err && err.code === "stale_revision" && seq === state.loadSeq && state.chapter) {
        // Reload chapter cleanly from offset 0 when reader_revision changes
        await loadChapter({
          projectId: state.projectId,
          chapter: state.chapter,
          detail: state.detail,
          audioAvailable: state.audioAvailable,
          timingAvailable: state.timingAvailable,
          cues: Array.from(state.cuesBySpanId.values()),
        });
      }
      return null;
    } finally {
      state.inFlightPages.delete(pageIdx);
    }
  }

  function trimWindowAround(targetPage) {
    if (state.mountedPages.length <= MAX_MOUNTED_PAGES) return;
    state.mountedPages.sort((a, b) => Math.abs(a - targetPage) - Math.abs(b - targetPage));
    state.mountedPages = state.mountedPages.slice(0, MAX_MOUNTED_PAGES).sort((a, b) => a - b);
  }

  async function ensurePageMounted(pageIdx, { preserveScroll = false } = {}) {
    if (pageIdx < 0 || pageIdx >= state.totalPages) return;
    if (state.mountedPages.includes(pageIdx)) return;
    const seq = state.loadSeq;
    const signal = state.abortController ? state.abortController.signal : undefined;
    const entry = await fetchPage(pageIdx, { seq, signal });
    if (!entry || seq !== state.loadSeq) return;

    const prevScrollTop = els.scroll ? els.scroll.scrollTop : 0;
    const prevFirst = state.mountedPages.length ? state.mountedPages[0] : pageIdx;
    if (!state.mountedPages.includes(pageIdx)) {
      state.mountedPages.push(pageIdx);
      trimWindowAround(pageIdx);
    }
    renderMountedWindow();
    if (preserveScroll && els.scroll && pageIdx < prevFirst) {
      els.scroll.scrollTop = prevScrollTop;
    }
  }

  function handleScroll() {
    if (state.scrollScheduled || !els.scroll || state.translationState !== "complete" || state.totalPages <= 1) {
      return;
    }
    state.scrollScheduled = true;
    const run = () => {
      state.scrollScheduled = false;
      if (!els.scroll || state.mountedPages.length === 0) return;
      const scrollTop = els.scroll.scrollTop;
      const clientH = els.scroll.clientHeight || 600;
      const scrollH = els.scroll.scrollHeight || 0;
      const firstPage = state.mountedPages[0];
      const lastPage = state.mountedPages[state.mountedPages.length - 1];

      if (scrollH - (scrollTop + clientH) < 320 && lastPage + 1 < state.totalPages) {
        ensurePageMounted(lastPage + 1, { preserveScroll: true });
      } else if (scrollTop < 320 && firstPage > 0) {
        ensurePageMounted(firstPage - 1, { preserveScroll: true });
      }
    };
    if (typeof window.requestAnimationFrame === "function") {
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
    state.projectId = null;
    state.chapterId = null;
    state.chapter = null;
    state.translationState = "none";
    state.pages.clear();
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
      prevChapterId === chapter.id,
    );

    abortPending();
    const seq = ++state.loadSeq;
    state.projectId = projectId;
    state.chapterId = chapter ? chapter.id : null;
    state.chapter = chapter || null;
    state.detail = detail || null;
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
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
    }

    renderBlockerBar(chapter);

    if (!projectId || !chapter) {
      state.pages.clear();
      state.mountedPages = [];
      state.totalPages = 0;
      state.totalCount = 0;
      state.readerRevision = "";
      clearCardsDom();
      state.emptyView = { kind: "no_chapter" };
      renderCurrentEmptyView();
      return null;
    }

    const controller = typeof AbortController === "function" ? new AbortController() : null;
    state.abortController = controller;
    if (!isSameChapterReload && els.emptyBox) els.emptyBox.hidden = true;

    try {
      const url = `/api/projects/${encodeURIComponent(projectId)}/chapters/${chapter.id}/reader?offset=0&limit=${PAGE_SIZE}`;
      const data = await callbacks.apiRequest(url, { signal: controller ? controller.signal : undefined });
      if (seq !== state.loadSeq) return null;

      const nextRevision = data.reader_revision || "";
      const nextTranslationState = data.translation_state || "none";
      const nextTranslatedCount = Number(data.translated_count || 0);
      const nextTotalCount = Number(data.total_count || 0);
      state.readerRevision = nextRevision;
      state.translationState = nextTranslationState;
      state.translatedCount = nextTranslatedCount;
      state.totalCount = nextTotalCount;

      const cards = Array.isArray(data.cards) ? data.cards : [];
      if (state.translationState !== "complete" || cards.length === 0) {
        state.pages.clear();
        state.mountedPages = [];
        state.totalPages = 0;
        clearCardsDom();
        state.emptyView = { kind: "untranslated" };
        renderCurrentEmptyView();
        return data;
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
        const existingPage0 = state.pages.get(0);
        if (existingPage0) {
          existingPage0.cards = cards;
        } else {
          state.pages.set(0, { cards, height: Math.max(1, cards.length) * DEFAULT_CARD_HEIGHT });
        }
        syncCardPlayButtons();
        return data;
      }

      state.totalPages = nextTotalPages;
      state.pages = new Map();
      state.pages.set(0, { cards, height: Math.max(1, cards.length) * DEFAULT_CARD_HEIGHT });
      if (isSameChapterReload && prevTranslationState === "complete" && prevMountedPages.length > 0) {
        const targetPages = prevMountedPages.filter((p) => p >= 0 && p < state.totalPages);
        if (targetPages.length === 0) targetPages.push(0);
        const signal = controller ? controller.signal : undefined;
        await Promise.all(
          targetPages
            .filter((p) => p !== 0)
            .map((p) => fetchPage(p, { seq, signal })),
        );
        if (seq !== state.loadSeq) return null;
        state.mountedPages = targetPages.filter((p) => state.pages.has(p));
        if (state.mountedPages.length === 0) state.mountedPages = [0];
        renderMountedWindow();
        if (els.scroll) {
          els.scroll.scrollTop = prevScrollTop;
        }
      } else {
        state.mountedPages = [0];
        renderMountedWindow();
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

  async function setActiveCue(cue, { autoScroll = true } = {}) {
    const nextSpanId = cue ? cue.span_id : null;
    if (nextSpanId === state.activeSpanId && !autoScroll) return;
    state.activeSpanId = nextSpanId;

    if (!els.cardsHost || state.translationState !== "complete") return;

    const prevEls = els.cardsHost.querySelectorAll(".reader-card.is-active-cue");
    for (const el of prevEls) el.classList.remove("is-active-cue");

    if (!cue) return;

    const targetPage = Math.floor(Number(cue.ordinal || 0) / PAGE_SIZE);
    if (!state.mountedPages.includes(targetPage) && targetPage >= 0 && targetPage < state.totalPages) {
      if (autoScroll) {
        await ensurePageMounted(targetPage, { preserveScroll: false });
      } else {
        return;
      }
    }

    const activeCard = els.cardsHost.querySelector(`.reader-card[data-span-id="${cue.span_id}"]`);
    if (activeCard) {
      activeCard.classList.add("is-active-cue");
      if (autoScroll && typeof activeCard.scrollIntoView === "function") {
        try {
          activeCard.scrollIntoView({ behavior: "smooth", block: "center" });
        } catch (_err) {
          activeCard.scrollIntoView();
        }
      }
    }
  }

  function init(opts = {}) {
    callbacks = Object.assign({}, callbacks, opts);
    els.scroll = document.getElementById("reader-scroll");
    els.blockerBar = document.getElementById("reader-blocker-bar");
    els.emptyBox = document.getElementById("reader-empty");
    els.spacerTop = document.getElementById("reader-spacer-top");
    els.cardsHost = document.getElementById("reader-cards");
    els.spacerBottom = document.getElementById("reader-spacer-bottom");

    if (els.scroll) {
      els.scroll.addEventListener("scroll", handleScroll, { passive: true });
    }
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("studio:localechange", refreshLocale);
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
    refreshLocale,
    getState: () => ({
      projectId: state.projectId,
      chapterId: state.chapterId,
      translationState: state.translationState,
      totalCount: state.totalCount,
      mountedPages: state.mountedPages.slice(),
    }),
  };
})();
