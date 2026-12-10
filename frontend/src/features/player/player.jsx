import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useSyncExternalStore,
} from "react";
import {
  PlayerPlayPauseGlyphs as DefaultPlayerPlayPauseGlyphs,
  PlayerTimeReadout as DefaultPlayerTimeReadout,
  PlayerTrackBadge as DefaultPlayerTrackBadge,
  PlayerTrackTitle as DefaultPlayerTrackTitle,
} from "./components/PlayerPresentation.jsx";
import {
  computeEffectiveDurationSec,
  createTranslator,
  describeClockPresentation,
  describePlayPausePresentation,
  describeTrackPresentation,
  drawWaveformToCanvas,
  findCueAtMs,
  isTrackOwnedByProject,
  resolveService,
} from "./playerModel.js";
import {
  INITIAL_PLAYER_SNAPSHOT,
  createEmptyDockElements,
  createPlayerStore,
} from "./playerStore.js";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

const NOOP = () => {};
const NOOP_SUBSCRIBE = () => NOOP;
const GET_INITIAL_SNAPSHOT = () => INITIAL_PLAYER_SNAPSHOT;

export const PlayerFeatureContext = createContext(null);
PlayerFeatureContext.displayName = "PlayerFeatureContext";

function getDevicePixelRatio() {
  if (typeof globalThis !== "undefined" && Number.isFinite(globalThis.devicePixelRatio)) {
    return globalThis.devicePixelRatio || 1;
  }
  return 1;
}

function syncSakugaButtonHostDisabled(el, disabled) {
  if (!el) return;
  const isOff = Boolean(disabled);
  if ("disabled" in el) {
    el.disabled = isOff;
  } else if (typeof el.toggleAttribute === "function") {
    el.toggleAttribute("disabled", isOff);
  }
}

function syncSakugaSelectHostValue(el, value) {
  if (!el) return;
  const desired = value === null || value === undefined ? "" : String(value);
  if (el.value !== desired) {
    el.value = desired;
  }
}

/**
 * Scoped native effects for the React-owned `<ListeningDock />`:
 * - Native <audio> media events & <sakuga-slider> volume binding
 * - ResizeObserver & HiDPI <canvas> waveform rendering
 * - requestAnimationFrame waveform progress animation while playing
 * - document.body `has-listening-dock` class
 * - Document outside-click dismissal while volume popover is open
 * - Locale change subscription
 */
function usePlayerNativeEffects(dockApi, snap, getEls, active, { enabled, volumeOpen }) {
  const elsGetterRef = useRef(getEls);
  elsGetterRef.current = getEls;

  // 1) Native <audio> media listeners, <sakuga-slider> volume sync, ResizeObserver, locale.
  useIsomorphicLayoutEffect(() => {
    if (!active || !dockApi) return undefined;
    const els = elsGetterRef.current();
    const cleanups = [
      dockApi.bindAudioListeners(els.audio, els.volumeSlider),
      dockApi.bindWaveformResize(els.waveformWrap),
      dockApi.bindLocaleChanges(),
    ];
    return () => {
      for (const fn of cleanups) {
        if (typeof fn === "function") {
          try {
            fn();
          } catch (_err) {
            // Ignore cleanup errors.
          }
        }
      }
    };
  }, [dockApi, active]);

  // 2) Body class reflecting dock visibility (cleared on unmount or idle).
  useIsomorphicLayoutEffect(() => {
    if (!active || !dockApi) return undefined;
    const doc = dockApi.getDoc();
    if (!doc || !doc.body || !doc.body.classList) return undefined;
    doc.body.classList.toggle("has-listening-dock", Boolean(enabled));
    return () => {
      doc.body.classList.remove("has-listening-dock");
    };
  }, [dockApi, active, enabled]);

  // 3) HiDPI waveform canvas draw on state/track/time/peak updates.
  useIsomorphicLayoutEffect(() => {
    if (!active || !dockApi) return;
    dockApi.drawCurrentWaveform();
  }, [
    dockApi,
    active,
    enabled,
    snap.track,
    snap.peaks,
    snap.currentTime,
    snap.durationSec,
    snap.waveformTick,
    snap.initSeq,
  ]);

  // 4) Smooth RAF waveform progress animation while actively playing.
  useEffect(() => {
    if (!active || !dockApi || !snap.isPlaying) return undefined;
    if (
      typeof requestAnimationFrame !== "function" ||
      typeof cancelAnimationFrame !== "function"
    ) {
      return undefined;
    }
    let rafId = 0;
    const tick = () => {
      if (dockApi.isDisposed()) return;
      const audio = dockApi.getAudioEl();
      if (!audio || audio.paused || audio.ended) return;
      dockApi.drawCurrentWaveform();
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
    return () => {
      if (rafId) cancelAnimationFrame(rafId);
    };
  }, [dockApi, active, snap.isPlaying, snap.initSeq]);

  // 5) Document outside-click handler ONLY while volume popover is open.
  useEffect(() => {
    if (!active || !dockApi || !volumeOpen) return undefined;
    const els = elsGetterRef.current();
    return dockApi.bindVolumeOutsideClick(els.volumeToggleBtn, els.volumePopover);
  }, [dockApi, active, volumeOpen]);
}

/**
 * React hook binding `<ListeningDock />` in normal Studio directly to the
 * production `createPlayerFeature` store, view model, JSX control handlers,
 * and scoped native media/canvas/ResizeObserver effects.
 *
 * When `player` is null (SSR & initial hydration before `session` attaches),
 * returns inert SSR-exact defaults with zero browser side effects.
 */
export function useListeningDock(player, translateFn) {
  const ctxPlayer = useContext(PlayerFeatureContext);
  const resolvedPlayer = player || ctxPlayer || null;
  const dockApi = resolvedPlayer && resolvedPlayer._dock ? resolvedPlayer._dock : null;
  const isBound = Boolean(dockApi);

  const subscribe = useCallback(
    (listener) => (dockApi ? dockApi.store.subscribe(listener) : NOOP_SUBSCRIBE(listener)),
    [dockApi],
  );
  const getSnapshot = useCallback(
    () => (dockApi ? dockApi.store.getSnapshot() : INITIAL_PLAYER_SNAPSHOT),
    [dockApi],
  );

  const snap = useSyncExternalStore(subscribe, getSnapshot, GET_INITIAL_SNAPSHOT);

  const dockRef = useRef(null);
  const audioRef = useRef(null);
  const waveformWrapRef = useRef(null);
  const canvasRef = useRef(null);
  const seekRangeRef = useRef(null);
  const seekBackHostRef = useRef(null);
  const seekBackBtnRef = useRef(null);
  const playPauseHostRef = useRef(null);
  const playPauseBtnRef = useRef(null);
  const seekFwdHostRef = useRef(null);
  const seekFwdBtnRef = useRef(null);
  const volumeToggleRef = useRef(null);
  const volumePopoverRef = useRef(null);
  const volumeSliderRef = useRef(null);
  const speedSelectNodeRef = useRef(null);
  const autoScrollSelectNodeRef = useRef(null);

  const getReactEls = useCallback(
    () => ({
      dock: dockRef.current,
      audio: audioRef.current,
      waveformWrap: waveformWrapRef.current,
      canvas: canvasRef.current,
      seekRange: seekRangeRef.current,
      seekBackBtn: seekBackBtnRef.current,
      playPauseBtn: playPauseBtnRef.current,
      seekFwdBtn: seekFwdBtnRef.current,
      volumeToggleBtn: volumeToggleRef.current,
      volumePopover: volumePopoverRef.current,
      volumeSlider: volumeSliderRef.current,
      speedSelect: speedSelectNodeRef.current,
      autoScrollSelect: autoScrollSelectNodeRef.current,
    }),
    [],
  );

  const activeT = typeof translateFn === "function" ? translateFn : dockApi ? dockApi.t : (s) => String(s ?? "");
  const pres = describeTrackPresentation(snap.track, activeT);
  const clock = describeClockPresentation(snap.currentTime, snap.durationSec);
  const playPause = describePlayPausePresentation(snap.isPlaying, activeT);
  const volumeOpen = Boolean(pres.enabled && snap.volumePopoverOpen);
  const seekValue =
    snap.seekingByUser && snap.seekDraftValue !== null
      ? snap.seekDraftValue
      : clock.seekValue;
  const speedValue = String(snap.playbackRate);
  const autoScrollValue = snap.autoScroll ? "on" : "off";

  // Register live React dock refs with the player controller.
  useIsomorphicLayoutEffect(() => {
    if (!dockApi) return undefined;
    return dockApi.attachReactDock(getReactEls());
  }, [dockApi, getReactEls]);

  // Scoped genuine native effects (media listeners, canvas, ResizeObserver, RAF, body class, outside click).
  usePlayerNativeEffects(dockApi, snap, getReactEls, isBound, {
    enabled: pres.enabled,
    volumeOpen,
  });

  // Sync custom element host `.disabled` on <sakuga-studio-button> wrappers post-hydration.
  useIsomorphicLayoutEffect(() => {
    if (!isBound) return;
    const isOff = !pres.enabled;
    syncSakugaButtonHostDisabled(seekBackHostRef.current, isOff);
    syncSakugaButtonHostDisabled(playPauseHostRef.current, isOff);
    syncSakugaButtonHostDisabled(seekFwdHostRef.current, isOff);
  }, [isBound, pres.enabled]);

  // Sync custom element `.value` on <sakuga-select> controls post-hydration.
  useIsomorphicLayoutEffect(() => {
    if (!isBound) return;
    syncSakugaSelectHostValue(speedSelectNodeRef.current, speedValue);
  }, [isBound, speedValue]);

  useIsomorphicLayoutEffect(() => {
    if (!isBound) return;
    syncSakugaSelectHostValue(autoScrollSelectNodeRef.current, autoScrollValue);
  }, [isBound, autoScrollValue]);

  // Native change/non-bubbling interop for range release and custom-element selects.
  useIsomorphicLayoutEffect(() => {
    if (!dockApi) return undefined;
    const cleanups = [];
    const rangeEl = seekRangeRef.current;
    if (rangeEl && typeof rangeEl.addEventListener === "function") {
      const onNativeInput = (ev) => {
        if (ev && ev.bubbles) return;
        dockApi.handlers.onSeekInput(rangeEl.value);
      };
      const onNativeChange = () => {
        dockApi.handlers.onSeekCommit(rangeEl.value);
      };
      rangeEl.addEventListener("input", onNativeInput);
      rangeEl.addEventListener("change", onNativeChange);
      cleanups.push(() => {
        rangeEl.removeEventListener("input", onNativeInput);
        rangeEl.removeEventListener("change", onNativeChange);
      });
    }
    const speedEl = speedSelectNodeRef.current;
    if (speedEl && typeof speedEl.addEventListener === "function") {
      const onNativeSpeedChange = (ev) => {
        if (ev && ev.bubbles) return;
        dockApi.handlers.onSpeedChange(speedEl.value);
      };
      speedEl.addEventListener("change", onNativeSpeedChange);
      cleanups.push(() => speedEl.removeEventListener("change", onNativeSpeedChange));
    }
    const autoEl = autoScrollSelectNodeRef.current;
    if (autoEl && typeof autoEl.addEventListener === "function") {
      const onNativeAutoChange = (ev) => {
        if (ev && ev.bubbles) return;
        dockApi.handlers.onAutoScrollChange(autoEl.value);
      };
      autoEl.addEventListener("change", onNativeAutoChange);
      cleanups.push(() => autoEl.removeEventListener("change", onNativeAutoChange));
    }
    return () => {
      for (const fn of cleanups) {
        fn();
      }
    };
  }, [dockApi]);

  const handlers = useMemo(() => {
    if (!dockApi) {
      return {
        onSeekBack: NOOP,
        onTogglePlayPause: NOOP,
        onSeekForward: NOOP,
        onSeekPointerDown: NOOP,
        onSeekRelease: NOOP,
        onSeekChange: NOOP,
        onVolumeToggleClick: NOOP,
        onVolumePopoverKeyDown: NOOP,
        onSpeedChange: NOOP,
        onAutoScrollChange: NOOP,
      };
    }
    return {
      onSeekBack: dockApi.handlers.onSeekBack,
      onTogglePlayPause: dockApi.handlers.onTogglePlayPause,
      onSeekForward: dockApi.handlers.onSeekForward,
      onSeekPointerDown: dockApi.handlers.onSeekPointerDown,
      onSeekRelease: dockApi.handlers.onSeekRelease,
      onSeekChange: (event) => {
        const val = event && event.currentTarget ? event.currentTarget.value : "";
        dockApi.handlers.onSeekInput(val);
      },
      onVolumeToggleClick: dockApi.handlers.onVolumeToggleClick,
      onVolumePopoverKeyDown: dockApi.handlers.onVolumePopoverKeyDown,
      onSpeedChange: (event) => {
        const el = (event && event.currentTarget) || speedSelectNodeRef.current;
        if (el) dockApi.handlers.onSpeedChange(el.value);
      },
      onAutoScrollChange: (event) => {
        const el = (event && event.currentTarget) || autoScrollSelectNodeRef.current;
        if (el) dockApi.handlers.onAutoScrollChange(el.value);
      },
    };
  }, [dockApi]);

  const Views = dockApi ? dockApi.getViews() : {
    PlayerTrackTitle: DefaultPlayerTrackTitle,
    PlayerTrackBadge: DefaultPlayerTrackBadge,
    PlayerTimeReadout: DefaultPlayerTimeReadout,
    PlayerPlayPauseGlyphs: DefaultPlayerPlayPauseGlyphs,
  };

  return {
    isBound,
    t: dockApi ? activeT : null,
    pres,
    clock,
    playPause,
    volumeOpen,
    seekValue,
    speedValue,
    autoScrollValue,
    Views,
    refs: {
      dockRef,
      audioRef,
      waveformWrapRef,
      canvasRef,
      seekRangeRef,
      seekBackHostRef,
      seekBackBtnRef,
      playPauseHostRef,
      playPauseBtnRef,
      seekFwdHostRef,
      seekFwdBtnRef,
      volumeToggleRef,
      volumePopoverRef,
      volumeSliderRef,
      speedSelectNodeRef,
      autoScrollSelectNodeRef,
    },
    handlers,
  };
}

export function createPlayerFeature(services = {}) {
  const store = createPlayerStore();
  const { runtime } = store;
  const t = createTranslator(services);

  function getDoc() {
    return resolveService(services, "document") || (typeof document !== "undefined" ? document : null);
  }

  function getPresentation() {
    return resolveService(services, "presentation");
  }

  function getViews() {
    const pres = getPresentation();
    const views = pres && pres.views ? pres.views : {};
    return {
      PlayerTrackTitle: views.PlayerTrackTitle || DefaultPlayerTrackTitle,
      PlayerTrackBadge: views.PlayerTrackBadge || DefaultPlayerTrackBadge,
      PlayerTimeReadout: views.PlayerTimeReadout || DefaultPlayerTimeReadout,
      PlayerPlayPauseGlyphs: views.PlayerPlayPauseGlyphs || DefaultPlayerPlayPauseGlyphs,
    };
  }

  function getFeedback() {
    return resolveService(services, "feedback") || resolveService(services, "fx");
  }

  function getReader() {
    return resolveService(services, "reader");
  }

  function runSync(fn) {
    if (typeof fn !== "function") return undefined;
    const portalStore = getPresentation()?.store;
    if (portalStore && typeof portalStore.runWithFlushGuard === "function") {
      return portalStore.runWithFlushGuard(fn);
    }
    return fn();
  }

  function updateStoreSync(partialOrFn) {
    return runSync(() => store.update(partialOrFn));
  }

  function resolveCallbacks() {
    const reader = getReader();
    return {
      apiRequest: runtime.callbacks.apiRequest || resolveService(services, "apiRequest"),
      onActiveCue:
        runtime.callbacks.onActiveCue ||
        resolveService(services, "onActiveCue") ||
        (reader && typeof reader.setActiveCue === "function" ? (cue, opts) => reader.setActiveCue(cue, opts) : null),
      onTimelineLoaded:
        runtime.callbacks.onTimelineLoaded ||
        resolveService(services, "onTimelineLoaded") ||
        (reader && typeof reader.setTimelineMeta === "function"
          ? (meta) => {
              if (!meta || meta.kind !== "chapter" || meta.chapterId === null || meta.chapterId === undefined) return;
              reader.setTimelineMeta(meta);
            }
          : null),
      onError: runtime.callbacks.onError || resolveService(services, "onError"),
      onStaleTrack: runtime.callbacks.onStaleTrack || resolveService(services, "onStaleTrack"),
      onAudioError: runtime.callbacks.onAudioError || resolveService(services, "onAudioError"),
    };
  }

  function readAudioTimeSnapshot(trackOverride = undefined, durationMsOverride = undefined) {
    const snap = store.getSnapshot();
    const track = trackOverride === undefined ? snap.track : trackOverride;
    const durationMs = durationMsOverride === undefined ? snap.durationMs : durationMsOverride;
    const audio = runtime.els.audio;
    const isPlaying = Boolean(audio && !audio.paused && !audio.ended && track);
    const currentTime = audio && Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
    const durationSec = computeEffectiveDurationSec(audio, durationMs);
    return { isPlaying, currentTime, durationSec };
  }

  function drawCurrentWaveform() {
    const { dock, canvas, audio } = runtime.els;
    if (!canvas || (dock && dock.hidden)) return;
    const snap = store.getSnapshot();
    const cur = audio && Number.isFinite(audio.currentTime) ? audio.currentTime : snap.currentTime;
    const dur = computeEffectiveDurationSec(audio, snap.durationMs);
    drawWaveformToCanvas(canvas, {
      track: snap.track,
      peaks: snap.peaks,
      currentTime: cur,
      durationSec: dur,
      dpr: getDevicePixelRatio(),
    });
  }

  function abortTimelineFetch() {
    if (runtime.timelineAbort) {
      try {
        runtime.timelineAbort.abort();
      } catch (_err) {
        // Ignore abort error.
      }
      runtime.timelineAbort = null;
    }
  }

  function armSakugaPlayback(track, playPromise) {
    const fx = getFeedback();
    if (!fx || typeof fx.armPlayback !== "function" || !runtime.els.audio) return;
    fx.armPlayback(runtime.els.audio, {
      key: track.key,
      src: track.audioUrl,
      kind: track.kind === "merged" ? "merged" : "chapter",
      targetEl: runtime.els.playPauseBtn || runtime.els.dock,
      playPromise,
    });
  }

  function syncAudioUiState({ bumpWaveform = false } = {}) {
    const metrics = readAudioTimeSnapshot();
    updateStoreSync((prev) => ({
      isPlaying: metrics.isPlaying,
      currentTime: metrics.currentTime,
      durationSec: metrics.durationSec,
      waveformTick: bumpWaveform ? prev.waveformTick + 1 : prev.waveformTick,
    }));
  }

  async function fetchTimelineForTrack(track) {
    abortTimelineFetch();
    const seq = ++runtime.timelineSeq;
    updateStoreSync((prev) => ({
      peaks: [],
      cues: [],
      timingAvailable: false,
      durationMs: 0,
      durationSec: computeEffectiveDurationSec(runtime.els.audio, 0),
      waveformTick: prev.waveformTick + 1,
    }));

    const cbs = resolveCallbacks();
    if (!track || !track.timelineUrl || typeof cbs.apiRequest !== "function") {
      drawCurrentWaveform();
      return;
    }
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    runtime.timelineAbort = ctrl;
    try {
      const data = await cbs.apiRequest(track.timelineUrl, { signal: ctrl ? ctrl.signal : undefined });
      const curTrack = store.getSnapshot().track;
      if (runtime.disposed || seq !== runtime.timelineSeq || !curTrack || curTrack.key !== track.key) return;
      const peaks = Array.isArray(data.peaks) ? data.peaks : [];
      const cues = Array.isArray(data.cues) ? data.cues : [];
      const timingAvailable = Boolean(data.timing_available && cues.length > 0);
      const durationMs = Number(data.duration_ms || 0);
      const metrics = readAudioTimeSnapshot(curTrack, durationMs);
      updateStoreSync((prev) => ({
        peaks,
        cues,
        timingAvailable,
        durationMs,
        currentTime: metrics.currentTime,
        durationSec: metrics.durationSec,
        isPlaying: metrics.isPlaying,
        waveformTick: prev.waveformTick + 1,
      }));
      if (typeof cbs.onTimelineLoaded === "function") {
        cbs.onTimelineLoaded({
          kind: track.kind === "merged" ? "merged" : "chapter",
          chapterId: track.chapterId,
          audioAvailable: track.kind !== "merged",
          timingAvailable,
          cues,
          durationMs,
        });
      }
    } catch (err) {
      if (err && err.name === "AbortError") return;
      const curTrack = store.getSnapshot().track;
      if (
        !runtime.disposed &&
        err &&
        (err.status === 409 || err.status === 404) &&
        seq === runtime.timelineSeq &&
        curTrack &&
        curTrack.key === track.key &&
        typeof cbs.onStaleTrack === "function"
      ) {
        cbs.onStaleTrack(track, err);
      }
      drawCurrentWaveform();
    }
  }

  function startPlayback() {
    const audio = runtime.els.audio;
    const snap = store.getSnapshot();
    if (!audio || !snap.track || !snap.track.audioUrl) return;
    audio.playbackRate = snap.playbackRate;
    const playPromise = typeof audio.play === "function" ? audio.play() : null;
    armSakugaPlayback(snap.track, playPromise);
    if (playPromise && typeof playPromise.catch === "function") {
      playPromise.catch(() => {
        if (!runtime.disposed) {
          syncAudioUiState();
        }
      });
    }
    syncAudioUiState();
  }

  function clearTrack() {
    abortTimelineFetch();
    runtime.timelineSeq += 1;
    runtime.clipStopMs = null;
    runtime.activeSpanId = null;

    const audio = runtime.els.audio;
    if (audio) {
      if (typeof audio.pause === "function") audio.pause();
      if (typeof audio.removeAttribute === "function") audio.removeAttribute("src");
      if ("src" in audio) audio.src = "";
      if (typeof audio.load === "function") audio.load();
    }

    updateStoreSync((prev) => ({
      track: null,
      peaks: [],
      cues: [],
      timingAvailable: false,
      durationMs: 0,
      currentTime: 0,
      durationSec: 0,
      isPlaying: false,
      volumePopoverOpen: false,
      seekingByUser: false,
      seekDraftValue: null,
      waveformTick: prev.waveformTick + 1,
    }));
  }

  function loadTrack(track, { autoplay = false } = {}) {
    const audio = runtime.els.audio;
    if (!audio) return;
    if (!track || !track.audioUrl) {
      clearTrack();
      return;
    }

    const prevTrack = store.getSnapshot().track;
    const sameTrack = Boolean(
      prevTrack &&
      prevTrack.key === track.key &&
      prevTrack.audioRevision === track.audioRevision &&
      prevTrack.audioUrl === track.audioUrl,
    );

    if (sameTrack) {
      const mergedTrack = Object.assign({}, prevTrack, {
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
      updateStoreSync({ track: mergedTrack });
      if (autoplay) {
        startPlayback();
      }
      return;
    }

    const nextTrack = Object.assign({}, track);
    runtime.clipStopMs = null;
    runtime.activeSpanId = null;

    audio.src = nextTrack.audioUrl;
    audio.playbackRate = store.getSnapshot().playbackRate;
    if (typeof audio.load === "function") audio.load();

    const metrics = readAudioTimeSnapshot(nextTrack, 0);
    updateStoreSync((prev) => ({
      track: nextTrack,
      peaks: [],
      cues: [],
      timingAvailable: false,
      durationMs: 0,
      currentTime: metrics.currentTime,
      durationSec: metrics.durationSec,
      isPlaying: metrics.isPlaying,
      seekingByUser: false,
      seekDraftValue: null,
      waveformTick: prev.waveformTick + 1,
    }));

    fetchTimelineForTrack(nextTrack);

    if (autoplay) {
      startPlayback();
    }
  }

  function togglePlayPause() {
    const audio = runtime.els.audio;
    const snap = store.getSnapshot();
    if (!audio || !snap.track) return;
    runtime.clipStopMs = null;
    if (audio.paused || audio.ended) {
      startPlayback();
    } else {
      audio.pause();
      syncAudioUiState();
    }
  }

  function seekBy(deltaSec) {
    const audio = runtime.els.audio;
    const snap = store.getSnapshot();
    if (!audio || !snap.track) return;
    runtime.clipStopMs = null;
    const dur = computeEffectiveDurationSec(audio, snap.durationMs);
    const cur = Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
    const target = Math.max(0, dur > 0 ? Math.min(dur, cur + deltaSec) : Math.max(0, cur + deltaSec));
    audio.currentTime = target;
    syncAudioUiState({ bumpWaveform: true });
  }

  function applySeekValue(rawValue, { clearSeeking = false } = {}) {
    const audio = runtime.els.audio;
    const snap = store.getSnapshot();
    if (!audio || !snap.track) {
      if (clearSeeking) {
        updateStoreSync({ seekingByUser: false, seekDraftValue: null });
      }
      return;
    }
    const dur = computeEffectiveDurationSec(audio, snap.durationMs);
    if (dur <= 0) {
      if (clearSeeking) {
        updateStoreSync({ seekingByUser: false, seekDraftValue: null });
      }
      return;
    }
    runtime.clipStopMs = null;
    const numeric = Number(rawValue);
    const frac = Number.isFinite(numeric) ? Math.max(0, Math.min(1, numeric / 1000)) : 0;
    audio.currentTime = frac * dur;
    const metrics = readAudioTimeSnapshot();
    updateStoreSync((prev) => ({
      isPlaying: metrics.isPlaying,
      currentTime: metrics.currentTime,
      durationSec: metrics.durationSec,
      seekingByUser: clearSeeking ? false : prev.seekingByUser,
      seekDraftValue: clearSeeking ? null : prev.seekingByUser ? String(rawValue) : null,
      waveformTick: prev.waveformTick + 1,
    }));
  }

  function handleSeekPointerDown() {
    store.update({ seekingByUser: true });
  }

  function handleSeekRelease() {
    if (store.getSnapshot().seekingByUser) {
      store.update({ seekingByUser: false, seekDraftValue: null });
    }
  }

  function handleSeekInput(rawValue) {
    applySeekValue(rawValue, { clearSeeking: false });
  }

  function handleSeekCommit(rawValue) {
    applySeekValue(rawValue, { clearSeeking: true });
  }

  function handleSpeedChange(rawValue) {
    const rate = Number(rawValue);
    if (Number.isFinite(rate) && rate >= 0.5 && rate <= 3) {
      const audio = runtime.els.audio;
      if (audio) audio.playbackRate = rate;
      updateStoreSync({ playbackRate: rate });
    }
  }

  function handleAutoScrollChange(rawValue) {
    updateStoreSync({ autoScroll: rawValue !== "off" });
  }

  function handleToggleVolumePopover(evt) {
    if (evt && typeof evt.stopPropagation === "function") evt.stopPropagation();
    setVolumePopoverOpen(!store.getSnapshot().volumePopoverOpen);
  }

  function handleVolumePopoverKeyDown(evt) {
    if (evt && evt.key === "Escape") {
      if (typeof evt.preventDefault === "function") evt.preventDefault();
      setVolumePopoverOpen(false, { focusToggle: true });
    }
  }

  function playSpan(spanId) {
    const audio = runtime.els.audio;
    const snap = store.getSnapshot();
    if (!audio || !snap.track) return;
    const cue = snap.cues.find((c) => c.span_id === spanId);
    if (!cue || !snap.timingAvailable) {
      runtime.clipStopMs = null;
      startPlayback();
      return;
    }
    runtime.clipStopMs = cue.end_ms;
    audio.currentTime = Math.max(0, cue.start_ms / 1000);
    runtime.activeSpanId = cue.span_id;
    const cbs = resolveCallbacks();
    if (typeof cbs.onActiveCue === "function") {
      cbs.onActiveCue(cue, { autoScroll: false });
    }
    startPlayback();
    syncAudioUiState({ bumpWaveform: true });
  }

  function releaseForProject(projectId) {
    if (!projectId) return false;
    const belongs = isTrackOwnedByProject(store.getSnapshot().track, runtime.els.audio, projectId);
    if (!belongs) return false;
    clearTrack();
    return true;
  }

  function setVolumePopoverOpen(open, { focusToggle = false } = {}) {
    const isOpen = Boolean(open);
    updateStoreSync({ volumePopoverOpen: isOpen });
    const toggleBtn = runtime.els.volumeToggleBtn;
    if (!isOpen && focusToggle && toggleBtn && typeof toggleBtn.focus === "function") {
      toggleBtn.focus();
    }
  }

  function refreshLocale() {
    if (runtime.disposed) return;
    updateStoreSync((prev) => ({ localeTick: prev.localeTick + 1 }));
  }

  function getState() {
    const snap = store.getSnapshot();
    return {
      track: snap.track,
      timingAvailable: snap.timingAvailable,
      cuesCount: snap.cues.length,
      playbackRate: snap.playbackRate,
      autoScroll: snap.autoScroll,
    };
  }

  function bindAudioListeners(audio, volumeSlider) {
    const cleanups = [];
    const listen = (target, type, handler) => {
      if (!target || typeof target.addEventListener !== "function") return;
      target.addEventListener(type, handler);
      cleanups.push(() => {
        if (typeof target.removeEventListener === "function") {
          target.removeEventListener(type, handler);
        }
      });
    };

    if (audio && volumeSlider) {
      const applySliderVolume = () => {
        const vol = Number(volumeSlider.value) / 100;
        if (!Number.isFinite(vol) || vol < 0 || vol > 1) return;
        audio.volume = vol;
        if (vol > 0 && audio.muted) {
          audio.muted = false;
        }
      };
      volumeSlider.value ||= volumeSlider.getAttribute("value") || "30";
      applySliderVolume();
      listen(volumeSlider, "input", applySliderVolume);
      listen(volumeSlider, "change", applySliderVolume);
      listen(audio, "volumechange", () => {
        const next = String(audio.muted ? 0 : Math.round(audio.volume * 100));
        if (volumeSlider.value !== next) {
          volumeSlider.value = next;
        }
      });
    }

    if (audio) {
      listen(audio, "loadedmetadata", () => {
        audio.playbackRate = store.getSnapshot().playbackRate;
        syncAudioUiState({ bumpWaveform: true });
      });
      listen(audio, "play", () => syncAudioUiState());
      listen(audio, "playing", () => syncAudioUiState());
      listen(audio, "pause", () => syncAudioUiState());
      listen(audio, "ended", () => {
        runtime.clipStopMs = null;
        syncAudioUiState({ bumpWaveform: true });
      });
      listen(audio, "seeked", () => {
        syncAudioUiState({ bumpWaveform: true });
        const s = store.getSnapshot();
        if (s.timingAvailable && s.cues.length > 0) {
          const ms = Math.round((audio.currentTime || 0) * 1000);
          const cue = findCueAtMs(s.cues, ms);
          if (cue && cue.span_id !== runtime.activeSpanId) {
            runtime.activeSpanId = cue.span_id;
            const cbs = resolveCallbacks();
            if (typeof cbs.onActiveCue === "function") {
              cbs.onActiveCue(cue, { autoScroll: s.autoScroll });
            }
          }
        }
      });
      listen(audio, "timeupdate", () => {
        const ms = Math.round((audio.currentTime || 0) * 1000);
        if (runtime.clipStopMs !== null && ms >= runtime.clipStopMs) {
          runtime.clipStopMs = null;
          audio.pause();
        }
        syncAudioUiState({ bumpWaveform: true });
        const s = store.getSnapshot();
        if (s.timingAvailable && s.cues.length > 0) {
          const cue = findCueAtMs(s.cues, ms);
          const nextId = cue ? cue.span_id : null;
          if (nextId !== runtime.activeSpanId) {
            runtime.activeSpanId = nextId;
            const cbs = resolveCallbacks();
            if (typeof cbs.onActiveCue === "function") {
              cbs.onActiveCue(cue, { autoScroll: s.autoScroll });
            }
          }
        }
      });
      listen(audio, "error", () => {
        if (typeof audio.getAttribute === "function" && !audio.getAttribute("src")) return;
        const cbs = resolveCallbacks();
        if (typeof cbs.onAudioError === "function") {
          cbs.onAudioError(store.getSnapshot().track);
        } else if (typeof cbs.onError === "function") {
          cbs.onError(t("Không phát được tệp MP3 này."));
        }
      });
    }

    return () => {
      for (const fn of cleanups.splice(0)) {
        try {
          fn();
        } catch (_err) {
          // Ignore cleanup errors.
        }
      }
    };
  }

  function bindWaveformResize(waveformWrap) {
    if (typeof ResizeObserver !== "function" || !waveformWrap) return NOOP;
    const ro = new ResizeObserver(() => {
      drawCurrentWaveform();
    });
    ro.observe(waveformWrap);
    return () => ro.disconnect();
  }

  function bindVolumeOutsideClick(volumeToggleBtn, volumePopover) {
    const doc = getDoc();
    if (!doc || typeof doc.addEventListener !== "function" || !volumeToggleBtn || !volumePopover) {
      return NOOP;
    }
    const onDocClick = (evt) => {
      if (!store.getSnapshot().volumePopoverOpen) return;
      const wrap =
        (typeof volumeToggleBtn.closest === "function" && volumeToggleBtn.closest(".volume-control-wrap")) ||
        volumePopover.parentNode ||
        volumeToggleBtn.parentNode;
      if (wrap && typeof wrap.contains === "function" && evt && evt.target && wrap.contains(evt.target)) {
        return;
      }
      setVolumePopoverOpen(false);
    };
    doc.addEventListener("click", onDocClick);
    return () => {
      if (typeof doc.removeEventListener === "function") {
        doc.removeEventListener("click", onDocClick);
      }
    };
  }

  function bindLocaleChanges() {
    const i18n = resolveService(services, "i18n");
    if (i18n && typeof i18n.subscribe === "function") {
      const unsub = i18n.subscribe(refreshLocale);
      return typeof unsub === "function" ? unsub : NOOP;
    }
    if (typeof globalThis !== "undefined" && typeof globalThis.addEventListener === "function") {
      globalThis.addEventListener("studio:localechange", refreshLocale);
      return () => {
        if (typeof globalThis.removeEventListener === "function") {
          globalThis.removeEventListener("studio:localechange", refreshLocale);
        }
      };
    }
    return NOOP;
  }

  function attachReactDock(els) {
    runtime.els = els;
    return () => {
      if (runtime.els === els) {
        runtime.els = createEmptyDockElements();
      }
    };
  }

  const dockApi = {
    store,
    t,
    getDoc,
    getViews,
    getAudioEl: () => runtime.els.audio,
    isDisposed: () => runtime.disposed,
    attachReactDock,
    drawCurrentWaveform,
    bindAudioListeners,
    bindWaveformResize,
    bindVolumeOutsideClick,
    bindLocaleChanges,
    handlers: {
      onTogglePlayPause: togglePlayPause,
      onSeekBack: () => seekBy(-15),
      onSeekForward: () => seekBy(15),
      onSeekPointerDown: handleSeekPointerDown,
      onSeekRelease: handleSeekRelease,
      onSeekInput: handleSeekInput,
      onSeekCommit: handleSeekCommit,
      onSpeedChange: handleSpeedChange,
      onAutoScrollChange: handleAutoScrollChange,
      onVolumeToggleClick: handleToggleVolumePopover,
      onVolumePopoverKeyDown: handleVolumePopoverKeyDown,
    },
  };

  function init(opts = {}) {
    runtime.disposed = false;
    runtime.callbacks = Object.assign({}, runtime.callbacks, opts);
    const metrics = readAudioTimeSnapshot();
    updateStoreSync((prev) => ({
      initialized: true,
      initSeq: prev.initSeq + 1,
      isPlaying: metrics.isPlaying,
      currentTime: metrics.currentTime,
      durationSec: metrics.durationSec,
      waveformTick: prev.waveformTick + 1,
    }));
  }

  function dispose() {
    if (runtime.disposed) return;
    runtime.disposed = true;
    abortTimelineFetch();
    runtime.timelineSeq += 1;
    runtime.clipStopMs = null;
    runtime.activeSpanId = null;

    const audio = runtime.els.audio;
    if (audio) {
      if (typeof audio.pause === "function") audio.pause();
      if (typeof audio.removeAttribute === "function") audio.removeAttribute("src");
      if ("src" in audio) audio.src = "";
      if (typeof audio.load === "function") audio.load();
    }

    const doc = getDoc();
    if (doc && doc.body && doc.body.classList) {
      doc.body.classList.remove("has-listening-dock");
    }

    store.reset();
  }

  return {
    init,
    loadTrack,
    clearTrack,
    playSpan,
    togglePlayPause,
    seekBy,
    releaseForProject,
    setVolumePopoverOpen,
    refreshLocale,
    getState,
    dispose,
    _dock: dockApi,
  };
}
