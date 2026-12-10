export function createInitialPlayerSnapshot() {
  return Object.freeze({
    initialized: false,
    initSeq: 0,
    track: null,
    peaks: Object.freeze([]),
    cues: Object.freeze([]),
    timingAvailable: false,
    durationMs: 0,
    currentTime: 0,
    durationSec: 0,
    isPlaying: false,
    playbackRate: 1.0,
    autoScroll: true,
    volumePopoverOpen: false,
    seekingByUser: false,
    seekDraftValue: null,
    localeTick: 0,
    waveformTick: 0,
  });
}

export const INITIAL_PLAYER_SNAPSHOT = createInitialPlayerSnapshot();

export function createEmptyDockElements() {
  return {
    dock: null,
    audio: null,
    waveformWrap: null,
    canvas: null,
    seekRange: null,
    seekBackBtn: null,
    playPauseBtn: null,
    seekFwdBtn: null,
    volumeToggleBtn: null,
    volumePopover: null,
    volumeSlider: null,
    speedSelect: null,
    autoScrollSelect: null,
  };
}

export function createPlayerStore() {
  let snapshot = INITIAL_PLAYER_SNAPSHOT;
  const listeners = new Set();

  const runtime = {
    els: createEmptyDockElements(),
    callbacks: {
      apiRequest: null,
      onActiveCue: null,
      onTimelineLoaded: null,
      onError: null,
      onStaleTrack: null,
      onAudioError: null,
    },
    clipStopMs: null,
    activeSpanId: null,
    timelineAbort: null,
    timelineSeq: 0,
    disposed: false,
  };

  function getSnapshot() {
    return snapshot;
  }

  function subscribe(listener) {
    if (typeof listener !== "function") return () => {};
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  function notify() {
    for (const listener of Array.from(listeners)) {
      listener();
    }
  }

  function update(partialOrFn) {
    const patch = typeof partialOrFn === "function" ? partialOrFn(snapshot) : partialOrFn;
    if (!patch || typeof patch !== "object") return false;
    let changed = false;
    for (const key of Object.keys(patch)) {
      if (!Object.is(snapshot[key], patch[key])) {
        changed = true;
        break;
      }
    }
    if (!changed) return false;
    snapshot = Object.freeze(Object.assign({}, snapshot, patch));
    notify();
    return true;
  }

  function reset() {
    snapshot = INITIAL_PLAYER_SNAPSHOT;
    notify();
  }

  return {
    getSnapshot,
    subscribe,
    update,
    reset,
    runtime,
  };
}
