import { useEffect, useMemo } from "react";

const MAX_TRACKED_JOBS = 32;

function rememberBounded(set, key) {
  if (set.size >= MAX_TRACKED_JOBS) {
    const oldest = set.values().next().value;
    if (oldest !== undefined) {
      set.delete(oldest);
    }
  }
  set.add(key);
}

function isVisibleElement(el) {
  if (!el || el.hidden || el.isConnected === false) {
    return false;
  }
  if (typeof el.getBoundingClientRect !== "function") {
    return false;
  }
  const rect = el.getBoundingClientRect();
  return Boolean(rect && rect.width > 0 && rect.height > 0);
}

function matchesAudioSource(audioEl, expectedSrc) {
  if (!expectedSrc) {
    return true;
  }
  const attrSrc =
    typeof audioEl.getAttribute === "function" ? audioEl.getAttribute("src") || "" : "";
  const propSrc = typeof audioEl.src === "string" ? audioEl.src : "";
  const curSrc = typeof audioEl.currentSrc === "string" ? audioEl.currentSrc : "";
  const candidates = [attrSrc, propSrc, curSrc].filter(Boolean);
  if (candidates.length === 0) {
    return false;
  }
  return candidates.some((src) => src === expectedSrc || src.endsWith(expectedSrc));
}

function normalizeVolume(value) {
  return value === undefined || value === null ? null : value;
}

function buildJobIdentity(detail) {
  if (!detail || !detail.id || !detail.job) {
    return null;
  }
  const job = detail.job;
  const startedAt = typeof job.started_at === "string" ? job.started_at.trim() : "";
  if (!startedAt) {
    return null;
  }
  const detailVol = normalizeVolume(detail.selected_volume_id);
  const jobVol = normalizeVolume(job.volume_id);
  if (detailVol !== jobVol) {
    return null;
  }
  const runNum = Number.isInteger(job.run_number)
    ? job.run_number
    : Number.isInteger(detail.active_run_number)
      ? detail.active_run_number
      : "";
  const scope = detailVol === null ? "all" : String(detailVol);
  return `${detail.id}|${runNum}|${scope}|${startedAt}`;
}

function hasFinishedStudioPipeline(detail) {
  if (!detail) {
    return false;
  }
  if (Array.isArray(detail.phases) && detail.phases.length > 0) {
    const mergePhase = detail.phases.find((p) => p && p.id === "merge_export");
    if (mergePhase && mergePhase.state === "done") {
      return true;
    }
    if (detail.phases.length >= 5 && detail.phases.every((p) => p && p.state === "done")) {
      return true;
    }
  }
  if (detail.action === "finished" && detail.stats) {
    const included = Number(detail.stats.included_chapters || 0);
    const current = Number(detail.stats.current_audio_chapters || 0);
    return included > 0 && current >= included;
  }
  return false;
}

/**
 * Per-mount Sakuga VFX feedback feature (import/append success, owner-initiated audio
 * playback on real `playing`, and active->completed Phase 5 pipeline completion).
 *
 * Exposes the exact external StoryAudiobookFX contract plus `.dispose()` for clean
 * unmount teardown of listeners, pending tokens, and global bindings.
 */
export function createFeedbackFeature(services = {}) {
  const win = services.win !== undefined ? services.win : typeof window !== "undefined" ? window : null;
  const doc = services.doc !== undefined ? services.doc : typeof document !== "undefined" ? document : null;
  const exposeGlobal = services.exposeGlobal !== false;

  const observedActiveJobs = new Set();
  const celebratedJobs = new Set();
  const audioStates = new Map();
  let disposed = false;

  function getFx() {
    if (disposed || !win || !doc) {
      return null;
    }
    const fx =
      typeof services.getFx === "function"
        ? services.getFx()
        : win.SakugaFX || win.StoryAudiobookSakugaFX;
    if (!fx || fx.calm) {
      return null;
    }
    if (typeof doc.body === "undefined" || !doc.body) {
      return null;
    }
    const path2dCtor = typeof Path2D === "function" ? Path2D : win.Path2D;
    if (typeof win.requestAnimationFrame !== "function" || typeof path2dCtor !== "function") {
      return null;
    }
    return fx;
  }

  function clampToViewport(pt, margin = 28) {
    const vw = win && typeof win.innerWidth === "number" && win.innerWidth > 0 ? win.innerWidth : 1024;
    const vh = win && typeof win.innerHeight === "number" && win.innerHeight > 0 ? win.innerHeight : 768;
    const sx = win && typeof win.scrollX === "number" ? win.scrollX : 0;
    const sy = win && typeof win.scrollY === "number" ? win.scrollY : 0;
    const padX = Math.min(margin, Math.max(8, vw / 4));
    const padY = Math.min(margin, Math.max(8, vh / 4));
    return {
      x: Math.min(sx + vw - padX, Math.max(sx + padX, pt.x)),
      y: Math.min(sy + vh - padY, Math.max(sy + padY, pt.y)),
    };
  }

  function resolveAnchor(fx, candidates, fxFrac, fyFrac, fallbackPt) {
    for (const candidate of candidates) {
      if (isVisibleElement(candidate)) {
        const pt = fx.at(candidate, fxFrac, fyFrac);
        return clampToViewport(pt);
      }
    }
    const sx = win && typeof win.scrollX === "number" ? win.scrollX : 0;
    const sy = win && typeof win.scrollY === "number" ? win.scrollY : 0;
    return clampToViewport({ x: sx + fallbackPt.x, y: sy + fallbackPt.y });
  }

  function getAudioState(audioEl) {
    let st = audioStates.get(audioEl);
    if (!st) {
      st = {
        token: 0,
        pending: null,
        lastFiredSourceKey: null,
        bound: false,
        onPlaying: null,
        onError: null,
      };
      audioStates.set(audioEl, st);
    }
    return st;
  }

  function emitPlaybackEffect(pending) {
    const fx = getFx();
    if (!fx || !doc) {
      return false;
    }
    const vw = win && typeof win.innerWidth === "number" && win.innerWidth > 0 ? win.innerWidth : 1024;
    const vh = win && typeof win.innerHeight === "number" && win.innerHeight > 0 ? win.innerHeight : 768;
    const candidates = [
      pending.targetEl,
      pending.kind === "merged" ? doc.getElementById("play-merged-btn") : null,
      doc.getElementById("play-pause-btn"),
      doc.getElementById("waveform-wrap"),
      doc.getElementById("player-title"),
      doc.getElementById("listening-dock"),
    ];
    const anchorEl = candidates.find((el) => isVisibleElement(el)) || null;
    const fxFrac = anchorEl && anchorEl.id === "player-title" ? 0.92 : 0.5;
    const pt = resolveAnchor(
      fx,
      anchorEl ? [anchorEl] : candidates,
      fxFrac,
      0.5,
      { x: Math.min(260, vw * 0.45), y: Math.max(48, vh - 44) }
    );
    fx.ring(pt.x, pt.y, { rx: 26, ry: 10, life: 0.36, w: 3.0 });
    fx.kira(pt.x + 16, pt.y - 10, { r: 7, life: 0.4 });
    fx.kira(pt.x - 14, pt.y + 7, { r: 5, life: 0.34, col: "#C4B5FD" });
    return true;
  }

  function bindAudioListeners(audioEl, st) {
    if (st.bound || typeof audioEl.addEventListener !== "function") {
      return;
    }
    st.bound = true;

    st.onPlaying = () => {
      try {
        if (disposed) {
          st.pending = null;
          return;
        }
        const pending = st.pending;
        if (!pending) {
          return;
        }
        if (audioEl.error || audioEl.paused === true) {
          st.pending = null;
          return;
        }
        if (!matchesAudioSource(audioEl, pending.src)) {
          return;
        }
        // Consume immediately so rebuffering or pause/resume never repeats the reaction.
        st.pending = null;
        st.lastFiredSourceKey = pending.sourceKey;
        emitPlaybackEffect(pending);
      } catch (_err) {
        st.pending = null;
      }
    };

    st.onError = () => {
      if (st.pending && matchesAudioSource(audioEl, st.pending.src)) {
        st.pending = null;
        st.lastFiredSourceKey = null;
      } else if (!st.pending) {
        st.lastFiredSourceKey = null;
      }
    };

    audioEl.addEventListener("playing", st.onPlaying);
    audioEl.addEventListener("error", st.onError);
  }

  function armPlayback(audioEl, options = {}) {
    try {
      if (disposed || !audioEl) {
        return false;
      }
      const st = getAudioState(audioEl);
      bindAudioListeners(audioEl, st);

      const key = typeof options.key === "string" ? options.key : "";
      const src = typeof options.src === "string" ? options.src : "";
      const sourceKey = `${key}|${src}`;
      if (sourceKey && st.lastFiredSourceKey === sourceKey) {
        st.pending = null;
        return false;
      }

      const token = ++st.token;
      st.pending = {
        token,
        sourceKey,
        key,
        src,
        kind: options.kind === "merged" ? "merged" : "chapter",
        targetEl: options.targetEl || null,
      };

      const playPromise = options.playPromise;
      if (playPromise && typeof playPromise.then === "function") {
        playPromise.then(null, () => {
          if (!disposed && st.pending && st.pending.token === token) {
            st.pending = null;
          }
        });
      }
      return true;
    } catch (_err) {
      return false;
    }
  }

  function onImportSuccess(options = {}) {
    try {
      if (disposed || !doc) {
        return false;
      }
      const fx = getFx();
      if (!fx) {
        return false;
      }
      const mode = options.mode === "append" ? "append" : "import";
      const vw = win && typeof win.innerWidth === "number" && win.innerWidth > 0 ? win.innerWidth : 1024;
      const toastEl = doc.getElementById("toast-banner");
      const candidates = [
        options.targetEl || null,
        toastEl,
        mode === "append" ? doc.getElementById("append-volume-btn") : doc.getElementById("project-title"),
        doc.getElementById("project-title"),
      ];
      const anchorEl = candidates.find((el) => isVisibleElement(el)) || null;
      const fxFrac = anchorEl && toastEl && anchorEl === toastEl ? 0.92 : 0.85;
      const pt = resolveAnchor(
        fx,
        anchorEl ? [anchorEl] : candidates,
        fxFrac,
        0.5,
        { x: Math.max(80, vw - 96), y: 56 }
      );

      if (mode === "append") {
        fx.burst(pt.x, pt.y, { r: 24, spikes: 9, life: 0.28 });
        fx.shards(pt.x, pt.y, {
          n: 4,
          speed: 135,
          size: 3.6,
          life: 0.38,
          dir: -Math.PI / 2,
          arc: Math.PI,
          grav: 340,
        });
      } else {
        fx.burst(pt.x, pt.y, { r: 30, spikes: 11, life: 0.3 });
        fx.shards(pt.x, pt.y, {
          n: 5,
          speed: 145,
          size: 4.0,
          life: 0.42,
          dir: -Math.PI / 2,
          arc: Math.PI * 1.1,
          grav: 360,
        });
      }
      return true;
    } catch (_err) {
      return false;
    }
  }

  function observeProjectDetail(detail, options = {}) {
    try {
      if (disposed || !doc) {
        return false;
      }
      const jobKey = buildJobIdentity(detail);
      if (!jobKey) {
        return false;
      }
      const job = detail.job;
      if (job.active === true) {
        rememberBounded(observedActiveJobs, jobKey);
        return false;
      }
      if (job.status !== "completed") {
        observedActiveJobs.delete(jobKey);
        return false;
      }
      if (!observedActiveJobs.has(jobKey) || celebratedJobs.has(jobKey)) {
        return false;
      }
      if (!hasFinishedStudioPipeline(detail)) {
        observedActiveJobs.delete(jobKey);
        return false;
      }

      observedActiveJobs.delete(jobKey);
      rememberBounded(celebratedJobs, jobKey);

      if (typeof options.onComplete === "function") {
        try {
          options.onComplete(detail);
        } catch (_err) {
          // Never break VFX bridge if caller completion callback throws.
        }
      }

      const fx = getFx();
      if (!fx) {
        return false;
      }
      const vw = win && typeof win.innerWidth === "number" && win.innerWidth > 0 ? win.innerWidth : 1024;
      const candidates = [
        options.targetEl || null,
        doc.getElementById("phase-strip"),
        doc.getElementById("primary-action-btn"),
        doc.getElementById("project-title"),
      ];
      const pt = resolveAnchor(fx, candidates, 0.92, 0.5, { x: Math.max(80, vw - 110), y: 120 });
      fx.burst(pt.x, pt.y, { r: 28, spikes: 11, life: 0.3 });
      fx.kira(pt.x + 16, pt.y - 10, { r: 7.5, life: 0.4 });
      fx.kira(pt.x - 14, pt.y + 8, { r: 5.5, life: 0.34, col: "#C4B5FD" });
      return true;
    } catch (_err) {
      return false;
    }
  }

  function resetState(audioEl) {
    observedActiveJobs.clear();
    celebratedJobs.clear();
    if (audioEl && audioStates.has(audioEl)) {
      const st = audioStates.get(audioEl);
      st.pending = null;
      st.lastFiredSourceKey = null;
    }
  }

  function dispose() {
    if (disposed) {
      return;
    }
    disposed = true;
    observedActiveJobs.clear();
    celebratedJobs.clear();
    for (const [audioEl, st] of audioStates.entries()) {
      st.pending = null;
      st.lastFiredSourceKey = null;
      if (st.bound && audioEl && typeof audioEl.removeEventListener === "function") {
        if (st.onPlaying) audioEl.removeEventListener("playing", st.onPlaying);
        if (st.onError) audioEl.removeEventListener("error", st.onError);
      }
      st.bound = false;
      st.onPlaying = null;
      st.onError = null;
    }
    audioStates.clear();
    if (exposeGlobal && win && win.StoryAudiobookFX === api) {
      delete win.StoryAudiobookFX;
    }
  }

  // Plain mutable API object so external hooks/instrumentation (e.g. window.StoryAudiobookFX.onImportSuccess)
  // observe calls made through either the returned handle or the global alias.
  const api = {
    onImportSuccess,
    armPlayback,
    observeProjectDetail,
    resetState,
    dispose,
  };

  if (exposeGlobal && win) {
    win.StoryAudiobookFX = api;
  }

  return api;
}

/**
 * React hook mounting a per-mount Sakuga feedback feature and disposing it cleanly on unmount.
 */
export function useFeedbackFeature(services = {}) {
  const win = services.win;
  const doc = services.doc;
  const getFx = services.getFx;
  const exposeGlobal = services.exposeGlobal;

  const feature = useMemo(
    () => createFeedbackFeature({ win, doc, getFx, exposeGlobal }),
    [win, doc, getFx, exposeGlobal]
  );

  useEffect(() => () => feature.dispose(), [feature]);

  return feature;
}
