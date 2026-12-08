"use strict";

/*
 * StoryAudiobook Sakuga VFX feedback bridge.
 *
 * Strictly opt-in canvas reactions anchored to real app milestones:
 * 1. Import / append volume success -> short burst + shards at the visible success toast edge.
 * 2. Owner-initiated audio playback -> small ring + kira once per selected source on real
 *    HTMLAudioElement `playing` (cleared on failure/rebuffer so it never repeats).
 * 3. Phase 5 (merge_export) / full 5-phase pipeline completion -> compact burst + kira only after
 *    actively observing the same (project, run, volume, job started_at) transition from active -> completed.
 *
 * Safe no-op under prefers-reduced-motion, unsupported browsers, and Node test harnesses.
 * Idle state uses 0 canvases and 0 RAF loops.
 */
(() => {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return;
  }
  if (window.StoryAudiobookFX) {
    return;
  }

  const MAX_TRACKED_JOBS = 32;
  const observedActiveJobs = new Set();
  const celebratedJobs = new Set();
  const audioStates = new WeakMap();

  function getFx() {
    const fx = window.SakugaFX || window.StoryAudiobookSakugaFX;
    if (!fx || fx.calm) {
      return null;
    }
    if (typeof document.body === "undefined" || !document.body) {
      return null;
    }
    if (typeof window.requestAnimationFrame !== "function" || typeof Path2D !== "function") {
      return null;
    }
    return fx;
  }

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

  function clampToViewport(pt, margin = 28) {
    const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1024;
    const vh = typeof window.innerHeight === "number" && window.innerHeight > 0 ? window.innerHeight : 768;
    const sx = typeof window.scrollX === "number" ? window.scrollX : 0;
    const sy = typeof window.scrollY === "number" ? window.scrollY : 0;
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
    const sx = typeof window.scrollX === "number" ? window.scrollX : 0;
    const sy = typeof window.scrollY === "number" ? window.scrollY : 0;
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
      };
      audioStates.set(audioEl, st);
    }
    return st;
  }

  function matchesAudioSource(audioEl, expectedSrc) {
    if (!expectedSrc) {
      return true;
    }
    const attrSrc = typeof audioEl.getAttribute === "function" ? (audioEl.getAttribute("src") || "") : "";
    const propSrc = typeof audioEl.src === "string" ? audioEl.src : "";
    const curSrc = typeof audioEl.currentSrc === "string" ? audioEl.currentSrc : "";
    const candidates = [attrSrc, propSrc, curSrc].filter(Boolean);
    if (candidates.length === 0) {
      return false;
    }
    return candidates.some((src) => src === expectedSrc || src.endsWith(expectedSrc));
  }

  function emitPlaybackEffect(pending) {
    const fx = getFx();
    if (!fx) {
      return false;
    }
    const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1024;
    const vh = typeof window.innerHeight === "number" && window.innerHeight > 0 ? window.innerHeight : 768;
    const candidates = [
      pending.targetEl,
      pending.kind === "merged" ? document.getElementById("play-merged-btn") : null,
      document.getElementById("play-pause-btn"),
      document.getElementById("waveform-wrap"),
      document.getElementById("player-title"),
      document.getElementById("listening-dock"),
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
    fx.kira(pt.x + 16, pt.y - 10, { r: 7, life: 0.40 });
    fx.kira(pt.x - 14, pt.y + 7, { r: 5, life: 0.34, col: "#C4B5FD" });
    return true;
  }

  function bindAudioListeners(audioEl, st) {
    if (st.bound || typeof audioEl.addEventListener !== "function") {
      return;
    }
    st.bound = true;

    audioEl.addEventListener("playing", () => {
      try {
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
    });

    audioEl.addEventListener("error", () => {
      if (st.pending && matchesAudioSource(audioEl, st.pending.src)) {
        st.pending = null;
        st.lastFiredSourceKey = null;
      } else if (!st.pending) {
        st.lastFiredSourceKey = null;
      }
    });
  }

  function armPlayback(audioEl, options = {}) {
    try {
      if (!audioEl) {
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
          if (st.pending && st.pending.token === token) {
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
      const fx = getFx();
      if (!fx) {
        return false;
      }
      const mode = options.mode === "append" ? "append" : "import";
      const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1024;
      const toastEl = document.getElementById("toast-banner");
      const candidates = [
        options.targetEl || null,
        toastEl,
        mode === "append" ? document.getElementById("append-volume-btn") : document.getElementById("project-title"),
        document.getElementById("project-title"),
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
        fx.shards(pt.x, pt.y, { n: 4, speed: 135, size: 3.6, life: 0.38, dir: -Math.PI / 2, arc: Math.PI, grav: 340 });
      } else {
        fx.burst(pt.x, pt.y, { r: 30, spikes: 11, life: 0.30 });
        fx.shards(pt.x, pt.y, { n: 5, speed: 145, size: 4.0, life: 0.42, dir: -Math.PI / 2, arc: Math.PI * 1.1, grav: 360 });
      }
      return true;
    } catch (_err) {
      return false;
    }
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
      : (Number.isInteger(detail.active_run_number) ? detail.active_run_number : "");
    const scope = detailVol === null ? "all" : String(detailVol);
    return `${detail.id}|${runNum}|${scope}|${startedAt}`;
  }

  function hasFinishedStudioPipeline(detail) {
    if (!detail) {
      return false;
    }
    // 5-phase Studio completion: Phase 5 (merge_export) done OR all 5 phases done
    if (Array.isArray(detail.phases) && detail.phases.length > 0) {
      const mergePhase = detail.phases.find((p) => p && p.id === "merge_export");
      if (mergePhase && mergePhase.state === "done") {
        return true;
      }
      if (detail.phases.length >= 5 && detail.phases.every((p) => p && p.state === "done")) {
        return true;
      }
    }
    // Compatibility fallback for older detail shapes
    if (detail.action === "finished" && detail.stats) {
      const included = Number(detail.stats.included_chapters || 0);
      const current = Number(detail.stats.current_audio_chapters || 0);
      return included > 0 && current >= included;
    }
    return false;
  }

  function observeProjectDetail(detail, options = {}) {
    try {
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
      const vw = typeof window.innerWidth === "number" && window.innerWidth > 0 ? window.innerWidth : 1024;
      const candidates = [
        options.targetEl || null,
        document.getElementById("phase-strip"),
        document.getElementById("primary-action-btn"),
        document.getElementById("project-title"),
      ];
      const pt = resolveAnchor(fx, candidates, 0.92, 0.5, { x: Math.max(80, vw - 110), y: 120 });
      fx.burst(pt.x, pt.y, { r: 28, spikes: 11, life: 0.30 });
      fx.kira(pt.x + 16, pt.y - 10, { r: 7.5, life: 0.40 });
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

  window.StoryAudiobookFX = {
    onImportSuccess,
    armPlayback,
    observeProjectDetail,
    resetState,
  };
})();
