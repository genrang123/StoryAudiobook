import { createExternalStore } from "./featureStore.js";

function createInitialSnapshot() {
  return {
    active: false,
    host: null,
    scopeKey: "",
    detail: null,
    voices: null,
    singleVoiceSelectedId: "",
    singleVoiceError: "",
    expandedRole: null,
    previewRole: null,
    previewVoiceId: "",
    previewStatus: "idle", // "idle" | "loading" | "playing"
    previewSource: "",
    roleErrors: new Map(),
    installShown: false,
    installSlot: null,
    installExternalBridge: false,
    localeTick: 0,
    syncTick: 0,
  };
}

export function createVoicesStore() {
  const runtime = {
    host: null,
    mountedHost: null,
    callbacks: {
      openVoiceDialog: null,
      apiRequest: null,
      showToast: null,
      ttsInstall: null,
      onRequestSingleVoice: null,
      onChangeEditionEngine: null,
    },
    previewReqSeq: 0,
    previewAbort: null,
    cardRefs: new Map(),
    installSlotEl: null,
    audioEl: null,
    dialogReturnRole: null,
    disposed: false,
  };

  return createExternalStore(createInitialSnapshot, runtime);
}
