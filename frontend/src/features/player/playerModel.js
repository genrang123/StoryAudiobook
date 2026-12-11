import { formatEditionLanguageLabel } from "../../i18n/languages.js";

export const DEFAULT_PEAKS = [
  18, 28, 42, 30, 20, 34, 58, 76, 94, 82, 64, 48, 30, 22, 18, 28, 44, 62, 50, 34,
  24, 38, 66, 86, 98, 78, 56, 40, 26, 20, 32, 48, 70, 58, 42, 26, 22, 36, 54, 78,
  92, 86, 68, 52, 36, 24, 18, 30, 46, 64, 80, 62, 44, 28, 22, 34, 56, 74, 88, 66,
  48, 34, 24, 18, 28, 44, 60, 72, 54, 38, 26, 20, 32, 48, 66, 52, 36, 24, 18, 26,
];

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

export function createTranslator(services) {
  return function t(source, params) {
    const i18n = resolveService(services, "i18n");
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return formatTemplate(source, params);
  };
}

export function formatClock(sec) {
  if (!Number.isFinite(sec) || sec < 0) return "00:00";
  const total = Math.floor(sec);
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const rem = total % 60;
  const mm = String(mins).padStart(2, "0");
  const ss = String(rem).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function findCueAtMs(cues, ms) {
  if (!Array.isArray(cues) || cues.length === 0) return null;
  let lo = 0;
  let hi = cues.length - 1;
  let best = null;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const cue = cues[mid];
    if (ms < cue.start_ms) {
      hi = mid - 1;
    } else if (ms >= cue.end_ms) {
      lo = mid + 1;
    } else {
      best = cue;
      break;
    }
  }
  return best;
}

export function resolvedMergedScopeLabel(track, t) {
  if (!track) return "";
  if (track.scope === "all" || track.isWholeBookFallback) {
    return t("Toàn bộ truyện");
  }
  return track.scopeLabel || "";
}

export function resolvedEditionLanguageLabel(track, t) {
  if (!track) return "";
  const code = typeof track.editionLanguage === "string" ? track.editionLanguage.trim().toLowerCase() : "";
  const fallback = track.editionLanguageLabel ? String(track.editionLanguageLabel).trim() : "";
  if (!code) return fallback;
  return formatEditionLanguageLabel(code, { fallback, t });
}

export function describeTrackPresentation(track, t) {
  const enabled = Boolean(track && track.audioUrl);
  const isMerged = Boolean(enabled && track.kind === "merged");
  const isPrevious = Boolean(enabled && track.isPreviousExport);
  const langLabel = enabled ? resolvedEditionLanguageLabel(track, t) : "";
  const mergedScopeLabel = isMerged ? resolvedMergedScopeLabel(track, t) : "";

  let mergedHeading;
  if (isPrevious) {
    if (langLabel && mergedScopeLabel) {
      mergedHeading = t("Bản xuất trước · {language} · {scope}", { language: langLabel, scope: mergedScopeLabel });
    } else if (langLabel) {
      mergedHeading = t("Bản xuất trước · {language}", { language: langLabel });
    } else if (mergedScopeLabel) {
      mergedHeading = t("Bản xuất trước · {scope}", { scope: mergedScopeLabel });
    } else {
      mergedHeading = t("Bản xuất trước");
    }
  } else if (isMerged && langLabel && mergedScopeLabel) {
    mergedHeading = t("MP3 gộp · {language} · {scope}", { language: langLabel, scope: mergedScopeLabel });
  } else if (isMerged && mergedScopeLabel) {
    mergedHeading = t("MP3 gộp · {scope}", { scope: mergedScopeLabel });
  } else {
    mergedHeading = (track && track.title) || t("Sách nói");
  }

  let titleSr;
  if (!track) {
    titleSr = t("Chưa chọn chương phát");
  } else if (isMerged || isPrevious) {
    titleSr = mergedHeading;
  } else if (langLabel && track.title) {
    titleSr = `${track.title} · ${langLabel}`;
  } else {
    titleSr = track.title || t("Sách nói");
  }

  const showBadge = Boolean(isMerged || isPrevious);
  const badgeText = showBadge ? mergedHeading : "";

  let download;
  if (enabled && track.downloadUrl) {
    let ariaLabel;
    let title;
    if (isPrevious) {
      const dlLabel = langLabel
        ? t("Tải bản xuất trước ({language})", { language: langLabel })
        : t("Tải bản xuất trước");
      ariaLabel = dlLabel;
      title = dlLabel;
    } else if (isMerged) {
      const dlLabel = langLabel && mergedScopeLabel
        ? t("Tải MP3 gộp · {language} ({scope})", { language: langLabel, scope: mergedScopeLabel })
        : (mergedScopeLabel
          ? t("Tải MP3 gộp ({scope})", { scope: mergedScopeLabel })
          : t("Tải tệp MP3 gộp"));
      ariaLabel = dlLabel;
      title = dlLabel;
    } else if (langLabel) {
      const dlLabel = t("Tải MP3 chương ({language})", { language: langLabel });
      ariaLabel = dlLabel;
      title = dlLabel;
    } else {
      ariaLabel = t("Tải MP3 chương hiện tại");
      title = t("Tải MP3 chương");
    }
    download = {
      visible: true,
      href: track.downloadUrl,
      filename: track.filename || "",
      ariaLabel,
      title,
      trackKind: isMerged ? "merged" : "chapter",
      previousExport: isPrevious ? "1" : "",
      editionLanguage: track.editionLanguage || "",
    };
  } else {
    download = {
      visible: false,
      href: "",
      filename: "",
      ariaLabel: t("Tải MP3 chương hiện tại"),
      title: t("Tải MP3 chương"),
      trackKind: "",
      previousExport: "",
      editionLanguage: "",
    };
  }

  return {
    enabled,
    isMerged,
    isPrevious,
    trackKind: enabled ? (isMerged ? "merged" : "chapter") : "",
    editionLanguage: enabled && track.editionLanguage ? String(track.editionLanguage) : "",
    scope: enabled && track.scope ? String(track.scope) : "",
    titleSr,
    showBadge,
    badgeText,
    download,
  };
}

export function describeClockPresentation(currentSec, durationSec) {
  const currentClock = formatClock(currentSec);
  const durationClock = formatClock(durationSec);
  const frac = durationSec > 0 ? Math.max(0, Math.min(1, currentSec / durationSec)) : 0;
  return {
    currentClock,
    durationClock,
    clockKey: `${currentClock} / ${durationClock}`,
    seekValue: String(Math.round(frac * 1000)),
  };
}

export function describePlayPausePresentation(isPlaying, t) {
  const playing = Boolean(isPlaying);
  return {
    isPlaying: playing,
    ariaLabel: playing ? t("Tạm dừng") : t("Phát"),
    title: t("Phát / Tạm dừng"),
  };
}

export function computeEffectiveDurationSec(audioEl, durationMs) {
  if (audioEl && Number.isFinite(audioEl.duration) && audioEl.duration > 0) {
    return audioEl.duration;
  }
  if (durationMs > 0) {
    return durationMs / 1000;
  }
  return 0;
}

export function isTrackOwnedByProject(track, audioEl, projectId) {
  if (!projectId) return false;
  const encoded = `/api/projects/${encodeURIComponent(projectId)}/`;
  return Boolean(
    (track && track.projectId === projectId) ||
    (audioEl && (
      String((typeof audioEl.getAttribute === "function" ? audioEl.getAttribute("src") : "") || "").includes(encoded) ||
      String(audioEl.src || "").includes(encoded) ||
      String(audioEl.currentSrc || "").includes(encoded)
    )),
  );
}

export function drawWaveformToCanvas(canvas, { track, peaks, currentTime, durationSec, dpr = 1 }) {
  if (!canvas || typeof canvas.getContext !== "function") return;
  const rect = typeof canvas.getBoundingClientRect === "function"
    ? canvas.getBoundingClientRect()
    : { width: 520, height: 46 };
  const cssW = Math.max(60, Math.round(rect.width || 520));
  const cssH = Math.max(24, Math.round(rect.height || 46));
  const clampedDpr = Math.min(2, dpr || 1);
  const targetW = Math.round(cssW * clampedDpr);
  const targetH = Math.round(cssH * clampedDpr);
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
  }

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(clampedDpr, 0, 0, clampedDpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);

  const hasTrack = Boolean(track);
  const hasRealPeaks = Array.isArray(peaks) && peaks.length > 0;
  const rawPeaks = hasRealPeaks ? peaks : DEFAULT_PEAKS;
  let peakCeiling = 100;
  if (hasRealPeaks) {
    let maxVal = 0;
    for (let i = 0; i < rawPeaks.length; i += 1) {
      if (rawPeaks[i] > maxVal) maxVal = rawPeaks[i];
    }
    peakCeiling = Math.max(96, Math.min(255, maxVal));
  }

  const barW = 3;
  const gap = 2;
  const step = barW + gap;
  const barCount = Math.max(24, Math.floor((cssW + gap) / step));

  const dur = Number.isFinite(durationSec) && durationSec > 0 ? durationSec : 0;
  const cur = Number.isFinite(currentTime) && currentTime > 0 ? currentTime : 0;
  const isProgressed = hasTrack && cur > 0 && dur > 0;
  const progress = isProgressed ? Math.max(0, Math.min(1, cur / dur)) : 0;

  const playedColor = "#7C6AE6";
  const restColor = "#C9C4EA";
  const idleAccentColor = "#9D94DC";
  const idleSoftColor = "#C6C0E8";
  const maxBarH = Math.max(20, cssH - 4);
  const baseY = cssH;

  for (let i = 0; i < barCount; i += 1) {
    const samplePos = (i / Math.max(1, barCount - 1)) * (rawPeaks.length - 1);
    const lo = Math.floor(samplePos);
    const hi = Math.min(rawPeaks.length - 1, lo + 1);
    const frac = samplePos - lo;
    const val = rawPeaks[lo] * (1 - frac) + rawPeaks[hi] * frac;
    const norm = Math.max(0.11, Math.min(1, val / peakCeiling));
    const h = Math.max(4, norm * maxBarH);
    const x = i * step;
    const y = baseY - h;
    const barFrac = (i + 0.5) / barCount;

    if (isProgressed) {
      ctx.fillStyle = barFrac <= progress ? playedColor : restColor;
    } else {
      ctx.fillStyle = (barFrac <= 0.35 || norm >= 0.68) ? idleAccentColor : idleSoftColor;
    }

    const r = Math.min(barW / 2, h / 2);
    ctx.beginPath();
    if (typeof ctx.roundRect === "function") {
      ctx.roundRect(x, y, barW, h, [r, r, 0, 0]);
    } else {
      ctx.rect(x, y, barW, h);
    }
    ctx.fill();
  }
}
