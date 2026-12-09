"use strict";

/*
 * StoryAudiobook Docked Waveform Audio Player (player.js)
 *
 * Manages:
 * - Single <audio id="audio-player"> element with Range-seekable MP3 streaming.
 * - HiDPI waveform <canvas id="waveform-canvas"> + accessible <input id="seek-range">.
 * - Transport buttons (↺15 / ▶⏸ / ↻15), tabular-nums clock, Playback Speed, Auto Scroll,
 *   and popover <sakuga-slider id="player-volume-slider">.
 * - Binary search cue tracking + single-card [start_ms, end_ms) clip playback.
 * - Windows file-handle release before DELETE /api/projects/{id}.
 * - Polling invariance: never resets currentTime when track key + revision are unchanged.
 */
(() => {
  const DEFAULT_PEAKS = [
    18, 28, 42, 30, 20, 34, 58, 76, 94, 82, 64, 48, 30, 22, 18, 28, 44, 62, 50, 34,
    24, 38, 66, 86, 98, 78, 56, 40, 26, 20, 32, 48, 70, 58, 42, 26, 22, 36, 54, 78,
    92, 86, 68, 52, 36, 24, 18, 30, 46, 64, 80, 62, 44, 28, 22, 34, 56, 74, 88, 66,
    48, 34, 24, 18, 28, 44, 60, 72, 54, 38, 26, 20, 32, 48, 66, 52, 36, 24, 18, 26,
  ];

  function formatTemplate(source, params) {
    if (!params || typeof source !== "string") return String(source ?? "");
    return source.replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
      Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : match
    ));
  }

  function t(source, params) {
    const i18n = typeof window !== "undefined" && window.StudioI18n ? window.StudioI18n : null;
    if (i18n && typeof i18n.t === "function") {
      return i18n.t(source, params);
    }
    return formatTemplate(source, params);
  }

  function formatClock(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "00:00";
    const total = Math.floor(sec);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const rem = total % 60;
    const mm = String(mins).padStart(2, "0");
    const ss = String(rem).padStart(2, "0");
    return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
  }

  function findCueAtMs(cues, ms) {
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

  const els = {
    dock: null,
    audio: null,
    titleSr: null,
    trackBadge: null,
    waveformWrap: null,
    canvas: null,
    seekRange: null,
    seekBackBtn: null,
    playPauseBtn: null,
    playIcon: null,
    pauseIcon: null,
    seekFwdBtn: null,
    timeLabel: null,
    volumeToggleBtn: null,
    volumePopover: null,
    volumeSlider: null,
    downloadLink: null,
    speedSelect: null,
    autoScrollSelect: null,
  };

  let callbacks = {
    apiRequest: null,
    onActiveCue: null,
    onTimelineLoaded: null,
    onError: null,
    onStaleTrack: null,
    onAudioError: null,
  };

  const state = {
    track: null, // { kind, key, projectId, chapterId, title, audioUrl, downloadUrl, timelineUrl, audioRevision }
    peaks: [],
    cues: [],
    timingAvailable: false,
    durationMs: 0,
    clipStopMs: null,
    playbackRate: 1.0,
    autoScroll: true,
    activeSpanId: null,
    timelineAbort: null,
    timelineSeq: 0,
    seekingByUser: false,
    resizeObserver: null,
  };

  function setButtonDisabled(btn, disabled) {
    if (!btn) return;
    btn.disabled = Boolean(disabled);
    const host = typeof btn.closest === "function" ? btn.closest("sakuga-button") : null;
    if (host) host.disabled = Boolean(disabled);
  }

  function effectiveDurationSec() {
    const a = els.audio;
    if (a && Number.isFinite(a.duration) && a.duration > 0) {
      return a.duration;
    }
    if (state.durationMs > 0) {
      return state.durationMs / 1000;
    }
    return 0;
  }

  function syncPlayPauseUi() {
    const a = els.audio;
    const isPlaying = Boolean(a && !a.paused && !a.ended && state.track);
    if (els.playIcon) els.playIcon.hidden = isPlaying;
    if (els.pauseIcon) els.pauseIcon.hidden = !isPlaying;
    if (els.playPauseBtn) {
      els.playPauseBtn.setAttribute("aria-label", isPlaying ? t("Tạm dừng") : t("Phát"));
      els.playPauseBtn.setAttribute("title", t("Phát / Tạm dừng"));
    }
  }

  function syncTimeAndSeekUi() {
    const a = els.audio;
    const dur = effectiveDurationSec();
    const cur = a && Number.isFinite(a.currentTime) ? a.currentTime : 0;
    if (els.timeLabel) {
      els.timeLabel.textContent = `${formatClock(cur)} / ${formatClock(dur)}`;
    }
    if (els.seekRange && !state.seekingByUser) {
      const frac = dur > 0 ? Math.max(0, Math.min(1, cur / dur)) : 0;
      els.seekRange.value = String(Math.round(frac * 1000));
    }
    drawWaveform();
  }

  function drawWaveform() {
    const canvas = els.canvas;
    if (!canvas || typeof canvas.getContext !== "function") return;
    if (els.dock && els.dock.hidden) return;
    const rect = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : { width: 520, height: 46 };
    const cssW = Math.max(60, Math.round(rect.width || 520));
    const cssH = Math.max(24, Math.round(rect.height || 46));
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const targetW = Math.round(cssW * dpr);
    const targetH = Math.round(cssH * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }

    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const hasTrack = Boolean(state.track);
    const hasRealPeaks = state.peaks.length > 0;
    const rawPeaks = hasRealPeaks ? state.peaks : DEFAULT_PEAKS;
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

    const dur = effectiveDurationSec();
    const cur = els.audio && Number.isFinite(els.audio.currentTime) ? els.audio.currentTime : 0;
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
      const t = samplePos - lo;
      const val = rawPeaks[lo] * (1 - t) + rawPeaks[hi] * t;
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

  function resolvedMergedScopeLabel(track) {
    if (!track) return "";
    if (track.scope === "all" || track.isWholeBookFallback) {
      return t("Toàn bộ truyện");
    }
    return track.scopeLabel || "";
  }

  function resolvedEditionLanguageLabel(track) {
    if (!track) return "";
    const code = typeof track.editionLanguage === "string" ? track.editionLanguage.trim().toLowerCase() : "";
    if (code === "vi") return t("Tiếng Việt");
    if (code === "en") return t("Tiếng Anh (Mỹ)");
    if (code === "zh") return t("Quan thoại (Giản thể)");
    return track.editionLanguageLabel ? String(track.editionLanguageLabel).trim() : "";
  }

  function syncTrackLabelsAndDownload() {
    const enabled = Boolean(state.track && state.track.audioUrl);
    const isMerged = Boolean(enabled && state.track.kind === "merged");
    const isPrevious = Boolean(enabled && state.track.isPreviousExport);
    const langLabel = enabled ? resolvedEditionLanguageLabel(state.track) : "";
    const mergedScopeLabel = isMerged ? resolvedMergedScopeLabel(state.track) : "";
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
      mergedHeading = (state.track && state.track.title) || t("Sách nói");
    }

    if (els.dock && els.dock.dataset) {
      els.dock.dataset.trackKind = enabled ? (isMerged ? "merged" : "chapter") : "";
      els.dock.dataset.previousExport = isPrevious ? "1" : "";
      els.dock.dataset.editionLanguage = enabled && state.track.editionLanguage ? String(state.track.editionLanguage) : "";
    }
    if (els.titleSr) {
      if (!state.track) {
        els.titleSr.textContent = t("Chưa chọn chương phát");
      } else if (isMerged || isPrevious) {
        els.titleSr.textContent = mergedHeading;
      } else if (langLabel && state.track.title) {
        els.titleSr.textContent = `${state.track.title} · ${langLabel}`;
      } else {
        els.titleSr.textContent = state.track.title || t("Sách nói");
      }
    }
    if (els.trackBadge) {
      if (isMerged || isPrevious) {
        els.trackBadge.textContent = mergedHeading;
        els.trackBadge.hidden = false;
        els.trackBadge.classList.toggle("is-previous-export", isPrevious);
        if (els.trackBadge.dataset) {
          els.trackBadge.dataset.mergedScope = state.track.scope || "";
          els.trackBadge.dataset.previousExport = isPrevious ? "1" : "";
          els.trackBadge.dataset.editionLanguage = state.track.editionLanguage || "";
        }
      } else {
        els.trackBadge.hidden = true;
        els.trackBadge.textContent = "";
        els.trackBadge.classList.remove("is-previous-export");
        if (els.trackBadge.dataset) {
          delete els.trackBadge.dataset.mergedScope;
          delete els.trackBadge.dataset.previousExport;
          delete els.trackBadge.dataset.editionLanguage;
        }
      }
    }
    if (els.downloadLink) {
      if (enabled && state.track.downloadUrl) {
        els.downloadLink.href = state.track.downloadUrl;
        if (typeof els.downloadLink.setAttribute === "function") {
          els.downloadLink.setAttribute("download", state.track.filename || "");
          if (isPrevious) {
            const dlLabel = langLabel
              ? t("Tải bản xuất trước ({language})", { language: langLabel })
              : t("Tải bản xuất trước");
            els.downloadLink.setAttribute("aria-label", dlLabel);
            els.downloadLink.setAttribute("title", dlLabel);
          } else if (isMerged) {
            const dlLabel = langLabel && mergedScopeLabel
              ? t("Tải MP3 gộp · {language} ({scope})", { language: langLabel, scope: mergedScopeLabel })
              : (mergedScopeLabel
                ? t("Tải MP3 gộp ({scope})", { scope: mergedScopeLabel })
                : t("Tải tệp MP3 gộp"));
            els.downloadLink.setAttribute("aria-label", dlLabel);
            els.downloadLink.setAttribute("title", dlLabel);
          } else if (langLabel) {
            const dlLabel = t("Tải MP3 chương ({language})", { language: langLabel });
            els.downloadLink.setAttribute("aria-label", dlLabel);
            els.downloadLink.setAttribute("title", dlLabel);
          } else {
            els.downloadLink.setAttribute("aria-label", t("Tải MP3 chương hiện tại"));
            els.downloadLink.setAttribute("title", t("Tải MP3 chương"));
          }
        }
        if (els.downloadLink.dataset) {
          els.downloadLink.dataset.trackKind = isMerged ? "merged" : "chapter";
          els.downloadLink.dataset.previousExport = isPrevious ? "1" : "";
          els.downloadLink.dataset.editionLanguage = state.track.editionLanguage || "";
        }
        els.downloadLink.hidden = false;
      } else {
        els.downloadLink.hidden = true;
        if (typeof els.downloadLink.removeAttribute === "function") {
          els.downloadLink.removeAttribute("href");
          els.downloadLink.removeAttribute("download");
        }
        if (typeof els.downloadLink.setAttribute === "function") {
          els.downloadLink.setAttribute("aria-label", t("Tải MP3 chương hiện tại"));
          els.downloadLink.setAttribute("title", t("Tải MP3 chương"));
        }
        if (els.downloadLink.dataset) {
          delete els.downloadLink.dataset.trackKind;
          delete els.downloadLink.dataset.previousExport;
          delete els.downloadLink.dataset.editionLanguage;
        }
      }
    }
  }

  function updateControlsEnabled() {
    const enabled = Boolean(state.track && state.track.audioUrl);
    if (els.dock) {
      els.dock.hidden = !enabled;
      els.dock.classList.toggle("is-idle", !enabled);
    }
    if (!enabled) {
      setVolumePopoverOpen(false);
    }
    if (typeof document !== "undefined" && document.body && document.body.classList) {
      document.body.classList.toggle("has-listening-dock", enabled);
    }
    setButtonDisabled(els.playPauseBtn, !enabled);
    setButtonDisabled(els.seekBackBtn, !enabled);
    setButtonDisabled(els.seekFwdBtn, !enabled);
    if (els.seekRange) els.seekRange.disabled = !enabled;
    syncTrackLabelsAndDownload();
  }

  function abortTimelineFetch() {
    if (state.timelineAbort) {
      try {
        state.timelineAbort.abort();
      } catch (_err) {
        // Ignore abort error.
      }
      state.timelineAbort = null;
    }
  }

  async function fetchTimelineForTrack(track) {
    abortTimelineFetch();
    const seq = ++state.timelineSeq;
    state.peaks = [];
    state.cues = [];
    state.timingAvailable = false;
    state.durationMs = 0;

    if (!track || !track.timelineUrl || typeof callbacks.apiRequest !== "function") {
      drawWaveform();
      return;
    }
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    state.timelineAbort = ctrl;
    try {
      const data = await callbacks.apiRequest(track.timelineUrl, { signal: ctrl ? ctrl.signal : undefined });
      if (seq !== state.timelineSeq || !state.track || state.track.key !== track.key) return;
      state.peaks = Array.isArray(data.peaks) ? data.peaks : [];
      state.cues = Array.isArray(data.cues) ? data.cues : [];
      state.timingAvailable = Boolean(data.timing_available && state.cues.length > 0);
      state.durationMs = Number(data.duration_ms || 0);
      syncTimeAndSeekUi();
      if (typeof callbacks.onTimelineLoaded === "function") {
        callbacks.onTimelineLoaded({
          kind: track.kind === "merged" ? "merged" : "chapter",
          chapterId: track.chapterId,
          audioAvailable: track.kind !== "merged",
          timingAvailable: state.timingAvailable,
          cues: state.cues,
          durationMs: state.durationMs,
        });
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (
        err &&
        (err.status === 409 || err.status === 404) &&
        seq === state.timelineSeq &&
        state.track &&
        state.track.key === track.key &&
        typeof callbacks.onStaleTrack === "function"
      ) {
        callbacks.onStaleTrack(track, err);
      }
      drawWaveform();
    }
  }

  function armSakugaPlayback(track, playPromise) {
    const fx = window.StoryAudiobookFX;
    if (!fx || typeof fx.armPlayback !== "function" || !els.audio) return;
    fx.armPlayback(els.audio, {
      key: track.key,
      src: track.audioUrl,
      kind: track.kind === "merged" ? "merged" : "chapter",
      targetEl: els.playPauseBtn || els.dock,
      playPromise,
    });
  }

  function loadTrack(track, { autoplay = false } = {}) {
    if (!els.audio) return;
    if (!track || !track.audioUrl) {
      clearTrack();
      return;
    }

    const sameTrack = Boolean(
      state.track &&
      state.track.key === track.key &&
      state.track.audioRevision === track.audioRevision &&
      state.track.audioUrl === track.audioUrl,
    );

    if (sameTrack) {
      state.track = Object.assign({}, state.track, {
        title: track.title,
        scope: track.scope,
        scopeLabel: track.scopeLabel,
        isWholeBookFallback: track.isWholeBookFallback,
        isPreviousExport: Boolean(track.isPreviousExport),
        editionLanguage: track.editionLanguage || "",
        editionLanguageLabel: track.editionLanguageLabel || "",
        filename: track.filename,
        downloadUrl: track.downloadUrl,
        timelineUrl: track.timelineUrl,
      });
      updateControlsEnabled();
      if (autoplay) {
        startPlayback();
      }
      return;
    }

    state.track = Object.assign({}, track);
    state.clipStopMs = null;
    state.activeSpanId = null;

    els.audio.src = track.audioUrl;
    els.audio.playbackRate = state.playbackRate;
    els.audio.load();

    updateControlsEnabled();
    syncPlayPauseUi();
    syncTimeAndSeekUi();
    fetchTimelineForTrack(state.track);

    if (autoplay) {
      startPlayback();
    }
  }

  function startPlayback() {
    if (!els.audio || !state.track || !state.track.audioUrl) return;
    els.audio.playbackRate = state.playbackRate;
    const playPromise = els.audio.play();
    armSakugaPlayback(state.track, playPromise);
    if (playPromise && typeof playPromise.catch === "function") {
      playPromise.catch(() => {
        syncPlayPauseUi();
      });
    }
    syncPlayPauseUi();
  }

  function togglePlayPause() {
    if (!els.audio || !state.track) return;
    state.clipStopMs = null;
    if (els.audio.paused || els.audio.ended) {
      startPlayback();
    } else {
      els.audio.pause();
      syncPlayPauseUi();
    }
  }

  function seekBy(deltaSec) {
    if (!els.audio || !state.track) return;
    state.clipStopMs = null;
    const dur = effectiveDurationSec();
    const cur = Number.isFinite(els.audio.currentTime) ? els.audio.currentTime : 0;
    const target = Math.max(0, dur > 0 ? Math.min(dur, cur + deltaSec) : Math.max(0, cur + deltaSec));
    els.audio.currentTime = target;
    syncTimeAndSeekUi();
  }

  function playSpan(spanId) {
    if (!els.audio || !state.track) return;
    const cue = state.cues.find((c) => c.span_id === spanId);
    if (!cue || !state.timingAvailable) {
      state.clipStopMs = null;
      startPlayback();
      return;
    }
    state.clipStopMs = cue.end_ms;
    els.audio.currentTime = Math.max(0, cue.start_ms / 1000);
    state.activeSpanId = cue.span_id;
    if (typeof callbacks.onActiveCue === "function") {
      callbacks.onActiveCue(cue, { autoScroll: false });
    }
    startPlayback();
    syncTimeAndSeekUi();
  }

  function clearTrack() {
    abortTimelineFetch();
    state.timelineSeq += 1;
    state.track = null;
    state.peaks = [];
    state.cues = [];
    state.timingAvailable = false;
    state.durationMs = 0;
    state.clipStopMs = null;
    state.activeSpanId = null;

    if (els.audio) {
      if (typeof els.audio.pause === "function") els.audio.pause();
      if (typeof els.audio.removeAttribute === "function") els.audio.removeAttribute("src");
      if ("src" in els.audio) els.audio.src = "";
      if (typeof els.audio.load === "function") els.audio.load();
    }
    if (els.titleSr) els.titleSr.textContent = t("Chưa chọn chương phát");
    updateControlsEnabled();
    syncPlayPauseUi();
    syncTimeAndSeekUi();
  }

  function releaseForProject(projectId) {
    if (!projectId) return false;
    const belongs = Boolean(
      (state.track && state.track.projectId === projectId) ||
      (els.audio && (
        String(els.audio.getAttribute?.("src") || "").includes(`/api/projects/${encodeURIComponent(projectId)}/`) ||
        String(els.audio.src || "").includes(`/api/projects/${encodeURIComponent(projectId)}/`) ||
        String(els.audio.currentSrc || "").includes(`/api/projects/${encodeURIComponent(projectId)}/`)
      )),
    );
    if (!belongs) return false;
    clearTrack();
    return true;
  }

  function setVolumePopoverOpen(open, { focusToggle = false } = {}) {
    if (!els.volumePopover || !els.volumeToggleBtn) return;
    const isOpen = Boolean(open);
    els.volumePopover.hidden = !isOpen;
    els.volumeToggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");
    if (!isOpen && focusToggle && typeof els.volumeToggleBtn.focus === "function") {
      els.volumeToggleBtn.focus();
    }
  }

  function initVolumeSlider() {
    const audio = els.audio;
    const slider = els.volumeSlider;
    if (!audio || !slider) return;

    function applySliderVolume() {
      const vol = Number(slider.value) / 100;
      if (!Number.isFinite(vol) || vol < 0 || vol > 1) return;
      audio.volume = vol;
      if (vol > 0 && audio.muted) {
        audio.muted = false;
      }
    }

    slider.value ||= slider.getAttribute("value") || "30";
    applySliderVolume();
    slider.addEventListener("input", applySliderVolume);
    slider.addEventListener("change", applySliderVolume);
    audio.addEventListener("volumechange", () => {
      const next = String(audio.muted ? 0 : Math.round(audio.volume * 100));
      if (slider.value !== next) {
        slider.value = next;
      }
    });
  }

  function init(opts = {}) {
    callbacks = Object.assign({}, callbacks, opts);
    els.dock = document.getElementById("listening-dock");
    els.audio = document.getElementById("audio-player");
    els.titleSr = document.getElementById("player-title");
    els.trackBadge = document.getElementById("player-track-badge");
    els.waveformWrap = document.getElementById("waveform-wrap");
    els.canvas = document.getElementById("waveform-canvas");
    els.seekRange = document.getElementById("seek-range");
    els.seekBackBtn = document.getElementById("seek-back-btn");
    els.playPauseBtn = document.getElementById("play-pause-btn");
    els.playIcon = document.getElementById("play-icon-svg");
    els.pauseIcon = document.getElementById("pause-icon-svg");
    els.seekFwdBtn = document.getElementById("seek-fwd-btn");
    els.timeLabel = document.getElementById("player-time");
    els.volumeToggleBtn = document.getElementById("volume-toggle-btn");
    els.volumePopover = document.getElementById("volume-popover");
    els.volumeSlider = document.getElementById("player-volume-slider");
    els.downloadLink = document.getElementById("player-download-link");
    els.speedSelect = document.getElementById("playback-speed-select");
    els.autoScrollSelect = document.getElementById("auto-scroll-select");

    initVolumeSlider();

    if (els.playPauseBtn) {
      els.playPauseBtn.addEventListener("click", () => togglePlayPause());
    }
    if (els.seekBackBtn) {
      els.seekBackBtn.addEventListener("click", () => seekBy(-15));
    }
    if (els.seekFwdBtn) {
      els.seekFwdBtn.addEventListener("click", () => seekBy(15));
    }

    if (els.seekRange) {
      const applySeekFromRange = () => {
        if (!els.audio || !state.track) return;
        const dur = effectiveDurationSec();
        if (dur <= 0) return;
        state.clipStopMs = null;
        const frac = Math.max(0, Math.min(1, Number(els.seekRange.value) / 1000));
        els.audio.currentTime = frac * dur;
        syncTimeAndSeekUi();
      };
      els.seekRange.addEventListener("pointerdown", () => { state.seekingByUser = true; });
      els.seekRange.addEventListener("input", applySeekFromRange);
      els.seekRange.addEventListener("change", () => {
        state.seekingByUser = false;
        applySeekFromRange();
      });
    }

    if (els.speedSelect) {
      els.speedSelect.addEventListener("change", () => {
        const rate = Number(els.speedSelect.value);
        if (Number.isFinite(rate) && rate >= 0.5 && rate <= 3) {
          state.playbackRate = rate;
          if (els.audio) els.audio.playbackRate = rate;
        }
      });
    }

    if (els.autoScrollSelect) {
      els.autoScrollSelect.addEventListener("change", () => {
        state.autoScroll = els.autoScrollSelect.value !== "off";
      });
    }

    if (els.volumeToggleBtn && els.volumePopover) {
      els.volumeToggleBtn.addEventListener("click", (evt) => {
        if (evt && typeof evt.stopPropagation === "function") evt.stopPropagation();
        setVolumePopoverOpen(els.volumePopover.hidden);
      });
      els.volumePopover.addEventListener("keydown", (evt) => {
        if (evt.key === "Escape") {
          evt.preventDefault();
          setVolumePopoverOpen(false, { focusToggle: true });
        }
      });
      if (typeof document.addEventListener === "function") {
        document.addEventListener("click", (evt) => {
          if (els.volumePopover.hidden) return;
          const wrap =
            (typeof els.volumeToggleBtn.closest === "function" && els.volumeToggleBtn.closest(".volume-control-wrap")) ||
            els.volumePopover.parentNode ||
            els.volumeToggleBtn.parentNode;
          if (wrap && typeof wrap.contains === "function" && evt.target && wrap.contains(evt.target)) {
            return;
          }
          setVolumePopoverOpen(false);
        });
      }
    }

    if (els.audio) {
      els.audio.addEventListener("loadedmetadata", () => {
        els.audio.playbackRate = state.playbackRate;
        syncTimeAndSeekUi();
      });
      els.audio.addEventListener("play", syncPlayPauseUi);
      els.audio.addEventListener("playing", syncPlayPauseUi);
      els.audio.addEventListener("pause", syncPlayPauseUi);
      els.audio.addEventListener("ended", () => {
        state.clipStopMs = null;
        syncPlayPauseUi();
        syncTimeAndSeekUi();
      });
      els.audio.addEventListener("seeked", () => {
        syncTimeAndSeekUi();
        if (state.timingAvailable && state.cues.length > 0) {
          const ms = Math.round((els.audio.currentTime || 0) * 1000);
          const cue = findCueAtMs(state.cues, ms);
          if (cue && cue.span_id !== state.activeSpanId) {
            state.activeSpanId = cue.span_id;
            if (typeof callbacks.onActiveCue === "function") {
              callbacks.onActiveCue(cue, { autoScroll: state.autoScroll });
            }
          }
        }
      });
      els.audio.addEventListener("timeupdate", () => {
        const ms = Math.round((els.audio.currentTime || 0) * 1000);
        if (state.clipStopMs !== null && ms >= state.clipStopMs) {
          state.clipStopMs = null;
          els.audio.pause();
          syncPlayPauseUi();
        }
        syncTimeAndSeekUi();
        if (state.timingAvailable && state.cues.length > 0) {
          const cue = findCueAtMs(state.cues, ms);
          const nextId = cue ? cue.span_id : null;
          if (nextId !== state.activeSpanId) {
            state.activeSpanId = nextId;
            if (typeof callbacks.onActiveCue === "function") {
              callbacks.onActiveCue(cue, { autoScroll: state.autoScroll });
            }
          }
        }
      });
      els.audio.addEventListener("error", () => {
        if (!els.audio.getAttribute("src")) return;
        if (typeof callbacks.onAudioError === "function") {
          callbacks.onAudioError(state.track);
        } else if (typeof callbacks.onError === "function") {
          callbacks.onError(t("Không phát được tệp MP3 này."));
        }
      });
    }

    if (typeof ResizeObserver === "function" && els.waveformWrap) {
      state.resizeObserver = new ResizeObserver(() => drawWaveform());
      state.resizeObserver.observe(els.waveformWrap);
    }

    updateControlsEnabled();
    syncPlayPauseUi();
    syncTimeAndSeekUi();
  }

  function refreshLocale() {
    syncPlayPauseUi();
    syncTrackLabelsAndDownload();
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("studio:localechange", refreshLocale);
  }

  window.StoryAudiobookPlayer = {
    init,
    loadTrack,
    clearTrack,
    playSpan,
    togglePlayPause,
    seekBy,
    releaseForProject,
    setVolumePopoverOpen,
    refreshLocale,
    getState: () => ({
      track: state.track,
      timingAvailable: state.timingAvailable,
      cuesCount: state.cues.length,
      playbackRate: state.playbackRate,
      autoScroll: state.autoScroll,
    }),
  };
})();
